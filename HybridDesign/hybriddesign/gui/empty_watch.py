# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""After any recompute: what FreeCAD calls up to date and is not is named."""
import FreeCAD as App

from hybriddesign import main_thread
from hybriddesign.ops import sketch_solver

BUSY_RETRY_MS = 250

_hook = None


def leaves_nothing(boolean):
    try:
        if boolean.TypeId != "PartDesign::Boolean" or not boolean.Group or getattr(boolean, "Suppressed", False):
            return False
        if "Invalid" in boolean.State or "Touched" in boolean.State:
            return False
        shape = boolean.Shape
        return shape.isNull() or shape.countElement("Solid") == 0
    except Exception:
        return False


def sentence(boolean):
    from hybriddesign.ops import absorbed, context
    body = context.body_of(boolean)
    host = body.Label if body is not None else "the body"
    tools = [o if context.is_body(o) else context.body_of(absorbed.tool_source(o)) or o for o in boolean.Group]
    names = ", ".join(t.Label for t in tools)
    if str(boolean.Type) == "Common":
        why = "%s and %s have nothing in common any more" % (host, names)
    else:
        why = "%s take%s all of it" % (names, "s" if len(tools) == 1 else "")
    return "%s leaves nothing of %s: %s" % (boolean.Label, host, why)


def wrong(obj):
    if leaves_nothing(obj):
        return sentence(obj)
    if not obj.isDerivedFrom("Sketcher::SketchObject") or "Invalid" in obj.State:
        return ""
    off = sketch_solver.loose(obj)
    if not off:
        return ""
    number = max(off, key=off.get)
    c = obj.Constraints[number]
    return "%s is not solved: its drawing is %.3g mm off %s" % (obj.Label, off[number], c.Name or c.Type)


class _Watch(object):
    HD_COPY_SLOTS = {"slotRecomputedDocument": main_thread.COPY_SKIP, "slotRecomputedObject": main_thread.COPY_SKIP}

    def __init__(self):
        self.fresh = {}
        self.said = set()
        self.posted = set()

    def slotRecomputedObject(self, obj):
        try:
            if obj.TypeId == "PartDesign::Boolean" or obj.isDerivedFrom("Sketcher::SketchObject"):
                self.fresh.setdefault(obj.Document.Name, set()).add(obj.Name)
        except Exception:
            pass

    def slotRecomputedDocument(self, doc):
        try:
            name = doc.Name
        except Exception:
            return
        if name in self.fresh and name not in self.posted and not getattr(doc, "Temporary", False):
            self.posted.add(name)
            _later(lambda n=name: self.run(n))

    def slotDeletedDocument(self, doc):
        try:
            name = doc.Name
        except Exception:
            return
        self.fresh.pop(name, None)
        self.said = set(k for k in self.said if k[0] != name)

    def run(self, name):
        doc = App.listDocuments().get(name)
        if doc is None:
            self.posted.discard(name)
            return
        from hybriddesign.gui import sketch_repair
        if sketch_repair.busy(doc):
            _later(lambda n=name: self.run(n), BUSY_RETRY_MS)
            return
        self.posted.discard(name)
        for one in sorted(self.fresh.pop(name, ())):
            obj, key = doc.getObject(one), (name, one)
            text = wrong(obj) if obj is not None else ""
            if not text:
                self.said.discard(key)
            elif key not in self.said:
                self.said.add(key)
                App.Console.PrintError("[HD] %s (Ctrl+Z takes the change back)\n" % text)
                _show(text + ". Ctrl+Z takes the change back")


def _show(text):
    from hybriddesign.gui import status
    status.show("HybridDesign: " + text, 15000)


def _later(fn, ms=0):
    from PySide import QtCore
    QtCore.QTimer.singleShot(ms, fn)


def install():
    global _hook
    if _hook is None:
        _hook = _Watch()
        main_thread.add_app_observer(_hook)
        sketch_solver.said[0] = _show
    return _hook
