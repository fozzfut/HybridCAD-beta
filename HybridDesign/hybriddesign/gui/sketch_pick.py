# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A sketch lies ON its face: under the cursor, within the pick radius, its curves and points win over the face."""
import time

import FreeCAD as App

from hybriddesign import main_thread
from hybriddesign.gui import nearest_pick, pick_gate, sketch_dimension, viewhook

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "SketchPickFirst"
NODE_NAME = "HDSketchPickFirst"
STYLE_NAME = "HDSketchPickStyle"
SKETCH_TYPE = "Sketcher::SketchObject"

RANK_POINT, RANK_CURVE = 3, 2
RANK_FILL = 0
FILL_TYPE = "SoSketchFaces"
GROUPS = {"Edge": ("SoBrepEdgeSet", RANK_CURVE), "PointsRoot": ("SoBrepPointSet", RANK_POINT)}
MAX_SCAN = 64
MIN_TOL = 1e-3
NARROW_GAP_PX = 0.5
PRESELECT_OFF, SELECT_ON = 2, 1
TRACE_PREF = "SketchPickTrace"
TRACE_LIMIT = 400
SCAN_ATTEMPTS = 20


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


class Hit(object):
    __slots__ = ("index", "rank", "key", "point", "normal", "on_top", "part", "kind", "external", "fill", "inside",
                 "sketch")

    def __init__(self, index, rank, key, point, normal=None, on_top=False, part=None, kind=None, external=False,
                 fill=False, inside=True, sketch=None):
        self.index, self.rank, self.key, self.point, self.normal, self.on_top = index, rank, key, point, normal, on_top
        self.part = part
        self.kind = kind if kind is not None else ("line" if rank == RANK_CURVE else "point" if rank == RANK_POINT
                                                  else "face" if normal is not None else "other")
        self.external = bool(external)
        self.fill = bool(fill)
        self.inside = bool(inside)
        self.sketch = sketch if sketch is not None else key

    def element(self):
        return (self.key, self.part) if self.part is not None else (self.key, "hit", self.index)

    def __repr__(self):
        return "Hit(%d, rank %d, part %s%s, %s)" % (self.index, self.rank, self.part,
                                                     ", external" if self.external else "",
                                                     tuple(round(c, 4) for c in self.point))


class Choice(object):
    __slots__ = ("hit", "px", "narrow", "first", "demote")

    def __init__(self, hit, px, narrow, first=None, demote=()):
        self.hit, self.px, self.narrow = hit, px, narrow
        self.demote = tuple(demote)
        if hit is None:
            self.first = False
        else:
            self.first = (hit.index == 0) if first is None else bool(first)

    def __repr__(self):
        if self.hit is None:
            return "Choice(demote %d node(s))" % len(self.demote)
        return "Choice(%r, %.2f px, narrow %s, first %s)" % (self.hit, self.px, self.narrow, self.first)


def choose(hits, origin, direction, pixel_at, radius_px, min_tol=MIN_TOL, explain=None, reach=None):
    note = explain.append if explain is not None else (lambda _item: None)
    front = None
    for hit in hits:
        if not hit.rank and not hit.external and (hit.on_top or hit.kind not in ("line", "point")):
            front = hit
            break
    if front is not None and front.on_top:
        note((front.index, "a dragger in front: left alone"))
        return None

    def depth(p):
        return (p - origin).dot(direction)

    best = None
    for hit in hits:
        if not hit.rank:
            continue
        if front is not None and front.index < hit.index:
            pixel = pixel_at(front.point)
            if front.normal is not None:
                normal = front.normal if front.normal.dot(direction) <= 0.0 else front.normal * -1.0
                behind = normal.dot(hit.point - front.point)
                if behind < -max(min_tol, 0.5 * pixel):
                    note((hit.index, "hidden: %.4g mm behind the face of hit %d" % (-behind, front.index)))
                    continue
            elif depth(hit.point) - depth(front.point) > max(min_tol, radius_px * pixel):
                note((hit.index, "hidden: %.4g mm deeper than hit %d" % (depth(hit.point) - depth(front.point),
                                                                         front.index)))
                continue
        t = depth(hit.point)
        off = (hit.point - (origin + direction * t)).Length / max(pixel_at(hit.point), 1e-12)
        note((hit.index, "visible, rank %d, %.2f px" % (hit.rank, off)))
        order = (not (hit.rank == RANK_POINT and off <= nearest_pick.CORNER_PX), round(off, 3), -hit.rank, t, hit.index)
        if best is None or order < best[0]:
            best = (order, hit, off)
    if best is None:
        demote = []
        model = next((h for h in hits if h.key is None and not h.fill and h.kind in ("line", "point")), None)
        if model is not None:
            for h in hits:
                if h.external and h.index < model.index and h.sketch not in demote \
                        and (reach is None or h.index in reach):
                    demote.append(h.sketch)
                    note((h.index, "a face edge of the sketch before the model's %s #%d: the sketch steps back"
                          % (model.kind, model.index)))
        for h in hits:
            if h.fill and not h.inside and h.sketch not in demote and (reach is None or h.index in reach):
                demote.append(h.sketch)
                note((h.index, "the sketch's fill outside what was drawn: the sketch steps back"))
        return Choice(None, 0.0, None, demote=demote) if demote else None
    _order, hit, off = best
    head = hits[0] if hits else None
    first = head is not None and head.rank and head.element() == hit.element()

    def pixels(other):
        t = depth(other.point)
        return (other.point - (origin + direction * t)).Length / max(pixel_at(other.point), 1e-12)

    narrow = None
    others = [pixels(o) for o in hits if o.key is not None and o.key == hit.key and o.element() != hit.element()]
    if others and not first:
        wanted = min(others) - NARROW_GAP_PX
        if off < wanted < radius_px:
            narrow = wanted
    return Choice(hit, off, narrow, first)


