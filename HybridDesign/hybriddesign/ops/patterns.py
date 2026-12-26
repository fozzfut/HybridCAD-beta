# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Rectangular Pattern, Circular Pattern and Mirror, on top of PartDesign's Transformed features."""
import json

import FreeCAD as App
import Part

from hybriddesign import HDError, log, warn
from hybriddesign.ops import context, refs, retry, geometry, construct, solids, feature_pick, group_hooks, refusal

ADDSUB_TYPE = "PartDesign::FeatureAddSub"
MODES = {"spacing": "Spacing", "extent": "Extent"}
ORIGIN_ROLES = {"X": "X_Axis", "Y": "Y_Axis", "Z": "Z_Axis", "XY": "XY_Plane", "XZ": "XZ_Plane", "YZ": "YZ_Plane"}
TOL = 1e-6


def origin_feature(body, role):
    full = ORIGIN_ROLES.get(role, role)
    for f in body.Origin.OriginFeatures:
        if f.Role == full:
            return f
    raise HDError("Body %s has no origin feature %s" % (body.Label, role))


def _as_list(features):
    if features is None:
        return []
    if hasattr(features, "TypeId"):
        return [features]
    return [f for f in features if f is not None]


def owner_body(features):
    feats = _as_list(features)
    if not feats:
        raise HDError("Pick at least one feature to pattern")
    body = None
    for f in feats:
        if not f.isDerivedFrom(ADDSUB_TYPE):
            raise HDError("%s cannot be patterned (only Pad, Pocket, Hole and other additive/subtractive features)"
                          % f.Label, "Pick the feature, not a sketch, datum or pattern")
        b = context.body_of(f)
        if b is None:
            raise HDError("%s is not inside a body" % f.Label)
        if body is None:
            body = b
        elif b is not body:
            raise HDError("Features of several bodies cannot share one pattern (%s, %s)" % (body.Label, b.Label),
                          "Activate one body and pick its features")
    return body


def _ref_parts(ref):
    if isinstance(ref, (tuple, list)):
        obj, sub = ref[0], (ref[1] if len(ref) > 1 else "")
        if isinstance(sub, (list, tuple)):
            sub = sub[0] if sub else ""
        return obj, sub or ""
    return ref, ""


def _resolve(body, ref, make_face=None):
    obj, sub = _ref_parts(ref)
    if obj is None or not hasattr(obj, "TypeId"):
        raise HDError("A reference object is required")
    return refs.resolve(body, obj, [sub] if sub else [], make_face=make_face)


def _link_sub(resolved):
    return (resolved.obj, resolved.subs or [""])


def _count(count, what="count"):
    try:
        n = int(count)
    except (TypeError, ValueError):
        raise HDError("%s must be an integer, not %r" % (what, count))
    if n < 1 or float(count) != n:
        raise HDError("%s must be a whole number of at least 1, not %r" % (what, count))
    return n


def _vector_axis(body, vec, prefix="Axis"):
    v = App.Vector(vec)
    if v.Length < TOL:
        raise HDError("Direction vector must not be zero")
    v.normalize()
    for role, axis in (("X", App.Vector(1, 0, 0)), ("Y", App.Vector(0, 1, 0)), ("Z", App.Vector(0, 0, 1))):
        if abs(abs(v.dot(axis)) - 1.0) < TOL:
            return origin_feature(body, role)
    line = body.newObject("PartDesign::Line", "Line")
    line.Label = context.next_label(body.Document, prefix)
    line.MapMode = "Deactivated"
    line.Placement = App.Placement(App.Vector(0, 0, 0), App.Rotation(App.Vector(0, 0, 1), v))
    line.Visibility = False
    body.Document.recompute([line])
    return line


def _outward_normal(face):
    u, v = face.Surface.parameter(face.CenterOfMass)
    return App.Vector(face.normalAt(u, v)).normalize()


def _face_reversed(obj, sub):
    face = geometry.global_shape(obj, sub)
    if face.ShapeType != "Face":
        raise HDError("%s of %s is not a face" % (sub, obj.Label))
    if not geometry.is_planar(face):
        raise HDError("Direction face must be flat", "Pick a flat face, an edge or an axis")
    return App.Vector(face.Surface.Axis).dot(_outward_normal(face)) < 0


def _vector_direction(body, vec):
    axis = _vector_axis(body, vec)
    along = geometry.global_placement(body).Rotation.multVec(App.Vector(vec))
    return (axis, [""]), world_direction(axis).dot(along) < 0


def _whole_direction_sub(obj):
    if obj is None or not hasattr(obj, "isDerivedFrom") or obj.TypeId in ("App::Line", "PartDesign::Line"):
        return ""
    if obj.isDerivedFrom("Part::Part2DObject"):
        return sketch_direction_sub(obj)
    shape = getattr(obj, "Shape", None)
    edges = list(shape.Edges) if shape is not None and not shape.isNull() else []
    return "Edge1" if len(edges) == 1 and geometry.is_straight(edges[0]) else ""


def _direction(body, ref):
    if isinstance(ref, App.Vector):
        return _vector_direction(body, ref)
    obj, sub = _ref_parts(ref)
    whole = "" if sub else _whole_direction_sub(obj)
    if whole == "N_Axis":
        if context.is_inside(body, obj):
            return (obj, [whole]), False
        normal = geometry.global_placement(body).Rotation.inverted().multVec(world_direction(obj))
        return _vector_direction(body, normal)
    if whole:
        ref = (obj, whole)
    r = _resolve(body, ref, make_face=False)
    rev = _face_reversed(r.obj, r.sub) if r.sub.startswith("Face") else False
    return _link_sub(r), rev


def _axis(body, ref):
    if isinstance(ref, App.Vector):
        return (_vector_axis(body, ref), [""])
    obj, sub = _ref_parts(ref)
    if sub.startswith("Face"):
        obj, subs = refs.normalize(obj, [sub])
        face = geometry.global_shape(obj, subs[0])
        if geometry.is_cylindrical(face):
            sub = construct.circular_edge_of_face(obj, subs[0])
            return _link_sub(refs.resolve(body, obj, [sub], make_face=False))
        raise HDError("Axis face must be cylindrical", "Pick a round face, an edge or an axis")
    return _link_sub(_resolve(body, ref, make_face=False))


class Held(object):
    __slots__ = ("point", "direction")

    def __init__(self, point, direction):
        self.point, self.direction = App.Vector(point), _unit(direction)


SKETCH_AXES = {"H_Axis": App.Vector(1, 0, 0), "V_Axis": App.Vector(0, 1, 0), "N_Axis": App.Vector(0, 0, 1)}


def _sketch_axis(ref):
    obj, sub = _ref_parts(ref)
    if sub not in SKETCH_AXES or not obj.isDerivedFrom("Part::Part2DObject"):
        return None
    world = geometry.global_placement(obj)
    return App.Vector(world.Base), _unit(world.Rotation.multVec(SKETCH_AXES[sub]))


def _plane_world(ref):
    if isinstance(ref, Held):
        return App.Vector(ref.point), App.Vector(ref.direction)
    obj, sub = _ref_parts(ref)
    if sub in ("H_Axis", "V_Axis") and obj.isDerivedFrom("Part::Part2DObject"):
        return _sketch_axis((obj, "V_Axis" if sub == "H_Axis" else "H_Axis"))
    if sub:
        obj, subs = refs.normalize(obj, [sub])
        face = geometry.global_shape(obj, subs[0])
        if face.ShapeType != "Face":
            raise HDError("%s of %s is not a face" % (subs[0], obj.Label))
        if not geometry.is_planar(face):
            raise HDError("Mirror plane face must be flat", "Pick a flat face or a plane")
        return App.Vector(face.CenterOfMass), _outward_normal(face)
    plc = geometry.global_placement(obj)
    return App.Vector(plc.Base), plc.Rotation.multVec(App.Vector(0, 0, 1))


def _new_transformed(body, type_id, prefix, name):
    from hybriddesign.ops import broken
    broken.require(body, "Mirror" if prefix == "Mirror" else "Pattern")
    doc = body.Document
    label = name or context.next_label(doc, prefix)
    prev_tip = body.Tip
    f = body.newObject(type_id, type_id.split("::")[1])
    f.Label = label
    body.Tip = f
    return f, prev_tip


