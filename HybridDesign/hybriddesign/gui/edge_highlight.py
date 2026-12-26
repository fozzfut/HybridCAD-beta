# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Thick highlight of edges and vertices: what the mouse is over, and what is picked, in a line you can see."""
import re
import time

import FreeCAD as App
from hybriddesign import main_thread

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
VIEW_GROUP = "User parameter:BaseApp/Preferences/View"
PREF = "ThickHighlight"
PREF_LINE = "HighlightLineWidth"
PREF_POINT = "HighlightPointSize"
DEFAULT_LINE_PX = 2.0
DEFAULT_POINT_PX = 7.0
PREF_HALO = "HighlightHalo"
OUR_KEYS = (PREF, PREF_LINE, PREF_POINT, PREF_HALO)


HALO_DARK = (0x0F / 255.0, 0x14 / 255.0, 0x17 / 255.0)
HALO_LIGHT = (1.0, 1.0, 1.0)
HALO_EXTRA_PX = 1.0
CORE_NAME = "HDHighlightCore"
HALO_NAME = "HDHighlightHalo"


STOCK_HIGHLIGHT = 0x0AC8FFFF
STOCK_SELECTION = 0x00ABFFFF

NODE_NAME = "HDThickHighlight"
SEL_NAME = "HDThickHighlightSel"
PRE_NAME = "HDThickHighlightPre"
MAX_SELECTED = 500
SYNC_SELECTED = 50
HOOK_NAME = "edge_highlight"
ELEMENT = re.compile(r"^(Edge|Vertex)(\d+)$")
WATCHED_PROPS = frozenset(("Placement", "Shape", "Visibility"))
SAY = "[HD] thick highlight"

_observer = None
_app_observer = None
_gui_observer = None
_param_hook = None
_param_group = None
_active = False
_pre = None
_lit = {"pre": set(), "sel": set()}
_owed = [None]
_turn = [False]
_sel = {}
_ABSENT = object()
_said = set()
_stats = {"pre_drawn": 0, "sel_drawn": 0, "sel_elements": 0, "last_ms": 0.0, "max_ms": 0.0, "errors": 0,
          "skipped_in_edit": 0}


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


def set_enabled(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF, bool(on))
    attach_all()
    refresh(now=True)
    return bool(on)


def line_px():
    value = App.ParamGet(PREF_GROUP).GetFloat(PREF_LINE, DEFAULT_LINE_PX)
    return value if value > 0 else DEFAULT_LINE_PX


def point_px():
    value = App.ParamGet(PREF_GROUP).GetFloat(PREF_POINT, DEFAULT_POINT_PX)
    return value if value > 0 else DEFAULT_POINT_PX


def device_ratio():
    try:
        import FreeCADGui as Gui
        return float(Gui.getMainWindow().devicePixelRatioF())
    except Exception:
        return 1.0


def device_px(logical, ratio=None):
    ratio = device_ratio() if ratio is None else ratio
    return max(1, int(logical * ratio + 0.5))


def _colour(key, stock):
    packed = App.ParamGet(VIEW_GROUP).GetUnsigned(key, stock)
    return ((packed >> 24) & 0xFF) / 255.0, ((packed >> 16) & 0xFF) / 255.0, ((packed >> 8) & 0xFF) / 255.0


def highlight_colour():
    return _colour("HighlightColor", STOCK_HIGHLIGHT)


def selection_colour():
    return _colour("SelectionColor", STOCK_SELECTION)


def halo_on():
    return App.ParamGet(PREF_GROUP).GetBool(PREF_HALO, True)