def _addr(node):
    try:
        return int(node.this)
    except Exception:
        return id(node)


class Entry(object):
    __slots__ = ("doc", "name", "rank", "group", "shape", "style", "held")

    def __init__(self, doc, name, rank, group, shape, style):
        self.doc, self.name, self.rank, self.group, self.shape, self.style = doc, name, rank, group, shape, style
        self.held = []
        for node in (group, shape, style):
            try:
                node.ref()
                self.held.append(node)
            except Exception:
                pass

    def release(self):
        held, self.held = self.held, []
        for node in reversed(held):
            try:
                node.unref()
            except Exception:
                pass


def _new_style():
    from pivy import coin
    style = coin.SoPickStyle()
    style.setName(STYLE_NAME)
    style.style.setValue(coin.SoPickStyle.SHAPE_ON_TOP)
    style.style.setIgnored(True)
    style.style.enableNotify(False)
    return style


def _walk(node, out, depth=0):
    if depth > 12:
        return out
    try:
        from pivy import coin
        name = node.getName().getString()
        if not node.isOfType(coin.SoGroup.getClassTypeId()):
            return out
        node = coin.cast(node, "SoGroup")
        count = node.getNumChildren()
    except Exception:
        return out
    try:
        type_name = node.getTypeId().getName().getString()
    except Exception:
        type_name = ""
    if type_name == FILL_TYPE:
        for i in range(count):
            child = node.getChild(i)
            try:
                if child.getTypeId().getName().getString().endswith("FaceSet"):
                    out.append((node, child, RANK_FILL))
                    return out
            except Exception:
                continue
        return out
    wanted = GROUPS.get(name)
    if wanted is not None:
        for i in range(count):
            child = node.getChild(i)
            try:
                if child.getTypeId().getName().getString() == wanted[0]:
                    out.append((node, child, wanted[1]))
                    return out
            except Exception:
                continue
    for i in range(count):
        try:
            _walk(node.getChild(i), out, depth + 1)
        except Exception:
            continue
    return out


def _complete(ranks):
    return {RANK_CURVE, RANK_POINT} <= set(ranks)


def _ensure_style(group):
    try:
        if group.getNumChildren() and group.getChild(0).getName().getString() == STYLE_NAME:
            return group.getChild(0)
    except Exception:
        pass
    style = _new_style()
    group.insertChild(style, 0)
    return style


class Registry(object):
    def __init__(self):
        self.by_shape = {}
        self.by_root = {}
        self.sketches = {}
        self.attempts = {}
        self.dirty = True
        self.missing = False
        self.looked = set()
        self.scans = []
        self._visible = None

    def lookup(self, address):
        return self.by_shape.get(address)

    def entries_of(self, doc, name):
        kept = self.sketches.get((doc, name))
        return list(kept[1]) if kept else []

    def lookup_root(self, address, rank):
        found = self.by_root.get(address)
        return found.get(rank) if found else None

    def empty(self):
        return not self.by_shape

    def any_visible(self):
        from hybriddesign.gui import model_revision
        stamp = (model_revision.value(), len(self.sketches))
        if self._visible is not None and self._visible[0] == stamp:
            return self._visible[1]
        shown = False
        for doc_name, name in list(self.sketches):
            try:
                obj = App.getDocument(doc_name).getObject(name)
                if obj is not None and bool(getattr(obj, "Visibility", True)):
                    shown = True
                    break
            except Exception:
                shown = True
                break
        self._visible = (stamp, shown)
        return shown

    def refresh(self, budget_ms=None):
        self.dirty = False
        if budget_ms is None or not self.looked:
            self.missing = False
        seen, began = set(), None
        for doc_name in list(App.listDocuments()):
            try:
                doc = App.getDocument(doc_name)
                found = doc.findObjects(SKETCH_TYPE)
            except Exception:
                continue
            for obj in found:
                key = (doc_name, obj.Name)
                seen.add(key)
                try:
                    vobj = obj.ViewObject
                    root = vobj.RootNode if vobj is not None else None
                except Exception:
                    root = None
                if root is None:
                    tries = self.attempts.get(key + (None,), 0)
                    if tries < SCAN_ATTEMPTS:
                        self.attempts[key + (None,)] = tries + 1
                        self.missing = True
                    continue
                address = _addr(root)
                kept = self.sketches.get(key)
                if kept is not None and kept[0] == address and _complete(e.rank for e in kept[1]):
                    continue
                if budget_ms is not None:
                    if (key, address) in self.looked:
                        continue
                    began = began or time.perf_counter()
                    if (time.perf_counter() - began) * 1000.0 > budget_ms:
                        self.dirty = True
                        return len(self.by_shape)
                    self.looked.add((key, address))
                if kept is not None:
                    self._drop(key)
                tries = self.attempts.get(key + (address,), 0)
                if tries >= SCAN_ATTEMPTS:
                    continue
                entries = []
                groups = set()
                for group, shape, rank in _walk(root, []):
                    if _addr(group) in groups:
                        continue
                    groups.add(_addr(group))
                    try:
                        entries.append(Entry(doc_name, obj.Name, rank, group, shape, _ensure_style(group)))
                    except Exception as exc:
                        App.Console.PrintLog("[HD] sketch pick: %s.%s not prepared (%s)\n" % (doc_name, obj.Name, exc))
                ranks = sorted(e.rank for e in entries)
                self.scans.append((doc_name, obj.Name, ranks))
                del self.scans[:-50]
                if not _complete(ranks):
                    try:
                        editing = bool(vobj.isEditing())
                    except Exception:
                        editing = False
                    if not editing:
                        self.attempts[key + (address,)] = tries + 1
                    self.missing = True
                    trace("sketch %s.%s: line / point sets found %s - looked at again later (%d)",
                          doc_name, obj.Name, ranks, tries + 1)
                    if not entries:
                        continue
                self.sketches[key] = (address, entries)
                for entry in entries:
                    self.by_shape[_addr(entry.shape)] = entry
                    self.by_root.setdefault(address, {})[entry.rank] = entry
                trace("sketch %s.%s registered: root %#x, ranks %s", doc_name, obj.Name, address, ranks)
        self.looked.clear()
        for key in [k for k in self.sketches if k not in seen]:
            self._drop(key)
        trace("refresh: sketches %s; registered %s; missing %s", sorted("%s.%s" % k for k in seen),
              sorted("%s.%s" % k for k in self.sketches), self.missing)
        return len(self.by_shape)

    def _drop(self, key, remove_style=False):
        address, entries = self.sketches.pop(key, (None, []))
        self.by_root.pop(address, None)
        if entries:
            gone = set(_addr(e.style) for e in entries)
            _flipped[:] = [style for style in _flipped if _addr(style) not in gone]
        for entry in entries:
            self.by_shape.pop(_addr(entry.shape), None)
            if remove_style:
                _remove_style(entry)
            entry.release()
        _external_cache.pop(key, None)
        _own_cache.pop(key, None)

    def forget_document(self, doc_name):
        for key in [k for k in self.sketches if k[0] == doc_name]:
            self._drop(key)
        for key in [k for k in self.attempts if k[0] == doc_name]:
            self.attempts.pop(key, None)

    def forget_sketch(self, doc_name, name):
        self._drop((doc_name, name))

    def clear(self):
        for key in list(self.sketches):
            self._drop(key, remove_style=True)
        self.by_shape = {}
        self.by_root = {}
        self.attempts = {}
        self.looked.clear()
        self.dirty = True