def _discard(body, f, prev_tip):
    doc = body.Document
    try:
        body.Tip = prev_tip
    except Exception:
        pass
    try:
        doc.removeObject(f.Name)
    except Exception:
        pass
    doc.recompute()


def _finish(body, f, prev_tip, what, configure):
    doc = body.Document
    try:
        configure(f)
        retry.run(doc, f)
    except HDError as exc:
        _discard(body, f, prev_tip)
        raise HDError("%s failed: %s" % (what, exc.message),
                      exc.hint or "Check that every copy stays inside the body and the direction is right")
    except Exception as exc:
        _discard(body, f, prev_tip)
        raise HDError("%s failed: %s" % (what, exc))
    log("%s %s in %s" % (what, f.Label, body.Label))
    return f


def _check_spacing(spacing, count, what="spacing"):
    try:
        spacing = float(spacing)
    except (TypeError, ValueError):
        raise HDError("%s must be a number, not %r" % (what, spacing))
    if count > 1 and abs(spacing) < TOL:
        raise HDError("%s must be non-zero for %d occurrences" % (what, count))
    return spacing


def _checked_angle(angle):
    angle = float(angle)
    if abs(angle) < TOL or abs(angle) > 360.0 + TOL:
        raise HDError("Angle must be between 0 and 360 degrees, not %r" % angle)
    return angle


def _apply_linear(f, suffix, mode, spacing, count, reversed_dir):
    setattr(f, "Mode" + suffix, MODES[mode])
    if mode == "spacing":
        setattr(f, "Offset" + suffix, abs(spacing))
    else:
        setattr(f, "Length" + suffix, abs(spacing))
    setattr(f, "Occurrences" + suffix, count)
    setattr(f, "Spacings" + suffix, [-1.0] * max(count - 1, 1))
    setattr(f, "Reversed" + suffix, bool(reversed_dir) != (spacing < 0))


def linear_offsets(count, distance, mode="spacing", symmetric=False):
    n = _count(count, "count")
    d = float(distance)
    if n == 1:
        return [0.0]
    if symmetric:
        below = (n - 1) // 2
        above = n - 1 - below
        step = d if mode == "spacing" else d / above
        return [k * step for k in range(-below, above + 1)]
    step = d if mode == "spacing" else d / (n - 1)
    return [k * step for k in range(n)]


def circular_angles(count, angle=360.0, symmetric=False):
    n = _count(count, "count")
    a = float(angle)
    if n == 1:
        return [0.0]
    step = a / n if abs(abs(a) - 360.0) < TOL else a / (n - 1)
    if symmetric:
        above = (n - 1) // 2
        below = n - 1 - above
        return [k * step for k in range(-below, above + 1)]
    return [k * step for k in range(n)]


PARALLEL_MESSAGE = "Direction 2 is parallel to direction 1"
NO_DIRECTION2_MESSAGE = "Pick direction 2"


PARALLEL_SINE = 1e-3


def check_not_parallel(d1, d2):
    if d1 is None or d2 is None:
        return
    a, b = App.Vector(d1), App.Vector(d2)
    if a.Length < TOL or b.Length < TOL:
        return
    if a.cross(b).Length < PARALLEL_SINE * a.Length * b.Length:
        raise HDError(PARALLEL_MESSAGE, "Pick a direction 2 across the first")


def readable_direction(ref):
    try:
        return world_direction(ref)
    except HDError:
        return None


def sketch_direction_sub(sketch):
    shape = getattr(sketch, "Shape", None)
    edges = list(shape.Edges) if shape is not None and not shape.isNull() else []
    if len(edges) == 1 and geometry.is_straight(edges[0]):
        return "Edge1"
    return "N_Axis"


LARGE_GRID = 1000


def instances_warning(n1, n2=1):
    total = int(n1) * int(n2)
    if total <= LARGE_GRID:
        return None
    return "Many copies: %d - the recompute will take long" % total


def _apply_symmetric(f, suffix, offsets, reversed_dir):
    order = [0.0] + [o for o in offsets if abs(o) > TOL]
    steps = [b - a for a, b in zip(order, order[1:])]
    pitch = min([abs(s) for s in steps] or [1.0])
    gaps = [round(s / pitch) for s in steps]
    setattr(f, "Mode" + suffix, "Spacing")
    setattr(f, "Offset" + suffix, pitch)
    setattr(f, "Occurrences" + suffix, len(order))
    setattr(f, "Spacings" + suffix, [g * pitch * (1.0 + 1e-12 if g < 0 else 1.0) for g in gaps] or [-1.0])
    setattr(f, "Reversed" + suffix, bool(reversed_dir))
    if gaps:
        own = ".Offset%s.Value" % suffix
        f.setExpression("Spacings" + suffix, "list(%s)" % "; ".join(
            own if g == 1 else "%s * %s" % (g if g > 0 else "%d.000000000001" % g, own) for g in gaps))


def _configure_linear(f, link1, rev1, n1, spacing, link2, rev2, n2, spacing2, mode, symmetric, symmetric2):
    f.Direction = link1
    if symmetric:
        _apply_symmetric(f, "", linear_offsets(n1, spacing, mode, True), rev1)
    else:
        _apply_linear(f, "", mode, spacing, n1, rev1)
    if link2 is not None:
        f.Direction2 = link2
        if symmetric2:
            _apply_symmetric(f, "2", linear_offsets(n2, spacing2, mode, True), rev2)
        else:
            _apply_linear(f, "2", mode, spacing2, n2, rev2)
    else:
        f.Occurrences2 = 1


def _configure_polar(f, link, n, angle, symmetric):
    f.Axis = link
    if symmetric:
        _apply_symmetric(f, "", circular_angles(n, angle, True), False)
        return
    f.Mode = "Extent"
    f.Angle = abs(angle)
    f.Occurrences = n
    f.Spacings = [-1.0] * max(n - 1, 1)
    f.Reversed = angle < 0


def _one_group(features):
    feats = _as_list(features)
    groups = [f for f in feats if feature_pick.is_group(f)]
    if not groups:
        return None
    if len(feats) != 1:
        raise HDError("A pattern of a pattern takes one group as a whole",
                      "Remove the single features or pick one group")
    return groups[0]


def rectangular(features, direction_ref, count, spacing, *, count2=1, direction2_ref=None, spacing2=0.0,
                mode="spacing", symmetric=False, symmetric2=False, combine=False, name=None):
    if mode not in MODES:
        raise HDError("mode must be 'spacing' or 'extent'")
    if _all_bodies(features):
        return rectangular_bodies(features, direction_ref, count, spacing, count2=count2,
                                  direction2_ref=direction2_ref, spacing2=spacing2, mode=mode,
                                  symmetric=symmetric, symmetric2=symmetric2, combine=combine, name=name)
    if combine:
        raise HDError("Combine applies to a pattern of bodies", "Pattern the bodies, or leave Combine off")
    group = _one_group(features)
    if group is not None:
        return pattern_group(group, "rectangular", direction_ref, count, spacing, mode=mode, symmetric=symmetric,
                             count2=count2, direction2_ref=direction2_ref, spacing2=spacing2, symmetric2=symmetric2,
                             name=name)
    feats = _as_list(features)
    body = owner_body(feats)
    n1 = _count(count, "count")
    n2 = _count(count2, "count2")
    spacing = _check_spacing(spacing, n1)
    spacing2 = _check_spacing(spacing2, n2, "spacing2")
    if n2 > 1 and direction2_ref is None:
        raise HDError(NO_DIRECTION2_MESSAGE, "Quantity 2 is more than 1 - it needs direction 2")
    if n2 > 1:
        check_not_parallel(readable_direction(direction_ref), readable_direction(direction2_ref))
    link1, rev1 = _direction(body, direction_ref)
    link2, rev2 = _direction(body, direction2_ref) if n2 > 1 else (None, False)
    f, prev = _new_transformed(body, "PartDesign::LinearPattern", "RectangularPattern", name)

    def configure(f):
        f.Originals = feats
        _configure_linear(f, link1, rev1, n1, spacing, link2, rev2, n2, spacing2, mode, symmetric, symmetric2)

    return _finish(body, f, prev, "rectangular pattern", configure)


