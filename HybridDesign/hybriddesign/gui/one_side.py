# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Closed parts are lit on the side that is seen."""
import os
import time

import FreeCAD as App

from hybriddesign import main_thread
from hybriddesign.gui import held_nodes, mesh_nodes
from hybriddesign.gui.provider_object import provider_object
from hybriddesign.ops import closed_mesh

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "OneSideLight"
ENV = "HD_ONE_SIDE"
NODE_NAME = "HDTwoSides"
LEAST_TRIANGLES = 50000
SLICE_MS, TICK_MS, POLL_MS, QUIET_MS, LONGEST_WAIT_S = 10.0, 10, 100, 600, 120.0
IDLE_MS = 25.0
AT_ONCE = 200000
LOOKS = ("ShapeAppearance", "ShapeColor", "Transparency", "DiffuseColor", "Lighting")

_state = {"observers": [], "timer": None, "poll": None, "changed": 0.0, "weighed": {}, "telling": False}
_queue = {}
_proof = {}
_aside = set()
_twins = []
TWINS = 32
_ready = {}
_solid = set()
_views = {}
STATS = {"looked": 0, "helper": 0, "solid": 0, "why": {}, "turns": 0, "waited": 0, "ms": 0.0, "longest": 0.0, "done": None}


def enabled():
    forced = os.environ.get(ENV, "")
    return forced == "1" if forced in ("0", "1") else App.ParamGet(PARAM).GetBool(KEY, True)


def _hints(vp):
    from pivy import coin
    root = vp.RootNode
    for i in range(root.getNumChildren()):
        switch = root.getChild(i)
        if switch.getName().getString() != "ModeSwitch":
            continue
        for k in range(switch.getNumChildren()):
            group = switch.getChild(k)
            if group.getName().getString() == "FlatRoot":
                for j in range(group.getNumChildren()):
                    node = group.getChild(j)
                    if node.isOfType(coin.SoShapeHints.getClassTypeId()):
                        return coin.cast(node, "SoShapeHints")
    return None


def _tell(vp, solid):
    from pivy import coin
    hints = _hints(vp)
    if hints is None:
        return False
    want = coin.SoShapeHints.SOLID if solid else coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
    if hints.shapeType.getValue() != want:
        hints.shapeType = want
    return True


def drawn(vp):
    from pivy import coin
    from hybriddesign.gui.section_fast import _field_array, _floats, _text
    coords, _normals, faceset, _lines, _points = mesh_nodes.find_nodes(vp)
    part = faceset.getField("partIndex") if faceset is not None else None
    if coords is None or part is None:
        return None, None, None

    def one(value):
        return [int(_text(value).strip() or 0)]
    return (_field_array(coords.point, "float32", 3, _floats),
            _field_array(coin.cast(faceset, "SoIndexedFaceSet").coordIndex, "int32", 1, one),
            _field_array(coin.cast(part, "SoMFInt32"), "int32", 1, one))


def _mirrored(obj, depth=0):
    if depth > 8:
        return True
    for user in obj.InList:
        scale = getattr(user, "ScaleVector", None)
        if scale is not None and user.isDerivedFrom("App::Link"):
            factor = float(getattr(user, "Scale", 1.0) or 1.0)
            if scale.x * scale.y * scale.z * factor < 0:
                return True
            if any(s.x * s.y * s.z < 0 for s in getattr(user, "ScaleList", None) or []):
                return True
        if (user.isDerivedFrom("App::Link") or hasattr(user, "Group")) and _mirrored(user, depth + 1):
            return True
    return False


def seen_inside(vp, obj):
    if not obj.isDerivedFrom("Part::Feature"):
        return "no part"
    if any(m.Transparency > 0.0 for m in vp.ShapeAppearance):
        return "transparent"
    if str(getattr(vp, "Lighting", "Two side")) != "Two side":
        return "the user's own light"
    if _mirrored(obj):
        return "mirrored"
    return "" if mesh_nodes.draws_own(vp) else "its view draws other parts"


def why_not(vp, obj):
    why = seen_inside(vp, obj)
    if why:
        return why
    key = (obj.Document.Name, obj.Name)
    if key not in _proof:
        if not mesh_nodes.triangle_count(vp):
            return "not drawn"
        shape = obj.Shape
        _proof[key] = _as_a_twin(shape)
        if _proof[key] is None:
            solids = closed_mesh.closed(shape)
            _proof[key] = solids is not None and closed_mesh.outward(solids, *drawn(vp))
            _twins.append((shape, _proof[key]))
            del _twins[:-TWINS]
    return "" if _proof[key] else "not closed, or inside out"


def _as_a_twin(shape):
    for other, answer in reversed(_twins):
        if other.isPartner(shape) and other.Orientation == shape.Orientation:
            return answer
    return None


