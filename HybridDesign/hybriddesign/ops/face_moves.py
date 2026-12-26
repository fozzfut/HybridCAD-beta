# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Where a face, an edge or a vertex has gone when a feature MOVED it: Scale, Offset Face and the wall of a Shell."""
import itertools
import math

import FreeCAD as App

TOL = 1e-9

ASKED = 3

SPOTS = 6


def _source(owner):
    if getattr(owner, "TypeId", "") == "App::Link":
        try:
            owner = owner.getLinkedObject(True)
        except Exception:
            return None
    return owner


def _is_step(obj):
    from hybriddesign.ops import offset_face, scale
    kind = getattr(obj, "HDKind", "")
    return kind in (scale.KIND, offset_face.KIND) and not getattr(obj, "Suppressed", False)


def _is_wall(obj):
    from hybriddesign.ops import shell
    return shell.is_hd_shell(obj) and not getattr(obj, "Suppressed", False)


def steps(owner):
    obj = _source(owner)
    if getattr(obj, "TypeId", "") == "PartDesign::Body":
        obj = obj.Tip
    out, seen = [], set()
    while obj is not None and obj.Name not in seen:
        seen.add(obj.Name)
        if _is_step(obj) or _is_wall(obj):
            out.append(obj)
        obj = getattr(obj, "BaseFeature", None)
    out.reverse()
    return out


def _state(step):
    from hybriddesign.ops import scale
    if _is_wall(step):
        return [step.Name, "shell", float(step.Inside.Value), float(step.Outside.Value)]
    if step.HDKind == scale.KIND:
        return [step.Name, "scale"] + [float(v) for v in scale.current_factors(step)] + [float(v) for v in step.Center]
    return [step.Name, "offset", float(step.Distance.Value), [float(v) for v in step.FaceDistances], list(step.Faces),
            [float(v) for v in getattr(step, "FaceRadii", [])]]


def state(owner):
    try:
        return [_state(s) for s in steps(owner)]
    except Exception:
        return []


def _scaled(factors, center, elem, point, direction, back=False):
    f = [1.0 / v for v in factors] if back else list(factors)
    p = App.Vector(*[c + k * (x - c) for c, k, x in zip(center, f, point)])
    g = [1.0 / k for k in f] if elem == "Face" else f
    d = App.Vector(*[k * x for k, x in zip(g, direction)])
    return p, (d.normalize() if d.Length > TOL else d)


def _faces_at(shape, point):
    import Part
    from hybriddesign.ops import face_follow, offset_face
    out, vertex = [], Part.Vertex(point)
    for i, face in enumerate(shape.Faces, 1):
        box = offset_face.loose_box(face)
        if not box.isInside(point):
            continue
        try:
            if face.distToShape(vertex)[0] <= face_follow.ON_TOL:
                out.append((i, offset_face._normal_at(face, point)))
        except Exception:
            continue
    return out


def _on(shape, elem, point, direction):
    from hybriddesign.ops import face_follow
    if elem == "Face":
        return any(n.getAngle(direction) <= face_follow.ANGLE_TOL for _i, n in _faces_at(shape, point))
    import Part
    vertex = Part.Vertex(point)
    for item in (shape.Edges if elem == "Edge" else shape.Vertexes):
        try:
            if item.distToShape(vertex)[0] <= face_follow.ON_TOL:
                return True
        except Exception:
            continue
    return False


def _way(normals, distances):
    basis, v = [], App.Vector()
    for n, d in zip(normals, distances):
        rest = App.Vector(n)
        for b in basis:
            rest = rest - b * rest.dot(b)
        if rest.Length < 1e-6:
            if abs(v.dot(n) - d) > 1e-6:
                return None
            continue
        rest.normalize()
        v = v + rest * ((d - v.dot(n)) / rest.dot(n))
        basis.append(rest)
    return v


