# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Press Pull for faces: move the face that was picked, and nothing else."""
import math
import time

import FreeCAD as App

from hybriddesign import HDError, log
from hybriddesign.ops import blends, broken, context, fillet_feature, geometry, offset_face, refs, retry, visibility

DISTANCE_FEATURES = ("PartDesign::Pad", "PartDesign::Pocket")
RADIUS_FEATURES = ("PartDesign::Fillet", "PartDesign::Chamfer")


ROLES = ("length", "sketch", "radius", "start", None, "offset", "blend")
MODE_CHAIN = offset_face.MODE_CHAIN
MODE_ROLL = offset_face.MODE_ROLL


def _mode(mode):
    return mode if mode in offset_face.MODES else MODE_CHAIN


def _tip_shape(body):
    tip = body.Tip
    return offset_face.plain(tip.Shape if tip is not None else body.Shape)


def moving_faces(body, face_names, mode=MODE_CHAIN):
    try:
        shape = _tip_shape(body)
        picks = dict((offset_face.face_index(name), 1.0) for name in face_names)
        full = offset_face.with_tangent_faces(shape, picks)
        chain = ["Face%d" % i for i in sorted(full) if i not in picks]
        if _mode(mode) == MODE_CHAIN or not chain:
            return chain, []
        found, corners = blends.recognise(shape, list(picks))
        seeds = set(i for i, info in found.items() if any(s in picks for s in info["supports"]))
        if not seeds:
            return chain, []

        return [], [("Face%d" % i, found[i]["radius"]) for i in sorted(seeds)]
    except Exception:
        return [], []


def mode_matters(body, face_names):
    try:
        shape = _tip_shape(body)
        picks = dict((offset_face.face_index(name), 1.0) for name in face_names)
        return len(offset_face.with_tangent_faces(shape, picks)) > len(picks)
    except Exception:
        return False


def _radius_changes(body, face_names, moving, delta):
    if delta is None or not moving:
        return ""
    try:
        shape = _tip_shape(body)
        picks = [offset_face.face_index(name) for name in face_names]
        found, _corners = blends.recognise(shape, picks + [offset_face.face_index(name) for name in moving])
    except Exception:
        return ""
    changes = []
    for name in moving:
        info = found.get(offset_face.face_index(name))
        if info is None:
            continue
        new = blends.offset_radius(info, float(delta))
        changes.append("%s R%s -> %s" % (name, _num(info["radius"]), ("R%s" % _num(new)) if new > offset_face.TOL else "sharp"))
    if not changes:
        return ""
    if len(changes) == 1:
        return "; the fillet %s %s" % (changes[0], "goes sharp" if changes[0].endswith("sharp") else "changes radius")
    return "; the fillets %s change radius" % ", ".join(changes)


def _moves_text(body, face_names, mode, delta=None):
    moving, following = moving_faces(body, face_names, mode)
    if moving:
        return " and moves %s with %s%s" % (", ".join(moving), "it" if len(face_names) == 1 else "them",
                                            _radius_changes(body, face_names, moving, delta))
    if following:
        listed = ", ".join("%s (R%s)" % (name, _num(r)) for name, r in following)
        if len(following) == 1:
            return ", the fillet %s keeps its radius" % listed
        return ", the fillets %s keep their radius" % listed
    return ""
ZERO_DISTANCE = 1e-9
PLANE_TOL = geometry.TOL


def _element_type(mapped_name):
    name = str(mapped_name or "")
    if "," in name:
        return name.rsplit(",", 1)[1][:1].upper()
    for prefix, code in (("Face", "F"), ("Edge", "E"), ("Vertex", "V")):
        if name.startswith(prefix):
            return code
    return ""


def _is_feature(obj):
    if obj is None or not hasattr(obj, "TypeId") or obj.TypeId == context.BODY_TYPE:
        return False
    try:
        return obj.isDerivedFrom("PartDesign::Feature")
    except Exception:
        return False


def _history_owner(body, face_name):
    try:
        hist = body.getElementHistory(face_name, True, True, False)
    except Exception as exc:
        log("getElementHistory(%s, %s) failed: %s" % (body.Label, face_name, exc))
        return None
    return _walk(hist)


def _is_hd_feature(obj):
    return fillet_feature.is_hd_blend(obj) or offset_face.is_offset_face(obj)


def _feature_owner(feature, face_name):
    try:
        hist = feature.getElementHistory(face_name, True, True, False)
    except Exception as exc:
        log("getElementHistory(%s, %s) failed: %s" % (feature.Label, face_name, exc))
        return feature
    return _walk(hist) or feature


def _see_through(body, face_name, owner):
    face = None
    hops = 0
    while owner is not None and _is_hd_feature(owner) and hops < 64:
        base = getattr(owner, "BaseFeature", None)
        try:
            if base is None or base.Shape.isNull():
                break
        except Exception:
            break
        if face is None:
            face = _local_face(body, face_name)

        twin = offset_face.matching_face(offset_face.plain(base.Shape), face)
        if twin is None:
            break
        owner = _feature_owner(base, twin)
        hops += 1
    return owner


def _walk(hist):
    owner = None
    for entry in hist or ():
        if isinstance(entry, (tuple, list)):
            obj = entry[0]
            mapped = entry[1] if len(entry) > 1 else ""
        else:
            obj, mapped = entry, ""
        if obj is None or not hasattr(obj, "TypeId"):
            continue
        if obj.TypeId == context.BODY_TYPE:
            continue
        if not _is_feature(obj) or _element_type(mapped) != "F":
            break
        owner = obj
        if _is_hd_feature(obj):
            break
    return owner


def _local_face(body, face_name):
    tip = body.Tip
    shape = offset_face.plain(tip.Shape if tip is not None else body.Shape)
    try:
        face = shape.getElement(face_name)
    except Exception:
        face = None
    if face is None or face.isNull() or face.ShapeType != "Face":
        raise HDError("%s has no face %s" % (body.Label, face_name), "Pick a face of the body")
    return face


def _profile_object(feature):
    profile = getattr(feature, "Profile", None)
    if isinstance(profile, (tuple, list)):
        profile = profile[0] if profile else None
    return profile


def _lives_in(sketch, body):
    if sketch is None or body is None:
        return ""
    host = context.body_of(sketch)
    if host is body and sketch.Document is body.Document:
        return ""
    comp = context.component_of(sketch)
    where = " / ".join(o.Label for o in (comp, host) if o is not None) or sketch.Label
    if sketch.Document is not body.Document:
        where += " of %s" % sketch.Document.Label
    return " (drawn in %s)" % where


def _drawn_sketch(feat, face_name):
    profile = _profile_object(feat)
    if profile is None:
        return None, HDError("%s of %s has no profile sketch to edit" % (face_name, feat.Label),
                             "Pull an end face of %s instead" % feat.Label)
    if profile.TypeId == visibility.SKETCH_TYPE:
        return profile, None
    if profile.TypeId not in visibility.BINDER_TYPES:
        return None, HDError(
            "%s of %s is shaped by %s (%s), which is not a sketch"
            % (face_name, feat.Label, profile.Label, profile.TypeId.split("::")[-1]),
            "Pull an end face of %s instead, or edit %s where it was made"
            % (feat.Label, profile.Label))
    sketches = visibility.consumed_sketches(feat)
    if refs.is_static(profile):
        drawn = sketches[0] if sketches else None
        source = ("%s%s" % (drawn.Label, _lives_in(drawn, context.body_of(feat)))) if drawn else profile.Label
        return None, HDError(
            "%s of %s is shaped by %s, a one-time copy of %s that does not follow it"
            % (face_name, feat.Label, profile.Label, source),
            "Pull an end face of %s instead, or reference the sketch again so the copy becomes live"
            % feat.Label)
    if not sketches:
        try:
            target, subs = refs.target_of(profile)
        except Exception:
            target, subs = None, []
        stands_for = ("%s %s" % (target.Label, ", ".join(subs))).strip() if target is not None else "nothing readable"
        return None, HDError(
            "%s of %s is shaped by %s, which stands for %s and not for a sketch"
            % (face_name, feat.Label, profile.Label, stands_for),
            "Pull an end face of %s instead, or edit %s in the body that owns it"
            % (feat.Label, target.Label if target is not None else profile.Label))
    if len(sketches) > 1:
        return None, HDError(
            "%s of %s is shaped by %s, which stands for several sketches (%s)"
            % (face_name, feat.Label, profile.Label, ", ".join(s.Label for s in sketches)),
            "Pull an end face of %s instead, or open the sketch you mean in the tree" % feat.Label)
    return sketches[0], None


def _sketch_frame(feature):
    profile = _profile_object(feature)
    if profile is None:
        return None
    if getattr(profile, "TypeId", "") != visibility.SKETCH_TYPE:
        try:
            plane = geometry.global_shape(profile).findPlane()
        except Exception:
            plane = None
        if plane is not None:
            return App.Vector(plane.Position), App.Vector(plane.Axis).normalize()
    try:
        plc = geometry.global_placement(profile)
    except Exception:
        return None
    return plc.Base, plc.Rotation.multVec(App.Vector(0, 0, 1)).normalize()


