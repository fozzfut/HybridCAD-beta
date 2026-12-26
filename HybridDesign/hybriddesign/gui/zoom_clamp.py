# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The wheel stops at the edge of the model instead of flying 100 km out."""
import time

import FreeCAD as App

from hybriddesign.gui import viewhook

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "ZoomClamp"

MAX_DIAGONALS = 8.0
MIN_FRACTION = 1.0e-4
FLOOR_MM = 1.0e-4
SENSOR_SLACK = 6.0

REFRESH_S = 2.0


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


def set_enabled(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF, bool(on))
    return apply_preference()


def limits(diagonal, inner=None):
    diagonal = max(float(diagonal), 1e-9)
    inner = diagonal if inner is None else max(float(inner), 1e-9)
    high = MAX_DIAGONALS * diagonal
    low = max(FLOOR_MM, MIN_FRACTION * inner)
    return {"diagonal": diagonal, "max": high, "min": low,
            "sensor_max": high * SENSOR_SLACK, "sensor_min": low / SENSOR_SLACK}


VIEW_GROUP = "User parameter:BaseApp/Preferences/View"
INVERT_ZOOM = "InvertZoom"


def invert_zoom():
    try:
        return App.ParamGet(VIEW_GROUP).GetBool(INVERT_ZOOM, True)
    except Exception:
        return True


def zooms_out(delta_y, invert=True):
    return delta_y < 0 if invert else delta_y > 0


def blocks(delta_y, metric, lim, invert=True):
    if not delta_y:
        return False
    if zooms_out(delta_y, invert):
        return metric >= lim["max"]
    return metric <= lim["min"]


def clamp(metric, lim):
    if metric > lim["sensor_max"]:
        return lim["sensor_max"]
    if metric < lim["sensor_min"]:
        return lim["sensor_min"]
    return None


def clamp_position(position, centre, lim):
    delta = [position[i] - centre[i] for i in range(3)]
    distance = sum(d * d for d in delta) ** 0.5
    if distance < 1e-12:
        return None
    wanted = clamp(distance, lim)
    if wanted is None:
        return None
    scale = wanted / distance
    return tuple(centre[i] + delta[i] * scale for i in range(3))


def is_orthographic(camera):
    return hasattr(camera, "height")


def metric_of(camera, centre=(0.0, 0.0, 0.0)):
    if is_orthographic(camera):
        return float(camera.height.getValue())
    position = camera.position.getValue().getValue()
    return max(1e-12, sum((position[i] - centre[i]) ** 2 for i in range(3)) ** 0.5)