def _moved(step):
    from hybriddesign.ops import offset_face
    picked = {}
    radii = offset_face.radii_of(step)
    for name, distance, _common in offset_face.distances(step):
        if name not in radii:
            picked[offset_face.face_index(name)] = distance
    if picked and offset_face.mode_of(step) == offset_face.MODE_CHAIN:
        return offset_face.with_tangent_faces(step.BaseFeature.Shape, picked)
    return picked


def _offset_way(base, moved, elem, point, direction):
    from hybriddesign.ops import face_follow
    at = _faces_at(base, point)
    if elem == "Face":
        at = [(i, n) for i, n in at if n.getAngle(direction) <= face_follow.ANGLE_TOL]
        return at[0][1] * moved.get(at[0][0], 0.0) if at else None
    return _way([n for _i, n in at], [moved.get(i, 0.0) for i, _n in at]) if at else None


def _offset_back(step, moved, elem, point, direction):
    base = step.BaseFeature.Shape
    values = sorted(set(moved.values()) | {0.0}, key=abs)
    if elem == "Face":
        ways = [direction * d for d in values]
    else:
        normals = [n for _i, n in _faces_at(step.Shape, point)][:3]
        ways = [_way(normals, ds) for ds in itertools.product(values, repeat=len(normals))] if len(values) < 5 else []
    for way in ways:
        if way is None:
            continue
        there = _offset_way(base, moved, elem, point - way, direction)
        if there is not None and (there - way).Length <= 1e-6:
            return way
    return None


INNER, OUTER = "inner", "outer"


def _wall_side(step, number, sides):
    if number not in sides:
        from hybriddesign.ops import face_follow, shell_corners
        base, inside, outside = step.BaseFeature.Shape, float(step.Inside.Value), float(step.Outside.Value)
        sides[number] = None, 0.0

        for point, normal in shell_corners._spots(step.Shape.getElement("Face%d" % number), SPOTS):
            for side, off, way in ((OUTER, outside, 1.0), (INNER, inside, -1.0)):
                if any(n.getAngle(normal * way) <= face_follow.ANGLE_TOL for _i, n in _faces_at(base, point - normal * off)):
                    sides[number] = side, off
                    return sides[number]
    return sides[number]


def _off_wall(step, elem, points):
    from hybriddesign.ops import face_follow
    sides, shape = {}, step.Shape
    if elem == "Face":
        at = [i for i, n in _faces_at(shape, points[0][0]) if n.getAngle(points[0][1]) <= face_follow.ANGLE_TOL]
        if not at:
            return None
        side, off = _wall_side(step, at[0], sides)
        if side is None or side == OUTER and off <= TOL:
            return points, None
        return [(p - d * off, d if side == OUTER else d * -1.0) for p, d in points], ["wall", step.Name, side, off]
    back, walls = [], []
    for p, d in points:
        at = [(n,) + _wall_side(step, i, sides) for i, n in _faces_at(shape, p)]
        way = _way([n for n, _side, _off in at], [off for _n, _side, off in at]) if at else None
        if way is None:
            return None
        back.append((p - way, d))
        walls.append([[[float(v) for v in n], side, off] for n, side, off in at])
    if all(off <= TOL for wall in walls for _n, _side, off in wall):
        return points, None
    return back, ["walls", step.Name, walls]


def _on_wall(step, move, points):
    now = {INNER: float(step.Inside.Value), OUTER: float(step.Outside.Value), None: 0.0}
    if move[0] == "wall":
        way = 1.0 if move[2] == OUTER else -1.0
        return [(p + d * (way * now[move[2]]), d * way) for p, d in points]
    out = []
    for (p, d), wall in zip(points, move[2]):
        way = _way([App.Vector(*n) for n, _side, _off in wall], [now[side] for _n, side, _off in wall])
        if way is None:
            return None
        out.append((p + way, d))
    return out


