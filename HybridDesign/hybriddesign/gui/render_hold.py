# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Render hold: the 3D views of the documents a job changes are not rendered while its steps run."""
import os

import FreeCAD as App

from hybriddesign.gui import static_objects

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "RenderHold"
CAMERA_FIELDS = ("position", "orientation", "height", "heightAngle")
stats = {"holds": 0, "releases": 0, "eaten": 0, "settle": 0, "pass_once": 0, "camera_frames": 0, "final": 0,
         "leaks": 0, "input_eaten": 0}
_tokens = []
_ports = {}
_input_keys = set()
_pressed = set()
_watched_ports = set()
_backend = [None]


def _log(text):
    App.Console.PrintLog("[HD] render hold: %s\n" % text)


def backend():
    if _backend[0] is None:
        _backend[0] = _QtBackend()
    return _backend[0]


def set_backend(b):
    _backend[0] = b


def enabled():
    if os.environ.get("HD_RENDER_HOLD") == "0":
        return False
    if not App.ParamGet(PARAM).GetBool(KEY, True):
        return False
    return backend().available()


class Token(object):
    __slots__ = ("reason", "docs", "alive", "released")

    def __init__(self, reason, docs, alive):
        self.reason, self.docs, self.alive, self.released = reason, docs, alive, False


class _Port(object):
    __slots__ = ("key", "port", "qw", "view", "primed", "allow", "held", "surface", "cursor", "sensors", "camera",
                 "qw_key")

    def __init__(self, key, port, qw, view, qw_key=None):
        self.key, self.port, self.qw, self.view, self.qw_key = key, port, qw, view, qw_key
        self.primed = False
        self.allow = None
        self.held = False
        self.surface = None
        self.cursor = None
        self.sensors = []
        self.camera = None


def hold(reason, docs, alive):
    try:
        if not enabled():
            return None
    except Exception as exc:
        _log("off (%s)" % exc)
        return None
    token = Token(reason, docs, alive)
    _tokens.append(token)
    stats["holds"] += 1
    try:
        adopt()
    except Exception as exc:
        _log("%s: views not taken (%s)" % (reason, exc))
    return token


def release(token):
    if token is None or token.released:
        return
    token.released = True
    while token in _tokens:
        _tokens.remove(token)
    stats["releases"] += 1
    try:
        if _tokens:
            adopt()
        else:
            _let_go_all()
    except Exception as exc:
        _log("%s: not released cleanly (%s)" % (token.reason, exc))
        _force_let_go()


def active():
    return bool(_tokens)


def holds(widget):
    if not _ports or widget is None:
        return False
    try:
        return backend().key(widget) in _input_keys
    except Exception:
        return False


def held_widgets():
    return [p.qw for p in _ports.values() if p.qw is not None]


def _doc_names():
    names = set()
    for token in list(_tokens):
        try:
            names.update(token.docs() if callable(token.docs) else token.docs)
        except Exception as exc:
            _log("%s: documents not read (%s)" % (token.reason, exc))
    return names


def adopt():
    if not _tokens:
        return 0
    b = backend()
    live = set()
    for key, port, qw, view in b.ports(_doc_names()):
        live.add(key)
        entry = _ports.get(key)
        if entry is not None and entry.port is port:
            b.watch_camera(entry)
            continue
        if entry is not None:
            _let_go(_ports.pop(key))
        entry = _Port(key, port, qw, view, b.key(qw) if qw is not None else None)
        _ports[key] = entry
        _input_keys.add(key)
        if entry.qw_key is not None:
            _input_keys.add(entry.qw_key)
        try:
            b.take(entry)
        except Exception as exc:
            _log("a view not taken (%s)" % exc)
        b.update(port)
    for key in [k for k in _ports if k not in live]:
        _let_go(_ports.pop(key))
    b.app_filter(True)
    return len(_ports)


def _let_go(entry):
    _input_keys.discard(entry.key)
    if entry.qw_key is not None and not any(p.qw_key == entry.qw_key for p in _ports.values()):
        _input_keys.discard(entry.qw_key)
    b = backend()
    try:
        b.give_back(entry)
    except Exception as exc:
        _log("a view not given back cleanly (%s)" % exc)
    if entry.held:
        entry.held = False
        stats["final"] += 1
        b.update(entry.port)


def _let_go_all():
    for key in list(_ports):
        _let_go(_ports.pop(key))
    _input_keys.clear()

    backend().app_filter(bool(_pressed))


def _force_let_go():
    _tokens[:] = []
    _input_keys.clear()
    _pressed.clear()
    b = backend()
    for key in list(_ports):
        entry = _ports.pop(key)
        for step in (b.give_back, lambda e: b.update(e.port)):
            try:
                step(entry)
            except Exception as exc:
                _log("a view not let go after a failed release (%s)" % exc)
    try:
        b.app_filter(False)
    except Exception as exc:
        _log("the input filter not taken off after a failed release (%s)" % exc)