def _channel(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb):
    r, g, b = (_channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def halo_colour(core):
    return HALO_DARK if contrast(core, HALO_DARK) >= contrast(core, HALO_LIGHT) else HALO_LIGHT


def halo_extra(ratio=None):
    return device_px(HALO_EXTRA_PX, ratio)


def stats():
    return dict(_stats)


def _say_once(what, exc):
    _stats["errors"] += 1
    key = (what, type(exc).__name__)
    if key in _said:
        App.Console.PrintLog("%s: %s (%s)\n" % (SAY, what, exc))
        return
    _said.add(key)
    App.Console.PrintWarning("%s: %s (%s)\n" % (SAY, what, exc))


def _not_read(doc_name, top_name, sub, exc):
    _stats["not_read"] = _stats.get("not_read", 0) + 1
    App.Console.PrintLog("%s: %s#%s.%s not read (%s)\n" % (SAY, doc_name, top_name, sub, exc))


def split(sub):
    if not sub:
        return None
    path, _dot, element = sub.rpartition(".")
    found = ELEMENT.match(element)
    if found is None:
        return None
    return (path + "." if path else ""), found.group(1), int(found.group(2))


def _in_edit(doc_name):
    try:
        import FreeCADGui as Gui
        gdoc = Gui.getDocument(doc_name)
        vobj = gdoc.getInEdit() if gdoc is not None else None
        return getattr(vobj, "Object", None) if vobj is not None else None
    except Exception:
        return None


def _shown(top, path, editing):
    chain = top.getSubObjectList(path) if path else [top]
    home = top.Document.Name
    edited = (editing.Document.Name, editing.Name) if editing is not None else None
    for obj in chain:
        if obj is None:
            return False
        if edited is not None and (obj.Document.Name, obj.Name) == edited:
            _stats["skipped_in_edit"] += 1
            return False
        if obj.Document.Name == home:
            vobj = getattr(obj, "ViewObject", None)
            if vobj is not None and not vobj.Visibility:
                return False
    return True


def _deflection(shape):
    try:
        size = shape.BoundBox.DiagonalLength
    except Exception:
        size = 1.0
    return max(1e-4, min(0.05, size * 0.002))


def element_geometry(doc_name, top_name, sub):
    parts = split(sub)
    if parts is None:
        return None
    path, kind, _index = parts
    doc = App.getDocument(doc_name) if doc_name in App.listDocuments() else None
    top = doc.getObject(top_name) if doc is not None else None
    if top is None or not _shown(top, path, _in_edit(doc_name)):
        return None
    from hybriddesign.gui import model_revision
    key = (doc_name, top_name, sub)
    stamp = model_revision.value()
    held = _geometry.get(key)
    if held is not None and held[0] == stamp:
        _stats["cache_hits"] = _stats.get("cache_hits", 0) + 1
        return held[1]
    found = _read_geometry(top, sub, kind)
    if len(_geometry) >= GEOMETRY_CACHE:
        _geometry.clear()
    _geometry[key] = (stamp, found)
    return found


GEOMETRY_CACHE = 512
_geometry = {}


def _read_geometry(top, sub, kind):
    import Part
    shape = Part.getShape(top, sub, needSubElement=True, transform=True, noElementMap=True)
    if shape is None or shape.isNull():
        return None
    if kind == "Vertex":
        if shape.ShapeType != "Vertex":
            return None
        return "Vertex", [shape.Point]
    if shape.ShapeType != "Edge":
        return None
    try:
        points = shape.discretize(Deflection=_deflection(shape))
    except Exception as exc:
        App.Console.PrintLog("%s: %s of %s not drawn (%s)\n" % (SAY, sub, top.Name, exc))
        return None
    if len(points) < 2:
        return None
    return "Edge", [points]


def _coin():
    from pivy import coin
    return coin


def _named_children(group, name):
    out = []
    for i in range(group.getNumChildren()):
        child = group.getChild(i)
        if child.getName().getString() == name:
            out.append(child)
    return out


def _overlay(view, create=True):
    coin = _coin()
    scene = view.getSceneGraph()
    found = _named_children(scene, NODE_NAME)
    if found:
        root = coin.cast(found[0], "SoSeparator")
    elif not create:
        return None
    else:
        root = coin.SoSeparator()
        root.setName(NODE_NAME)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        root.addChild(pick)
        sel = coin.SoSeparator()
        sel.setName(SEL_NAME)
        root.addChild(sel)
        kind = coin.SoType.fromName("SoAnnotation")
        pre = coin.SoAnnotation() if not kind.isBad() else coin.SoSeparator()
        pre.setName(PRE_NAME)
        root.addChild(pre)
        scene.addChild(root)
    sel = _named_children(root, SEL_NAME)
    pre = _named_children(root, PRE_NAME)
    if not sel or not pre:
        return None
    return coin.cast(sel[0], "SoGroup"), coin.cast(pre[0], "SoGroup")


def _layer(name, rgb, line_width, point_size, polylines, points, caps=False):
    coin = _coin()
    layer = coin.SoSeparator()
    layer.setName(name)
    colour = coin.SoBaseColor()
    colour.rgb.setValue(*rgb)
    layer.addChild(colour)
    style = coin.SoDrawStyle()
    style.lineWidth = line_width
    style.pointSize = point_size
    layer.addChild(style)
    if polylines:
        lines = coin.SoSeparator()
        coords = coin.SoCoordinate3()
        flat = [(p.x, p.y, p.z) for poly in polylines for p in poly]
        coords.point.setValues(0, len(flat), flat)
        lines.addChild(coords)
        line_set = coin.SoLineSet()
        counts = [len(poly) for poly in polylines]
        line_set.numVertices.setValues(0, len(counts), counts)
        lines.addChild(line_set)
        layer.addChild(lines)
    if caps and polylines:
        ends = coin.SoSeparator()
        cap_style = coin.SoDrawStyle()
        cap_style.pointSize = line_width
        ends.addChild(cap_style)
        coords = coin.SoCoordinate3()
        tips = [(p.x, p.y, p.z) for poly in polylines for p in (poly[0], poly[-1])]
        coords.point.setValues(0, len(tips), tips)
        ends.addChild(coords)
        tip_set = coin.SoPointSet()
        tip_set.numPoints = len(tips)
        ends.addChild(tip_set)
        layer.addChild(ends)
    if points:
        dots = coin.SoSeparator()
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), [(p.x, p.y, p.z) for p in points])
        dots.addChild(coords)
        point_set = coin.SoPointSet()
        point_set.numPoints = len(points)
        dots.addChild(point_set)
        layer.addChild(dots)
    return layer


