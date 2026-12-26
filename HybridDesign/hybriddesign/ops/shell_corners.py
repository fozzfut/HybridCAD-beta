# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The walls of a Shell where the kernel's own way to them gives up, and whether a wall is the one that was asked for."""
import itertools
import math

import FreeCAD as App

from hybriddesign.ops import element_names, offset_face

VANISH = 1e-3
ON = 1e-5
NEAR = 5 * VANISH

LOOSE = 0.01

SPOTS = 9
PATCHES = ("BSplineSurface", "BezierSurface")
PATCH_SPOTS = (0.02, 0.35, 0.65, 0.98)
KINDS = ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")


def _at(base, faces):
    return set(i for i, face in enumerate(base.Faces) if any(face.isSame(other) for other in faces))


def _radii(face, key):
    if key is None or key[0] == "Plane":
        return None
    if key[0] != "Cone":
        return key[2][-1], key[2][-1]
    apex = App.Vector(*key[2][3:6])
    points = [v.Point for v in face.Vertexes] + [e.valueAt((e.FirstParameter + e.LastParameter) / 2.0) for e in face.Edges]
    along = [(p - apex).Length * math.tan(key[2][-1]) for p in points]
    return min(along), max(along)


def _left(base, removed, value):
    out = []
    for face in base.Faces:
        key = element_names.surface_key(face)
        radii = _radii(face, key)
        if radii is not None and not any(face.isSame(other) for other in removed):
            out.append((face, radii[0], radii[1], key[1]))
    return out


def _patch_used_up(face, value):
    side = 1.0 if (face.Orientation == "Reversed") == (value < 0) else -1.0
    u0, u1, v0, v1 = face.ParameterRange
    for u in PATCH_SPOTS:
        for v in PATCH_SPOTS:
            bent = max(side * k for k in face.curvatureAt(u0 + (u1 - u0) * u, v0 + (v1 - v0) * v))
            if bent * (abs(value) + VANISH) < 1.0:
                return False
    return True


def vanishing(base, removed, value):
    out = [face for face, _least, largest, side in _left(base, removed, value) if largest + side * value <= VANISH]
    if out:
        out += [face for face in base.Faces if face.Surface.TypeId[10:] in PATCHES and not any(face.isSame(other) for other in removed)
                and _patch_used_up(face, value)]
    return out


def half_used(base, removed, value):
    return [(face, least, largest) for face, least, largest, side in _left(base, removed, value)
            if least + side * value <= VANISH < largest + side * value
            and face.ParameterRange[1] - face.ParameterRange[0] < 2 * math.pi - 1e-6]


def _along(face, n):
    return [p for edge in face.Edges if not edge.Degenerated for p in edge.discretize(n)]


def _spots(face, enough):
    u0, u1, v0, v1 = face.ParameterRange
    out = []
    for k in range(16):
        u, v = u0 + (u1 - u0) * ((0.5 + 0.7548776662 * k) % 1.0), v0 + (v1 - v0) * ((0.5 + 0.5698402910 * k) % 1.0)
        if len(out) < enough and face.isPartOfDomain(u, v):
            normal = face.normalAt(u, v)
            if normal.Length > 1e-9:
                out.append((face.valueAt(u, v), normal.normalize()))
    return out if len(out) >= min(3, enough) else out + offset_face.samples(face, enough)


def _off(surface):
    kind = surface.TypeId[10:]
    if kind not in KINDS:
        return lambda p: 0.0
    if kind == "Sphere":
        centre, radius = surface.Center, surface.Radius
        return lambda p: abs((p - centre).Length - radius)
    at, axis = surface.Position if kind == "Plane" else surface.Apex if kind == "Cone" else surface.Center, App.Vector(surface.Axis)
    if kind == "Plane":
        return lambda p: abs((p - at).dot(axis))
    if kind == "Cylinder":
        radius = surface.Radius
        return lambda p: abs(p.distanceToLine(at, axis) - radius)
    if kind == "Cone":
        cosine, sine = math.cos(surface.SemiAngle), abs(math.sin(surface.SemiAngle))
        return lambda p: abs(p.distanceToLine(at, axis) * cosine - abs((p - at).dot(axis)) * sine)
    large, small = surface.MajorRadius, surface.MinorRadius
    return lambda p: min(abs(math.hypot(p.distanceToLine(at, axis) + way * large, (p - at).dot(axis)) - small) for way in (-1, 1))