def found(vp, answer):
    if answer is None or not _state["observers"] or not enabled():
        return
    obj = provider_object(vp)
    key = (obj.Document.Name, obj.Name)
    _proof[key] = answer
    STATS["helper"] += 1
    if answer and key not in _solid and not seen_inside(vp, obj) and _tell(vp, True):
        _solid.add(key)
        STATS["solid"] = len(_solid)
    if key in _solid or not answer:
        for held in (_queue, _ready):
            held.pop(key, None)
        _aside.discard(key)


def _later(key):
    _state["changed"] = time.perf_counter()
    _state["weighed"].clear()
    _queue[key] = None
    if _state["timer"] is not None and not _state["timer"].isActive():
        _state["timer"].start(TICK_MS)


def _forget(key):
    _ready.pop(key, None)
    if key in _solid:
        _solid.discard(key)
        vp = _provider(key)
        if vp is not None:
            _tell(vp, False)


def _provider(key):
    doc = App.listDocuments().get(key[0])
    obj = doc.getObject(key[1]) if doc is not None else None
    return getattr(obj, "ViewObject", None)


def _busy():
    from hybriddesign import kernel_gate
    from hybriddesign.gui import progressive
    return main_thread.restore_running() or kernel_gate.in_operation() \
        or any(d.Recomputing for d in App.listDocuments().values()) or _waits(progressive.hands_full)


def _waits(what):
    return time.perf_counter() - _state["changed"] < LONGEST_WAIT_S and what()


def _weigh(end):
    new = [key for key, weight in _queue.items() if weight is None]
    for key in new:
        if time.perf_counter() > end:
            return False
        vp = _provider(key)
        try:
            _queue[key] = mesh_nodes.triangle_count(vp) * (1000 if vp.Visibility else 1)
        except Exception:
            _queue[key] = 0
    if new:
        order = sorted(_queue.items(), key=lambda item: -item[1])
        _queue.clear()
        _queue.update(order)
    return True


def _turn():
    if not enabled():
        _queue.clear()
        _ready.clear()
        _aside.clear()
        return
    from hybriddesign.gui import progressive
    if _aside and not _waits(progressive.to_come):
        _queue.update((key, None) for key in _aside)
        _aside.clear()
    _state["telling"] = _state["telling"] and bool(_ready)
    if _busy() or (time.perf_counter() - _state["changed"]) * 1000.0 < QUIET_MS:
        STATS["waited"] += 1
        _state["timer"].start(150)
        return
    begun = time.perf_counter()
    from hybriddesign.gui import one_redraw

    idle = one_redraw.hands_off()
    end, weighed = begun + (IDLE_MS if idle else SLICE_MS) / 1000.0, _state["weighed"]
    while _queue and not _state["telling"] and _weigh(end) and time.perf_counter() < end:
        key = next(iter(_queue))
        del _queue[key]
        try:
            _look(key, weighed)
        except Exception as exc:
            App.Console.PrintLog("[HD] the light of %s.%s was left as it is (%s)\n" % (key[0], key[1], exc))
    if _ready and (_state["telling"] or not _queue or sum(_ready.values()) >= AT_ONCE):
        _tell_ready(end)
    took = 1000.0 * (time.perf_counter() - begun)
    STATS["turns"], STATS["ms"], STATS["longest"] = STATS["turns"] + 1, STATS["ms"] + took, max(STATS["longest"], took)
    if _queue or _ready:
        _state["timer"].start(0 if idle else TICK_MS)
    elif _aside:
        _state["timer"].start(150)
    else:
        _twins.clear()
        STATS["done"] = time.perf_counter()


def _heavy(name, weighed):
    if name not in weighed:
        total = 0
        for obj in App.getDocument(name).Objects:
            vp = getattr(obj, "ViewObject", None)
            if vp is not None and obj.isDerivedFrom("Part::Feature") and hasattr(vp, "RootNode"):
                total += mesh_nodes.triangle_count(vp)
                if total >= LEAST_TRIANGLES:
                    break
        weighed[name] = total >= LEAST_TRIANGLES
    return weighed[name]


def _look(key, weighed):
    vp = _provider(key)
    if vp is None or not hasattr(vp, "ShapeAppearance") or not hasattr(vp, "RootNode"):
        return
    from hybriddesign.gui import progressive
    if progressive.owes(*key) and _waits(progressive.to_come):
        _aside.add(key)
        return
    if key not in _solid and not _heavy(key[0], weighed):
        return
    why = why_not(vp, vp.Object)
    STATS["looked"] += 1
    STATS["why"][why] = STATS["why"].get(why, 0) + 1
    if why:
        _forget(key)
    elif key not in _solid:
        _ready[key] = mesh_nodes.triangle_count(vp)