def _content(items, rgb, ratio, on_top):
    coin = _coin()
    node = coin.SoSeparator()
    model = coin.SoLightModel()
    model.model = coin.SoLightModel.BASE_COLOR
    node.addChild(model)
    if not on_top:
        if hasattr(coin, "SoDepthBuffer") and not coin.SoType.fromName("SoDepthBuffer").isBad():
            depth = coin.SoDepthBuffer()
            depth.test = True
            depth.write = False
            depth.function = coin.SoDepthBuffer.LEQUAL
            node.addChild(depth)
    polylines = [poly for kind, geo in items if kind == "Edge" for poly in geo]
    points = [p for kind, geo in items if kind == "Vertex" for p in geo]
    line_width = device_px(line_px(), ratio)
    point_size = device_px(point_px(), ratio)
    if halo_on():
        extra = 2 * halo_extra(ratio)
        node.addChild(_layer(HALO_NAME, halo_colour(rgb), line_width + extra, point_size + extra, polylines, points,
                             caps=True))
    node.addChild(_layer(CORE_NAME, rgb, line_width, point_size, polylines, points))
    return node


def _set(group, node):
    group.removeAllChildren()
    if node is not None:
        group.addChild(node)


def _views(doc_name=None):
    from hybriddesign.gui import viewhook
    return viewhook.views(None if doc_name is None else [doc_name])


GROUP_INDEX = {"sel": 0, "pre": 1}


def _paint(kind, wanted, rgb, on_top):
    ratio = device_ratio()
    index = GROUP_INDEX[kind]
    painted = 0
    now_lit = set()
    for doc_name in set(wanted) | _lit[kind]:
        items = wanted.get(doc_name)
        for _name, view in _views(doc_name):
            groups = _overlay(view, create=bool(items))
            if groups is None:
                continue
            _set(groups[index], _content(items, rgb, ratio, on_top) if items else None)
            if items:
                painted += 1
                now_lit.add(doc_name)
    _lit[kind] = now_lit
    return painted


