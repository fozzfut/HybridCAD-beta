# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A dimension of a sketch takes the value it is given, and the outline keeps its shape."""
import collections
import io
import itertools
import math
import re
import zipfile

import FreeCAD as App
import Part

from hybriddesign import log, main_thread

NOWHERE = -2000
SHORT = 1e-4
SAME = 1e-9
TOUCH = 1e-5
STRAIGHT = 0.02
ROUND = 9
SIDE = re.compile(r'Orientation="(\d+)"')
LEFT, RIGHT = 1, 2
UNSOLVED, GOOD = (0, 0, 0), (1, 0, 0)

_trying = [False]
_before = [None]
_known = collections.OrderedDict()
KNOWN_SKETCHES, KNOWN_DRAWINGS = 50, 30
_waiting = {}
STATS = {}
said = [None]


def trying():
    return _trying[0]


def _point(curve, which):
    if isinstance(curve, Part.Point):
        return App.Vector(curve.X, curve.Y, 0)
    return curve.Center if which == 3 else (curve.StartPoint, curve.EndPoint)[which - 1]


def _movable(curve):
    if isinstance(curve, Part.Point):
        return (1,)
    if isinstance(curve, Part.LineSegment):
        return (1, 2)
    return (3,) if hasattr(curve, "Center") else ()


def _put(curve, which, point):
    if isinstance(curve, Part.Point):
        curve.X, curve.Y = point.x, point.y
    elif which == 3:
        curve.Center = point
    else:
        setattr(curve, ("StartPoint", "EndPoint")[which - 1], point)


class _Drawing:
    def __init__(self, sketch, curves):
        self.sketch = sketch
        self.curves = [curve.clone() for curve in curves]
        self.outline = list(range(len(curves)))
        self.pairs = [((c.First, c.FirstPos), (c.Second, c.SecondPos)) for c in sketch.Constraints
                      if c.Type == "Coincident"]
        at = {}
        for number, curve in enumerate(curves):
            for which in (1, 2) if hasattr(curve, "StartPoint") else ():
                p = _point(curve, which)
                at.setdefault((round(p.x / TOUCH), round(p.y / TOUCH)), []).append((number, which))
        self.corners = [pair for ends in at.values() for pair in itertools.combinations(ends, 2)]
        for (a, _), (b, _) in self.corners + self.pairs:
            if a >= 0 and b >= 0:
                self._join(a, b)

    def _join(self, a, b):
        a, b = self.outline[a], self.outline[b]
        if a != b:
            self.outline = [a if x == b else x for x in self.outline]

    def curve(self, number):
        return self.curves[number] if number >= 0 else self.sketch.ExternalGeo[-number - 1]

    def outlines(self, *ends):
        return {self.outline[number] for number, _which in ends if number >= 0}

    def together(self, ends):
        found, more = set(ends), True
        while more:
            more = {b for pair in self.pairs for a, b in (pair, pair[::-1]) if a in found} - found
            found |= more
        return found

    def move(self, to, outlines, held=()):
        for number, curve in enumerate(self.curves):
            if self.outline[number] in outlines:
                for which in _movable(curve):
                    if (number, which) not in held:
                        _put(curve, which, to(_point(curve, which)))


def _aside(point, line):
    along = line.EndPoint - line.StartPoint
    return abs((point - line.StartPoint).cross(along).z) / along.Length if along.Length > SAME else 0.0


