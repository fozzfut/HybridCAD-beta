# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Coil, over FreeCAD's PartDesign::AdditiveHelix and SubtractiveHelix."""
import math

import FreeCAD as App
import Part

from hybriddesign import HDError, log
from hybriddesign.ops import broken, context, driven, geometry, refs, solids

SECTIONS = ("circular", "square", "triangular")
TYPES = ("revolutions_height", "revolutions_pitch", "height_pitch", "spiral")
OPERATIONS = ("join", "cut", "new_body", "new_component")

HELIX_TYPE = {"join": "PartDesign::AdditiveHelix", "cut": "PartDesign::SubtractiveHelix",
              "new_body": "PartDesign::AdditiveHelix", "new_component": "PartDesign::AdditiveHelix"}
SKETCH_TYPE = "Sketcher::SketchObject"
TOL = 1e-7
INFINITE = 1e9


MODE_OF_TYPE = {
    "revolutions_height": ("height-turns-angle", 2),
    "revolutions_pitch": ("pitch-turns-angle", 1),
    "height_pitch": ("pitch-height-angle", 0),
    "spiral": ("height-turns-growth", 3),
}


DEFAULTS = dict(diameter=20.0, revolutions=3.0, height=30.0, pitch=10.0, taper=0.0,
                section="circular", section_size=2.0, growth=2.0, left_handed=False)


def resolve_axis(axis_ref):
    if axis_ref is None:
        raise HDError("Coil needs an axis", "Pick a straight edge, a datum axis or an origin axis")
    if hasattr(axis_ref, "line"):
        return axis_ref.line
    obj, sub = axis_ref if isinstance(axis_ref, (tuple, list)) else (axis_ref, "")
    if isinstance(sub, (tuple, list)):
        sub = sub[0] if sub else ""
    obj, subs = refs.normalize(obj, [sub] if sub else [])
    shape = geometry.global_shape(obj, subs[0]) if subs else geometry.global_shape(obj)
    edges = [shape] if shape.ShapeType == "Edge" else list(shape.Edges)
    if len(edges) != 1:
        placement = geometry.global_placement(obj)
        return placement.Base, placement.Rotation.multVec(App.Vector(0, 0, 1))
    edge = edges[0]
    curve = edge.Curve
    if not isinstance(curve, Part.Line):
        raise HDError("A coil turns about a straight line, and %s is not one"
                      % (subs[0] if subs else obj.Label),
                      "Pick a straight edge, a datum axis or an origin axis")
    direction = App.Vector(curve.Direction)
    if direction.Length <= TOL:
        raise HDError("The axis has no length")
    direction.normalize()

    first, last = edge.FirstParameter, edge.LastParameter
    if abs(first) >= INFINITE or abs(last) >= INFINITE:
        start = App.Vector(curve.Location)
    else:
        start = edge.valueAt(first)
    if not all(abs(c) < INFINITE for c in start):
        start = App.Vector(curve.Location)
    if not all(abs(c) < INFINITE for c in start):
        raise HDError("The axis is not somewhere a coil can be built",
                      "Pick a straight edge or a datum axis")
    return start, direction


def sketch_placement(point, direction):
    y = App.Vector(direction).normalize()
    for candidate in (App.Vector(0, 0, 1), App.Vector(1, 0, 0), App.Vector(0, 1, 0)):
        x = candidate - y * candidate.dot(y)
        if x.Length > 1e-6:
            x.normalize()
            return App.Placement(App.Vector(point), App.Rotation(x, y, x.cross(y), "XYZ"))
    raise HDError("The axis direction could not be framed")