def _side(face, p):
    surface = face.Surface
    u, v = surface.parameter(p)
    normal = App.Vector(face.normalAt(u, v))
    return (p - surface.value(u, v)).dot(normal) / (normal.Length or 1.0)


def _wall_ends(face, other, p, value, how):
    one, two = (App.Vector(f.normalAt(*f.Surface.parameter(p))).normalize() for f in (face, other))
    cosine = one.dot(two)
    if how == "gap" or abs(cosine) > 1 - 1e-6:
        return p + one * value
    if how == "open":
        return p + (one - two * cosine) * (value / (1 - cosine * cosine))
    return p + (one + two) * (value / (1 + cosine))


def _is_some(face):
    if face.Surface.TypeId[10:] not in KINDS:
        points, triangles = face.copy().tessellate(0.5)
        if sum((points[b] - points[a]).cross(points[c] - points[a]).Length for a, b, c in triangles) > 2e-3:
            return True
    return face.Area > ON


class _Near(object):
    def __init__(self, faces):
        self.faces, self.surfaces, self.boxes, self.wires = faces, [face.Surface for face in faces], [], {}
        self.off, self.some = [_off(surface) for surface in self.surfaces], {}
        for face, surface in zip(faces, self.surfaces):
            box = face.BoundBox
            if surface.TypeId == "Part::GeomOffsetSurface":
                box.enlarge(abs(surface.OffsetValue))
            self.boxes.append((box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax))

    def is_some(self, i):
        if i not in self.some:
            self.some[i] = _is_some(self.faces[i])
        return self.some[i]

    def beside(self, box, reach):
        x, y, z, xx, yy, zz = [n - reach for n in box[:3]] + [n + reach for n in box[3:]]
        return [i for i, at in enumerate(self.boxes)
                if at[0] <= xx and at[3] >= x and at[1] <= yy and at[4] >= y and at[2] <= zz and at[5] >= z]

    def _holes(self, i):
        if i not in self.wires:
            import Part
            face, out = self.faces[i], []
            if self.surfaces[i].TypeId == "Part::GeomPlane" and len(face.Wires) > 1:
                outer = face.OuterWire
                try:
                    out = [(wire, wire.BoundBox, Part.Face(wire))
                           for wire in [outer] + [wire for wire in face.Wires if not wire.isSame(outer)]]
                except Exception:
                    out = []
                for _wire, box, _within in out:
                    box.enlarge(ON)
            self.wires[i] = out
        return self.wires[i]

    def nearest(self, i, p):
        import Part
        beside, surface = self.faces[i], self.surfaces[i]
        if surface.TypeId[10:] in KINDS:
            u, v = surface.parameter(p)
            at = surface.value(u, v)
            if (at - p).Length <= self.off[i](p) + 1e-9:
                holes = self._holes(i)
                if holes:
                    beside = next((wire for number, (wire, box, within) in enumerate(holes) if (number == 0) != (
                        box.isInside(at) and within.isPartOfDomain(*within.Surface.parameter(at)))), None)
                elif beside.isPartOfDomain(u, v):
                    beside = None
                if beside is None:
                    return (at - p).Length, at
        away, points, _info = beside.distToShape(Part.Vertex(p))
        return away, points[0][0]

    def _from_box(self, i, p):
        x, y, z, xx, yy, zz = self.boxes[i]
        return math.hypot(max(x - p.x, 0.0, p.x - xx), max(y - p.y, 0.0, p.y - yy), max(z - p.z, 0.0, p.z - zz))

    def nearer(self, i, p, limit):
        return self._from_box(i, p) < limit and self.off[i](p) < limit and self.nearest(i, p)[0] < limit

    def by_point(self, p, among):
        found = []
        for least, i in sorted((max(self._from_box(i, p), self.off[i](p)), i) for i in among) + [(math.inf, None)]:
            for ready in sorted((each for each in found if each[0] < least - ON), key=lambda each: each[0]):
                found.remove(ready)
                yield ready[1:]
            if i is not None:
                far, at = self.nearest(i, p)
                there = next((each[2] for each in found if (each[1] - at).Length <= ON), None)
                if there is None:
                    found.append((far, at, [i]))
                else:
                    there.append(i)

    def closest(self, p, among):
        away, at, there = None, None, set()
        for least, i in sorted((max(self._from_box(i, p), self.off[i](p)), i) for i in among):
            if away is not None and least > away + ON:
                break
            far, point = self.nearest(i, p)
            if away is None or far < away - ON:
                away, at, there = far, point, set()
            if far <= away + ON:
                there.add(i)
        return away, at, there


