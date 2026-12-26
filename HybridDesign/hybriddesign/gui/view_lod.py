# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Dynamic display: every visible part tessellated for its size ON SCREEN, refined when the camera stops."""
import collections
import math
import os
import sys
import time

import FreeCAD as App
from hybriddesign import main_thread

from hybriddesign.ops import view_lod as lod

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "DynamicDisplay"
KEY_PIXEL = "DynamicDisplayPixelError"
KEY_CAP = "DynamicDisplayMaxTriangles"
KEY_PREFETCH = "DynamicDisplayPrefetch"
ENV = "HD_DYNAMIC_DISPLAY"

LISTENERS = []

POLL_MS = 100
SETTLE_MS = 300
DOC_SETTLE_MS = 700
HEALTH_MS = 2000
JOB_POLL_MS = 30

TICK_MS = 10
SLICE_MS = 8.0
WORKER_RETRY_S = 60.0
INLINE_MS = 30.0
INLINE_WORST_MS = 50.0
OVERHEAD_MS = 3.0
START_RATE = 60.0

START_BASE_MS = 6.0

MODEL_MIN_SAMPLES = 3

MAX_BASE_MS = 15.0
MAX_RATE = 4 * 60.0
RATE_MIN_TRIS = 1000


STATIC_BOX_SLACK = 1.2
INLINE_MAX_FACES = 1500


PREFETCH_DEPTH = 2
PREFETCH_SECOND_SHARE = 0.5
PREFETCH_MAX_TRIS = 1500000
PREFETCH_MAX_PART_TRIS = 120000
PREFETCH_RETRY_S = 300.0


MEMO_MAX = 4000
CAP_SLACK = 1.25
HELPER_IDLE_S = 1800.0

HELPER_NAME = "HDDynamicDisplay"

_manager = None
_helper_opening = False
_app_hook = None
_gui_hook = None


def _log(text):
    App.Console.PrintLog("[HD] dynamic display: %s\n" % text)


def enabled():
    if os.environ.get(ENV) == "0":
        return False
    return App.ParamGet(PARAM).GetBool(KEY, False)


def prefetch_enabled():
    if not enabled() or not App.ParamGet(PARAM).GetBool(KEY_PREFETCH, True):
        return False
    try:
        from hybriddesign.ops import mesh_cache
        return mesh_cache.enabled()
    except Exception:
        return False


def set_prefetch(on):
    App.ParamGet(PARAM).SetBool(KEY_PREFETCH, bool(on))
    if not on and _manager is not None:
        _manager._cancel_prefetch("zoom-ahead switched off")
    return bool(on)


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))
    sync_command()
    if _manager is not None:
        if on:
            _manager.request("switched on")
        else:
            _manager.restore_static()
    return bool(on)


def pixel_error():
    return lod.clamp_pixel_error(App.ParamGet(PARAM).GetFloat(KEY_PIXEL, lod.DEFAULT_PIXEL_ERROR))


def set_pixel_error(px):
    App.ParamGet(PARAM).SetFloat(KEY_PIXEL, lod.clamp_pixel_error(px))
    if _manager is not None:
        _manager.request("pixel error changed")


def triangle_cap():
    return max(lod.MIN_TRIANGLE_CAP, App.ParamGet(PARAM).GetInt(KEY_CAP, lod.DEFAULT_TRIANGLE_CAP))


def set_triangle_cap(n):
    App.ParamGet(PARAM).SetInt(KEY_CAP, max(lod.MIN_TRIANGLE_CAP, int(n)))
    if _manager is not None:
        _manager.request("triangle cap changed")


COMMAND = "HD_ToggleDynamicDisplay"


def sync_command():
    try:
        import FreeCADGui as Gui
        command = Gui.Command.get(COMMAND)
        for action in (command.getAction() if command is not None else []):
            if action.isCheckable() and action.isChecked() != enabled():
                action.setChecked(enabled())
    except Exception as exc:
        _log("the check mark was not synced (%s)" % exc)


def minimum_deviation():
    value = App.ParamGet("User parameter:BaseApp/Preferences/Mod/Part").GetFloat(
        "MinimumDeviation", lod.DEVIATION_MIN)
    return max(lod.DEVIATION_MIN, min(value, lod.DEVIATION_MAX))


def _coin():
    from pivy import coin
    return coin


def _ptr(node):
    try:
        return int(node.this)
    except Exception:
        return None


def read_camera(view):
    coin = _coin()
    try:
        cam = view.getCameraNode()
        if cam is None:
            return None
        kind = cam.getTypeId().getName().getString()
        ortho = "Orthographic" in kind
        rot = cam.orientation.getValue()
        direction = rot.multVec(coin.SbVec3f(0, 0, -1)).getValue()
        up = rot.multVec(coin.SbVec3f(0, 1, 0)).getValue()
        try:
            region = view.getViewer().getSoRenderManager().getViewportRegion()
            width, height = region.getViewportSizePixels().getValue()
        except Exception:
            width, height = view.getSize()
        return lod.Camera(cam.position.getValue().getValue(), direction, up, ortho,
                          height=cam.height.getValue() if ortho else None,
                          angle=None if ortho else cam.heightAngle.getValue(),
                          width_px=width, height_px=height, near=cam.nearDistance.getValue())
    except Exception as exc:
        _log("the camera was not read (%s)" % exc)
        return None


def active_3d_view():
    try:
        import FreeCADGui as Gui
        view = Gui.activeView()
        if view is None or not hasattr(view, "getCameraNode") or not hasattr(view, "getViewer"):
            return None
        return view
    except Exception:
        return None


def all_3d_views():
    out = []
    try:
        from hybriddesign.gui import viewhook
        for _name, gdoc in viewhook.gui_documents():
            if getattr(gdoc.Document, "Temporary", False):
                continue
            for view in gdoc.mdiViewsOfType("Gui::View3DInventor"):
                if hasattr(view, "getViewer"):
                    out.append(view)
    except Exception as exc:
        _log("the 3D views were not listed (%s)" % exc)
    return out


def _cpp(obj):
    for name in ("shiboken6", "shiboken2"):
        try:
            return __import__(name).getCppPointer(obj)[0]
        except Exception:
            continue
    return None


def _valid(obj):
    for name in ("shiboken6", "shiboken2"):
        try:
            return bool(__import__(name).isValid(obj))
        except Exception:
            continue
    return obj is not None


_GRAPHICS = {}
_QT = {}


def _mdi_area():
    mdi = _QT.get("mdi")
    if mdi is not None and _valid(mdi):
        return mdi
    try:
        import FreeCADGui as Gui
        from PySide import QtWidgets
        mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    except Exception:
        mdi = None
    _QT["mdi"] = mdi
    return mdi


def graphics_address(view):
    try:
        key = (_ptr(view.getViewer().getSceneGraph()), _ptr(view.getCameraNode()))
    except Exception:
        return None
    address = _GRAPHICS.get(key)
    if address is None:
        try:
            widget = view.graphicsView()
            address = _cpp(widget)
            del widget
        except Exception:
            address = None
        if address is not None:
            _GRAPHICS[key] = address
    return address


def _screen():
    from PySide import QtWidgets
    mdi = _mdi_area()
    if mdi is None:
        return None, None
    shown, known = set(), set()
    top = mdi.window()
    minimized = top is not None and top.isMinimized()
    tabbed = mdi.viewMode() == QtWidgets.QMdiArea.TabbedView
    current = mdi.currentSubWindow()
    current = _cpp(current) if current is not None else None
    subs = mdi.subWindowList()

    for widget in mdi.findChildren(QtWidgets.QGraphicsView):
        sub = next((s for s in subs if s.isAncestorOf(widget)), None)
        if sub is None:
            continue
        address = _cpp(widget)
        known.add(address)
        if sub.isMinimized() or not widget.isVisible() or widget.width() <= 0 or widget.height() <= 0:
            continue
        if tabbed and current is not None and _cpp(sub) != current:
            continue
        if not minimized and widget.visibleRegion().isEmpty():
            continue
        shown.add(address)
    return shown, known


def view_shown(view, screen=None):
    try:
        shown, known = screen if screen is not None else _screen()
        address = graphics_address(view)
        if shown is None or address is None or address not in known:
            return True
        return address in shown
    except Exception:
        return True


def visible_3d_views():
    views = all_3d_views()
    try:
        screen = _screen()
    except Exception:
        screen = (None, None)
    alive = set()
    out = []
    for view in views:
        try:
            alive.add((_ptr(view.getViewer().getSceneGraph()), _ptr(view.getCameraNode())))
        except Exception:
            continue
        if view_shown(view, screen):
            out.append(view)
    for key in [k for k in _GRAPHICS if k not in alive]:
        _GRAPHICS.pop(key, None)
    return out


def views_signature(views_cams):
    out = []
    for view, cam in views_cams:
        try:
            out.append((_ptr(view.getViewer().getSceneGraph()), _ptr(view.getCameraNode())) + cam.signature())
        except Exception:
            continue
    return tuple(sorted(out, key=repr))


def views_and_cameras(views=None):
    out = []
    for view in (visible_3d_views() if views is None else views):
        cam = read_camera(view)
        if cam is not None:
            out.append((view, cam))
    return out