def _signed_distance(body, face_name, feature):
    face = geometry.global_shape(body, face_name)
    if not geometry.is_planar(face):
        return None
    frame = _sketch_frame(feature)
    if frame is None:
        return None
    origin, normal = frame
    _, fn = geometry.face_plane(face)
    if abs(abs(fn.dot(normal)) - 1.0) > 1e-6:
        return None
    return (face.CenterOfMass - origin).dot(normal)


def _role(feature, body, face_name):
    if feature is None:
        return None
    if feature.TypeId in RADIUS_FEATURES or fillet_feature.is_hd_fillet(feature):
        return "radius"
    if feature.TypeId in DISTANCE_FEATURES:
        d = _signed_distance(body, face_name, feature)
        if d is None:
            return "sketch"
        if abs(d) < PLANE_TOL:
            return "start"
        return "length"
    return None


def _extent_dir(feature):
    forward = 1.0 if feature.TypeId == "PartDesign::Pad" else -1.0
    return -forward if getattr(feature, "Reversed", False) else forward


def _side_prop(feature, distance):
    return "Length" if (distance or 0.0) * _extent_dir(feature) > 0 else "Length2"


def _offset_prop(sketch):
    if not hasattr(sketch, "AttachmentOffset"):
        return "Placement"
    if str(getattr(sketch, "MapMode", "Deactivated")) in ("", "Deactivated"):
        return "Placement"
    return "AttachmentOffset"


def _shifted(placement, distance):
    base = App.Placement(App.Vector(placement.Base), App.Rotation(placement.Rotation))
    return base.multiply(App.Placement(App.Vector(0, 0, distance), App.Rotation()))


def _other_profile_users(feature, sketch):
    own = _profile_object(feature)
    out = []
    for obj in getattr(sketch, "InList", ()) or ():
        if obj is None or obj is feature or obj is own:
            continue
        if getattr(obj, "TypeId", "") == context.BODY_TYPE:
            continue
        out.append(obj)
    for doc in list(App.listDocuments().values()):
        try:
            binders = refs.all_auto_binders(doc)
        except Exception:
            continue
        for binder in binders:
            try:
                if refs.target_of(binder)[0] is not sketch:
                    continue
                users = list(binder.InList)
            except Exception:
                continue
            for user in users:
                if user is None or user is feature or user in out:
                    continue
                if getattr(user, "TypeId", "") == context.BODY_TYPE:
                    continue
                out.append(user)
    return out


def _profile_to_move(feat, face_name, lead):
    profile = _profile_object(feat)
    if profile is None or not hasattr(profile, "Placement"):
        return None, HDError("%s, and it has no profile that can be moved" % lead,
                             "Pull the other end face of %s" % feat.Label)
    sketch = profile
    if profile.TypeId in visibility.BINDER_TYPES:
        sketch, problem = _drawn_sketch(feat, face_name)
        if problem is not None:
            return None, HDError("%s; %s" % (lead, problem.message), problem.hint)
    others = _other_profile_users(feat, sketch)
    if others:
        return None, HDError("%s, and moving it means moving %s, which %s uses too"
                             % (lead, sketch.Label, ", ".join(o.Label for o in others)),
                             "Pull the other end face of %s, or give %s a sketch of its own"
                             % (feat.Label, feat.Label))
    return sketch, None


def _shift_profile_edits(feat, sketch, shift, new_length):
    prop = _offset_prop(sketch)
    along = 1.0
    frame = _sketch_frame(feat)
    if frame is not None:
        try:
            z = geometry.global_placement(sketch).Rotation.multVec(App.Vector(0, 0, 1))
            along = -1.0 if frame[1].dot(z) < 0 else 1.0
        except Exception:
            along = 1.0
    return [(sketch, prop, _shifted(getattr(sketch, prop), shift * along)), (feat, "Length", new_length)]


def _too_far(face_name, feat, prop, new, limit):
    return HDError("Moving %s that far would make %s %s %.3f mm" % (face_name, feat.Label, prop, new),
                   "%s can move less than %.3f mm that way: use a smaller distance" % (face_name, limit))


def _plain(value):
    if hasattr(value, "Value"):
        return value.Value
    if isinstance(value, App.Placement):
        return App.Placement(App.Vector(value.Base), App.Rotation(value.Rotation))
    return value


_LINK_TYPES = ("App::PropertyLinkSub", "App::PropertyLinkSubList", "App::PropertyLinkSubHidden", "App::PropertyLinkSubListHidden",
               "App::PropertyXLinkSub", "App::PropertyXLinkSubList")
_BROKEN = ("Invalid", "Error")


class _Old(list):
    def __init__(self, edits, doc):
        list.__init__(self, [(obj, prop, _plain(getattr(obj, prop))) for obj, prop, _value in edits])
        self.states = {}
        self.links = []
        for obj in doc.Objects:
            try:
                self.states[obj.Name] = frozenset(obj.State)
            except Exception:
                continue
            for prop in obj.PropertiesList:
                try:
                    if obj.getTypeIdOfProperty(prop) in _LINK_TYPES:
                        self.links.append((obj, prop, getattr(obj, prop)))
                except Exception:
                    continue
        self.touched = set()
        for other in App.listDocuments().values():
            for obj in other.Objects:
                try:
                    if "Touched" in obj.State:
                        self.touched.add((other.Name, obj.Name))
                except Exception:
                    continue


def _recompute(doc, objects=None):
    return doc.recompute(objects) if objects else doc.recompute()


def _restore(doc, old, objects=None):
    for obj, prop, value in old:
        setattr(obj, prop, value)
    _recompute(doc, objects)
    states = getattr(old, "states", None)
    if states:
        broken = set()
        for obj in doc.Objects:
            try:
                if set(obj.State) & set(_BROKEN) and not states.get(obj.Name, frozenset()) & set(_BROKEN):
                    broken.add(obj.Name)
            except Exception:
                continue
        if broken:
            for obj, prop, value in old.links:
                if obj.Name in broken:
                    try:
                        setattr(obj, prop, value)
                    except Exception as exc:
                        log("press pull: %s.%s could not be written back: %s" % (obj.Label, prop, exc))
            _recompute(doc, objects)
            still = [o.Label for o in doc.Objects if o.Name in broken and set(o.State) & set(_BROKEN)]
            if still:
                log("press pull: after putting the edit back %s stay broken" % ", ".join(still))
    touched = getattr(old, "touched", None)
    if objects is not None and touched is not None:
        for other in App.listDocuments().values():
            for obj in other.Objects:
                try:
                    if "Touched" in obj.State and (other.Name, obj.Name) not in touched:
                        obj.purgeTouched()
                except Exception:
                    continue


def _num(value):
    return "%g" % round(float(value), 6)


def _solids(shape):
    try:
        return 0 if shape is None or shape.isNull() else len(shape.Solids)
    except Exception:
        return 0


def _split_refusal(body, before, face_name=None):
    try:
        tip = body.Tip
        after = _solids(tip.Shape if tip is not None else body.Shape)
    except Exception:
        return None
    if after <= max(before, 1):
        return None
    what = "Moving %s that far" % face_name if face_name else "That pull"
    return HDError("%s would cut %s into %d pieces" % (what, body.Label, after),
                   "Use a smaller distance: Press Pull keeps the body in one piece")


def _body_solids(body):
    tip = body.Tip
    return _solids(tip.Shape if tip is not None else body.Shape)


def _apply(doc, body, feature, edits, what, check=None, face_name=None):
    old = _Old(edits, doc)
    before = _body_solids(body)
    for obj, prop, value in edits:
        setattr(obj, prop, value)
    try:
        retry.run(doc, feature)
    except HDError:
        _restore(doc, old)
        raise
    tip = body.Tip
    if tip is not None and tip is not feature and not retry.feature_ok(tip):
        broken = [o.Label for o in body.Group if "Invalid" in o.State or "Error" in o.State]
        _restore(doc, old)
        raise HDError("%s breaks later features: %s" % (what, ", ".join(broken) or tip.Label),
                      "Edit those features first")
    split = _split_refusal(body, before, face_name)
    if split is not None:
        _restore(doc, old)
        raise split
    if check is not None:
        try:
            check()
        except HDError:
            _restore(doc, old)
            raise
    log("press pull %s" % what)
    return old


def owning_feature(body, face_name):
    if not context.is_body(body):
        raise HDError("Press Pull needs a face of a body", "Select a face of a PartDesign body")
    if not face_name or not str(face_name).startswith("Face"):
        raise HDError("Press Pull needs a face, not %r" % (face_name,), "Select a face")
    _local_face(body, face_name)
    feat = _see_through(body, face_name, _history_owner(body, face_name))
    return feat, _role(feat, body, face_name)