def _remove_style(entry):
    try:
        index = entry.group.findChild(entry.style)
        if index >= 0:
            entry.group.removeChild(index)
    except Exception:
        pass


_registry = Registry()


def registry():
    return _registry


def _under_dragger(path):
    from pivy import coin
    kind = coin.SoDragger.getClassTypeId()
    try:
        for i in range(path.getLength()):
            if path.getNode(i).isOfType(kind):
                return True
    except Exception:
        return False
    return False


def _detail_kind(detail):
    from pivy import coin
    try:
        if detail is None:
            return "other"
        if detail.isOfType(coin.SoFaceDetail.getClassTypeId()):
            return "face"
        if detail.isOfType(coin.SoLineDetail.getClassTypeId()):
            return "line"
        if detail.isOfType(coin.SoPointDetail.getClassTypeId()):
            return "point"
    except Exception:
        pass
    return "other"


_NO_EXTERNALS = (frozenset(), frozenset())
_external_cache = {}


def _external_parts(entry):
    try:
        from hybriddesign.ops import regions
        flags_of = getattr(regions, "face_edge_flags", None)
        if flags_of is None:
            return _NO_EXTERNALS
        key = (entry.doc, entry.name)
        hit = _external_cache.get(key)
        if hit is not None:
            return hit
        obj = App.getDocument(entry.doc).getObject(entry.name)
        if obj is None:
            return _NO_EXTERNALS
        found = _compute_external(obj, flags_of)
        if len(_external_cache) > 256:
            _external_cache.clear()
        _external_cache[key] = found
        return found
    except Exception as exc:
        _log_once("face edges not read", exc)
        return _NO_EXTERNALS


def _compute_external(obj, flags_of):
    shape = obj.Shape
    if shape is None or shape.isNull():
        return _NO_EXTERNALS
    count = len(shape.Edges)
    if not count:
        return _NO_EXTERNALS
    back = shape.Placement.inverse()
    named, local = [], []
    for k in range(count):
        edge = shape.getElement("Edge%d" % (k + 1))
        named.append(edge)
        copy = edge.copy()
        copy.Placement = back.multiply(copy.Placement)
        local.append(copy)
    flags = flags_of(obj, local)
    parts = frozenset(k for k, face in enumerate(flags) if face)
    if not parts:
        trace("face edges of %s.%s: none among %d edge(s)", obj.Document.Name, obj.Name, count)
        return _NO_EXTERNALS

    def key(point):
        return (round(point.x, 6), round(point.y, 6), round(point.z, 6))

    drawn, face = set(), set()
    for k, edge in enumerate(named):
        target = face if k in parts else drawn
        for vertex in edge.Vertexes:
            target.add(key(vertex.Point))
    ends = set()
    for i in range(len(shape.Vertexes)):
        point = shape.getElement("Vertex%d" % (i + 1)).Point
        if key(point) in face and key(point) not in drawn:
            ends.add(i)
    if tracing():
        trace("face edges of %s.%s: Edge%s of %d (%s); face ends Vertex%s", obj.Document.Name, obj.Name,
              sorted(k + 1 for k in parts), count,
              ", ".join("Edge%d %s %.3f" % (k + 1, type(e.Curve).__name__, e.Length) for k, e in enumerate(named)),
              sorted(i + 1 for i in ends))
    return parts, frozenset(ends)


