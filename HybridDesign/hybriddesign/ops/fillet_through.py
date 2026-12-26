# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Rounding an edge THROUGH the holes that cross it: the fillet built as if the holes came after it."""
import math
import time

import FreeCAD as App
import Part

TANGENT_DEG = 0.1
BAND_MARGIN = 1.05
BAND_EXTRA = 1e-3
MAX_PHI_DEG = 175.0
MAX_FEATURE_FACES = 30
CARRIER_TOL = 1e-6
INSIDE_TOL = 1e-7
VOLUME_TOL = 1e-4
SLIVER = 1e-6


LAST = {}


class Plan(object):
    def __init__(self):
        self.features = []
        self.probes = []
        self.kinds = []
        self.joined = []
        self.skipped = []

    def __bool__(self):
        return bool(self.features)

    __nonzero__ = __bool__


class _Topo(object):
    def __init__(self, shape):
        self.shape = shape
        self.faces = shape.Faces
        self.edges = shape.Edges
        self._face_at = {}
        for position, face in enumerate(self.faces):
            self._face_at.setdefault(face.hashCode(), []).append(position)
        self._edge_at = {}
        for position, edge in enumerate(self.edges):
            self._edge_at.setdefault(edge.hashCode(), []).append(position)
        self._neighbours = {}
        self._planar = {}

    def face_index(self, face):
        for position in self._face_at.get(face.hashCode(), ()):
            if self.faces[position].isSame(face):
                return position
        return None

    def edge_index(self, edge):
        for position in self._edge_at.get(edge.hashCode(), ()):
            if self.edges[position].isSame(edge):
                return position
        return None

    def faces_of(self, sub):
        out = []
        for face in self.shape.ancestorsOfType(sub, Part.Face):
            position = self.face_index(face)
            if position is not None and position not in out:
                out.append(position)
        return out

    def neighbours(self, position):
        known = self._neighbours.get(position)
        if known is None:
            known = set()
            for edge in self.faces[position].Edges:
                for other in self.faces_of(edge):
                    if other != position:
                        known.add(other)
            self._neighbours[position] = known
        return known

    def planar(self, position):
        known = self._planar.get(position)
        if known is None:
            try:
                known = self.faces[position].Surface.TypeId == "Part::GeomPlane"
            except Exception:
                known = False
            self._planar[position] = known
        return known

    def shared_edges(self, a, b):
        out = []
        for edge in self.faces[a].Edges:
            if b in self.faces_of(edge):
                out.append(edge)
        return out


def _normal(face, point):
    u, v = face.Surface.parameter(point)
    return face.normalAt(u, v)


def _middle(edge):
    return edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)


def _band(face_a, face_b, edge, radius):
    point = _middle(edge)
    try:
        phi = _normal(face_a, point).getAngle(_normal(face_b, point))
    except Exception:
        return None
    if math.degrees(phi) < TANGENT_DEG:
        return None
    phi = min(phi, math.radians(MAX_PHI_DEG))
    return float(radius) * math.tan(phi / 2.0) * BAND_MARGIN + BAND_EXTRA


def _carrier(edge):
    try:
        curve = edge.Curve
        kind = curve.TypeId
    except Exception:
        return None
    if kind == "Part::GeomLine":
        direction = App.Vector(curve.Direction)
        direction.normalize()
        return ("line", App.Vector(curve.Location), direction)
    if kind == "Part::GeomCircle":
        axis = App.Vector(curve.Axis)
        axis.normalize()
        return ("circle", App.Vector(curve.Center), axis, float(curve.Radius))
    return None


def _same_carrier(a, b, tol=CARRIER_TOL):
    if a is None or b is None or a[0] != b[0]:
        return False
    if abs(abs(a[2].dot(b[2])) - 1.0) > 1e-9:
        return False
    if a[0] == "line":
        offset = b[1] - a[1]
        return (offset - a[2] * offset.dot(a[2])).Length <= tol
    return (a[1] - b[1]).Length <= tol and abs(a[3] - b[3]) <= tol


def _same_surface(face, other):
    from hybriddesign.ops.fillet_ghost import _same_surface as same
    return face.isSame(other) or same(face, other)