def _profile_geometry(diameter, section, size):
    radius = float(diameter) / 2.0
    size = float(size)
    if size <= TOL:
        raise HDError("The section size must be greater than zero")
    if radius <= TOL:
        raise HDError("The coil diameter must be greater than zero")
    if section not in SECTIONS:
        raise HDError("section must be one of %s" % (SECTIONS,))
    if size / 2.0 >= radius:
        raise HDError("A section %g mm across does not fit at diameter %g mm"
                      % (size, diameter),
                      "The section would reach through the axis: make it smaller or the coil wider")
    centre = App.Vector(radius, 0.0, 0.0)
    if section == "circular":
        return [Part.Circle(centre, App.Vector(0, 0, 1), size / 2.0)]
    if section == "square":
        h = size / 2.0
        pts = [centre + App.Vector(-h, -h, 0), centre + App.Vector(h, -h, 0),
               centre + App.Vector(h, h, 0), centre + App.Vector(-h, h, 0)]
    else:
        h = size / 2.0

        top = size * math.sqrt(3.0) / 2.0
        pts = [centre + App.Vector(-top / 2.0, -h, 0), centre + App.Vector(-top / 2.0, h, 0),
               centre + App.Vector(top / 2.0, 0, 0)]
    return [Part.LineSegment(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]


def _make_sketch(owner, world, diameter, section, size, label="Coil Profile"):
    sketch = owner.newObject(SKETCH_TYPE, "CoilProfile")
    sketch.Label = label
    sketch.Placement = geometry.global_placement(owner).inverse().multiply(world)
    for element in _profile_geometry(diameter, section, size):
        sketch.addGeometry(element, False)
    return sketch


def _mode_value(feature, kind):
    name, index = MODE_OF_TYPE[kind]
    try:
        available = list(feature.getEnumerationsOfProperty("Mode") or [])
    except Exception:
        available = []
    if name in available:
        return name
    if available:
        log("PartDesign helix has no Mode %r (it offers %s): falling back to index %d"
            % (name, available, index))
    return index


def _helix_parameters(kind, revolutions, height, pitch, taper, growth):
    if kind not in TYPES:
        raise HDError("type must be one of %s" % (TYPES,))
    revolutions, height = float(revolutions), float(height)
    pitch, taper, growth = float(pitch), float(taper), float(growth)
    if kind in ("revolutions_height", "revolutions_pitch", "spiral") and revolutions <= TOL:
        raise HDError("A coil needs more than zero revolutions")
    if kind in ("revolutions_height", "height_pitch") and abs(height) <= TOL:
        raise HDError("A coil needs a height", "Or choose Revolutions and Pitch")
    if kind in ("revolutions_pitch", "height_pitch") and abs(pitch) <= TOL:
        raise HDError("A coil needs a pitch", "Or choose Revolutions and Height")
    if kind == "spiral" and abs(growth) <= TOL:
        raise HDError("A spiral needs a growth per revolution")
    if not -90.0 < taper < 90.0:
        raise HDError("The taper angle must be between -90 and 90 degrees, not %g" % taper)

    if kind == "revolutions_height":
        pitch = abs(height) / revolutions
    elif kind == "revolutions_pitch":
        height = pitch * revolutions
    elif kind == "height_pitch":
        revolutions = abs(height) / abs(pitch)
    return dict(Turns=revolutions, Height=height, Pitch=pitch, Angle=taper,
                Growth=(growth if kind == "spiral" else 0.0))


def _apply(feature, kind, numbers, left_handed):
    feature.Mode = _mode_value(feature, kind)
    for name, value in numbers.items():
        try:
            setattr(feature, name, value)
        except Exception as exc:
            raise HDError("The helix refused %s = %g (%s)" % (name, value, exc))
    feature.LeftHanded = bool(left_handed)
    feature.Reversed = False


def length(diameter, kind, revolutions, height, pitch):
    numbers = _helix_parameters(kind, revolutions, height, pitch, 0.0, 1.0)
    turns, p = float(numbers["Turns"]), float(numbers["Pitch"])
    return turns * math.hypot(math.pi * float(diameter), p)


def _swept(base_shape, point, direction, diameter, section, size, kind, numbers,
           left_handed, cut):
    from hybriddesign.ops.scratch import ScratchBody
    scratch = ScratchBody(base_shape, name="HDCoilScratch")
    try:
        sketch = scratch.new(SKETCH_TYPE, "CoilProfile")

        sketch.Placement = sketch_placement(point, direction)
        for element in _profile_geometry(diameter, section, size):
            sketch.addGeometry(element, False)
        scratch.doc.recompute()
        feature = scratch.new(
            "PartDesign::SubtractiveHelix" if cut else "PartDesign::AdditiveHelix", "Coil")
        feature.Profile = sketch
        feature.ReferenceAxis = (sketch, ["V_Axis"])
        _apply(feature, kind, numbers, left_handed)
        feature.recompute()
        return scratch.built(feature)
    finally:
        scratch.close()


def preview_shape(axis_ref, *, base=None, diameter=None, kind="revolutions_height",
                  revolutions=None, height=None, pitch=None, taper=None, section=None,
                  section_size=None, growth=None, left_handed=None, operation="join"):
    values = dict(DEFAULTS)
    for name, value in (("diameter", diameter), ("revolutions", revolutions), ("height", height),
                        ("pitch", pitch), ("taper", taper), ("section", section),
                        ("section_size", section_size), ("growth", growth),
                        ("left_handed", left_handed)):
        if value is not None:
            values[name] = value
    point, direction = resolve_axis(axis_ref)
    numbers = _helix_parameters(kind, values["revolutions"], values["height"], values["pitch"],
                                values["taper"], values["growth"])
    cut = operation == "cut"
    if cut and (base is None or base.isNull()):
        return None, "there is nothing for the coil to cut"
    result, why = _swept(base, point, direction, values["diameter"], values["section"],
                         values["section_size"], kind, numbers, values["left_handed"], cut)
    if result is None:
        return None, why
    if base is None or base.isNull():
        return result, ""
    changed = base.cut(result) if cut else result.cut(base)
    if changed.isNull() or not changed.Solids:
        return None, ("the coil does not pass through anything to cut" if cut
                      else "the coil adds nothing that is not already there")
    return changed, ""


def create(body, axis_ref, *, diameter=None, kind="revolutions_height", revolutions=None,
           height=None, pitch=None, taper=None, section=None, section_size=None, growth=None,
           left_handed=None, operation="join", name=None, place=None, into=None):
    if operation not in OPERATIONS:
        raise HDError("operation must be one of %s" % (OPERATIONS,))
    values = dict(DEFAULTS)
    for key, value in (("diameter", diameter), ("revolutions", revolutions), ("height", height),
                       ("pitch", pitch), ("taper", taper), ("section", section),
                       ("section_size", section_size), ("growth", growth),
                       ("left_handed", left_handed)):
        if value is not None:
            values[key] = value
    point, direction = resolve_axis(axis_ref)
    numbers = _helix_parameters(kind, values["revolutions"], values["height"], values["pitch"],
                                values["taper"], values["growth"])
    world = sketch_placement(point, direction)
    if operation in ("new_body", "new_component") and place is not None:
        world = place.multiply(world)

    _profile_geometry(values["diameter"], values["section"], values["section_size"])

    axis_obj = axis_ref[0] if isinstance(axis_ref, (tuple, list)) else axis_ref
    doc = getattr(axis_obj, "Document", None) or (body.Document if body is not None else None)
    if operation == "new_component" and into is not None:
        doc = into.Document
    if doc is None:
        raise HDError("Coil needs a document")
    from hybriddesign.ops import component
    made = []
    if operation == "new_body":
        target = component.new_body(doc)
        made.append(target)
    elif operation == "new_component":
        container, target = component.new_component(doc, parent=into)
        made.extend([target, container])
    else:
        target = context.body_of(body) if body is not None else None
        if target is None:
            target = context.active_body(doc) or context.body_of(axis_obj)
        if target is None:
            target = component.new_body(doc)
            made.append(target)
    if operation == "cut":
        tip = target.Tip
        if tip is None or tip.Shape.isNull() or not tip.Shape.Solids:
            raise HDError("%s has nothing for the coil to cut" % target.Label,
                          "Make a solid first, or choose Join")
    broken.require(target, "Coil")
    context.set_active_body(target)
    was_sound = _sound(target.Shape)

    label = name or context.next_label(doc, "Coil")
    sketch = _make_sketch(target, world, values["diameter"], values["section"],
                          values["section_size"], "%s Profile" % label)
    doc.recompute()
    feature = target.newObject(HELIX_TYPE[operation], "Coil")
    feature.Label = label
    feature.Profile = sketch
    feature.ReferenceAxis = (sketch, ["V_Axis"])
    try:
        _apply(feature, kind, numbers, values["left_handed"])
        feature.recompute()
        state = list(feature.State)
        shape = feature.Shape
        if "Invalid" in state or "Error" in state or shape is None or shape.isNull() \
                or not shape.Solids:
            raise HDError("%s could not be built (%s)"
                          % (label, feature.getStatusString() or "the kernel refused it"),
                          "Try fewer revolutions, a smaller section or a larger diameter")
        if was_sound and not _sound(shape):
            raise HDError("%s was not built: the kernel's result on %s is not a valid solid" % (label, target.Label),
                          "Change the diameter, the height or the section a little")
    except HDError:
        _remove([feature, sketch] + made)
        raise
    try:
        sketch.Visibility = False
    except Exception:
        pass
    doc.recompute()
    if len(solids.solids_of(feature.Shape)) > 1:
        try:
            solids.separate_solids(target, inside=operation == "cut")
        except Exception:
            _remove([feature, sketch] + made)
            raise
    return feature


def _sound(shape):
    return shape.isNull() or shape.isValid()


def _remove(objects):
    doc = None
    for obj in objects:
        doc = doc or getattr(obj, "Document", None)
        try:
            if obj.isDerivedFrom("PartDesign::Feature") and context.body_of(obj) is not None \
                    and not context.is_body(obj):
                context.remove_feature(obj)
            else:
                obj.Document.removeObject(obj.Name)
        except Exception as exc:
            log("could not remove %s: %s" % (getattr(obj, "Name", "?"), exc))
    if doc is not None:
        doc.recompute()


def profile_of(feature):
    value = getattr(feature, "Profile", None)
    if isinstance(value, (tuple, list)):
        value = value[0] if value else None
    return value


def is_coil(obj):
    try:
        if obj is None or obj.TypeId not in tuple(set(HELIX_TYPE.values())):
            return False
        return getattr(profile_of(obj), "Name", "").startswith("CoilProfile")
    except Exception:
        return False


PROPERTIES = dict(revolutions="Turns", height="Height", pitch="Pitch", taper="Angle", growth="Growth")


class Axis(object):
    def __init__(self, feature):
        place = geometry.global_placement(profile_of(feature))
        self.line = App.Vector(place.Base), place.Rotation.multVec(App.Vector(0, 1, 0))


def _section_of(sketch):
    drawn = list(sketch.Geometry)
    points = [p for g in drawn if isinstance(g, Part.LineSegment) for p in (g.StartPoint, g.EndPoint)]
    if len(drawn) == 1 and isinstance(drawn[0], Part.Circle):
        section, size, middle = "circular", 2.0 * drawn[0].Radius, drawn[0].Center.x
    elif len(points) == 2 * len(drawn) and len(drawn) in (3, 4):
        section = "square" if len(drawn) == 4 else "triangular"
        size = max(p.y for p in points) - min(p.y for p in points)
        middle = (max(p.x for p in points) + min(p.x for p in points)) / 2.0
    else:
        return None
    diameter = 2.0 * middle
    try:
        like = _profile_geometry(diameter, section, size)
    except HDError:
        return None

    def ends(rows):
        return sorted((round(p.x, 6), round(p.y, 6)) for g in rows for p in (g.StartPoint, g.EndPoint))
    if section != "circular" and ends(like) != ends(drawn) or abs(drawn[0].Center.y if section == "circular" else 0.0) > 1e-6:
        return None
    return diameter, section, size


def read(feature):
    if not is_coil(feature) or context.body_of(feature) is None:
        return None
    kind = next((k for k, (name, _index) in MODE_OF_TYPE.items() if name == str(feature.Mode)), None)
    held = _section_of(profile_of(feature))
    if kind is None or held is None or feature.Reversed:
        return None
    out = dict(kind=kind, left_handed=bool(feature.LeftHanded), diameter=held[0], section=held[1], section_size=held[2],
               operation="cut" if feature.TypeId == HELIX_TYPE["cut"] else "join")
    out.update((name, driven.now(feature, prop)) for name, prop in PROPERTIES.items())
    return out


def change(feature, axis_ref=None, *, diameter, kind, revolutions, height, pitch, taper, section, section_size, growth,
           left_handed):
    sketch, body = profile_of(feature), context.body_of(feature)
    if axis_ref is not None:
        source = axis_ref[0] if isinstance(axis_ref, (tuple, list)) else axis_ref
        if feature is source or feature in source.OutListRecursive:
            raise HDError("%s is made of %s" % (source.Label, feature.Label), "Pick an axis that is there before it")
        point, direction = resolve_axis(axis_ref)
    numbers = _helix_parameters(kind, revolutions, height, pitch, taper, growth)
    drawn = _profile_geometry(diameter, section, section_size)
    was_sound, loose = feature.BaseFeature is None or _sound(feature.BaseFeature.Shape), solids.loose_pieces(feature)
    for prop in PROPERTIES.values():
        feature.setExpression(prop, None)
    sketch.deleteAllGeometry()
    for element in drawn:
        sketch.addGeometry(element, False)
    if axis_ref is not None:
        sketch.Placement = geometry.global_placement(body).inverse().multiply(sketch_placement(point, direction))
    _apply(feature, kind, numbers, left_handed)
    feature.Document.recompute()
    shape = feature.Shape
    if not feature.isValid() or shape.isNull() or not shape.Solids or was_sound and not _sound(shape):
        raise HDError("%s could not be built (%s)" % (feature.Label, feature.getStatusString() or "the kernel refused it"),
                      "Try fewer revolutions, a smaller section or a larger diameter")
    solids.settle(feature, loose)
    log("coil %s changed" % feature.Label)
    return feature
