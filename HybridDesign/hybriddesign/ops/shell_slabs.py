# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The wall of a Shell put together from slabs: the way that is left where the kernel's offset gives up."""
import itertools
import math

import FreeCAD as App

from hybriddesign.ops import offset_face, shell_corners

ON = 1e-7
SAME = 1e-5
STEEP = 0.1
MOST_FACES = 200
AT_ONCE = 40
TURNED = ("Cylinder", "Cone", "Sphere", "Toroid")


class NoSlabs(ValueError):
    pass


def _kind(face):
    return face.Surface.TypeId[10:]


def _normal(face, p):
    return App.Vector(face.normalAt(*face.Surface.parameter(p))).normalize()


def _middle(edge):
    return (edge.FirstParameter + edge.LastParameter) / 2.0


def _solid(shape):
    solids = shape.Solids
    if len(solids) != 1:
        raise NoSlabs("a piece of the wall is not one solid")
    if solids[0].Volume < 0:
        solids[0].reverse()
    return solids[0]


def _outline(points, arcs=()):
    import Part
    sides = []
    for i, p in enumerate(points):
        q = points[(i + 1) % len(points)]
        if (p - q).Length <= ON:
            continue
        if i in arcs:
            centre = arcs[i]
            half = (p - centre).normalize() + (q - centre).normalize()
            if half.Length < SAME:
                raise NoSlabs("half a circle in a corner")
            sides.append(Part.Arc(p, centre + half.normalize() * (p - centre).Length, q).toShape())
        else:
            sides.append(Part.makeLine(p, q))
    return Part.Face(Part.Wire(sides))


def _turn(section, at, axis, out, angle):
    import Part
    points = [App.Vector(v.Point) - at for v in section.Vertexes]
    if min(p.dot(out) for p in points) < -ON or not all(edge.Curve.TypeId == "Part::GeomLine" for edge in section.Edges):
        far = section.BoundBox.DiagonalLength + max(p.Length for p in points) + 1.0
        beside = _outline([at - axis * far, at - axis * far + out * far, at + axis * far + out * far, at + axis * far])
        inside = section.common(beside).Faces
        if len(inside) != 1:
            raise NoSlabs("a corner falls apart at an axis")
        section = inside[0]
    return _solid(section.revolve(at, axis, math.degrees(angle)))


def _slab(face, value):
    import Part
    kind = _kind(face)
    if kind == "Plane":
        return _solid(face.extrude(_normal(face, face.Vertexes[0].Point) * value))
    if kind in TURNED:
        surface, (u0, u1, v0, v1) = face.Surface, face.ParameterRange
        if abs(surface.toShape(u0, u1, v0, v1).Area - face.Area) <= 1e-6 * face.Area + ON:
            return _patch_slab(face, u0, u1, v0, v1, value)
    whole = face.makeOffsetShape(value, 1e-6, False, False, 0, 0, True)
    return _solid(whole if whole.Solids else Part.makeSolid(whole))


def _patch_slab(face, u0, u1, v0, v1, value):
    surface, kind, middle = face.Surface, _kind(face), (v0 + v1) / 2.0
    axis, at = App.Vector(surface.Axis).normalize(), App.Vector(surface.Apex if kind == "Cone" else surface.Center)
    low, half, high = (surface.value(u0, v) for v in (v0, middle, v1))
    out = half - at - axis * (half - at).dot(axis)
    out.normalize()
    little = min(0.1, (u1 - u0) / 2.0)
    if (App.Rotation(axis, math.degrees(little)).multVec(half - at) + at - surface.value(u0 + little, middle)).Length > 1e-6:
        axis = axis * -1.0
    wall = _normal(face, half) * value
    if kind in ("Cylinder", "Cone"):
        section = _outline([low, high, high + wall, low + wall])
    else:
        centre = at + out * surface.MajorRadius if kind == "Toroid" else at
        radius = (half - centre).Length
        end = radius + wall.dot(half - centre) / radius
        if v1 - v0 >= math.pi:
            raise NoSlabs("more than half of a tube")
        if end > ON:
            section = _outline([low, high, centre + (high - centre) * (end / radius), centre + (low - centre) * (end / radius)],
                               {0: centre, 2: centre})
        else:
            section = _outline([low, high, centre], {0: centre})
    return _turn(section, at, axis, out, u1 - u0)