def _port_destroyed(key):
    _watched_ports.discard(key)
    entry = _ports.get(key)
    if entry is not None:
        _port_gone(entry)


def _port_gone(entry):
    if _ports.get(entry.key) is not entry:
        return
    del _ports[entry.key]
    _input_keys.discard(entry.key)
    if entry.qw_key is not None and not any(p.qw_key == entry.qw_key for p in _ports.values()):
        _input_keys.discard(entry.qw_key)
    entry.held = False
    backend().unwatch_camera(entry)


def _check_leaks():
    for token in list(_tokens):
        try:
            alive = token.alive() if token.alive is not None else True
        except Exception as exc:
            _log("%s: alive() failed (%s)" % (token.reason, exc))
            alive = True
        if not alive:
            stats["leaks"] += 1
            App.Console.PrintWarning("[HD] render hold leaked: %s\n" % token.reason)
            release(token)


def paint(entry):
    _check_leaks()
    if _ports.get(entry.key) is not entry:
        return False
    surface = backend().surface(entry.port)
    if not entry.primed:
        stats["settle"] += 1
    elif entry.allow == "camera":
        stats["camera_frames"] += 1
    elif entry.allow is not None or surface != entry.surface:
        stats["pass_once"] += 1
    else:
        entry.held = True
        stats["eaten"] += 1
        return True
    entry.primed, entry.allow, entry.surface = True, None, surface
    return False


def surface_changed(entry):
    if _ports.get(entry.key) is entry and entry.allow is None:
        entry.allow = "event"


def camera_moved(entry):
    if _ports.get(entry.key) is not entry:
        return
    entry.allow = "camera"
    backend().update(entry.port)


PRESS, RELEASE, OTHER = "press", "release", "other"


def mouse(kind, button=None, over_view=True):
    if kind == RELEASE and button in _pressed:
        _pressed.discard(button)
        stats["input_eaten"] += 1
        if not _tokens and not _pressed:
            backend().app_filter(False)
        return True
    if kind == PRESS:
        _pressed.discard(button)
    if not _tokens:
        if kind == PRESS:
            _pressed.clear()
            backend().app_filter(False)
        return False
    if not over_view:
        return False
    _check_leaks()
    if not _tokens:
        return False
    if kind == RELEASE:
        return False
    if kind == PRESS:
        _pressed.add(button)
    stats["input_eaten"] += 1
    return True


class _QtBackend(object):
    def __init__(self):
        self.paint_filter = None
        self.input_filter = None
        self.installed = False

    @staticmethod
    def available():
        return bool(App.GuiUp)

    @staticmethod
    def key(widget):
        from hybriddesign.gui import viewhook
        return viewhook.key(widget)

    def ports(self, names):
        from hybriddesign.gui import viewhook
        out = []
        for _doc, view in viewhook.views(sorted(names)):
            try:
                qw = viewhook.live_graphics_view(view)
                port = qw.viewport()
            except Exception:
                continue
            if port is not None:
                out.append((viewhook.key(port), port, qw, view))
        return out

    def _filters(self):
        if self.paint_filter is None:
            self.paint_filter, self.input_filter = _make_filters()
        return self.paint_filter

    def take(self, entry):
        from PySide import QtCore
        from hybriddesign.gui import viewhook
        port = entry.port

        viewhook._watch(port)
        if entry.key not in _watched_ports:
            port.destroyed.connect(lambda *_a, k=entry.key: _port_destroyed(k))
            _watched_ports.add(entry.key)

        port.installEventFilter(self._filters())
        try:
            entry.cursor = (port.testAttribute(QtCore.Qt.WA_SetCursor), port.cursor())
            port.setCursor(QtCore.Qt.BusyCursor)
        except Exception:
            entry.cursor = None
        try:
            entry.view.stopAnimating()
        except Exception as exc:
            _log("a view's spin not stopped (%s)" % exc)
        self.watch_camera(entry)

    def give_back(self, entry):
        from hybriddesign.gui import viewhook
        self.unwatch_camera(entry)
        port = entry.port
        if not viewhook._shiboken_valid(port):
            return
        try:
            port.removeEventFilter(self._filters())
        except Exception as exc:
            _log("a view's paint filter not taken off (%s)" % exc)
        if entry.cursor is not None:
            had, cursor = entry.cursor
            entry.cursor = None
            try:
                if had:
                    port.setCursor(cursor)
                else:
                    port.unsetCursor()
            except Exception as exc:
                _log("a view's cursor not put back (%s)" % exc)

    @staticmethod
    def update(port):
        from hybriddesign.gui import viewhook
        if port is not None and viewhook._shiboken_valid(port):
            try:
                port.update()
            except Exception as exc:
                _log("a view not asked for a frame (%s)" % exc)

    def watch_camera(self, entry):
        try:
            camera = entry.view.getCameraNode()
        except Exception:
            return
        if camera is None:
            return
        try:
            ident = int(camera.this) if hasattr(camera, "this") else id(camera)
        except Exception:
            ident = id(camera)
        if entry.sensors and entry.camera == ident:
            return
        self.unwatch_camera(entry)
        try:
            from pivy import coin
            for name in CAMERA_FIELDS:
                field = camera.getField(name)
                if field is None:
                    continue
                sensor = coin.SoFieldSensor(lambda *_a, e=entry: camera_moved(e), None)
                sensor.attach(field)
                entry.sensors.append(sensor)
            entry.camera = ident
        except Exception as exc:
            _log("camera not watched (%s)" % exc)
            self.unwatch_camera(entry)

    @staticmethod
    def unwatch_camera(entry):
        for sensor in entry.sensors:
            try:
                sensor.detach()
            except Exception as exc:
                _log("a camera sensor not detached (%s)" % exc)
        entry.sensors = []
        entry.camera = None

    @staticmethod
    def surface(port):
        fbo = 0
        try:
            getter = getattr(port, "defaultFramebufferObject", None)
            fbo = int(getter()) if getter is not None else 0
        except Exception:
            fbo = 0
        try:
            return (fbo, port.width(), port.height(), float(port.devicePixelRatioF()))
        except Exception:
            return (fbo, None, None, None)

    def app_filter(self, on):
        from PySide import QtWidgets
        from hybriddesign.gui import viewhook
        app = QtWidgets.QApplication.instance()
        if app is None or on == self.installed:
            return
        self._filters()
        if on:
            viewhook.register("render_hold", adopt)
            app.installEventFilter(self.input_filter)
        else:
            viewhook.unregister("render_hold")
            app.removeEventFilter(self.input_filter)
        self.installed = on