def draw_preselection(doc_name, top_name, sub):
    global _pre
    started = time.perf_counter()
    _pre = (doc_name, top_name, sub)
    item = None
    if _active and enabled():
        try:
            item = element_geometry(doc_name, top_name, sub)
        except Exception as exc:
            _not_read(doc_name, top_name, sub, exc)
    try:
        if _paint("pre", {doc_name: [item]} if item is not None else {}, highlight_colour(), True):
            _stats["pre_drawn"] += 1
    except Exception as exc:
        _say_once("the preselection was not drawn", exc)
    ms = _timed(started)
    try:
        from hybriddesign.gui import responsiveness
        responsiveness.hook_spent("thick highlight", ms)
    except Exception:
        pass
    return item is not None


def clear_preselection():
    global _pre
    _pre = None
    if _lit["pre"]:
        try:
            _paint("pre", {}, None, True)
        except Exception as exc:
            _say_once("the preselection was not cleared", exc)
    return True


def selected_elements():
    import FreeCADGui as Gui
    out = []
    for sel in Gui.Selection.getSelectionEx("*", 0):
        for sub in sel.SubElementNames:
            if split(sub) is None:
                continue
            if len(out) >= MAX_SELECTED:
                return out
            out.append((sel.DocumentName, sel.Object.Name, sub))
    return out


def _read(key):
    try:
        return element_geometry(*key)
    except Exception as exc:
        _not_read(key[0], key[1], key[2], exc)
        return None


def paint_selection():
    if _owed[0] is paint_selection:
        _owed[0] = None
    started = time.perf_counter()
    wanted = {}
    if _active and enabled():
        for (doc_name, _top, _sub), item in _sel.items():
            if item is not None:
                wanted.setdefault(doc_name, []).append(item)
    try:
        _paint("sel", wanted, selection_colour(), False)
    except Exception as exc:
        _say_once("the selection was not drawn", exc)
    _stats["sel_drawn"] += 1
    _stats["sel_elements"] = sum(len(v) for v in wanted.values())
    _timed(started)
    return _stats["sel_elements"]


def draw_selection():
    if _owed[0] is paint_selection or _owed[0] is draw_selection:
        _owed[0] = None
    _sel.clear()
    if _active and enabled():
        try:
            for key in selected_elements():
                _sel[key] = _read(key)
        except Exception as exc:
            _say_once("the selection was not read", exc)
    return paint_selection()


def _timed(started):
    ms = (time.perf_counter() - started) * 1000.0
    _stats["last_ms"] = ms
    _stats["max_ms"] = max(_stats["max_ms"], ms)
    return ms


def _later(fn):
    if _RANK.get(fn, 0) > _RANK.get(_owed[0], 0):
        _owed[0] = fn
    if _turn[0]:
        return
    _turn[0] = True

    def run():
        _turn[0] = False
        owed, _owed[0] = _owed[0], None
        if owed is None:
            return
        try:
            owed()
        except Exception as exc:
            _say_once("the selection was not drawn", exc)
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, run)
    except Exception:
        run()


def selection_added(doc_name, top_name, sub):
    if split(sub) is None or not (_active and enabled()):
        return
    key = (doc_name, top_name, sub)
    if key in _sel or len(_sel) >= MAX_SELECTED:
        return
    _sel[key] = _read(key)
    if len(_sel) <= SYNC_SELECTED:
        paint_selection()
    else:
        _later(paint_selection)


def selection_removed(doc_name, top_name, sub):
    if _sel.pop((doc_name, top_name, sub), _ABSENT) is not _ABSENT:
        paint_selection()


def selection_cleared(doc_name=""):
    if not _sel and not _lit["sel"]:
        return
    for key in [k for k in _sel if not doc_name or k[0] == doc_name]:
        del _sel[key]
    paint_selection()