class _Path(object):
    def __init__(self, edge):
        self.edge, curve = edge, edge.Curve
        self.start, end = edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)
        self.circle = curve.TypeId == "Part::GeomCircle"
        if self.circle:
            self.at, self.axis = App.Vector(curve.Center), App.Vector(curve.Axis).normalize()
            self.angle = edge.LastParameter - edge.FirstParameter
            self.out = (self.start - self.at).normalize()
            self.along = self.axis.cross(self.out)
        elif curve.TypeId == "Part::GeomLine":
            self.length = (end - self.start).Length
            self.along = (end - self.start).normalize()
        else:
            raise NoSlabs("an edge that is no line and no circle")

    def wall_way(self, face, way):
        first = _normal(face, self.start) * way
        for part in (0.5, 1.0):
            p = self.edge.valueAt(self.edge.FirstParameter + part * (self.edge.LastParameter - self.edge.FirstParameter))
            went = App.Rotation(self.axis, math.degrees(part * self.angle)).multVec(first) if self.circle else first
            if (_normal(face, p) * way - went).Length > SAME:
                raise NoSlabs("a face that leans another way further on along its edge")
        return first

    def on(self, first):
        if first:
            return self.along * -1.0
        return App.Rotation(self.axis, math.degrees(self.angle)).multVec(self.along) if self.circle else self.along

    def sweep(self, section, planes=(), run_on=(0.0, 0.0), beyond=()):
        run_on, beyond = list(run_on), list(beyond)
        reach = max((App.Vector(v.Point) - self.start).Length for v in section.Vertexes)
        for point, out in planes:
            first = (point - self.start).Length <= ON
            square = out.dot(self.on(first))
            if abs(square) > 1 - ON:
                continue
            if self.circle or abs(square) < STEEP:
                raise NoSlabs("a wall that ends on a slope")
            far = reach * math.sqrt(1 - square ** 2) / abs(square)
            run_on[0 if first else 1] = max(far, run_on[0 if first else 1])
            beyond.append(_half_space(point, out * math.copysign(1.0, square), 2 * (reach + far)))
        if self.circle:
            return _turn(section, self.at, self.axis, self.out, self.angle)
        solid = _solid(section.translated(self.along * -run_on[0]).extrude(self.along * (run_on[0] + self.length + run_on[1])))
        return _solid(solid.cut(beyond)) if beyond else solid


def _wall_line(path, face, way, thick):
    surface, kind, start = face.Surface, _kind(face), path.start
    end = start + way * thick
    if kind == "Plane" or path.circle and kind in ("Cylinder", "Cone"):
        return end, path.along.cross(way).normalize(), None
    if kind == "Cylinder":
        axis, centre = App.Vector(surface.Axis).normalize(), App.Vector(surface.Center)
        centre = centre + axis * (start - centre).dot(axis)
    elif kind == "Toroid" and path.circle:
        centre = App.Vector(surface.Center)
        flat = start - centre
        flat = flat - path.axis * flat.dot(path.axis)
        centre = centre + flat.normalize() * surface.MajorRadius
    elif kind == "Sphere" and path.circle:
        centre = App.Vector(surface.Center)
    else:
        raise NoSlabs("a face whose wall ends in no line and no circle")
    if (start - centre).dot(end - centre) <= ON:
        raise NoSlabs("the wall uses up a face beside a corner")
    return end, None, centre


def _meet(one, other, along, guess):
    (p, u, centre), (q, w, middle) = one, other
    if u is not None and w is not None:
        square = along.cross(w)
        if abs(u.dot(square)) < SAME:
            raise NoSlabs("walls that do not meet")
        return p + u * ((q - p).dot(square) / u.dot(square))
    if u is None and w is not None:
        p, u, centre, q, w, middle = q, w, middle, p, u, centre
    radius = (q - middle).Length
    if u is not None:
        foot = p + u * (middle - p).dot(u)
        rest = radius ** 2 - (foot - middle).Length ** 2
        step = u
    else:
        first, between = (p - centre).Length, middle - centre
        apart = between.Length
        if apart < ON:
            raise NoSlabs("walls that do not meet")
        between = between * (1.0 / apart)
        reach = (first ** 2 - radius ** 2 + apart ** 2) / (2 * apart)
        foot, rest, step = centre + between * reach, first ** 2 - reach ** 2, along.cross(between)
    if rest < -ON:
        raise NoSlabs("walls that do not meet")
    step = step * math.sqrt(max(rest, 0.0))
    return min((foot + step, foot - step), key=lambda p: (p - guess).Length)