def _off(c, curve):
    one, two = curve(c.First), curve(c.Second) if c.Second != NOWHERE else None
    a = _point(one, c.FirstPos) if c.FirstPos else None
    b = _point(two, c.SecondPos) if two is not None and c.SecondPos else None
    line, line2 = (isinstance(x, Part.LineSegment) for x in (one, two))
    round_, round2 = (isinstance(x, (Part.Circle, Part.ArcOfCircle)) for x in (one, two))
    if c.Type == "Coincident" or c.Type in ("Tangent", "Perpendicular") and c.Third == NOWHERE:
        return (a - b).Length if a is not None and b is not None else None
    if c.Type in ("DistanceX", "DistanceY", "Horizontal", "Vertical"):
        run = (b - a if a is not None and b is not None else a if a is not None and two is None
               else one.EndPoint - one.StartPoint if line and two is None else None)
        if run is None or c.Type in ("Horizontal", "Vertical"):
            return run and abs(run.y if c.Type == "Horizontal" else run.x)
        return abs(abs(run.x if c.Type == "DistanceX" else run.y) - abs(c.Value))
    if c.Type == "Distance":
        length = ((b - a).Length if a is not None and b is not None else _aside(a, two) if a is not None and line2
                  else one.length() if line and two is None else None)
        return None if length is None else abs(length - abs(c.Value))
    if c.Type in ("Radius", "Diameter") and round_:
        return abs(one.Radius * (2 if c.Type == "Diameter" else 1) - c.Value)
    if c.Type == "PointOnObject" and a is not None:
        return _aside(a, two) if line2 else abs((a - two.Center).Length - two.Radius) if round2 else None
    if c.Type == "Equal":
        return (abs(one.length() - two.length()) if line and line2
                else abs(one.Radius - two.Radius) if round_ and round2 else None)
    return None


def loose(sketch, curves=None, constraints=None):
    curves, others, out = sketch.Geometry if curves is None else curves, sketch.ExternalGeo, {}
    for number, c in enumerate(sketch.Constraints if constraints is None else constraints):
        if c.Driving and c.IsActive:
            try:
                off = _off(c, lambda n: curves[n] if n >= 0 else others[-n - 1])
            except (AttributeError, IndexError, TypeError):
                continue
            if off is not None and off > TOUCH:
                out[number] = off
    return out


class _Way:
    def __init__(self, drawing, c):
        first, second = (c.First, c.FirstPos), (c.Second, c.SecondPos)
        flat = {"DistanceX": App.Vector(1, 0, 0), "DistanceY": App.Vector(0, 1, 0)}.get(c.Type)
        if second[0] == NOWHERE:
            first, second = ((-1, 1), first) if flat and first[1] else ((c.First, 1), (c.First, 2))
        curves = [drawing.curve(number) for number, _which in (first, second)]
        lines = [not end[1] and isinstance(curve, Part.LineSegment) for end, curve in zip((first, second), curves)]
        self.near, self.far = [[(end[0], 1), (end[0], 2)] if line else [(end[0], end[1] or 3)]
                               for end, line in zip((first, second), lines)]
        points = [None if line else _point(curve, ends[0][1])
                  for line, curve, ends in zip(lines, curves, (self.near, self.far))]
        for line, other in ((0, 1), (1, 0)):
            if lines[line]:
                start, along = curves[line].StartPoint, curves[line].EndPoint - curves[line].StartPoint
                along.normalize()
                points[line] = start + along * (points[other] - start).dot(along)
        self.start, run, value = points[0], points[1] - points[0], c.Value
        if flat:
            sign = -1.0 if run.dot(flat) < 0 else 1.0
            self.along, self.old, self.new = flat * sign, abs(run.dot(flat)), value * sign
        else:
            self.along, self.old, self.new = run, run.Length, abs(value)
            radii = [getattr(curve, "Radius", 0.0) for curve, end in zip(curves, (first, second)) if not end[1]]
            if any(radii):
                self.new = (sum(radii) + self.new if self.old > max(radii)
                            else max(radii) - (min(radii) if len(radii) > 1 else 0.0) - self.new)
            self.along.normalize()
        self._ends(drawing)

    def _ends(self, drawing):
        self.by = self.along * (self.new - self.old)
        self.apart = not drawing.outlines(*self.near) & drawing.outlines(*self.far)

    def back(self, drawing):
        self.start, self.near, self.far, self.along = (self.start + self.along * self.old, self.far, self.near,
                                                       self.along * -1.0)
        self._ends(drawing)


def _carried(drawing, way):
    if way.apart:
        drawing.move(lambda p: p + way.by, drawing.outlines(*way.far))
    return way.apart


def _stretched(drawing, way):
    if way.new <= 0 or way.old < SHORT:
        return False
    drawing.move(lambda p: p + way.by * max(0.0, min((p - way.start).dot(way.along) / way.old, 1.0)),
                 drawing.outlines(*way.near, *way.far))
    return True