def circular(features, axis_ref, count, angle=360.0, *, symmetric=False, combine=False, name=None):
    if _all_bodies(features):
        return circular_bodies(features, axis_ref, count, angle, symmetric=symmetric, combine=combine, name=name)
    if combine:
        raise HDError("Combine applies to a pattern of bodies", "Pattern the bodies, or leave Combine off")
    group = _one_group(features)
    if group is not None:
        return pattern_group(group, "circular", axis_ref, count, angle, symmetric=symmetric, name=name)
    feats = _as_list(features)
    body = owner_body(feats)
    n = _count(count, "count")
    angle = _checked_angle(angle)
    link = _axis(body, axis_ref)
    f, prev = _new_transformed(body, "PartDesign::PolarPattern", "CircularPattern", name)

    def configure(f):
        f.Originals = feats
        _configure_polar(f, link, n, angle, symmetric)

    return _finish(body, f, prev, "circular pattern", configure)


def _mirror_plane(body, plane_ref):
    r = _resolve(body, plane_ref)
    if r.sub.startswith("Face"):
        if not geometry.is_planar(geometry.global_shape(r.obj, r.sub)):
            raise HDError("Mirror plane face must be flat", "Pick a flat face or a plane")
    elif r.sub and not r.sub.endswith("Axis"):
        raise HDError("Mirror plane must be a face or a plane, not %s" % r.sub)
    return r


def mirror_features(features, plane_ref, *, name=None):
    group = _one_group(features)
    if group is not None:
        return pattern_group(group, "mirror", plane_ref, name=name)
    feats = _as_list(features)
    body = owner_body(feats)
    r = _mirror_plane(body, plane_ref)
    f, prev = _new_transformed(body, "PartDesign::Mirrored", "Mirror", name)

    def configure(f):
        f.Originals = feats
        f.MirrorPlane = _link_sub(r)

    return _finish(body, f, prev, "mirror", configure)


GROUP_SOURCE = feature_pick.GROUP_SOURCE
group_steps = feature_pick.group_steps
STEP_LINKS = {"PartDesign::LinearPattern": ("Direction", "Direction2"),
              "PartDesign::PolarPattern": ("Axis",),
              "PartDesign::Mirrored": ("MirrorPlane",)}


STEP_VALUES = {"PartDesign::LinearPattern": ("Mode", "Length", "Offset", "Occurrences", "Reversed", "Spacings",
                                             "SpacingPattern",
                                             "Mode2", "Length2", "Offset2", "Occurrences2", "Reversed2", "Spacings2",
                                             "SpacingPattern2"),
               "PartDesign::PolarPattern": ("Mode", "Angle", "Offset", "Occurrences", "Reversed", "Spacings",
                                            "SpacingPattern"),
               "PartDesign::Mirrored": ()}
GROUP_PREFIX = {"rectangular": "RectangularPattern", "circular": "CircularPattern", "mirror": "Mirror"}


def _copy_step(body, source):
    if source.TypeId not in STEP_LINKS:
        raise HDError("%s cannot be repeated as a pattern step (%s)" % (source.Label, source.TypeId))
    step = body.newObject(source.TypeId, source.TypeId.split("::")[1])
    try:
        for prop in STEP_LINKS[source.TypeId]:
            value = getattr(source, prop, None)
            if value is not None and prop in step.PropertiesList:
                setattr(step, prop, value)
        for prop in STEP_VALUES[source.TypeId]:
            if prop in source.PropertiesList:
                step.setExpression(prop, "%s.%s" % (source.Name, prop))
        step.addProperty("App::PropertyLink", GROUP_SOURCE, "HybridDesign",
                         "The pattern step this step repeats; HybridDesign keeps its references equal")
        setattr(step, GROUP_SOURCE, source)
        step.Visibility = False
    except Exception:
        try:
            body.Document.removeObject(step.Name)
        except Exception:
            pass
        raise
    return step


def _new_step(body, kind, ref, count, value, mode, symmetric, count2, ref2, value2, symmetric2):
    if kind == "rectangular":
        if mode not in MODES:
            raise HDError("mode must be 'spacing' or 'extent'")
        n1, n2 = _count(count, "count"), _count(count2, "count2")
        value = _check_spacing(value, n1)
        value2 = _check_spacing(value2, n2, "spacing2")
        link1, rev1 = _direction(body, ref)
        link2, rev2 = _direction(body, ref2) if n2 > 1 else (None, False)
        type_id = "PartDesign::LinearPattern"

        def configure(step):
            _configure_linear(step, link1, rev1, n1, value, link2, rev2, n2, value2, mode, symmetric, symmetric2)
    elif kind == "circular":
        n = _count(count, "count")
        angle = _checked_angle(value)
        link = _axis(body, ref)
        type_id = "PartDesign::PolarPattern"

        def configure(step):
            _configure_polar(step, link, n, angle, symmetric)
    elif kind == "mirror":
        r = _mirror_plane(body, ref)
        type_id = "PartDesign::Mirrored"

        def configure(step):
            step.MirrorPlane = _link_sub(r)
    else:
        raise HDError("No %s pattern of a group" % kind)
    step = body.newObject(type_id, type_id.split("::")[1])
    try:
        configure(step)
        step.Visibility = False
    except Exception:
        try:
            body.Document.removeObject(step.Name)
        except Exception:
            pass
        raise
    return step


def _remove_made(body, made, prev_tip, names_before=None):
    doc = body.Document
    try:
        body.Tip = prev_tip
    except Exception:
        pass
    made = list(made)
    if names_before is not None:
        made += [o for o in doc.Objects if o.Name not in names_before and o not in made]
        order = {o.Name: i for i, o in enumerate(doc.Objects)}
        made.sort(key=lambda o: order.get(o.Name, -1))
    for obj in reversed(made):
        try:
            doc.removeObject(obj.Name)
        except Exception:
            pass
    doc.recompute()


def pattern_group(group, kind, ref, count=2, value=0.0, *, mode="spacing", symmetric=False, count2=1,
                  direction2_ref=None, spacing2=0.0, symmetric2=False, name=None):
    if not feature_pick.is_group(group):
        owner = feature_pick.step_owner(group)
        if owner is not None:
            raise HDError("%s is a step of the pattern %s: pick the pattern itself" % (group.Label, owner.Label))
        raise HDError("%s is not a pattern" % group.Label)
    if kind not in GROUP_PREFIX:
        raise HDError("No %s pattern of a group" % kind)
    body = context.body_of(group)
    if kind == "rectangular" and _count(count2, "count2") > 1:
        if direction2_ref is None:
            raise HDError("count2 > 1 needs direction2_ref")
        check_not_parallel(readable_direction(ref), readable_direction(direction2_ref))

    for s in group_steps(group):
        if s.TypeId not in STEP_LINKS:
            raise HDError("The pattern of the group %s was not built: %s cannot be repeated as a pattern step (%s)"
                          % (group.Label, s.Label, s.TypeId),
                          "A pattern of linear, polar and mirror steps can be repeated")
    from hybriddesign.ops import broken
    broken.require(body, "Mirror" if kind == "mirror" else "Pattern")
    doc = body.Document
    prev_tip = body.Tip
    names_before = set(o.Name for o in doc.Objects)
    made = []
    try:
        mt = body.newObject("PartDesign::MultiTransform", "MultiTransform")
        made.append(mt)
        mt.Originals = list(group.Originals)
        steps = []
        for s in group_steps(group):
            steps.append(_copy_step(body, s))
            made.append(steps[-1])
        new = _new_step(body, kind, ref, count, value, mode, symmetric, count2, direction2_ref, spacing2, symmetric2)
        made.append(new)
        mt.Label = name or context.next_label(doc, GROUP_PREFIX[kind])
        mt.Transformations = steps + [new]
        body.Tip = mt
        retry.run(doc, mt)
    except HDError as exc:
        _remove_made(body, made, prev_tip, names_before)
        raise HDError("The pattern of the group %s was not built: %s" % (group.Label, exc.message),
                      exc.hint or "Check that the copies stay on the part and the direction is right")
    except Exception as exc:
        _remove_made(body, made, prev_tip, names_before)
        raise HDError("The pattern of the group %s was not built: %s" % (group.Label, exc))
    for hook in list(GROUP_MADE_HOOKS):
        try:
            hook(doc)
        except Exception as exc:
            log("group hook %r failed: %s" % (hook, exc))
    log("pattern of %s -> %s (%d steps)" % (group.Label, mt.Label, len(steps) + 1))
    return mt