def _is_external(entry, pp, kind):
    part = _part_of(pp.getDetail(), kind)
    if part is None:
        return False
    edges, ends = _external_parts(entry)
    return (part in edges) if kind == "line" else ((part - _start_index(entry)) in ends)


_own_cache = {}


def _inside_drawn(entry, pp):
    edges, _ends = _external_parts(entry)
    if not edges:
        return True
    try:
        from hybriddesign import kernel_gate
        from hybriddesign.ops import regions
        key = (entry.doc, entry.name)
        own = _own_cache.get(key)
        if own is None:
            if not hasattr(regions, "own_regions") or kernel_gate.busy():
                return True
            own = list(regions.own_regions(App.getDocument(entry.doc).getObject(entry.name)))
            if len(_own_cache) > 256:
                _own_cache.clear()
            _own_cache[key] = own
        local = App.Vector(*pp.getObjectPoint().getValue())
        return any(region.contains(local) for region in own)
    except Exception as exc:
        _log_once("drawn regions not read", exc)
        return True


def _start_index(entry):
    try:
        return int(entry.shape.startIndex.getValue())
    except Exception:
        return 0


def _part_of(detail, kind):
    from pivy import coin
    try:
        if kind == "line":
            index = int(coin.cast(detail, "SoLineDetail").getPartIndex())
            return index - 1 if index >= 1 else None
        if kind == "point":
            return int(coin.cast(detail, "SoPointDetail").getCoordinateIndex())
    except Exception:
        return None
    return None


_SHAPE_TYPE = [None]
ROOT_WALK = 8


def _shape_type():
    if _SHAPE_TYPE[0] is None:
        from pivy import coin
        _SHAPE_TYPE[0] = coin.SoShape.getClassTypeId()
    return _SHAPE_TYPE[0]


def _entry_fast(pp, tails=None):
    tail = tails.of(pp) if tails is not None else pp.getPath().getTail()
    entry = _registry.lookup(_addr(tail))
    if entry is not None:
        return entry, None
    if tail.isOfType(_shape_type()):
        return None, None
    kind = _detail_kind(pp.getDetail())
    if kind not in ("line", "point"):
        return None, kind
    path = pp.getPath()
    rank = RANK_CURVE if kind == "line" else RANK_POINT
    for k in range(min(ROOT_WALK, path.getLength())):
        entry = _registry.lookup_root(_addr(path.getNodeFromTail(k)), rank)
        if entry is not None:
            return entry, kind
    return None, kind


def _entry_of(pp, kind):
    path = pp.getPath()
    try:
        entry = _registry.lookup(_addr(path.getTail()))
    except Exception:
        entry = None
    if entry is not None or kind not in ("line", "point"):
        return entry
    rank = RANK_CURVE if kind == "line" else RANK_POINT
    try:
        for i in range(path.getLength()):
            entry = _registry.lookup_root(_addr(path.getNode(i)), rank)
            if entry is not None:
                return entry
    except Exception:
        return None
    return None


CLOSE_TO_FIRST = 0.2


def stock_reach(points, limit=MAX_SCAN, dialog_open=None):
    if dialog_open is None:
        try:
            import FreeCADGui as Gui
            dialog_open = bool(Gui.Control.activeDialog())
        except Exception:
            dialog_open = True
    if dialog_open:
        return None
    count = min(points.getLength(), limit)
    if not count:
        return frozenset()
    reach = {0}
    try:
        first = points[0].getPoint()
        fx, fy, fz = first[0], first[1], first[2]
        for i in range(1, count):
            p = points[i].getPoint()
            if (p[0] - fx) ** 2 + (p[1] - fy) ** 2 + (p[2] - fz) ** 2 <= CLOSE_TO_FIRST:
                reach.add(i)
    except Exception:
        return None
    return frozenset(reach)


class LazyReach(object):
    __slots__ = ("points", "found", "asked")

    def __init__(self, points):
        self.points = points
        self.found = None
        self.asked = False

    def __contains__(self, index):
        if not self.asked:
            self.asked = True
            self.found = stock_reach(self.points)
        return self.found is None or index in self.found


