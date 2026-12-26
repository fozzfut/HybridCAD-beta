# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Geometry helpers shared by the composite operations."""
import FreeCAD as App
import Part

from hybriddesign import HDError

TOL = 1e-4


def sub_shape(obj, sub):
    if not sub:
        shape = obj.getSubObject("", retType=0) if hasattr(obj, "getSubObject") else obj.Shape
        return shape if shape is not None else obj.Shape
    shape = obj.getSubObject(sub, retType=0)
    if shape is None or shape.isNull():
        raise HDError("Element %s not found on %s" % (sub, obj.Label))
    return shape


def unnamed(shape):
    out = unnamed_same(shape)

    return out if out is None or out.isNull() else out.transformed(App.Matrix(), False)


def unnamed_same(shape):
    if shape is None or shape.isNull():
        return shape
    out = Part.Shape(shape)
    way = out.Orientation
    out.Orientation = "Forward" if way == "Reversed" else "Reversed"
    out.Orientation = way
    out.Hasher = None
    out.Tag = 0
    return out


KEPT = "_Part_ShapeCache"
LINK_KINDS = ("App::Link", "App::LinkElement")
HOLDERS = ("App::Part", "Assembly::AssemblyObject", "App::DocumentObjectGroup", "App::LinkGroup")


def forget_kept(obj):
    seen, todo = [obj], [obj]
    while todo:
        one = todo.pop()
        for o in one.InList:
            kind = getattr(o, "TypeId", "")
            if o in seen or not (kind in LINK_KINDS and o.LinkedObject is one or kind in HOLDERS and one in o.Group):
                continue
            seen.append(o)
            todo.append(o)
            if KEPT in o.PropertiesList:
                setattr(o, KEPT, None)


def has_solid(shape):
    return shape.countElement("Solid") > 0


def shown_matrix(root, path):
    matrix = root.getSubObject(path, retType=4)
    if matrix is None:
        raise TypeError("'NoneType' object is not subscriptable")
    return matrix


def global_placement(obj):
    from hybriddesign.ops import context
    try:
        own = obj.getGlobalPlacement()
    except Exception:
        own = App.Placement(obj.Placement)
        try:
            parent = context.parent_container(obj)
        except Exception:
            parent = None
        if parent is None or parent is obj:
            return own
        if parent is context.absorber(obj):
            parent = context.body_of(parent) or parent
        return global_placement(parent).multiply(own)
    combine = context.carrying_combine(obj)
    host = context.body_of(combine) if combine is not None else None
    return own if host is None else global_placement(host).multiply(own)


def global_shape(obj, sub=""):
    if sub:
        own = obj.Shape
        el = own.getElement(sub)
        if el is None or el.isNull():
            raise HDError("Element %s not found on %s" % (sub, obj.Label))
        el = el.copy()
        el.Placement = global_placement(obj).multiply(own.Placement.inverse()).multiply(el.Placement)
        return el
    sh = obj.Shape.copy()
    sh.Placement = global_placement(obj)
    return sh


def own_tool(feature):
    shape = getattr(feature, "AddSubShape", None)
    if shape is None or shape.isNull():
        return feature.Shape.copy()
    shape = shape.copy()
    shape.Placement = feature.Placement.multiply(shape.Placement)
    return shape


def centre_of_mass(shape):
    total, moment = 0.0, App.Vector()
    for solid in shape.Solids:
        volume = solid.Volume
        if volume > 1e-12:
            moment += solid.CenterOfMass * volume
            total += volume
    if total > 1e-12:
        return moment * (1.0 / total)
    centre = getattr(shape, "CenterOfGravity", None)
    return App.Vector(centre) if centre is not None else None


def global_unnamed(obj, exact=True):
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return None
    out = bare(shape) if exact else unnamed(shape)
    out.Placement = global_placement(obj)
    return out


def bare(shape):
    if shape is None or shape.isNull():
        return shape
    from hybriddesign.ops import mesh_box
    try:
        return mesh_box.bare_copy(shape)
    except TypeError:
        out = unnamed(shape.copy(False, False))
        out.Placement = shape.Placement
        return out


def is_planar(face):
    return isinstance(face.Surface, Part.Plane)


def curve_kind(edge):
    try:
        return type(edge.Curve).__name__
    except Exception:
        return None


def is_straight(edge):
    return isinstance(edge.Curve, (Part.Line, Part.LineSegment))


def is_cylindrical(face):
    return isinstance(face.Surface, Part.Cylinder)


def face_plane(face):
    if not is_planar(face):
        raise HDError("Face is not planar", "Pick a flat face")
    normal = face.normalAt(*face.Surface.parameter(face.CenterOfMass))
    return face.CenterOfMass, normal.normalize()


def cylinder_axis(face):
    if not is_cylindrical(face):
        raise HDError("Face is not cylindrical", "Pick a cylindrical face")
    s = face.Surface
    return App.Vector(s.Center), App.Vector(s.Axis).normalize()


def project_to_plane(point, plane_point, normal):
    d = (point - plane_point).dot(normal)
    return point - normal * d


def world_to_local(obj, point):
    return global_placement(obj).inverse().multVec(App.Vector(point))


def local_to_world(obj, point):
    return global_placement(obj).multVec(App.Vector(point))


def solid_count(shape):
    if shape is None or shape.isNull():
        return 0
    return len(shape.Solids)


def is_valid_single_solid(shape):
    return shape is not None and not shape.isNull() and shape.isValid() and len(shape.Solids) == 1


def midpoint(a, b):
    return (App.Vector(a) + App.Vector(b)) * 0.5


def faces_parallel(fa, fb, tol=1e-6):
    _, na = face_plane(fa)
    _, nb = face_plane(fb)
    return abs(abs(na.dot(nb)) - 1.0) < tol


def bbox_of(objs):
    box = None
    for o in objs:
        sh = getattr(o, "Shape", None)
        if sh is None or sh.isNull():
            continue
        b = sh.BoundBox
        box = b if box is None else box.united(b)
    return box