class _Planner(object):
    def __init__(self, shape, edges):
        self.topo = _Topo(shape)
        self.shape = shape
        self.plan = Plan()
        self.picked = {}
        for index, radius in edges:
            index = int(index)
            if not 1 <= index <= len(self.topo.edges) or index in self.picked:
                continue
            edge = self.topo.edges[index - 1]
            mains = self.topo.faces_of(edge)
            if len(mains) != 2:
                continue
            band = _band(self.topo.faces[mains[0]], self.topo.faces[mains[1]], edge, radius)
            if band is None:
                continue
            self.picked[index] = (edge, float(radius), tuple(mains), band)
        self.main = set()
        for _edge, _radius, mains, _band_width in self.picked.values():
            self.main.update(mains)
        self.ends = []
        self.order = {}

    def siblings(self, index):
        edge = self.topo.edges[index - 1]
        carrier = _carrier(edge)
        mains = self.topo.faces_of(edge)
        if carrier is None or len(mains) != 2:
            return [index]
        surfaces = [self.topo.faces[m] for m in mains]
        found = {index: edge}
        for m in mains:
            for other in self.topo.faces[m].Edges:
                position = self.topo.edge_index(other)
                if position is None or position + 1 in found:
                    continue
                if not _same_carrier(carrier, _carrier(other)):
                    continue
                theirs = self.topo.faces_of(other)
                if len(theirs) != 2:
                    continue
                faces = [self.topo.faces[t] for t in theirs]
                if not ((_same_surface(faces[0], surfaces[0]) and _same_surface(faces[1], surfaces[1]))
                        or (_same_surface(faces[0], surfaces[1]) and _same_surface(faces[1], surfaces[0]))):
                    continue
                found[position + 1] = other
        if len(found) == 1:
            return [index]
        curve = edge.Curve

        def along(item):
            middle = _middle(item[1])
            if carrier[0] == "line":
                return (middle - carrier[1]).dot(carrier[2])
            return curve.parameter(middle)
        return [position for position, _edge in sorted(found.items(), key=along)]

    def _gaps(self):
        gaps, seen = [], set()
        for index in sorted(self.picked):
            if index in seen:
                continue
            order = self.siblings(index)
            seen.update(order)
            for place, k in enumerate(order):
                self.order[k] = (index, place)
            if len(order) < 2:
                continue
            pairs = list(zip(order, order[1:]))
            carrier = _carrier(self.topo.edges[index - 1])
            if carrier is not None and carrier[0] == "circle" and len(order) > 2:
                covered = sum(self.topo.edges[k - 1].Length for k in order) / carrier[3]
                if covered >= math.pi:
                    pairs.append((order[-1], order[0]))
            for a, b in pairs:
                if a not in self.picked or b not in self.picked:
                    continue
                if abs(self.picked[a][1] - self.picked[b][1]) > 1e-9:
                    continue
                va, vb = self._closest(self.topo.edges[a - 1], self.topo.edges[b - 1])
                gaps.append((va, vb, a, b))
        return gaps

    def _joined(self, accepted):
        group = {}

        def find(k):
            while group.setdefault(k, k) != k:
                k = group[k]
            return k
        for a, b in accepted:
            group[find(a)] = find(b)
        runs = {}
        for k in list(group):
            runs.setdefault(find(k), []).append(k)
        out = []
        for members in runs.values():
            if len(members) > 1:
                members.sort(key=lambda k: self.order.get(k, (k, 0)))
                out.append(["Edge%d" % k for k in members])
        out.sort()
        return out

    @staticmethod
    def _closest(a, b):
        best = None
        for va in a.Vertexes:
            for vb in b.Vertexes:
                distance = (va.Point - vb.Point).Length
                if best is None or distance < best[0]:
                    best = (distance, va, vb)
        return best[1], best[2]

    def _grow(self, seeds):
        feature = set(seeds)
        queue = list(seeds)
        while True:
            while queue:
                position = queue.pop()
                for other in self.topo.neighbours(position):
                    if other in feature or other in self.main:
                        continue
                    if not self.topo.planar(other):
                        feature.add(other)
                        queue.append(other)
                if len(feature) > MAX_FEATURE_FACES:
                    return feature
            grew = False
            border = set()
            for position in feature:
                border |= self.topo.neighbours(position)
            for other in border - feature - self.main:
                if not self.topo.planar(other):
                    continue
                around = self.topo.neighbours(other)
                if all(k in feature or k in self.main or not self.topo.planar(k) for k in around):
                    feature.add(other)
                    queue.append(other)
                    grew = True
            if not grew or len(feature) > MAX_FEATURE_FACES:
                return feature

    def _check(self, feature, ends):
        if len(feature) > MAX_FEATURE_FACES:
            return None, "more than %d faces" % MAX_FEATURE_FACES
        for vertex in ends:
            if any(k in feature for k in self.topo.faces_of(vertex)):
                return None, "it reaches an end of the rounded edge"
        probe, tested = None, 0
        for position in feature:
            for main in self.topo.neighbours(position) & self.main:
                for edge in self.topo.shared_edges(position, main):
                    point, void = self._depression(edge, self.topo.faces[position], self.topo.faces[main])
                    if point is None:
                        continue
                    tested += 1
                    if not void:
                        return None, "it stands out of the face (a boss, not a hole)"
                    if probe is None:
                        probe = point
        if not tested:
            return None, "it does not open onto the faces of the edge"
        return probe, ""

    def _depression(self, edge, face, main):
        point = _middle(edge)
        try:
            step = _normal(face, point) - _normal(main, point)
        except Exception:
            return None, False
        if step.Length < 1e-9:
            return None, False
        step.normalize()
        band = max(b for _e, _r, _m, b in self.picked.values())
        probe = point + step * max(1e-4, min(0.01, 0.05 * band))
        try:
            inside = self.shape.isInside(probe, INSIDE_TOL, True)
        except Exception:
            return None, False
        return probe, not inside

    def _add(self, feature, probe, kind):
        for position, existing in enumerate(self.plan.features):
            if set(existing) & feature:
                self.plan.features[position] = sorted(set(existing) | feature)
                return
        self.plan.features.append(sorted(feature))
        self.plan.probes.append(probe)
        self.plan.kinds.append(kind)

    def run(self):
        if not self.picked:
            return self.plan
        gaps = self._gaps()
        gap_vertices = []
        for va, vb, _a, _b in gaps:
            gap_vertices += [va, vb]
        ends = []
        for edge, _radius, _mains, _band_width in self.picked.values():
            for vertex in edge.Vertexes:
                if not any(vertex.isSame(g) for g in gap_vertices) and not any(vertex.isSame(e) for e in ends):
                    ends.append(vertex)
        accepted = []
        for va, vb, a, b in gaps:
            seeds = set(self.topo.faces_of(va)) | set(self.topo.faces_of(vb))
            seeds -= self.main
            why = "nothing but the faces of the edge meets there"
            probe = None
            if seeds:
                feature = self._grow(seeds)
                probe, why = self._check(feature, ends)
            if probe is None:
                self.plan.skipped.append("the gap between Edge%d and Edge%d: %s" % (a, b, why))
                ends += [va, vb]
                continue
            self._add(feature, probe, "gap")
            accepted.append((a, b))
        self.plan.joined = self._joined(accepted)
        self.ends = ends
        self._band_features(ends)
        return self.plan

    def _band_features(self, ends):
        done = set()
        for main in sorted(self.main):
            face = self.topo.faces[main]
            mine = [(edge, band) for edge, _r, mains, band in self.picked.values() if main in mains]
            if not mine:
                continue
            try:
                outer = face.OuterWire
                wires = face.Wires
            except Exception:
                continue
            for wire in wires:
                if wire.isSame(outer):
                    continue
                if any(edge.isSame(own) for own in wire.Edges for edge, _band_width in mine):
                    continue
                near = False
                for edge, band in mine:
                    box = App.BoundBox(wire.BoundBox)
                    box.enlarge(band)
                    if not box.intersect(edge.BoundBox):
                        continue
                    try:
                        if wire.distToShape(edge)[0] < band:
                            near = True
                            break
                    except Exception:
                        continue
                if not near:
                    continue
                seeds = set()
                for edge in wire.Edges:
                    seeds |= set(self.topo.faces_of(edge))
                seeds -= self.main
                if not seeds or seeds <= done:
                    continue
                feature = self._grow(seeds)
                probe, why = self._check(feature, ends)
                if probe is None:
                    self.plan.skipped.append("an opening of Face%d: %s" % (main + 1, why))
                    continue
                done |= feature
                self._add(feature, probe, "band")