def skin(base, shape):
    import Part
    found, own = element_names.elements_of(base), []
    unknown = [i for i, key in enumerate(found.keys) if key is None]
    for face in shape.Faces:
        key = element_names.surface_key(face)
        turned = key and ((key[0], 1, tuple(-x for x in key[2])) if key[0] == "Plane" else (key[0], -key[1], key[2]))
        points = [p for p, _normal in _spots(face, 1)[:1]] if unknown else []
        if not (found.on(key) or found.on(turned) or any(found.holds(i, p) for i in unknown for p in points)):
            own.append(face)
    return Part.Compound(own)


def _lids(faces, stay, used):
    import Part
    out, edges = [], [edge for i in used for edge in faces[i].Edges]
    for i in stay:
        face = faces[i]
        if i not in used and face.Surface.TypeId == "Part::GeomPlane" and len(face.Wires) > 1:
            outer = face.OuterWire
            out += [Part.Face(wire) for wire in face.Wires if not wire.isSame(outer)
                    and all(any(edge.isSame(other) for other in edges) for edge in wire.Edges)]
    return out


def wrong_thickness(base, removed, wall, value, sharp):
    faces, gone, wall = offset_face.plain(base).cleaned().Faces, _at(base, removed), wall.cleaned()
    stay = [i for i in range(len(faces)) if i not in gone]
    part, made, own = _Near(faces), _Near(wall.Faces), _Near(skin(base, wall).Faces)
    used = _with_ends(base, vanishing(base, removed, value), value)
    thick, way = abs(value), 1.0 if value > 0 else -1.0
    step = min(NEAR, thick / 10.0)
    blur = wall.getTolerance(1)
    if blur > max(LOOSE, 2 * base.getTolerance(1)):
        return "its edges would lie up to %.2g mm off its faces" % blur
    lids = _Near(_lids(faces, stay, used))

    rims = {i: step if faces[i].Surface.TypeId[10:] in KINDS else thick / 5.0 for i in gone}
    spots = {i: _spots(faces[i], max(3, min(SPOTS, 300 // len(stay)))) for i in stay}

    def staying(box, reach):
        return [i for i in part.beside(box, reach) if i not in gone]

    def thin(p, near):
        for j in near:
            if own.nearer(j, p, thick - step) and own.is_some(j):
                end = own.nearest(j, p)[1]
                at = part.closest(end, staying(tuple(end) * 2, thick))[1] or end
                if not any(abs(_side(faces[i], end)) <= rims[i] or part.nearer(i, at, step) for i in gone):
                    return True
        return False

    def filled(p):
        if base.isInside(p, 1e-6, True) == (value > 0):
            return None
        return wall.isInside(p, 1e-6, True) == (value > 0 or bool(removed))

    def to_rim(p, out):
        far = thick + step
        for i in gone:
            side = _side(faces[i], p)
            turn = math.copysign(1.0, side)
            if abs(side) > ON and turn * _side(faces[i], p + out * far) < rims[i]:
                near = 0.0
                for _halving in range(12):
                    middle = (near + far) / 2.0
                    if turn * _side(faces[i], p + out * middle) < rims[i]:
                        far = middle
                    else:
                        near = middle
        return far

    def in_a_corner(p, slack=ON):
        at = part.closest(p, staying(tuple(p) * 2, 30 * thick))[2]
        return (sharp and len(at) > 1 or bool(at & used)) and all(way * _side(faces[i], p) <= thick + slack for i in at - used)

    def past_another(p):
        for at, there in part.by_point(p, [i for i in staying(tuple(p) * 2, 30 * thick) if i not in used]) if sharp else ():
            if len(there) > 1 and max(way * _side(faces[i], p) for i in there) <= thick + ON and in_sight(p, at):
                return True
        return False

    def run_on(p):
        for i in staying(tuple(p) * 2, 30 * thick):
            if i not in used and abs(way * _side(faces[i], p) - thick) <= step:
                at = part.nearest(i, p)[1]
                if any(part.nearer(j, at, step) for j in gone):
                    return True
                meet = [j for j in staying(tuple(at) * 2, ON) if j not in used and part.nearer(j, at, 10 * ON)] if sharp else ()
                if len(meet) > 1 and all(way * _side(faces[j], p) <= thick + step for j in meet) and in_sight(p, at):
                    return True
        return False

    def at_a_slope(p):
        for i in staying(tuple(p) * 2, 30 * thick) if gone else ():
            if i not in used and -ON <= way * _side(faces[i], p) <= thick + ON:
                at = part.nearest(i, p)[1]
                if any(part.nearer(j, at, step) for j in gone) and in_sight(p, at):
                    return True
        return False

    def round_the_crease(p, there):
        for i, j in itertools.combinations(sorted(there), 2):
            for edge in faces[i].Edges:
                if any(edge.isSame(other) for other in faces[j].Edges):
                    curve = edge.Curve
                    if abs((curve.value(curve.parameter(p)) - p).Length - thick) <= step:
                        return True
        return False

    def in_sight(p, at):
        import Part
        line = Part.makeLine(p, at + (p - at).normalize() * step)
        box = line.BoundBox
        return not any(line.distToShape(faces[i])[0] <= ON for i in part.beside(
            (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax), ON))

    for i in stay if removed else ():
        near = made.beside(part.boxes[i], step)
        if not all(any(made.nearer(j, p, step / 10.0) for j in near) for p, _normal in spots[i]):
            return "Face%d, which stays, would have none" % (i + 1)
    for i in stay:
        near, around = own.beside(part.boxes[i], thick), staying(part.boxes[i], 2 * (thick + step))
        ends, over = made.beside(part.boxes[i], thick + step), False
        for p, normal in spots[i]:
            if thin(p, near):
                return "it would be thinner than asked at Face%d" % (i + 1)
            if i in used:
                continue
            out = normal * way
            behind = p + out * (thick + step)
            if any(made.nearer(j, p + out * thick, step / 10.0) for j in ends):
                over = True
            elif not (any(part.nearer(j, behind, thick + step / 2.0) for j in around)
                      or any(lids.nearer(j, behind, thick + step / 2.0) for j in range(len(lids.faces)))):
                far = to_rim(p, out)
                if far <= thick and any(made.nearer(j, p + out * far, 2 * step) for j in ends):
                    continue
                if far > thick and filled(behind) and not (in_a_corner(behind) or past_another(behind) or at_a_slope(behind)):
                    return "it would be thicker than asked at Face%d" % (i + 1)
                if filled(p + out * (min(far, thick) - step)) is False:
                    return "it would be thinner than asked at Face%d" % (i + 1)
        if not over and any(thin(p, near) for p in _along(faces[i], 9)):
            return "it would be thinner than asked at Face%d" % (i + 1)
    for i in gone if value > 0 else ():
        if is_end(faces, faces[i]) and past_the_rim(faces, gone, i, wall, step):
            return "it would go on past Face%d, which is removed" % (i + 1)
    for number, face in enumerate(own.faces):
        for p, _normal in _spots(face, 3) if own.is_some(number) else ():
            if any(abs(_side(faces[i], p)) <= rims[i] for i in gone):
                continue
            away, at, there = part.closest(p, staying(tuple(p) * 2, thick + step))
            if away is None or away > thick + step:
                if any(abs(lids.nearest(j, p)[0] - thick) <= step for j in range(len(lids.faces))):
                    continue
                away, at, there = part.closest(p, staying(tuple(p) * 2, 30 * thick))
                on = any(abs(way * _side(faces[i], p) - thick) <= step for i in there - used)
                at_rim = any(part.nearer(i, at, step) for i in gone)
                if not (on and in_a_corner(p, step) or run_on(p) or at_rim and not sharp and round_the_crease(p, there - used)):
                    return "it would be thicker than asked at Face%d" % (min(there or {0}) + 1)
            elif away < thick - step and not any(part.nearer(i, at, step) for i in gone):
                return "it would be thinner than asked at Face%d" % (min(there) + 1)
    return None


def is_end(faces, removed):
    return removed.Surface.TypeId == "Part::GeomPlane" and all(
        _side(removed, p) <= ON for face in faces
        for p in [App.Vector(v.Point) for v in face.Vertexes] + [p for p, _normal in _spots(face, 3)])


def past_the_rim(faces, gone, i, shape, step=ON):
    import Part
    removed, box = faces[i], shape.BoundBox
    if all(_side(removed, App.Vector(*corner)) <= step
           for corner in itertools.product((box.XMin, box.XMax), (box.YMin, box.YMax), (box.ZMin, box.ZMax))):
        return []
    at, points = removed.CenterOfMass, []
    out = App.Vector(removed.normalAt(*removed.Surface.parameter(at))).normalize()
    for edge in removed.Edges:
        near = min(NEAR, edge.Length / 10)
        points += [Part.Vertex(edge.valueAt(edge.getParameterByLength(far))) for far in (near, edge.Length / 2, edge.Length - near)]
    past = Part.Face(Part.Wire(Part.makeCircle(4 * box.DiagonalLength, at, out))).extrude(out * 4 * box.DiagonalLength)
    pieces = shape.common(past).Solids
    part, stay = _Near(faces), [j for j in range(len(faces)) if j not in gone] if pieces else []
    beside = set(j for j in stay if any(edge.isSame(other) for edge in faces[j].Edges for other in removed.Edges))

    def of_another(piece):
        ends = (part.closest(p, stay)[2] for face in piece.Faces for p, _normal in _spots(face, 3) if _side(removed, p) > step)
        return any(not there & beside for there in ends)
    return [piece for piece in pieces
            if any(piece.distToShape(point)[0] <= 10 * ON for point in points) or not of_another(piece)]


def _axis(face):
    surface = face.Surface
    if surface.TypeId[10:] not in ("Cylinder", "Cone", "Toroid"):
        return None
    return App.Vector(surface.Center), App.Vector(surface.Axis).normalize()


def _within(face, point, axis, limit):
    surface = face.Surface
    kind = surface.TypeId[10:]
    if kind == "Plane":
        about = App.Vector(surface.Axis).cross(axis).Length < 1e-7 and face.BoundBox.DiagonalLength <= 3 * limit
    elif kind == "Sphere":
        about = App.Vector(surface.Center).distanceToLine(point, axis) < 1e-6
    else:
        own = _axis(face)
        about = own is not None and own[1].cross(axis).Length < 1e-7 and own[0].distanceToLine(point, axis) < 1e-6
    return about and all(p.distanceToLine(point, axis) <= limit for p in _along(face, 5))


def _with_ends(base, faces, value):
    found, limit = element_names.elements_of(base), abs(value) + VANISH
    used, turn = _at(base, faces), {}
    for i in used:
        u0, u1 = found.faces[i].ParameterRange[:2]
        turn[found.keys[i]] = turn.get(found.keys[i], 0.0) + u1 - u0
    out = set(used)
    for start in sorted(used):
        key = found.keys[start]
        if key is None or key[0] not in ("Cylinder", "Cone") or turn[key] < 2 * math.pi - 1e-6:
            continue
        point, axis = _axis(found.faces[start])
        ends, todo = {start}, [start]
        while todo:
            for i in found.neighbours(todo.pop()) - ends:
                if _within(found.faces[i], point, axis, limit):
                    ends.add(i)
                    todo.append(i)

        def leads_on(i):
            stay, go = [], []
            for edge, at in zip(found.edges, found.at_edge):
                if i in at and len(at) > 1:
                    (go if at <= ends else stay).extend(p.distanceToLine(point, axis) for p in edge.discretize(5))
            return bool(stay) and (not go or max(stay) >= min(go) - ON)
        while True:
            own = set(i for i in ends - used if leads_on(i))
            if not own:
                break
            ends -= own
        out |= ends
    return out


class _Slope(object):
    def __init__(self, face, key, value):
        kind, side, numbers = key or ("", 0, ())
        self.closed = self.ring = None
        if (kind, side * value > 0) not in (("Cone", False), ("Toroid", True)):
            return
        self.axis, self.at = App.Vector(*numbers[:3]), App.Vector(*numbers[3:6])
        if kind == "Cone":
            self.lean = numbers[-1]
            self.closed = abs(value) / math.sin(self.lean)
        else:
            large, small = self.ring = numbers[-2:]
            if sum(self.level(p) for p in _along(face, 5)) < 0:
                self.axis = self.axis * -1.0
            self.closed = math.sqrt(max((small + abs(value)) ** 2 - (large - VANISH) ** 2, 0.0))

    def level(self, p):
        return (p - self.at).dot(self.axis)

    def radius(self, level, off=0.0):
        if self.ring is None:
            return (level - off / math.sin(self.lean)) * math.tan(self.lean)
        return self.ring[0] - math.sqrt(max((self.ring[1] + off) ** 2 - level ** 2, 0.0))

    def solid(self, low, high, off=0.0):
        import Part
        low, high = min(low, high), max(low, high)
        narrow, wide = max(self.radius(low, off), 0.0), self.radius(high, off)
        if self.ring is None:
            return Part.makeCone(narrow if narrow > ON else 0.0, wide, high - low, self.at + self.axis * low, self.axis)
        out = self.axis.cross(App.Vector(*(float(k == min(range(3), key=lambda n: abs(self.axis[n]))) for k in range(3)))).normalize()

        def at(level, radius):
            return self.at + self.axis * level + out * radius
        middle = (low + high) / 2.0
        line = [Part.Arc(at(low, narrow), at(middle, self.radius(middle, off)), at(high, wide)).toShape(),
                Part.makeLine(at(high, wide), at(high, 0)), Part.makeLine(at(high, 0), at(low, 0))]
        if narrow > ON:
            line.append(Part.makeLine(at(low, 0), at(low, narrow)))
        return Part.Face(Part.Wire(line)).revolve(self.at, self.axis, 360)


def _cut_off(found, i, edges, pin, removed, value):
    import Part
    slope, thick, way = _Slope(found.faces[i], found.keys[i], value), abs(value), math.copysign(1.0, value)
    if slope.closed is None:
        return None
    at = {e: [slope.level(p) for p in found.edges[e].discretize(5)] for e in edges}
    foot = min(min(levels) for levels in at.values())
    narrow = [e for e in edges if max(at[e]) <= foot + ON]
    if abs(sum(found.edges[e].Length for e in narrow) - 2 * math.pi * slope.radius(foot)) > NEAR:
        return None
    wide, walls = [], []
    for edge, beside in zip(found.edges, found.at_edge):
        if i in beside and not beside <= pin | {i}:
            points, faces = edge.discretize(33), [found.faces[j] for j in beside - {i}]
            wide += [slope.level(p) for p in points]
            if len(faces) == 1:
                inner = offset_face.concave(found.shape, found.faces[i], faces[0], edge)
                how = "open" if beside & removed else "gap" if inner is None or inner == (value < 0) else "corner"
                walls += [slope.level(_wall_ends(found.faces[i], faces[0], p, value, how)) for p in points[::4]]
    if not wide or min(wide) <= foot + ON:
        return None
    end = slope.closed
    for key in (found.keys[j] for j in pin):
        if key and key[0] == "Plane" and slope.axis.dot(App.Vector(*key[2][:3])) * way > 1 - 1e-9:
            end = max(end, slope.level(App.Vector(*key[2][:3]) * key[2][3]) + thick)
    low, high = max(end - thick, 0.0), min(wide + [level - thick for level in walls])
    if high - low <= VANISH:
        raise ValueError("Face%d, next to what the wall uses up, is too short for its wall to end on it" % (i + 1))
    if foot > (low + 3 * high) / 4.0:
        cut, plane, added = (low + high) / 2.0, None, value < 0
        move = slope.solid(cut, max(wide))
    else:
        cut, added = max(foot, (3 * low + high) / 4.0), value > 0
        move = slope.solid(foot, cut) if cut - foot > ON else None

        plane = Part.Face(Part.Plane(slope.at + slope.axis * foot, slope.axis * way), Part.Wire([found.edges[e] for e in narrow]))
    return i, narrow, plane, move, added, slope.solid(end, cut + thick, thick)


def _together(found, faces):
    todo = set(faces)
    while todo:
        group, more = set(), [min(todo)]
        while more:
            i = more.pop()
            if i in todo:
                todo.discard(i)
                group.add(i)
                more += found.neighbours(i) & todo
        yield group


def _closed_over(base, gone, removed, value):
    import Part
    found, cuts = element_names.elements_of(base), []

    def border(faces):
        out = {}
        for e, at in enumerate(found.at_edge):
            for i in at - faces if at & faces else ():
                out.setdefault(i, set()).add(e)
        return out
    for pin in _together(found, gone):
        cuts += [cut for cut in (_cut_off(found, i, edges, pin, removed, value) for i, edges in border(pin).items()) if cut]
    out, swap, moves, ends, left = [], [], [], [], set()
    for pin in _together(found, gone | set(cut[0] for cut in cuts if cut[2] is None)):
        beside, loops = border(pin), []
        mine = [cut for cut in cuts if cut[0] in pin or beside.get(cut[0], set()) >= set(cut[1])]
        for i, edges in beside.items():
            edges -= set(e for cut in mine if cut[0] == i for e in cut[1])
            outline = found.faces[i].OuterWire if edges else None
            for wire in found.faces[i].Wires if edges else ():
                own = set(found.shape.findSubShape(edge)[1] - 1 for edge in wire.Edges) if not wire.isSame(outline) else set()
                if own and own <= edges:
                    loops.append(wire)
                    edges -= own
        if any(beside.values()):
            left |= pin & gone
            continue
        first, *others = [found.faces[i] for i in pin]
        planes = [cut[2] for cut in mine if cut[2] is not None]
        if planes:
            swap.append((first, Part.Compound(planes)))
        out += others + loops + ([] if planes else [first])
        moves += [cut[3:5] for cut in mine if cut[3] is not None]
        ends += [cut[5] for cut in mine]
    plain = found.shape.replaceShape(swap) if swap else found.shape
    return plain.removeShape(out) if out else plain, [found.faces[i] for i in left], moves, ends


def without(base, removed, value, half=()):
    import Part
    gone = _with_ends(base, vanishing(base, removed, value), value) | _at(base, [each[0] for each in half])
    open_at = _at(base, removed)
    plain, left, moves, ends = _closed_over(base, gone - open_at, open_at, value)
    if left:
        plain = plain.defeaturing(left)
    for adds in (True, False):
        solids = [solid for solid, added in moves if added == adds]
        if solids:
            plain = plain.fuse(solids) if adds else plain.cut(solids)
    if plain.isNull() or len(plain.Solids) != len(base.Solids) or not plain.isValid():
        raise ValueError("the roundings the wall uses up cannot be taken out")
    names = [offset_face.matching_face(plain, face) for face in removed]
    if None in names:
        raise ValueError("a removed face is not on the part without the roundings the wall uses up")
    found = [plain.getElement(name) for name in dict.fromkeys(names)]
    if vanishing(plain, found, value):
        raise ValueError("the part has no form without the roundings the wall uses up")
    mine, out = element_names.elements_of(base), open_at | gone
    for face in found:
        for i in mine.on(element_names.surface_key(face)):
            if i not in out and any(face.distToShape(Part.Vertex(p))[0] <= ON for p, _n in _spots(mine.faces[i], 3)):
                raise ValueError("without what the wall uses up, a removed face runs on into Face%d, which stays" % (i + 1))
    return plain, found, ends


def cut_edges(base):
    beside, at = {}, {}
    for i, face in enumerate(base.Faces):
        for edge in face.Edges:
            beside.setdefault(edge.hashCode(), set()).add(i)
    for edge in base.Edges:
        for vertex in edge.Vertexes:
            at.setdefault(vertex.hashCode(), []).append(edge.hashCode())
    return any(len(edges) == 2 and edges[0] != edges[1] and beside.get(edges[0]) == beside.get(edges[1])
               for edges in at.values())


def joined(base, removed):
    import Part
    unify = Part.ShapeUpgrade.UnifySameDomain(base, True, False, False)
    unify.build()
    whole = unify.shape()
    if whole.isNull() or len(whole.Faces) != len(base.Faces) or len(whole.Solids) != len(base.Solids) or not whole.isValid():
        raise ValueError("the pieces of the part's edges cannot be joined")
    if len(whole.Edges) == len(base.Edges):
        raise ValueError("the part's edges are not in pieces")
    names = [offset_face.matching_face(whole, face) for face in removed]
    if None in names:
        raise ValueError("a removed face is not on the part with its edges joined")
    return whole, [whole.getElement(name) for name in dict.fromkeys(names)]


def run_on(whole, ends, value):
    if not ends:
        return whole
    return (whole.fuse(ends) if value < 0 else whole.cut(ends)).removeSplitter()


def not_by_intersection(base, removed, value, taken_out):
    found, gone = element_names.elements_of(base), _at(base, removed)
    for i, (face, key) in enumerate(zip(found.faces, found.keys)):
        if (taken_out and i not in gone and key is not None and key[0] == "Toroid" and key[1] * value > 0
                and abs(key[2][-2] - key[2][-1] - abs(value)) <= VANISH):
            up = [(p - App.Vector(*key[2][3:6])).dot(App.Vector(*key[2][:3])) for p in _along(face, 5)]
            if min(up) <= ON and max(up) >= -ON:
                return "it would just close the hole of a ring-shaped face"
    for at in found.at_edge:
        cones = [_axis(found.faces[i]) for i in at - gone if found.keys[i] is not None and found.keys[i][0] == "Cone"]
        if len(cones) == 2 and (cones[0][1].cross(cones[1][1]).Length > 1e-7 or cones[1][0].distanceToLine(*cones[0]) > ON):
            return "two cones cut into each other"
    return None


def by_intersection_first(base, removed, value):
    used = _with_ends(base, vanishing(base, removed, value), value)
    return all(i in used or face.Surface.TypeId[10:] in ("Plane", "Cylinder", "Cone") for i, face in enumerate(base.Faces))


def creases(base, removed, value):
    found = element_names.elements_of(base)
    gone = _at(base, removed)
    out = []
    for edge, faces in zip(found.edges, found.at_edge):
        if len(faces) != 2 or faces & gone:
            continue
        one, other = (found.faces[i] for i in faces)
        if offset_face.tangent(one, other, edge):
            continue
        inner = offset_face.concave(base, one, other, edge)
        if inner is None or inner == (value < 0):
            out.append(edge)
    return out


def sharpen(base, wall, removed, value):
    import Part
    open_at = []
    for edge in creases(base, removed, value):
        box = edge.BoundBox
        box.enlarge(abs(value) + ON)
        open_at.append((edge, box))
    if not open_at:
        return wall

    def roundings(shape):
        mine = element_names.elements_of(base)
        out = []
        for face in shape.Faces:
            points = [p for p, _n in offset_face.samples(face, 4)]
            if points and not mine.on(element_names.surface_key(face)) and any(
                    all(box.isInside(p) and abs(edge.distToShape(Part.Vertex(p))[0] - abs(value)) <= ON for p in points)
                    for edge, box in open_at):
                out.append(face)
        return out
    arcs = roundings(wall)
    if not arcs:
        return wall
    sharp = wall.defeaturing(arcs)
    if sharp.isNull() or not sharp.Solids or not sharp.isValid() or roundings(sharp):
        raise ValueError("the corners of the wall were not made sharp")
    return sharp