def _redraw():
    if _owed[0] is _redraw:
        _owed[0] = None
    pre = _pre
    if pre is not None:
        draw_preselection(*pre)
    else:
        clear_preselection()
    draw_selection()
    return True


def refresh(now=False):
    if now:
        return _redraw()
    _later(_redraw)
    return True


def _shows_anything():
    return bool(_lit["pre"]) or bool(_sel)


_RANK = {paint_selection: 1, draw_selection: 2, _redraw: 3}


def attach_all():
    attached = 0
    if not (_active and enabled()):
        return attached
    for _name, view in _views():
        try:
            if not overlay_nodes(view):
                _overlay(view, create=True)
                attached += 1
        except Exception as exc:
            App.Console.PrintLog("%s: not attached to a view (%s)\n" % (SAY, exc))
    return attached


def overlay_nodes(view):
    return _named_children(view.getSceneGraph(), NODE_NAME)


def _named_under(node, name):
    coin = _coin()
    search = coin.SoSearchAction()
    search.setName(coin.SbName(name))
    search.setInterest(coin.SoSearchAction.ALL)
    search.apply(node)
    paths = search.getPaths()
    return [paths[i].getTail() for i in range(paths.getLength())]


def _read_layer(layer, entry, prefix=""):
    coin = _coin()
    group = coin.cast(layer, "SoGroup")
    for j in range(group.getNumChildren()):
        child = group.getChild(j)
        if child.isOfType(coin.SoBaseColor.getClassTypeId()):
            entry[prefix + "colour"] = tuple(round(c, 4) for c in coin.cast(child, "SoBaseColor").rgb[0].getValue())
        elif child.isOfType(coin.SoDrawStyle.getClassTypeId()):
            style = coin.cast(child, "SoDrawStyle")
            entry[prefix + "line_width"] = style.lineWidth.getValue()
            entry[prefix + "point_size"] = style.pointSize.getValue()
        elif child.isOfType(coin.SoSeparator.getClassTypeId()):
            sub = coin.cast(child, "SoGroup")
            coords, kind = None, None
            for k in range(sub.getNumChildren()):
                node = sub.getChild(k)
                if node.isOfType(coin.SoCoordinate3.getClassTypeId()):
                    coords = coin.cast(node, "SoCoordinate3")
                elif node.isOfType(coin.SoDrawStyle.getClassTypeId()):
                    kind = "caps"
                elif node.isOfType(coin.SoLineSet.getClassTypeId()):
                    kind = kind or "lines"
                elif node.isOfType(coin.SoPointSet.getClassTypeId()):
                    kind = kind or "points"
            xyz = ([tuple(coords.point[k].getValue()) for k in range(coords.point.getNum())]
                   if coords is not None else [])
            if kind == "lines":
                entry[prefix + "lines"] += len(xyz)
                entry[prefix + "line_xyz"].extend(xyz)
            elif kind == "points":
                entry[prefix + "points"] += len(xyz)
                entry[prefix + "point_xyz"].extend(xyz)
            elif kind == "caps":
                entry[prefix + "caps"] += len(xyz)


def drawn(view):
    groups = _overlay(view, create=False)
    out = {}
    for key, group in zip(("sel", "pre"), groups or (None, None)):
        entry = {}
        for prefix in ("", "halo_"):
            entry.update({prefix + "lines": 0, prefix + "points": 0, prefix + "line_width": None,
                          prefix + "point_size": None, prefix + "colour": None, prefix + "line_xyz": [],
                          prefix + "point_xyz": [], prefix + "caps": 0})
        out[key] = entry
        if group is None or not group.getNumChildren():
            continue
        for layer in _named_under(group, CORE_NAME):
            _read_layer(layer, entry)
        for layer in _named_under(group, HALO_NAME):
            _read_layer(layer, entry, "halo_")
    return out