def hits_of(points, limit=MAX_SCAN, described=None, reach=None):
    count = min(points.getLength(), limit)

    looked = []
    any_sketch = False
    tails = nearest_pick.Tails()
    for i in range(count):
        pp = points[i]
        try:
            entry, kind = _entry_fast(pp, tails)
        except Exception:
            entry, kind = None, None
        looked.append((pp, kind, entry))
        if entry is not None:
            any_sketch = True
    if not any_sketch and described is None:
        return [], False
    tails = []
    for pp, kind, entry in looked:
        tails.append((pp, kind if kind is not None else _detail_kind(pp.getDetail()), entry))
    if described is not None:
        for i, (pp, kind, entry) in enumerate(tails):
            try:
                tail = pp.getPath().getTail().getTypeId().getName().getString()
            except Exception:
                tail = "?"
            try:
                if entry is None:
                    what = ""
                elif entry.rank == RANK_FILL:
                    what = " = sketch %s.%s fill%s" % (entry.doc, entry.name,
                                                       "" if _inside_drawn(entry, pp) else " outside the drawn")
                else:
                    part = _part_of(pp.getDetail(), kind)
                    what = " = sketch %s.%s rank %d %s%s" % (
                        entry.doc, entry.name, entry.rank,
                        ("Edge%d" % (part + 1)) if kind == "line" and part is not None else "part %s" % part,
                        " (face edge)" if _is_external(entry, pp, kind) else "")
                described.append("#%d %s on %s%s at %s" % (i, kind, tail, what,
                                                           tuple(round(c, 3) for c in pp.getPoint().getValue())))
            except Exception as exc:
                described.append("#%d (not described: %s)" % (i, exc))
    if not any_sketch:
        return [], False
    out = []
    front_seen = False
    for i, (pp, kind, entry) in enumerate(tails):
        if entry is not None and not _selectable(entry):
            continue
        point = App.Vector(*pp.getPoint().getValue())
        fill = entry is not None and entry.rank == RANK_FILL
        normal = None
        on_top = False
        if (entry is None or fill) and kind == "face":
            n = App.Vector(*pp.getNormal().getValue())
            if n.Length > 1e-12:
                normal = n.normalize()
        if entry is None and not front_seen:
            on_top = _under_dragger(pp.getPath())
            front_seen = True
        if fill:
            inside = _inside_drawn(entry, pp) if reach is None or i in reach else True
            out.append(Hit(i, 0, None, point, normal, False, None, kind, False, fill=True,
                           inside=inside, sketch=(entry.doc, entry.name)))
            continue
        part = _part_of(pp.getDetail(), kind) if entry is not None else None
        external = False
        if entry is not None and part is not None:
            edges, ends = _external_parts(entry)
            external = (part in edges) if kind == "line" else ((part - _start_index(entry)) in ends)
        out.append(Hit(i, entry.rank if entry is not None and not external else 0,
                       _addr(entry.shape) if entry is not None else None, point, normal, on_top, part, kind,
                       external, sketch=(entry.doc, entry.name) if entry is not None else None))
    return out, True


def _selectable(entry):
    try:
        vobj = App.getDocument(entry.doc).getObject(entry.name).ViewObject
        return bool(getattr(vobj, "Selectable", True))
    except Exception:
        return False


def view_geometry(view, x, y):
    from hybriddesign.gui.region_hover import view_ray
    origin, direction = view_ray(view, x, y)
    origin_1, direction_1 = view_ray(view, x + 1, y)
    try:
        perspective = view.getCameraType() == "Perspective"
    except Exception:
        perspective = False
    if perspective:
        spread = (direction_1 - direction).Length

        def pixel_at(point):
            return max(1e-12, (point - origin).dot(direction) * spread)
    else:
        size = max(1e-12, (origin_1 - origin).Length)

        def pixel_at(_point):
            return size
    return origin, direction, pixel_at


def winner(view, points, x, y, radius_px, why=None):
    described = [] if why is not None else None
    reach = LazyReach(points)
    hits, any_sketch = hits_of(points, described=described, reach=reach)
    if why is not None:
        why.append("%d hit(s): %s" % (points.getLength(), "; ".join(described) if described else "none"))
    if not any_sketch or not hits:
        if why is not None:
            why.append("no sketch element among the hits (registry: %d set(s) of %d sketch(es))"
                       % (len(_registry.by_shape), len(_registry.sketches)))
        return None
    _of_parts, taken, _straight = pick_gate.taken()
    if not taken >= {"line", "point"}:
        hits = [h for h in hits if not h.rank or ("point" if h.rank == RANK_POINT else "line") in taken]
    origin, direction, pixel_at = view_geometry(view, x, y)
    explain = [] if why is not None else None
    choice = choose(hits, origin, direction, pixel_at, radius_px, explain=explain, reach=reach)
    if why is not None:
        why.append("pixel %.4g mm, radius %.1f px; %s" % (pixel_at(hits[0].point), radius_px,
                                                         "; ".join("#%d %s" % item for item in explain)))
    return choice


def _kind_of_sketch(node):
    entry = _registry.lookup(_addr(node))
    return None if entry is None else "fill" if entry.rank == RANK_FILL else "other"


_flipped = []
_narrowed = [None]
_restore_armed = [False]
_errors_logged = set()

stats = {"events": 0, "considered": 0, "flips": 0, "narrowed": 0, "demoted": 0, "ms": 0.0, "worst_ms": 0.0}


def _spent(name, ms=0.0):
    try:
        from hybriddesign.gui import responsiveness
        responsiveness.hook_spent(name, ms)
    except Exception:
        pass


def _log_once(what, exc):
    text = "%s: %s" % (what, exc)
    if text not in _errors_logged:
        _errors_logged.add(text)
        App.Console.PrintLog("[HD] sketch pick: %s\n" % text)


_traced = [0]


def tracing():
    try:
        group = App.ParamGet(PREF_GROUP)
        return group.GetBool(TRACE_PREF, False) and _traced[0] < group.GetInt(TRACE_PREF + "Limit", TRACE_LIMIT)
    except Exception:
        return False


def trace(fmt, *args):
    if not tracing():
        return
    _traced[0] += 1
    try:
        App.Console.PrintLog("[HD] sketch pick trace: %s\n" % (fmt % args if args else fmt))
    except Exception:
        pass


def restore():
    while _flipped:
        style = _flipped.pop()
        try:
            style.style.setIgnored(True)
        except Exception:
            pass
    narrowed, _narrowed[0] = _narrowed[0], None
    if narrowed is not None:
        hook, action, radius = narrowed
        if hook.alive():
            try:
                action.setPickRadius(radius)
            except Exception as exc:
                _log_once("pick radius not put back", exc)
    sketch_dimension.restore()
    _restore_armed[0] = False


