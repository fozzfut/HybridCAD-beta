# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sketch constraints that FreeCAD has no command for: MidPoint, Concentric, Collinear, and Fix as one constraint."""
import FreeCAD as App
import Part
import Sketcher

from hybriddesign import HDError, log


EDGE, START, END, MID = 0, 1, 2, 3
H_AXIS, V_AXIS = -1, -2
CENTRED = ("Circle", "ArcOfCircle", "Ellipse", "ArcOfEllipse", "ArcOfHyperbola", "ArcOfParabola")


def element_ref(sketch, name):
    name = (name or "").split(".")[-1]
    try:
        if name.startswith("ExternalEdge"):
            return -2 - int(name[len("ExternalEdge"):]), EDGE
        if name.startswith("Edge"):
            return int(name[4:]) - 1, EDGE
        if name.startswith("Vertex"):
            geo, pos = sketch.getGeoVertexIndex(int(name[6:]) - 1)
            if geo == -2000:
                raise ValueError(name)
            return geo, pos
    except (ValueError, TypeError):
        raise HDError("%s is not an element of %s" % (name, sketch.Label))
    if name == "H_Axis":
        return H_AXIS, EDGE
    if name == "V_Axis":
        return V_AXIS, EDGE
    if name == "RootPoint":
        return H_AXIS, START
    raise HDError("%s is not sketch geometry" % (name or "Nothing"), "Pick lines, circles or points of the sketch")


def geometry(sketch, geo_id):
    if geo_id >= 0:
        return sketch.Geometry[geo_id]
    return sketch.ExternalGeo[-geo_id - 1]


def type_name(sketch, geo_id):
    return type(geometry(sketch, geo_id)).__name__


def is_point_geometry(sketch, geo_id):
    return type_name(sketch, geo_id) == "Point"


def _add(sketch, constraint, what, keep=()):
    temporary = []
    for geo in keep:
        if geo >= 0 and not is_blocked(sketch, geo):
            temporary.append(sketch.addConstraint(Sketcher.Constraint("Block", geo)))
    try:
        index = sketch.addConstraint(constraint)
    except Exception as exc:
        for t in reversed(temporary):
            sketch.delConstraint(t)
        raise HDError("%s could not be applied: %s" % (what, exc))
    held = sketch.solve() if temporary else None
    for t in reversed(temporary):
        sketch.delConstraint(t)
    index -= len(temporary)
    result = sketch.solve()
    if result != 0:
        sketch.delConstraint(index)
        sketch.solve()
        raise HDError("%s would over-constrain the sketch" % what,
                      "The geometry is already held in a way that contradicts it")
    log("%s added to %s (constraint %d, DoF %d%s)" % (what, sketch.Label, index, sketch.DoF,
                                                      ", held %s" % list(keep) if held == 0 else ""))
    return index


def _vertex_like(sketch, ref):
    geo, pos = ref
    return pos in (START, END, MID) or (pos == EDGE and is_point_geometry(sketch, geo))


def _as_point(sketch, ref):
    geo, pos = ref
    if pos == EDGE and is_point_geometry(sketch, geo):
        return geo, START
    return geo, pos


def midpoint(sketch, point_name, line_name):
    a, b = element_ref(sketch, point_name), element_ref(sketch, line_name)
    if not _vertex_like(sketch, a) and _vertex_like(sketch, b):
        a, b = b, a
    if not _vertex_like(sketch, a) or b[1] != EDGE or type_name(sketch, b[0]) != "LineSegment":
        raise HDError("MidPoint needs a point and a line", "Pick a point or a line end, then a line")
    point = _as_point(sketch, a)
    line = b[0]
    if point[0] == line:
        raise HDError("A line's own end cannot sit in its middle", "Pick a point of other geometry")
    if line < 0 and point[0] < 0:
        raise HDError("MidPoint needs geometry of the sketch", "Both picks are reference geometry")
    return _add(sketch, Sketcher.Constraint("Symmetric", line, START, line, END, point[0], point[1]), "MidPoint",
                keep=(line,))


