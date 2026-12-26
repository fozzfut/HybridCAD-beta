# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The chamfer of a straight edge whose end stands under roundings that are there already: a flat cut on through them."""
import Part

from hybriddesign import log

SMOOTH = 1e-4
NEAR = 1e-5


def _normal(face, point):
    return face.normalAt(*face.Surface.parameter(point))


def _on(shape, vertex, kind):
    return shape.ancestorsOfType(vertex, kind)


class _End(object):
    def __init__(self, shape, edge, vertex, out, sides, convex, size):
        self.rounded, self.on, self.faces = False, None, []
        point = vertex.Point
        faces = [f for f in _on(shape, vertex, Part.Face) if not any(f.isSame(s) for s in sides)]
        for ridge in _on(shape, vertex, Part.Edge):
            if ridge.isSame(edge) or ridge.Degenerated:
                continue
            first = (ridge.valueAt(ridge.FirstParameter) - point).Length < NEAR
            way = ridge.tangentAt(ridge.FirstParameter if first else ridge.LastParameter) * (1 if first else -1)
            beside = _on(shape, ridge, Part.Face)
            if way.getAngle(out) > SMOOTH or len(beside) != 2 or any(b.isSame(s) for b in beside for s in sides):
                continue
            normals = [_normal(b, point) for b in beside]
            if not all(min(n.getAngle(_normal(s, point)) for n in normals) < SMOOTH for s in sides):
                continue
            far = ridge.valueAt(ridge.LastParameter if first else ridge.FirstParameter)
            top = next((v for v in ridge.Vertexes if (v.Point - far).Length < NEAR), None)
            height = (far - point).dot(out)
            if top is None or height <= 0:
                continue
            self.rounded, self.on = True, height + size
            self.faces = faces + _on(shape, top, Part.Face)
            return

        if len(faces) != 1 or faces[0].Surface.TypeId != "Part::GeomPlane":
            return
        self.faces, lean = faces, _normal(faces[0], point).dot(out)
        if abs(abs(lean) - 1.0) < 1e-9:
            self.on = 0.0
        elif (lean > 1e-3) == convex and abs(lean) > 1e-3:
            self.on = size * 2.0 / abs(lean)


def _into(face, point, along):
    way = along.cross(_normal(face, point)).normalize()
    return way if face.isInside(point + way * 1e-3, 1e-6, True) else way * -1.0


def _prepared(shape, edge, size):
    if edge.Curve.TypeId != "Part::GeomLine":
        return None
    sides = _on(shape, edge, Part.Face)
    if len(sides) != 2 or any(f.Surface.TypeId != "Part::GeomPlane" for f in sides):
        return None
    start, end = edge.Vertexes[0], edge.Vertexes[-1]
    along, middle = (end.Point - start.Point).normalize(), (start.Point + end.Point) * 0.5
    ways = [_into(f, middle, along) for f in sides]
    lean = ways[0].dot(_normal(sides[1], middle))
    if abs(lean) < 1e-3:
        return None
    convex = lean < 0
    ends = [_End(shape, edge, start, along * -1.0, sides, convex, size), _End(shape, edge, end, along, sides, convex, size)]
    if not any(e.rounded for e in ends) or any(e.on is None for e in ends):
        return None
    first = start.Point - along * ends[0].on
    corners = [first, first + ways[0] * size, first + ways[1] * size]
    prism = Part.Face(Part.makePolygon(corners + corners[:1])).extrude(along * (edge.Length + ends[0].on + ends[1].on))
    cut = Part.Plane(corners[1], corners[2], corners[1] + along)
    return prism, convex, [cut] + [f.Surface for f in sides + ends[0].faces + ends[1].faces]


def _off(surface, point):
    return (surface.value(*surface.parameter(point)) - point).Length


def _lies_on(face, surfaces):
    points, triangles = face.tessellate(0.1)
    some = points[:8] + points[-4:]
    if face.Surface.TypeId == "Part::GeomPlane" and triangles:
        some.append((points[triangles[0][0]] + points[triangles[0][1]] + points[triangles[0][2]]) * (1.0 / 3.0))
    return any(all(_off(s, p) < NEAR for p in some) for s in surfaces)


def _one(shape, edge, size):
    ready = _prepared(shape, edge, size)
    if ready is None:
        return None
    prism, convex, surfaces = ready
    piece = prism.common(shape) if convex else prism.cut(shape)
    if len(piece.Solids) != 1 or not piece.isValid() or not all(_lies_on(f, surfaces) for f in piece.Solids[0].Faces):
        return None
    result = shape.cut(prism) if convex else shape.fuse(piece)

    if len(shape.removeSplitter().Faces) == len(shape.Faces):
        result = result.removeSplitter()
    elif not convex:
        return None
    change = shape.Volume - piece.Volume if convex else shape.Volume + piece.Volume
    if (len(result.Solids) != len(shape.Solids) or not result.isValid()
            or abs(result.Volume - change) > 1e-7 * max(1.0, abs(shape.Volume))):
        return None
    return result


def meant(shape, index):
    try:
        return _prepared(shape, shape.Edges[index - 1], 1e-3) is not None
    except Exception:
        return False


def build(shape, edges, kernel, refused, left_of):
    try:
        flat = [(i, size) for i, size in edges if meant(shape, i) and refused(i, size)]
        if not flat:
            return None
        others = [row for row in edges if row not in flat]
        result = kernel(shape, others) if others else shape
        for index, size in flat:
            if result is None:
                return None
            left = [index] if result is shape else left_of(shape.Edges[index - 1], result)
            result = _one(result, result.Edges[left[0] - 1], size) if len(left) == 1 else None
    except Exception as exc:
        log("no flat chamfer through the roundings: %s: %s" % (type(exc).__name__, exc))
        return None
    if result is not None:
        log("%d edge%s under roundings: the chamfer is a flat cut through them" % (len(flat), "" if len(flat) == 1 else "s"))
    return result