class ViewClamp(object):
    def __init__(self, view, camera=None, widget=None, diagonal=None):
        self.view = view

        self.widget = widget if (widget is not None or view is None) else viewhook.graphics_view(view)
        self.camera = camera if camera is not None else view.getCameraNode()
        self.fixed_diagonal = diagonal
        self.filter = None
        self.sensor = None
        self._limits = None
        self._bounds_valid = True
        self._centre = (0.0, 0.0, 0.0)
        self._measured = 0.0
        self._in_clamp = False
        self.seen = 0
        self.blocked_out = 0
        self.blocked_in = 0
        self.corrections = 0
        self.measure_ms = 0.0
        self.measurements = 0

    def measure(self):
        start = time.perf_counter()
        if self.fixed_diagonal is not None:
            diagonal, inner, centre = float(self.fixed_diagonal), float(self.fixed_diagonal), (0.0, 0.0, 0.0)
        else:
            try:
                diagonal, inner, centre = viewhook.scene_metrics_full(self.view, reject_invalid=True)
            except viewhook.InvalidSceneBounds:
                self._bounds_valid = False
                self._measured = time.monotonic()
                return self._limits
        self._bounds_valid = True
        self.measure_ms += (time.perf_counter() - start) * 1000.0
        self.measurements += 1
        self._limits = limits(diagonal, inner)
        self._centre = centre
        self._measured = time.monotonic()
        return self._limits

    def limits(self):
        if not self._measured or time.monotonic() - self._measured > REFRESH_S:
            return self.measure()
        return self._limits

    def metric(self):
        return metric_of(self.camera, self._centre)

    def wheel(self, delta_y):
        lim = self.limits()
        self.seen += 1
        if not self._bounds_valid or lim is None:
            return False
        invert = invert_zoom()
        if not blocks(delta_y, self.metric(), lim, invert):
            return False
        if zooms_out(delta_y, invert):
            self.blocked_out += 1
        else:
            self.blocked_in += 1
        return True

    def correct(self):
        if self._in_clamp:
            return False
        lim = self._limits or self.limits()
        if not self._bounds_valid or lim is None:
            return False
        camera = self.camera
        try:
            if is_orthographic(camera):
                wanted = clamp(float(camera.height.getValue()), lim)
                if wanted is None:
                    return False
                self._in_clamp = True
                try:
                    camera.height.setValue(wanted)
                finally:
                    self._in_clamp = False
            else:
                position = camera.position.getValue().getValue()
                wanted = clamp_position(position, self._centre, lim)
                if wanted is None:
                    return False
                from pivy import coin
                self._in_clamp = True
                try:
                    camera.position.setValue(coin.SbVec3f(*wanted))
                finally:
                    self._in_clamp = False
        except Exception as exc:
            self._in_clamp = False
            App.Console.PrintLog("[HD] zoom clamp: camera not corrected (%s)\n" % exc)
            return False
        self.corrections += 1
        return True

    def attach(self):
        from pivy import coin
        if self.filter is None and self.widget is not None:
            self.filter = _wheel_filter(self)

            self.widget.installEventFilter(self.filter)
            viewhook.forget_on_destroy(self, self.widget)
        if self.sensor is None:
            field = self.camera.height if is_orthographic(self.camera) else self.camera.position
            sensor = coin.SoFieldSensor(lambda _data, _sensor: self.correct(), None)
            sensor.setPriority(0)
            sensor.attach(field)
            self.sensor = sensor
        self.measure()
        return self

    def detach(self):
        if self.filter is not None:
            try:
                self.widget.removeEventFilter(self.filter)
            except Exception:
                pass
            self.filter = None
        if self.sensor is not None:
            try:
                self.sensor.detach()
            except Exception:
                pass
            self.sensor = None
        return self

    def stats(self):
        lim = self._limits or {}
        return {"wheel_events_seen": self.seen, "blocked_zoom_out": self.blocked_out,
                "blocked_zoom_in": self.blocked_in, "camera_corrections": self.corrections,
                "limit_max": round(lim.get("max", 0.0), 4), "limit_min": round(lim.get("min", 0.0), 6),
                "sensor_max": round(lim.get("sensor_max", 0.0), 4),
                "scene_diagonal": round(lim.get("diagonal", 0.0), 4),
                "scene_box_measurements": self.measurements,
                "scene_box_ms_mean": round(self.measure_ms / max(1, self.measurements), 4)}


_FILTER_TYPE = None


def _wheel_filter(clamp_of_view):
    global _FILTER_TYPE
    if _FILTER_TYPE is None:
        from PySide import QtCore

        class _WheelFilter(QtCore.QObject):
            def __init__(self, owner):
                super(_WheelFilter, self).__init__()
                self.owner = owner

            def eventFilter(self, obj, event):
                from PySide import QtCore as _C
                try:
                    if event.type() != _C.QEvent.Wheel:
                        return False
                    if not self.owner.wheel(event.angleDelta().y()):
                        return False
                    event.accept()
                    return True
                except Exception as exc:
                    App.Console.PrintLog("[HD] zoom clamp: wheel not handled (%s)\n" % exc)
                    return False

        _FILTER_TYPE = _WheelFilter
    return _FILTER_TYPE(clamp_of_view)


_instances = {}
_active = False


def instances():
    return dict(_instances)


def attach_all():
    if not _active or not enabled():
        return 0

    return viewhook.attach_views(
        _instances, lambda doc_name, view, widget: ViewClamp(view, widget=widget), "zoom clamp")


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


def refresh_limits():
    for clamp_of_view in _instances.values():
        try:
            clamp_of_view.measure()
        except Exception:
            pass
    return len(_instances)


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
    viewhook.register("zoom_clamp", attach_all)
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
    viewhook.unregister("zoom_clamp")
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