def _scaled(drawing, way):
    if way.new <= 0 or way.old < SHORT:
        return False
    times, outlines = way.new / way.old, drawing.outlines(*way.near, *way.far)
    for number, curve in enumerate(drawing.curves):
        if drawing.outline[number] in outlines and hasattr(curve, "Radius"):
            curve.Radius *= times
    drawing.move(lambda p: way.start + (p - way.start) * times, outlines)
    return True


def _shifted(drawing, way):
    for number, which in drawing.together(way.far):
        if number >= 0 and which in _movable(drawing.curves[number]):
            _put(drawing.curves[number], which, _point(drawing.curves[number], which) + way.by)
    return True


def _started(drawing, how, back, distances):
    for c in distances:
        way = _Way(drawing, c)
        if back:
            way.back(drawing)
        if way.far[0][0] < 0 or not how(drawing, way):
            return False
    return True


def _turned(drawing, c, before):
    by, line, other = c.Value - before, c.First, c.Second
    if other >= 0:
        line, other = other, line
    elif other != NOWHERE:
        by = -by
    if not isinstance(drawing.curves[line], Part.LineSegment):
        return
    held = drawing.together({(other, 1), (other, 2)}) if other >= 0 else set()
    corners = held & {(line, 1), (line, 2)}
    corner = _point(drawing.curves[line], min(corners)[1] if corners else 1)
    place = App.Placement(App.Vector(), App.Rotation(App.Vector(0, 0, 1), math.degrees(by)), corner)
    outline = drawing.outlines((line, 1))
    for number, curve in enumerate(drawing.curves):
        if drawing.outline[number] in outline and isinstance(curve, (Part.ArcOfCircle, Part.ArcOfEllipse)):
            curve.rotate(App.Placement(App.Vector(), place.Rotation, curve.Center))
    drawing.move(place.multVec, outline, held)


def _sided(drawing, drawn):
    back = {number for number, (now, was) in enumerate(zip(drawing.curves, drawn)) if isinstance(was, Part.LineSegment)
            and (now.EndPoint - now.StartPoint).dot(was.EndPoint - was.StartPoint) < 0}
    out, turned = drawing.sketch.Constraints if back else (), False
    for c in out:
        if c.Type in ("Distance", "Tangent") and ((c.First in back and not c.FirstPos)
                                                  != (c.Second in back and not c.SecondPos)):
            side = int(SIDE.search(c.Content).group(1))
            if side & (LEFT | RIGHT):
                _turn(c, side ^ (LEFT | RIGHT))
                turned = True
    return out if turned else None


def _turn(c, orientation):
    packed = zipfile.ZipFile(io.BytesIO(bytes(c.dumpContent())))
    name = packed.namelist()[0]
    text = SIDE.sub('Orientation="%d"' % orientation, packed.read(name).decode("utf-8"), count=1)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as pack:
        pack.writestr(name, text)
    c.restoreContent(bytearray(out.getvalue()))


def _size(curve):
    return curve.length() if isinstance(curve, Part.LineSegment) else getattr(curve, "Radius", 1.0)


def _leaving(curve, which):
    if isinstance(curve, Part.LineSegment):
        out = curve.EndPoint - curve.StartPoint
    elif hasattr(curve, "Radius"):
        out = _point(curve, which) - curve.Center
        out = App.Vector(-out.y, out.x, 0)
    else:
        out = App.Vector(*curve.tangent(curve.FirstParameter if which == 1 else curve.LastParameter)[0])
    return out * (1.0 if which == 1 else -1.0)


def _corner(curves, one, two):
    a, b = _leaving(curves[one[0]], one[1]), _leaving(curves[two[0]], two[1])
    size = a.Length * b.Length
    sine = (a.x * b.y - a.y * b.x) / size if size else 0.0
    if abs(sine) > STRAIGHT:
        return 1 if sine > 0 else -1
    return 2 if a.dot(b) < 0 else -2


