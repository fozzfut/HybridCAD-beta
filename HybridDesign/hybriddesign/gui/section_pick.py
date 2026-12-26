# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The plane of a pick, for the Section: a flat face, an origin plane, a datum plane or a sketch - in WORLD coordinates."""
import FreeCAD as App

from hybriddesign import HDError

PLANE_TYPES = ("App::Plane", "PartDesign::Plane", "Part::Part2DObject", "Part::Plane")
TOLERANCE = 1e-7


def _matrix(pick, prefix):
    if not prefix:
        try:
            return pick.owner.getGlobalPlacement().toMatrix()
        except Exception:
            return App.Placement(pick.owner.Placement).toMatrix()
    from hybriddesign.ops import geometry
    return geometry.shown_matrix(pick.root, prefix)


def _flat(face):
    import Part
    surface = face.Surface
    if isinstance(surface, Part.Plane):
        return App.Vector(surface.Position), App.Vector(surface.Axis)
    try:
        plane = face.findPlane(TOLERANCE)
    except Exception:
        plane = None
    if plane is None:
        return None
    return App.Vector(plane.Position), App.Vector(plane.Axis)


def _outward(face, point):
    try:
        u, v = face.Surface.parameter(point)
        normal = face.normalAt(u, v)
    except Exception:
        normal = face.normalAt(*_centre_uv(face))
    return App.Vector(normal).normalize()


def _centre_uv(face):
    u0, u1, v0, v1 = face.ParameterRange
    return (u0 + u1) / 2.0, (v0 + v1) / 2.0


def _project(point, origin, normal):
    return point - normal * (point - origin).dot(normal)


def _shape_owner(obj):
    if obj is None:
        return None
    if obj.isDerivedFrom("App::Link") or obj.isDerivedFrom("App::LinkElement"):
        try:
            return obj.getLinkedObject(True)
        except Exception:
            return None
    return obj


def _name(pick):
    label = getattr(pick.owner, "Label", "") or getattr(pick.owner, "Name", "")
    name = "%s.%s" % (label, pick.element) if pick.element else label
    try:
        if pick.owner.Document is not pick.root.Document:
            from hybriddesign.gui import linked
            via = linked.occurrence(pick, pick.root.Document)
            if via is not None:
                name = "%s/%s" % (via.Label, name)
    except Exception:
        pass
    return name


def plane_of_pick(pick):
    from hybriddesign.gui import selection
    prefix, element = selection._split(pick.path or "")
    element = element or pick.element
    matrix = _matrix(pick, prefix)
    placement = App.Placement(matrix)
    picked = App.Vector(*pick.point) if pick.point is not None else None
    if picked is not None and picked.Length == 0.0:
        picked = None
    owner = _shape_owner(pick.owner)
    plane_like = owner is not None and any(owner.isDerivedFrom(t) for t in PLANE_TYPES)
    if element.startswith("Face") and owner is not None and owner.isDerivedFrom("Part::Feature"):
        shape = owner.Shape
        face = shape.getElement(element)

        local = App.Placement(shape.Placement).inverse().toMatrix()
        face = face.transformed(matrix.multiply(local))
        flat = _flat(face)
        if flat is None:
            raise HDError("%s is curved: the section needs a flat face or a plane" % _name(pick),
                          "Pick a flat face, an origin plane, a datum plane or a sketch")
        point, _axis = flat
        anchor = picked if picked is not None else face.CenterOfMass
        normal = _outward(face, _project(anchor, point, App.Vector(_axis).normalize()))
        origin = _project(anchor, point, normal)
    elif plane_like:
        normal = placement.Rotation.multVec(App.Vector(0, 0, 1)).normalize()
        origin = placement.Base if picked is None else _project(picked, placement.Base, normal)
    else:
        what = ("%s %s" % (_name(pick), "is an edge" if element.startswith("Edge") else "is a point")
                if element else "%s is not a plane" % _name(pick))
        raise HDError("%s: the section needs a flat face or a plane" % what,
                      "Pick a flat face, an origin plane, a datum plane or a sketch")
    return {"origin": (origin.x, origin.y, origin.z), "normal": (normal.x, normal.y, normal.z), "ref": _name(pick)}


def current_plane(doc=None):
    from hybriddesign.gui import selection
    for pick in reversed(selection.picks(doc)):
        try:
            return plane_of_pick(pick)
        except Exception:
            continue
    return None