def _plan_length(body, face_name, feat, delta=None):
    side = getattr(feat, "SideType", "One side")
    distance = _signed_distance(body, face_name, feat)

    prop = _side_prop(feat, distance) if side == "Two sides" else "Length"
    extent = feat.Type2 if prop == "Length2" else feat.Type
    if extent != "Length":
        return "", HDError(
            "%s of %s runs up to '%s', not to a distance" % (face_name, feat.Label, extent),
            "Set %s's extent to Distance, or move whatever it runs up to" % feat.Label)
    sign = 1.0 if feat.TypeId == "PartDesign::Pad" else -1.0
    if side == "Symmetric":
        sketch, problem = _profile_to_move(
            feat, face_name,
            "%s is an end face of %s, which grows on both sides of its profile" % (face_name, feat.Label))
        if problem is not None:
            return "", problem
        if delta is None:
            return ("moves %s only, the opposite end stays (%s: Length, with %s%s shifted half as far)"
                    % (face_name, feat.Label, sketch.Label, _lives_in(sketch, body)), None)
        old = feat.Length.Value
        towards = 1.0 if (distance or 0.0) > 0 else -1.0
        return ("moves %s only, the opposite end stays (%s: Length %s -> %s, with %s%s shifted %+g mm)"
                % (face_name, feat.Label, _num(old), _num(old + sign * delta), sketch.Label,
                   _lives_in(sketch, body), round(towards * sign * delta / 2.0, 6)),
                _length_problem(body, face_name, feat, "Length", old, old + sign * delta, delta))
    if delta is None:
        return "moves %s (%s: %s)" % (face_name, feat.Label, prop), None
    old = getattr(feat, prop).Value
    return ("moves %s (%s: %s %s -> %s)" % (face_name, feat.Label, prop, _num(old), _num(old + sign * delta)),
            _length_problem(body, face_name, feat, prop, old, old + sign * delta, delta))


def _length_problem(body, face_name, feat, prop, old, new, delta):
    if new <= 0:
        return _too_far(face_name, feat, prop, new, old)
    try:
        _refuse_past_the_far_face(body, face_name, delta)
    except HDError as exc:
        return exc
    return None


def _start_numbers(body, face_name, feat, delta):
    _, face_normal = geometry.face_plane(geometry.global_shape(body, face_name))
    _, normal = _sketch_frame(feat)
    shift = delta * face_normal.dot(normal)
    old_length = feat.Length.Value
    return shift, old_length, old_length - _extent_dir(feat) * shift


def _plan_start(body, face_name, feat, delta=None):
    side = getattr(feat, "SideType", "One side")
    if side != "One side":
        return "", HDError(
            "%s lies on the profile plane of %s, which grows on both sides of it ('%s')"
            % (face_name, feat.Label, side),
            "Pull one of the two end faces of %s instead" % feat.Label)
    if feat.Type != "Length":
        return "", HDError(
            "%s is the start face of %s, whose extent is '%s', so its far end is not held by a length"
            % (face_name, feat.Label, feat.Type),
            "Set %s's extent to Distance, or pull its other end face" % feat.Label)
    sketch, problem = _profile_to_move(feat, face_name, "%s is the start face of %s" % (face_name, feat.Label))
    if problem is not None:
        return "", problem
    if delta is None:
        return ("moves %s, the far end of %s stays (%s: %s%s moves, Length follows)"
                % (face_name, feat.Label, feat.Label, sketch.Label, _lives_in(sketch, body)), None)
    shift, old_length, new_length = _start_numbers(body, face_name, feat, delta)
    return ("moves %s, the far end of %s stays (%s: Length %s -> %s, %s%s moved %+g mm)"
            % (face_name, feat.Label, feat.Label, _num(old_length), _num(new_length), sketch.Label,
               _lives_in(sketch, body), round(shift, 6)),
            _length_problem(body, face_name, feat, "Length", old_length, new_length, delta))


def _offset_plan(body, names, feat, delta, mode, rides=None):
    kind = None
    if len(names) == 1:
        kind = ("%s end face" % rides[0].TypeId.split("::")[-1]) if rides else face_kind(body, names[0], feat)
    merge = merge_plan(body, names, delta, mode)
    what = merge.what(kind, names) if merge is not None else offset_what(kind, names, delta)
    if merge is None or not merge.delta_given or merge.after:
        what += _moves_text(body, names, mode, merge.after[0][1] if merge is not None and merge.after else delta)
    if rides and rides[2]:
        what += " - %s" % rides[2]
    elif rides:
        what += " - editing %s would move %s too" % (rides[0].Label, ", ".join(rides[1]))
    return (merge.feature if merge is not None else feat), "offset", what, None


def _unowned_blend(body, face_name):
    try:
        shape = _tip_shape(body)
        index = offset_face.face_index(face_name)
        if blends.kind(shape.Faces[index - 1]) not in blends.BLEND_KINDS:
            return None
        return blends.blend_of(shape, index)
    except Exception:
        return None


def _blend_plan(body, face_name, feat, info, delta):
    kind = face_kind(body, face_name, feat)
    old = info["radius"]
    if delta is None:
        return feat, "blend", "%s: changes the fillet radius of %s (R%s), adds Offset Face" % (kind, face_name, _num(old)), None
    new = blends.signed_radius(info, delta)
    what = "%s: rounds %s %s (radius %s -> %s), adds Offset Face" % (kind, face_name, "softer" if new > old else "sharper",
                                                                   _num(old), _num(new))
    problem = None
    if new <= offset_face.TOL:
        problem = HDError("Moving %s that far would make its fillet radius %.3f mm" % (face_name, new),
                          "%s can move less than %.3f mm that way: use a smaller distance" % (face_name, old))
    return feat, "blend", what, problem


def _stock_edges(feat):
    base = getattr(feat, "Base", None)
    return [str(name) for name in (base[1] if isinstance(base, (tuple, list)) and len(base) > 1 else [])]


def _stock_fillet_row(feat, face):
    import Part
    base = getattr(feat, "Base", None)
    support = base[0] if isinstance(base, (tuple, list)) and base else getattr(feat, "BaseFeature", None)
    try:
        shape = offset_face.plain(support.Shape)
    except Exception:
        return None
    best = None
    for name in _stock_edges(feat):
        try:
            edge = shape.getElement(name)
            middle = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
            gap = face.distToShape(Part.Vertex(middle))[0]
        except Exception:
            continue
        if best is None or gap < best[0]:
            best = (gap, name)
    return (best[1], float(feat.Radius.Value)) if best is not None else None


def _fillet_convex(body, face_name):
    shape = _tip_shape(body)
    face = shape.getElement(face_name)
    where = offset_face.samples(face, 1)
    if offset_face._kind(face.Surface) in offset_face.RADIUS_KINDS and where:
        return offset_face._radial_sign(face.Surface, where[0][0], where[0][1]) > 0
    info = blends.blend_of(shape, offset_face.face_index(face_name))
    return bool(info and info["convex"])


def _fillet_row(body, feat, face_name):
    face = _local_face(body, face_name)
    convert = False
    if fillet_feature.is_hd_fillet(feat):
        row = _hd_fillet_row(feat, face)
        if row is None:
            raise HDError("%s of %s was not rounded from any of its edges" % (face_name, feat.Label),
                          "Change the radius in the Fillet panel of %s" % feat.Label)
        edge, old = row[0], row[1]
    else:
        row = _stock_fillet_row(feat, face)
        if row is None:
            raise HDError("%s of %s was not rounded from any of its edges" % (face_name, feat.Label),
                          "Change the radius in the Fillet dialog of %s" % feat.Label)
        edge, old = row
        convert = len(_stock_edges(feat)) > 1
        if convert and body.Tip is not feat:
            raise HDError("%s rounds %d edges and features follow it, so %s cannot get its own radius here"
                          % (feat.Label, len(_stock_edges(feat)), edge),
                          "Pick an edge of %s with F (Fillet) to give its edges their own radii, then pull %s again"
                          % (feat.Label, face_name))
    return edge, old, _fillet_convex(body, face_name), convert


def _chamfer_travel(body, feat, face_name):
    import Part
    try:
        index = int(face_name[4:])
        face = offset_face.plain(body.Tip.Shape).Faces[index - 1]
        base, names = feat.Base if feat.Base else (feat.BaseFeature, [])
        base_shape = offset_face.plain(base.Shape)
    except Exception:
        return None
    best = None
    for name in names or ():
        digits = name[len(name.rstrip("0123456789")):]
        if not name.rstrip("0123456789").endswith("Edge") or not digits or not 0 < int(digits) <= len(base_shape.Edges):
            continue
        edge = base_shape.Edges[int(digits) - 1]
        point = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
        try:
            u, v = face.Surface.parameter(point)
            foot = face.Surface.value(u, v)
            normal = face.normalAt(u, v)
            off = face.distToShape(Part.Vertex(foot))[0]
        except Exception:
            continue
        h = (point - foot).Length
        if h > 1e-9 and (best is None or off < best[0]):
            best = (off, h, 1 if (point - foot).dot(normal) > 0 else -1)
    if best is None or best[0] > 1e-3:
        return None
    return best[1], best[2]


def _chamfer_move(body, feat, face_name, delta):
    old = feat.Size.Value
    found = _chamfer_travel(body, feat, face_name)
    if found is None:
        raise HDError("%s is not found on an edge %s chamfers" % (face_name, feat.Label),
                      "Change the size in the Chamfer dialog of %s" % feat.Label)
    h, side = found
    scale = (h - side * delta) / h
    new = old * scale
    two = "Two" in str(getattr(feat, "ChamferType", "")) and hasattr(feat, "Size2")
    old2 = feat.Size2.Value if two else None

    def edits_for(value):
        edits = [(feat, "Size", value)]
        if old2 is not None:
            edits.append((feat, "Size2", old2 * value / old))
        return edits
    return edits_for, old, new, (h if side > 0 else float("inf"))