def plan(shape, edges):
    return _Planner(shape, edges).run()


_SIBLINGS = {}


def siblings(shape, name):
    try:
        index = int(str(name).replace("Edge", ""))
    except ValueError:
        return [name]

    planner = _SIBLINGS.get("planner")
    if planner is None or _SIBLINGS.get("shape") is not shape:
        planner = _Planner(shape, [])
        _SIBLINGS.update(shape=shape, planner=planner)
    if not 1 <= index <= len(planner.topo.edges):
        return [name]
    return ["Edge%d" % k for k in planner.siblings(index)]


def describe(the_plan, built=True):
    if not the_plan:
        return ""
    count = len(the_plan.features)
    text = "%s through %d hole%s" % ("rounded" if built else "would round", count, "" if count == 1 else "s")
    for names in the_plan.joined:
        text += "; %s + %d segment%s joined into one edge" % (names[0], len(names) - 1, "" if len(names) == 2 else "s")
    if the_plan.skipped:
        text += "; left as %s: %s" % ("they are" if len(the_plan.skipped) > 1 else "it is", the_plan.skipped[0])
        if len(the_plan.skipped) > 1:
            text += " and %d more" % (len(the_plan.skipped) - 1)
    return text


def _plain_copy(shape):
    from hybriddesign.ops.scratch import mapless
    plain = mapless(shape, copy_geometry=False)
    if plain is not None:
        return plain
    copy = Part.Shape()
    copy.importBrepFromString(shape.exportBrepToString())
    return copy