OPEN_PASSES = 2
OPEN_WATCH_S = 180.0


def _open_work_done():
    try:
        from hybriddesign.gui import render_cache
        if not render_cache.queue_empty():
            return False
    except Exception:
        pass
    try:
        from hybriddesign.gui import progressive
        if progressive.refining():
            return False
    except Exception:
        pass
    return True


def _has_faces(target):
    try:
        return target is not None and target.obj.Shape.countElement("Face") > 0
    except Exception:
        return False


def rendered_shape(obj):
    try:
        import Part
        shape = Part.getShape(obj)
        if shape is not None and not shape.isNull():
            return shape
    except Exception:
        pass
    try:
        shape = obj.Shape
        return None if shape is None or shape.isNull() else shape
    except Exception:
        return None


def _signature(obj):
    from hybriddesign.gui import progressive
    try:
        return progressive.shape_signature(obj.Shape)
    except Exception:
        return None


def _extent_sum(shape):
    box = shape.BoundBox
    return max(box.XLength + box.YLength + box.ZLength, 1e-9)


def line_count(nodes):
    coin = _coin()
    lineset = nodes[3]
    if lineset is None:
        return 0
    values = coin.cast(lineset, "SoIndexedLineSet").coordIndex.getValues()
    return sum(1 for v in values if v < 0)


def path_scale(matrix):
    m = matrix.getValue()
    return max(sum(m[r][c] * m[r][c] for c in range(3)) ** 0.5 for r in range(3))


def install_arrays(target_nodes, source_nodes):
    coin = _coin()
    coords, norm, faceset, lineset, nodeset = target_nodes
    s_coords, s_norm, s_faceset, s_lineset, s_nodeset = source_nodes
    if coords is None or faceset is None or s_coords is None or s_faceset is None:
        return False
    coords.point.copyFrom(s_coords.point)
    if norm is not None and s_norm is not None:
        norm.vector.copyFrom(s_norm.vector)
    coin.cast(faceset, "SoIndexedFaceSet").coordIndex.copyFrom(
        coin.cast(s_faceset, "SoIndexedFaceSet").coordIndex)
    part, s_part = faceset.getField("partIndex"), s_faceset.getField("partIndex")
    if part is not None and s_part is not None:
        part.copyFrom(s_part)
    if lineset is not None and s_lineset is not None:
        coin.cast(lineset, "SoIndexedLineSet").coordIndex.copyFrom(
            coin.cast(s_lineset, "SoIndexedLineSet").coordIndex)
    if nodeset is not None and s_nodeset is not None:
        nodeset.startIndex = int(s_nodeset.startIndex.getValue())
        nodeset.numPoints = int(s_nodeset.numPoints.getValue())
    return True


class Helper(object):
    def __init__(self):
        self.doc = None
        self.feature = None
        self.nodes = None
        self.used_at = 0.0
        self.meshes = 0

    def alive(self):
        return self.doc_alive()

    def open(self):
        if not self.alive():
            self._open()

    def _open(self):
        import Part
        global _helper_opening
        _helper_opening = True
        try:
            self._open_document()
        finally:
            _helper_opening = False

    def _open_document(self):
        import Part
        active = App.ActiveDocument.Name if App.ActiveDocument is not None else None
        name = HELPER_NAME
        n = 1
        while name in App.listDocuments():
            n += 1
            name = "%s%d" % (HELPER_NAME, n)
        self.doc = App.newDocument(name, hidden=True, temp=True)
        try:
            self.doc.UndoMode = 0
        except Exception:
            pass
        self.feature = self.doc.addObject("Part::Feature", "Mesher")
        self.feature.Shape = Part.Shape()
        self.nodes = None
        if active and App.ActiveDocument is not None and App.ActiveDocument.Name != active \
                and active in App.listDocuments():
            App.setActiveDocument(active)

    def _feature(self):
        import Part
        if self.feature is None or self.doc.getObject(self.feature.Name) is None:
            self.feature = self.doc.addObject("Part::Feature", "Mesher")
            self.feature.Shape = Part.Shape()
            self.nodes = None
            self.meshes = 0
        return self.feature

    def release(self):
        try:
            if self.doc_alive() and self.feature is not None and self.doc.getObject(self.feature.Name) is not None:
                self.doc.removeObject(self.feature.Name)
        except Exception as exc:
            _log("the helper object was not removed (%s)" % exc)
        self.feature = None
        self.nodes = None

    def doc_alive(self):
        try:
            return self.doc is not None and App.listDocuments().get(self.doc.Name) is self.doc
        except Exception:
            return False

    def mesh(self, shape, deviation, angular):
        import Part
        from hybriddesign.gui import mesh_nodes
        if not self.doc_alive():
            self._open()
        self._feature()
        view = self.feature.ViewObject
        if view is None:
            raise RuntimeError("the helper has no view provider")
        if self.feature.Shape is not None and not self.feature.Shape.isNull():
            self.feature.Shape = Part.Shape()
        if abs(float(view.Deviation) - deviation) > 1e-12:
            view.Deviation = deviation
        if abs(float(view.AngularDeflection) - angular) > 1e-9:
            view.AngularDeflection = angular
        self.feature.Shape = shape
        if self.nodes is None:
            self.nodes = mesh_nodes.find_nodes(view)
        self.used_at = time.perf_counter()
        self.meshes += 1
        return self.nodes

    def clear(self):
        import Part
        try:
            if self.alive() and self.feature is not None and self.doc.getObject(self.feature.Name) is not None \
                    and not self.feature.Shape.isNull():
                self.feature.Shape = Part.Shape()
        except Exception as exc:
            _log("the helper was not cleared (%s)" % exc)

    def close(self):
        if self.doc is not None:
            try:
                if self.doc.Name in App.listDocuments():
                    App.closeDocument(self.doc.Name)
            except Exception as exc:
                _log("the helper document was not closed (%s)" % exc)
        self.doc = self.feature = self.nodes = None


def _copy_for_meshing(shape):
    from hybriddesign.ops import scratch
    copy = scratch.mapless(shape, copy_geometry=False)
    if copy is None:
        copy = shape.copy(False, False)
    return copy


