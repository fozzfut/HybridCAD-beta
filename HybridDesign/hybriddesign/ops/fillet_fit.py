# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Does the rolling ball of a fillet fit the faces of its edge? The check made before the kernel is asked."""
import math

import FreeCAD as App

SAMPLES = (0.15, 0.3, 0.5, 0.7, 0.85)
STEP_MM = 0.01
SMOOTH = 1e-6
EXACT_MARGIN = 1e-6
FREEFORM_MARGIN = 0.02
EXACT_KINDS = ("Part::GeomCylinder", "Part::GeomSphere")
PLANE = "Part::GeomPlane"
SHAPES_KEPT = 4


class Limit(object):
    __slots__ = ("face", "radius", "kind", "convex_edge")

    def __init__(self, face, radius, kind, convex_edge):
        self.face, self.radius, self.kind, self.convex_edge = face, float(radius), kind, convex_edge

    @property
    def margin(self):
        return EXACT_MARGIN if self.kind in EXACT_KINDS else FREEFORM_MARGIN

    def admits(self, radius):
        return float(radius) <= self.radius * (1.0 + self.margin)

    def __repr__(self):
        return "Limit(Face%d %s R%.6g %s)" % (self.face, self.kind, self.radius, "convex" if self.convex_edge else "concave")


class Misfit(object):
    __slots__ = ("index", "radius", "limit")

    def __init__(self, index, radius, limit):
        self.index, self.radius, self.limit = int(index), float(radius), limit

    def __repr__(self):
        return "Misfit(Edge%d r=%g > %r)" % (self.index, self.radius, self.limit)


_KEPT = []


def _entry(shape):
    for kept, found in _KEPT:
        try:
            if kept is shape or kept.isSame(shape):
                return found
        except Exception:
            continue
    found = {}
    _KEPT.append((shape, found))
    del _KEPT[:-SHAPES_KEPT]
    return found


def clear():
    del _KEPT[:]


def principal_towards(surface, u, v, towards):
    value = surface.value
    p = value(u, v)

    probe = 1e-6
    du_len = (value(u + probe, v) - value(u - probe, v)).Length / (2.0 * probe)
    dv_len = (value(u, v + probe) - value(u, v - probe)).Length / (2.0 * probe)
    if du_len < 1e-12 or dv_len < 1e-12:
        return None
    hu, hv = STEP_MM / du_len, STEP_MM / dv_len
    pu1, pu0 = value(u + hu, v), value(u - hu, v)
    pv1, pv0 = value(u, v + hv), value(u, v - hv)
    su = (pu1 - pu0) * (0.5 / hu)
    sv = (pv1 - pv0) * (0.5 / hv)
    suu = (pu1 + pu0 - p * 2.0) * (1.0 / (hu * hu))
    svv = (pv1 + pv0 - p * 2.0) * (1.0 / (hv * hv))
    suv = (value(u + hu, v + hv) - value(u + hu, v - hv) - value(u - hu, v + hv) + value(u - hu, v - hv)) \
        * (0.25 / (hu * hv))
    e, f, g = su.dot(su), su.dot(sv), sv.dot(sv)
    l, m, n = suu.dot(towards), suv.dot(towards), svv.dot(towards)
    a = e * g - f * f
    if a <= 1e-12 * e * g:
        return None

    b = -(e * n + g * l - 2.0 * f * m)
    c = l * n - m * m
    disc = max(b * b - 4.0 * a * c, 0.0)
    return (-b + math.sqrt(disc)) / (2.0 * a)


def _unit(vector):
    out = App.Vector(vector)
    if out.Length < 1e-12:
        return None
    out.normalize()
    return out


def _held(face, edge):
    for held in face.Edges:
        if held.isSame(edge):
            return held
    return None


def _read(shape, index):
    import Part
    edge = shape.getElement("Edge%d" % index)
    faces = shape.ancestorsOfType(edge, Part.Face)
    if len(faces) != 2:
        return []
    face1, face2 = faces
    surface1, surface2 = face1.Surface, face2.Surface
    kinds = (surface1.TypeId, surface2.TypeId)
    if kinds[0] == PLANE and kinds[1] == PLANE:
        return []
    if kinds[0] == PLANE:
        face1, face2, surface1, surface2, kinds = face2, face1, surface2, surface1, (kinds[1], kinds[0])
    held1 = _held(face1, edge)
    if held1 is None:
        return []
    first, last = edge.FirstParameter, edge.LastParameter
    middle = (first + last) / 2.0
    at = edge.valueAt(middle)
    n1 = _unit(face1.normalAt(*surface1.parameter(at)))
    n2 = _unit(face2.normalAt(*surface2.parameter(at)))
    t1 = App.Vector(held1.tangentAt(middle))
    if held1.Orientation == "Reversed":
        t1 = t1 * -1.0
    if n1 is None or n2 is None or t1.Length < 1e-12:
        return []
    d1 = n1.cross(t1)
    if d1.Length < 1e-12:
        return []
    lean = d1.dot(n2) / d1.Length
    if abs(lean) < SMOOTH:
        return []
    convex = lean < 0.0
    out = []
    for face, surface, kind in ((face1, surface1, kinds[0]), (face2, surface2, kinds[1])):
        if kind == PLANE:
            continue
        smallest = None
        for fraction in SAMPLES:
            point = edge.valueAt(first + fraction * (last - first))
            try:
                u, v = surface.parameter(point)
                normal = _unit(face.normalAt(u, v))
                if normal is None:
                    continue
                towards = normal * (-1.0 if convex else 1.0)
                k = principal_towards(surface, u, v, towards)
            except Exception:
                continue
            if k is None or k <= 0.0:
                continue
            radius = 1.0 / k
            if smallest is None or radius < smallest:
                smallest = radius
        if smallest is not None:
            if kind in EXACT_KINDS:
                try:
                    smallest = float(surface.Radius)
                except Exception:
                    pass
            try:
                position = int(shape.findSubShape(face)[1])
            except Exception:
                position = 0
            out.append(Limit(position, smallest, kind, convex))
    return out


def limits(shape, index):
    entry = _entry(shape)
    found = entry.get(index)
    if found is None:
        try:
            found = _read(shape, index)
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet fit: Edge%d not read (%s)\n" % (index, exc))
            found = []
        entry[index] = found
    return found


def misfits(shape, edges):
    out = []
    for index, radius in edges:
        tight = [limit for limit in limits(shape, index) if not limit.admits(radius)]
        if tight:
            out.append(Misfit(index, radius, min(tight, key=lambda limit: limit.radius)))
    return out


def _mm(value):
    return "%g" % round(float(value), 3)


def describe(found, named):
    by_face = {}
    for misfit in found:
        by_face.setdefault(misfit.limit.face, []).append(misfit)
    clauses = []
    for face in sorted(by_face):
        group = by_face[face]
        tightest = min(m.limit.radius for m in group)
        what = "round" if group[0].limit.kind in EXACT_KINDS else "curve"
        clauses.append("%s %s along Face%d, a %s of R%s mm: a fillet larger than that does not fit "
                       "inside it - use a radius under %s mm"
                       % (named([(m.index, m.radius) for m in group]), "runs" if len(group) == 1 else "run",
                          face, what, _mm(tightest), _mm(tightest)))
    return "; ".join(clauses)