def _restore_later():
    if _restore_armed[0]:
        return
    _restore_armed[0] = True
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, restore)
    except Exception:
        restore()


MAX_HOVER_HITS = 400
ZOOM_BACK = 0.95

_far = [None]


def mark_far(view):
    scale = _zoom_scale(view)
    vp = hook_for(view)
    if vp is None or scale is None:
        return False
    _far[0] = (vp, scale)
    return True


def _zoom_scale(view):
    try:
        cam = view.getCameraNode()
        if cam.getTypeId().getName().getString() == "OrthographicCamera":
            return float(cam.height.getValue())
        return float(cam.focalDistance.getValue())
    except Exception:
        return None


def _location2_type():
    from pivy import coin
    return coin.SoLocation2Event.getClassTypeId()


_model_picks = [None]


def reach_model(on):
    from pivy import coin
    from hybriddesign.gui import hover_gate, sketch_smoothing, sketchmode
    kept, _model_picks[0] = _model_picks[0], None
    sketch = sketchmode.editing_sketch()
    if kept is not None:
        selection, own, style = kept
        if sketch is not None:
            selection.selectionEnabled.setValue(False)
        if own.findChild(style) >= 0:
            own.removeChild(style)
        for node in kept:
            node.unref()
    if on and sketch is not None:
        import FreeCADGui as Gui
        selection = hover_gate.selection_root(Gui.ActiveDocument.ActiveView)
        own = sketch_smoothing.edit_root(sketch.ViewObject) or coin.SoSeparator()
        style = coin.SoPickStyle()
        style.style.setValue(coin.SoPickStyle.UNPICKABLE)
        style.setOverride(True)
        for node in (selection, own, style):
            node.ref()
        selection.selectionEnabled.setValue(True)
        own.insertChild(style, 0)
        _model_picks[0] = selection, own, style


def _pressed_button1(event):
    from pivy import coin
    return (event is not None and event.isOfType(coin.SoMouseButtonEvent.getClassTypeId())
            and int(event.getButton()) == int(coin.SoMouseButtonEvent.BUTTON1)
            and int(event.getState()) == int(coin.SoButtonEvent.DOWN))


def _released_button1(event):
    from pivy import coin
    try:
        return bool(coin.SoMouseButtonEvent.isButtonReleaseEvent(event, coin.SoMouseButtonEvent.BUTTON1))
    except (AttributeError, TypeError):
        pass
    try:
        return (int(event.getButton()) == int(coin.SoMouseButtonEvent.BUTTON1)
                and int(event.getState()) == int(coin.SoButtonEvent.UP))
    except Exception:
        return False


