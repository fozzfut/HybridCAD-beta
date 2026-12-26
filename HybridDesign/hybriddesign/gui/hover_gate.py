# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The hover gate: Coin picks as often as the scene can afford while the cursor moves - on every move, throttled, or once where it rests; and while a mouse button is held (orbit, pan) nothing is highlighted at all."""
import time

import FreeCAD as App

from hybriddesign.gui import viewhook

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "HoverGate"

REST_MS = 70
GATE_ABOVE_MS = 20.0
HOLD_ABOVE_MS = 100.0
SETTLE_MS = REST_MS
GATE_MEMORY_S = 10.0
GATE_TRIANGLES = 300000
THROTTLE_GAP_MIN_MS = 8.0
GAP_WINDOW = 3
BREAK_MS = 1000.0
QUICK_REST_MS = 16.0
PASS, THROTTLE, REST = "pass", "throttle", "rest"
PRESELECT_AUTO, PRESELECT_ON, PRESELECT_OFF = 0, 1, 2
FROM_VIEW = object()


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


def set_enabled(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF, bool(on))
    return apply_preference()


def hover_mode(largest_shape, recent_ms, triangles=GATE_TRIANGLES, above_ms=GATE_ABOVE_MS,
               hold_ms=HOLD_ABOVE_MS):
    heavy = bool(largest_shape and largest_shape > triangles)
    if not recent_ms:
        return REST if heavy else PASS
    last = recent_ms[-1]
    if last >= hold_ms:
        return REST
    if last >= above_ms or heavy:
        return THROTTLE
    return PASS