def _folds(sketch, curves, outline):
    pieces = []
    for number, curve in enumerate(curves):
        if sketch.getConstruction(number) or isinstance(curve, Part.Point):
            continue
        points = ([curve.StartPoint, curve.EndPoint] if isinstance(curve, Part.LineSegment)
                  else curve.discretize(Number=ROUND))
        for a, b in zip(points, points[1:]):
            pieces.append((min(a.x, b.x), max(a.x, b.x), min(a.y, b.y), max(a.y, b.y), a.x, a.y, b.x, b.y, number))
    pieces.sort()
    out = set()
    for i, (_left, right, low, high, ax, ay, bx, by, one) in enumerate(pieces):
        for left, _right, low2, high2, cx, cy, dx, dy, two in pieces[i + 1:]:
            if left > right:
                break
            if one == two or outline[one] != outline[two] or low2 > high or high2 < low:
                continue
            c = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            d = (bx - ax) * (dy - ay) - (by - ay) * (dx - ax)
            a = (dx - cx) * (ay - cy) - (dy - cy) * (ax - cx)
            b = (dx - cx) * (by - cy) - (dy - cy) * (bx - cx)
            if c * d < 0 and a * b < 0 and min(abs(c), abs(d), abs(a), abs(b)) > TOUCH:
                out.add((min(one, two), max(one, two)))
    return out


class _Judge:
    def __init__(self, sketch, drawn, values):
        drawing = _Drawing(sketch, drawn)
        self.sketch, self.drawn, self.outline = sketch, drawn, drawing.outline
        self.sizes = [_size(curve) for curve in drawn]
        self.corners = {pair: _corner(drawn, *pair) for pair in drawing.corners}
        self.loose = set(loose(sketch, drawn)) - set(values)

    def solve(self):
        if self.sketch.solve() != 0:
            return UNSOLVED
        curves = self.sketch.Geometry
        if any(_size(curve) < SHORT < was for curve, was in zip(curves, self.sizes)):
            return UNSOLVED
        if set(loose(self.sketch, curves)) - self.loose:
            return UNSOLVED
        turned = sum(_corner(curves, *pair) == -was for pair, was in self.corners.items())
        folds = _folds(self.sketch, curves, self.outline)
        if folds:
            folds -= _folds(self.sketch, self.drawn, self.outline)
        return 1, -len(folds), -turned


def help_solve(sketch, values):
    drawn, constraints = sketch.Geometry, sketch.Constraints
    judge = _Judge(sketch, drawn, values)
    found = judge.solve()
    if found == GOOD:
        return True
    best = (drawn, constraints) if found == UNSOLVED else (sketch.Geometry, constraints)
    distances = [constraints[i] for i in values if constraints[i].Type.startswith("Distance")]
    angles = [(constraints[i], before) for i, before in values.items() if constraints[i].Type == "Angle"]
    starts = (itertools.product((_carried, _stretched, _scaled, _shifted), (False, True)) if distances
              else ((_turned, False),) if angles else ())
    for how, back in starts:
        drawing = _Drawing(sketch, drawn)
        if not _started(drawing, how, back, distances):
            continue
        for c, before in angles:
            _turned(drawing, c, before)
        sketch.Geometry = drawing.curves
        turned = _sided(drawing, drawn) if how is _shifted else None
        if turned is not None:
            sketch.Constraints = turned
        good = judge.solve()
        if good > found:
            found, best = good, (sketch.Geometry, turned or constraints)
            _count(how.__name__)
        if good == GOOD:
            return True
        if turned is not None:
            sketch.Constraints = constraints
    sketch.Geometry = best[0]
    if best[1] is not constraints:
        sketch.Constraints = best[1]
    _count("refused" if found == UNSOLVED else "turned over")
    return found != UNSOLVED


def _count(what):
    STATS[what] = STATS.get(what, 0) + 1


def _changed(before, after):
    out = {}
    for i, (a, b) in enumerate(zip(before, after)):
        if (a.Type, a.First, a.FirstPos, a.Second, a.SecondPos, a.Third, a.Driving) \
                != (b.Type, b.First, b.FirstPos, b.Second, b.SecondPos, b.Third, b.Driving):
            return {}
        if b.Driving and b.IsActive and abs(a.Value - b.Value) > SAME:
            out[i] = a.Value
    return out


