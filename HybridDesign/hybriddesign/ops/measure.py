# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What HD's Measure reads off a pair of picked elements."""
import math

import FreeCAD as App
import Part

from hybriddesign import HDError

TOL = 1e-7
PARALLEL = 1e-9


def sub_shape(obj, sub):
    if obj is None:
        raise HDError("Nothing to measure", "Pick an element in the 3D view")
    try:
        shape = obj.getSubObject(sub) if sub else obj.getSubObject("")
    except Exception:
        shape = None
    if shape is None:
        shape = getattr(obj, "Shape", None)
        if shape is not None and sub:
            try:
                shape = shape.getElement(sub)
            except Exception:
                shape = None
    if shape is None or getattr(shape, "isNull", lambda: True)():
        raise HDError("%s is not an element of %s" % (sub or "?", getattr(obj, "Label", obj)),
                      "Pick it again")
    return shape


def round_of(shape):
    if shape is None:
        return None
    kind = shape.ShapeType
    if kind == "Edge":
        curve = getattr(shape, "Curve", None)
        if isinstance(curve, Part.Circle):
            return ("circle", float(curve.Radius), App.Vector(curve.Center), App.Vector(curve.Axis))
        return None
    if kind == "Face":
        surface = shape.Surface
        if isinstance(surface, Part.Cylinder):
            return ("cylinder", float(surface.Radius), App.Vector(surface.Center),
                    App.Vector(surface.Axis))
        if isinstance(surface, Part.Sphere):
            return ("sphere", float(surface.Radius), App.Vector(surface.Center),
                    App.Vector(0, 0, 1))
        if isinstance(surface, Part.Toroid):
            return ("torus", float(surface.MinorRadius), App.Vector(surface.Center),
                    App.Vector(surface.Axis))
    return None


def centre_of(shape):
    if shape is None:
        return None
    if shape.ShapeType == "Vertex":
        return App.Vector(shape.Point)
    round_pick = round_of(shape)
    if round_pick is not None:
        return App.Vector(round_pick[2])
    return None


def direction_of(shape):
    if shape is None:
        return None
    if shape.ShapeType == "Edge":
        curve = getattr(shape, "Curve", None)
        if isinstance(curve, Part.Line):
            return ("line", App.Vector(curve.Direction).normalize())
        if isinstance(curve, Part.Circle):
            return ("line", App.Vector(curve.Axis).normalize())
        return None
    if shape.ShapeType == "Face":
        surface = shape.Surface
        if isinstance(surface, Part.Plane):
            point = surface.value(*surface.parameter(shape.CenterOfMass))
            try:
                u, v = surface.parameter(point)
                normal = App.Vector(shape.normalAt(u, v)).normalize()
            except Exception:
                normal = App.Vector(surface.Axis).normalize()
            return ("normal", normal)
        if isinstance(surface, (Part.Cylinder, Part.Cone, Part.Toroid)):
            return ("line", App.Vector(surface.Axis).normalize())
    return None


def slope_of(shape):
    if shape is not None and shape.ShapeType == "Face" and isinstance(shape.Surface, Part.Cone):
        return abs(float(shape.Surface.SemiAngle))
    return None


def length_of(shape):
    if shape is None:
        return None
    if shape.ShapeType == "Edge":
        return ("length", float(shape.Length))
    if shape.ShapeType == "Face":
        return ("area", float(shape.Area))
    return None


def closest_points(a, b):
    if a.ShapeType == "Vertex" and b.ShapeType == "Vertex":
        pa, pb = App.Vector(a.Point), App.Vector(b.Point)
        return (pa - pb).Length, pa, pb
    distance, points, _info = a.distToShape(b)
    pa, pb = points[0]
    return float(distance), App.Vector(pa), App.Vector(pb)


def angle_between(a, b):
    da, db = direction_of(a), direction_of(b)
    if da is None or db is None:
        return None
    kind_a, va = da
    kind_b, vb = db
    dot = max(-1.0, min(1.0, va.dot(vb)))
    if kind_a == kind_b:
        return math.acos(abs(dot))
    return math.pi / 2.0 - math.acos(abs(dot))


def parallel(a, b):
    angle = angle_between(a, b)
    return angle is not None and angle < 1e-9


def pair(a, b):
    distance, pa, pb = closest_points(a, b)
    out = {"distance": distance, "from": pa, "to": pb, "delta": pb - pa}
    ca, cb = centre_of(a), centre_of(b)
    if ca is not None and cb is not None:
        out["centre_from"] = ca
        out["centre_to"] = cb
        out["centres"] = (cb - ca).Length
        out["centre_delta"] = cb - ca
    angle = angle_between(a, b)
    if angle is not None:
        out["angle"] = angle
    return out


def single(shape):
    out = {}
    point = centre_of(shape)
    if point is not None:
        out["position"] = point
    round_pick = round_of(shape)
    if round_pick is not None:
        out["kind"], out["radius"], out["centre"], out["axis"] = round_pick
        out["diameter"] = 2.0 * round_pick[1]
    slope = slope_of(shape)
    if slope is not None:
        out["half_angle"] = slope
    size = length_of(shape)
    if size is not None:
        out[size[0]] = size[1]
    return out


def _length_text(value):
    try:
        return App.Units.Quantity(float(value), App.Units.Length).getUserPreferred()[0]
    except Exception:
        return "%.3f mm" % float(value)


def _angle_text(radians):
    try:
        return App.Units.Quantity(math.degrees(float(radians)), App.Units.Angle).getUserPreferred()[0]
    except Exception:
        return "%.3f deg" % math.degrees(float(radians))


def _area_text(value):
    try:
        return App.Units.Quantity(float(value), App.Units.Area).getUserPreferred()[0]
    except Exception:
        return "%.3f mm^2" % float(value)


def pair_lines(data, angle_limit=1e-9):
    lines = ["Distance: %s" % _length_text(data["distance"])]
    delta = data["delta"]
    lines.append("dX %s   dY %s   dZ %s" % (_length_text(abs(delta.x)), _length_text(abs(delta.y)),
                                            _length_text(abs(delta.z))))
    if "centres" in data and data["centres"] > TOL and abs(data["centres"] - data["distance"]) > TOL:
        lines.append("Centres: %s" % _length_text(data["centres"]))
    if "angle" in data and data["angle"] > angle_limit:
        lines.append("Angle: %s" % _angle_text(data["angle"]))
    return lines


def single_lines(data):
    lines = []
    if "diameter" in data:
        lines.append("Diameter: %s" % _length_text(data["diameter"]))
        lines.append("Radius: %s" % _length_text(data["radius"]))
    if "half_angle" in data:
        lines.append("Cone half angle: %s" % _angle_text(data["half_angle"]))
    if "length" in data:
        lines.append("Length: %s" % _length_text(data["length"]))
    if "area" in data:
        lines.append("Area: %s" % _area_text(data["area"]))
    if "position" in data and not lines:
        point = data["position"]
        lines.append("X %s   Y %s   Z %s" % (_length_text(point.x), _length_text(point.y),
                                             _length_text(point.z)))
    elif "position" in data and "diameter" in data:
        point = data["position"]
        lines.append("Centre X %s   Y %s   Z %s" % (_length_text(point.x), _length_text(point.y),
                                                    _length_text(point.z)))
    return lines


def anchor(data):
    if "from" in data and "to" in data:
        return (App.Vector(data["from"]) + App.Vector(data["to"])) * 0.5
    for key in ("centre", "position"):
        if key in data:
            return App.Vector(data[key])
    return App.Vector()