class _SelectionObserver(object):
    def setPreselection(self, doc, obj, sub):
        draw_preselection(doc, obj, sub or "")

    def removePreselection(self, doc, obj, sub):
        clear_preselection()

    def addSelection(self, doc, obj, sub, pnt=None):
        selection_added(doc, obj, sub or "")

    def removeSelection(self, doc, obj, sub):
        selection_removed(doc, obj, sub or "")

    def setSelection(self, doc):
        draw_selection()

    def clearSelection(self, doc):
        selection_cleared(doc or "")


class _AppObserver(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP}

    def slotChangedObject(self, obj, prop):
        if prop in WATCHED_PROPS and _shows_anything():
            refresh()

    def slotRecomputedDocument(self, _doc):
        if _shows_anything():
            refresh()

    def slotUndoDocument(self, _doc):
        refresh()
        self.stepped()

    def slotRedoDocument(self, _doc):
        refresh()
        self.stepped()

    def stepped(self):
        if not self.waits:
            from PySide import QtCore
            self.waits = True
            QtCore.QTimer.singleShot(0, self.forget)

    waits = False

    def forget(self):
        self.waits = False
        from hybriddesign.gui import selection
        selection.forget_what_is_gone()

    def slotDeletedObject(self, _obj):
        if _shows_anything():
            refresh()


class _GuiObserver(object):
    def slotInEdit(self, _vobj):
        refresh(now=True)

    def slotResetEdit(self, _vobj):
        refresh()


class _ParamHook(object):
    def onChange(self, _grp, name):
        if name in OUR_KEYS:
            attach_all()
            refresh(now=True)


def start():
    global _observer, _app_observer, _gui_observer, _param_hook, _param_group, _active
    if not App.GuiUp:
        return False
    import FreeCADGui as Gui
    from hybriddesign.gui import viewhook
    _active = True
    if _observer is None:
        candidate = _SelectionObserver()
        Gui.Selection.addObserver(candidate, 0)
        _observer = candidate
    if _app_observer is None:
        app_candidate = _AppObserver()
        main_thread.add_app_observer(app_candidate)
        _app_observer = app_candidate
    if _gui_observer is None:
        gui_candidate = _GuiObserver()
        main_thread.add_gui_observer(gui_candidate)
        _gui_observer = gui_candidate
    if _param_hook is None:
        _param_group = App.ParamGet(PREF_GROUP)
        _param_hook = _ParamHook()
        _param_group.Attach(_param_hook)
    viewhook.register(HOOK_NAME, attach_all)
    attach_all()
    draw_selection()
    return True


def stop():
    global _observer, _app_observer, _gui_observer, _param_hook, _param_group, _active, _pre
    from hybriddesign.gui import viewhook
    _active = False
    _pre = None
    _owed[0] = None
    _sel.clear()
    _stats["sel_elements"] = 0
    _lit["pre"], _lit["sel"] = set(), set()
    viewhook.unregister(HOOK_NAME)
    try:
        import FreeCADGui as Gui
        if _observer is not None:
            Gui.Selection.removeObserver(_observer)
    except Exception as exc:
        App.Console.PrintLog("%s: selection observer not removed (%s)\n" % (SAY, exc))
    _observer = None
    if _app_observer is not None:
        main_thread.remove_app_observer(_app_observer)
        _app_observer = None
    if _gui_observer is not None:
        main_thread.remove_gui_observer(_gui_observer)
        _gui_observer = None
    if _param_hook is not None:
        try:
            _param_group.Detach(_param_hook)
        except Exception as exc:
            App.Console.PrintLog("%s: preference observer not removed (%s)\n" % (SAY, exc))
        _param_hook = None
        _param_group = None
    removed = 0
    try:
        for _name, view in _views():
            scene = view.getSceneGraph()
            for node in _named_children(scene, NODE_NAME):
                scene.removeChild(node)
                removed += 1
    except Exception as exc:
        App.Console.PrintLog("%s: overlay not removed from a view (%s)\n" % (SAY, exc))
    return removed


def active():
    return _active