class ViewPick(object):
    def __init__(self, view, widget=None, doc_name=None):
        self.view = view
        self.widget = widget
        self.doc_name = doc_name
        self.root = None
        self.selection = None
        self.node = None
        self.callback = None

    def alive(self):
        return self.node is not None and self.widget is not None and not viewhook.is_stale(self.widget)

    def attach(self):
        from pivy import coin
        from hybriddesign.gui import hover_gate
        root = self.view.getSceneGraph()
        selection = hover_gate.selection_root(self.view)
        if root is None or selection is None or _addr(selection) == _addr(root):
            raise RuntimeError("no selection root below the view's scene graph")
        for i in reversed(range(root.getNumChildren())):
            if root.getChild(i).getName().getString() == NODE_NAME:
                root.removeChild(i)
        index = root.findChild(selection)
        if index < 0:
            raise RuntimeError("the selection root is not a child of the scene graph")
        node = coin.SoEventCallback()
        node.setName(NODE_NAME)
        self.callback = node.addEventCallback(coin.SoEvent.getClassTypeId(), self._event)
        root.insertChild(node, index)
        root.ref()
        selection.ref()
        self.root, self.selection, self.node = root, selection, node
        viewhook.forget_on_destroy(self, self.widget)
        return self

    def detach(self):
        narrowed = _narrowed[0]
        if narrowed is not None and narrowed[0] is self:
            restore()
        node, self.node = self.node, None
        if node is not None:
            try:
                from pivy import coin
                node.removeEventCallback(coin.SoEvent.getClassTypeId(), self.callback)
            except Exception:
                pass
            try:
                index = self.root.findChild(node)
                if index >= 0:
                    self.root.removeChild(index)
            except Exception:
                pass
            for held in (self.selection, self.root):
                try:
                    held.unref()
                except Exception:
                    pass
        self.root = self.selection = self.callback = None
        return self

    def _picks(self, event):
        from pivy import coin
        selection = self.selection
        if not bool(selection.selectionEnabled.getValue()):
            return False
        if event.isOfType(coin.SoLocation2Event.getClassTypeId()):
            return int(selection.preselectionMode.getValue()) != PRESELECT_OFF
        if event.isOfType(coin.SoMouseButtonEvent.getClassTypeId()):
            return _released_button1(event) and int(selection.selectionMode.getValue()) == SELECT_ON
        return False

    def _in_edit(self):
        try:
            import FreeCADGui as Gui
            for gdoc in (Gui.getDocument(self.doc_name) if self.doc_name else None, Gui.ActiveDocument):
                if gdoc is not None and gdoc.getInEdit() is not None:
                    return True
        except Exception:
            return False
        return False

    def _areas_step_back(self, action):
        from pivy import coin
        from hybriddesign.gui import sketchmode
        fills = [e.style for e in _registry.by_shape.values() if e.rank == RANK_FILL]
        if not fills or sketchmode.editing_sketch() is None:
            return
        for style in fills:
            style.style.setValue(coin.SoPickStyle.UNPICKABLE)
            style.style.setIgnored(False)
        _flipped.extend(fills)
        action.setPickRoot(action.getPickRoot())
        _restore_later()

    def _too_many(self, node):
        event = node.getEvent()
        if event is None or not event.isOfType(_location2_type()):
            return False
        limit = App.ParamGet(PREF_GROUP).GetInt("HoverHitLimit", MAX_HOVER_HITS)
        if limit <= 0 or not self._picks(event) or self._in_edit():
            stats["hits_last"] = ("not asked", limit)
            return False
        scale = _zoom_scale(self.view)
        far = _far[0]
        if far is not None and scale is not None and far[0] is self and scale >= far[1] * ZOOM_BACK:
            node.setHandled()
            stats["too_many_skipped"] = stats.get("too_many_skipped", 0) + 1
            return True
        _far[0] = None
        t = time.perf_counter()
        hits = node.getAction().getPickedPointList().getLength()
        stats["hits_last"] = hits
        _spent("the pick (Coin's, read first by sketch pick)", (time.perf_counter() - t) * 1000.0)
        if hits > limit:
            node.getAction().getPickedPointList().truncate(limit)
            stats["too_many"] = stats.get("too_many", 0) + 1
        return False

    def _event(self, _data, node):
        restore()
        if not _active[0]:
            return
        if _model_picks[0] is not None and _pressed_button1(node.getEvent()):
            node.setHandled()
            return
        try:
            if sketch_dimension.at_work() and _released_button1(node.getEvent()):
                if sketch_dimension.released(self.selection):
                    _restore_later()
        except Exception as exc:
            _log_once("the click of a dimension not looked at", exc)
        try:
            if self._too_many(node):
                return
        except Exception as exc:
            _log_once("hit count not read", exc)
        if _registry.empty():
            if _registry.missing or _registry.dirty:
                _refresh_later()
        elif self._sketch_first(node):
            return
        try:
            self._nearest(node)
        except Exception as exc:
            _log_once("the hits not put in order", exc)

    def _nearest(self, node, sketch_px=None):
        event = node.getEvent()
        if event is None or not self._picks(event) or not nearest_pick.enabled():
            return False
        start = time.perf_counter()
        x, y = event.getPosition().getValue()
        arranged = nearest_pick.arrange(self.view, node.getAction(), view_geometry(self.view, int(x), int(y)),
                                        _kind_of_sketch, sketch_px)
        if arranged:
            stats["arranged"] = stats.get("arranged", 0) + 1
        _spent("nearest pick", (time.perf_counter() - start) * 1000.0)
        return arranged

    def _sketch_first(self, node):
        start = time.perf_counter()
        stats["events"] += 1
        picked_ms = 0.0
        try:
            if not _registry.any_visible():
                stats["no_sketch_shown"] = stats.get("no_sketch_shown", 0) + 1
                return False
            event = node.getEvent()
            if event is None or not self._picks(event):
                return False
            action = node.getAction()
            if self._in_edit():
                self._areas_step_back(action)
                return False

            t_pick = time.perf_counter()
            points = action.getPickedPointList()
            picked_ms = (time.perf_counter() - t_pick) * 1000.0
            _spent("the pick (Coin's, read first by sketch pick)", picked_ms)
            pick_gate.without_marks(points)
            x, y = event.getPosition().getValue()
            stats["considered"] += 1
            why = [] if tracing() else None
            choice = winner(self.view, points, int(x), int(y), float(action.getPickRadius()), why)
            if why is not None:
                try:
                    if choice is None:
                        verdict = "no winner"
                    elif choice.hit is None:
                        verdict = "the sketch(es) %s step back for the event" % (list(choice.demote),)
                    elif choice.first:
                        verdict = "the winner is first already: stock takes it"
                    else:
                        verdict = "flip: hit #%d to the front (%r)" % (choice.hit.index, choice)

                    trace("%s at (%d, %d): %s | %s", "move" if event.isOfType(_location2_type()) else "release",
                          int(x), int(y), " | ".join(why), verdict)
                except Exception as exc:
                    _log_once("trace not written", exc)
            if choice is not None and choice.hit is not None and self._nearest(node, choice.px):
                return True
            if choice is None or choice.first:
                return choice is not None
            if choice.hit is None:
                from pivy import coin
                stepped = 0
                for sketch in choice.demote:
                    if not isinstance(sketch, tuple):
                        entry = _registry.lookup(sketch)
                        sketch = (entry.doc, entry.name) if entry is not None else None
                    if sketch is None:
                        continue
                    for other in _registry.entries_of(*sketch):
                        other.style.style.setValue(coin.SoPickStyle.UNPICKABLE)
                        other.style.style.setIgnored(False)
                        _flipped.append(other.style)
                        stepped += 1
                if not stepped:
                    return False
                action.setPickRoot(action.getPickRoot())
                stats["demoted"] = stats.get("demoted", 0) + 1
                _spent("a second pick (sketch steps back)")
                _restore_later()
                return False
            entry = _registry.lookup(choice.hit.key)
            if entry is None:
                return False
            from pivy import coin
            entry.style.style.setValue(coin.SoPickStyle.SHAPE_ON_TOP)
            entry.style.style.setIgnored(False)
            _flipped.append(entry.style)
            if choice.narrow is not None:
                _narrowed[0] = (self, action, float(action.getPickRadius()))
                action.setPickRadius(float(choice.narrow))
                stats["narrowed"] += 1
            action.setPickRoot(action.getPickRoot())
            stats["flips"] += 1
            _spent("a second pick (sketch first)")
            _restore_later()
            return True
        except Exception as exc:
            restore()
            _log_once("event not handled", exc)
            return False
        finally:
            spent = (time.perf_counter() - start) * 1000.0 - picked_ms
            stats["ms"] += spent
            stats["worst_ms"] = max(stats["worst_ms"], spent)
            stats["pick_ms"] = stats.get("pick_ms", 0.0) + picked_ms
            _spent("sketch pick", spent)