class Target(object):
    __slots__ = ("key", "vp", "obj", "nodes", "root", "faceset", "level", "coords_id", "static",
                 "history", "radius", "extent_sum", "pending", "label", "tris", "capped_from", "capped_at",
                 "installs", "last_ms", "need", "prio", "diameter", "rate", "samples", "tau", "made",
                 "used", "lines", "faces", "refused", "edges", "worker_deaths", "sig", "sig_epoch", "inline_slow", "slow_count")

    def __init__(self, key, vp, obj, nodes, root):
        self.key = key
        self.vp = vp
        self.obj = obj
        self.nodes = nodes
        self.root = root
        self.faceset = _ptr(nodes[2])
        self.level = None
        self.coords_id = None
        self.static = None

        self.history = {}
        self.radius = 1.0
        self.extent_sum = 1.0
        self.pending = None
        self.label = getattr(obj, "Label", key[1])
        self.tris = 0
        self.capped_from = None
        self.capped_at = None
        self.installs = 0
        self.last_ms = None
        self.need = None
        self.prio = 0.0
        self.diameter = 0.0
        self.rate = None
        self.samples = []
        self.tau = None
        self.made = None
        self.used = None
        self.lines = None
        self.faces = 0
        self.edges = None
        self.refused = ""
        self.worker_deaths = 0
        self.sig = None
        self.inline_slow = False
        self.slow_count = 0
        self.sig_epoch = -1

    def coords_node_id(self):
        try:
            return int(self.nodes[0].getNodeId())
        except Exception:
            return None

    def triangles(self):
        try:
            return int(_coin().cast(self.nodes[2], "SoIndexedFaceSet").coordIndex.getNum() // 4)
        except Exception:
            return 0

    def refresh(self):
        now_id = self.coords_node_id()
        if now_id is None:
            return False
        if now_id == self.coords_id and self.static is not None:
            return True
        shape = rendered_shape(self.obj)
        if shape is None:
            return False

        box = shape.BoundBox
        self.radius = max(box.DiagonalLength / 2.0, 1e-9)
        self.extent_sum = max(box.XLength + box.YLength + box.ZLength, 1e-9)
        try:
            self.faces = int(shape.countElement("Face"))
            self.edges = int(shape.countElement("Edge"))
        except Exception:
            self.faces, self.edges = 0, None
        tris = self.triangles()
        try:
            deviation = float(self.vp.Deviation)
            angle = float(self.vp.AngularDeflection)
        except Exception:
            return False
        self.static = (lod.static_tolerance(deviation, self.extent_sum) * STATIC_BOX_SLACK, angle, tris)
        self.level = None
        self.tau = self.static[0]
        self.made = None
        self.used = (round(deviation, 9), round(angle, 6))
        self.history = {}
        self.capped_from = None
        self.capped_at = None
        self.coords_id = now_id
        self.tris = tris
        self.lines = None
        return tris > 0

    def lines_match(self, got):
        if got is None:
            return True
        if self.edges is not None and got == self.edges:
            return True
        if self.lines is None:
            try:
                self.lines = line_count(self.nodes)
            except Exception:
                return False
        return got == self.lines

    def params(self, level, extent_sum):
        if level is None:
            _tau_s, ang_s, _tris = self.static
            try:
                dev = float(self.vp.Deviation)
            except Exception:
                dev = lod.deviation_for(_tau_s / STATIC_BOX_SLACK, extent_sum, minimum_deviation())[0]
            return lod.Params(None, lod.static_tolerance(dev, extent_sum), dev, ang_s)
        return lod.params(level, self.radius, extent_sum, pixel_error(), minimum_deviation())

    def remember(self, p, tris):
        self.history[(round(p.deviation, 9), round(p.angular, 6))] = (tris, p.tau, p.angular)

    def refused_over_cap(self, level):
        self.capped_from = level + 1
        self.capped_at = (pixel_error(), triangle_cap())

    def reference(self, level):
        if self.history:
            tau = lod.params(level, self.radius, self.extent_sum, pixel_error(), minimum_deviation()).tau
            if tau > 0:
                return min(self.history.values(), key=lambda e: abs(math.log(max(e[1], 1e-12) / tau)))
        if self.static is None:
            return None
        tau_s, ang_s, tris_s = self.static
        return (tris_s, tau_s, ang_s)


class Manager(object):
    def __init__(self):
        self.targets = {}
        self.by_faceset = {}
        self.scenes = {}
        self.scene_dirty = True
        self.open_watch = None
        self.camera_sig = None
        self.moved_at = 0.0
        self.changed_at = 0.0
        self.evaluated_sig = None
        self.wanted = False
        self.work = None
        self.queue = []
        self.batch = []
        self.prepared = {}
        self.job = None
        self.job_map = {}
        self.fillers = []
        self.spent = []
        self.helper = Helper()
        self.poll = None
        self.timer = None
        self.health_at = 0.0
        self.worker_retry_at = 0.0
        self.job_polled_at = 0.0
        self.worker_skipped = False
        self.rate = START_RATE
        self.rates = []
        self.base_ms = START_BASE_MS
        self.bases = []
        self.bounds_dirty = False
        self.serial = 0
        self.stats = {"evaluations": 0, "inline": 0, "worker": 0, "worker_jobs": 0, "skipped_busy": 0,
                      "rebuilt_by_freecad": 0, "capped": 0, "rejected_over_cap": 0, "max_tick_ms": 0.0,
                      "max_inline_ms": 0.0, "dropped_stale": 0, "aborted": 0, "scans": 0, "last_eval": None,
                      "refine": 0, "coarsen": 0}
        self.ticks = []
        self.polls = 0
        self.idle_why = ""
        self.was_enabled = True
        self.log = []
        self.memo = collections.OrderedDict()

        self.aliases = {}
        self.epoch = 0
        self.cap_now = triangle_cap()
        self.view_parts = []
        self.pf_queue = []
        self.pf_prepared = {}
        self.pf_map = {}
        self.pf_job = None
        self.pf_planned = None
        self.pf_work = None
        self.pf_retry_at = 0.0
        self.memo_index = {}
        self.prepared_known = {}

    def start(self):
        from PySide import QtCore
        if self.poll is None:
            self.poll = QtCore.QTimer()
            self.poll.setInterval(POLL_MS)
            self.poll.timeout.connect(self._on_poll)
            self.poll.start()
        return self

    def stop(self):
        for t in (self.poll, self.timer):
            try:
                if t is not None:
                    t.stop()
            except Exception:
                pass
        self.poll = self.timer = None
        self.cancel_work("stopped")
        self._cancel_prefetch("dynamic display stopped")
        if self.job is not None:
            try:
                self.job.cancel("dynamic display stopped")
            except Exception:
                pass
            self.spent.append(self.job)
            self.job = None
        self._sweep()
        self.helper.close()

    def _arm(self):
        if self.timer is not None:
            if not self.timer.isActive():
                self.timer.start()
            return
        from PySide import QtCore
        self.timer = QtCore.QTimer()
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._on_tick)
        self.timer.start()

    def request(self, why=""):
        self.wanted = True
        self.changed_at = time.perf_counter() - DOC_SETTLE_MS / 1000.0
        self.scene_dirty = True

    def document_opened(self):
        self.open_watch = {"since": time.perf_counter(), "passes": 0}

    def after_open(self, now):
        watch = self.open_watch
        if watch is None:
            return False
        if watch["passes"] >= OPEN_PASSES:
            self.open_watch = None
            return False
        expired = now - watch["since"] > OPEN_WATCH_S
        if expired and watch["passes"] > 0:
            self.open_watch = None
            return False
        if not expired and not _open_work_done():
            return False
        if watch["passes"] == 1 and not sum(s.get("empty", 0) for s in self.scenes.values()):
            self.open_watch = None
            return False
        watch["passes"] += 1
        if expired:
            self.open_watch = None
        self.stats["open_passes"] = self.stats.get("open_passes", 0) + 1
        self.scene_dirty = True
        self.wanted = True
        return True

    def scene_changed(self):
        self.scene_dirty = True
        self.wanted = True
        self.changed_at = time.perf_counter()
        self.epoch += 1
        self._cancel_prefetch("document changed")

    def cancel_work(self, why):
        if self.work is not None or self.queue or self.batch or self.prepared:
            self.stats["aborted"] += 1
        self.work = None
        self.queue = []
        self.batch = []
        for wkey in list(self.prepared):
            info = self.job_map.pop(wkey, None)
            t = self.targets.get(info[0]) if info is not None else None
            if t is not None:
                t.pending = None
        self.prepared = {}

    def _on_poll(self):
        try:
            self.poll_once()
        except Exception as exc:
            _log("poll failed (%s)" % exc)

    def poll_once(self):
        self.polls += 1
        if not enabled():
            self.idle_why = "off"
            if self.was_enabled:
                self.was_enabled = False
                self.restore_static()
            return
        self.was_enabled = True
        now = time.perf_counter()
        views = views_and_cameras()
        if not views:
            self.idle_why = "no 3D view"
            return
        sig = views_signature(views)
        if sig != self.camera_sig:
            self.camera_sig = sig
            self.moved_at = now
            self._cancel_prefetch("camera moved")
            if self.work is not None or self.queue:
                self.cancel_work("camera moved")
            self.idle_why = "moving"
            return
        if self.work is not None or self.queue or self.fillers or self.batch or self.prepared:
            self.idle_why = "working"
            return
        still = (now - self.moved_at) * 1000.0 >= SETTLE_MS
        doc_quiet = (now - self.changed_at) * 1000.0 >= DOC_SETTLE_MS
        if (now - self.health_at) * 1000.0 >= HEALTH_MS:
            self.health_at = now
            if self._rebuilt():
                self.wanted = True
            if self.worker_skipped and now >= self.worker_retry_at:
                self.worker_skipped = False
                self.wanted = True
            try:
                from hybriddesign.gui import mesh_process
                if mesh_process._host is not None:
                    mesh_process._host.check()
            except Exception as exc:
                _log("the mesh worker was not checked (%s)" % exc)
        self.idle_why = "settled" if (still and doc_quiet) else ("settling" if not still else "document settling")
        if still and doc_quiet and self.open_watch is not None:
            self.after_open(now)
        if still and doc_quiet and (sig != self.evaluated_sig or self.wanted):
            self.wanted = False
            self.evaluated_sig = sig
            self._cancel_prefetch("an evaluation")
            self.work = self._evaluate(views)
            self._arm()
        if not prefetch_enabled():
            if self.pf_work is not None or self.pf_queue or self.pf_prepared or self.pf_job is not None:
                self._cancel_prefetch("zoom-ahead switched off")
        elif still and doc_quiet and self.work is None and not self.busy():
            self._plan_prefetch((sig, self.stats["refine"] + self.stats["coarsen"] + self.stats.get("static", 0),
                                 pixel_error(), triangle_cap()))
        if self.helper.doc is not None and not self.queue and self.work is None \
                and now - self.helper.used_at > HELPER_IDLE_S:
            self.helper.close()

    def _rebuilt(self):
        found = False
        for t in list(self.targets.values()):
            if t.level is not None and t.coords_node_id() != t.coords_id:
                self.stats["rebuilt_by_freecad"] += 1
                t.static = None
                found = True
        return found

    def _on_tick(self):
        from hybriddesign import kernel_gate
        if kernel_gate.in_operation():
            return
        from hybriddesign.gui import one_redraw
        if not one_redraw.hands_off() or views_signature(views_and_cameras()) != self.camera_sig:
            return
        started = time.perf_counter()
        installed = self._put_in()
        try:
            with one_redraw.changes():
                self.tick(started)
        except Exception as exc:
            _log("tick failed (%s)" % exc)
            self.cancel_work("error")
        if self._put_in() != installed:
            one_redraw.show_soon()
        ms = (time.perf_counter() - started) * 1000.0
        self.ticks.append(ms)
        if len(self.ticks) > 2000:
            del self.ticks[:1000]
        self.stats["max_tick_ms"] = max(self.stats["max_tick_ms"], ms)
        if self.work is None and not self.queue and not self.fillers and not self.batch and not self.prepared \
                and self.job is None and self.pf_job is None and not self.pf_queue and not self.pf_prepared \
                and self.pf_work is None:
            try:
                self.timer.stop()
            except Exception:
                pass
            if self.bounds_dirty:
                self.refresh_bounds()
            if self.helper.feature is not None:
                self.helper.release()
            self._sweep()
            if one_redraw.owed():
                one_redraw.show()

    def _put_in(self):
        return self.stats["refine"] + self.stats["coarsen"] + self.stats.get("static", 0)

    def tick(self, started=None):
        started = started or time.perf_counter()
        budget = SLICE_MS / 1000.0
        self.cap_now = triangle_cap()

        if self.job is not None and (not self.job.handed_over or self.fillers or self.queue or self.batch
                                     or (started - self.job_polled_at) * 1000.0 >= JOB_POLL_MS):
            t = time.perf_counter()
            self.job_polled_at = t
            self.job.poll(budget_ms=SLICE_MS - (t - started) * 1000.0)
            self._phase("job", t)
            if (time.perf_counter() - started) * 1000.0 >= SLICE_MS / 2.0:
                return

        if self.pf_job is not None and self.job is None and (
                not self.pf_job.handed_over or (started - self.job_polled_at) * 1000.0 >= JOB_POLL_MS):
            t = time.perf_counter()
            self.job_polled_at = t
            self.pf_job.poll(budget_ms=SLICE_MS - (t - started) * 1000.0)
            self._phase("prefetch_job", t)
            if (time.perf_counter() - started) * 1000.0 >= SLICE_MS / 2.0:
                return

        while self.fillers and time.perf_counter() - started < budget:
            t = time.perf_counter()
            self._drain_one()
            self._phase("filler", t)
        if time.perf_counter() - started >= budget:
            return

        while self.work is not None and time.perf_counter() - started < budget:
            t = time.perf_counter()
            try:
                next(self.work)
            except StopIteration:
                self.work = None
            self._phase("evaluate", t)
        if self.work is not None:
            return

        if self.queue and self.job is None:
            self._route_ahead()
        while self.batch and self.job is None and time.perf_counter() - started < budget:
            t = time.perf_counter()
            self._prepare_one()
            self._phase("prepare", t)
        if not self.batch and self.prepared and self.job is None:
            t = time.perf_counter()
            self._start_worker()
            self._phase("worker_start", t)

        did = bool(self.fillers) or (time.perf_counter() - started) * 1000.0 > 1.0
        while self.queue and time.perf_counter() - started < budget:
            spent = (time.perf_counter() - started) * 1000.0
            meshed = self._one(spent if did else 0.0)
            if meshed is None:
                break
            did = did or meshed
        if (self.pf_work is not None or self.pf_queue or self.pf_prepared) and self.work is None and not self.queue \
                and not self.batch and not self.prepared and self.job is None and not self.fillers:
            while self.pf_work is not None and time.perf_counter() - started < budget:
                t = time.perf_counter()
                try:
                    next(self.pf_work)
                except StopIteration:
                    self.pf_work = None
                self._phase("prefetch_plan", t)
            while self.pf_work is None and self.pf_queue and time.perf_counter() - started < budget:
                t = time.perf_counter()
                self._prefetch_prepare_one()
                self._phase("prefetch_prepare", t)
            if self.pf_work is None and not self.pf_queue and self.pf_prepared and self.pf_job is None:
                self._start_prefetch()

    def _scan_targets(self):
        from hybriddesign.gui import mesh_nodes
        import FreeCADGui as Gui
        self.stats["scans"] += 1
        found = {}
        for doc in list(App.listDocuments().values()):
            if getattr(doc, "Temporary", False):
                continue
            try:
                gdoc = Gui.getDocument(doc.Name)
            except Exception:
                gdoc = None
            if gdoc is None:
                continue
            for obj in list(doc.Objects):
                try:
                    vp = obj.ViewObject
                    if vp is None or not vp.isDerivedFrom("PartGui::ViewProviderPartExt"):
                        continue
                    root = _ptr(vp.RootNode)
                except Exception:
                    continue
                key = (doc.Name, obj.Name)
                old = self.targets.get(key)
                if old is not None and old.root == root and old.nodes[2] is not None:
                    found[key] = old
                else:
                    nodes = mesh_nodes.find_nodes(vp)
                    if nodes[0] is None or nodes[2] is None:
                        continue
                    found[key] = Target(key, vp, obj, nodes, root)
                yield
        self.targets = found
        self.by_faceset = {t.faceset: k for k, t in found.items()}

    @staticmethod
    def _search(view):
        coin = _coin()
        search = coin.SoSearchAction()
        search.setType(coin.SoType.fromName("SoBrepFaceSet"))
        search.setInterest(coin.SoSearchAction.ALL)
        search.setSearchingAll(False)
        search.apply(view.getViewer().getSceneGraph())
        return search

    @property
    def instances(self):
        return [i for scene in self.scenes.values() for i in scene["instances"]]

    def _scan_instances(self, view, search=None, root=None):
        coin = _coin()
        try:
            region = view.getViewer().getSoRenderManager().getViewportRegion()
        except Exception:
            region = coin.SbViewportRegion(*view.getSize())
        search = search or self._search(view)
        if root is None:
            root = _ptr(view.getViewer().getSceneGraph())
        paths = search.getPaths()
        count = paths.getLength()
        out = []
        empty = 0
        box_action = coin.SoGetBoundingBoxAction(region)
        matrix_action = coin.SoGetMatrixAction(region)
        for i in range(paths.getLength()):
            path = paths[i]
            key = self.by_faceset.get(_ptr(path.getTail()))
            if key is None:
                continue
            got = self._measure_path(path, box_action, matrix_action)
            if got == "empty":
                if _has_faces(self.targets.get(key)):
                    empty += 1
                continue
            if got is None:
                continue
            out.append((key,) + got)
            if i % 16 == 15:
                yield
        self.scenes[root] = {"paths": count, "instances": out, "empty": empty}

    def _measure_path(self, path, box_action, matrix_action):
        box_action.apply(path)
        box = box_action.getBoundingBox()
        if box.isEmpty():
            return "empty"
        lo = box.getMin().getValue()
        hi = box.getMax().getValue()
        center = tuple((a + b) / 2.0 for a, b in zip(lo, hi))
        radius = 0.5 * sum((b - a) ** 2 for a, b in zip(lo, hi)) ** 0.5
        matrix_action.apply(path)
        matrix = matrix_action.getMatrix()
        det = abs(matrix.det3())
        if not 1e-9 < det < 1e9:
            self.stats["degenerate_paths"] = self.stats.get("degenerate_paths", 0) + 1
            return None
        return center, radius, path_scale(matrix)

    def _evaluate(self, views, cam=None):
        if cam is not None:
            views = [(views, cam)]
        t0 = time.perf_counter()

        read = []
        for view, cam in views:
            try:
                read.append((view, cam, _ptr(view.getViewer().getSceneGraph())))
            except Exception:
                continue
        stale = []
        roots = set()
        for view, _cam, root in read:
            if root in roots:
                continue
            roots.add(root)
            try:
                search = self._search(view)
            except Exception:
                continue
            known = self.scenes.get(root)
            if self.scene_dirty or known is None or search.getPaths().getLength() != known["paths"]:
                stale.append((view, search, root))
            yield
        for root in [r for r in self.scenes if r not in roots]:
            self.scenes.pop(root, None)
        if stale:
            for _ in self._scan_targets():
                yield
            for view, search, root in stale:
                try:
                    for _ in self._scan_instances(view, search, root):
                        yield
                except Exception as exc:
                    _log("a view was not read (%s)" % exc)
        self.scene_dirty = False
        eps = pixel_error()
        cap = triangle_cap()
        need, prio, diam = {}, {}, {}
        n = 0
        for view, cam, root in read:
            scene = self.scenes.get(root)
            for key, center, radius, scale in (scene["instances"] if scene else ()):
                n += 1
                if n % 64 == 0:
                    yield
                if not lod.in_view(cam, center, radius):
                    continue
                pixel = lod.pixel_size(cam, center, radius)
                local = pixel / max(scale, 1e-12)
                if key not in need or local < need[key]:
                    need[key] = local
                d = 2.0 * radius / pixel
                p = lod.priority(d, lod.centrality(cam, center))
                if p > prio.get(key, -1.0):
                    prio[key] = p
                    diam[key] = d
        self.view_parts = sorted(need, key=lambda k: -prio.get(k, 0.0))
        busy = self._busy_sets()
        jobs = []
        for n, (key, pixel) in enumerate(need.items()):
            if n:
                yield
            t = self.targets.get(key)
            if t is None:
                continue
            if key in busy:
                self.stats["skipped_busy"] += 1
                continue
            if not t.refresh():
                continue
            if t.refused:
                continue
            t.need = lod.level_for(pixel)
            t.prio = prio.get(key, 0.0)
            t.diameter = diam.get(key, 0.0)
            min_dev = minimum_deviation()
            if t.capped_from is not None and t.capped_at != (eps, cap):
                t.capped_from = None
            decided = self.level_for_need(t, t.need, eps, cap, min_dev)
            if decided is None:
                continue
            target, predicted, was_capped, ref = decided
            if was_capped:
                self.stats["capped"] += 1
            if target == t.pending:
                continue
            q = lod.params(target, t.radius, t.extent_sum, eps, min_dev)
            if t.used is not None and (round(q.deviation, 9), round(q.angular, 6)) == t.used:
                continue
            refine = q.tau < t.tau
            if os.environ.get("HD_DYNLOD_TRACE"):
                _log("trace %s: need %s level %s static %s capped_from %s -> %s (cap %s predicted %s extent %s "
                     "radius %s eps %s min_dev %s)" % (t.label, t.need, t.level, t.static, t.capped_from, target,
                                                       cap, predicted, t.extent_sum, t.radius, eps, min_dev))
            likely = lod.predict_triangles_likely(ref[0], ref[1], ref[2], q.tau, q.angular)
            jobs.append(((1e9 if refine else 0.0) + t.prio, key, target, (predicted, likely)))
        jobs.sort(key=lambda j: -j[0])
        self.queue = [(k, l, p) for _pr, k, l, p in jobs]
        self.stats["evaluations"] += 1
        if self.queue:
            _log("evaluation %d over %d view(s): %s" % (self.stats["evaluations"], len(views), ", ".join(
                "%s %s" % (self.targets[k].label if k in self.targets else k[1], l) for k, l, _p in self.queue[:12])))
        self.stats["last_eval"] = {"ms": round((time.perf_counter() - t0) * 1000.0, 1),
                                   "instances": len(self.instances), "views": len(views),
                                   "visible_parts": len(need),
                                   "queued": len(self.queue), "busy": len(busy),
                                   "busy_keys": sorted("%s/%s" % k for k in busy)[:12]}

    @staticmethod
    def level_for_need(t, need, eps, cap, min_dev):
        if t.level is None:
            tau_s, ang_s, tris_s = t.static
            target = lod.decide_from_static(need, tau_s, ang_s, t.radius, t.extent_sum, tris_s, eps, min_dev)
        else:
            target = lod.decide(lod.level_of_tolerance(t.tau, eps), need)
            if target is None and t.made is not None and t.made[1] != cap and t.tris > cap * CAP_SLACK:
                target = t.level
        if target is None:
            return None
        if t.capped_from is not None and target < t.capped_from:
            target = t.capped_from
        ref = t.reference(target)
        capped, predicted = lod.cap_level(target, t.radius, t.extent_sum, ref, cap, eps, min_dev)
        return capped, predicted, capped != target, ref

    def resting_params(self, key, view):
        t = self.targets.get(key)
        if t is None:
            from hybriddesign.gui import mesh_nodes
            try:
                obj = App.getDocument(key[0]).getObject(key[1])
                vp = obj.ViewObject
                nodes = mesh_nodes.find_nodes(vp)
                if nodes[0] is None or nodes[2] is None:
                    return None
                t = Target(key, vp, obj, nodes, _ptr(vp.RootNode))
            except Exception:
                return None
        if not t.refresh() or t.refused:
            return None
        cam = read_camera(view)
        if cam is None:
            return None
        try:
            scene = self.scenes.get(_ptr(view.getViewer().getSceneGraph()))
        except Exception:
            scene = None
        places = [(c, r, s) for k, c, r, s in scene["instances"] if k == key] if scene else []
        if not places:
            coin = _coin()
            try:
                region = view.getViewer().getSoRenderManager().getViewportRegion()
                box_action = coin.SoGetBoundingBoxAction(region)
                matrix_action = coin.SoGetMatrixAction(region)
                paths = self._search(view).getPaths()
                for i in range(paths.getLength()):
                    if _ptr(paths[i].getTail()) != t.faceset:
                        continue
                    got = self._measure_path(paths[i], box_action, matrix_action)
                    if got not in (None, "empty"):
                        places.append(got)
            except Exception:
                return None
        pixel = None
        for center, radius, scale in places:
            if not lod.in_view(cam, center, radius):
                continue
            local = lod.pixel_size(cam, center, radius) / max(scale, 1e-12)
            pixel = local if pixel is None else min(pixel, local)
        if pixel is None:
            return None
        eps, cap, min_dev = pixel_error(), triangle_cap(), minimum_deviation()
        decided = self.level_for_need(t, lod.level_for(pixel), eps, cap, min_dev)
        level = t.level if decided is None else decided[0]
        if level is None:
            p = t.params(None, t.extent_sum)
        else:
            p = lod.params(level, t.radius, t.extent_sum, eps, min_dev)
        return float(p.tau), float(p.angular)

    def _busy_sets(self):
        busy = set()
        docs = set(k[0] for k in self.targets)
        for doc_name in docs:
            try:
                from hybriddesign.gui import progressive
                s = progressive.session(doc_name)
                if s is not None:
                    job = getattr(s, "job", None)
                    if job is not None and not job.finished:
                        for name in list(getattr(job, "parts", {})):
                            busy.add((doc_name, name))
                    for name in list(s.unrestored()):
                        busy.add((doc_name, name))
                for d, name, _e, _l in progressive.owed(doc_name):
                    busy.add((d, name))
            except Exception:
                pass
            try:
                from hybriddesign.gui import edit_mesh
                s = edit_mesh.session(doc_name)
                if s is not None:
                    for name in list(s.lowered) + list(s.stale):
                        busy.add((doc_name, name))
            except Exception:
                pass
            try:
                import FreeCADGui as Gui
                vp = Gui.getDocument(doc_name).getInEdit()
                if vp is not None:
                    busy.add((doc_name, vp.Object.Name))
            except Exception:
                pass
        return busy

    def _worker_bound(self, t, upper, likely):
        return (self.expected_ms(likely, t) > INLINE_MS or self.expected_ms(upper, t) > INLINE_WORST_MS
                or t.faces > INLINE_MAX_FACES or t.inline_slow)

    def _to_worker(self, t, level, upper, likely):
        return self._worker_bound(t, upper, likely) or (self.expected_ms(likely, t) > INLINE_MS / 2.0
                                                         and self._cached(t, level) is not None)

    def _route_ahead(self):
        keep = []
        for item in self.queue:
            key, level, (upper, likely) = item
            t = self.targets.get(key)
            if t is None or not self._to_worker(t, level, upper, likely):
                keep.append(item)
                continue
            if time.perf_counter() < self.worker_retry_at and self._cached(t, level) is None:
                self.stats["worker_unavailable"] = self.stats.get("worker_unavailable", 0) + 1
                self.worker_skipped = True
                continue
            self.batch.append((key, level))
        self.queue = keep

    def _one(self, spent_ms):
        key, level, (upper, likely) = self.queue[0]
        t = self.targets.get(key)
        if t is None:
            self.queue.pop(0)
            return False

        expected = self.expected_ms(likely, t)
        if self._to_worker(t, level, upper, likely):
            self.queue.pop(0)
            if time.perf_counter() < self.worker_retry_at:
                self.stats["worker_unavailable"] = self.stats.get("worker_unavailable", 0) + 1
                self.worker_skipped = True
                return False
            self.batch.append((key, level))
            return False
        if spent_ms > 0.0 and spent_ms + expected > max(SLICE_MS, INLINE_MS / 2.0):
            return None
        if not self.helper.alive():
            started = time.perf_counter()
            self.helper.open()
            self._phase("helper_open", started)
            return True
        self.queue.pop(0)
        started = time.perf_counter()
        self._mesh_inline(t, level)
        self._phase("inline", started)
        return True

    def _phase(self, name, started, ended=None):
        ms = ((ended or time.perf_counter()) - started) * 1000.0
        key = "max_%s_ms" % name
        if ms > self.stats.get(key, 0.0):
            self.stats[key] = round(ms, 2)
            if ms > 50.0:
                self._note("%s step took %.1f ms" % (name, ms))

    def expected_ms(self, predicted, target=None):
        rate = target.rate if target is not None and len(target.samples) >= 3 else self.rate
        return self.base_ms + OVERHEAD_MS + float(predicted or 1.0) / max(rate, 1e-3)

    def _mesh_inline(self, t, level):
        if t.coords_node_id() != t.coords_id:
            self.stats["dropped_stale"] += 1
            return False
        shape = rendered_shape(t.obj)
        if shape is None:
            return False
        first = not self.helper.alive()
        if first:
            self.helper.open()
        started = time.perf_counter()
        copy = _copy_for_meshing(shape)
        p = t.params(level, _extent_sum(copy))
        copied = time.perf_counter()
        try:
            nodes = self.helper.mesh(copy, p.deviation, p.angular)
            tris = int(_coin().cast(nodes[2], "SoIndexedFaceSet").coordIndex.getNum() // 4)
            meshed = time.perf_counter()
            self._phase("inline_copy", started, copied)
            self._phase("inline_mesh", copied, meshed)
            if level is not None and tris > triangle_cap() * CAP_SLACK:
                t.remember(p, tris)
                t.refused_over_cap(level)
                self.stats["rejected_over_cap"] += 1
                self._note("%s: %d triangles at level %d is over the cap" % (t.label, tris, level))
                return False
            if tris <= 0:
                return False
            got = line_count(nodes)
            if not t.lines_match(got):
                self._refuse(t, "its edge lines differ from the drawn mesh (%s against %s)" % (got, t.lines))
                return False
            installing = time.perf_counter()
            install_arrays(t.nodes, nodes)
            self._phase("inline_install", installing)
        finally:
            clearing = time.perf_counter()
            self.helper.clear()
            self._phase("inline_clear", clearing)
        ms = (time.perf_counter() - started) * 1000.0
        mesh_ms = (meshed - started) * 1000.0
        if mesh_ms > 1.0 and not first and self.helper.meshes > 1:
            self._learn(t, tris, mesh_ms)
        if ms > INLINE_WORST_MS and not first and self.helper.meshes > 1:
            t.slow_count += 1
        if t.slow_count >= 2 and not t.inline_slow:
            t.inline_slow = True
            self._note("%s: an inline mesh took %.1f ms (%d triangles, %d faces): the worker meshes it from now"
                       % (t.label, ms, tris, t.faces))
        self._installed(t, level, tris, ms, "inline", p)
        self.stats["inline"] += 1
        self.stats["max_inline_ms"] = max(self.stats["max_inline_ms"], ms)
        return True

    def _learn(self, t, tris, mesh_ms):
        if tris < RATE_MIN_TRIS:
            self.bases.append(mesh_ms)
            del self.bases[:-21]
            if len(self.bases) >= MODEL_MIN_SAMPLES:
                self.base_ms = min(sorted(self.bases)[len(self.bases) // 2], MAX_BASE_MS)
            return

        sample = min(tris / max(mesh_ms - min(self.base_ms, mesh_ms / 2.0), 0.5), MAX_RATE)
        self.rates.append(sample)
        del self.rates[:-21]
        if len(self.rates) >= MODEL_MIN_SAMPLES:
            self.rate = sorted(self.rates)[len(self.rates) // 2]
        if t is not None:
            t.samples = (t.samples + [sample])[-5:]
            t.rate = sorted(t.samples)[len(t.samples) // 2]

    def _refuse(self, t, why):
        t.refused = why
        self.stats["refused"] = self.stats.get("refused", 0) + 1
        self._note("%s: left at its own quality: %s" % (t.label, why))

    def _installed(self, t, level, tris, ms, how, p):
        was = t.level
        t.level = level
        t.tris = tris
        t.tau = p.tau
        t.used = (round(p.deviation, 9), round(p.angular, 6))
        t.made = None if level is None else (pixel_error(), triangle_cap())
        if level is not None:
            t.remember(p, tris)
        t.coords_id = t.coords_node_id()
        t.installs += 1
        t.last_ms = round(ms, 2)
        self.bounds_dirty = True
        if level is None:
            self.stats["static"] = self.stats.get("static", 0) + 1
        else:
            refine = (was is None and t.need is not None and level <= t.need) or                 (was is not None and level < was)
            self.stats["refine" if refine else "coarsen"] += 1
        self._note("%s: level %s -> %s, %d triangles, %.1f ms (%s)" % (t.label, was, level, tris, ms, how))
        self._render_cache(t, tris)
        for listener in list(LISTENERS):
            try:
                listener(t.key)
            except Exception as exc:
                _log("a listener of installed meshes failed (%s)" % exc)

    def _render_cache(self, t, tris):
        try:
            from hybriddesign.gui import render_cache
            if not render_cache.installed() or not render_cache.enabled():
                return
            limit = render_cache.max_triangles()
            if limit and tris > limit:
                render_cache.pin(t.vp, render_cache.AUTO, t.key)
                seen, stack = set(), list(render_cache.holders_of(t.obj))
                while stack and len(seen) < 512:
                    holder = stack.pop()
                    try:
                        hkey = (holder.Document.Name, holder.Name)
                    except Exception:
                        continue
                    if hkey in seen:
                        continue
                    seen.add(hkey)
                    render_cache.pin(holder.ViewObject, render_cache.AUTO, hkey)
                    stack.extend(render_cache.holders_of(holder))
            render_cache.recount_later(t.key)
            self.stats["render_cache_counts"] = self.stats.get("render_cache_counts", 0) + 1
        except Exception as exc:
            _log("the render cache was not told about %s (%s)" % (t.label, exc))

    def refresh_bounds(self):
        self.bounds_dirty = False
        started = time.perf_counter()
        coin = _coin()
        for view in all_3d_views():
            try:
                try:
                    region = view.getViewer().getSoRenderManager().getViewportRegion()
                except Exception:
                    region = coin.SbViewportRegion(*view.getSize())
                coin.SoGetBoundingBoxAction(region).apply(view.getViewer().getSceneGraph())
            except Exception as exc:
                _log("the scene's bounding boxes were not refreshed (%s)" % exc)
        ms = (time.perf_counter() - started) * 1000.0
        self.stats["bounds_ms_max"] = max(self.stats.get("bounds_ms_max", 0.0), ms)
        return ms

    def _note(self, text):
        self.log.append((round(time.perf_counter(), 3), text))
        if len(self.log) > 400:
            del self.log[:200]
        _log(text)

    def _prepare_one(self):
        key, level = self.batch.pop(0)
        t = self.targets.get(key)
        if t is None:
            return
        shape = rendered_shape(t.obj)
        if shape is None:
            return
        p = t.params(level, _extent_sum(shape))
        self.serial += 1
        wkey = "p%d" % self.serial
        signature = self.signature(t)
        self.prepared[wkey] = (shape, p)
        self.job_map[wkey] = (key, level, p, signature, t.coords_id)
        known = self._memo_get(self._memo_key(t, p, signature)) if level is not None else None
        if known is not None:
            self.prepared_known[wkey] = known
        t.pending = level

    def _start_worker(self):
        from hybriddesign.gui import mesh_process
        parts, shapes, order = {}, {}, []
        for wkey, (shape, p) in self.prepared.items():
            parts[wkey] = {"deviation": p.deviation, "angular": p.angular}
            shapes[wkey] = shape
            order.append(wkey)
        self.prepared = {}
        known = dict((w, self.prepared_known.pop(w)) for w in list(self.prepared_known) if w in parts)
        self.prepared_known = {}
        if not parts:
            return
        self._cancel_prefetch("a refine")
        self.stats["worker_jobs"] += 1
        self._note("worker: %d part(s)" % len(parts))

        self.job = mesh_process.build(parts, shapes, persistent=True, on_part=self._on_worker_part,
                                      on_done=self._on_worker_done, order=order, driven=True, known=known)

    def _on_worker_part(self, wkey):
        from hybriddesign.gui import mesh_nodes, progressive
        info = self.job_map.pop(wkey, None)
        job = self.job
        if info is None or job is None:
            return
        key, level, p, signature, coords_id = info
        t = self.targets.get(key)
        path = job.take(wkey)
        if t is None or path is None:
            return
        if level is not None:
            self._memo_put(self._memo_key(t, p, signature), job.keys.get(wkey))
        t.pending = None
        if t.coords_node_id() != coords_id:
            self.stats["dropped_stale"] += 1
            self._note("%s: dropped, FreeCAD meshed it again meanwhile" % t.label)
            return
        if self.signature(t) != signature:
            self.stats["dropped_stale"] += 1
            self._note("%s: dropped, its shape changed meanwhile" % t.label)
            return
        if level is not None and not enabled():
            return

        self.fillers.append((key, level, 0, time.perf_counter(), path, coords_id, signature, p))
        self._arm()

    def _load_arrival(self):
        from hybriddesign.gui import mesh_nodes
        key, level, _tris, since, path, coords_id, signature, p = self.fillers[0]
        t = self.targets.get(key)
        try:
            data = mesh_nodes.load(path)
            index = data.get("i")
            tris = 0 if index is None else int(len(index) // 4)
            edges = data.get("e")
            lines = None if edges is None else int((edges < 0).sum())
        except Exception as exc:
            self.fillers.pop(0)
            self.wanted = True
            _log("the mesh of %s was not read (%s)" % (t.label if t is not None else key[1], exc))
            return
        if not t.lines_match(lines):
            self.fillers.pop(0)
            self._refuse(t, "its edge lines differ from the drawn mesh (%s, worker %s)" % (t.lines, lines))
            return
        if level is not None and tris > triangle_cap() * CAP_SLACK:
            self.fillers.pop(0)
            t.remember(p, tris)
            t.refused_over_cap(level)
            self.stats["rejected_over_cap"] += 1
            self.wanted = True
            return
        self.fillers[0] = (key, level, tris, since, mesh_nodes.Filler(t.vp, data, slice_ms=SLICE_MS), coords_id,
                           signature, p)

    def signature(self, t):
        if t.sig_epoch != self.epoch:
            t.sig = _signature(t.obj)
            t.sig_epoch = self.epoch
        return t.sig

    def _memo_key(self, t, p, signature=None):
        signature = signature if signature is not None else self.signature(t)
        if signature is None or p is None:
            return None
        alias = self.aliases.get(t.key)
        if alias is not None and alias[1] == signature:
            return (alias[0], alias[2], round(p.deviation, 9), round(p.angular, 6))
        return (t.key, signature, round(p.deviation, 9), round(p.angular, 6))

    def alias(self, copy_key, original_key, copy_signature, original_signature):
        if copy_signature is None or original_signature is None:
            return False
        self.aliases[copy_key] = (original_key, copy_signature, original_signature)
        return True

    def _memo_get(self, mk):
        if mk is None:
            return None
        ck = self.memo.get(mk)
        if not ck:
            return None
        try:
            from hybriddesign.ops import mesh_cache
            if mesh_cache.enabled() and os.path.isfile(mesh_cache.path_for(ck)):
                return ck
        except Exception:
            pass
        self.memo.pop(mk, None)
        return None

    def _memo_put(self, mk, ck):
        if mk is None or not ck:
            return
        self.memo[mk] = ck
        self.memo.move_to_end(mk)
        self.memo_index.setdefault(mk[0], set()).add(mk)
        while len(self.memo) > MEMO_MAX:
            old, _ck = self.memo.popitem(last=False)
            self.memo_index.get(old[0], set()).discard(old)

    def drop_memo(self, key):
        for mk in self.memo_index.pop(key, ()):
            self.memo.pop(mk, None)
        self.aliases.pop(key, None)

    def _has_memo_candidates(self, key):
        if self.memo_index.get(key):
            return True
        alias = self.aliases.get(key)
        return bool(alias is not None and self.memo_index.get(alias[0]))

    def _cached(self, t, level):
        if level is None or t.static is None or not self._has_memo_candidates(t.key):
            return None
        try:
            return self._memo_get(self._memo_key(t, t.params(level, t.extent_sum)))
        except Exception:
            return None

    def _plan_prefetch(self, planned_for):
        if planned_for == self.pf_planned or self.pf_work is not None or self.pf_job is not None or self.pf_queue \
                or self.pf_prepared:
            return
        now = time.perf_counter()
        if not prefetch_enabled() or now < self.worker_retry_at or now < self.pf_retry_at:
            return
        if not _worker_alive():
            return
        self.pf_planned = planned_for
        self.pf_work = self._plan_steps()
        self._arm()

    def _plan_steps(self):
        cap, eps, min_dev = triangle_cap(), pixel_error(), minimum_deviation()
        parts = [k for k in self.view_parts if k in self.targets]
        second = set(parts[:max(1, int(len(parts) * PREFETCH_SECOND_SHARE))])
        busy = self._busy_sets()
        plan, seen, total = [], set(), 0.0
        for depth in range(1, PREFETCH_DEPTH + 1):
            for key in parts:
                yield
                if depth > 1 and key not in second:
                    continue
                t = self.targets.get(key)
                if t is None or key in busy:
                    continue
                base = t.level if t.level is not None else t.need
                if base is None or t.refused or t.pending is not None or t.static is None or t.worker_deaths:
                    continue
                level = base - depth
                if t.capped_from is not None and level < t.capped_from:
                    continue
                try:
                    capped, predicted = lod.cap_level(level, t.radius, t.extent_sum, t.reference(level), cap, eps,
                                                      min_dev)
                    p = t.params(level, t.extent_sum)
                except Exception:
                    continue
                if capped != level or predicted is None or predicted > PREFETCH_MAX_PART_TRIS:
                    continue
                q = (key, round(p.deviation, 9), round(p.angular, 6))
                if q in seen or (t.used is not None and q[1:] == t.used):
                    continue
                seen.add(q)
                if self._has_memo_candidates(key) and self._memo_get(self._memo_key(t, p)) is not None:
                    continue
                if total + predicted > PREFETCH_MAX_TRIS:
                    continue
                total += predicted
                plan.append((key, level))
        self.pf_queue = plan
        if plan:
            self.stats["prefetch_planned"] = self.stats.get("prefetch_planned", 0) + len(plan)
            self._note("zoom-ahead: %d part level(s), ~%d triangles" % (len(plan), total))

    def _prefetch_prepare_one(self):
        key, level = self.pf_queue.pop(0)
        t = self.targets.get(key)
        if t is None:
            return
        shape = rendered_shape(t.obj)
        if shape is None:
            return
        p = t.params(level, _extent_sum(shape))
        self.serial += 1
        wkey = "f%d" % self.serial
        self.pf_prepared[wkey] = (shape, p)
        self.pf_map[wkey] = (key, level, p, self.signature(t))

    def _start_prefetch(self):
        from hybriddesign.gui import mesh_process
        parts, shapes, order = {}, {}, []
        for wkey, (shape, p) in self.pf_prepared.items():
            parts[wkey] = {"deviation": p.deviation, "angular": p.angular}
            shapes[wkey] = shape
            order.append(wkey)
        self.pf_prepared = {}
        if not parts:
            return
        self.stats["prefetch_jobs"] = self.stats.get("prefetch_jobs", 0) + 1
        self.pf_job = mesh_process.build(parts, shapes, persistent=True, on_part=self._on_prefetch_part,
                                         on_done=self._on_prefetch_done, order=order, driven=True)

    def _on_prefetch_part(self, wkey):
        info = self.pf_map.pop(wkey, None)
        job = self.pf_job
        if info is None or job is None:
            return
        job.take(wkey)
        key, level, p, signature = info
        t = self.targets.get(key)
        if t is not None:
            self._memo_put(self._memo_key(t, p, signature), job.keys.get(wkey))
        self.stats["prefetched"] = self.stats.get("prefetched", 0) + 1

    def _on_prefetch_done(self, result):
        if self.pf_job is not None:
            self.spent.append(self.pf_job)
        self.pf_job = None
        crashed = result.get("crashed_on")
        if crashed in self.pf_map:
            t = self.targets.get(self.pf_map[crashed][0])
            if t is not None:
                t.worker_deaths += 1
        self.pf_map = {}
        if result.get("error") and (not result.get("killed") or result.get("hung")):
            self.pf_retry_at = time.perf_counter() + PREFETCH_RETRY_S
            self.stats["prefetch_failed"] = self.stats.get("prefetch_failed", 0) + 1
            _log("zoom-ahead worker: %s - no zoom-ahead for %.0f s" % (result["error"], PREFETCH_RETRY_S))
        self._arm()

    def _cancel_prefetch(self, why):
        if self.pf_queue or self.pf_prepared or self.pf_job is not None or self.pf_work is not None:
            self.stats["prefetch_cancelled"] = self.stats.get("prefetch_cancelled", 0) + 1
        self.pf_queue = []
        self.pf_prepared = {}
        self.pf_work = None
        if self.pf_job is not None:
            try:
                self.pf_job.cancel(why)
            except Exception:
                pass
            if self.pf_job is not None:
                self.spent.append(self.pf_job)
                self.pf_job = None
        self.pf_map = {}
        self.pf_planned = None

    def _on_worker_done(self, result):
        if self.job is not None:
            self.spent.append(self.job)
        self.job = None
        crashed = result.get("crashed_on")
        for wkey in list(self.job_map):
            key = self.job_map.pop(wkey)[0]
            t = self.targets.get(key)
            if t is None:
                continue
            t.pending = None
            if wkey == crashed:
                t.worker_deaths += 1
                if t.worker_deaths >= 2:
                    self._refuse(t, "the mesh worker ended twice while meshing it")
        if result.get("pending") and not result.get("error"):
            _log("worker job ended with %d part(s) not delivered: %s (worker log %s)"
                 % (len(result["pending"]), ", ".join(result["pending"][:8]), result.get("records")))
        if result.get("error"):
            _log("worker: %s" % result["error"])
            if result.get("killed") and not result.get("hung"):
                pass
            elif result.get("pid") is None:
                self.stats["worker_failures"] = self.stats.get("worker_failures", 0) + 1
                self.worker_retry_at = time.perf_counter() + WORKER_RETRY_S
                self.worker_skipped = True
            elif crashed or result.get("hung") or not result.get("killed"):
                self.stats["worker_failures"] = self.stats.get("worker_failures", 0) + 1
                self.wanted = True
        self._arm()

    def _drain_one(self):
        key, level, tris, since, filler, coords_id, signature, p = self.fillers[0]
        t = self.targets.get(key)
        stale = t is None or t.coords_node_id() != coords_id or self.signature(t) != signature
        if stale or (level is not None and not enabled()):
            self.fillers.pop(0)
            self.stats["dropped_stale"] += 1
            if t is not None:
                self._note("%s: a worker mesh was dropped before its install (%s)"
                           % (t.label, "the part changed" if stale else "switched off"))
            return
        if isinstance(filler, str):
            self._load_arrival()
            return
        if level is not None and tris > self.cap_now * CAP_SLACK:
            self.fillers.pop(0)
            t.remember(p, tris)
            t.refused_over_cap(level)
            self.stats["rejected_over_cap"] += 1
            self.wanted = True
            return
        if filler.step():
            self.fillers.pop(0)
            if filler.ok:
                self._installed(t, level, tris, (time.perf_counter() - since) * 1000.0, "worker", p)
                self.stats["worker"] += 1

    def _sweep(self):
        if self.fillers:
            return
        keep = []
        for job in self.spent:
            try:
                if job.cleanup() is False:
                    keep.append(job)
            except Exception as exc:
                _log("a worker job was not cleaned up (%s)" % exc)
        self.spent = keep

    def restore_static(self):
        self.cancel_work("switched off")
        self._cancel_prefetch("dynamic display switched off")

        if self.job is not None:
            try:
                self.job.cancel("dynamic display switched off")
            except Exception:
                pass
            self.spent.append(self.job)
            self.job = None
        for wkey in list(self.job_map):
            info = self.job_map.pop(wkey)
            t = self.targets.get(info[0])
            if t is not None:
                t.pending = None
        self.fillers = []
        jobs = []
        for t in list(self.targets.values()):
            if t.level is None or t.static is None or t.coords_node_id() != t.coords_id:
                continue
            jobs.append((t.prio, t.key, None, (float(t.static[2]), float(t.static[2]))))
        jobs.sort(key=lambda j: -j[0])
        self.queue = [(k, l, p) for _pr, k, l, p in jobs]
        if self.queue:
            self._arm()
        self._note("switched off: %d part(s) to be given their own mesh back" % len(self.queue))
        return len(self.queue)

    def forget_document(self, doc_name):
        self._cancel_prefetch("a document closed")
        for key in [k for k in self.memo_index if k[0] == doc_name]:
            self.drop_memo(key)
        for key in [k for k in self.targets if k[0] == doc_name]:
            self.targets.pop(key, None)
        self.by_faceset = {t.faceset: k for k, t in self.targets.items()}
        for scene in self.scenes.values():
            scene["instances"] = [i for i in scene["instances"] if i[0][0] != doc_name]
        self.queue = [q for q in self.queue if q[0][0] != doc_name]
        self.batch = [b for b in self.batch if b[0][0] != doc_name]
        for wkey in [w for w, info in self.job_map.items() if info[0][0] == doc_name]:
            self.prepared.pop(wkey, None)
        self.fillers = [f for f in self.fillers if f[0][0] != doc_name]
        for wkey in [w for w, info in self.job_map.items() if info[0][0] == doc_name]:
            self.job_map.pop(wkey, None)
            if self.job is not None:
                try:
                    self.job.drop([wkey])
                except Exception:
                    pass
        self.work = None
        self.scene_changed()

    def forget_object(self, doc_name, name):
        key = (doc_name, name)
        self.drop_memo(key)
        t = self.targets.pop(key, None)
        if t is not None:
            self.by_faceset.pop(t.faceset, None)
        self.queue = [q for q in self.queue if q[0] != key]
        self.batch = [b for b in self.batch if b[0] != key]
        for wkey in [w for w, info in self.job_map.items() if info[0] == key]:
            self.prepared.pop(wkey, None)
        self.fillers = [f for f in self.fillers if f[0] != key]
        for scene in self.scenes.values():
            scene["instances"] = [i for i in scene["instances"] if i[0] != key]
        self.work = None
        self.scene_changed()

    def run_now(self, timeout_s=60.0, view=None):
        from PySide import QtCore, QtWidgets
        views = views_and_cameras(None if view is None else [view])
        if not views:
            return self.report()
        self.cancel_work("run_now")

        self.camera_sig = views_signature(views_and_cameras())
        self.evaluated_sig = self.camera_sig
        self.moved_at = 0.0
        self.work = self._evaluate(views)
        self._arm()
        app = QtWidgets.QApplication.instance()
        end = time.perf_counter() + timeout_s
        while time.perf_counter() < end:
            app.processEvents(QtCore.QEventLoop.AllEvents, 20)
            if not self.busy():
                break
            time.sleep(0.002)
        return self.report()

    def busy(self):
        return bool(self.work is not None or self.queue or self.batch or self.prepared or self.job is not None
                    or self.fillers)

    def drawn_triangles(self):
        return sum(t.triangles() for t in self.targets.values())

    def report(self):
        levels = {}
        for t in self.targets.values():
            levels[str(t.level)] = levels.get(str(t.level), 0) + 1
        ticks = sorted(self.ticks)
        return {"enabled": enabled(), "pixel_error": pixel_error(), "cap": triangle_cap(),
                "targets": len(self.targets), "instances": len(self.instances), "levels": levels,
                "worker": _worker_report(),
                "rate_tris_per_ms": round(self.rate, 1), "base_ms": round(self.base_ms, 2),
                "prefetch": {"enabled": prefetch_enabled(), "queued": len(self.pf_queue), "job": self.pf_job is not None,
                             "memo": len(self.memo)}, "stats": dict(self.stats),
                "tick_ms_p50": ticks[len(ticks) // 2] if ticks else None,
                "tick_ms_max": ticks[-1] if ticks else None, "ticks": len(ticks),
                "helper_open": self.helper.doc is not None, "busy": self.busy(),
                "polls": self.polls, "idle_why": self.idle_why, "poll_active": bool(self.poll is not None and self.poll.isActive()),
                "recent": self.log[-30:]}

    def parts(self):
        return [{"key": "%s/%s" % t.key, "label": t.label, "level": t.level, "need": t.need,
                 "tris": t.tris, "static": t.static, "installs": t.installs, "last_ms": t.last_ms,
                 "diameter_px": round(t.diameter, 1), "radius": round(t.radius, 3)}
                for t in self.targets.values()]


def _worker_alive():
    try:
        from hybriddesign.gui import mesh_process
        return mesh_process._host is not None and mesh_process._host.alive()
    except Exception:
        return False


def _worker_report():
    try:
        from hybriddesign.gui import mesh_process
        return mesh_process._host.report() if mesh_process._host is not None else None
    except Exception as exc:
        return {"error": str(exc)}


class _AppHook(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP, "slotCreatedObject": main_thread.COPY_SKIP}

    def copy_restored(self, doc):
        for obj in doc.Objects:
            self.slotChangedObject(obj, "")

    def slotChangedObject(self, obj, prop):
        if _manager is None:
            return
        try:
            if getattr(obj.Document, "Temporary", False):
                return
            _manager.drop_memo((obj.Document.Name, obj.Name))
        except Exception:
            return
        _manager.scene_changed()

    def slotCreatedObject(self, obj):
        self.slotChangedObject(obj, "")

    def slotCreatedDocument(self, doc):
        if _manager is None or _helper_opening or getattr(doc, "Temporary", False):
            return
        _manager.document_opened()

    def slotDeletedObject(self, obj):
        if _manager is None:
            return
        try:
            if getattr(obj.Document, "Temporary", False):
                return
            _manager.forget_object(obj.Document.Name, obj.Name)
        except Exception:
            pass

    def slotDeletedDocument(self, doc):
        if _manager is None:
            return
        try:
            if _manager.helper.doc is not None and doc is _manager.helper.doc:
                _manager.helper.doc = None
                _manager.helper.feature = None
                _manager.helper.nodes = None
                return
            if getattr(doc, "Temporary", False):
                return
            _manager.forget_document(doc.Name)
            _GRAPHICS.clear()
            others = [d for d in App.listDocuments().values()
                      if d is not doc and not getattr(d, "Temporary", False)]
            if not others:
                from PySide import QtCore
                QtCore.QTimer.singleShot(0, _manager.helper.close)
        except Exception as exc:
            _log("a closed document was not forgotten (%s)" % exc)

    def slotActivateDocument(self, doc):
        if _manager is None or _helper_opening or getattr(doc, "Temporary", False):
            return
        _manager.scene_changed()


class _GuiHook(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP}
    HD_PROPS = {"slotChangedObject": ("Visibility", "DisplayMode", "ShowInTree")}

    def slotChangedObject(self, vp, prop):
        if _manager is None or prop not in self.HD_PROPS["slotChangedObject"]:
            return
        try:
            if getattr(vp.Object.Document, "Temporary", False):
                return
        except Exception:
            pass
        _manager.scene_changed()


def install():
    global _manager, _app_hook, _gui_hook
    if not getattr(App, "GuiUp", False):
        return None
    import FreeCADGui as Gui
    if _manager is None:
        _manager = Manager()
    if _app_hook is None:
        _app_hook = _AppHook()
        main_thread.add_app_observer(_app_hook)
    if _gui_hook is None:
        _gui_hook = _GuiHook()
        main_thread.add_gui_observer(_gui_hook)
    _manager.start()
    _warm_numpy()
    _log("installed (%s, %.2g px, cap %d)" % ("on" if enabled() else "off", pixel_error(), triangle_cap()))
    return _manager


def _warm_numpy():
    if "numpy" in sys.modules:
        return
    try:
        import threading
        threading.Thread(target=lambda: __import__("numpy"), name="hd-warm-numpy", daemon=True).start()
    except Exception:
        pass


def uninstall():
    global _manager, _app_hook, _gui_hook
    if _manager is not None:
        _manager.stop()
        _manager = None
    if _app_hook is not None:
        try:
            main_thread.remove_app_observer(_app_hook)
        except Exception:
            pass
        _app_hook = None
    if _gui_hook is not None:
        try:
            import FreeCADGui as Gui
            main_thread.remove_gui_observer(_gui_hook)
        except Exception:
            pass
        _gui_hook = None


def manager():
    return _manager


def installed():
    return _manager is not None