def concentric(sketch, first_name, second_name):
    a, b = element_ref(sketch, first_name), element_ref(sketch, second_name)
    for geo, pos in (a, b):
        if type_name(sketch, geo) not in CENTRED or pos not in (EDGE, MID):
            raise HDError("Concentric needs two circles or arcs", "Pick circles, arcs or ellipses")
    if a[0] == b[0]:
        raise HDError("Pick two different circles or arcs")
    if a[0] < 0 and b[0] < 0:
        raise HDError("Concentric needs geometry of the sketch", "Both picks are reference geometry")
    return _add(sketch, Sketcher.Constraint("Coincident", a[0], MID, b[0], MID), "Concentric", keep=(a[0],))


def collinear(sketch, first_name, second_name):
    a, b = element_ref(sketch, first_name), element_ref(sketch, second_name)
    for geo, pos in (a, b):
        if pos != EDGE or type_name(sketch, geo) != "LineSegment":
            raise HDError("Collinear needs two lines", "Pick two lines")
    if a[0] == b[0]:
        raise HDError("Pick two different lines")
    if a[0] < 0 and b[0] < 0:
        raise HDError("Collinear needs geometry of the sketch", "Both picks are reference geometry")
    return _add(sketch, Sketcher.Constraint("Tangent", a[0], b[0]), "Collinear", keep=(a[0],))


BREAKABLE = ("LineSegment", "ArcOfCircle")


def intersections(sketch, geo_id, tol=1e-6):
    curve = sketch.Geometry[geo_id]
    edge = curve.toShape()
    others = [(g, sketch.Geometry[g]) for g in range(sketch.GeometryCount) if g != geo_id]
    others += [(-3 - i, geo) for i, geo in enumerate(list(sketch.ExternalGeo)[2:])]
    found = []
    for _gid, other in others:
        if type(other).__name__ == "Point":
            continue
        try:
            points = curve.intersectCC(other)
        except Exception:
            continue
        for p in points:
            v = App.Vector(p.X, p.Y, p.Z)
            param = edge.Curve.parameter(v)
            if param - edge.FirstParameter <= tol or edge.LastParameter - param <= tol:
                continue
            if edge.distToShape(Part.Vertex(v))[0] > tol:
                continue
            if not any((v - q).Length <= tol for _p, q in found):
                found.append((param, v))
    return [v for _param, v in sorted(found, key=lambda item: -item[0])]


def break_at_intersections(sketch, name):
    geo, pos = element_ref(sketch, name)
    if geo < 0 or pos != EDGE or type_name(sketch, geo) not in BREAKABLE:
        raise HDError("Break needs a line or an arc of the sketch", "Pick a line or an arc")
    points = intersections(sketch, geo)
    if not points:
        raise HDError("Nothing crosses %s" % name, "Break cuts a curve where other curves cross it")
    before = sketch.GeometryCount
    for point in points:
        try:
            sketch.split(geo, point)
        except Exception as exc:
            raise HDError("Break could not cut %s: %s" % (name, exc))
    _joints_as_coincident(sketch, {geo} | set(range(before, sketch.GeometryCount)))
    sketch.solve()
    added = sketch.GeometryCount - before
    log("break %s of %s at %d intersection(s)" % (name, sketch.Label, added))
    return added


def _joints_as_coincident(sketch, pieces):
    joints = [i for i, c in enumerate(sketch.Constraints)
              if c.Type == "Tangent" and c.First in pieces and c.Second in pieces and c.FirstPos == 2 and c.SecondPos == 1]
    for i in reversed(joints):
        c = sketch.Constraints[i]
        sketch.delConstraint(i)
        sketch.addConstraint(Sketcher.Constraint("Coincident", c.First, 2, c.Second, 1))


def is_blocked(sketch, geo_id):
    return any(c.Type == "Block" and c.First == geo_id for c in sketch.Constraints)


def fix(sketch, names):
    added = []
    refs = [element_ref(sketch, n) for n in names]
    if not refs:
        raise HDError("Nothing to fix", "Pick lines, circles or points of the sketch")
    for geo, pos in refs:
        if geo < 0:
            continue
        if pos == EDGE or is_point_geometry(sketch, geo):
            if is_blocked(sketch, geo):
                continue
            added.append(_add(sketch, Sketcher.Constraint("Block", geo), "Fix"))
        else:
            p = sketch.getPoint(geo, pos)
            added.append(_add(sketch, Sketcher.Constraint("DistanceX", geo, pos, p.x), "Fix"))
            added.append(_add(sketch, Sketcher.Constraint("DistanceY", geo, pos, p.y), "Fix"))
    if not added:
        raise HDError("Nothing left to fix", "The picked geometry is fixed already")
    return added
