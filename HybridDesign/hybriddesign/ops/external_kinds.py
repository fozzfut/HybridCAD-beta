# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""How an external element comes into a sketch - projected, cut by its plane, or both - goes with the element."""
from hybriddesign import log, main_thread

PROJECTED = 0
_before = [None]
_observer = [None]


def _links(sketch):
    return [(obj.Name, sub) for obj, subs in sketch.ExternalGeometry for sub in subs]


def left(was, kinds, now):
    out, rest = [], iter(zip(was, kinds + [PROJECTED] * (len(was) - len(kinds))))
    for link in now:
        kind = next((k for l, k in rest if l == link), None)
        if kind is None:
            return None
        out.append(kind)
    return out


class _Kinds:
    HD_COPY_SLOTS = {"slotBeforeChangeObject": main_thread.COPY_SKIP, "slotChangedObject": main_thread.COPY_SKIP}

    def slotBeforeChangeObject(self, obj, prop):
        if prop == "ExternalGeometry" and obj.isDerivedFrom("Sketcher::SketchObject"):
            doc = obj.Document
            _before[0] = None if doc.Restoring or doc.Transacting else (obj, _links(obj), list(obj.ExternalTypes))

    def slotChangedObject(self, obj, prop):
        if prop != "ExternalGeometry" or _before[0] is None:
            return
        (sketch, was, kinds), _before[0] = _before[0], None
        try:
            now = _links(obj)
            if sketch is not obj or len(now) >= len(was) or not any(kinds):
                return
            kept = left(was, kinds, now)
            if kept is not None and kept != kinds:
                obj.ExternalTypes = kept
        except Exception as exc:
            log("sketch %s: how its external lines come in was not kept: %s" % (obj.Label, exc))


def install():
    if _observer[0] is None:
        _observer[0] = _Kinds()
        main_thread.add_app_observer(_observer[0])


def uninstall():
    observer, _observer[0] = _observer[0], None
    if observer is not None:
        main_thread.remove_app_observer(observer)
