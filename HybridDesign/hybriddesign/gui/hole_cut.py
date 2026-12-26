# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The counterbore and the countersink of a hole keep the sizes the user gave them."""
import FreeCAD as App

from hybriddesign import main_thread

OWN = ("Counterbore", "Countersink", "Counterdrill")
DRIVES = ("Diameter", "ThreadSize", "ThreadType", "ThreadFit", "ThreadClass", "Threaded", "ModelThread")
SIZES = ("HoleCutDiameter", "HoleCutDepth", "HoleCutCountersinkAngle")
_observer = [None]


def _sizes(hole):
    return tuple(float(getattr(hole, name)) for name in SIZES)


def _same(a, b):
    return all(abs(x - y) < 1e-9 for x, y in zip(a, b))


class _Observer(object):
    HD_COPY_SLOTS = {"slotBeforeChangeObject": main_thread.COPY_SKIP, "slotChangedObject": main_thread.COPY_SKIP}

    def __init__(self):
        self.open = {}
        self.kept = {}

    def slotBeforeChangeObject(self, obj, prop):
        if prop not in DRIVES or obj.TypeId != "PartDesign::Hole":
            return
        doc = obj.Document
        key = (doc.Name, obj.Name)
        if key not in self.open and not doc.Transacting and not doc.Restoring:
            self.open[key] = (prop, obj.HoleCutType, _sizes(obj))

    def slotChangedObject(self, obj, prop):
        if prop not in DRIVES or obj.TypeId != "PartDesign::Hole":
            return
        key = (obj.Document.Name, obj.Name)
        if key not in self.open or self.open[key][0] != prop:
            return
        _prop, kind, before = self.open.pop(key)
        if kind not in OWN or obj.HoleCutType != kind:
            self.kept.pop(key, None)
            return
        now, bore = _sizes(obj), float(obj.Diameter)
        kept = self.kept.get(key)
        if kept is not None and (kept[0] != kind or not _same(kept[2], before)):
            kept = None
            self.kept.pop(key)
        if kept is not None:
            if kept[1][0] > bore:
                del self.kept[key]
                for name, value in zip(SIZES, kept[1]):
                    setattr(obj, name, value)
            else:
                self.kept[key] = (kind, kept[1], now)
        elif 0.0 < before[0] <= bore and not _same(before, now):
            self.kept[key] = (kind, before, now)
            self._say_later(key)

    def slotDeletedObject(self, obj):
        if self.kept:
            self.kept.pop((obj.Document.Name, obj.Name), None)

    def slotDeletedDocument(self, doc):
        for key in [k for k in self.kept if k[0] == doc.Name]:
            del self.kept[key]

    def _say_later(self, key):
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, lambda: self._say(key))

    def _say(self, key):
        doc, kept = App.listDocuments().get(key[0]), self.kept.get(key)
        hole = doc.getObject(key[1]) if doc is not None else None
        if hole is None or kept is None or doc.Temporary or not _same(kept[2], _sizes(hole)):
            return
        text = said(hole, *kept)
        App.Console.PrintWarning("[HD] %s\n" % text)
        from hybriddesign.gui import status
        status.show("HybridDesign: " + text, 12000)


def said(hole, kind, was, now):
    return "%s: a %s of %s mm does not fit round a hole of %s mm. FreeCAD made it %s mm; yours comes back when the hole is " \
           "smaller" % (hole.Label, kind.lower(), _mm(was[0]), _mm(hole.Diameter), _mm(now[0]))


def _mm(value):
    return "%g" % round(float(value), 3)


def start():
    if _observer[0] is None:
        _observer[0] = _Observer()
        main_thread.add_app_observer(_observer[0])


def stop():
    if _observer[0] is not None:
        main_thread.remove_app_observer(_observer[0])
        _observer[0] = None