GROUP_MADE_HOOKS = group_hooks.GROUP_MADE


def release_group(source):
    released = []
    for step in list(getattr(source, "InList", []) or []):
        if GROUP_SOURCE not in getattr(step, "PropertiesList", []) or getattr(step, GROUP_SOURCE) is not source:
            continue
        for prop, _expression in list(step.ExpressionEngine):
            step.setExpression(prop, None)
        setattr(step, GROUP_SOURCE, None)
        released.append(step)
    if released:
        log("%s deleted: %d group step(s) keep their numbers" % (source.Label, len(released)))
    return released


def _link_value(value):
    if not value:
        return None
    obj, subs = value[0], value[1] if len(value) > 1 else []
    return (getattr(obj, "Name", None), tuple(subs if isinstance(subs, (list, tuple)) else [subs]))


def copies_of(source):
    return [step for step in list(getattr(source, "InList", []) or [])
            if GROUP_SOURCE in step.PropertiesList and getattr(step, GROUP_SOURCE) is source]


def source_group(step):
    owner = feature_pick.step_owner(step)
    if owner is not None:
        return owner
    return step if feature_pick.is_group(step) else None


def _names(objs):
    return [getattr(o, "Name", None) for o in objs]


def _originals_refusal(mt, want):
    if not want:
        return "the source has no originals"
    body = context.body_of(mt)
    group = _names(body.Group) if body is not None else []
    if mt.Name not in group:
        return "%s is not in a body" % mt.Label
    before = set(group[:group.index(mt.Name)])
    late = [o.Label for o in want if o.Name not in before]
    if late:
        return "%s not before %s in %s" % (", ".join(late), mt.Label, body.Label)
    return None


def sync_group_links(source):
    changed = []
    copies = copies_of(source)
    for step in copies:
        for prop in STEP_LINKS.get(source.TypeId, ()):
            want = getattr(source, prop, None)
            if _link_value(getattr(step, prop, None)) != _link_value(want):
                setattr(step, prop, want)
                if step not in changed:
                    changed.append(step)
    group = source_group(source) if copies else None
    if group is not None:
        want = list(group.Originals)
        for step in copies:
            mt = feature_pick.step_owner(step)
            if mt is None or mt in changed or _names(mt.Originals) == _names(want):
                continue
            why = _originals_refusal(mt, want)
            if why:
                warn("%s: the originals of %s are not carried into it (%s)" % (mt.Label, group.Label, why))
                continue
            mt.Originals = want
            changed.append(mt)
    return changed


def _holder_gap(mt):
    repeated = [getattr(c, GROUP_SOURCE) for c in mt.Transformations
                if GROUP_SOURCE in c.PropertiesList and getattr(c, GROUP_SOURCE) is not None]
    owners = [o for o in (feature_pick.step_owner(r) for r in repeated) if o is not None]
    if not owners:
        return None
    steps = list(owners[0].Transformations)
    missing = [s for s in steps if s.Name not in _names(repeated)]
    stray = [r for r in repeated if r.Name not in _names(steps)]
    return (mt, missing, stray) if missing or stray else None


def composition_gaps(group):
    if getattr(group, "TypeId", "") != feature_pick.MULTI_TYPE:
        return []
    holders = []
    for s in list(group.Transformations):
        for c in copies_of(s):
            mt = feature_pick.step_owner(c)
            if mt is not None and mt.Name not in _names(holders):
                holders.append(mt)
    return [g for g in (_holder_gap(mt) for mt in holders) if g is not None]


def document_gaps(doc):
    holders = [o for o in doc.Objects if o.TypeId == feature_pick.MULTI_TYPE
               and any(GROUP_SOURCE in c.PropertiesList for c in o.Transformations)]
    return [g for g in (_holder_gap(mt) for mt in holders) if g is not None]


def _copy_depth(step):
    depth = 0
    while GROUP_SOURCE in getattr(step, "PropertiesList", []) and getattr(step, GROUP_SOURCE, None) is not None \
            and depth < 64:
        step, depth = getattr(step, GROUP_SOURCE), depth + 1
    return depth


def sync_document(doc):
    steps = [o for o in doc.Objects if o.TypeId in STEP_LINKS and GROUP_SOURCE in o.PropertiesList]
    changed = []
    for step in sorted(steps, key=_copy_depth):
        source = getattr(step, GROUP_SOURCE, None)
        if source is not None:
            changed.extend(s for s in sync_group_links(source) if s not in changed)
    return changed


MIRROR_KIND = "HDBodyMirror"


class BodyMirror(object):
    def __init__(self, obj):
        self.ensure_properties(obj)
        obj.Proxy = self

    @staticmethod
    def ensure_properties(obj):
        from hybriddesign.ops import body_ways
        have = obj.PropertiesList
        if "Source" not in have:
            obj.addProperty("App::PropertyLink", "Source", "Mirror", "The object mirrored (a binder in this body)")
        if "MirrorBase" not in have:
            obj.addProperty("App::PropertyVector", "MirrorBase", "Mirror", "A point of the mirror plane")
        if "MirrorNormal" not in have:
            obj.addProperty("App::PropertyVector", "MirrorNormal", "Mirror", "The normal of the mirror plane")
        body_ways.properties(obj, "Mirror", body_ways.WAYS["mirror"])
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Mirror", "Marks a HybridDesign body mirror")
        if obj.HDKind != MIRROR_KIND:
            obj.HDKind = MIRROR_KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)

    @refusal.one_line()
    def execute(self, obj):
        source = obj.Source
        if source is None:
            raise refusal.Refused("No object linked")
        shape = Part.getShape(source, "", needSubElement=False, transform=False)
        if shape is None or shape.isNull():
            raise refusal.Refused("Cannot mirror empty shape")
        placement = getattr(source, "Placement", None)
        if placement is not None and not placement.isIdentity():
            shape = shape.copy()
            shape.transformShape(placement.toMatrix(), True)
        from hybriddesign.ops import body_ways
        recipe = json.loads(obj.Recipe) if obj.Recipe else {}
        if body_ways.follow(obj, recipe):
            write_body_mirror(obj, recipe)
        obj.Shape = shape.mirror(App.Vector(obj.MirrorBase), App.Vector(obj.MirrorNormal))

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_body_pattern(obj):
    return getattr(obj, "HDKind", "") == BODY_PATTERN_KIND


def is_body_mirror(obj):
    return getattr(obj, "HDKind", "") == MIRROR_KIND


def is_copy_body(body):
    for feature in getattr(body, "Group", []) or []:
        if is_body_mirror(feature):
            return True
        if feature.TypeId == "PartDesign::FeatureBase" and getattr(feature.BaseFeature, "TypeId", "") == context.BODY_TYPE:
            return True
    return False


def write_body_mirror(feature, recipe):
    way = recipe["ways"][0]
    feature.MirrorBase, feature.MirrorNormal = App.Vector(*way["point"]), App.Vector(*way["along"])
    feature.Recipe = json.dumps(recipe)


def mirror_body(body, plane_ref, *, name=None, component=None):
    if not context.is_body(body):
        raise HDError("Mirror needs a body", "Pick a body in the tree")
    if body.Tip is None or body.Shape.isNull():
        raise HDError("%s has no geometry to mirror" % body.Label)
    from hybriddesign.ops import body_ways, broken
    broken.require(body, "Mirror")
    doc = body.Document
    _plane_world(plane_ref)
    comp = component if component is not None else context.component_of(body)
    prev_active = context.active_body(doc)
    nb = context.new_body(doc, comp, name)
    try:
        r = refs.resolve(nb, body, [])
        feature = nb.newObject(FEATURE_TYPE, "Mirror")
        BodyMirror(feature)
        solids.attach_view(feature)
        feature.Label = "Mirror of %s" % body.Label
        feature.Source = r.obj
        write_body_mirror(feature, dict(kind="mirror", ways=[body_ways.take(feature, "MirrorPlane", plane_ref)]))
        if nb.Tip is not feature:
            nb.Tip = feature
        doc.recompute()
        if "Invalid" in feature.State or not geometry.is_valid_single_solid(nb.Shape):
            raise HDError("Mirror of %s did not produce one valid solid" % body.Label,
                          "Check that the source body is a single valid solid")
    except Exception:
        for o in list(nb.Group):
            try:
                doc.removeObject(o.Name)
            except Exception:
                pass
        try:
            doc.removeObject(nb.Name)
        except Exception:
            pass
        if prev_active is not None:
            context.set_active_body(prev_active)
        raise
    if prev_active is not None:
        context.set_active_body(prev_active)
    log("mirror body %s -> %s" % (body.Label, nb.Label))
    return nb