def _wedge(path, faces, way, thick, sharp):
    ways = [path.wall_way(face, way) for face in faces]
    ends = [path.start + each * thick for each in ways]
    if ways[0].dot(ways[1]) < SAME - 1:
        raise NoSlabs("a knife's edge")
    if not sharp:
        return _outline([path.start] + ends, {1: path.start})
    lines = [_wall_line(path, face, each, thick) for face, each in zip(faces, ways)]
    corner = _meet(lines[0], lines[1], path.along, path.start + (ways[0] + ways[1]) * (thick / (1 + ways[0].dot(ways[1]))))
    round_about = {side: line[2] for side, line in zip((1, 2), lines) if line[2] is not None}
    return _outline([path.start, ends[0], corner, ends[1]], round_about)


def _half_space(point, out, size):
    import Part
    return Part.Face(Part.Wire(Part.makeCircle(size, point, out))).extrude(out * size)


def _beside(edge, face, value):
    import Part
    points, reach = edge.discretize(33), 4 * abs(value)
    if _kind(face) == "Plane":
        centre = edge.BoundBox.Center
        normal = _normal(face, points[0])
        centre = centre - normal * (centre - points[0]).dot(normal)
        wide = max((p - centre).Length for p in points) + reach
        return Part.Face(Part.Wire(Part.makeCircle(wide, centre, normal))).extrude(normal * value)
    if _kind(face) != "Cylinder":
        raise NoSlabs("an edge that is no line and no circle")
    start = face.ParameterRange[0]
    around, along = zip(*(face.Surface.parameter(p) for p in points))
    around = [start + (u - start + SAME) % (2 * math.pi) - SAME for u in around]
    if edge.isClosed():
        around = start, start + 2 * math.pi
    return _patch_slab(face, min(around), max(around), min(along) - reach, max(along) + reach, value)


def _between(edge, faces, value):
    for p in edge.discretize(9):
        if _normal(faces[0], p).dot(_normal(faces[1], p)) < -SAME:
            raise NoSlabs("a sharp edge that is no line and no circle")
    return _solid(_beside(edge, faces[0], value).common(_beside(edge, faces[1], value)))


def _sides(ways, middle):
    out = []
    for before, way in zip(ways[-1:] + ways, ways):
        side = before.cross(way)
        if side.Length < SAME:
            return None
        side = side.normalize() * -math.copysign(1.0, side.dot(middle))
        if max(side.dot(other) for other in ways) > SAME:
            return None
        out.append(side)
    return out


def _cell(point, ways, limits, thick):
    import Part
    middle, planes, corners = sum(ways, App.Vector()), [(way, (at - point).dot(way)) for at, way in limits], []
    sides = _sides(ways, middle)
    if not sides:
        raise NoSlabs("a corner that is not all outer or all inner edges")
    planes += [(side, 0.0) for side in sides]
    for (a, one), (b, two), (c, three) in itertools.combinations(planes, 3):
        volume = a.dot(b.cross(c))
        if abs(volume) > 1e-9:
            at = (b.cross(c) * one + c.cross(a) * two + a.cross(b) * three) * (1 / volume)
            if all(at.dot(way) <= far + ON for way, far in planes) and all((at - other).Length > ON for other in corners):
                corners.append(at)
    if max(at.Length for at in corners) > 10 * thick:
        raise NoSlabs("a corner too sharp")
    faces = []
    for way, far in planes:
        side = [at for at in corners if abs(at.dot(way) - far) <= 2 * ON]
        if len(side) > 2:
            centre = sum(side, App.Vector()) * (1.0 / len(side))
            first = (side[0] - centre).normalize()
            across = way.cross(first)
            side.sort(key=lambda at: math.atan2((at - centre).dot(across), (at - centre).dot(first)))
            faces.append(_outline([point + at for at in side]))
    return _solid(Part.makeSolid(Part.makeShell(faces)))