def _radius_plan(body, face_name, feat, delta):
    if feat.TypeId.endswith("Chamfer"):
        if delta is None:
            return feat, "radius", "moves the chamfer face (%s: Size)" % feat.Label, None
        try:
            _edits, old, new, travel = _chamfer_move(body, feat, face_name, delta)
        except HDError as exc:
            return feat, "radius", "", exc
        what = "moves the chamfer face (%s: Size %s -> %s)" % (feat.Label, _num(old), _num(new))
        return feat, "radius", what, (_too_far(face_name, feat, "Size", new, travel) if new <= 0 else None)
    try:
        edge, old, convex, convert = _fillet_row(body, feat, face_name)
    except HDError as exc:
        return feat, "radius", "", exc
    if delta is None:
        return feat, "radius", "rounds %s (%s: %s radius %s)" % (face_name, feat.Label, edge, _num(old)), None
    new = old - delta if convex else old + delta
    what = "rounds %s %s (%s: %s radius %s -> %s%s)" % (face_name, "softer" if new > old else "sharper", feat.Label, edge,
                                                       _num(old), _num(new), ", converted to a radius per edge" if convert else "")
    problem = _too_far(face_name, feat, "%s radius" % edge, new, old) if new <= 0 else None
    return feat, "radius", what, problem


_DRESS_UPS = ("PartDesign::Fillet", "PartDesign::Chamfer", "PartDesign::Draft", "PartDesign::Thickness")
_UP_TO = ("UpToFirst", "UpToFace", "UpToLast", "UpToShape")
_EXTENT_PROPS = ("Length", "Length2", "Offset", "Offset2", "Type", "Type2", "Reversed", "Midplane", "SideType")
ON_PLANE = 1e-6


def _driving_expression(feat, props=_EXTENT_PROPS):
    try:
        engine = list(feat.ExpressionEngine or [])
    except Exception:
        return None
    for path, expression in engine:
        name = str(path).lstrip(".").split(".")[0]
        if name in props:
            return name, str(expression)
    return None


def _later_objects(body, feat):
    group = list(body.Group)
    try:
        return group[group.index(feat) + 1:]
    except ValueError:
        return []


def _linked_elements(obj):
    out = []
    for prop in obj.PropertiesList:
        try:
            if obj.getTypeIdOfProperty(prop) not in _LINK_TYPES:
                continue
            value = getattr(obj, prop)
        except Exception:
            continue
        for item in (value if isinstance(value, list) else [value]):
            if not isinstance(item, tuple) or len(item) < 2 or item[0] is None:
                continue
            subs = [item[1]] if isinstance(item[1], str) else list(item[1] or [])
            subs = [s for s in subs if s]
            if subs:
                out.append((item[0], subs))
    return out


def _edges_on_surface(shape, names, surface):
    for name in names:
        try:
            edge = shape.getElement(str(name))
            first, last = edge.FirstParameter, edge.LastParameter
            points = [edge.valueAt(first + t * (last - first)) for t in (0.0, 0.5, 1.0)]
            if all(blends._distance(surface, p) <= ON_PLANE for p in points):
                return True
        except Exception:
            continue
    return False


def _riders(body, feat, face_name):
    driven = _driving_expression(feat)
    if driven is not None:
        return [], "%s's %s is driven by an expression (%s), so %s is not edited" % (feat.Label, driven[0], driven[1], feat.Label)
    later = _later_objects(body, feat)
    if not later:
        return [], None
    chain = set([feat.Name] + [o.Name for o in later])
    try:
        surface = _tip_shape(body).getElement(face_name).Surface
    except Exception:
        surface = None
    riders = []

    def add(obj):
        users = []
        if obj.TypeId.startswith("Sketcher::") or obj.TypeId.startswith("PartDesign::Plane") or obj.TypeId.startswith("PartDesign::Line"):
            users = [u.Label for u in obj.InList if u in later and u is not body]
        for label in (users or [obj.Label]):
            if label not in riders:
                riders.append(label)
    for obj in later:
        type_id = getattr(obj, "TypeId", "")
        if type_id in _DRESS_UPS:
            base = getattr(obj, "Base", None)
            if isinstance(base, (tuple, list)) and len(base) > 1 and base[0] is not None and surface is not None:
                if _edges_on_surface(offset_face.plain(base[0].Shape), base[1], surface):
                    add(obj)
            else:
                add(obj)
            continue
        if fillet_feature.is_hd_fillet(obj):
            base = getattr(obj, "BaseFeature", None)
            if base is None or surface is None or _edges_on_surface(
                    offset_face.plain(base.Shape), [row.current for row in fillet_feature.rows(obj) if not row.broken], surface):
                add(obj)
            continue
        if type_id == "PartDesign::FeaturePython" or offset_face.is_offset_face(obj):
            add(obj)
            continue
        try:
            if obj.isDerivedFrom("PartDesign::Transformed"):
                add(obj)
                continue
        except Exception:
            pass
        if getattr(obj, "Type", None) in _UP_TO or getattr(obj, "Type2", None) in _UP_TO:
            add(obj)
            continue
        for linked, _subs in _linked_elements(obj):
            if linked is body or getattr(linked, "Name", None) in chain:
                add(obj)
                break
    return riders, None


def plan(body, face_name, delta=None, mode=MODE_CHAIN):
    feat, role = owning_feature(body, face_name)
    mode = _mode(mode)
    if delta is not None:
        try:
            delta = float(delta)
        except (TypeError, ValueError):
            delta = None
    if role in ("sketch", None) or _made_elsewhere(body, feat):
        blend = _unowned_blend(body, face_name)
        if blend is not None:
            return _blend_plan(body, face_name, feat, blend, delta)
        return _offset_plan(body, [face_name], feat, delta, mode)
    if role == "radius":
        return _radius_plan(body, face_name, feat, delta)
    riders, reason = _riders(body, feat, face_name)
    if riders or reason:
        return _offset_plan(body, [face_name], feat, delta, mode, rides=(feat, riders, reason))
    if role == "length":
        what, problem = _plan_length(body, face_name, feat, delta)
        return feat, role, what, problem
    what, problem = _plan_start(body, face_name, feat, delta)
    return feat, role, what, problem


def _length_edits(body, feat, face_name, delta):
    side = getattr(feat, "SideType", "One side")
    distance = _signed_distance(body, face_name, feat)
    prop = _side_prop(feat, distance) if side == "Two sides" else "Length"

    sign = 1.0 if feat.TypeId == "PartDesign::Pad" else -1.0
    if side == "Symmetric":
        sketch = _profile_to_move(feat, face_name, face_name)[0]
        old = feat.Length.Value
        new = old + sign * delta
        if new <= 0:
            raise _too_far(face_name, feat, "Length", new, old)
        _refuse_past_the_far_face(body, face_name, delta)
        towards = 1.0 if (distance or 0.0) > 0 else -1.0
        shift = towards * sign * delta / 2.0
        return (_shift_profile_edits(feat, sketch, shift, new),
                "%s: Length %.3f -> %.3f with %s moved %+.3f mm, so only %s moves"
                % (feat.Label, old, new, sketch.Label, shift, face_name))
    old = getattr(feat, prop).Value
    new = old + sign * delta
    if new <= 0:
        raise _too_far(face_name, feat, prop, new, old)
    _refuse_past_the_far_face(body, face_name, delta)
    return [(feat, prop, new)], "%s: %s %.3f -> %.3f" % (feat.Label, prop, old, new)


ROOM_TOL = 1e-6


def room_behind(body, face_name):
    import Part
    tip = body.Tip
    try:
        shape = tip.Shape if tip is not None else body.Shape
        face = shape.getElement(face_name)
        if not geometry.is_planar(face):
            return None
        where = offset_face.samples(face, 1)
        if not where:
            return None
        point, normal = where[0]
        length = 2.0 * shape.BoundBox.DiagonalLength + 10.0
        behind = shape.common(face.extrude(normal * -length))
        plane = Part.Plane(point, normal).toShape(-length, length, -length, length)
        nearest = None
        for other in behind.Faces:
            gap = other.distToShape(plane)[0]
            if gap > ROOM_TOL and (nearest is None or gap < nearest):
                nearest = gap
        return nearest
    except Exception as exc:
        log("press pull: no room measured behind %s of %s: %s" % (face_name, body.Label, exc))
        return None


def _refuse_past_the_far_face(body, face_name, delta):
    if delta >= 0:
        return
    room = room_behind(body, face_name)
    if room is None or -delta < room - ROOM_TOL:
        return
    onto = abs(-delta - room) <= ROOM_TOL
    raise HDError("Moving %s that far would take it %s the face across from it, %.3f mm away, and cut through %s"
                  % (face_name, "onto" if onto else "past", room, body.Label),
                  "%s can move less than %.3f mm that way: use a smaller distance" % (face_name, room))


SWEPT_RATIO = 4.0


