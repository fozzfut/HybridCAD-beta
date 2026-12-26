# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Of all that lies round the pointer the nearest element of the model is taken: a corner, an edge, else the face under it."""
import FreeCAD as App

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "NearestPick"
CORNER_PX = 6.0
EDGE_PX = 8.0
TIE_PX = 0.5
SKETCH_PX = 2.0
STEEP = 4.0
ALONG = 8.0
MAX_RAYS = 12
MAX_HITS = 400
MIN_TOL = 1e-3
CLOSE = 0.2
RANK = {"fill": 1, "face": 1, "line": 2, "point": 3}
EVERYTHING = frozenset(RANK)
SORTS = {"SoFaceDetail": "face", "SoLineDetail": "line", "SoPointDetail": "point"}
SHAPES = {"SoBrepFaceSet": "face", "SoBrepEdgeSet": "line", "SoBrepPointSet": "point"}
THROUGH = set()


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


class Tails(object):
    def __init__(self):
        self.known = []

    def of(self, pp):
        path = pp.getPath()
        for i, (other, tail) in enumerate(self.known):
            if path == other:
                if i:
                    self.known.insert(0, self.known.pop(i))
                return tail
        tail = path.getTail()
        self.known.insert(0, (path, tail))
        return tail


class Hit(object):
    __slots__ = ("index", "sort", "_kind", "_prove", "point", "normal", "off", "depth", "across")

    def __init__(self, index, kind, point=None, normal=None, off=0.0, depth=0.0, across=None, prove=None):
        self.index, self.sort, self.point, self.normal = index, "face" if kind == "fill" else kind, point, normal
        self._kind, self._prove = kind, prove
        self.off, self.depth, self.across = off, depth, across

    @property
    def kind(self):
        if self._prove is not None:
            self._kind, self._prove = self._prove(self.index), None
        return self._kind


def _nearest(group, reach, seen):
    found = None
    for hit in sorted(group, key=lambda h: h.off):
        if hit.off > reach:
            break
        if (found is None or hit.depth < found.depth) and hit.kind == hit.sort and seen(hit):
            if found is None:
                reach = min(reach, hit.off + TIE_PX)
            found = hit
    return found


def _in_the_middle(hit, group, radius, seen):
    if hit.off <= 1.0:
        return False
    beyond = [h for h in group if h.across.dot(hit.across) < -0.5 * h.across.Length * hit.across.Length]
    return _nearest(beyond, min(radius, 2.0 * hit.off), seen) is not None


def _of_another(corner, edge):
    return (edge is not None and corner.off > edge.off + 1.0
            and abs(corner.depth - edge.depth) > ALONG * (corner.across - edge.across).Length + MIN_TOL)


def _further(edge, lines, radius, seen, edge_of):
    known, out = {edge_of(edge)}, []
    for hit in sorted(lines, key=lambda h: h.off):
        if hit.off <= radius and edge_of(hit) not in known and hit.kind == hit.sort:
            known.add(edge_of(hit))
            if seen(hit):
                out.append(hit)
    return out


def choose(hits, radius, seen, taken=EVERYTHING, edge_of=None):
    face = next((h for h in hits if h.sort == "face" and h.kind == "face"), None)
    if "fill" in taken:
        fill = next((h for h in hits if h.sort == "face" and h.kind == "fill"), None)
        if fill is not None and (face is None or fill.index < face.index or _close(fill, face)):
            face = fill
    points, lines = ([h for h in hits if h.sort == sort and sort in taken] for sort in ("point", "line"))
    corner, edge = _nearest(points, radius, seen), _nearest(lines, radius, seen)
    on_a_face = face is not None and face.kind in taken
    meant = face
    if edge is not None and (not on_a_face
                             or edge.off <= EDGE_PX and not _in_the_middle(edge, lines, radius, seen)):
        meant = edge
    if corner is not None and (not on_a_face and edge is None
                               or corner.off <= CORNER_PX and not _of_another(corner, edge)
                               and not _in_the_middle(corner, points, radius, seen)):
        meant = corner
    if meant is None:
        return [], []
    others = _further(edge, lines, radius, seen, edge_of) if edge is not None and edge_of is not None else []
    instead = [h for h in hits
               if h.sort in RANK and RANK[h.sort] > RANK[meant.kind] and _close(h, meant) and h.kind in taken]

    first = [meant] + [h for h in (corner, edge, *others, face)
                       if h is not None and h is not meant and h not in instead]
    return first, instead


def _close(a, b):
    d = a.point - b.point
    return d.dot(d) <= CLOSE


