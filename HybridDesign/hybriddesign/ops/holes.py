# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The holes of a body grouped by diameter and type, so one Press Pull resizes them all."""
import math

import FreeCAD as App
import Part

from hybriddesign import HDError


RADIUS_TOL = 1e-4

DEPTH_TOL = 1e-3

AXIS_TOL = 1e-4

FULL_TURN = 2.0 * math.pi
SPAN_TOL = 1e-3

TINY = 1e-12


class Hole(object):
    __slots__ = ("name", "index", "radius", "depth", "blind", "span", "centre", "axis", "extras",
                 "v0", "v1", "bore", "full", "mates")

    def __init__(self, name, index, radius, depth, blind, span, centre, axis):
        self.name = name
        self.index = index
        self.radius = radius
        self.depth = depth
        self.blind = blind
        self.span = span
        self.centre = centre
        self.axis = axis
        self.extras = []
        self.v0 = 0.0
        self.v1 = float(depth)
        self.bore = None
        self.full = True
        self.mates = []

    @property
    def diameter(self):
        return 2.0 * self.radius

    def kind(self):
        return "blind" if self.blind else "through"

    def describe(self):
        return "d%g %s, %g mm deep" % (round(self.diameter, 6), self.kind(), round(self.depth, 6))

    def describe_noun(self):
        return "d%g %s hole, %g mm deep" % (round(self.diameter, 6), self.kind(), round(self.depth, 6))

    def __repr__(self):
        return "Hole(%s, %s)" % (self.name, self.describe())


def _canonical_axis(axis):
    axis = App.Vector(axis).normalize()
    for value in (axis.x, axis.y, axis.z):
        if abs(value) > 1e-9:
            return axis if value > 0 else axis * -1.0
    return axis


def _axis_key(surface):
    axis = _canonical_axis(surface.Axis)
    centre = App.Vector(surface.Center)
    foot = centre - axis * centre.dot(axis)
    return (round(axis.x, 6), round(axis.y, 6), round(axis.z, 6),
            round(foot.x / AXIS_TOL), round(foot.y / AXIS_TOL), round(foot.z / AXIS_TOL))


def _inside_normal(face, box=None):
    try:
        u0, u1, v0, v1 = box if box is not None else face.ParameterRange
    except Exception:
        return None, None
    for fu, fv in ((0.5, 0.5), (0.25, 0.5), (0.75, 0.5), (0.5, 0.25), (0.5, 0.75),
                   (0.125, 0.5), (0.875, 0.5)):
        u = u0 + (u1 - u0) * fu
        v = v0 + (v1 - v0) * fv
        try:
            if not face.isPartOfDomain(u, v):
                continue
            normal = App.Vector(face.normalAt(u, v))
            if normal.Length < TINY:
                continue
            return face.Surface.value(u, v), normal.normalize()
        except Exception:
            continue
    return None, None


def _points_at_axis(surface, point, normal):
    axis = App.Vector(surface.Axis).normalize()
    radial = point - App.Vector(surface.Center)
    radial = radial - axis * radial.dot(axis)
    if radial.Length < TINY:
        return False
    return normal.dot(radial) < 0.0


def is_hole_wall(face):
    if not isinstance(face.Surface, Part.Cylinder):
        return False
    point, normal = _inside_normal(face)
    if point is None:
        return False
    return _points_at_axis(face.Surface, point, normal)


def _circle(edge):
    try:
        curve = edge.Curve
    except Exception:
        return None
    return curve if isinstance(curve, Part.Circle) else None


def _cap_circles(faces):
    out = {}
    for face in faces:
        try:
            edges = face.OuterWire.Edges
        except Exception:
            continue
        if len(edges) != 1 or _circle(edges[0]) is None:
            continue
        out[edges[0].hashCode()] = face
    return out


def _wall(face, index, caps, surface, box):
    try:
        u0, u1, v0, v1 = box
    except Exception:
        return None
    depth = abs(v1 - v0)
    span = abs(u1 - u0)
    blind = False
    for edge in face.Edges:
        if _circle(edge) is None:
            continue
        if edge.hashCode() in caps:
            blind = True
            break
    hole = Hole("Face%d" % index, index, float(surface.Radius), float(depth), blind, float(span),
                App.Vector(surface.Center), _canonical_axis(surface.Axis))
    hole.v0, hole.v1 = float(min(v0, v1)), float(max(v0, v1))
    return hole