def _swept_check(body, face_name, delta):
    try:
        tip = body.Tip
        shape = tip.Shape if tip is not None else body.Shape
        expected = shape.getElement(face_name).Area * float(delta)
        before = shape.Volume
    except Exception:
        return lambda: None
    slack = 1e-6 * max(abs(before), 1.0) + 1e-6

    def check():
        try:
            now = body.Tip.Shape.Volume if body.Tip is not None else body.Shape.Volume
        except Exception:
            return None
        change = now - before
        if abs(expected) <= slack or abs(change - expected) <= slack:
            return None
        ratio = change / expected
        if 1.0 / SWEPT_RATIO <= ratio <= SWEPT_RATIO:
            return None
        return HDError("Moving %s that far would change %s by %.3f mm3, where moving that face sweeps about %.3f mm3: "
                       "the kernel does not build it that way" % (face_name, body.Label, change, expected),
                       "Use a smaller distance")
    return check


def _move_end_face(doc, body, feat, face_name, delta):
    edits, what = _length_edits(body, feat, face_name, delta)
    swept = _swept_check(body, face_name, delta)

    def check():
        refusal = swept()
        if refusal is not None:
            raise refusal
    _apply(doc, body, feat, edits, what, check, face_name=face_name)
    return feat, "length"


def _start_edits(body, feat, face_name, delta):
    sketch = _profile_to_move(feat, face_name, face_name)[0]
    shift, old_length, new_length = _start_numbers(body, face_name, feat, delta)
    if new_length <= 0:
        raise _too_far(face_name, feat, "Length", new_length, old_length)
    _refuse_past_the_far_face(body, face_name, delta)
    return (_shift_profile_edits(feat, sketch, shift, new_length),
            "%s: %s moved %+.3f mm along its normal, Length %.3f -> %.3f"
            % (feat.Label, sketch.Label, shift, old_length, new_length))


def _start_bounds_nothing(face_name, feat, volume):
    return HDError(
        "%s of %s sits on its profile plane, but moving that plane leaves the body unchanged "
        "(%.4f mm3 either way)" % (face_name, feat.Label, volume),
        "%s does not bound any material there: pull a face at its other end" % feat.Label)


def _move_start_face(doc, body, feat, face_name, delta):
    edits, what = _start_edits(body, feat, face_name, delta)
    before = body.Shape.Volume
    swept = _swept_check(body, face_name, delta)

    def check():
        if delta and abs(body.Shape.Volume - before) <= PLANE_TOL:
            raise _start_bounds_nothing(face_name, feat, before)
        refusal = swept()
        if refusal is not None:
            raise refusal
    _apply(doc, body, feat, edits, what, check, face_name=face_name)
    return feat, "start"


RADIUS_GROWTH = 3.0


def _rounded_length(feat):
    base = getattr(feat, "BaseFeature", None)
    names = []
    if fillet_feature.is_hd_fillet(feat):
        names = [n for n, _r, _c in fillet_feature.pairs(feat)]
    else:
        link = getattr(feat, "Base", None)
        if isinstance(link, (tuple, list)) and len(link) > 1:
            base = base or link[0]
            names = list(link[1] or [])
    try:
        shape = offset_face.plain(base.Shape)
    except Exception:
        return 0.0
    total = 0.0
    for name in names:
        try:
            element = shape.getElement(str(name))
        except Exception:
            continue
        if element.ShapeType == "Edge":
            total += element.Length
        elif element.ShapeType == "Face":
            total += sum(e.Length for e in element.Edges)
    return total


def _rounding_gone_wrong(feat, old, new, old_volume, new_volume):
    base = getattr(feat, "BaseFeature", None)
    try:
        base_volume = base.Shape.Volume
    except Exception:
        return None
    was = abs(old_volume - base_volume)
    now = abs(new_volume - base_volume)
    length = _rounded_length(feat)
    allowed = max(RADIUS_GROWTH * (new / old) ** 2 * was, 2.0 * length * new * new) + 1e-6 * abs(base_volume) + 1e-6
    if now <= allowed:
        return None
    return abs(new_volume - old_volume), allowed + was


def _radius_edits(body, feat, face_name, delta):
    if feat.TypeId.endswith("Chamfer"):
        edits_for, old, new, travel = _chamfer_move(body, feat, face_name, delta)
        if new <= 0:
            raise _too_far(face_name, feat, "Size", new, travel)
        return edits_for, "%s: Size %.3f -> %.3f" % (feat.Label, old, new), "Size", old, new
    edge, old, convex, convert = _fillet_row(body, feat, face_name)
    new = old - delta if convex else old + delta
    prop = "%s radius" % edge
    if new <= 0:
        raise _too_far(face_name, feat, prop, new, old)
    what = "%s: %s %.3f -> %.3f" % (feat.Label, prop, old, new)
    if fillet_feature.is_hd_fillet(feat):
        from hybriddesign.ops import fillet
        position = fillet._position(feat, edge, now=True)

        def edits_for(value):
            values = fillet._aligned_radii(feat)
            values[position] = value
            return [(feat, "EdgeRadii", values)]
        return edits_for, what, prop, old, new
    if convert:
        return None, what, prop, old, new

    def stock_edits(value):
        return [(feat, "Radius", value)]
    return stock_edits, what, prop, old, new


def _convert_stock(body, feat):
    from hybriddesign.ops import fillet_convert
    try:
        return fillet_convert.convert(body, feat, transaction=False)
    except fillet_convert.NotConvertible as exc:
        raise HDError("%s cannot give one edge its own radius: %s" % (feat.Label, exc.message),
                      "Change the radius of all its edges in the Fillet dialog")


def _stock_preview(body, feat, face_name, delta):
    edge, old, convex, _convert = _fillet_row(body, feat, face_name)
    new = old - delta if convex else old + delta
    if new <= 0:
        raise _too_far(face_name, feat, "%s radius" % edge, new, old)
    support = feat.BaseFeature
    rows = [(fillet_feature.edge_index(name), new if name == edge else old) for name in _stock_edges(feat)]
    support_shape = offset_face.plain(support.Shape)
    built, why = fillet_feature.try_build(support_shape, rows)
    if built is None:
        raise HDError("%s cannot round %s at %s mm: %s" % (feat.Label, edge, _num(new),
                                                          fillet_feature.refusal_text(support_shape, rows, why)),
                      "%s: use a smaller distance" % face_name)
    if len(built.Solids) > max(1, len(feat.Shape.Solids)):
        raise HDError("Moving %s that far would cut %s into %d pieces" % (face_name, body.Label, len(built.Solids)),
                      "Use a smaller distance: Press Pull keeps the body in one piece")
    wrong = _rounding_gone_wrong(feat, old, new, feat.Shape.Volume, built.Volume)
    if wrong is not None:
        raise HDError("Moving %s that far would make %s %s radius %s mm, and the kernel rounds that wrong: the body changes "
                      "by %.3f mm3 where that rounding can change at most %.3f mm3"
                      % (face_name, feat.Label, edge, _num(new), wrong[0], wrong[1]), "Use a smaller distance")
    return blends.without_names(built)


def _rounding_refusal(doc, feat, face_name, edits_for, prop, old, new, old_volume):
    wrong = _rounding_gone_wrong(feat, old, new, old_volume, feat.Shape.Volume)
    if wrong is None:
        return None
    changed, allowed = wrong
    started = time.perf_counter()
    good, bad = old, new
    while abs(bad - good) > offset_face.LIMIT_RESOLUTION and time.perf_counter() - started < offset_face.LIMIT_BUDGET_S:
        middle = (good + bad) / 2.0
        for obj, name, value in edits_for(middle):
            setattr(obj, name, value)
        doc.recompute()
        if retry.feature_ok(feat) and not fillet_feature.error(feat) and \
                _rounding_gone_wrong(feat, old, middle, old_volume, feat.Shape.Volume) is None:
            good = middle
        else:
            bad = middle
    travel = math.floor(abs(good - old) / offset_face.LIMIT_RESOLUTION + 1e-9) * offset_face.LIMIT_RESOLUTION
    return HDError("Moving %s that far would make %s %s %s mm, and the kernel rounds that wrong: the body changes "
                   "by %.3f mm3 where that rounding can change at most %.3f mm3"
                   % (face_name, feat.Label, prop, _num(new), changed, allowed),
                   "%s can move at most %.3f mm that way: use a smaller distance" % (face_name, travel))


def press_pull(body, face_name, delta, mode=MODE_CHAIN):
    try:
        delta = float(delta)
    except (TypeError, ValueError):
        raise HDError("Distance must be a number, not %r" % (delta,))
    feat, role, _what, problem = plan(body, face_name, delta, mode)
    if problem is not None:
        raise problem
    doc = body.Document
    if role == "offset":
        return offset_faces(body, [face_name], delta, mode)
    if role == "blend":
        info = _unowned_blend(body, face_name)
        return offset_faces(body, [face_name], delta, mode, face_radii={face_name: blends.signed_radius(info, delta)})
    if role == "radius":
        if fillet_feature.is_hd_fillet(feat):
            return _grow_hd_fillet(body, feat, face_name, delta)
        edits_for, what, prop, old, new = _radius_edits(body, feat, face_name, delta)
        if edits_for is None:
            return _grow_hd_fillet(body, _convert_stock(body, feat), face_name, delta)
        old_volume = feat.Shape.Volume

        def check():
            refusal = _rounding_refusal(doc, feat, face_name, edits_for, prop, old, new, old_volume)
            if refusal is not None:
                raise refusal
        _apply(doc, body, feat, edits_for(new), what, check, face_name=face_name)
        return feat, "radius"
    if role == "start":
        return _move_start_face(doc, body, feat, face_name, delta)
    return _move_end_face(doc, body, feat, face_name, delta)