def _tell_ready(end):
    from hybriddesign.gui import one_redraw
    look_at_views()
    with one_redraw.changes():
        for n, key in enumerate(list(_ready)):
            if n and time.perf_counter() > end:
                break
            del _ready[key]
            vp = _provider(key)
            if vp is not None and _tell(vp, True):
                _solid.add(key)
    _state["telling"] = bool(_ready)
    STATS["solid"] = len(_solid)
    if not _ready:
        one_redraw.show_soon()


def _inside_seen(view):
    camera = view.getCameraNode()
    if camera is None or "Orthographic" not in camera.getTypeId().getName().getString():
        return True
    if view.hasClippingPlane():
        return True
    from hybriddesign.gui import section, see_through
    return section.active_state() is not None or see_through.any_shown()


def look_at_views():
    from pivy import coin
    from hybriddesign.gui import hover_gate, view_lod
    seen = set()
    for view in view_lod.all_3d_views():
        try:
            root = hover_gate.selection_root(view)
            if root is None:
                continue
            key = int(root.this)
            seen.add(key)
            want = _inside_seen(view)
            if want and key not in _views:
                node = coin.SoShapeHints()
                node.setName(NODE_NAME)
                node.shapeType, node.vertexOrdering = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE, coin.SoShapeHints.COUNTERCLOCKWISE
                for field in (node.faceType, node.creaseAngle):
                    field.setIgnored(True)
                node.setOverride(True)
                _views[key] = held_nodes.Inserted()
                _views[key].put(root, node, 0)
            elif not want and key in _views:
                _views.pop(key).take_out("one side: the node of both sides")
        except Exception as exc:
            App.Console.PrintLog("[HD] the light of a view was not looked at (%s)\n" % exc)
    for key in [k for k in _views if k not in seen]:
        _views.pop(key)


def _on_poll():
    if _solid or _views:
        look_at_views()


class _AppHook(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP, "slotCreatedObject": main_thread.COPY_SKIP}
    HD_PROPS = {"slotChangedObject": ("Shape", "ScaleVector", "Scale", "ScaleList", "LinkedObject")}

    def copy_restored(self, doc):
        for obj in doc.Objects:
            if obj.isDerivedFrom("Part::Feature"):
                _proof.pop((doc.Name, obj.Name), None)
                _later((doc.Name, obj.Name))

    def slotChangedObject(self, obj, prop):
        if prop == "Shape":
            key = (obj.Document.Name, obj.Name)
            _proof.pop(key, None)
            _forget(key)
            _later(key)
        elif prop in ("ScaleVector", "Scale", "ScaleList", "LinkedObject") and _solid:
            for key in list(_solid):
                _forget(key)
                _later(key)

    def slotDeletedObject(self, obj):
        key = (obj.Document.Name, obj.Name)
        _solid.discard(key)
        _ready.pop(key, None)
        _queue.pop(key, None)
        _proof.pop(key, None)
        _aside.discard(key)

    def slotDeletedDocument(self, doc):
        for held in (_solid, _ready, _queue, _proof, _aside):
            for key in [k for k in held if k[0] == doc.Name]:
                held.discard(key) if isinstance(held, set) else held.pop(key)


class _GuiHook(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP}
    HD_PROPS = {"slotChangedObject": LOOKS + ("Visibility",)}

    def slotChangedObject(self, vp, prop):
        if prop in LOOKS or prop == "Visibility":
            obj = provider_object(vp)
            if obj is None or not obj.isDerivedFrom("Part::Feature"):
                return
            key = (obj.Document.Name, obj.Name)
            if prop != "Visibility":
                _forget(key)
            _later(key)


def start():
    if _state["observers"]:
        return
    from PySide import QtCore
    app, gui = _AppHook(), _GuiHook()
    main_thread.add_app_observer(app)
    main_thread.add_gui_observer(gui)
    _state["observers"] = [app, gui]
    _state["timer"] = QtCore.QTimer()
    _state["timer"].setSingleShot(True)
    _state["timer"].timeout.connect(_turn)
    _state["poll"] = QtCore.QTimer()
    _state["poll"].setInterval(POLL_MS)
    _state["poll"].timeout.connect(_on_poll)
    _state["poll"].start()
    for doc in App.listDocuments().values():
        app.copy_restored(doc)


def stop():
    if not _state["observers"]:
        return
    main_thread.remove_app_observer(_state["observers"][0])
    main_thread.remove_gui_observer(_state["observers"][1])
    _state["observers"] = []
    for name in ("timer", "poll"):
        _state[name].stop()
        _state[name] = None
    for key in list(_solid):
        _forget(key)
    for held in _views.values():
        held.take_out("one side: the node of both sides")
    _views.clear()
    _queue.clear()
    _ready.clear()
    _proof.clear()
    _twins.clear()
    _aside.clear()


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))
    for key in list(_solid):
        _forget(key)
    if on:
        for doc in App.listDocuments().values():
            for obj in doc.Objects:
                if obj.isDerivedFrom("Part::Feature"):
                    _later((doc.Name, obj.Name))
    return bool(on)
