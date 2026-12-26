# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What is said of references that follow a part of another file (ops/refs.followed)."""
import os

import FreeCAD as App

from hybriddesign import main_thread, warn
from hybriddesign.ops import context, refs

NEAR_MM, NEAR_TURN = 1e-4, 1e-6
_said, _observer = {}, [None]


def references(doc):
    return [o for o in doc.findObjects(refs.BINDER_TYPE) if refs.follows_file(o)]


def selected():
    from hybriddesign.gui import selection
    out = []
    for pick in selection.picks(App.ActiveDocument) if App.ActiveDocument is not None else []:
        for obj in [pick.owner] + list(pick.owner.OutList):
            if refs.follows_file(obj) and obj not in out:
                out.append(obj)
    return out


def stop(references):
    from hybriddesign import HDError
    from hybriddesign.gui import context_gui
    if not references:
        raise HDError("Nothing selected follows another file", "Select a sketch drawn on a face of a part of another file")
    docs = {r.Document.Name: r.Document for r in references}
    if len(docs) > 1:
        raise HDError("The selected sketches are in %d files" % len(docs), "Do it in one part at a time")
    doc, view = references[0].Document, App.ActiveDocument
    said = "%s keeps its shape now and does not need %s any more" % (
        ", ".join(_users(r) for r in references),
        ", ".join(sorted(set(os.path.basename(getattr(r, refs.FOLLOWS_PROP)) for r in references))))
    tx = context_gui.Transaction(doc, "HD Stop Following", view_doc=view if view is not doc else None)
    try:
        tx.begin()
        for reference in references:
            refs.stop_following(reference)
        doc.recompute()
        tx.commit()
    except Exception:
        tx.abort()
        raise
    return said


def _shown(assembly):
    out = {}

    def walk(obj, at, depth):
        if depth > 12:
            return
        if obj.TypeId == "App::Link":
            part = obj.getLinkedObject(True)
            if part is None:
                return
            if part.Document is not assembly:
                own = part.getGlobalPlacement() if hasattr(part, "getGlobalPlacement") else App.Placement()
                here = at.multiply(obj.Placement)
                if getattr(obj, "LinkTransform", False):
                    here = here.multiply(part.Placement)
                files = here.multiply(own.inverse())
                for body in [part] if context.is_body(part) else context.bodies_in(part) if context.is_container(part) else []:
                    out.setdefault((body.Document.Name, body.Name), []).append(files)
            return
        if context.is_container(obj):
            for child in getattr(obj, "Group", []):
                walk(child, at.multiply(obj.Placement), depth + 1)
    for obj in assembly.RootObjects:
        walk(obj, App.Placement(), 0)
    return out


def moved(assembly):
    shown, out = None, []
    for doc in assembly.getDependentDocuments(False):
        for reference in references(doc) if doc is not assembly else []:
            source = next((obj for obj, _subs in reference.Support or [] if obj is not None), None)
            body, other = context.body_of(reference), context.body_of(source) if source is not None else None
            if body is None or other is None:
                continue
            shown = _shown(assembly) if shown is None else shown
            pairs = [mine.inverse().multiply(theirs) for mine in shown.get((doc.Name, body.Name), [])
                     for theirs in shown.get((other.Document.Name, other.Name), [])]
            stood = App.Placement(getattr(reference, refs.STOOD_PROP))
            if pairs and not any((p.Base - stood.Base).Length < NEAR_MM
                                 and (p.Rotation.inverted() * stood.Rotation).Angle < NEAR_TURN for p in pairs):
                out.append((reference, body))
    return out


def look(doc):
    now = {}
    for reference in references(doc):
        trouble = refs.followed_trouble(reference)
        if trouble:
            now[doc.Name, reference.Name] = "%s: %s" % (_users(reference), trouble)
    for reference, body in moved(doc):
        now[doc.Name, reference.Document.Name, reference.Name] = (
            "%s of %s: the part it follows was moved in %s - it follows the shape only and stays where it was made"
            % (_users(reference), body.Label, doc.Label))
    for key, text in now.items():
        if _said.get(key) != text:
            from hybriddesign.gui import commands
            warn(text)
            commands.on_status(text)
    for key in [k for k in _said if k[0] == doc.Name and k not in now]:
        del _said[key]
    _said.update(now)
    return sorted(now.values())


def _users(reference):
    return ", ".join(sorted(set(o.Label for o in reference.InList if o.TypeId == "Sketcher::SketchObject"))) or reference.Label


class _Observer(object):
    def slotRecomputedDocument(self, doc):
        self.see(doc)

    def copy_restored(self, doc):
        self.see(doc)

    def slotDeletedDocument(self, doc):
        for key in [k for k in _said if k[0] == doc.Name]:
            del _said[key]

    def see(self, doc):
        try:
            if not doc.Temporary and not doc.Restoring:
                look(doc)
        except Exception as exc:
            App.Console.PrintLog("[HD] the references to other files were not looked at: %s\n" % exc)


def install():
    if _observer[0] is None:
        _observer[0] = _Observer()
        main_thread.add_app_observer(_observer[0])


def uninstall():
    if _observer[0] is not None:
        main_thread.remove_app_observer(_observer[0])
        _observer[0] = None