def throttle_gap_ms(recent_ms, window=GAP_WINDOW, floor=THROTTLE_GAP_MIN_MS):
    costs = sorted(recent_ms[-window:])
    if not costs:
        return floor
    n = len(costs)
    median = costs[n // 2] if n % 2 else 0.5 * (costs[n // 2 - 1] + costs[n // 2])
    return max(floor, median)


def should_gate(largest_root, last_cost_ms, age_s, triangles=GATE_TRIANGLES, above_ms=GATE_ABOVE_MS,
                memory_s=GATE_MEMORY_S):
    fresh = last_cost_ms is not None and age_s is not None and age_s <= memory_s
    return hover_mode(largest_root, [last_cost_ms] if fresh else [], triangles, above_ms) != PASS


def _freeze_grids(frozen):
    try:
        from hybriddesign.gui import grid
        grid.freeze_all(frozen)
    except Exception:
        pass


def _has_preselection_mode(node):
    getter = getattr(node, "getField", None)
    if getter is not None:
        try:
            return getter("preselectionMode") is not None
        except Exception:
            return False
    return hasattr(node, "preselectionMode")


def selection_root(view):
    try:
        graph = view.getSceneGraph()
    except Exception:
        return None
    if graph is None:
        return None
    if _has_preselection_mode(graph):
        return graph
    try:
        count = graph.getNumChildren()
    except Exception:
        return None
    for index in range(count):
        try:
            child = graph.getChild(index)
        except Exception:
            continue
        if child is not None and _has_preselection_mode(child):
            return child
    return None


def _node_key(node):
    try:
        return int(node.this)
    except Exception:
        return id(node)


def _clear_preselection():
    try:
        import FreeCADGui as Gui
        Gui.Selection.clearPreselection()
    except Exception:
        pass


class ViewGate(object):
    def __init__(self, view, widget=FROM_VIEW, doc_name=None):
        self.view = view
        self.doc_name = doc_name

        self.widget = viewhook.graphics_view(view) if widget is FROM_VIEW else widget
        self.filter = None
        self.timer = None
        self.passing = False
        self.last_point = None
        self.last_cost_ms = None
        self.last_cost_at = None
        self.last_cost_point = None
        self.costs = []
        self.breaker = None
        self.moves_in_edit = 0
        self.suppressed = None
        self.suppressed_on = None
        self.grids_frozen = False
        self.moves_seen = 0
        self.moves_held = 0
        self.moves_passed = 0
        self.rest_picks = 0
        self.presses = 0
        self.rest_to_pick_ms = []
        self.throttle_picks = 0
        self.armed_ms = []
        self.owed = False
        self.owed_mode = None
        self.last_move_at = None
        self.cursor = None
        self.held = False

        self.settle_timer = None
        self.settle_picks = 0
        self.camera = None
        self.sensors = []
        self._largest = (None, 0)
        self.last_spent = None
        self.spent_log = []

    def largest_root(self):
        try:
            from hybriddesign.gui import render_cache
            version = render_cache.version()
            if self._largest[0] != version:
                self._largest = (version, render_cache.largest_shape(self.doc_name))
            return self._largest[1]
        except Exception:
            return 0

    def recent(self):
        if self.last_cost_at is None or time.perf_counter() - self.last_cost_at > GATE_MEMORY_S:
            return []
        return self.costs[-GAP_WINDOW:]

    def mode(self):
        return hover_mode(self.largest_root(), self.recent())

    def gating(self):
        return self.mode() != PASS

    def in_edit(self):
        try:
            import FreeCADGui as Gui
            gdoc = Gui.getDocument(self.doc_name) if self.doc_name else Gui.ActiveDocument
            return gdoc is not None and gdoc.getInEdit() is not None
        except Exception:
            return False

    def moved(self, x, y, buttons=0, modifiers=0):
        self.moves_seen += 1
        self.cursor = (x, y)
        self.held = False
        self.cancel_settle()
        if self.suppressed is not None or self.grids_frozen:
            self.restore(settle=False)
        if self.in_edit():
            self.moves_passed += 1
            self.moves_in_edit += 1
            self.last_point = None
            self.send(x, y, buttons, modifiers, measure=False)
            return True
        mode = self.mode()
        if mode == PASS:
            self.moves_passed += 1
            self.last_point = None
            self.send(x, y, buttons, modifiers)
            return True
        now = time.perf_counter()
        if mode == THROTTLE:
            gap = throttle_gap_ms(self.recent())
            since = (now - self.last_cost_at) * 1000.0 if self.last_cost_at is not None else gap
            if since >= gap and not self.owed:
                self.moves_passed += 1
                self.throttle_picks += 1
                self.last_point = None
                cost = self.send(x, y, buttons, modifiers)
                if cost is not None:
                    self.rest_to_pick_ms.append(cost)
                return True
            self.moves_held += 1
            self.last_point = (x, y, buttons, modifiers)
            self.last_move_at = now

            if self.owed and self.owed_mode != THROTTLE:
                return True
            self.arm(min(max(0.0, gap - since), QUICK_REST_MS), THROTTLE)
            return True
        self.moves_held += 1
        self.last_point = (x, y, buttons, modifiers)
        self.last_move_at = now
        self.arm(REST_MS, REST)
        return True

    def arm(self, delay_ms, mode):
        self.owed = True
        self.owed_mode = mode
        self.armed_ms.append(round(delay_ms, 3))
        if len(self.armed_ms) > 64:
            del self.armed_ms[:-64]
        if self.timer is not None:
            self.timer.start(int(round(delay_ms)))

    def rest(self):
        mode, self.owed, self.owed_mode = self.owed_mode, False, None
        if self.last_point is None or self.suppressed is not None:
            return None
        x, y, buttons, modifiers = self.last_point
        self.last_point = None
        self.rest_picks += 1
        moved_at = self.last_move_at
        cost = self.send(x, y, buttons, modifiers)
        if cost is not None:
            if mode == THROTTLE and moved_at is not None:
                self.rest_to_pick_ms.append((time.perf_counter() - moved_at) * 1000.0)
            else:
                self.rest_to_pick_ms.append(REST_MS + cost)
        return cost

    def send(self, x, y, buttons=0, modifiers=0, measure=True):
        if self.widget is None:
            return None
        try:
            from PySide import QtCore, QtGui, QtWidgets
            local = QtCore.QPointF(float(x), float(y))
            glob = self.widget.mapToGlobal(QtCore.QPoint(int(x), int(y)))

            if isinstance(buttons, int):
                buttons = QtCore.Qt.MouseButtons(buttons)
            if isinstance(modifiers, int):
                modifiers = QtCore.Qt.KeyboardModifiers(modifiers)
            event = QtGui.QMouseEvent(QtCore.QEvent.MouseMove, local, QtCore.QPointF(glob),
                                      QtCore.Qt.NoButton, buttons, modifiers)
        except Exception as exc:
            App.Console.PrintLog("[HD] hover gate: no event to send (%s)\n" % exc)
            return None
        self.passing = True
        try:
            from hybriddesign.gui import responsiveness
        except Exception:
            responsiveness = None
        if responsiveness is not None:
            responsiveness.hooks_begin()
        start = time.perf_counter()
        try:
            QtWidgets.QApplication.sendEvent(self.widget, event)
        finally:
            self.passing = False
            spent = responsiveness.hooks_end() if responsiveness is not None else None
        cost = (time.perf_counter() - start) * 1000.0
        self.last_spent = spent
        if measure:
            self.spent_log.append((cost, spent or {}))
            if len(self.spent_log) > 256:
                del self.spent_log[:-256]
            self.record(cost, x, y, spent)
            if cost >= BREAK_MS and App.ParamGet(PREF_GROUP).GetBool("HoverBreaker", True):
                self.trip(cost)
        return cost

    def trip(self, cost_ms):
        try:
            from hybriddesign.gui import sketch_pick, status
            if not sketch_pick.mark_far(self.view):
                return
            self.breaker = cost_ms
            text = ("HybridDesign: the highlight under the cursor is off at this zoom - one took %.1f s in FreeCAD's "
                    "pick; zoom in a little to get it back" % (cost_ms / 1000.0))
            status.show(text, 10000)
            App.Console.PrintLog("[HD] hover gate: %s\n" % text[len("HybridDesign: "):])
        except Exception as exc:
            App.Console.PrintLog("[HD] hover gate: the highlight was not paused (%s)\n" % exc)

    def record(self, cost_ms, x=None, y=None, spent=None):
        try:
            from hybriddesign.gui import responsiveness

            note = responsiveness.hooks_text(spent, cost_ms) if spent is not None else None
            responsiveness.record("HD_View", "hover", cost_ms, note=note)
        except Exception:
            pass
        self.last_cost_ms = cost_ms
        self.last_cost_at = time.perf_counter()
        self.last_cost_point = None if x is None or y is None else (float(x), float(y))
        self.costs.append(cost_ms)
        if len(self.costs) > 64:
            del self.costs[:-64]

    def pressed(self):
        self.presses += 1
        self.held = True
        self.last_point = None
        self.owed = False
        self.cancel_settle()
        self.watch_camera()
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass
        if self.suppressed is not None or self.grids_frozen:
            return False
        if self.in_edit():
            self.grids_frozen = True
            _freeze_grids(True)
            return False
        try:
            graph = selection_root(self.view)
            self.suppressed = int(graph.preselectionMode.getValue())
            graph.preselectionMode = PRESELECT_OFF
            self.suppressed_on = graph
        except Exception as exc:
            self.suppressed = None
            self.suppressed_on = None
            App.Console.PrintLog("[HD] hover gate: preselection not switched off for the press (%s)\n" % exc)
            return False

        try:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, _clear_preselection)
        except Exception:
            _clear_preselection()
        self.grids_frozen = True
        _freeze_grids(True)
        return True

    def restore(self, settle=True):
        self.held = False
        if self.grids_frozen:
            self.grids_frozen = False
            _freeze_grids(False)
        if self.suppressed is None:
            if settle:
                self.arm_settle()
            return False
        value, self.suppressed = self.suppressed, None
        graph, self.suppressed_on = self.suppressed_on, None
        try:
            if graph is None:
                graph = selection_root(self.view)
            graph.preselectionMode = value
        except Exception:
            return False
        if settle:
            self.arm_settle()
        return True

    def left(self, cursor_gone=True):
        self.last_point = None
        self.owed = False
        self.held = False
        if cursor_gone:
            self.cursor = None
        self.cancel_settle()
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass
        self.restore(settle=False)

    def view_changed(self, *_args):
        if self.cursor is not None:
            self.arm_settle()

    def arm_settle(self):
        if self.settle_timer is not None:
            try:
                self.settle_timer.start(int(SETTLE_MS))
            except Exception:
                pass

    def cancel_settle(self):
        if self.settle_timer is not None:
            try:
                self.settle_timer.stop()
            except Exception:
                pass

    def settle(self):
        self.watch_camera()
        if self.held or self.suppressed is not None or self.cursor is None or self.owed or self.in_edit():
            return None
        x, y = self.cursor
        self.settle_picks += 1
        self.last_point = None
        return self.send(x, y)

    def watch_camera(self):
        try:
            camera = self.view.getCameraNode()
        except Exception:
            return False
        if camera is None:
            return False
        if self.camera is not None and self.sensors and _node_key(camera) == self.camera:
            return True
        self.unwatch_camera()
        try:
            from pivy import coin
            for name in ("position", "orientation", "height", "heightAngle"):
                field = camera.getField(name)
                if field is None:
                    continue
                sensor = coin.SoFieldSensor(self._camera_cb, None)
                sensor.attach(field)
                self.sensors.append(sensor)
            self.camera = _node_key(camera)
        except Exception as exc:
            App.Console.PrintLog("[HD] hover gate: camera not watched (%s)\n" % exc)
            self.unwatch_camera()
            return False
        return True

    def _camera_cb(self, *_args):
        self.view_changed()

    def unwatch_camera(self):
        for sensor in self.sensors:
            try:
                sensor.detach()
            except Exception:
                pass
        self.sensors = []
        self.camera = None

    def attach(self):
        if self.filter is None:
            from PySide import QtCore
            self.timer = QtCore.QTimer()
            self.timer.setSingleShot(True)
            self.timer.setTimerType(QtCore.Qt.PreciseTimer)
            self.timer.timeout.connect(self.rest)
            self.settle_timer = QtCore.QTimer()
            self.settle_timer.setSingleShot(True)
            self.settle_timer.setTimerType(QtCore.Qt.PreciseTimer)
            self.settle_timer.timeout.connect(self.settle)
            self.watch_camera()
            self.filter = _gate_filter(self)

            self.widget.installEventFilter(self.filter)
            viewhook.forget_on_destroy(self, self.widget)
        return self

    def detach(self):
        self.left()
        self.unwatch_camera()
        if self.settle_timer is not None:
            try:
                self.settle_timer.stop()
            except Exception:
                pass
            self.settle_timer = None
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass
            self.timer = None
        if self.filter is not None:
            try:
                self.widget.removeEventFilter(self.filter)
            except Exception:
                pass
            self.filter = None
        return self

    def stats(self):
        costs = sorted(self.costs)
        waits = sorted(self.rest_to_pick_ms)
        return {"moves_seen": self.moves_seen, "moves_held": self.moves_held,
                "moves_passed": self.moves_passed, "rest_picks": self.rest_picks, "presses": self.presses,
                "moves_in_edit": self.moves_in_edit, "throttle_picks": self.throttle_picks,
                "mode": self.mode(), "gating": self.gating(), "largest_root": self.largest_root(),
                "in_edit": self.in_edit(),
                "last_pick_ms": None if self.last_cost_ms is None else round(self.last_cost_ms, 2),
                "pick_ms_median": round(costs[len(costs) // 2], 2) if costs else None,
                "pick_ms_max": round(costs[-1], 2) if costs else None,
                "rest_to_pick_ms_median": round(waits[len(waits) // 2], 1) if waits else None,
                "rest_to_pick_ms_max": round(waits[-1], 1) if waits else None,
                "settle_picks": self.settle_picks,
                "suppressed": self.suppressed is not None}


_FILTER_TYPE = None


def _gate_filter(owner):
    global _FILTER_TYPE
    if _FILTER_TYPE is None:
        from PySide import QtCore

        class _GateFilter(QtCore.QObject):
            def __init__(self, gate):
                super(_GateFilter, self).__init__()
                self.gate = gate

            @staticmethod
            def _point(event):
                position = event.position() if hasattr(event, "position") else event.pos()
                return int(position.x()), int(position.y())

            def eventFilter(self, _obj, event):
                from PySide import QtCore as _C
                gate = self.gate
                try:
                    kind = event.type()
                    if kind == _C.QEvent.MouseMove:
                        if gate.passing:
                            return False
                        if event.buttons() != _C.Qt.NoButton:
                            gate.cursor = self._point(event)
                            return False
                        x, y = self._point(event)
                        return gate.moved(x, y, event.buttons(), event.modifiers())
                    if kind == _C.QEvent.MouseButtonPress:
                        gate.cursor = self._point(event)
                        gate.pressed()
                    elif kind == _C.QEvent.MouseButtonRelease:
                        gate.cursor = self._point(event)
                        if event.buttons() == _C.Qt.NoButton:
                            gate.restore()
                    elif kind == _C.QEvent.Wheel:
                        gate.cursor = self._point(event)
                        gate.watch_camera()
                    elif kind == _C.QEvent.Leave:
                        gate.left()
                    elif kind == _C.QEvent.FocusOut:
                        gate.left(cursor_gone=False)
                except Exception as exc:
                    gate.passing = False
                    gate.restore()
                    App.Console.PrintLog("[HD] hover gate: event not handled (%s)\n" % exc)
                return False

        _FILTER_TYPE = _GateFilter
    return _FILTER_TYPE(owner)


_instances = {}
_active = False


def instances():
    return dict(_instances)


def gate_for(view):
    try:
        return _instances.get(viewhook.key(viewhook.graphics_view(view)))
    except Exception:
        return None


def last_pick_ms(view):
    return last_pick(view)[:2]


def last_pick(view):
    gate = gate_for(view)
    if gate is None or gate.last_cost_ms is None:
        return None, None, None
    return gate.last_cost_ms, time.perf_counter() - gate.last_cost_at, gate.last_cost_point


def attach_all():
    if not _active or not enabled():
        return 0

    return viewhook.attach_views(
        _instances, lambda doc_name, view, widget: ViewGate(view, widget=widget, doc_name=doc_name), "hover gate")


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


def apply_preference():
    on = enabled()
    if _active:
        attach_all() if on else detach_all()
    return on


class _PrefObserver(object):
    def onChange(self, _group, name):
        if name == PREF:
            viewhook._later(apply_preference)


_pref_observer = None


def start():
    global _active, _pref_observer
    _active = True
    viewhook.register("hover_gate", attach_all)
    if _pref_observer is None:
        group = App.ParamGet(PREF_GROUP)
        observer = _PrefObserver()
        try:
            group.Attach(observer)
            _pref_observer = (group, observer)
        except Exception:
            _pref_observer = None
    return attach_all()


def stop():
    global _active, _pref_observer
    _active = False
    removed = detach_all()
    viewhook.unregister("hover_gate")
    if _pref_observer is not None:
        group, observer = _pref_observer
        try:
            group.Detach(observer)
        except Exception:
            pass
        _pref_observer = None
    return removed


def active():
    return _active