def _edits_for_face(body, feat, role, face_name, delta):
    if role == "length":
        edits = _length_edits(body, feat, face_name, delta)[0]
        swept = _swept_check(body, face_name, delta)
        return edits, lambda doc, _old_volume: swept()
    if role == "start":
        edits = _start_edits(body, feat, face_name, delta)[0]
        before = body.Shape.Volume
        swept = _swept_check(body, face_name, delta)

        def check(doc, _old_volume):
            if delta and abs(body.Shape.Volume - before) <= PLANE_TOL:
                return _start_bounds_nothing(face_name, feat, before)
            return swept()
        return edits, check
    edits_for, _what, prop, old, new = _radius_edits(body, feat, face_name, delta)

    def check(doc, old_volume):
        why = ""
        if fillet_feature.is_hd_fillet(feat):
            why = fillet_feature.error(feat) or fillet_feature.change_problem(feat, prop.split(" ")[0], new)
        if why:
            return HDError("%s cannot round the edge of %s at %s mm: %s" % (feat.Label, face_name, _num(new), why),
                           "%s: use a smaller distance" % face_name)
        return _rounding_refusal(doc, feat, face_name, edits_for, prop, old, new, old_volume)
    return edits_for(new), check


class TrialBusy(RuntimeError):
    pass


_TRIALS = [0]
TRIAL_HOOKS = []


def _trial_hooks(starting):
    for hook in list(TRIAL_HOOKS):
        try:
            hook(starting)
        except Exception as exc:
            log("press pull: a trial hook failed: %s" % exc)


def trial_running():
    return _TRIALS[0] > 0


def _suspend_recording():
    try:
        active = App.getActiveTransaction()
    except Exception:
        return None
    if not active:
        return None
    try:
        if any(getattr(d, "HasPendingTransaction", True) for d in App.listDocuments().values()):
            return None
        App.closeActiveTransaction(True)
    except Exception as exc:
        log("press pull: the active transaction was left open for the trial edit: %s" % exc)
        return None
    return active[0]


def _resume_recording(name):
    if name:
        try:
            App.setActiveTransaction(name)
        except Exception as exc:
            log("press pull: the transaction %s could not be opened again: %s" % (name, exc))


def _trial_chain(body, feat, edits):
    group = list(body.Group)
    edited = [obj for obj, _prop, _value in edits]
    positions = [group.index(o) for o in edited + [feat] if o in group]
    objects = group[min(positions):] if positions else []
    for obj in edited:
        if obj not in objects:
            objects.insert(0, obj)
    return objects + [body]


def _trial(body, feat, edits, check=None, face_name=None):
    if _TRIALS[0]:
        raise TrialBusy("a trial edit is already running (asked for %s)" % feat.Label)
    doc = body.Document
    old = _Old(edits, doc)
    old_volume = feat.Shape.Volume
    before = _body_solids(body)
    chain = _trial_chain(body, feat, edits)
    recording = _suspend_recording()
    _TRIALS[0] += 1
    _trial_hooks(True)
    try:
        for obj, prop, value in edits:
            setattr(obj, prop, value)
        recomputed = doc.recompute(chain)
        if not recomputed and any("Touched" in getattr(obj, "State", ()) for obj, _prop, _value in edits):
            raise TrialBusy("the recompute of %s did not run: %s is already recomputing" % (feat.Label, doc.Label))
        tip = body.Tip
        broken = [o for o in (feat, tip) if o is not None and not retry.feature_ok(o)]
        if broken:
            why = ""
            try:
                why = broken[0].getStatusString()
            except Exception:
                pass
            raise HDError("%s does not build that way%s" % (broken[0].Label, (": %s" % why) if why else ""),
                          "Use a smaller distance")
        split = _split_refusal(body, before, face_name)
        if split is not None:
            raise split
        if check is not None:
            refusal = check(doc, old_volume)
            if refusal is not None:
                raise refusal
        return tip.Shape.copy()
    finally:
        try:
            _restore(doc, old, chain)
        finally:
            _TRIALS[0] -= 1
            _resume_recording(recording)
            _trial_hooks(False)


def preview(body, face_names, delta, mode=MODE_CHAIN, changes=None, plan=None):
    if changes is not None:
        changes.clear()
    names = _unique(face_names)
    mode = _mode(mode)
    feat, role, _what, problem = plan if plan is not None else plan_faces(body, names, delta, mode)
    if problem is not None:
        raise problem
    delta = _offset_distance(delta)
    tip = body.Tip

    before = tip.Shape
    if role == "offset":
        merge = merge_plan(body, names, delta, mode)
        if merge is not None:
            base_shape = merge.feature.BaseFeature.Shape
            previous = offset_face.cached_changes(before) if changes is not None else {}
            current = {}
            try:
                if merge.after:
                    after = offset_face.offset_or_explain(base_shape, dict(merge.after), mode, changes=current)
                else:
                    after = base_shape
                    current.update(grow=(), shrink=())
            except offset_face.OffsetRefused as exc:
                raise _refused(exc, body)
            if (changes is not None and previous and "grow" in current
                    and previous["source"].isSame(base_shape)):
                changes.update(source=before, result=after, base=base_shape,
                               previous=previous, current=current)
            return role, before, after
        offsets = dict((offset_face.face_index(name), delta) for name in names)
        try:
            return role, before, offset_face.offset_or_explain(before, offsets, mode, changes=changes)
        except offset_face.OffsetRefused as exc:
            raise _refused(exc, body)
    if role == "blend":
        info = _unowned_blend(body, names[0])
        radii = {offset_face.face_index(names[0]): blends.signed_radius(info, delta)}
        try:
            return role, before, offset_face.offset_or_explain(before, {}, mode, radii)
        except offset_face.OffsetRefused as exc:
            raise _refused(exc, body)
    if role == "radius" and not feat.TypeId.endswith("Chamfer") and not fillet_feature.is_hd_fillet(feat) \
            and len(_stock_edges(feat)) > 1:
        return role, before, _stock_preview(body, feat, names[0], delta)
    edits, check = _edits_for_face(body, feat, role, names[0], delta)
    return role, before, _trial(body, feat, edits, check, names[0])


def preview_edit(feature, face_names, delta, mode=None, changes=None):
    if changes is not None:
        changes.clear()
    base = getattr(feature, "BaseFeature", None)
    if base is None or base.Shape.isNull():
        raise HDError("%s has nothing to offset" % getattr(feature, "Label", feature))
    delta = _offset_distance(delta)
    mode = offset_face.mode_of(feature) if mode is None else _mode(mode)
    before = base.Shape.copy()
    offsets, radii = _edit_inputs(feature, _unique(face_names), delta)
    try:
        return before, offset_face.offset_or_explain(before, offsets, mode, radii, changes)
    except offset_face.OffsetRefused as exc:
        raise _refused(exc, context.body_of(feature))


def _edit_inputs(feature, names, delta):
    kept = offset_face.radii_of(feature)
    offsets, radii = {}, {}
    for name in names:
        index = offset_face.face_index(name)
        if name in kept:
            radii[index] = kept[name]
        else:
            offsets[index] = delta
    return offsets, radii


def _difference(a, b):
    try:
        shape = a.cut(b)
    except Exception:
        return None
    try:
        if shape.isNull() or not shape.Solids or shape.Volume <= 1e-9:
            return None
    except Exception:
        return None
    return shape


def _inside_point(solid):
    for face in sorted(solid.Faces, key=lambda f: -f.Area)[:6]:
        for point, normal in offset_face.samples(face, 4):
            for step in (1e-4, 1e-3, 1e-2):
                q = point - normal * step
                try:
                    if solid.isInside(q, 1e-9, False):
                        return q
                except Exception:
                    return None
    return None


def _differences(after, before):
    import Part
    try:
        fused, _map = before.generalFuse([after])
        join, cut = [], []
        for piece in fused.Solids:
            q = _inside_point(piece)
            if q is None:
                raise ValueError("a fragment with no inside point")
            in_after, in_before = after.isInside(q, 1e-9, False), before.isInside(q, 1e-9, False)
            if in_after and not in_before:
                join.append(piece)
            elif in_before and not in_after:
                cut.append(piece)
        parts = []
        for pieces in (join, cut):
            shape = Part.Compound(pieces) if pieces else None
            parts.append(shape if shape is not None and shape.Volume > 1e-9 else None)
        return parts[0], parts[1]
    except Exception as exc:
        log("press pull: the ghost's general fuse did not sort (%s); two cuts instead" % exc)
        return _difference(after, before), _difference(before, after)


def _checked_delta(shape):
    if shape is None or shape.isNull():
        return None
    if not shape.isValid():
        raise ValueError("invalid swept preview region")
    if not shape.Solids:
        return None
    volume = shape.Volume
    if volume < -1e-9:
        raise ValueError("negative swept preview volume")
    return shape if volume > 1e-9 else None


