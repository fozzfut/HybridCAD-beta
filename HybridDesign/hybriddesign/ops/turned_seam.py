# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A fillet or a chamfer whose edge ends on or near the seam of a cylinder or a cone, built on the same body with that seam elsewhere."""
import math

import FreeCAD as App
import Part

KINDS = ("Part::GeomCylinder", "Part::GeomCone")
TOL = 1e-6
SHARE = 0.5


def _section(shape, edge):
    faces, most = shape.ancestorsOfType(edge, Part.Face), SHARE
    if len(faces) == 2:
        for k in (0.01, 0.5, 0.99):
            try:
                p = edge.valueAt(edge.FirstParameter + k * (edge.LastParameter - edge.FirstParameter))
                one, two = (f.normalAt(*f.Surface.parameter(p)) for f in faces)
                half = one.getAngle(two) / 2.0
            except Exception:
                continue
            most = max(most, math.tan(min(half, 1.57)) - half)
    return most


def _change(shape, result, edges):
    def most(rows):
        out = 0.0
        for index, size in rows:
            edge = shape.getElement("Edge%d" % index)
            out += _section(shape, edge) * float(size) ** 2 * (edge.Length + 4.0 * float(size))
        return out
    change = abs(abs(result.Volume) - abs(shape.Volume))
    if change <= 4.0 * most(edges):
        return change / most(edges)

    from hybriddesign.ops import fillet
    sizes = {}
    for index, size in edges:
        for name in fillet.tangent_chain(shape, ["Edge%d" % index]):
            sizes[int(name[4:])] = max(float(size), sizes.get(int(name[4:]), 0.0))
    return change / most(sizes.items())


def implausible(shape, result, edges):
    return _change(shape, result, edges) > 4.0


def impossible(shape, result, edges):
    return _change(shape, result, edges) > 10.0


REACH = 3.0


def _touched(shape, points, done=()):
    for k, face in enumerate(shape.Faces):
        surface = face.Surface
        if surface.TypeId not in KINDS or any(abs(face.Area - area) < 1e-6 * area and (face.CenterOfMass - centre).Length < 1e-5
                                              for area, centre in done):
            continue
        axis, foot = App.Vector(surface.Axis).normalize(), App.Vector(surface.Center)
        for p, reach in points:
            u = surface.parameter(p)[0] % (2.0 * math.pi)
            off = p - foot
            if min(u, 2.0 * math.pi - u) * (off - axis * off.dot(axis)).Length < TOL + reach and \
                    face.distToShape(Part.Vertex(p))[0] < TOL + reach:
                return k, face
    return None


def _free_angle(face):
    round_ = 2.0 * math.pi
    at = sorted(set(round(face.Surface.parameter(v.Point)[0] % round_, 7) for v in face.Vertexes))
    gaps = [((at[(i + 1) % len(at)] - u) % round_ or round_, u) for i, u in enumerate(at)]
    wide, start = max(gaps)
    return start + wide / 2.0


def _begun_elsewhere(shape, k, face):
    from hybriddesign.ops import offset_face
    surface = face.Surface
    axis, centre = App.Vector(surface.Axis).normalize(), App.Vector(surface.Center)
    levels = [(v.Point - centre).dot(axis) for v in face.Vertexes]
    line = surface.uIso(_free_angle(face))
    ends = []
    for level in (min(levels), max(levels)):
        here = line.value(0.0)
        way = line.value(1.0) - here
        ends.append(here + way * ((level - (here - centre).dot(axis)) / way.dot(axis)))
    wall = Part.LineSegment(*ends).toShape().revolve(centre, axis, 360.0)
    borders = [e for e in face.Edges if any(not other.isSame(face) for other in shape.ancestorsOfType(e, Part.Face))]
    cut, _parts = wall.generalFuse(borders, 1e-7)
    mine = []
    for piece in cut.Faces:
        spots = offset_face.samples(piece, 6)
        inside = [face.isInside(point, 1e-5, True) for point, _normal in spots]
        if inside and all(inside):
            mine.append(piece)
        elif any(inside):
            return None
    if not mine:
        return None
    sewn = Part.Compound([f for i, f in enumerate(shape.Faces) if i != k] + mine)
    sewn.sewShape(TOL)
    if len(sewn.Shells) != len(shape.Shells) or len(shape.Solids) != 1 or len(shape.Shells) != 1:
        return None
    solid = Part.Solid(sewn.Shells[0])
    if solid.Volume < 0:
        solid.reverse()
    same = solid.isValid() and abs(solid.Volume - shape.Volume) <= 1e-7 * abs(shape.Volume) and abs(
        solid.Area - shape.Area) <= 1e-7 * shape.Area
    return solid if same else None


def turned(shape, edges):
    from hybriddesign.ops import geometry
    work = [(shape.getElement("Edge%d" % index), size) for index, size in edges]
    points = [(v.Point, REACH * float(size)) for edge, size in work for v in edge.Vertexes]
    body, done, turned_one = geometry.unnamed(shape), [], False
    for _ in range(8):
        found = _touched(body, points, done)
        if found is None:
            break
        done.append((found[1].Area, found[1].CenterOfMass))
        again = _begun_elsewhere(body, *found)
        if again is not None:
            body, turned_one = again, True
    if not turned_one:
        return None
    out = []
    for edge, size in work:
        middle = Part.Vertex(edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0))
        there = [i for i, e in enumerate(body.Edges, 1) if geometry.curve_kind(e) == geometry.curve_kind(edge) and abs(e.Length - edge.Length) < 1e-5
                 and e.distToShape(middle)[0] < 1e-6]
        if len(there) != 1:
            return None
        out.append((there[0], size))
    return body, out