def _box(faces, positions):
    box = App.BoundBox()
    for position in positions:
        try:
            box.add(faces[position].optimalBoundingBox(False, False))
        except Exception:
            box.add(faces[position].BoundBox)
    box.enlarge(max(1.0, 0.1 * box.DiagonalLength))
    return box


def _merge_boxes(boxes):
    boxes = [App.BoundBox(b) for b in boxes]
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                if boxes[i].intersect(boxes[j]):
                    boxes[i].add(boxes[j])
                    del boxes[j]
                    merged = True
                    break
            if merged:
                break
    return boxes


def _solids(shape):
    return [solid for solid in shape.Solids if solid.Volume > SLIVER]


def _holes(original, defeatured, faces, features):
    expected = defeatured.Volume - original.Volume
    pieces = []
    for box in _merge_boxes([_box(faces, feature) for feature in features]):
        cutter = Part.makeBox(box.XLength, box.YLength, box.ZLength, App.Vector(box.XMin, box.YMin, box.ZMin))
        pieces += _solids(defeatured.common(cutter).cut(original.common(cutter)))
    area = sum(piece.Area for piece in pieces) or 1.0
    if abs(sum(piece.Volume for piece in pieces) - expected) <= VOLUME_TOL * area:
        return pieces, "box"

    pieces = _solids(defeatured.cut(original))
    area = sum(piece.Area for piece in pieces) or 1.0
    if abs(sum(piece.Volume for piece in pieces) - expected) <= VOLUME_TOL * area:
        return pieces, "full"
    return None, "the removed holes do not add up to the material the defeaturing added"


def _onto(original, defeatured, edges):
    from hybriddesign.ops import fillet
    mapped = fillet._match_each(original, defeatured, ["Edge%d" % int(i) for i, _r in edges])
    radius_of = dict((int(i), float(r)) for i, r in edges)
    work, where = [], {}
    for name, label in mapped:
        if label is None:
            return "%s has no twin on the part without its holes" % name
        index, radius = int(label[4:]), radius_of[int(name[4:])]
        if index in where:
            if abs(where[index] - radius) > 1e-9:
                return "the segments joined into %s have different radii" % label
            continue
        where[index] = radius
        work.append((index, radius))
    return work