def _union_delta(pieces):
    pieces = [piece for piece in pieces if piece is not None]
    if not pieces:
        return None
    return _checked_delta(pieces[0].fuse(pieces[1:]) if len(pieces) > 1 else pieces[0])


def _separate_interiors(a, b):
    try:
        first, second = offset_face.exact_box(a, strict=True), offset_face.exact_box(b, strict=True)
    except Exception:
        return False
    return any(high <= other_low or other_high <= low
               for low, high, other_low, other_high in (
                   (first.XMin, first.XMax, second.XMin, second.XMax),
                   (first.YMin, first.YMax, second.YMin, second.YMax),
                   (first.ZMin, first.ZMax, second.ZMin, second.ZMax)))


def _subtract_delta(a, b):
    if a is None:
        return None
    if b is None or _separate_interiors(a, b):
        return a
    return _checked_delta(a.cut(b))


def _swept_differences(before, changes):
    grow, shrink = _union_delta(changes["grow"]), _union_delta(changes["shrink"])
    join = _subtract_delta(grow, before)
    if join is not None and shrink is not None:
        join = _subtract_delta(join, shrink)
    cut = (_checked_delta(shrink.common(before))
           if shrink is not None and not _separate_interiors(shrink, before) else None)
    return join, cut


def _merged_differences(base, previous, current):
    old_join, old_cut = _swept_differences(base, previous)
    new_join, new_cut = _swept_differences(base, current)

    return (_union_delta((_subtract_delta(new_join, old_join), _subtract_delta(old_cut, new_cut))),
            _union_delta((_subtract_delta(old_join, new_join), _subtract_delta(new_cut, old_cut))))


def differences(after, before):
    return _differences(offset_face.plain(after), offset_face.plain(before))


def ghost_parts(frame_owner, before, after, changes=None):
    world = geometry.global_placement(frame_owner)
    try:
        local = App.Placement(frame_owner.Shape.Placement)
    except Exception:
        local = App.Placement()
    placement = world.multiply(local.inverse())
    parts = []

    usable = False
    try:
        usable = (changes is not None and (("grow" in changes and "shrink" in changes)
                                           or ("previous" in changes and "current" in changes))
                  and changes["source"].isSame(before) and changes["result"].isSame(after))
    except Exception:
        pass
    before, after = offset_face.plain(before), offset_face.plain(after)
    if usable:
        try:
            if "previous" in changes:
                join, cut = _merged_differences(offset_face.plain(changes["base"]),
                                                changes["previous"], changes["current"])
            else:
                join, cut = _swept_differences(before, changes)
        except Exception as exc:
            log("press pull: swept preview unavailable (%s); comparing full shapes" % exc)
            join, cut = _differences(after, before)
    else:
        join, cut = _differences(after, before)
    for shape, operation in ((join, "join"), (cut, "cut")):
        if shape is not None:
            parts.append((None, shape, [placement], operation))
    return parts


KIND_BY_TYPE = {
    "PartDesign::Boolean": "Combine face",
    "PartDesign::FeatureBase": "Imported face",
    "PartDesign::AdditivePipe": "Sweep face", "PartDesign::SubtractivePipe": "Sweep face",
    "PartDesign::AdditiveLoft": "Loft face", "PartDesign::SubtractiveLoft": "Loft face",
    "PartDesign::AdditiveHelix": "Coil face", "PartDesign::SubtractiveHelix": "Coil face",
    "PartDesign::Revolution": "Revolve face", "PartDesign::Groove": "Revolve face",
    "PartDesign::LinearPattern": "Pattern face", "PartDesign::PolarPattern": "Pattern face",
    "PartDesign::MultiTransform": "Pattern face", "PartDesign::Mirrored": "Mirror face",
    "PartDesign::Thickness": "Shell face", "PartDesign::Draft": "Draft face",
}


def _unique(names):
    out = []
    for name in names or ():
        if name not in out:
            out.append(name)
    return out


def _made_elsewhere(body, feat):
    if feat is None:
        return False
    try:
        return context.body_of(feat) is not body
    except Exception:
        return False


def face_kind(body, face_name, feat=None):
    if feat is None:
        return "Imported face"
    if _made_elsewhere(body, feat):
        return "Combine face"
    type_id = feat.TypeId
    if type_id == "PartDesign::Pocket":
        return "Pocket wall"
    if type_id in DISTANCE_FEATURES or type_id == "PartDesign::Hole":
        try:
            face = _local_face(body, face_name)
            where = offset_face.samples(face, 1) if geometry.is_cylindrical(face) else []
            hole = bool(where) and offset_face._radial_sign(face.Surface, where[0][0], where[0][1]) < 0
        except Exception:
            hole = False
        if hole:
            return "Hole wall"
        return "Side face" if type_id in DISTANCE_FEATURES else "Hole face"
    if offset_face.is_offset_face(feat):
        return "Offset face"
    if fillet_feature.is_hd_fillet(feat):
        return "Fillet face"
    if type_id in KIND_BY_TYPE:
        return KIND_BY_TYPE[type_id]
    if type_id.startswith(("PartDesign::Additive", "PartDesign::Subtractive")):
        return "Primitive face"
    return "Face of %s" % feat.Label


def offset_what(kind, face_names, delta=None):
    amount = "" if delta is None else ", %+g mm" % round(float(delta), 6)
    if len(face_names) == 1 and kind:
        return "%s: adds Offset Face (%s%s)" % (kind, face_names[0], amount)
    return "%d faces: adds Offset Face (%s%s)" % (len(face_names), ", ".join(face_names), amount)


def plan_faces(body, face_names, delta=None, mode=MODE_CHAIN):
    names = _unique(face_names)
    if not names:
        raise HDError("Press Pull needs a face", "Select a face")
    if len(names) == 1:
        return plan(body, names[0], delta, mode)
    for name in names:
        owning_feature(body, name)
    if delta is not None:
        try:
            delta = float(delta)
        except (TypeError, ValueError):
            delta = None
    return _offset_plan(body, names, None, delta, _mode(mode))


def press_pull_faces(body, face_names, delta, mode=MODE_CHAIN):
    names = _unique(face_names)
    if len(names) == 1:
        return press_pull(body, names[0], delta, mode)
    plan_faces(body, names, delta, mode)
    return offset_faces(body, names, delta, mode)


SOURCE_TOL = 1e-5
SOURCE_ANGLE = 1e-2


class MergePlan(object):
    def __init__(self, feature, now, after, moved, delta_given=True):
        self.feature = feature
        self.now = now
        self.after = after
        self.moved = moved
        self.delta_given = delta_given

    def what(self, kind, names):
        if not self.delta_given:
            text = "changes %s (%s)" % (self.feature.Label, ", ".join("Face%d" % index for index in self.moved))
        elif not self.after:
            text = "removes %s, every face back where it was" % self.feature.Label
        else:
            before = dict(self.now)
            new = dict(self.after)
            text = "changes %s (%s)" % (self.feature.Label, ", ".join(
                "Face%d %s -> %s" % (index, _signed(before.get(index)), _signed(new.get(index, 0.0)) + " mm")
                for index in self.moved))
        if len(names) == 1 and kind:
            return "%s: %s" % (kind, text)
        return "%d faces: %s" % (len(names), text)


def _signed(value):
    return "none" if value is None else "%+g" % round(float(value), 6)


def _source_face(base_shape, moved, face):
    points = offset_face.samples(face, 6)
    if not points:
        return None
    best = None
    import Part
    for index, distance in moved.items():
        base_face = base_shape.Faces[index - 1]
        where = offset_face.samples(base_face, 1)
        if not where:
            continue
        try:
            target = offset_face.offset_surface(base_face, distance, where[0], 3.0 * abs(distance) + 1.0)
            if target is None:
                continue
            gap = 0.0
            for point, normal in points:
                u, v = target.parameter(point)
                if (target.value(u, v) - point).Length > SOURCE_TOL:
                    raise ValueError("off the surface")
                u, v = base_face.Surface.parameter(point)
                if App.Vector(base_face.normalAt(u, v)).getAngle(normal) > SOURCE_ANGLE:
                    raise ValueError("facing the other way")
                gap = max(gap, base_face.distToShape(Part.Vertex(point - normal * distance))[0])
        except Exception:
            continue
        if best is None or gap < best[0]:
            best = (gap, index)
    if best is not None and best[0] <= SOURCE_TOL:
        return best[1], True
    twin = offset_face.matching_face(base_shape, face)
    if twin is not None:
        return offset_face.face_index(twin), False
    if best is not None:
        return best[1], True
    return None