FEATURE_TYPE = "PartDesign::FeaturePython"
BODY_PATTERN_KIND = "HDBodyPattern"


def _all_bodies(objects):
    objs = _as_list(objects)
    count = sum(1 for o in objs if hasattr(o, "TypeId") and context.is_body(o))
    if count and count != len(objs):
        raise HDError("A pattern takes bodies or features, not both",
                      "Pick only bodies, or only features of one body")
    return bool(count)


def _bodies(objects):
    out = []
    for o in _as_list(objects):
        if not context.is_body(o):
            raise HDError("%s is not a body" % o.Label)
        if o.Tip is None or not solids.solids_of(o.Shape):
            raise HDError("%s has no geometry to pattern" % o.Label)
        if all(o is not b for b in out):
            out.append(o)
    if not out:
        raise HDError("Pick at least one body to pattern")
    return out


def _unit(vector, what="Direction vector"):
    v = App.Vector(vector)
    if v.Length < TOL:
        raise HDError("%s must not be zero" % what)
    v.normalize()
    return v


def world_direction(ref):
    if isinstance(ref, App.Vector):
        return _unit(ref)
    if isinstance(ref, Held):
        return App.Vector(ref.direction)
    obj, sub = _ref_parts(ref)
    if obj is None or not hasattr(obj, "TypeId"):
        raise HDError("A direction is required", "Pick an axis, a straight edge or a flat face")
    if _sketch_axis(ref) is not None:
        return _sketch_axis(ref)[1]
    if sub:
        obj, subs = refs.normalize(obj, [sub])
        element = geometry.global_shape(obj, subs[0])
        if subs[0].startswith("Face"):
            if not geometry.is_planar(element):
                raise HDError("Direction face must be flat", "Pick a flat face, an edge or an axis")
            return _unit(_outward_normal(element))
        if subs[0].startswith("Edge"):
            if not geometry.is_straight(element):
                raise HDError("Direction edge must be straight", "Pick a straight edge, a flat face or an axis")
            vector = element.valueAt(element.LastParameter).sub(element.valueAt(element.FirstParameter))
            return _unit(vector)
        raise HDError("%s cannot give a direction" % subs[0], "Pick an axis, a straight edge or a flat face")
    plc = geometry.global_placement(obj)
    if obj.TypeId == "App::Line":
        return _unit(plc.Rotation.multVec(App.Vector(1, 0, 0)))
    if obj.TypeId == "PartDesign::Line":
        return _unit(plc.Rotation.multVec(App.Vector(0, 0, 1)))
    shape = getattr(obj, "Shape", None)
    edges = list(shape.Edges) if shape is not None and not shape.isNull() else []
    if len(edges) == 1 and geometry.is_straight(edges[0]):
        edge = geometry.global_shape(obj).Edges[0]
        return _unit(edge.valueAt(edge.LastParameter).sub(edge.valueAt(edge.FirstParameter)))
    if obj.isDerivedFrom("Part::Part2DObject"):
        return _unit(plc.Rotation.multVec(App.Vector(0, 0, 1)))
    raise HDError("%s cannot give a direction" % obj.Label, "Pick an axis, a straight edge or a flat face")


def world_axis(ref):
    if isinstance(ref, App.Vector):
        return App.Vector(0, 0, 0), _unit(ref, "Axis vector")
    if isinstance(ref, Held):
        return App.Vector(ref.point), App.Vector(ref.direction)
    obj, sub = _ref_parts(ref)
    if obj is None or not hasattr(obj, "TypeId"):
        raise HDError("An axis is required", "Pick an axis, an edge or a round face")
    if _sketch_axis(ref) is not None:
        return _sketch_axis(ref)
    if sub:
        obj, subs = refs.normalize(obj, [sub])
        element = geometry.global_shape(obj, subs[0])
        if subs[0].startswith("Edge"):
            if geometry.is_straight(element):
                return App.Vector(element.Vertexes[0].Point), _unit(
                    element.valueAt(element.LastParameter).sub(element.valueAt(element.FirstParameter)))
            if isinstance(element.Curve, (Part.Circle, Part.ArcOfCircle)):
                return App.Vector(element.Curve.Center), _unit(element.Curve.Axis)
            raise HDError("Axis edge must be straight or round", "Pick a straight or circular edge")
        if subs[0].startswith("Face") and geometry.is_cylindrical(element):
            return App.Vector(element.Surface.Center), _unit(element.Surface.Axis)
        raise HDError("Axis face must be cylindrical", "Pick a round face, an edge or an axis")
    plc = geometry.global_placement(obj)
    if obj.TypeId == "App::Line":
        return App.Vector(plc.Base), _unit(plc.Rotation.multVec(App.Vector(1, 0, 0)))
    if obj.TypeId == "PartDesign::Line":
        return App.Vector(plc.Base), _unit(plc.Rotation.multVec(App.Vector(0, 0, 1)))
    raise HDError("%s is not an axis" % obj.Label, "Pick an axis, an edge or a round face")


class BodyPattern(object):
    def __init__(self, obj):
        self.ensure_properties(obj)
        obj.Proxy = self

    @staticmethod
    def ensure_properties(obj):
        from hybriddesign.ops import body_ways
        have = obj.PropertiesList
        body_ways.properties(obj, "Pattern", [name for names in body_ways.WAYS.values() for name in names])
        if "Placements" not in have:
            obj.addProperty("App::PropertyPlacementList", "Placements", "Pattern",
                            "Where every copy goes, in the body's coordinates")
        if "Mirror" not in have:
            obj.addProperty("App::PropertyBool", "Mirror", "Pattern", "Add the mirror image")
        if "MirrorBase" not in have:
            obj.addProperty("App::PropertyVector", "MirrorBase", "Pattern", "A point of the mirror plane")
        if "MirrorNormal" not in have:
            obj.addProperty("App::PropertyVector", "MirrorNormal", "Pattern", "The normal of the mirror plane")
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Pattern", "Marks a HybridDesign body pattern")
        if obj.HDKind != BODY_PATTERN_KIND:
            obj.HDKind = BODY_PATTERN_KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)

    @refusal.one_line()
    def execute(self, obj):
        base = getattr(obj.BaseFeature, "Shape", None) if obj.BaseFeature is not None else None
        if base is None or base.isNull() or not base.Solids:
            raise refusal.Refused("there is nothing to pattern")
        from hybriddesign.ops import body_ways
        recipe = json.loads(obj.Recipe) if obj.Recipe else {}
        if body_ways.follow(obj, recipe):
            write_body_pattern(obj, recipe)
        copies = []
        for plc in obj.Placements:
            copy = base.copy()
            copy.Placement = App.Placement(plc).multiply(copy.Placement)
            copies.append(copy)
        if obj.Mirror:
            copies.append(base.mirror(obj.MirrorBase, obj.MirrorNormal))
        result = base.multiFuse(copies) if copies else base.copy()
        try:
            result = result.removeSplitter()
        except Exception:
            pass
        pieces = result.Solids
        if not pieces:
            raise refusal.Refused("the pattern left no solid")
        obj.Shape = pieces[0] if len(pieces) == 1 else Part.makeCompound(pieces)

    def dumps(self):
        return None

    def loads(self, state):
        return None


def _copy_body(source, transform):
    doc = source.Document

    parent = context.component_of(source)
    if parent is not None:
        copy = parent.newObject(context.BODY_TYPE, "Body")
    else:
        copy = doc.addObject(context.BODY_TYPE, "Body")
    copy.Label = solids.piece_label(doc, source.Label)
    base = doc.addObject("PartDesign::FeatureBase", "Clone")
    base.BaseFeature = source
    copy.Group = list(copy.Group) + [base]
    copy.Tip = base
    base.Label = "Copy of %s" % source.Label
    parent_world = geometry.global_placement(parent) if parent is not None else App.Placement()
    copy.Placement = parent_world.inverse().multiply(transform.multiply(geometry.global_placement(source)))
    return copy