class _Cover(object):
    def __init__(self, face, path, region, origin, direction, pixel_at, perspective, through):
        self.face, self.path, self.region, self.through = face, path, region, through
        self.origin, self.direction, self.pixel_at, self.perspective = origin, direction, pixel_at, perspective
        self.answers = {}
        self.rays = 0

    def seen(self, hit):
        if hit.index not in self.answers:
            self.answers[hit.index] = self._is_seen(hit)
        return self.answers[hit.index]

    def _is_seen(self, hit):
        if self.face is None or hit.index in self.through:
            return True
        tolerance = max(MIN_TOL, self.pixel_at(hit.point))
        normal = self.face.normal
        if normal is not None:
            below = -normal.dot(hit.point - self.face.point)
            if below <= 0.5 * tolerance:
                return True
            if below > STEEP * hit.across.Length * max(-normal.dot(self.direction), 1e-6):
                return False
        if self.rays >= MAX_RAYS:
            return False
        self.rays += 1
        from pivy import coin
        start = self.origin if self.perspective else hit.point - self.direction * hit.depth
        way = hit.point - start
        far = way.Length
        way.normalize()
        ray = coin.SoRayPickAction(self.region)
        ray.setRay(coin.SbVec3f(*start), coin.SbVec3f(*way))
        ray.apply(self.path)
        found = ray.getPickedPoint()
        return found is None or (App.Vector(*found.getPoint().getValue()) - start).dot(way) >= far - tolerance


def _sort(pp):
    detail = pp.getDetail()
    return SORTS.get(detail.getTypeId().getName().getString()) if detail is not None else None


def _to_the_front(points, index):
    from pivy import coin
    hit = points[index]
    if index:
        coin.SbPList.remove(points, index)
        coin.SbPList.insert(points, hit, 0)
    return True


def _read(points, count, prove, origin, direction, pixel_at):
    hits = []
    for i in range(count):
        pp = points[i]
        sort = _sort(pp)
        if sort is None:
            hits.append(Hit(i, "other"))
            continue
        point = App.Vector(*pp.getPoint().getValue())
        depth = (point - origin).dot(direction)
        across = point - (origin + direction * depth)
        normal = None
        if sort == "face":
            normal = App.Vector(*pp.getNormal().getValue())
            if normal.dot(direction) > 0.0:
                normal = normal * -1.0
        hits.append(Hit(i, sort, point, normal, across.Length / max(pixel_at(point), 1e-12), depth, across, prove))
    return hits


def _a_dialog_of_freecad():
    import FreeCADGui as Gui
    if not Gui.Control.activeDialog():
        return False
    from hybriddesign.gui.panels import base
    return base.active_panel() is None


def arrange(view, action, geometry, sketch_kind, sketch_px=None):
    from pivy import coin
    from hybriddesign.gui import pick_gate
    points = action.getPickedPointList()
    pick_gate.without_marks(points)
    count = min(points.getLength(), MAX_HITS)
    of_parts, of_sketches, straight = pick_gate.taken()
    taken = of_parts | (of_sketches & {"fill"})
    if not count or not taken:
        return False

    tails, through = Tails(), set()
    for index in range(count if THROUGH else 0):
        if int(tails.of(points[index]).this) not in THROUGH:
            break
        if _sort(points[index]) != "line":
            return _to_the_front(points, index)
        through.add(index)

    def kind_of(index):
        if index in through:
            return "line"
        tail = tails.of(points[index])
        shape = SHAPES.get(tail.getTypeId().getName().getString(), "other")
        return shape if shape == "other" else sketch_kind(tail) or shape
    if kind_of(0) == "other" and sketch_kind(tails.of(points[0])) is None:
        return False
    origin, direction, pixel_at = geometry
    hits = _read(points, count, kind_of, origin, direction, pixel_at)
    if not any(h.sort in ("line", "point") for h in hits):
        return False
    face = next((h for h in hits if h.sort == "face" and h.kind == "face"), None)
    path = points[face.index].getPath() if face is not None else None
    perspective = view.getCameraType() == "Perspective"
    cover = _Cover(face, path, action.getViewportRegion(), origin, direction, pixel_at, perspective, through)

    def edge_of(hit):
        point = points[hit.index]
        return int(tails.of(point).this), coin.cast(point.getDetail(), "SoLineDetail").getLineIndex()
    first, instead = choose(hits, float(action.getPickRadius()), cover.seen, taken, edge_of if straight else None)
    if sketch_px is not None and (not first or first[0].kind in ("face", "fill")
                                  or first[0].off + SKETCH_PX > sketch_px):
        return False
    if instead and _a_dialog_of_freecad():
        instead = []
    if not first or [h.index for h in first] == list(range(len(first))) and not instead:
        return sketch_px is not None
    kept = {h.index: points[h.index] for h in first + instead}
    moved = sorted(kept, reverse=True)
    for index in moved:
        coin.SbPList.remove(points, index)
    for hit in reversed(first):
        coin.SbPList.insert(points, kept[hit.index], 0)
    for hit in instead:
        coin.SbPList.append(points, kept[hit.index])
    if instead:
        points.truncate(points.getLength() - len(instead))
    return True