class _Corners(object):
    def __init__(self, base, removed, value, in_time=lambda: None):
        self.base, self.way, self.thick, self.in_time = base, math.copysign(1.0, value), abs(value), in_time
        self.faces, self.edges, self.beside, self.at = base.Faces, base.Edges, {}, {}
        self.points = [App.Vector(v.Point) for v in base.Vertexes]
        self.gone = set(i for i, face in enumerate(self.faces) if any(face.isSame(other) for other in removed))
        self.ends = [i for i in self.gone if value > 0 and shell_corners.is_end(self.faces, self.faces[i])]
        for i, face in enumerate(self.faces):
            for edge in face.Edges:
                self.beside.setdefault(base.findSubShape(edge)[1] - 1, set()).add(i)
        for e, edge in enumerate(self.edges):
            for v in self._ends(e) if not edge.Degenerated else ():
                self.at.setdefault(v, set()).add(e)
        self.gaps, self.open = {}, []
        for e, beside in self.beside.items():
            edge = self.edges[e]
            if len(beside) != 2 or beside <= self.gone or edge.Degenerated:
                continue
            one, other = sorted(beside, key=lambda i: (i in self.gone, i))
            if offset_face.tangent(self.faces[one], self.faces[other], edge):
                continue
            if beside & self.gone:
                self.open.append((e, one, other))
            elif offset_face.concave(base, self.faces[one], self.faces[other], edge) == (value < 0):
                self.gaps[e] = one, other

    def _ends(self, e):
        return [self.base.findSubShape(v)[1] - 1 for v in self.edges[e].Vertexes]

    def _around(self, v):
        return set().union(*[self.beside[e] for e in self.at[v]])

    def _along(self, e, path, sharp, run_on=(0.0, 0.0)):
        section, planes, beyond = _wedge(path, [self.faces[i] for i in self.gaps[e]], self.way, self.thick, sharp), [], []
        for v in set(self._ends(e)) if not self.edges[e].isClosed() else ():
            opened, point = self._around(v) & self.gone, self._point(v)
            if any(_kind(self.faces[i]) != "Plane" for i in opened):
                raise NoSlabs("a wall that ends on a round face")
            planes += [(point, _normal(self.faces[i], point)) for i in opened]
            first = (point - path.start).Length <= ON
            end = point - path.start + path.on(first) * run_on[0 if first else 1]
            for i, (at, way) in self.limits(v).items() if sharp and not path.circle else ():
                if i not in self.gaps[e] and max((App.Vector(p.Point) + end - at).dot(way) for p in section.Vertexes) > ON:
                    beyond.append(_half_space(at, way, 20 * self.thick))
        return path.sweep(section, planes, run_on, beyond)

    def limits(self, v):
        out, near = {}, [v] + [w for e in self.at[v] if self.edges[e].Length < 5 * self.thick for w in self._ends(e) if w != v]
        for corner in near if self.at[v] <= set(self.gaps) else ():
            for i in self._around(corner) if self.at[corner] <= set(self.gaps) else ():
                if _kind(self.faces[i]) == "Plane":
                    way = _normal(self.faces[i], self._point(corner)) * self.way
                    out.setdefault(i, (self._point(corner) + way * self.thick, way))
        return out

    def _point(self, v):
        return self.points[v]

    def _open_end(self, e, i, removed):
        edge, face, opened = self.edges[e], self.faces[i], self.faces[removed]
        middle = edge.valueAt(_middle(edge))
        between = _normal(face, middle).dot(_normal(opened, middle))
        if abs(between) < SAME or between > 1 - 1e-4:
            return None
        if _kind(opened) != "Plane":
            raise NoSlabs("a wall that ends on a round face")
        path = _Path(edge)
        wall = path.wall_way(face, self.way)
        on = path.wall_way(opened, 1.0).cross(path.along).normalize()
        on = on if on.dot(wall) > 0 else on * -1.0
        if on.dot(wall) < STEEP:
            raise NoSlabs("a wall that ends on a slope")
        half = App.Rotation(path.axis, math.degrees(path.angle / 2)) if path.circle else App.Rotation()
        into = path.along.cross(wall).normalize()
        if not face.isPartOfDomain(*face.Surface.parameter(middle + half.multVec(into) * 1e-3)):
            into = into * -1.0
        lacks = on.dot(into) < 0
        if not lacks and (self.way < 0 or removed in self.ends):
            return None
        planes = []
        for v in set(self._ends(e)) if not edge.isClosed() else ():
            point = self._point(v)
            for other in self.at[v] - {e}:
                if i in self.beside[other]:
                    gone, beside = self.beside[other] & self.gone, self.edges[other]
                    along = beside.tangentAt(min((beside.FirstParameter, beside.LastParameter),
                                                 key=lambda at: (beside.valueAt(at) - point).Length))
                    out = _normal(self.faces[min(gone)], point) if gone else _normal(face, point).cross(along)
                    if out.Length < SAME:
                        raise NoSlabs("a wall that ends in a point")
                    planes.append((point, out.normalize()))
        section = _outline([path.start, path.start + wall * self.thick, path.start + on * (self.thick / on.dot(wall))])
        return lacks, path.sweep(section, planes)

    def _past(self, i, removed, v):
        face, opened, point = self.faces[i], self.faces[removed], self._point(v)
        out = _normal(opened, point)
        lean = _normal(face, point).dot(out) * self.way
        if lean < -SAME and sum(e in self.gaps for e in self.at[v]) > 1:
            raise NoSlabs("a corner of the wall on a removed face")
        if lean < SAME or self.way < 0 or removed in self.ends:
            return None
        if _kind(face) != "Plane" or _kind(opened) != "Plane" \
                or any((App.Vector(corner.Point) - point).dot(out) > ON for corner in face.Vertexes):
            raise NoSlabs("a corner of the wall on a removed face")
        return _half_space(point, out, face.BoundBox.DiagonalLength + 2 * self.thick)

    def slabs(self):
        lack, over = [], {}
        for e, i, opened in self.open:
            self.in_time()
            end = self._open_end(e, i, opened)
            if end is not None:
                (lack if end[0] else over.setdefault(i, [])).append(end[1])
        for v in self.at:
            opened, along = self._around(v) & self.gone, [self.beside[e] for e in self.at[v]]
            for i in self._around(v) - self.gone if opened else ():
                if not any(i in beside and beside & self.gone for beside in along):
                    for j in opened:
                        cut = self._past(i, j, v)
                        if cut is not None:
                            over.setdefault(i, []).append(cut)
        slabs = {i: _slab(face, self.way * self.thick) for i, face in enumerate(self.faces) if i not in self.gone}
        return [_solid(slab.cut(over[i])) if i in over else slab for i, slab in slabs.items()] + lack

    def fillings(self, sharp):
        return self._sharp() if sharp else self._rounded()

    def _sharp(self):
        out, cells = [], {}
        for e in sorted(self.gaps):
            self.in_time()
            faces, run_on = [self.faces[i] for i in self.gaps[e]], [0.0, 0.0]
            if self.edges[e].Curve.TypeId not in ("Part::GeomLine", "Part::GeomCircle"):
                out.append(_between(self.edges[e], faces, self.way * self.thick))
                continue
            path = _Path(self.edges[e])
            for v in () if path.circle else set(self._ends(e)):
                point = self._point(v)
                if not self.at[v] <= set(self.gaps):
                    continue
                third, first = self._around(v) - set(self.gaps[e]), (point - path.start).Length <= ON
                if len(third) == 1 and (_normal(self.faces[min(third)], point) * self.way).dot(path.on(first)) > 1 - ON:
                    run_on[0 if first else 1] = self.thick
                else:
                    cells[v] = point
            out.append(self._along(e, path, True, run_on))
        for v, point in cells.items():
            faces = [self.faces[i] for i in self._round(v)]
            if any(_kind(face) != "Plane" for face in faces):
                raise NoSlabs("a corner beside a round face")
            out.append(_cell(point, [_normal(face, point) * self.way for face in faces], self.limits(v).values(), self.thick))
        return out

    def _round(self, v):
        pairs = [self.beside[e] for e in sorted(self.at[v])]
        order = [min(pairs[0])]
        while pairs:
            following = next((pair for pair in pairs if order[-1] in pair), None)
            if following is None:
                raise NoSlabs("a corner where the part only touches itself")
            pairs.remove(following)
            order.append(next(iter(following - {order[-1]}), order[-1]))
        if order[0] != order[-1] or len(set(order)) != len(order) - 1:
            raise NoSlabs("a corner where the part only touches itself")
        return order[:-1]

    def _rounded(self):
        import Part
        out, ends = [], set()
        for e in sorted(self.gaps):
            self.in_time()
            ends.update(v for v in self._ends(e) if not self.edges[e].isClosed() and not self._around(v) & self.gone)
            out.append(self._along(e, _Path(self.edges[e]), False))
        for v in sorted(ends):
            point, ball = self._point(v), Part.makeSphere(self.thick)
            outer = self.at[v] <= set(self.gaps)
            ways = [_normal(self.faces[i], point) * self.way for i in (self._round(v) if outer else sorted(self._around(v)))]
            middle = sum(ways, App.Vector())
            ball.Placement = App.Placement(point, App.Rotation(App.Vector(-1, 0, 0), middle))
            sides = _sides(ways, middle) if outer else None
            if sides:
                ball = _solid(ball.cut([_half_space(point, side, 4 * self.thick) for side in sides]))
            out.append(ball)
        return out


def whole(base, removed, value, sharp, in_time=lambda: None):
    if len(base.Faces) > MOST_FACES:
        raise NoSlabs("a part of %d faces" % len(base.Faces))
    corners = _Corners(base, removed, value, in_time)
    solids, result = corners.slabs() + corners.fillings(sharp), base
    for some in (solids[i:i + AT_ONCE] for i in range(0, len(solids), AT_ONCE)):
        in_time()
        result = result.cut(some) if value < 0 else result.fuse(some)
    for i in corners.ends:
        past = shell_corners.past_the_rim(corners.faces, corners.gone, i, result)
        if past:
            result = result.cut(past)
    if not result.Solids:
        raise NoSlabs("the wall leaves nothing of the part" if value < 0 else "no solid")
    return result.removeSplitter()