def _more_to_come(sketch):
    for path, expression in sketch.ExpressionEngine:
        found = re.search(r"Constraints(?:\[(\d+)\]|\.(\w+))", path)
        if found is None:
            continue
        try:
            wanted = sketch.evalExpression(expression)
            now = sketch.getDatum(int(found.group(1)) if found.group(1) else found.group(2))
            if abs(float(getattr(wanted, "Value", wanted)) - now.Value) > SAME:
                return True
        except Exception:
            continue
    return False


def _taken_all_the_same(sketch):
    drawn = sketch.Geometry
    try:
        return sketch.solve() == 0 and bool(loose(sketch))
    finally:
        sketch.Geometry = drawn


def _asked(constraints, curves):
    return (tuple(type(curve).__name__ for curve in curves),
            tuple((c.Type, c.First, c.FirstPos, c.Second, c.SecondPos, c.Third, c.Driving, c.IsActive, round(c.Value, 9))
                  for c in constraints))


def _remember(sketch, constraints):
    curves = sketch.Geometry
    if sketch.DoF != 0 or loose(sketch, curves, constraints):
        return
    mine = _known.setdefault((sketch.Document.Name, sketch.Name), collections.OrderedDict())
    _known.move_to_end((sketch.Document.Name, sketch.Name))
    key = _asked(constraints, curves)
    mine.setdefault(key, (curves, constraints))
    mine.move_to_end(key)
    for store, most in ((mine, KNOWN_DRAWINGS), (_known, KNOWN_SKETCHES)):
        while len(store) > most:
            store.popitem(last=False)


def _as_it_was(sketch):
    drawn, constraints = sketch.Geometry, sketch.Constraints
    found = _known.get((sketch.Document.Name, sketch.Name), {}).get(_asked(constraints, drawn))
    if found is None:
        return False
    sketch.Geometry = found[0]
    sketch.Constraints = found[1]
    if sketch.solve() == 0 and not loose(sketch):
        _count("as it was")
        return True
    sketch.Constraints = constraints
    sketch.Geometry = drawn
    return False


def _put_back(sketch, changed, before):
    wanted = sketch.Constraints
    sketch.Constraints = before
    rows = ["%s %s, it stays %s" % (wanted[i].Name or wanted[i].Type, _written(wanted[i], wanted[i].Value),
                                    _written(wanted[i], value)) for i, value in changed.items()]
    more = " and %d more" % (len(rows) - 3) if len(rows) > 3 else ""
    text = "%s cannot have %s%s" % (sketch.Label, "; ".join(rows[:3]), more)
    App.Console.PrintError("[HD] %s\n" % text)
    if said[0] is not None:
        said[0](text)


def _written(c, value):
    if c.Type == "Angle":
        return "%.4g deg" % math.degrees(value)
    return "%.6g mm" % value


class _Values:
    HD_COPY_SLOTS = {"slotBeforeChangeObject": main_thread.COPY_SKIP, "slotChangedObject": main_thread.COPY_SKIP}

    def slotBeforeChangeObject(self, obj, prop):
        if prop == "Constraints" and not _trying[0] and obj.isDerivedFrom("Sketcher::SketchObject"):
            doc = obj.Document
            _before[0] = None if doc.Restoring or doc.Transacting else (doc.Name, obj.Name, obj.Constraints)

    def slotChangedObject(self, obj, prop):
        if prop != "Constraints" or _trying[0] or _before[0] is None:
            return
        (name, sketch, constraints), _before[0] = _before[0], None
        doc = obj.Document
        if (name, sketch) != (doc.Name, obj.Name) or obj.ConstraintCount != len(constraints):
            return
        earlier, first = _waiting.pop((name, sketch), ({}, constraints))
        changed = {**_changed(constraints, obj.Constraints), **earlier}
        if not changed:
            return
        if doc.Recomputing and _more_to_come(obj):
            _waiting[(name, sketch)] = changed, first
            return
        _trying[0] = True
        try:
            _remember(obj, first)
            if not _as_it_was(obj) and not help_solve(obj, changed) and _taken_all_the_same(obj):
                _put_back(obj, changed, first)
        except Exception as exc:
            log("sketch %s: the new value was not looked at: %s" % (sketch, exc))
        finally:
            _trying[0] = False


_observer = [None]


def install():
    if _observer[0] is None:
        _observer[0] = _Values()
        main_thread.add_app_observer(_observer[0])