def _show_copies(source, copies):
    for copy in copies:
        _set_hidden_if_shown(copy, source)
    return solids.show_beside(source, copies)


def _set_hidden_if_shown(copy, source):
    if solids.links_showing(source, solids.documents_showing(source)) and not getattr(source, "Visibility", True):
        try:
            copy.Visibility = False
        except Exception:
            pass


def write_body_pattern(feature, recipe):
    ways = [(App.Vector(*way["point"]), App.Vector(*way["along"])) for way in recipe["ways"] if way is not None]
    kind, (point, along) = recipe["kind"], ways[0]
    feature.Mirror = kind == "mirror"
    if kind == "mirror":
        feature.MirrorBase, feature.MirrorNormal, feature.Placements = point, along, []
    elif kind == "circular":
        feature.Placements = polar_transforms(point, along, circular_angles(recipe["count"], recipe["value"],
                                                                            recipe["symmetric"]))
    else:
        grid = recipe["count2"] > 1
        feature.Placements = linear_transforms(
            along, linear_offsets(recipe["count"], recipe["value"], recipe["mode"], recipe["symmetric"]),
            ways[1][1] if grid else None,
            linear_offsets(recipe["count2"], recipe["value2"], recipe["mode"], recipe["symmetric2"]) if grid else (0.0,))
    feature.Recipe = json.dumps(recipe)


def _place(bodies, transforms, combine, prefix, name, mirror=False, recipe=None):
    from hybriddesign.ops import body_ways, broken
    for body in bodies:
        broken.require(body, "Mirror" if mirror else "Pattern")
    doc = bodies[0].Document
    before = set(o.Name for o in doc.Objects)
    tips = [(b, b.Tip) for b in bodies]
    out = []
    try:
        if not combine:
            made = []
            for body in bodies:
                copies = [_copy_body(body, transform) for transform in transforms]
                made.append((body, copies))
                out.extend(copies)
            doc.recompute()
            for copy in out:
                if "Invalid" in copy.Tip.State or not solids.solids_of(copy.Shape):
                    raise HDError("The copy %s could not be built" % copy.Label)
            for body, copies in made:
                _show_copies(body, copies)
            log("%s of %s: %s" % (prefix, ", ".join(b.Label for b in bodies), ", ".join(c.Label for c in out)))
            return out
        for body in bodies:
            base_shape = body.Tip.Shape.copy()
            feature = body.newObject(FEATURE_TYPE, prefix)
            BodyPattern(feature)
            solids.attach_view(feature)
            ways = [body_ways.take(feature, prop, ref) if ref is not None else None
                    for prop, ref in zip(body_ways.WAYS[recipe["kind"]], recipe["ways"])]
            write_body_pattern(feature, dict(recipe, ways=ways))
            feature.Label = name if (name and len(bodies) == 1) else context.next_label(doc, prefix)
            if body.Tip is not feature:
                body.Tip = feature
            doc.recompute()
            if not retry.feature_ok(feature):
                raise HDError("%s of %s could not be built" % (feature.Label, body.Label),
                              "Check that the source body is a single valid solid")
            old_tip = next(tip for owner, tip in tips if owner is body)
            for obj, shown in ((old_tip, False), (feature, True)):
                try:
                    obj.Visibility = shown
                except Exception:
                    pass
            out.append(body)
            out.extend(solids.separate_solids(body, previous=base_shape).bodies)
        log("%s (combined) of %s -> %s" % (prefix, ", ".join(b.Label for b in bodies), ", ".join(b.Label for b in out)))
        return out
    except Exception:
        for created in reversed([o.Name for o in doc.Objects if o.Name not in before]):
            try:
                if doc.getObject(created) is not None:
                    doc.removeObject(created)
            except Exception:
                pass
        for body, tip in tips:
            try:
                if body.Tip is not tip:
                    body.Tip = tip
                tip.Visibility = True
            except Exception:
                pass
        doc.recompute()
        raise


def rectangular_bodies(bodies, direction_ref, count, spacing, *, count2=1, direction2_ref=None, spacing2=0.0,
                       mode="spacing", symmetric=False, symmetric2=False, combine=False, name=None):
    if mode not in MODES:
        raise HDError("mode must be 'spacing' or 'extent'")
    bodies = _bodies(bodies)
    n1 = _count(count, "count")
    n2 = _count(count2, "count2")
    spacing = _check_spacing(spacing, n1)
    spacing2 = _check_spacing(spacing2, n2, "spacing2")
    if n2 > 1 and direction2_ref is None:
        raise HDError(NO_DIRECTION2_MESSAGE, "Quantity 2 is more than 1 - it needs direction 2")
    d1 = world_direction(direction_ref)
    d2 = world_direction(direction2_ref) if n2 > 1 else App.Vector(0, 0, 0)
    if n2 > 1:
        check_not_parallel(d1, d2)
    first = linear_offsets(n1, spacing, mode, symmetric)
    second = linear_offsets(n2, spacing2, mode, symmetric2) if n2 > 1 else [0.0]

    transforms = linear_transforms(d1, first, d2 if n2 > 1 else None, second)
    if not transforms:
        return list(bodies) if combine else []
    return _place(bodies, transforms, combine, "RectangularPattern", name, recipe=dict(
        kind="rectangular", count=n1, value=spacing, mode=mode, symmetric=bool(symmetric), count2=n2, value2=spacing2,
        symmetric2=bool(symmetric2), ways=[direction_ref, direction2_ref if n2 > 1 else None]))


def circular_bodies(bodies, axis_ref, count, angle=360.0, *, symmetric=False, combine=False, name=None):
    bodies = _bodies(bodies)
    n = _count(count, "count")
    angle = _checked_angle(angle)
    point, axis = world_axis(axis_ref)
    transforms = polar_transforms(point, axis, circular_angles(n, angle, symmetric))
    if not transforms:
        return list(bodies) if combine else []
    return _place(bodies, transforms, combine, "CircularPattern", name, recipe=dict(
        kind="circular", count=n, value=angle, symmetric=bool(symmetric), ways=[axis_ref]))


def mirror_bodies(bodies, plane_ref, *, combine=False, name=None):
    bodies = _bodies(bodies)
    _plane_world(plane_ref)
    if combine:
        return _place(bodies, [], True, "Mirror", name, mirror=True, recipe=dict(kind="mirror", ways=[plane_ref]))
    doc = bodies[0].Document
    before = set(o.Name for o in doc.Objects)
    out = []
    try:
        for body in bodies:
            label = name if (name and len(bodies) == 1) else solids.piece_label(doc, body.Label)
            out.append(mirror_body(body, plane_ref, name=label))
    except Exception:
        for created in reversed([o.Name for o in doc.Objects if o.Name not in before]):
            try:
                if doc.getObject(created) is not None:
                    doc.removeObject(created)
            except Exception:
                pass
        doc.recompute()
        raise
    for body, copy in zip(bodies, out):
        _show_copies(body, [copy])
    return out


def mirror(objects, plane_ref, *, combine=False, name=None):
    if _all_bodies(objects):
        return mirror_bodies(objects, plane_ref, combine=combine, name=name)
    if combine:
        raise HDError("Combine applies to a mirror of bodies", "Mirror the bodies, or leave Combine off")
    return mirror_features(objects, plane_ref, name=name)


SUBTRACTIVE_PREFIXES = ("PartDesign::Pocket", "PartDesign::Hole", "PartDesign::Groove", "PartDesign::Subtractive")


def linear_transforms(direction, offsets, direction2=None, offsets2=(0.0,)):
    d1 = App.Vector(direction)
    d2 = App.Vector(direction2) if direction2 is not None else App.Vector(0, 0, 0)
    out = []
    for a in offsets:
        for b in (offsets2 if direction2 is not None else (0.0,)):
            if abs(a) < TOL and abs(b) < TOL:
                continue
            out.append(App.Placement(App.Vector(d1).multiply(a).add(App.Vector(d2).multiply(b)), App.Rotation()))
    return out