def remember(owner, row):
    found = steps(owner)
    if not found:
        return
    from hybriddesign.ops import scale
    elem = row.get("elem", "Face")
    points = [(App.Vector(*p), App.Vector(*d)) for p, d in row["samples"]]
    moves = []
    for step in reversed(found):
        if _is_wall(step):
            off = _off_wall(step, elem, points)
            if off is None:
                break
            points, move = off
            if move is not None:
                moves.append(move)
            continue
        if step.HDKind == scale.KIND:
            if not _on(step.Shape, elem, *points[0]):
                break
            factors, center = [float(v) for v in scale.current_factors(step)], [float(v) for v in step.Center]
            points = [_scaled(factors, center, elem, p, d, back=True) for p, d in points]
            moves.append(["scale", factors, center])
            continue
        moved = _moved(step)
        if elem == "Face":
            way = _offset_back(step, moved, elem, *points[0])
            if way is None:
                break
            distance = way.dot(points[0][1])
            if abs(distance) > TOL:
                points = [(p - d * distance, d) for p, d in points]
                moves.append(["face", distance])
            continue
        ways = [_offset_back(step, moved, elem, p, d) for p, d in points[:ASKED]]
        if ways[0] is None:
            break
        if any(w is None or (w - ways[0]).Length > 1e-6 for w in ways):
            break
        if ways[0].Length > TOL:
            points = [(p - ways[0], d) for p, d in points]
            moves.append(["by", [float(v) for v in ways[0]]])
    row["state"] = state(owner)
    if moves:
        row["moves"] = moves


def carried(owner, row):
    now = state(owner)
    if now == row.get("state", []):
        return None
    from hybriddesign.ops import scale
    elem, same = row.get("elem", "Face"), True
    points = [(App.Vector(*p), App.Vector(*d)) for p, d in row.get("samples") or []]
    if not points:
        return None

    def uniform(factors):
        return math.isclose(factors[0], factors[1]) and math.isclose(factors[1], factors[2])

    walls, there = {}, set(step.Name for step in steps(owner))
    for move in row.get("moves") or []:
        if move[0] in ("wall", "walls"):
            if move[1] not in there:
                return None
            walls[move[1]] = move
            if move[0] == "wall":
                way = 1.0 if move[2] == OUTER else -1.0
                points = [(p - d * move[3], d * way) for p, d in points]
            else:
                points = [(p - _way([App.Vector(*n) for n, _side, _off in wall], [off for _n, _side, off in wall]), d)
                          for (p, d), wall in zip(points, move[2])]
        elif move[0] == "scale":
            points = [_scaled(move[1], move[2], elem, p, d, back=True) for p, d in points]
            same = same and uniform(move[1])
        elif move[0] == "face":
            points = [(p - d * move[1], d) for p, d in points]
        else:
            points = [(p - App.Vector(*move[1]), d) for p, d in points]
    for step in steps(owner):
        base = getattr(step.BaseFeature, "Shape", None)
        if base is None or base.isNull():
            continue
        if _is_wall(step):
            if step.Name in walls:
                points = _on_wall(step, walls[step.Name], points)
                if points is None:
                    return None
                continue
            if float(step.Outside.Value) <= TOL:
                continue
            opened = set(step.Faces[1]) if step.Faces else set()
            moved = dict((i, float(step.Outside.Value)) for i in range(1, len(base.Faces) + 1) if "Face%d" % i not in opened)
            ways = [_offset_way(base, moved, elem, p, d) for p, d in points]
            points = [(p + (w or App.Vector()), d) for (p, d), w in zip(points, ways)]
            continue
        if step.HDKind == scale.KIND:
            if _on(base, elem, *points[0]):
                factors = scale.current_factors(step)
                points = [_scaled(factors, step.Center, elem, p, d) for p, d in points]
                same = same and uniform(factors)
            continue
        moved = _moved(step)
        ways = [_offset_way(base, moved, elem, p, d) for p, d in points]
        points = [(p + (w or App.Vector()), d) for (p, d), w in zip(points, ways)]
    return points, same