def _bores(found):
    groups = {}
    for key, hole in found:
        groups.setdefault((key, round(hole.radius / RADIUS_TOL)), []).append(hole)
    bore = 0
    for members in groups.values():
        members.sort(key=lambda h: h.v0)
        cluster, top = [], None
        for hole in members:
            if cluster and hole.v0 > top + DEPTH_TOL:
                _one_bore(cluster, bore)
                bore += 1
                cluster, top = [], None
            cluster.append(hole)
            top = hole.v1 if top is None else max(top, hole.v1)
        if cluster:
            _one_bore(cluster, bore)
            bore += 1


def _one_bore(cluster, number):
    span = sum(h.span for h in cluster)
    depth = max(h.v1 for h in cluster) - min(h.v0 for h in cluster)
    blind = any(h.blind for h in cluster)
    names = [h.name for h in cluster]
    for hole in cluster:
        hole.bore = number
        hole.span = float(span)
        hole.full = span >= FULL_TURN - SPAN_TOL
        hole.depth = float(depth)
        hole.blind = blind
        hole.mates = [name for name in names if name != hole.name]


def holes(shape):
    if shape is None or shape.isNull():
        return []
    faces = shape.Faces
    caps = _cap_circles(faces)
    found = []
    by_axis = {}

    for index, face in enumerate(faces, 1):
        try:
            surface = face.Surface
            cylinder = isinstance(surface, Part.Cylinder)
            if not cylinder and not isinstance(surface, Part.Cone):
                continue
            box = face.ParameterRange
            point, normal = _inside_normal(face, box)
            if point is None or not _points_at_axis(surface, point, normal):
                continue
        except Exception:
            continue
        key = _axis_key(surface)
        by_axis.setdefault(key, []).append("Face%d" % index)
        if not cylinder:
            continue
        try:
            hole = _wall(face, index, caps, surface, box)
        except Exception:
            hole = None
        if hole is not None:
            found.append((key, hole))
    _bores(found)
    out = []
    for key, hole in found:
        hole.extras = [name for name in by_axis.get(key, ())
                       if name != hole.name and name not in hole.mates]
        out.append(hole)
    out.sort(key=lambda h: h.index)
    return out


def hole_at(shape, face_name):
    for hole in holes(shape):
        if hole.name == face_name:
            return hole
    face = None
    try:
        face = shape.getElement(face_name)
    except Exception:
        pass
    if face is None or face.isNull():
        raise HDError("%s is not a face of this body" % face_name, "Pick a face again")

    if not isinstance(face, Part.Face):
        raise HDError("%s is not a face of this body" % face_name,
                      "Pick a cylindrical face inside a hole")
    if isinstance(face.Surface, Part.Cylinder):
        raise HDError("%s is a round boss, not a hole" % face_name,
                      "Pick the wall inside a hole - the face the material surrounds")
    raise HDError("%s is not the wall of a hole" % face_name,
                  "Pick a cylindrical face inside a hole")


def matches(a, b, radius_tol=RADIUS_TOL, depth_tol=DEPTH_TOL):
    if abs(a.radius - b.radius) > radius_tol:
        return False
    if bool(a.blind) != bool(b.blind):
        return False
    if not a.blind:
        return True
    return abs(a.depth - b.depth) <= depth_tol


def same_holes(shape, face_name, counterbores=False,
               radius_tol=RADIUS_TOL, depth_tol=DEPTH_TOL):
    found = holes(shape)
    picked = next((h for h in found if h.name == face_name), None)
    if picked is None:
        hole_at(shape, face_name)
        raise HDError("%s is not the wall of a hole" % face_name,
                      "Pick a cylindrical face inside a hole")
    if not picked.full:
        raise HDError("%s does not go the whole way round: it is the end of a slot, or a hole the "
                      "edge has broken into" % face_name,
                      "Pick the wall of a whole round hole - a part of one is not a hole, and "
                      "resizing it with them would deform the slot")
    group = [h for h in found if h.full and matches(h, picked, radius_tol, depth_tol)]
    group.sort(key=lambda h: (h.name != face_name, h.index))
    names = []
    for hole in group:
        names.append(hole.name)
        if counterbores:
            for extra in hole.extras:
                if extra not in names:
                    names.append(extra)
    return names, picked, len(set(h.bore for h in group))


def summary(picked, count, faces, counterbores):
    if count <= 1:
        return "%s is the only %s, in this body" % (picked.name, picked.describe_noun())
    extra = ""
    if counterbores and len(faces) > count:
        extra = ", %d faces with the counterbores" % len(faces)
    return "%d holes %s%s" % (count, picked.describe(), extra)
