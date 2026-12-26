# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Names an element by what made it: "the end face of Extrude3", "a side face of Pad (from sketch S2)"."""
import FreeCAD as App

ON_TOL = 1e-6


def _point_on(face):
    from hybriddesign.ops import offset_face
    rows = offset_face.samples(face, 1)
    return rows[0] if rows else (None, None)


def _contains(shape, face, point, normal):
    import Part
    vertex = Part.Vertex(point)
    for f in shape.Faces:
        try:
            if f.Surface.__class__ is not face.Surface.__class__:
                continue
            if f.distToShape(vertex)[0] > ON_TOL:
                continue
            u, v = f.Surface.parameter(point)
            if f.normalAt(u, v).getAngle(normal) > 1e-4:
                continue
            return True
        except Exception:
            continue
    return False


def _history(body):
    try:
        return [o for o in body.Group if o.isDerivedFrom("PartDesign::Feature")]
    except Exception:
        return []


def _role(feature, face):
    t = feature.TypeId
    if t in ("PartDesign::Fillet", "PartDesign::Chamfer") or getattr(feature, "HDKind", "") == "HDChamfer":
        return "blend"
    if t == "PartDesign::Hole":
        return "hole wall"
    profile = getattr(feature, "Profile", None)
    sketch = profile[0] if isinstance(profile, tuple) else profile
    try:
        plane = sketch.Placement
        normal = plane.Rotation.multVec(App.Vector(0, 0, 1))
        u, v = face.Surface.parameter(face.CenterOfMass)
        n = face.normalAt(u, v)
        if abs(abs(n.dot(normal)) - 1.0) < 1e-6:
            d = (face.CenterOfMass - plane.Base).dot(normal)
            return "start" if abs(d) < 1e-6 else "end"
        return "side (from %s)" % sketch.Label
    except Exception:
        return "face"


def describe(obj, element):
    try:
        source = obj.Tip if obj.TypeId == "PartDesign::Body" and obj.Tip is not None else obj
        face = source.Shape.getElement(element)
    except Exception:
        return None
    if getattr(face, "ShapeType", "") != "Face":
        return None
    body = obj if obj.TypeId == "PartDesign::Body" else None
    if body is None:
        try:
            from hybriddesign.ops import context
            body = context.body_of(obj)
        except Exception:
            body = None
    if body is None:
        return None
    point, normal = _point_on(face)
    if point is None:
        return None
    for feature in _history(body):
        try:
            shape = feature.Shape
        except Exception:
            continue
        if shape.isNull():
            continue
        if _contains(shape, face, point, normal):
            role = _role(feature, face)
            if role == "blend":
                return "a blend face of %s" % feature.Label
            if role == "hole wall":
                return "a wall of %s" % feature.Label
            if role in ("start", "end"):
                return "the %s face of %s" % (role, feature.Label)
            if role.startswith("side"):
                return "a %s face of %s" % (role, feature.Label)
            return "a face of %s" % feature.Label
    return None