def sketch_element_at(view, x, y, radius=None):
    from pivy import coin
    if _registry.dirty or _registry.missing:
        _registry.refresh()
    if _registry.empty():
        return None
    if radius is None:
        try:
            radius = float(view.getViewer().getPickRadius())
        except Exception:
            radius = 5.0
    width, height = view.getSize()[:2]
    action = coin.SoRayPickAction(coin.SbViewportRegion(int(width), int(height)))
    action.setPoint(coin.SbVec2s(int(x), int(y)))
    action.setRadius(radius)
    action.setPickAll(True)
    probe = coin.SoSeparator()
    probe.ref()
    try:
        probe.addChild(view.getCameraNode())
        probe.addChild(view.getSceneGraph())
        action.apply(probe)
        choice = winner(view, action.getPickedPointList(), int(x), int(y), radius)
    finally:
        probe.removeAllChildren()
        probe.unref()
    if choice is None or choice.hit is None:
        return None
    entry = _registry.lookup(choice.hit.key)
    if entry is None:
        return None
    try:
        return App.getDocument(entry.doc).getObject(entry.name), entry.rank
    except Exception:
        return None


_refresh_armed = [False]
SLICE_MS, SLICE_PAUSE_MS = 12.0, 10


def _refresh_later(delay=0):
    if _refresh_armed[0] or not _active[0]:
        return
    _refresh_armed[0] = True

    def run():
        _refresh_armed[0] = False
        if not _active[0]:
            return
        if main_thread.restore_running():
            return
        try:
            _registry.refresh(SLICE_MS)
        except Exception as exc:
            _registry.looked.clear()
            _log_once("sketches not read", exc)
        if _registry.looked:
            _refresh_later(SLICE_PAUSE_MS)
        elif _registry.missing:
            _refresh_later(500)
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(int(delay), run)
    except Exception:
        run()


class _Observer(object):
    HD_COPY_SLOTS = {"slotCreatedObject": main_thread.COPY_SKIP, "slotChangedObject": main_thread.COPY_SKIP}

    def copy_restored(self, _doc):
        _registry.dirty = True
        _external_cache.clear()
        _own_cache.clear()
        _refresh_later()

    def slotChangedObject(self, obj, prop):
        if prop == "Shape" and getattr(obj, "TypeId", "") == SKETCH_TYPE:
            try:
                _external_cache.pop((obj.Document.Name, obj.Name), None)
                _own_cache.pop((obj.Document.Name, obj.Name), None)
            except Exception:
                _external_cache.clear()
                _own_cache.clear()

    def slotCreatedObject(self, obj):
        if getattr(obj, "TypeId", "") == SKETCH_TYPE:
            _registry.dirty = True
            _refresh_later()

    def slotDeletedObject(self, obj):
        if getattr(obj, "TypeId", "") == SKETCH_TYPE:
            try:
                restore()
                _registry.forget_sketch(obj.Document.Name, obj.Name)
            except Exception:
                pass
            _external_cache.clear()
            _own_cache.clear()
            _registry.dirty = True
            _refresh_later()

    def slotCreatedDocument(self, _doc):
        _registry.dirty = True
        _refresh_later()

    def slotActivateDocument(self, _doc):
        if _registry.missing:
            _refresh_later()

    def slotDeletedDocument(self, doc):
        try:
            restore()
            _registry.forget_document(doc.Name)
        except Exception:
            pass
        _registry.dirty = True
        _refresh_later()


_instances = {}
_active = [False]
_observer = [None]


def instances():
    return dict(_instances)


def hook_for(view):
    try:
        return _instances.get(viewhook.key(viewhook.graphics_view(view)))
    except Exception:
        return None


def attach_all():
    if not _active[0] or not enabled():
        return 0
    _refresh_later()
    return viewhook.attach_views(
        _instances, lambda doc_name, view, widget: ViewPick(view, widget=widget, doc_name=doc_name), "sketch pick")


def detach_all():
    removed = 0
    for identity in list(_instances):
        try:
            _instances.pop(identity).detach()
            removed += 1
        except Exception:
            pass
    _instances.clear()
    return removed


def start():
    _active[0] = True
    if _observer[0] is None:
        observer = _Observer()
        try:
            main_thread.add_app_observer(observer)
            _observer[0] = observer
        except Exception as exc:
            App.Console.PrintLog("[HD] sketch pick: no document observer (%s)\n" % exc)
    viewhook.register("sketch_pick", attach_all)
    _registry.dirty = True
    return attach_all()


def stop():
    _active[0] = False
    restore()
    removed = detach_all()
    viewhook.unregister("sketch_pick")
    if _observer[0] is not None:
        try:
            main_thread.remove_app_observer(_observer[0])
        except Exception:
            pass
        _observer[0] = None
    _registry.clear()
    return removed


def active():
    return _active[0]
