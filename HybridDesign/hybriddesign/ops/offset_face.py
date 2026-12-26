# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Offset Face: move picked faces of a solid along their normals, the faces around them following."""
import math
import time

import FreeCAD as App
from hybriddesign import main_thread
import Part

from hybriddesign.ops import refusal as refusing

FEATURE_TYPE = "PartDesign::FeaturePython"
KIND = "HDOffsetFace"


MODE_CHAIN = "Offset with faces"
MODE_ROLL = "Keep fillet radius"
MODES = (MODE_CHAIN, MODE_ROLL)
TOL = 1e-7
ON_FACE = 1e-5


SPLIT_FUZZY = 1e-6
TANGENT_ANGLE = 1e-4
SAMPLES = 24
NAMED_LIMIT = 8
LIMIT_BUDGET_S = 1.0
LIMIT_RESOLUTION = 0.01


class OffsetRefused(ValueError):
    def __init__(self, message, hint="", limit=None):
        ValueError.__init__(self, "%s - %s" % (message, hint) if hint else message)
        self.message = message
        self.hint = hint
        self.limit = limit


def is_offset_face(obj):
    try:
        return (obj is not None and obj.TypeId == FEATURE_TYPE
                and getattr(obj, "HDKind", "") == KIND)
    except Exception:
        return False


def face_index(name):
    text = str(name)
    if not text.startswith("Face") or not text[4:].isdigit() or int(text[4:]) < 1:
        raise ValueError("%s is not a face name" % text)
    return int(text[4:])


def _mm(value):
    return "%.3f mm" % float(value)


def _kernel_text(exc):
    text = str(exc).strip() or exc.__class__.__name__
    return text.splitlines()[0][:160]


def _named(indices, limit=NAMED_LIMIT):
    names = ["Face%d" % i for i in indices]
    text = ", ".join(names[:limit])
    if len(names) > limit:
        text += " and %d more" % (len(names) - limit)
    return text


def _kind(surface):
    return surface.__class__.__name__


def samples(face, limit=SAMPLES):
    try:
        key = (face.hashCode(), limit)
        for known, points in _SAMPLES.get(key, ()):
            if known.isEqual(face):
                return [(App.Vector(p), App.Vector(n)) for p, n in points]
    except Exception:
        return _read_samples(face, limit)
    out = _read_samples(face, limit)
    if len(_SAMPLES) >= SAMPLES_KEEP:
        _SAMPLES.clear()
    _SAMPLES.setdefault(key, []).append((face, [(App.Vector(p), App.Vector(n)) for p, n in out]))
    return out


_SAMPLES = {}
SAMPLES_KEEP = 2048


