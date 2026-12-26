# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Hide by itself the sketch an operation consumed."""
import FreeCAD as App

from hybriddesign import log
from hybriddesign.ops import refs


PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
AUTO_HIDE_PREF = "AutoHideSketch"

SKETCH_TYPE = "Sketcher::SketchObject"


PROFILE_PROPS = ("Profile", "Sections", "Spine")


BINDER_TYPES = ("PartDesign::SubShapeBinder", "PartDesign::ShapeBinder")


def enabled():
    try:
        return bool(App.ParamGet(PREF).GetBool(AUTO_HIDE_PREF, True))
    except Exception as exc:
        App.Console.PrintLog("[HD] %s could not be read (%s); auto-hide stays on\n" % (AUTO_HIDE_PREF, exc))
        return True


def _is_object(value):
    return hasattr(value, "TypeId") and hasattr(value, "Name") and hasattr(value, "Document")


def _linked(value):
    if value is None:
        return []
    if _is_object(value):
        return [value]
    if isinstance(value, (tuple, list)):
        if (len(value) == 2 and _is_object(value[0])
                and isinstance(value[1], (list, tuple)) and not _is_object(value[1])):
            return [value[0]]
        out = []
        for item in value:
            out.extend(_linked(item))
        return out
    return []


def _static_source(binder):
    try:
        if not refs.is_static(binder):
            return None
        parts = str(getattr(binder, refs.KEY_PROP, "")).split("|")
        if len(parts) < 2 or not parts[1]:
            return None
        doc = App.getDocument(parts[0])
        return doc.getObject(parts[1]) if doc is not None else None
    except Exception:
        return None


def _binder_sources(binder):
    out = []
    try:
        for obj in _linked(getattr(binder, "Support", None)):
            if obj not in out:
                out.append(obj)
    except Exception:
        pass
    try:
        target, _subs = refs.target_of(binder)
        if target is not None and target not in out:
            out.append(target)
    except Exception:
        pass
    static = _static_source(binder)
    if static is not None and static not in out:
        out.append(static)
    return out


def _sketches_behind(obj, seen=None):
    if not _is_object(obj):
        return []
    seen = set() if seen is None else seen
    try:
        marker = (obj.Document.Name, obj.Name)
        type_id = obj.TypeId
    except Exception:
        return []
    if marker in seen:
        return []
    seen.add(marker)
    if type_id == SKETCH_TYPE:
        return [obj]
    if type_id in BINDER_TYPES:
        out = []
        for source in _binder_sources(obj):
            for sk in _sketches_behind(source, seen):
                if sk not in out:
                    out.append(sk)
        return out

    return []


def consumed_sketches(feature):
    out = []
    if not _is_object(feature):
        return out
    for prop in PROFILE_PROPS:
        try:
            value = getattr(feature, prop, None)
        except Exception:
            continue
        for obj in _linked(value):
            for sk in _sketches_behind(obj):
                if sk not in out:
                    out.append(sk)
    return out


def hide_consumed(features):
    hidden = []
    try:
        if not enabled():
            return hidden
        for feature in (features if isinstance(features, (list, tuple)) else [features]):
            for sk in consumed_sketches(feature):
                if _set_visibility(sk, False):
                    hidden.append(sk)
        if hidden:
            log("auto-hid %s" % ", ".join(sk.Label for sk in hidden))
    except Exception as exc:
        App.Console.PrintLog("[HD] auto-hide skipped: %s\n" % exc)
    return hidden


def show(obj):
    return _set_visibility(obj, True)


def _solids_of(feature):
    from hybriddesign.ops import context
    body = context.body_of(feature)
    return [o for o in (body.Group if body is not None else [feature]) if o.isDerivedFrom("PartDesign::Feature")]


def _later(feature):
    rows = list(getattr(feature.getParentGeoFeatureGroup(), "Group", None) or [])
    return [o for o in rows[rows.index(feature) + 1:] if o.isDerivedFrom("Part::Part2DObject")] if feature in rows else []


def _later_sketches(feature):
    return [o for o in _later(feature) if o.Visibility]


class Shown(list):
    bodies = ()


def roll_back(feature):
    base = feature.BaseFeature
    if base is None:
        return None
    from hybriddesign.ops import solids
    later = _later_sketches(feature)
    shown = Shown(o.Name for o in _solids_of(feature) + later if o.Visibility)
    shown.bodies = [b for b in solids.piece_bodies_of(feature) if b.Visibility]
    try:
        for other in later + shown.bodies:
            other.Visibility = False
        feature.Visibility = False
        base.Visibility = True
    except Exception as exc:
        App.Console.PrintLog("[HD] could not show the base of %s: %s\n" % (feature.Label, exc))
    return shown


def put_back(feature, shown):
    try:
        for body in getattr(shown, "bodies", ()):
            if getattr(body, "Name", None):
                body.Visibility = True
        name = getattr(feature, "Name", None)
        if not name or feature.Document.getObject(name) is None:
            return
        rows = _solids_of(feature)
        keep = [o for o in rows if o.Name in shown]
        for o in rows:
            if o not in keep and o.Visibility:
                o.Visibility = False
        for o in keep + [o for o in _later(feature) if o.Name in shown]:
            o.Visibility = True
    except Exception as exc:
        App.Console.PrintLog("[HD] the body's picture was not put back: %s\n" % exc)


RECORD_PROP = "HD_RecordStep"


def record_change(obj):
    try:
        doc = obj.Document
        if doc.HasPendingTransaction:
            return False
        booked = getattr(doc, "getBookedTransactionID", None)
        if booked is None or not booked():
            return False
        obj.addProperty("App::PropertyBool", RECORD_PROP, "", "", 4)
        obj.removeProperty(RECORD_PROP)
        return bool(doc.HasPendingTransaction)
    except Exception as exc:
        App.Console.PrintLog("[HD] step of %s not opened: %s\n" % (getattr(obj, "Name", obj), exc))
        return False


def _set_visibility(obj, value):
    try:
        if not _is_object(obj) or bool(obj.Visibility) == bool(value):
            return False
        record_change(obj)

        obj.Visibility = bool(value)
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] visibility of %s unchanged: %s\n" % (getattr(obj, "Name", obj), exc))
        return False