def _split_runs(original, defeatured, the_plan):
    from hybriddesign.ops import fillet
    for names in the_plan.joined:
        if len(set(label for _name, label in fillet._match_each(original, defeatured, names))) > 1:
            return True
    return False


def _fail(why, started):
    LAST.update(state="fallback", why=why, seconds=time.perf_counter() - started)
    App.Console.PrintLog("[HD] fillet through holes not used: %s\n" % why)
    return None


def build(shape, edges, plain, the_plan=None):
    LAST.clear()
    started = time.perf_counter()
    timings = {}
    original = _plain_copy(shape)
    the_plan = the_plan if the_plan is not None else plan(original, edges)
    timings["plan_s"] = time.perf_counter() - started
    LAST.update(state="none", holes=len(the_plan.features), joined=[list(j) for j in the_plan.joined],
                skipped=list(the_plan.skipped), note=describe(the_plan), timings=timings)
    if not the_plan:
        return None
    faces = original.Faces
    step = time.perf_counter()
    try:
        defeatured = original.defeaturing([faces[k] for feature in the_plan.features for k in feature])
    except Exception as exc:
        return _fail("the kernel could not remove the holes (%s)" % (str(exc).strip() or type(exc).__name__), started)
    timings["defeature_s"] = time.perf_counter() - step
    if defeatured.isNull() or len(defeatured.Solids) != len(original.Solids) or not defeatured.isValid():
        return _fail("removing the holes did not give a valid solid", started)
    filled = [k for k, probe in enumerate(the_plan.probes) if defeatured.isInside(probe, INSIDE_TOL, True)]
    if not filled:
        return _fail("the kernel could not close any of the %d holes" % len(the_plan.features), started)
    work = _onto(original, defeatured, edges)
    if isinstance(work, str):
        return _fail(work, started)
    if _split_runs(original, defeatured, the_plan):
        defeatured = defeatured.removeSplitter()
        LAST["unified"] = True
        work = _onto(original, defeatured, edges)
        if isinstance(work, str):
            return _fail(work, started)
    step = time.perf_counter()
    filleted, why = plain(defeatured, work)
    timings["fillet_s"] = time.perf_counter() - step
    if filleted is None:
        return _fail("the fillet does not build on the part without its holes (%s)" % (why or "refused"), started)
    step = time.perf_counter()
    holes, method = _holes(original, defeatured, faces, [the_plan.features[k] for k in filled])
    timings["holes_s"] = time.perf_counter() - step
    if holes is None:
        return _fail(method, started)
    step = time.perf_counter()
    try:
        result = filleted.cut(holes) if holes else filleted
    except Exception as exc:
        return _fail("cutting the holes through the fillet failed (%s)" % exc, started)
    timings["cut_s"] = time.perf_counter() - step
    if result.isNull() or len(result.Solids) != len(original.Solids) or not result.isValid():
        return _fail("cutting the holes through the fillet did not give a valid solid", started)
    hole_volume = sum(h.Volume for h in holes)
    tolerance = VOLUME_TOL * (filleted.Area + sum(h.Area for h in holes))
    if not (filleted.Volume - hole_volume - tolerance <= result.Volume <= filleted.Volume + tolerance):
        return _fail("the cut removed more than the holes", started)
    if len(filled) < len(the_plan.features):
        LAST["skipped"].append("%d hole%s the kernel could not close" % (
            len(the_plan.features) - len(filled), "" if len(the_plan.features) - len(filled) == 1 else "s"))
    LAST.update(state="through", holes=len(filled), method=method, seconds=time.perf_counter() - started)
    kept = Plan()
    kept.features = [the_plan.features[k] for k in filled]
    kept.joined, kept.skipped = the_plan.joined, list(LAST["skipped"])
    LAST["note"] = describe(kept)
    return result


def outcome():
    out = {}
    for key, value in LAST.items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            out[key] = value
        elif isinstance(value, dict):
            out[key] = dict((k, float(v)) for k, v in value.items())
        else:
            out[key] = [list(v) if isinstance(v, (list, tuple)) else v for v in value]
    return out