def merge_plan(body, face_names, delta=None, mode=MODE_CHAIN):
    mode = _mode(mode)
    try:
        tip = body.Tip
        if not offset_face.is_offset_face(tip) or offset_face.error(tip):
            return None
        if offset_face.mode_of(tip) != mode or offset_face.radii_of(tip):
            return None
        base = tip.BaseFeature
        if base is None or base.Shape.isNull() or tip.Shape.isNull():
            return None

        picked = offset_face.rows(tip)
        if any(row.broken for row in picked):
            return None
        now = [(offset_face.face_index(row.current), row.distance) for row in picked]
    except Exception:
        return None
    given = delta is not None
    try:
        delta = float(delta) if given else 0.0
    except (TypeError, ValueError):
        delta, given = 0.0, False
    base_shape = offset_face.plain(base.Shape)
    current = dict(now)

    def chain_of(offsets):
        return offset_face.with_tangent_faces(base_shape, offsets) if mode == MODE_CHAIN else dict(offsets)
    try:
        moved = chain_of(current)
        sources = []
        for name in _unique(face_names):
            found = _source_face(base_shape, moved, offset_face.plain(tip.Shape).getElement(name))
            if found is None:
                return None
            sources.append(found)
    except Exception:
        return None
    if not any(was_moved for _index, was_moved in sources):
        return None
    chains = dict((index, set(chain_of({index: 1.0}))) for index in current)
    after = dict(current)
    order = [index for index, _value in now]
    touched = []
    for index, _was_moved in sources:
        roots = [root for root in order if index in chains.get(root, ())] or [index]
        for root in roots:
            if root in touched:
                continue
            touched.append(root)
            after[root] = after.get(root, 0.0) + delta
            if root not in order:
                order.append(root)
    result = [(index, after[index]) for index in order if abs(after[index]) > offset_face.TOL]
    return MergePlan(tip, now, result, touched, given)


def _why_not_built(feature, what):
    blocked = broken.blocked(feature)
    if blocked is not None:
        return HDError(*blocked)
    why = offset_face.error(feature) or ", ".join(feature.State)
    return HDError("%s was refused: %s" % (what, why), "Use a smaller distance")


def _merge_into(body, merge):
    feature = merge.feature
    base = feature.BaseFeature
    if not merge.after:
        label = feature.Label
        context.remove_feature(feature)
        log("press pull: %s removed, every face back where it was" % label)
        return body.Tip, "offset"
    offsets = dict(merge.after)
    try:
        offset_face.offset_or_explain(base.Shape, offsets, offset_face.mode_of(feature))
    except offset_face.OffsetRefused as exc:
        raise _refused(exc, body)
    before = _body_solids(body)
    old = _identity_state(feature) + [(feature, "Distance", feature.Distance.Value)]
    values = [value for _index, value in merge.after]
    own = [0.0] * len(values) if all(abs(value - values[0]) <= offset_face.TOL for value in values) else values

    feature.Distance = values[0]
    offset_face.set_faces(feature, ["Face%d" % index for index, _value in merge.after],
                          own, [0.0] * len(values), shape=base.Shape)
    feature.Document.recompute()
    if not retry.feature_ok(feature):
        why = _why_not_built(feature, feature.Label)
        _restore(feature.Document, old)
        raise why
    split = _split_refusal(body, before)
    if split is not None:
        _restore(feature.Document, old)
        raise split
    log("press pull %s: %s" % (feature.Label, ", ".join("Face%d %+.3f mm" % item for item in merge.after)))
    return feature, "offset"


def _identity_state(feature):
    return [(feature, "Faces", list(feature.Faces)),
            (feature, "FaceDistances", list(feature.FaceDistances)),
            (feature, "FaceRadii", list(getattr(feature, "FaceRadii", []))),
            (feature, "FaceLinks", list(getattr(feature, "FaceLinks", []))),
            (feature, "FaceSigs", list(getattr(feature, "FaceSigs", [])))]


def _offset_distance(delta):
    try:
        delta = float(delta)
    except (TypeError, ValueError):
        raise HDError("Distance must be a number, not %r" % (delta,))
    if abs(delta) < ZERO_DISTANCE:
        raise HDError("Enter a distance other than zero")
    return delta


def _refused(exc, body=None):
    message = exc.message
    label = getattr(body, "Label", None)
    if label:
        message = message.replace("cut the body into", "cut %s into" % label)
    return HDError(message, exc.hint or "Use a smaller distance, or pick other faces")


def offset_faces(body, face_names, delta, mode=MODE_CHAIN, face_radii=None):
    if not context.is_body(body):
        raise HDError("Offset Face needs faces of a body", "Select faces of a PartDesign body")
    names = _unique(face_names)
    if not names:
        raise HDError("Offset Face needs a face", "Select a face")
    delta = _offset_distance(delta)
    mode = _mode(mode)
    by_name = dict((str(name), float(value)) for name, value in (face_radii or {}).items() if float(value) > 0)
    offsets, radii = {}, {}
    for name in names:
        if not str(name).startswith("Face"):
            raise HDError("Press Pull needs a face, not %r" % (name,), "Select a face")
        _local_face(body, name)
        if name in by_name:
            radii[offset_face.face_index(name)] = by_name[name]
        else:
            offsets[offset_face.face_index(name)] = delta
    merge = merge_plan(body, names, delta, mode) if not radii else None
    if merge is not None:
        return _merge_into(body, merge)
    broken.require(body, "Press Pull")
    tip = body.Tip
    try:
        offset_face.offset_or_explain(tip.Shape, offsets, mode, radii)
    except offset_face.OffsetRefused as exc:
        raise _refused(exc, body)
    before = _body_solids(body)
    feature = offset_face.create(body, names, delta, mode=mode, face_radii=[by_name.get(name, 0.0) for name in names])
    problem = None
    if not retry.feature_ok(feature):
        problem = _why_not_built(feature, "Offset Face on %s" % ", ".join(names))
    else:
        problem = _split_refusal(body, before, ", ".join(names))
    if problem is not None:
        context.remove_feature(feature)
        try:
            tip.Visibility = True
        except Exception:
            pass
        raise problem
    log("press pull %s: %s %+.3f mm" % (feature.Label, ", ".join(names), delta))
    return feature, "offset"


def edit_offset_face(feature, face_names, delta, mode=None):
    if not offset_face.is_offset_face(feature):
        raise HDError("%s is not an Offset Face" % getattr(feature, "Label", feature))
    names = _unique(face_names)
    if not names:
        raise HDError("Offset Face needs a face", "Select a face")
    delta = _offset_distance(delta)
    mode = offset_face.mode_of(feature) if mode is None else _mode(mode)
    base = feature.BaseFeature
    if base is None or base.Shape.isNull():
        raise HDError("%s has nothing to offset" % feature.Label)
    count = len(base.Shape.Faces)
    for name in names:
        try:
            index = offset_face.face_index(name)
        except ValueError:
            raise HDError("Press Pull needs a face, not %r" % (name,), "Select a face")
        if index > count:
            raise HDError("%s is not a face of %s (it has %d faces)" % (name, base.Label, count), "Pick the faces again")
    offsets, radii = _edit_inputs(feature, names, delta)
    kept = offset_face.radii_of(feature)
    body = context.body_of(feature)
    try:
        offset_face.offset_or_explain(base.Shape, offsets, mode, radii)
    except offset_face.OffsetRefused as exc:
        raise _refused(exc, body)
    before = _body_solids(body) if body is not None else 0
    old = _identity_state(feature) + [(feature, "Fillets", offset_face.mode_of(feature)),
                                      (feature, "Distance", feature.Distance.Value)]
    feature.Fillets = mode
    feature.Distance = delta
    offset_face.set_faces(feature, names, [0.0] * len(names),
                          [kept.get(name, 0.0) for name in names], shape=base.Shape)
    feature.Document.recompute()
    if not retry.feature_ok(feature):
        raise _why_not_built(feature, feature.Label)
    split = _split_refusal(body, before) if body is not None else None
    if split is not None:
        _restore(feature.Document, old)
        raise split
    return feature


def _hd_fillet_row(feature, face):
    base = getattr(feature, "BaseFeature", None)
    try:
        shape = base.Shape
    except Exception:
        return None
    best = None
    for name, radius, common in fillet_feature.pairs(feature):
        try:
            edge = shape.Edges[fillet_feature.edge_index(name) - 1]
            middle = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
            import Part
            gap = face.distToShape(Part.Vertex(middle))[0]
        except Exception:
            continue
        if best is None or gap < best[0]:
            best = (gap, (name, radius, common))
    return best[1] if best is not None else None


def _grow_hd_fillet(body, feat, face_name, delta):
    from hybriddesign.ops import fillet
    edge = _hd_fillet_row(feat, _local_face(body, face_name))[0]
    edits_for, _what, prop, old, new = _radius_edits(body, feat, face_name, delta)
    doc = body.Document
    old_volume = feat.Shape.Volume
    before = _body_solids(body)
    previous = _Old(edits_for(new), doc)
    for obj, name, value in edits_for(new):
        setattr(obj, name, value)
    fillet._recompute(feat)
    tip = body.Tip

    why = fillet_feature.error(feat) or fillet_feature.change_problem(feat, edge, new)
    if why or not retry.feature_ok(feat) or (tip is not None and tip is not feat and not retry.feature_ok(tip)):
        _restore(doc, previous)
        raise HDError("%s cannot round %s at %s mm: %s" % (feat.Label, edge, _num(new), why or "a later feature breaks"),
                      "%s: use a smaller distance" % face_name)
    refusal = _split_refusal(body, before, face_name) or \
        _rounding_refusal(doc, feat, face_name, edits_for, prop, old, new, old_volume)
    if refusal is not None:
        _restore(doc, previous)
        raise refusal
    log("press pull %s: %s %.3f -> %.3f" % (feat.Label, prop, old, new))
    return feat, "radius"