def polar_transforms(point, axis, angles):
    return [App.Placement(App.Vector(0, 0, 0), App.Rotation(axis, a), point) for a in angles if abs(a) > TOL]


def feature_axis(ref):
    if isinstance(ref, Held):
        return world_axis(ref)
    obj, sub = _ref_parts(ref)
    if sub.startswith("Face"):
        owner, subs = refs.normalize(obj, [sub])
        if geometry.is_cylindrical(geometry.global_shape(owner, subs[0])):
            return world_axis((owner, construct.circular_edge_of_face(owner, subs[0])))
    return world_axis(ref)


def instance_placements(kind, ref, count, value, *, mode="spacing", symmetric=False, features=False,
                        count2=1, ref2=None, value2=0.0, symmetric2=False):
    if kind == "rectangular":
        d1 = world_direction(ref)
        first = linear_offsets(count, value, mode, symmetric)
        n2 = _count(count2, "count2")
        if n2 > 1:
            if ref2 is None:
                raise HDError(NO_DIRECTION2_MESSAGE)
            d2 = world_direction(ref2)
            check_not_parallel(d1, d2)
            return linear_transforms(d1, first, d2, linear_offsets(n2, value2, mode, symmetric2))
        return linear_transforms(d1, first)
    if kind == "circular":
        point, axis = feature_axis(ref) if features else world_axis(ref)
        return polar_transforms(point, axis, circular_angles(count, value, symmetric))
    raise HDError("No instances for a %s pattern" % kind)


def is_subtractive(feature):
    return str(getattr(feature, "TypeId", "")).startswith(SUBTRACTIVE_PREFIXES)


def feature_tool(feature):
    shape = geometry.own_tool(feature)
    body = context.body_of(feature)
    world = geometry.global_placement(body) if body is not None else App.Placement()
    shape.Placement = world.multiply(shape.Placement)
    return shape


_GROUP_TOOLS = {}
_REFLECT_Z = App.Matrix(1, 0, 0, 0, 0, 1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1)


def _stock_direction(link):
    obj, subs = link[0], (link[1] if len(link) > 1 else [])
    sub = (subs[0] if isinstance(subs, (list, tuple)) and subs else subs) or ""
    if sub.startswith("Face"):
        return _unit(App.Vector(geometry.global_shape(obj, sub).Surface.Axis))
    return world_direction(link)


def _local_direction(body, link, reversed_):
    d = geometry.global_placement(body).Rotation.inverted().multVec(_stock_direction(link))
    return d * -1.0 if reversed_ else d


def _stock_gaps(n, offset, spacings, pattern):
    spacings, pattern = list(spacings or []), list(pattern or [])
    use_pattern = len(pattern) > 1
    out = []
    for k in range(n - 1):
        if k < len(spacings) and spacings[k] != -1.0:
            out.append(float(spacings[k]))
        elif use_pattern:
            out.append(float(pattern[k % len(pattern)]))
        else:
            out.append(float(offset))
    return out


def _linear_offsets_of(step, suffix):
    n = int(getattr(step, "Occurrences" + suffix))
    if n < 2:
        return [0.0]
    if getattr(step, "Mode" + suffix) == "Extent":
        step_len = float(getattr(step, "Length" + suffix).Value) / (n - 1)
        return [k * step_len for k in range(n)]
    out = [0.0]
    for gap in _stock_gaps(n, getattr(step, "Offset" + suffix).Value, getattr(step, "Spacings" + suffix, []),
                           getattr(step, "SpacingPattern" + suffix, [])):
        out.append(out[-1] + gap)
    return out


def step_matrices(step):
    body = context.body_of(step) or context.body_of(feature_pick.step_owner(step))
    try:
        if step.TypeId == "PartDesign::LinearPattern":
            o1 = _linear_offsets_of(step, "")
            o2 = _linear_offsets_of(step, "2")
            d1 = _local_direction(body, step.Direction, step.Reversed)
            d2 = (_local_direction(body, step.Direction2, step.Reversed2)
                  if len(o2) > 1 and step.Direction2 else App.Vector())
            out = []
            for b in o2:
                for a in o1:
                    m = App.Matrix()
                    m.move(d1 * a + d2 * b)
                    out.append(m)
            return out
        if step.TypeId == "PartDesign::PolarPattern":
            point, axis = feature_axis(step.Axis)
            inv = geometry.global_placement(body).inverse()
            point, axis = inv.multVec(point), inv.Rotation.multVec(axis)
            if step.Reversed:
                axis = axis * -1.0
            n = int(step.Occurrences)
            if step.Mode == "Extent":
                angles = circular_angles(n, float(step.Angle.Value))
            else:
                angles = [0.0]
                for gap in _stock_gaps(n, step.Offset.Value, step.Spacings, getattr(step, "SpacingPattern", [])):
                    angles.append(angles[-1] + gap)
            return [App.Placement(App.Vector(), App.Rotation(axis, a), point).toMatrix() for a in angles]
        if step.TypeId == "PartDesign::Mirrored":
            point, normal = _plane_world(step.MirrorPlane)
            inv = geometry.global_placement(body).inverse()
            p, n = inv.multVec(point), inv.Rotation.multVec(normal)
            n.normalize()
            return [App.Matrix(), _reflection(p, n)]
    except Exception as exc:
        log("step_matrices(%s): %s" % (step.Label, exc))
        return None
    return None


def group_matrices(group):
    out = [App.Matrix()]
    for step in group_steps(group):
        mats = step_matrices(step)
        if mats is None:
            return None
        out = [later.multiply(earlier) for later in mats for earlier in out]
    return out


def _group_tool_boolean(group, why):
    log("group preview of %s through the boolean: %s" % (group.Label, why))
    originals = list(group.Originals)
    pre = getattr(originals[0], "BaseFeature", None)
    if pre is None or pre.Shape.isNull():
        return Part.makeCompound([geometry.own_tool(o) for o in originals])
    if is_subtractive(originals[0]):
        return pre.Shape.cut(group.Shape)
    return group.Shape.cut(pre.Shape)


def _reflection(point, normal):
    n = normal
    m = App.Matrix(1 - 2 * n.x * n.x, -2 * n.x * n.y, -2 * n.x * n.z, 0,
                   -2 * n.y * n.x, 1 - 2 * n.y * n.y, -2 * n.y * n.z, 0,
                   -2 * n.z * n.x, -2 * n.z * n.y, 1 - 2 * n.z * n.z, 0,
                   0, 0, 0, 1)
    m.move(point - m.multVec(point))
    return m


def _group_entry(group):
    originals = list(group.Originals)
    stamp = (group.Shape.hashCode(),) + tuple(o.AddSubShape.hashCode() for o in originals)
    key = (group.Document.Name, group.Name)
    hit = _GROUP_TOOLS.get(key)
    if hit is None or hit[0] != stamp:
        hit = (stamp, {"matrices": group_matrices(group), "pieces": {}})
        _GROUP_TOOLS[key] = hit
    return originals, hit[1]


def _group_copies(entry, world):
    wkey = tuple(round(v, 9) for v in world.toMatrix().A)
    hit = entry.get("copies")
    if hit is not None and hit[0] == wkey:
        return hit[1]
    w = world.toMatrix()
    copies = []
    for m in entry["matrices"]:
        reflected = m.determinant() < 0
        g = w.multiply(m.multiply(_REFLECT_Z) if reflected else m)
        a = tuple(g.A)
        copies.append((reflected, a, App.Placement(g), tuple(round(v, 9) for v in a[0:3] + a[4:7] + a[8:11])))
    entry["copies"] = (wkey, copies)
    return copies


def _group_source(entry, originals, index, reflected):
    key = ("source", index, reflected)
    hit = entry.get(key)
    if hit is None:
        shape = geometry.own_tool(originals[index])
        if reflected:
            shape = shape.mirror(App.Vector(), App.Vector(0, 0, 1))
        bb = shape.BoundBox
        hit = entry[key] = (shape, (bb.Center.x, bb.Center.y, bb.Center.z),
                            (bb.XLength / 2.0, bb.YLength / 2.0, bb.ZLength / 2.0))
    return hit