def _event_kinds():
    from PySide import QtCore
    T = QtCore.QEvent.Type if hasattr(QtCore.QEvent, "Type") else QtCore.QEvent

    def kinds(*names):
        return frozenset(getattr(T, n) for n in names if hasattr(T, n))
    return {
        "paint": getattr(T, "Paint"),
        "surface": kinds("Resize", "Show", "ParentChange", "WindowChangeInternal", "ScreenChangeInternal",
                         "DevicePixelRatioChange"),
        "press": kinds("MouseButtonPress", "MouseButtonDblClick", "TabletPress"),
        "release": kinds("MouseButtonRelease", "TabletRelease"),
        "other": kinds("MouseMove", "Wheel", "ContextMenu", "TouchBegin", "TouchUpdate", "TouchEnd", "TouchCancel",
                       "NativeGesture", "Gesture", "TabletMove", "DragEnter", "DragMove", "DragLeave", "Drop"),
    }


def _button(event):
    try:
        b = event.button()
        return getattr(b, "value", b)
    except Exception:
        return None


def _over_view(watched):
    b = backend()
    widget = watched
    for _ in range(8):
        if widget is None:
            return False
        try:
            if b.key(widget) in _input_keys:
                return True
            widget = widget.parentWidget()
        except Exception:
            return False
    return False


def _make_filters():
    from PySide import QtCore
    kinds = _event_kinds()
    paint_kind, surface_kinds = kinds["paint"], kinds["surface"]
    press_kinds, release_kinds, other_kinds = kinds["press"], kinds["release"], kinds["other"]
    timer_kind = QtCore.QEvent.Type.Timer

    class PaintFilter(QtCore.QObject):
        def eventFilter(self, watched, event):
            try:
                kind = event.type()
                if kind != paint_kind and kind not in surface_kinds:
                    return False
                entry = _ports.get(backend().key(watched))
                if entry is None:
                    return False
                if kind == paint_kind:
                    return paint(entry)
                surface_changed(entry)
            except Exception as exc:
                _log("paint filter: %s" % exc)
            return False

    class InputFilter(QtCore.QObject):
        def eventFilter(self, watched, event):
            try:
                if not watched.isWidgetType():
                    if event.type() == timer_kind:
                        static_objects.note(watched)
                    return False
                kind = event.type()
                if kind in press_kinds:
                    what = PRESS
                elif kind in release_kinds:
                    what = RELEASE
                elif kind in other_kinds:
                    what = OTHER
                else:
                    return False
                button = _button(event)
                if what == RELEASE and button in _pressed:
                    return mouse(RELEASE, button, True)
                if not _tokens:
                    return mouse(what, button, False)
                over = _over_view(watched)
                if not over and what != PRESS:
                    return False

                if mouse(what, button, over):
                    event.accept()
                    return True
            except Exception as exc:
                _log("input filter: %s" % exc)
            return False

    paint_filter, input_filter = PaintFilter(), InputFilter()
    paint_filter.setObjectName("hdRenderHoldPaint")
    input_filter.setObjectName("hdRenderHoldInput")
    return paint_filter, input_filter