def _read_samples(face, limit):
    from hybriddesign.ops.meshing import triangulate
    surface = face.Surface
    linear = max(face.BoundBox.DiagonalLength / 20.0, 1e-3)
    out = []

    for angular in (0.5, 0.1):
        try:
            verts, tris = triangulate(face, linear, angular)
        except Exception:
            verts, tris = [], []
        step = max(1, len(tris) // limit) if tris else 1
        for tri in tris[::step]:
            centre = (verts[tri[0]] + verts[tri[1]] + verts[tri[2]]) * (1.0 / 3.0)
            try:
                u, v = surface.parameter(centre)
                if not face.isPartOfDomain(u, v):
                    continue
                normal = App.Vector(face.normalAt(u, v))
                if normal.Length < 1e-12:
                    continue
                out.append((surface.value(u, v), normal.normalize()))
            except Exception:
                continue
        if out:
            break
    return out


def _normal_at(face, point):
    u, v = face.Surface.parameter(point)
    return App.Vector(face.normalAt(u, v)).normalize()


def exact_box(shape, strict=False):
    try:
        key = shape.hashCode()
    except Exception:
        key = None
    if key is not None:
        for cached, box in _BOXES.get(key, ()):
            try:
                if cached.isSame(shape):
                    return App.BoundBox(box)
            except Exception:
                break
    try:
        box = shape.optimalBoundingBox(False, False)
    except Exception:
        if strict:
            raise
        return App.BoundBox(shape.BoundBox)
    if key is not None:
        if len(_BOXES) >= BOXES_KEEP:
            _BOXES.clear()
        _BOXES.setdefault(key, []).append((shape, App.BoundBox(box)))
    return App.BoundBox(box)


def loose_box(shape):
    box = shape.cleaned().BoundBox
    box.enlarge(LOOSE)
    return box


def _meets(shape, box):
    try:
        if not loose_box(shape).intersect(box):
            return False
    except Exception:
        pass
    return exact_box(shape).intersect(box)


LOOSE = 1e-3
_BOXES = {}
BOXES_KEEP = 4096


RADIUS_KINDS = ("Cylinder", "Sphere", "Toroid")


class VanishRefused(OffsetRefused):
    pass


class RadiusLimit(OffsetRefused):
    def __init__(self, limit, value):
        OffsetRefused.__init__(self, "", limit=limit)
        self.value = value


class RingLimit(OffsetRefused):
    def __init__(self, limit, value, major):
        OffsetRefused.__init__(self, "", limit=limit)
        self.value = value
        self.major = major


def _axis_frame(surface):
    return App.Vector(surface.Center), App.Vector(surface.Axis).normalize()


def _turned_like(solid, surface, origin):
    centre, axis = _axis_frame(surface)
    out = surface.value(0.0, 0.0) - centre
    out = out - axis * out.dot(axis)
    if out.Length < 1e-9:
        out = axis.cross(App.Vector(0, 0, 1) if abs(axis.z) < 0.9 else App.Vector(1, 0, 0))
    out.normalize()
    side = axis.cross(out)
    matrix = App.Matrix(out.x, side.x, axis.x, origin.x, out.y, side.y, axis.y, origin.y,
                        out.z, side.z, axis.z, origin.z, 0.0, 0.0, 0.0, 1.0)
    return solid.transformed(matrix, copy=True)


def _tube_centre(surface, point):
    centre, axis = _axis_frame(surface)
    rel = point - centre
    radial = rel - axis * rel.dot(axis)
    if radial.Length < 1e-12:
        return centre
    return centre + radial.normalize() * surface.MajorRadius


def _radial_sign(surface, point, normal):
    kind = _kind(surface)
    if kind == "Toroid":
        radial = point - _tube_centre(surface, point)
    else:
        centre = App.Vector(surface.Center)
        radial = point - centre
        if kind == "Cylinder":
            axis = App.Vector(surface.Axis).normalize()
            radial = radial - axis * radial.dot(axis)
    return 1.0 if normal.dot(radial) > 0 else -1.0


def new_radius(face, distance, where):
    point, normal = where
    surface = face.Surface
    radius = surface.MinorRadius if _kind(surface) == "Toroid" else surface.Radius
    return radius + _radial_sign(surface, point, normal) * distance


def _meridian(surface, point, normal):
    centre, axis = _axis_frame(surface)
    rel = point - centre
    h = rel.dot(axis)
    radial = rel - axis * h
    if radial.Length < 1e-9:
        return None
    er = App.Vector(radial).normalize()
    nr, nh = normal.dot(er), normal.dot(axis)
    length = math.hypot(nr, nh)
    if length < 1e-12:
        return None
    return (centre, axis, er), radial.Length, h, nr / length, nh / length


def _in_space(frame, r, h):
    centre, axis, er = frame
    return centre + er * r + axis * h


def _clip_outside_axis(polygon):
    out = []
    for i, a in enumerate(polygon):
        b = polygon[(i + 1) % len(polygon)]
        if a[0] >= 0.0:
            out.append(a)
        if (a[0] >= 0.0) != (b[0] >= 0.0):
            t = a[0] / (a[0] - b[0])
            out.append((0.0, a[1] + t * (b[1] - a[1])))
    clean = []
    for p in out:
        if not clean or abs(p[0] - clean[-1][0]) > 1e-9 or abs(p[1] - clean[-1][1]) > 1e-9:
            clean.append(p)
    if len(clean) > 1 and abs(clean[0][0] - clean[-1][0]) < 1e-9 and abs(clean[0][1] - clean[-1][1]) < 1e-9:
        clean.pop()
    return clean


def _cone_offset(surface, distance, where):
    point, normal = where
    meridian = _meridian(surface, point, normal)
    if meridian is None:
        return None
    frame, r, h, nr, nh = meridian
    centre, axis, _er = frame
    r1, h1 = r + nr * distance, h + nh * distance
    gr, gh = -nh, nr
    if abs(gh) < 1e-12:
        return Part.Plane(centre + axis * h1, axis)
    if abs(gr) < 1e-12:
        if r1 <= TOL:
            return None
        cylinder = Part.Cylinder()
        cylinder.Radius = r1
        cylinder.Axis = axis
        cylinder.Center = centre + axis * h1
        return cylinder
    step = 1.0 if gr > 0 else -1.0
    if r1 <= TOL:
        t = (1.0 - r1) / abs(gr)
        r1, h1 = r1 + gr * step * t, h1 + gh * step * t
    r2, h2 = r1 + gr * step * max(1.0, r1), h1 + gh * step * max(1.0, r1)
    try:
        return Part.Cone(centre + axis * h1, centre + axis * h2, r1, r2)
    except Exception:
        return None


def offset_surface(face, distance, where, reach=None):
    surface = face.Surface
    kind = _kind(surface)
    point, normal = where
    if kind == "Plane":
        return Part.Plane(point + normal * distance, normal)
    if kind in RADIUS_KINDS:
        radius = new_radius(face, distance, where)
        if radius <= TOL:
            return None
        copy = surface.copy()
        if kind == "Toroid":
            copy.MinorRadius = radius
        else:
            copy.Radius = radius
        return copy
    if kind == "Cone":
        return _cone_offset(surface, distance, where)
    native = distance if face.Orientation != "Reversed" else -distance
    return Part.OffsetSurface(extended_surface(surface, reach) if reach else surface, native)


EXTEND_KINDS = ("BSplineSurface", "BezierSurface")


def _bezier_split(ctrl, t):
    levels = [list(c) for c in ctrl]
    left, right = [tuple(levels[0])], [tuple(levels[-1])]
    while len(levels) > 1:
        levels = [[(1.0 - t) * a + t * b for a, b in zip(levels[k], levels[k + 1])] for k in range(len(levels) - 1)]
        left.append(tuple(levels[0]))
        right.append(tuple(levels[-1]))
    return left, right[::-1]


def _extend_v(surface, length, closed=None):
    if surface.isVPeriodic() or (surface.isVClosed() if closed is None else closed):
        return surface
    s = surface.copy()
    deg = s.VDegree
    for knot in list(s.getVKnots())[1:-1]:
        s.insertVKnot(knot, deg, 1e-12)
    knots, mults = list(s.getVKnots()), list(s.getVMultiplicities())
    if mults[0] != deg + 1 or mults[-1] != deg + 1:
        return surface
    poles = [list(row) for row in s.getPoles()]
    weights = [list(row) for row in s.getWeights()]
    u0, u1, v0, v1 = s.bounds()
    nu, nv = len(poles), len(poles[0])

    def speed(v):
        values = [s.getDN(u0 + (u1 - u0) * i / 8.0, v, 0, 1).Length for i in range(9)]
        return max(sum(values) / len(values), 1e-12)

    def rows(i, js):
        return [(poles[i][j].x * weights[i][j], poles[i][j].y * weights[i][j], poles[i][j].z * weights[i][j],
                 weights[i][j]) for j in js]

    def put(i, js, points):
        for j, (x, y, z, w) in zip(js, points):
            if w <= 1e-12:
                raise ValueError("a weight would not stay positive")
            poles[i][j] = App.Vector(x / w, y / w, z / w)
            weights[i][j] = w

    grow_high, grow_low = length / speed(v1), length / speed(v0)
    try:
        high = list(range(nv - deg - 1, nv))
        for i in range(nu):
            put(i, high, _bezier_split(rows(i, high), 1.0 + grow_high / (knots[-1] - knots[-2]))[0])
        knots[-1] += grow_high
        low = list(range(0, deg + 1))
        for i in range(nu):
            put(i, low, _bezier_split(rows(i, low), -grow_low / (knots[1] - knots[0]))[1])
        knots[0] -= grow_low
        out = Part.BSplineSurface()
        out.buildFromPolesMultsKnots(poles, s.getUMultiplicities(), mults, s.getUKnots(), knots,
                                     s.isUPeriodic(), False, s.UDegree, deg, weights)
        return out
    except Exception:
        return surface


def extended_surface(surface, length):
    kind = _kind(surface)
    if kind not in EXTEND_KINDS or not length or length <= 0:
        return surface
    try:
        s = surface if kind == "BSplineSurface" else surface.toBSpline()
        u_closed = s.isUClosed() or s.isUPeriodic()
        s = _extend_v(s, length)
        swapped = s.copy()
        swapped.exchangeUV()
        swapped = _extend_v(swapped, length, closed=u_closed)
        swapped = swapped.copy()
        swapped.exchangeUV()
        return swapped
    except Exception:
        return surface


def big_face(surface, centre, size, face=None, reach=None):
    kind = _kind(surface)
    if kind in EXTEND_KINDS and reach:
        surface = extended_surface(surface, reach)
    try:
        if kind == "Plane":
            axis = App.Vector(surface.Axis).normalize()
            origin = centre - axis * (centre - App.Vector(surface.Position)).dot(axis)
            return Part.Plane(origin, axis).toShape(-size, size, -size, size)
        if kind == "Cylinder":
            axis = App.Vector(surface.Axis).normalize()
            base = App.Vector(surface.Center)
            cylinder = Part.Cylinder()
            cylinder.Radius = surface.Radius
            return _turned_like(cylinder.toShape(0.0, 2.0 * math.pi, -size, size), surface,
                                base + axis * (centre - base).dot(axis))
        if kind in ("Sphere", "Toroid"):
            return surface.toShape()
        if kind == "Cone":
            v_apex = -surface.Radius / math.sin(surface.SemiAngle)
            low, high = -size, size
            if v_apex < 0:
                low = max(low, v_apex + 1e-6)
            else:
                high = min(high, v_apex - 1e-6)
            return surface.toShape(0.0, 2.0 * math.pi, low, high)
        if face is None:
            return None
        u0, u1, v0, v1 = face.ParameterRange
        b0, b1, c0, c1 = surface.bounds()
        if surface.isUPeriodic():
            u0, u1 = b0, b1
        else:
            u0, u1 = max(u0 - size, b0), min(u1 + size, b1)
        if surface.isVPeriodic():
            v0, v1 = c0, c1
        else:
            v0, v1 = max(v0 - size, c0), min(v1 + size, c1)
        return surface.toShape(u0, u1, v0, v1)
    except Exception:
        return None


def slab(face, distance, where, size, reach=None):
    surface = face.Surface
    kind = _kind(surface)
    point, normal = where
    if kind == "Plane":
        return big_face(surface, point, size).extrude(normal * distance)
    if kind == "Toroid":
        minor, major = surface.MinorRadius, surface.MajorRadius
        moved = new_radius(face, distance, where)
        if moved <= TOL:
            raise RadiusLimit(minor, moved)
        outer, inner = max(minor, moved), min(minor, moved)
        if outer >= major - TOL:
            raise RingLimit(major - minor, moved, major)
        solid = Part.makeTorus(major, outer)
        if inner > TOL:
            solid = solid.cut(Part.makeTorus(major, inner))
        return _turned_like(solid, surface, App.Vector(surface.Center))
    if kind == "Cone":
        meridian = _meridian(surface, point, normal)
        if meridian is not None:
            frame, r, h, nr, nh = meridian
            gr, gh = -nh, nr
            band = [(r - gr * size, h - gh * size), (r + gr * size, h + gh * size),
                    (r + gr * size + nr * distance, h + gh * size + nh * distance),
                    (r - gr * size + nr * distance, h - gh * size + nh * distance)]
            polygon = _clip_outside_axis(band)
            if len(polygon) >= 3:
                points = [_in_space(frame, pr, ph) for pr, ph in polygon]
                section = Part.Face(Part.makePolygon(points + [points[0]]))
                return section.revolve(frame[0], frame[1], 360.0)
    if kind in ("Cylinder", "Sphere"):
        radius = surface.Radius
        moved = new_radius(face, distance, where)
        if moved <= TOL:
            raise RadiusLimit(radius, moved)
        outer, inner = max(radius, moved), min(radius, moved)
        if kind == "Cylinder":
            axis = App.Vector(surface.Axis).normalize()
            base = App.Vector(surface.Center)
            start = base + axis * ((point - base).dot(axis) - size)
            solid = Part.makeCylinder(outer, 2.0 * size)
            if inner > TOL:
                solid = solid.cut(Part.makeCylinder(inner, 2.0 * size))
            return _turned_like(solid, surface, start)
        solid = Part.makeSphere(outer)
        if inner > TOL:
            solid = solid.cut(Part.makeSphere(inner))
        return _turned_like(solid, surface, App.Vector(surface.Center))
    base = big_face(surface, point, size, face, reach) or face
    native = distance if face.Orientation != "Reversed" else -distance
    return base.makeOffsetShape(native, TOL, False, False, 0, 0, True)


def _face_index(shape):
    try:
        key = shape.hashCode()
    except Exception:
        return None
    for cached, index, faces in _FACE_INDEX.get(key, ()):
        try:
            if cached.isEqual(shape):
                return index, faces
        except Exception:
            return None
    index, faces = {}, tuple(shape.Faces)
    for i, candidate in enumerate(faces, 1):
        index.setdefault(candidate.hashCode(), []).append((i, candidate))
    if len(_FACE_INDEX) >= FACE_INDEX_KEEP:
        _FACE_INDEX.clear()
    _FACE_INDEX.setdefault(key, []).append((shape, index, faces))
    return index, faces


def face_at(shape, index):
    known = _face_index(shape)
    return (known[1] if known is not None else shape.Faces)[index - 1]


_FACE_INDEX = {}
FACE_INDEX_KEEP = 256


def _index_of(shape, face):
    known = _face_index(shape)
    if known is not None:
        try:
            for i, candidate in known[0].get(face.hashCode(), ()):
                if candidate.isSame(face):
                    return i
        except Exception:
            pass
        else:
            return None
    for i, candidate in enumerate(shape.Faces, 1):
        if candidate.isSame(face):
            return i
    return None


def neighbours(shape, index):
    return [(j, edges[0]) for j, edges in shared_edges(shape, index)]


def shared_edges(shape, index):
    face = face_at(shape, index)
    order, found = [], {}
    for edge in face.Edges:
        try:
            ancestors = shape.ancestorsOfType(edge, Part.Face)
        except Exception:
            continue
        for other in ancestors:
            if other.isSame(face):
                continue
            j = _index_of(shape, other)
            if j is None:
                continue
            if j not in found:
                found[j] = []
                order.append(j)
            if all(not edge.isSame(e) for e in found[j]):
                found[j].append(edge)
    return [(j, found[j]) for j in order]


def tangent(face, other, edge):
    try:
        first, last = edge.FirstParameter, edge.LastParameter
        for t in (0.2, 0.5, 0.8):
            point = edge.valueAt(first + t * (last - first))
            if _normal_at(face, point).getAngle(_normal_at(other, point)) > TANGENT_ANGLE:
                return False
        return True
    except Exception:
        return False


CURVE_TOL = 1e-6


def _edge_points(edge, count=16):
    first, last = edge.FirstParameter, edge.LastParameter
    return [edge.valueAt(first + (last - first) * i / float(count)) for i in range(count + 1)]


def as_circle(edge, tol=CURVE_TOL):
    try:
        curve = edge.Curve
        kind = curve.__class__.__name__
        if kind == "Circle":
            return curve
        if kind in ("Line", "LineSegment"):
            return None
        points = _edge_points(edge)
        a, b, c = points[0], points[5], points[11]
        if (b - a).cross(c - a).Length < 1e-9:
            return None
        circle = Part.Circle(a, b, c)
        centre, axis, radius = App.Vector(circle.Center), App.Vector(circle.Axis).normalize(), circle.Radius
        for p in points:
            rel = p - centre
            if abs(rel.dot(axis)) > tol or abs(rel.Length - radius) > tol:
                return None
        return circle
    except Exception:
        return None


def as_line(edge, tol=CURVE_TOL):
    try:
        kind = edge.Curve.__class__.__name__
        if kind == "Circle":
            return None
        start, end = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        if (end - start).Length < 1e-9:
            return None
        if kind not in ("Line", "LineSegment"):
            direction = (end - start).normalize()
            for p in _edge_points(edge):
                rel = p - start
                if (rel - direction * rel.dot(direction)).Length > tol:
                    return None
        return start, end
    except Exception:
        return None


def _extended_edge(edge, size):
    try:
        line = as_line(edge)
        if line is not None:
            start, end = line
            direction = (end - start).normalize()
            return Part.LineSegment(start - direction * size, end + direction * size).toShape()
        circle = as_circle(edge)
        if circle is not None:
            return Part.Edge(Part.Circle(circle.Center, circle.Axis, circle.Radius))
    except Exception:
        pass
    return edge


def _wall_key(edge):
    circle = as_circle(edge)
    if circle is not None:
        centre, axis = App.Vector(circle.Center), App.Vector(circle.Axis).normalize()
        if axis.dot(App.Vector(1, 1.0e-3, 1.0e-6)) < 0:
            axis = -axis
        return ("circle",) + tuple(round(v, 6) for v in (centre.x, centre.y, centre.z, axis.x, axis.y, axis.z, circle.Radius))
    return None


def tangent_walls(face, edges, size):
    walls, seen = [], set()
    for edge in edges:
        key = _wall_key(edge)
        if key is not None and key in seen:
            continue
        wall = tangent_wall(face, edge, size)
        if wall is None:
            return []
        if key is not None:
            seen.add(key)
        walls.append(wall)
    return walls


WALL_SAMPLES = 32


def tangent_wall(face, edge, size):
    try:
        first, last = edge.FirstParameter, edge.LastParameter
        normals = [_normal_at(face, edge.valueAt(first + t * (last - first))) for t in (0.1, 0.5, 0.9)]
    except Exception:
        return None
    if all(n.getAngle(normals[1]) <= 1e-6 for n in normals):
        normal = normals[1]
        path = _extended_edge(edge, size)
        try:
            return path.translated(normal * -size).extrude(normal * (2.0 * size))
        except Exception:
            return None
    try:
        if as_circle(edge) is not None:
            wall = _circle_wall(face, edge, size)
            if wall is not None:
                return wall
        return _swept_wall(face, edge, size)
    except Exception:
        return None


def _circle_wall(face, edge, size):
    circle = as_circle(edge)
    centre, axis, radius = App.Vector(circle.Center), App.Vector(circle.Axis).normalize(), circle.Radius
    first, last = edge.FirstParameter, edge.LastParameter
    parts = None
    for t in (0.15, 0.5, 0.85):
        point = edge.valueAt(first + t * (last - first))
        radial = point - centre
        radial = (radial - axis * radial.dot(axis)).normalize()
        normal = _normal_at(face, point)
        here = (normal.dot(radial), normal.dot(axis))
        if parts is None:
            parts = here
        elif abs(here[0] - parts[0]) > 1e-6 or abs(here[1] - parts[1]) > 1e-6:
            return None
    a, b = parts
    if abs(b) < 1e-9:
        return Part.Plane(centre, axis).toShape(-size, size, -size, size)
    if abs(a) < 1e-9:
        cylinder = Part.Cylinder()
        cylinder.Radius = radius
        cylinder.Axis = axis
        cylinder.Center = centre
        return cylinder.toShape(0.0, 2.0 * math.pi, -size, size)
    down = up = size
    if a > 1e-12:
        down = min(down, 0.999 * radius / a)
    if a < -1e-12:
        up = min(up, 0.999 * radius / -a)
    low = Part.Circle(centre - axis * (b * down), axis, radius - a * down)
    high = Part.Circle(centre + axis * (b * up), axis, radius + a * up)
    return Part.makeRuledSurface(Part.Edge(low), Part.Edge(high))


def _swept_wall(face, edge, size):
    first, last = edge.FirstParameter, edge.LastParameter
    closed = edge.isClosed()
    count = WALL_SAMPLES if closed else WALL_SAMPLES + 1
    params = [first + (last - first) * i / float(WALL_SAMPLES) for i in range(count)]
    reach = min(size, max(edge.BoundBox.DiagonalLength, 1.0))
    low, high = [], []
    for u in params:
        point = edge.valueAt(u)
        normal = _normal_at(face, point)
        low.append(point - normal * reach)
        high.append(point + normal * reach)
    curves = []
    for points in (low, high):
        curve = Part.BSplineCurve()
        curve.interpolate(points, PeriodicFlag=closed)
        curves.append(curve.toShape())
    return Part.makeRuledSurface(curves[0], curves[1])


_TANGENT_TOPOLOGY = {}
TANGENT_KEEP = 16


def _tangent_topology(shape):
    key = shape.hashCode()
    for cached, rows in _TANGENT_TOPOLOGY.get(key, ()):
        if cached.isSame(shape):
            return rows
    if sum(len(bucket) for bucket in _TANGENT_TOPOLOGY.values()) >= TANGENT_KEEP:
        _TANGENT_TOPOLOGY.clear()
    rows = {}
    _TANGENT_TOPOLOGY.setdefault(key, []).append((shape, rows))
    return rows


def with_tangent_faces(shape, offsets):
    full = dict(offsets)
    queue = list(offsets)

    faces = shape.Faces

    topology = _tangent_topology(shape)
    while queue:
        index = queue.pop()
        face = faces[index - 1]
        if index not in topology:
            topology[index] = [[j, edge, None] for j, edge in neighbours(shape, index)]
        for row in topology[index]:
            j, edge, touching = row
            if j in full:
                continue
            if touching is None:
                touching = row[2] = tangent(face, faces[j - 1], edge)
            if touching:
                full[j] = full[index]
                queue.append(j)
    return full


def matching_face(shape, face, limit=12):
    points = samples(face, limit)
    if not points:
        return None
    kind = _kind(face.Surface)
    box = exact_box(face)
    box.enlarge(1e-4)
    for i, candidate in enumerate(shape.Faces, 1):
        if _kind(candidate.Surface) != kind or not _meets(candidate, box):
            continue
        for point, normal in points:
            try:
                if candidate.distToShape(Part.Vertex(point))[0] > 1e-6:
                    continue
                if _normal_at(candidate, point).getAngle(normal) > TANGENT_ANGLE:
                    continue
            except Exception:
                continue
            return "Face%d" % i
    return None


def _inner_points(face, limit=3):
    try:
        from hybriddesign.ops.meshing import triangulate
        verts, tris = triangulate(face, max(face.BoundBox.DiagonalLength / 10.0, 1e-4), 0.5)
    except Exception:
        return []
    scored = []
    for tri in tris:
        a, b, c = verts[tri[0]], verts[tri[1]], verts[tri[2]]
        scored.append(((b - a).cross(c - a).Length, (a + b + c) * (1.0 / 3.0)))
    scored.sort(key=lambda s: -s[0])
    out = []
    surface = face.Surface
    for _area, point in scored[:limit]:
        try:
            u, v = surface.parameter(point)
            out.append(surface.value(u, v))
        except Exception:
            continue
    return out


def _lies_on(piece, face, box):
    surface = face.Surface
    kind = _kind(surface)
    for other in piece.Faces:
        if _kind(other.Surface) != kind or not loose_box(other).intersect(box):
            continue
        points = _inner_points(other)
        if not points:
            continue
        try:
            on_surface = True
            for point in points:
                u, v = surface.parameter(point)
                if (surface.value(u, v) - point).Length > ON_FACE:
                    on_surface = False
                    break
            if on_surface and any(face.distToShape(Part.Vertex(p))[0] <= ON_FACE for p in points):
                return True
        except Exception:
            continue
    return False


def _touching(pieces, points, face=None):
    boxes = [loose_box(piece) for piece in pieces]
    found = []
    for point, _normal in points:
        order = found + [i for i in range(len(pieces)) if i not in found]
        for i in order:
            if boxes[i].isInside(point) and pieces[i].isInside(point, ON_FACE, True):
                if i not in found:
                    found.append(i)
                break
    if face is not None:
        face_box = exact_box(face)
        near = App.BoundBox(face_box)
        near.enlarge(10.0 * ON_FACE)
        for i, piece in enumerate(pieces):
            if i not in found and _overlaps(boxes[i], face_box) and _lies_on(piece, face, near) and \
                    _overlaps(exact_box(piece), face_box):
                found.append(i)
    return [pieces[i] for i in found]


def _overlaps(box, face_box):
    overlap = 0
    for low, high, face_low, face_high in ((box.XMin, box.XMax, face_box.XMin, face_box.XMax),
                                           (box.YMin, box.YMax, face_box.YMin, face_box.YMax),
                                           (box.ZMin, box.ZMax, face_box.ZMin, face_box.ZMax)):
        if min(high, face_high) - max(low, face_low) < -10.0 * ON_FACE:
            return False
        if min(high, face_high) - max(low, face_low) > 10.0 * ON_FACE:
            overlap += 1
    return overlap >= 2


_BUILT = []
BUILT_KEEP = 4
_OUTPUT_CHANGES = []


def _remember_output(output, source, regions):
    if "grow" not in regions or "shrink" not in regions:
        return
    owned = {key: tuple(regions[key]) for key in ("grow", "shrink")}
    _OUTPUT_CHANGES.append((output, source, owned))
    del _OUTPUT_CHANGES[:-BUILT_KEEP]


def cached_changes(result):
    for index in range(len(_OUTPUT_CHANGES) - 1, -1, -1):
        output, source, regions = _OUTPUT_CHANGES[index]
        if output.isSame(result):
            _OUTPUT_CHANGES.append(_OUTPUT_CHANGES.pop(index))
            return dict(regions, source=source, result=result)
    return {}


def _built(shape, key, changes=None):
    if changes is not None:
        changes.clear()
    for cached, cached_key, result, regions in reversed(_BUILT):
        try:
            if cached_key != key or not cached.isSame(shape):
                continue
            if changes is not None:
                changes.update(regions)
            return result
        except Exception:
            continue
    return None


CORNER_STEP = 1e-3


ALL_BUT_TANGENT = 1e-2


def concave(shape, face, other, edge):
    votes = []
    first, last = edge.FirstParameter, edge.LastParameter
    step = min(CORNER_STEP, max(edge.Length, 1e-6) * 1e-2)
    own = next((mine for mine in face.Edges if mine.isSame(edge) and mine.Orientation in ("Forward", "Reversed")), None)
    for t in (0.25, 0.5, 0.75):
        try:
            at = first + t * (last - first)
            point = edge.valueAt(at)
            out, beside = _normal_at(face, point), _normal_at(other, point)
            way = out - beside
            if way.Length < 1e-6:
                continue
            rise = 0.0
            if own is not None:
                rise = out.cross(own.tangentAt(at)).dot(beside) * (1.0 if own.Orientation == "Forward" else -1.0)
            votes.append(rise > 0 if abs(rise) > ALL_BUT_TANGENT
                         else bool(shape.isInside(point + way.normalize() * step, 1e-9, False)))
        except Exception:
            continue
    if not votes:
        return None
    return votes.count(True) * 2 > len(votes)


def _bounded_by_offset(shape, face, other, edge, distance):
    inner = concave(shape, face, other, edge)
    if inner is None:
        return True
    return inner == (distance < 0)


def _prismatic_region(face, distance, normal, faces, borders, offsets):
    if distance <= 0 or _kind(face.Surface) != "Plane" or not borders:
        return None
    angle_tol = min(1e-12, TOL / max(abs(distance), 1.0))
    try:
        for j, _edges in borders:
            if j in offsets and abs(offsets[j]) > TOL:
                return None
            surface = faces[j - 1].Surface
            kind = _kind(surface)
            if kind not in ("Plane", "Cylinder"):
                return None
            axis = App.Vector(surface.Axis).normalize()
            if kind == "Plane" and abs(axis.dot(normal)) > angle_tol:
                return None
            if kind == "Cylinder" and axis.cross(normal).Length > angle_tol:
                return None
        prism = face.extrude(normal * distance)
        if prism.isValid() and len(prism.Solids) == 1 and prism.Volume > TOL:
            return prism
    except Exception:
        pass
    return None


def region(shape, offsets, index, size, split=None, fast_used=None):
    from BOPTools import SplitAPI
    faces = shape.Faces
    face = faces[index - 1]
    distance = offsets[index]
    points = samples(face)
    if not points:
        raise OffsetRefused("Face%d is too small to offset" % index, "Pick a larger face")
    borders = shared_edges(shape, index)
    if fast_used is not None:
        prism = _prismatic_region(face, distance, points[0][1], faces, borders, offsets)
        if prism is not None:
            fast_used.append(index)
            return [prism]

    reach = 3.0 * max(abs(d) for d in offsets.values()) + 1.0
    try:
        body = slab(face, distance, points[0], size, reach)
    except OffsetRefused:
        raise
    except Exception as exc:
        raise OffsetRefused("Face%d (%s) could not be offset: the kernel did not build its offset (%s)"
                            % (index, _kind(face.Surface), _kernel_text(exc)),
                            "Try a smaller distance, or pick the faces around it too")
    tools = []
    for j, edges in borders:
        edge = edges[0]
        other = faces[j - 1]
        middle = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
        if j in offsets and tangent(face, other, edge):
            walls = tangent_walls(face, edges, size)
            if walls:
                tools.extend(walls)
                continue
        if j in offsets and not _bounded_by_offset(shape, face, other, edge, distance):
            tool = big_face(other.Surface, middle, size, other, reach)
        elif j in offsets:
            where = samples(other)
            surface = offset_surface(other, offsets[j], where[0], reach) if where else None
            if surface is None:
                continue
            tool = big_face(surface, middle, size, other)
        else:
            tool = big_face(other.Surface, middle, size, other, reach)
        tools.append(tool if tool is not None else other)
    reach = shape.BoundBox.DiagonalLength + 2.0 * abs(distance) + 1.0
    refusal = None
    for fuzzy in (0.0, SPLIT_FUZZY):
        if fuzzy and not tools:
            break
        try:
            pieces = SplitAPI.slice(body, tools, "Split", fuzzy).Solids if tools else body.Solids
        except Exception as exc:
            refusal = OffsetRefused("Face%d could not be offset: the faces around it did not split its offset (%s)"
                                    % (index, _kernel_text(exc)),
                                    "Try a smaller distance, or pick the faces around it too")
            continue
        chosen = _touching(pieces, points, face)
        if not chosen:
            refusal = OffsetRefused("Face%d could not be offset: the faces around it do not bound it" % index,
                                    "Pick the faces around it too")
        elif any(piece.BoundBox.DiagonalLength > 2.0 * reach for piece in chosen):
            refusal = OffsetRefused("Face%d could not be offset: the faces around it do not close it off" % index,
                                    "Pick the faces around it too")
        else:
            if fuzzy:
                App.Console.PrintLog("[HD] offset Face%d: the region closed only with a fuzzy split (%g mm)\n"
                                     % (index, fuzzy))
            return chosen
    raise refusal


def read_back(shape):
    import Part
    plain_shape = Part.Shape()
    plain_shape.importBrepFromString(shape.exportBrepToString())
    return plain_shape


def forget_shapes():
    from hybriddesign.ops import blends, edge_id, element_names, regions, seam
    for cache in (_BUILT, _OUTPUT_CHANGES, _PLAIN, _OWN_TRACES, _THIN, _CLEAN, blends._RECOGNISED, blends._SPLIT,
                  element_names._READ):
        del cache[:]
    _BOXES.clear()
    _SAMPLES.clear()
    _FACE_INDEX.clear()
    _TANGENT_TOPOLOGY.clear()
    regions.forget()
    edge_id.forget_indexes()
    seam._MEASURED.clear()


class ShapeCacheWatcher(object):
    def slotDeletedDocument(self, doc):
        try:
            forget_shapes()
        except Exception as exc:
            App.Console.PrintLog("[HD] shape caches not emptied: %s\n" % exc)


_CACHE_WATCHER = []


def install_cache_watcher():
    if not _CACHE_WATCHER:
        watcher = ShapeCacheWatcher()
        main_thread.add_app_observer(watcher)
        _CACHE_WATCHER.append(watcher)
    return _CACHE_WATCHER[0]


def uninstall_cache_watcher():
    while _CACHE_WATCHER:
        try:
            main_thread.remove_app_observer(_CACHE_WATCHER.pop())
        except Exception:
            pass


_PLAIN = []
PLAIN_KEEP = 16


def plain(shape):
    if shape is None or shape.isNull():
        return shape
    try:
        if shape.Hasher is None and shape.ElementMapSize == 0:
            return shape
    except Exception:
        return shape
    for original, copy in reversed(_PLAIN):
        try:
            if original.isSame(shape):
                return copy
        except Exception:
            continue
    copy = read_back(shape)
    if len(copy.Faces) != len(shape.Faces) or len(copy.Edges) != len(shape.Edges):
        return shape
    _PLAIN.append((shape, copy))
    del _PLAIN[:-PLAIN_KEEP]
    return copy


def offset(shape, offsets, mode=MODE_CHAIN, radii=None, changes=None):
    if changes is not None:
        changes.clear()
    asked = shape
    shape = plain(shape)
    if shape is None or shape.isNull() or not shape.Solids:
        raise OffsetRefused("there is no solid to offset")
    mode = mode if mode in MODES else MODE_CHAIN
    radii = dict((int(i), float(r)) for i, r in (radii or {}).items() if float(r) > 0)
    offsets = dict((int(i), float(d)) for i, d in offsets.items() if abs(float(d)) > TOL and int(i) not in radii)
    if not offsets and not radii:
        raise OffsetRefused("the distance is zero", "Enter a distance other than zero")
    count = len(shape.Faces)
    bad = sorted(i for i in list(offsets) + list(radii) if i < 1 or i > count)
    if bad:
        raise OffsetRefused("%s %s not a face of the body (it has %d faces)"
                            % (_named(bad), "is" if len(bad) == 1 else "are", count),
                            "Pick the faces again")
    key = (tuple(sorted((i, round(d, 12)) for i, d in offsets.items())), mode,
           tuple(sorted((i, round(r, 12)) for i, r in radii.items())))
    regions = {}
    result = _built(asked, key, regions)
    if result is None:
        result = sound(shape, _offset(shape, offsets, mode, radii, regions), offsets or radii)

        _BUILT.append((asked, key, result, dict(regions)))
        del _BUILT[:-BUILT_KEEP]
    returned = result.copy()
    if "grow" in regions:
        _remember_output(returned, asked, regions)
        if changes is not None:
            changes.update(regions, source=asked, result=returned)
    return returned


def _offset(shape, offsets, mode=MODE_CHAIN, radii=None, changes=None):
    from hybriddesign.ops import blends
    if radii or mode == MODE_ROLL:
        try:
            return blends.roll(shape, offsets, radii)[0]
        except blends.NotApplicable as exc:
            if radii:
                raise OffsetRefused("%s cannot be given a new radius: %s" % (_named(sorted(radii)), exc),
                                    "Pick a fillet face")

    full = with_tangent_faces(shape, offsets)
    if len(full) > len(offsets):
        try:
            return blends.chain(shape, full, offsets)[0]
        except blends.NotApplicable:
            pass
    return _slab_offset(shape, offsets, full, changes)


def _slab_offset(shape, offsets, full, changes=None):
    fast_used = []
    try:
        return _slab_offset_once(shape, offsets, full, changes, fast_used)
    except OffsetRefused:
        if not fast_used:
            raise
    return _slab_offset_once(shape, offsets, full, changes)


def _slab_offset_once(shape, offsets, full, changes=None, fast_used=None):
    size = 5.0 * (shape.BoundBox.DiagonalLength + max(abs(d) for d in full.values())) + 10.0
    faces = shape.Faces
    grow, shrink, estimate = [], [], []
    for index in sorted(full):
        try:
            if fast_used is not None and full[index] > 0:
                pieces = region(shape, full, index, size, fast_used=fast_used)
            else:
                pieces = region(shape, full, index, size)
        except OffsetRefused as exc:
            picked = index if index in offsets else sorted(offsets)[0]
            if isinstance(exc, RingLimit):
                raise OffsetRefused(
                    "Moving %s that far would make the tube of Face%d %s thick around a %s ring, crossing its axis"
                    % (_named([picked]), index, _mm(exc.value), _mm(exc.major)),
                    "%s can move less than %s that way: use a smaller distance" % (_named([picked]), _mm(exc.limit)),
                    limit=exc.limit)
            if exc.limit is not None and not exc.message:
                value = getattr(exc, "value", None)
                if value is None:
                    value = new_radius(faces[index - 1], full[index], samples(faces[index - 1])[0])
                whose = "its radius" if index == picked else "the radius of Face%d, tangent to it," % index
                raise OffsetRefused(
                    "Moving %s that far would make %s %s" % (_named([picked]), whose, _mm(value)),
                    "%s can move less than %s that way: use a smaller distance"
                    % (_named([picked]), _mm(exc.limit)), limit=exc.limit)
            raise
        (grow if full[index] > 0 else shrink).extend(pieces)
        estimate.append((index, full[index]))
    try:
        result = shape
        if grow:
            result = result.fuse(grow)
        if shrink:
            result = result.cut(shrink)
    except Exception as exc:
        raise OffsetRefused("the kernel could not combine the offset of %s with the body (%s)"
                            % (_named(sorted(offsets)), exc), "Try a smaller distance")

    result = without_touch_traces(shape, result, offsets, refine=False)
    try:
        result = result.removeSplitter()
    except Exception:
        pass
    result = canonical_edges(result)
    if result.isNull() or not result.Solids or result.Volume <= TOL:
        raise OffsetRefused("Moving %s that far would leave no solid" % _named(sorted(offsets)))
    if not result.isValid():
        raise OffsetRefused("Moving %s that far would make a solid that is not valid"
                            % _named(sorted(offsets)))
    seen = {}
    stranded = [index for index in sorted(full) if not _still_a_face(result, faces[index - 1], full[index], cache=seen)]
    if stranded:
        raise OffsetRefused("Moving %s that far would carry %s past the faces in %s way"
                            % (_named(sorted(offsets)), _named(stranded), "its" if len(stranded) == 1 else "their"))
    gone = _vanished_neighbours(shape, result, full, seen)
    if gone:
        amounts = sorted(set("%+g mm" % round(full[i], 6) for i in offsets))
        raise VanishRefused("Moving %s that far would remove %s next to %s entirely"
                            % (_named(sorted(offsets)), _named(gone), "it" if len(offsets) == 1 else "them"),
                            "%s shrink%s to nothing at %s: use a smaller or a larger distance"
                            % (_named(gone), "s" if len(gone) == 1 else "", ", ".join(amounts)))

    pieces = len(result.Solids)
    if pieces > len(shape.Solids):
        raise OffsetRefused("Moving %s that far would cut the body into %d pieces" % (_named(sorted(offsets)), pieces))
    wrong = _volume_gone_wrong(shape, result, estimate)
    if wrong is not None:
        raise OffsetRefused("Moving %s that far would change the body by %.3f mm3, where moving those faces changes it "
                            "by about %.3f mm3" % ((_named(sorted(offsets)),) + wrong))
    if changes is not None:
        changes.update(grow=tuple(grow), shrink=tuple(shrink))
    return result


CANON_TOL = 1e-7
ANALYTIC_KINDS = ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")


def _vertex_for(vertex, candidates):
    best = min(candidates, key=lambda v: (v.Point - vertex.Point).Length)
    if (best.Point - vertex.Point).Length > max(best.Tolerance, vertex.Tolerance, CANON_TOL) * 10.0:
        return None
    return best


def _circle_edge(edge, circle):
    centre, axis, radius = App.Vector(circle.Center), App.Vector(circle.Axis).normalize(), circle.Radius
    first, last = edge.FirstParameter, edge.LastParameter
    start, end = edge.valueAt(first), edge.valueAt(last)
    if edge.isClosed():
        xdir = start - centre
        xdir = xdir - axis * xdir.dot(axis)
        if xdir.Length < 1e-9:
            return None
        xdir.normalize()
        if axis.cross(xdir).dot(App.Vector(edge.tangentAt(first))) < 0:
            axis = -axis
        full = Part.Circle(centre, axis, radius)
        full.XAxis = xdir
        new = Part.Edge(full, 0.0, 2.0 * math.pi)
    else:
        new = Part.Arc(start, edge.valueAt(0.5 * (first + last)), end).toShape()
    pairs = []
    for made in new.Vertexes:
        old = _vertex_for(made, edge.Vertexes)
        if old is None:
            return None
        pairs.append((made, old))
    new = new.replaceShape(pairs)

    return new.reversed() if edge.Orientation == "Reversed" else new


SAME_BOX = 1e-5


def _same_solid(before, after):
    try:
        if after.isNull() or not after.isValid():
            return False
        if len(after.Solids) != len(before.Solids) or len(after.Faces) != len(before.Faces):
            return False
        volume = after.Volume
        eps = 1e-6 * abs(before.Volume) + 1e-6
        if volume <= 0 or abs(volume - before.Volume) > 10.0 * eps:
            return False
        for old, new in zip(before.Faces, after.Faces):
            if _kind(old.Surface) != _kind(new.Surface):
                return False
            a, b = exact_box(old), exact_box(new)
            if max(abs(a.XMin - b.XMin), abs(a.XMax - b.XMax), abs(a.YMin - b.YMin), abs(a.YMax - b.YMax),
                   abs(a.ZMin - b.ZMin), abs(a.ZMax - b.ZMax)) > SAME_BOX:
                return False
        return True
    except Exception:
        return False


def canonical_edges(shape):
    try:
        work = shape.copy()
        edges = work.Edges
    except Exception:
        return shape
    replace = []
    for edge in edges:
        try:
            if edge.Curve.__class__.__name__ not in ("BSplineCurve", "BezierCurve"):
                continue

            if any(_kind(f.Surface) not in ANALYTIC_KINDS for f in work.ancestorsOfType(edge, Part.Face)):
                continue
        except Exception:
            continue
        circle = as_circle(edge, CANON_TOL)
        if circle is None:
            continue
        try:
            new = _circle_edge(edge, circle)
        except Exception:
            new = None
        if new is not None:
            replace.append((edge, new))
    if not replace:
        return shape
    try:
        rebuilt = work.replaceShape(replace)
        rebuilt.fix(CANON_TOL, CANON_TOL, CANON_TOL)
    except Exception:
        return shape
    return rebuilt if _same_solid(shape, rebuilt) else shape


INSIDE = ("Internal", "External")


def _trace_key(trace):
    try:
        if trace.ShapeType == "Face":
            size = trace.Area
        else:
            size = trace.Length
        box = trace.BoundBox
        centre = box.Center
        return (trace.ShapeType, round(centre.x, 5), round(centre.y, 5), round(centre.z, 5), round(size, 5))
    except Exception:
        return None


def touch_traces(shape):
    traces = []
    try:
        for shell in shape.Shells:
            for face in shell.Faces:
                if face.Orientation in INSIDE:
                    traces.append((face, None))
        for index, face in enumerate(shape.Faces, 1):
            for wire in face.Wires:
                edges = wire.Edges
                inside = [edge for edge in edges if edge.Orientation in INSIDE]
                if wire.Orientation in INSIDE or (edges and len(inside) == len(edges)):
                    traces.append((wire, index))
                else:
                    traces.extend((edge, index) for edge in inside)
    except Exception:
        return []
    return traces


_OWN_TRACES = []


def _own_traces(base):
    for shape, keys in reversed(_OWN_TRACES):
        try:
            if shape.isSame(base):
                return keys
        except Exception:
            continue
    keys = frozenset(_trace_key(trace) for trace, _index in touch_traces(base))
    _OWN_TRACES.append((base, keys))
    del _OWN_TRACES[:-4]
    return keys


def _touched_faces(base, traces):
    names = []
    for trace, _index in traces:
        try:
            point = trace.Vertexes[0].Point if trace.Vertexes else trace.BoundBox.Center
            for index, face in enumerate(base.Faces, 1):
                if index not in names and face.distToShape(Part.Vertex(point))[0] <= 1e-5:
                    names.append(index)
        except Exception:
            continue
    return sorted(names)


CLEAN_KEEP = 8
_CLEAN = []


def _known_clean(shape):
    for clean in reversed(_CLEAN):
        try:
            if clean.isSame(shape):
                return True
        except Exception:
            continue
    return False


def _may_have_traces(shape):
    try:
        return (any(edge.Orientation in INSIDE for edge in shape.Edges)
                or any(face.Orientation in INSIDE for face in shape.Faces))
    except Exception:
        return True


def without_touch_traces(base, result, offsets, refine=True):
    if _known_clean(result) or not _may_have_traces(result):
        return result
    own = _own_traces(base)
    traces = [(trace, index) for trace, index in touch_traces(result) if _trace_key(trace) not in own]
    if not traces:
        _CLEAN.append(result)
        del _CLEAN[:-CLEAN_KEEP]
        return result
    faces_out = sum(1 for trace, _index in traces if trace.ShapeType == "Face")
    cleaned = None
    try:
        cleaned = result.removeShape([trace for trace, _index in traces])
        left = [trace for trace, _index in touch_traces(cleaned) if _trace_key(trace) not in own]
        volume = result.Volume
        same = (not cleaned.isNull() and cleaned.isValid() and not left
                and len(cleaned.Solids) == len(result.Solids)
                and len(cleaned.Faces) == len(result.Faces) - faces_out
                and abs(cleaned.Volume - volume) <= 1e-6 * abs(volume) + 1e-9)
    except Exception:
        same = False
    if not same:
        touched = _touched_faces(base, traces)
        raise OffsetRefused("Moving %s that far makes it just touch %s, and the kernel leaves a line inside %s it cannot "
                            "take out" % (_named(sorted(offsets)), _named(touched) if touched else "another face",
                                          "it" if len(touched) <= 1 else "them"),
                            "Use a slightly smaller or larger distance")
    where = sorted(set(index for _trace, index in traces if index))
    App.Console.PrintLog("[HD] offset %s: took out %d touch trace(s) (%d face(s), the rest lines) inside result face(s) %s\n"
                         % (_named(sorted(offsets)), len(traces), faces_out, ", ".join(str(i) for i in where) or "-"))
    if not refine:
        _CLEAN.append(cleaned)
        del _CLEAN[:-CLEAN_KEEP]
        return cleaned
    try:
        refined = cleaned.removeSplitter()
        if (refined.isValid() and len(refined.Solids) == len(cleaned.Solids)
                and abs(refined.Volume - cleaned.Volume) <= 1e-6 * abs(cleaned.Volume) + 1e-9):
            cleaned = refined
    except Exception:
        pass
    return canonical_edges(cleaned)


def _open_edges(shape):
    count = 0
    for shell in shape.Shells:
        try:
            if shell.isClosed():
                continue
        except Exception:
            pass
        uses = {}
        for face in shell.Faces:
            for edge in face.Edges:
                if edge.Orientation in INSIDE or getattr(edge, "Degenerated", False):
                    continue
                key = edge.hashCode()
                uses[key] = uses.get(key, 0) + (2 if _seam_of(face, edge) else 1)
        count += sum(1 for n in uses.values() if n == 1)
    return count


def _seam_of(face, edge):
    try:
        return edge.isSeam(face)
    except Exception:
        return False


def sound(base, result, offsets):
    result = without_touch_traces(base, result, offsets)
    if result.isNull() or not result.Solids:
        raise OffsetRefused("Moving %s that far would leave no solid" % _named(sorted(offsets)))

    pieces = len(result.Solids)
    if pieces > len(base.Solids):
        raise OffsetRefused("Moving %s that far would cut the body into %d pieces" % (_named(sorted(offsets)), pieces))
    opened = _open_edges(result) - _open_edges(base)
    if opened > 0:
        raise OffsetRefused("Moving %s that far would leave the body open along %d edge%s - a sheet, not a closed solid"
                            % (_named(sorted(offsets)), opened, "" if opened == 1 else "s"))
    return result


THIN_PARAM = "ThinWallWarnMm"
THIN_DEFAULT = 0.5
THIN_SAMPLES = 24
_THIN = []


def thin_limit():
    try:
        value = App.ParamGet("User parameter:BaseApp/Preferences/Mod/HybridDesign").GetFloat(THIN_PARAM, THIN_DEFAULT)
    except Exception:
        value = THIN_DEFAULT
    return value if value > 0 else 0.0


def _images(result, face, distance):
    where = samples(face, 1)
    if not where:
        return []
    try:
        target = offset_surface(face, distance, where[0], 3.0 * abs(distance) + 1.0)
    except Exception:
        return []
    if target is None:
        return []
    found = []
    for other in result.Faces:
        points = samples(other, IMAGE_SAMPLES)
        try:
            if points and all((target.value(*target.parameter(p)) - p).Length <= IMAGE_TOL for p, _n in points):
                found.append(other)
        except Exception:
            continue
    return found


THIN_FRACTION = 0.25
THIN_FACING = -0.5


def _facing(faces, point, normal):
    for face in faces:
        try:
            if face.distToShape(Part.Vertex(point))[0] > 10.0 * IMAGE_TOL:
                continue
            u, v = face.Surface.parameter(point)
            other = App.Vector(face.normalAt(u, v))
            if other.Length > 1e-12 and other.normalize().dot(normal) < THIN_FACING:
                return face
        except Exception:
            continue
    return None


def thin_walls(before, result, offsets, limit=None):
    limit = thin_limit() if limit is None else float(limit)
    if limit <= 0 or not offsets or result is None or result.isNull():
        return {}
    key = tuple(sorted((int(i), round(float(d), 9)) for i, d in offsets.items()))
    for shape, picks, lim, answer in reversed(_THIN):
        try:
            if picks == key and lim == limit and shape.isSame(result):
                return dict(answer)
        except Exception:
            continue
    answer = {}
    asked = result
    before, result = plain(before), plain(result)
    faces = before.Faces
    all_faces = result.Faces
    for index, distance in sorted(offsets.items()):
        if index < 1 or index > len(faces) or abs(distance) <= TOL:
            continue
        for image in _images(result, faces[index - 1], distance):
            near = exact_box(image)
            near.enlarge(limit + 10.0 * IMAGE_TOL)
            others = [f for f in all_faces if not f.isSame(image) and _meets(f, near)]
            if not others:
                continue
            rest = Part.Compound(others)
            spread = samples(image, THIN_SAMPLES)
            thin = []
            for point, normal in spread:
                start = point - normal * (10.0 * IMAGE_TOL)
                end = point - normal * limit
                try:
                    dist, pairs, _info = rest.distToShape(Part.makeLine(start, end))
                except Exception:
                    continue
                if dist > 10.0 * IMAGE_TOL or not pairs:
                    continue
                walls = [(pair[0] - point).Length for pair in pairs if _facing(others, pair[0], normal) is not None]
                if walls:
                    thin.append(min(walls))

            if spread and len(thin) >= THIN_FRACTION * len(spread) and min(thin) < answer.get(index, limit):
                answer[index] = min(thin)
    _THIN.append((asked, key, limit, dict(answer)))
    del _THIN[:-4]
    return answer


def thin_wall_text(thin, limit=None):
    if not thin:
        return ""
    limit = thin_limit() if limit is None else float(limit)
    worst = min(thin.values())
    return "wall thinner than %g mm at %s (%.2f mm measured)" % (limit, _named(sorted(thin)), worst)


IMAGE_TOL = 1e-5
IMAGE_ANGLE = 1e-2
IMAGE_SAMPLES = 4


def _still_a_face(result, face, distance, either_way=False, cache=None):
    if distance == 0.0 and _kind(face.Surface) in ANALYTIC_KINDS:
        target = face.Surface
    else:
        where = samples(face, 1)
        if not where:
            return True
        try:
            target = offset_surface(face, distance, where[0], 3.0 * abs(distance) + 1.0)
        except Exception:
            return True
    if target is None:
        return True
    near = exact_box(face)
    near.enlarge(abs(distance) + 10.0 * IMAGE_TOL)
    if cache is None:
        cache = {}
    if "faces" not in cache:
        cache["faces"] = result.Faces
        cache["boxes"] = [exact_box(other) for other in cache["faces"]]
        cache["samples"] = {}
    for position, other in enumerate(cache["faces"]):
        if not cache["boxes"][position].intersect(near):
            continue
        if position not in cache["samples"]:
            cache["samples"][position] = samples(other, IMAGE_SAMPLES)
        for point, normal in cache["samples"][position]:
            try:
                u, v = target.parameter(point)
                if (target.value(u, v) - point).Length > IMAGE_TOL:
                    break
                u, v = face.Surface.parameter(point)
                angle = App.Vector(face.normalAt(u, v)).getAngle(normal)
                if angle > IMAGE_ANGLE and not (either_way and angle >= math.pi - IMAGE_ANGLE):
                    break
                return True
            except Exception:
                break
    return False


def _vanished_neighbours(shape, result, full, cache=None):
    gone = []
    faces = shape.Faces
    checked = set(full)
    for index in sorted(full):
        for j, _edge in neighbours(shape, index):
            if j in checked:
                continue
            checked.add(j)
            if not _still_a_face(result, faces[j - 1], 0.0, either_way=True, cache=cache):
                gone.append(j)
    return sorted(gone)


def _swept_volume(face, distance):
    area = face.Area
    factor = 1.0
    kind = _kind(face.Surface)
    where = samples(face, 1)
    try:
        if where and kind in RADIUS_KINDS:
            surface = face.Surface
            radius = surface.MinorRadius if kind == "Toroid" else surface.Radius
            s = _radial_sign(surface, where[0][0], where[0][1]) * distance / radius
            factor = 1.0 + s + s * s / 3.0 if kind == "Sphere" else 1.0 + s / 2.0
    except Exception:
        factor = 1.0
    border = sum(edge.Length for edge in face.Edges)
    return area * distance * factor, (border * abs(distance) + 4.0 * distance * distance) * abs(distance)


def _volume_gone_wrong(shape, result, moved):
    try:
        change = result.Volume - shape.Volume
        faces = shape.Faces
        expected, slack, magnitude = 0.0, 0.0, 0.0
        for index, distance in moved:
            swept, border = _swept_volume(faces[index - 1], distance)
            expected += swept
            slack += border
            magnitude += abs(swept)
        allowed = max(slack, 0.25 * magnitude) + 1e-6 * max(shape.Volume, 1.0) + 1e-6
    except Exception:
        return None
    if abs(change - expected) <= allowed:
        return None
    return change, expected


def builds(shape, offsets, mode=MODE_CHAIN, radii=None):
    try:
        offset(shape, offsets, mode, radii)
        return True
    except OffsetRefused:
        return False
    except Exception:
        return False


on_search = None
LIMIT_HALVINGS = 14


def largest_scale(shape, offsets, budget=LIMIT_BUDGET_S, mode=MODE_CHAIN):
    longest = max(abs(d) for d in offsets.values())
    low, high = 0.0, 1.0
    for _halving in range(LIMIT_HALVINGS):
        if (high - low) * longest <= LIMIT_RESOLUTION:
            break
        if on_search is not None:
            on_search(None)
        middle = (low + high) / 2.0
        if builds(shape, dict((i, d * middle) for i, d in offsets.items()), mode):
            low = middle
        else:
            high = middle
    return low if low > 0 else None


def offset_or_explain(shape, offsets, mode=MODE_CHAIN, radii=None, changes=None):
    try:
        return offset(shape, offsets, mode, radii, changes)
    except OffsetRefused as exc:
        if exc.limit is not None or not exc.message.startswith("Moving ") or isinstance(exc, VanishRefused) \
                or radii or not any(abs(d) > TOL for d in offsets.values()):
            raise
        picked = sorted(i for i, d in offsets.items() if abs(d) > TOL)
        if on_search is not None:
            on_search(exc)
        scale = largest_scale(shape, offsets, mode=mode)
        longest = max(abs(d) for d in offsets.values())
        if scale is None:
            raise OffsetRefused(exc.message, "%s cannot move that way at all" % _named(picked))
        limit = math.floor(scale * longest / LIMIT_RESOLUTION + 1e-9) * LIMIT_RESOLUTION
        raise OffsetRefused(exc.message, "%s can move at most %s that way: use a smaller distance"
                            % (_named(picked), _mm(limit)), limit=limit)


class Row(object):
    __slots__ = ("stored", "current", "distance", "common", "radius", "why", "signature", "kept")

    def __init__(self, stored, current, distance, common, radius, why, signature=None, kept=""):
        self.stored, self.current = stored, current
        self.distance, self.common = float(distance), bool(common)
        self.radius = float(radius)
        self.why, self.signature, self.kept = why, signature, kept

    @property
    def broken(self):
        return self.current is None

    def __repr__(self):
        return "Row(%r -> %r, d=%g, r=%g, %s)" % (self.stored, self.current, self.distance,
                                                  self.radius, self.why)


def stored_distances(obj):
    common = float(obj.Distance.Value)
    own = list(obj.FaceDistances)
    out = []
    for position, name in enumerate(obj.Faces):
        value = own[position] if position < len(own) else 0.0
        if abs(value) > TOL:
            out.append((str(name), float(value), False))
        else:
            out.append((str(name), common, True))
    return out


def _links_of(obj):
    try:
        links = obj.FaceLinks
    except Exception:
        return []
    base = obj.BaseFeature
    for owner, subs in links:
        if owner is base:
            return [str(name) for name in subs]
    return []


def _sigs_of(obj):
    from hybriddesign.ops import edge_id
    try:
        return [edge_id.decode(text) for text in obj.FaceSigs]
    except Exception:
        return []


def _ids_of(obj):
    return [str(name) for name in getattr(obj, "FaceIds", None) or []]


def _stored_radii(obj):
    values = list(getattr(obj, "FaceRadii", []))
    return values


def rows(obj, shape=None):
    from hybriddesign.ops import edge_id
    base = obj.BaseFeature
    if shape is None:
        shape = None if base is None else base.Shape
    names = [str(name) for name in obj.Faces]
    values = stored_distances(obj)
    radii = _stored_radii(obj)
    links, sigs, ids = _links_of(obj), _sigs_of(obj), _ids_of(obj)
    out = []
    empty = shape is None or shape.isNull()
    mapped = (not empty) and edge_id.has_element_map(shape)
    known = None if empty else edge_id.face_index_of(shape)
    for position, name in enumerate(names):
        distance, common = (values[position][1], values[position][2]) if position < len(values) else (0.0, True)
        radius = float(radii[position]) if position < len(radii) else 0.0
        sig = sigs[position] if position < len(sigs) else None
        link = links[position] if position < len(links) else ""
        kept = ids[position] if position < len(ids) else ""
        if empty:
            out.append(Row(name, None, distance, common, radius, "the base has no shape", sig, kept))
            continue
        if sig is None and not link:
            current = name if _has_face(shape, name) else None
            out.append(Row(name, current, distance, common, radius,
                           "the stored name" if current else "the base has no %s" % name, sig, kept))
            continue
        index = edge_id.by_name(shape, link, kept)
        if index is not None:
            out.append(Row(name, "Face%d" % index, distance, common, radius, "its name", sig, kept))
            continue
        index = edge_id.resolve_face(shape, sig, known) if sig is not None else None
        if index is not None:
            out.append(Row(name, "Face%d" % index, distance, common, radius, "geometry", sig, kept))
            continue
        current, why = edge_id.resolve_face_row(shape, link, None, mapped, known)
        out.append(Row(name, current, distance, common, radius, why, sig, kept))
    return out


def settle(obj, found):
    from hybriddesign.ops import edge_id
    shape = obj.BaseFeature.Shape
    names = [row.current for row in found]
    if any(name is None for name in names):
        return
    items = dict((item[0], item) for item in edge_id.face_index_of(shape))
    if (_links_of(obj) != names or [str(name) for name in obj.Faces] != names
            or _ids_of(obj) != [edge_id.lasting_name(shape, name) for name in names]
            or any(face_index(name) not in items or not edge_id.same_face(items[face_index(name)], row.signature)
                   for name, row in zip(names, found))):
        obj.Faces = names
        adopt_refs(obj, shape)


def naming(obj, _found):
    from hybriddesign.ops import face_moves
    return "HDO", {"moved": lambda: face_moves._moved(obj)}


def take_names(obj, found, links):
    from hybriddesign.ops import edge_id
    names, shape = [str(name) for name in obj.Faces], obj.BaseFeature.Shape
    if len(links) != len(names):
        return False
    sigs, ids, out = list(obj.FaceSigs), _ids_of(obj), []
    values = [list(obj.FaceDistances), list(obj.FaceRadii)]
    for position, (link, to) in enumerate(zip(links, found)):
        own = tuple(value[position] if position < len(value) else 0.0 for value in values)
        if to:
            out.extend((name, name, edge_id.encode_face(edge_id.of_face_name(shape, name)),
                        edge_id.lasting_name(shape, name)) + own for name in to if all(name != row[1] for row in out))
        else:
            out.append((names[position], "?" + link.lstrip("?"), sigs[position] if position < len(sigs) else "",
                        ids[position] if position < len(ids) else "") + own)
    obj.Faces = [row[0] for row in out]
    obj.FaceSigs = [row[2] for row in out]
    obj.FaceIds = [row[3] for row in out]
    obj.FaceDistances = [row[4] for row in out]
    obj.FaceRadii = [row[5] for row in out]
    obj.FaceLinks = [(obj.BaseFeature, tuple(row[1] for row in out))]
    return True


def _has_face(shape, name):
    try:
        return getattr(shape.getElement(str(name)), "ShapeType", "") == "Face"
    except Exception:
        return False


def adopt_refs(obj, shape=None):
    from hybriddesign.ops import edge_id
    base = obj.BaseFeature
    if shape is None:
        shape = None if base is None else base.Shape
    if shape is None or shape.isNull():
        return False
    names = [str(name) for name in obj.Faces]
    sigs = [edge_id.encode_face(edge_id.of_face_name(shape, name)) for name in names]
    ids = [edge_id.lasting_name(shape, name) for name in names]
    try:
        if list(obj.FaceSigs) != sigs:
            obj.FaceSigs = sigs
        if _ids_of(obj) != ids:
            obj.FaceIds = ids
        links = [(base, tuple(names))] if base is not None and names else []
        if _links_of(obj) != names:
            obj.FaceLinks = links
    except Exception as exc:
        App.Console.PrintLog("[HD] offset face references not stored: %s\n" % exc)
        return False
    return True


def set_faces(obj, names, distances=None, radii=None, shape=None):
    names = [str(name) for name in names]
    obj.Faces = names
    obj.FaceDistances = [float(v) for v in (distances if distances is not None else [0.0] * len(names))]
    obj.FaceRadii = [float(v) for v in (radii if radii is not None else [0.0] * len(names))]
    adopt_refs(obj, shape)
    return obj


def distances(obj):
    return [(row.current, row.distance, row.common) for row in rows(obj) if not row.broken]


def broken_rows(obj):
    return [row for row in rows(obj) if row.broken]


def mode_of(obj):
    value = str(getattr(obj, "Fillets", MODE_CHAIN) or MODE_CHAIN)
    return value if value in MODES else MODE_CHAIN


def radii_of(obj):
    return dict((row.current, row.radius) for row in rows(obj) if not row.broken and row.radius > 0)


def stored_radii_of(obj):
    names = list(getattr(obj, "Faces", []))
    values = list(getattr(obj, "FaceRadii", []))
    return dict((str(names[i]), float(values[i])) for i in range(min(len(names), len(values)))
                if float(values[i]) > 0)


def error(obj):
    try:
        if "Invalid" in obj.State or "Error" in obj.State:
            return obj.getStatusString()
    except Exception:
        pass
    return ""


def _broken_refusal(obj, broken, shape):
    from hybriddesign.ops import edge_id
    what = [edge_id.describe_face(shape, row.stored, row.signature) for row in broken]
    names = [row.stored for row in broken]
    return OffsetRefused("%s has lost %s (%s)"
                         % (getattr(obj, "Label", "Offset Face"),
                            _plural(names), "; ".join(what)),
                         "Pick the face again, or undo the edit that removed it")


def _plural(names):
    if len(names) == 1:
        return "the face it moved, %s" % names[0]
    return "%d of the faces it moved (%s)" % (len(names), ", ".join(names))


def build(obj, changes=None, used=None):
    if changes is not None:
        changes.clear()
    base = obj.BaseFeature
    if base is None:
        raise OffsetRefused("there is no base feature to offset")
    shape = base.Shape
    if shape.isNull():
        raise OffsetRefused("%s has no shape to offset" % base.Label)
    picked = rows(obj, shape)
    broken = [row for row in picked if row.broken]
    if broken:
        raise _broken_refusal(obj, broken, shape)
    if used is not None:
        used.extend(picked)
    offsets, radii, bad = {}, {}, []
    for row in picked:
        try:
            index = face_index(row.current)
        except ValueError:
            bad.append(row.current)
            continue
        if row.radius > 0:
            radii[index] = row.radius
            offsets.pop(index, None)
        elif index not in radii:
            offsets[index] = row.distance
    if bad:
        raise OffsetRefused("%s %s not a face name" % (", ".join(bad), "is" if len(bad) == 1 else "are"),
                            "Pick the faces again")
    if not offsets and not radii:
        return shape.copy()

    try:
        return offset(shape, offsets, mode_of(obj), radii, changes)
    except OffsetRefused as exc:
        if exc.hint or not exc.message.startswith("Moving "):
            raise
        raise OffsetRefused(exc.message, "Edit %s and use a smaller distance: its panel says how far the faces can go" % obj.Label)


def keep_visible(obj):
    try:
        if not obj.Shape.isNull():
            return False
        base = obj.BaseFeature
        if base is None or base.Shape.isNull():
            return False
        obj.Shape = base.Shape.copy()
        return True
    except Exception:
        return False


class HDOffsetFace:
    def __init__(self, obj, distance=1.0):
        self.ensure_properties(obj)
        obj.Distance = distance
        obj.Proxy = self

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        if "Faces" not in have:
            obj.addProperty("App::PropertyStringList", "Faces", "Offset Face",
                            "Faces to move, named in the base feature's numbering")
        if "Distance" not in have:
            obj.addProperty("App::PropertyDistance", "Distance", "Offset Face",
                            "How far every face moves along its outward normal; negative pushes it in")
        if "FaceDistances" not in have:
            obj.addProperty("App::PropertyFloatList", "FaceDistances", "Offset Face",
                            "Own distance of each face, aligned with Faces; 0 = Distance")
        if "FaceRadii" not in have:
            obj.addProperty("App::PropertyFloatList", "FaceRadii", "Offset Face",
                            "Aligned with Faces: a fillet face with a value > 0 gets that radius instead of moving")
        if "FaceLinks" not in have:
            obj.addProperty("App::PropertyLinkSubList", "FaceLinks", "Offset Face",
                            "The picked faces as links into the base feature, which FreeCAD re-maps")
            obj.setEditorMode("FaceLinks", 2)
        if "FaceSigs" not in have:
            obj.addProperty("App::PropertyStringList", "FaceSigs", "Offset Face",
                            "Each picked face as geometry, so it is found again after a renumbering")
            obj.setEditorMode("FaceSigs", 2)
        if "FaceIds" not in have:
            obj.addProperty("App::PropertyStringList", "FaceIds", "Offset Face",
                            "The name FreeCAD's element map gives each picked face")
            obj.setEditorMode("FaceIds", 2)
        if "Fillets" not in have:
            obj.addProperty("App::PropertyEnumeration", "Fillets", "Offset Face",
                            "Offset with faces: the tangent chain moves and its fillets change radius; "
                            "Keep fillet radius: only the faces move and the fillets roll along")
            obj.Fillets = list(MODES)
            obj.Fillets = MODE_CHAIN
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Offset Face", "Marks a HybridDesign Offset Face")
        if obj.HDKind != KIND:
            obj.HDKind = KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)

        try:
            if list(obj.Faces) and not [text for text in obj.FaceSigs if text]:
                if adopt_refs(obj):
                    App.Console.PrintLog("[HD] %s: %d picked faces given their geometry\n"
                                         % (obj.Label, len(obj.Faces)))
        except Exception as exc:
            App.Console.PrintLog("[HD] offset face references not migrated: %s\n" % exc)
        if App.GuiUp:
            try:
                from hybriddesign.gui import offset_face_view
                offset_face_view.attach_later(obj)
            except Exception as exc:
                App.Console.PrintLog("[HD] offset face view provider not scheduled: %s\n" % exc)

    def onChanged(self, obj, prop):
        if prop == "BaseFeature":
            from hybriddesign.ops import new_base
            new_base.base_changed(obj)

    @refusing.one_line(OffsetRefused)
    def execute(self, obj):
        try:
            changes, used = {}, []
            from hybriddesign.ops import element_names, new_base
            new_base.bring(obj)
            shape = build(obj, changes, used)
            if used:
                settle(obj, used)
                element_names.give(obj, shape, *naming(obj, used))
            else:
                obj.Shape = shape
            if changes:
                _remember_output(obj.Shape, changes["source"], changes)
        except Exception:
            keep_visible(obj)
            raise

    def dumps(self):
        return None

    def loads(self, state):
        return None


def create(body, faces, distance, face_distances=None, name="OffsetFace", mode=MODE_CHAIN, face_radii=None):
    tip = body.Tip
    feature = body.newObject(FEATURE_TYPE, name)
    HDOffsetFace(feature, float(distance))

    set_faces(feature, [str(f) for f in faces],
              face_distances or [0.0] * len(faces), face_radii or [0.0] * len(faces),
              shape=None if tip is None else tip.Shape)
    feature.Fillets = mode if mode in MODES else MODE_CHAIN
    if App.GuiUp:
        try:
            from hybriddesign.gui import offset_face_view
            offset_face_view.attach(feature)
        except Exception as exc:
            App.Console.PrintLog("[HD] offset face view provider not attached: %s\n" % exc)
    for obj, shown in ((tip, False), (feature, True)):
        try:
            if obj is not None:
                obj.Visibility = shown
        except Exception:
            pass
    body.Document.recompute()
    return feature