def _clip_source(source, clip, placement):
    solid = Part.makeBox(clip.XLength, clip.YLength, clip.ZLength, App.Vector(clip.XMin, clip.YMin, clip.ZMin))
    solid.Placement = placement.inverse().multiply(solid.Placement)
    try:
        cut = source.common(solid)
        if not cut.isNull() and cut.Solids:
            return cut
        return None
    except Exception as exc:
        log("preview: the tool could not be clipped (%s), drawn whole" % exc)
    return source


def group_pieces(group, clip=None):
    originals, entry = _group_entry(group)
    body = context.body_of(group)
    world = geometry.global_placement(body) if body is not None else App.Placement()
    if entry["matrices"] is None:
        local = entry.get("boolean")
        if local is None:
            local = entry["boolean"] = _group_tool_boolean(group, "a step this preview does not read")
        shape = local.copy()
        shape.Placement = world.multiply(shape.Placement)
        key = ("boolean",) + tuple(round(v, 9) for v in world.toMatrix().A)
        if clip is None:
            return [(key, shape, [App.Placement()])]
        return [(key + _box_key(clip), _clipped(shape, clip), [App.Placement()])]
    copies = _group_copies(entry, world)
    lows = (clip.XMin, clip.YMin, clip.ZMin) if clip is not None else None
    highs = (clip.XMax, clip.YMax, clip.ZMax) if clip is not None else None
    classes = {}
    for index in range(len(originals)):
        for reflected, a, placement, turn in copies:
            if clip is None:
                key = (index, reflected)
            else:
                centre, half = _group_source(entry, originals, index, reflected)[1:]
                planes = []
                for axis in range(3):
                    r0, r1, r2, t = a[4 * axis:4 * axis + 4]
                    mid = r0 * centre[0] + r1 * centre[1] + r2 * centre[2] + t
                    ext = abs(r0) * half[0] + abs(r1) * half[1] + abs(r2) * half[2]
                    lo, hi = mid - ext, mid + ext
                    if hi < lows[axis] or lo > highs[axis]:
                        planes = None
                        break
                    if lo < lows[axis]:
                        planes.append((axis, 0, round(lows[axis] - t, 6)))
                    if hi > highs[axis]:
                        planes.append((axis, 1, round(highs[axis] - t, 6)))
                if planes is None:
                    continue
                key = (index, reflected) if not planes else (index, reflected, turn, tuple(planes))
            hit = classes.get(key)
            if hit is None:
                hit = classes[key] = (placement, [])
            hit[1].append(placement)
    pieces = entry["pieces"]
    if len(pieces) > 256:
        pieces.clear()
    out = []
    for key, (first, placements) in classes.items():
        if key in pieces:
            shape = pieces[key]
        else:
            source = _group_source(entry, originals, key[0], key[1])[0]
            shape = pieces[key] = source if len(key) == 2 else _clip_source(source, clip, first)
        if shape is not None:
            out.append((key, shape, placements))
    if not out and clip is not None:
        return group_pieces(group)
    return out


def _box_key(box):
    return tuple(round(v, 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax))


def placed_pieces(pieces):
    from hybriddesign.ops import mesh_box
    parts = []
    for _key, shape, placements in pieces:
        for placement in placements:
            tool = mesh_box.bare_copy(shape)
            tool.Placement = placement.multiply(tool.Placement)
            parts.extend(tool.Solids or [tool])
    return Part.makeCompound(parts)


def group_tool(group):
    originals, entry = _group_entry(group)
    body = context.body_of(group)
    world = geometry.global_placement(body) if body is not None else App.Placement()
    wkey = tuple(round(v, 9) for v in world.toMatrix().A)
    hit = entry.get("whole")
    if hit is None or hit[0] != wkey:
        hit = entry["whole"] = (wkey, placed_pieces(group_pieces(group)))
    return hit[1].copy()


def _mirrored_point(point, plane):
    base, normal = plane
    return point - normal * (2.0 * (point - base).dot(normal))


def clip_box(body_box, transforms, mirror_plane=None):
    corners = [App.Vector(x, y, z) for x in (body_box.XMin, body_box.XMax)
               for y in (body_box.YMin, body_box.YMax) for z in (body_box.ZMin, body_box.ZMax)]
    bound = App.BoundBox()
    for p in corners:
        bound.add(p)
        for t in transforms:
            bound.add(t.inverse().multVec(p))
        if mirror_plane is not None:
            bound.add(_mirrored_point(p, mirror_plane))
    bound.enlarge(max(0.1, 0.005 * bound.DiagonalLength))
    return bound


_WORLD_BOXES = {}


def world_box(obj):
    try:
        stamp = (obj.Shape.hashCode(),) + tuple(geometry.global_placement(obj).toMatrix().A)
    except Exception:
        stamp = None
    key = (obj.Document.Name, obj.Name)
    hit = _WORLD_BOXES.get(key)
    if stamp is not None and hit is not None and hit[0] == stamp:
        return App.BoundBox(hit[1])
    box = geometry.global_shape(obj).BoundBox
    if stamp is not None:
        if len(_WORLD_BOXES) > 64:
            _WORLD_BOXES.clear()
        _WORLD_BOXES[key] = (stamp, App.BoundBox(box))
    return box


def _clipped(tool, box):
    solid = Part.makeBox(box.XLength, box.YLength, box.ZLength, App.Vector(box.XMin, box.YMin, box.ZMin))
    try:
        cut = tool.common(solid)
        if not cut.isNull() and cut.Solids:
            return cut
    except Exception as exc:
        log("preview: the tool could not be clipped (%s), drawn whole" % exc)
    return tool


def _shape_key(obj):
    try:
        stamp = obj.Shape.hashCode()
    except Exception:
        stamp = None
    matrix = geometry.global_placement(obj).toMatrix().A
    return (obj.Name, stamp) + tuple(round(v, 9) for v in matrix)


def preview_parts(kind, objects, ref, count=2, value=0.0, *, mode="spacing", symmetric=False, combine=False,
                  count2=1, ref2=None, value2=0.0, symmetric2=False):
    objs = _as_list(objects)
    if not objs:
        return []
    bodies = _all_bodies(objs)
    plane = None
    transforms = []
    if kind == "mirror":
        point, normal = _plane_world(ref)
        plane = (App.Vector(point), _unit(normal, "Mirror plane normal"))
    else:
        transforms = instance_placements(kind, ref, count, value, mode=mode, symmetric=symmetric,
                                         features=not bodies, count2=count2, ref2=ref2, value2=value2,
                                         symmetric2=symmetric2)
        if not transforms:
            return []
    parts = []
    for obj in objs:
        extra = ()
        if bodies:
            shape = geometry.global_shape(obj)
            operation = "join" if combine else "new_body"
        else:
            group = feature_pick.is_group(obj)
            first = list(obj.Originals)[0] if group else obj
            operation = "cut" if is_subtractive(first) else "join"
            owner = context.body_of(obj)
            box = None
            if operation == "cut" and owner is not None:
                box = clip_box(world_box(owner), transforms, plane)
                extra = tuple(round(v, 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax))
            if group:
                parts.extend(_group_parts(obj, box, transforms, plane, _shape_key(obj) + (operation,), operation))
                continue
            shape = feature_tool(obj)
            if box is not None:
                shape = _clipped(shape, box)
        key = _shape_key(obj) + (operation,) + extra
        if plane is not None:
            shape = shape.mirror(plane[0], plane[1])
            key += tuple(round(c, 9) for c in tuple(plane[0]) + tuple(plane[1]))
            placements = [App.Placement()]
        else:
            placements = list(transforms)
        parts.append((key, shape, placements, operation))
    return parts


def _group_parts(group, box, transforms, plane, base_key, operation):
    out = []
    for key, shape, placements in group_pieces(group, box):
        if plane is None:
            out.append((base_key + key, shape, [t.multiply(g) for t in transforms for g in placements], operation))
            continue
        pieces = _group_entry(group)[1]["pieces"]
        mirrored = pieces.get(("z",) + key)
        if mirrored is None:
            mirrored = pieces[("z",) + key] = shape.mirror(App.Vector(), App.Vector(0, 0, 1))
        p = _reflection(plane[0], plane[1])
        out.append((base_key + key + ("mirror",), mirrored,
                    [App.Placement(p.multiply(g.toMatrix()).multiply(_REFLECT_Z)) for g in placements], operation))
    return out
