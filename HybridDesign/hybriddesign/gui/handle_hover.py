# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Handles on the model answer the cursor: lit under it, held while dragged (gui/draggers.py, gui/extrude_handle.py)."""
import collections
import colorsys
import time
import weakref

import FreeCAD as App

HOVER_GROW = 1.15
HOVER_OUTLINE_PX = 1.2
ACTIVE_OUTLINE_PX = 2.0
HOVER_WHITE = 0.35
REACH_SLACK = 1.25
REACH_MARGIN_PX = 8.0
SETTLE_MS = 80
TIP_OFFSET_PX = (18, 22)
STOCK_HIGHLIGHT = (0x0A / 255.0, 0xC8 / 255.0, 1.0)
STOCK_SELECTION = (0.0, 0xAB / 255.0, 1.0)

COSTS = collections.deque(maxlen=512)
STATS = {"moves": 0, "same": 0, "picks": 0}
_LIVE = weakref.WeakSet()


def _log(text):
    App.Console.PrintLog("[HD] handle hover: %s\n" % text)


def mix(a, b, t):
    return tuple(min(1.0, max(0.0, float(x) + (float(y) - float(x)) * t)) for x, y in zip(a, b))


def view_colours():
    try:
        from hybriddesign.gui import edge_highlight
        return edge_highlight.highlight_colour(), edge_highlight.selection_colour()
    except Exception:
        return STOCK_HIGHLIGHT, STOCK_SELECTION


def hover_colour(color):
    return mix(color, (1.0, 1.0, 1.0), HOVER_WHITE)


def active_colour(color):
    h, s, v = colorsys.rgb_to_hsv(*[min(1.0, max(0.0, float(c))) for c in color])
    return colorsys.hsv_to_rgb(h, min(1.0, s * 1.25 + 0.05), min(1.0, v * 1.3 + 0.08))


def hover_outline():
    return tuple(view_colours()[0])


def active_outline():
    return tuple(view_colours()[1])


def outline_group(color):
    from pivy import coin
    try:
        if not hasattr(coin, "SoDepthBuffer") or coin.SoType.fromName("SoDepthBuffer").isBad():
            return None, None
        group = coin.SoSeparator()
        depth = coin.SoDepthBuffer()
        depth.test = True
        depth.write = False
        depth.function = coin.SoDepthBuffer.LEQUAL
        group.addChild(depth)
        light = coin.SoLightModel()
        light.model = coin.SoLightModel.BASE_COLOR
        group.addChild(light)
        paint = coin.SoBaseColor()
        paint.rgb.setValue(*color)
        group.addChild(paint)
        return group, paint
    except Exception as exc:
        _log("no outline (%s)" % exc)
        return None, None


def rgb_of(paint):
    try:
        field = paint.rgb if hasattr(paint, "rgb") else paint.diffuseColor
        return tuple(round(float(c), 6) for c in field[0].getValue())
    except Exception:
        return None


_FILTER_TYPE = None


def _filter(watch):
    global _FILTER_TYPE
    if _FILTER_TYPE is None:
        from PySide import QtCore

        class _HandleHoverFilter(QtCore.QObject):
            def __init__(self, owner):
                super(_HandleHoverFilter, self).__init__()
                self.watch = owner

            @staticmethod
            def _point(event):
                position = event.position() if hasattr(event, "position") else event.pos()
                return int(position.x()), int(position.y())

            def eventFilter(self, _obj, event):
                from PySide import QtCore as _C
                watch = self.watch
                try:
                    kind = event.type()
                    if kind == _C.QEvent.MouseMove:
                        at = self._point(event)
                        watch.cursor_at = at
                        if event.buttons() != _C.Qt.NoButton:
                            watch.held()
                        else:
                            watch.moved(*at)
                    elif kind == _C.QEvent.MouseButtonPress:
                        watch.pressed()
                    elif kind == _C.QEvent.Leave:
                        watch.cursor_at = None
                        watch.set(None)
                    elif kind == _C.QEvent.Wheel:
                        watch.changed()
                except Exception as exc:
                    _log("event not handled (%s)" % exc)
                return False

        _FILTER_TYPE = _HandleHoverFilter
    return _FILTER_TYPE(watch)


class HoverWatch(object):
    def __init__(self, owner):
        self.owner = owner
        self.widget = None
        self.view = None
        self.filter = None
        self.key = None
        self.cursor_at = None
        self.asked = None
        self.cursor_set = False
        self.tip_shown = False
        self.timer = None

    def attach(self, view):
        from hybriddesign.gui import viewhook
        try:
            widget = viewhook.live_graphics_view(view)
        except Exception as exc:
            _log("no widget to watch (%s)" % exc)
            return False
        if self.widget is widget and self.filter is not None:
            self.view = view
            _LIVE.add(self)
            return True
        self.detach()
        self.filter = _filter(self)

        widget.installEventFilter(self.filter)
        viewhook.forget_on_destroy(self, widget)
        self.widget, self.view = widget, view
        self.asked = None
        _LIVE.add(self)
        return True

    def detach(self):
        _LIVE.discard(self)
        self._stop_timer()
        self.set(None)
        self._cursor(None)
        if self.filter is not None and self.widget is not None:
            try:
                self.widget.removeEventFilter(self.filter)
            except Exception:
                pass
        self.filter = None
        self.widget = None
        self.view = None
        self.asked = None
        self.cursor_at = None

    def _coin(self, x, y):
        from PySide import QtCore
        widget = self.widget
        viewport = widget.viewport()
        local = viewport.mapFrom(widget, QtCore.QPoint(int(x), int(y)))
        ratio = float(widget.devicePixelRatioF())
        return (int(round(local.x() * ratio)), int(round((viewport.height() - local.y() - 1) * ratio)))

    def moved(self, x, y):
        started = time.perf_counter()
        STATS["moves"] += 1
        if self.widget is None or self.view is None or getattr(self.owner, "dragging", False):
            return None
        at = self._coin(x, y)
        if at == self.asked:
            STATS["same"] += 1
            self._spent(started)
            return self.key
        self.asked = at
        try:
            key = self.owner.hover_probe(self.view, at[0], at[1])
        except Exception as exc:
            _log("probe: %s" % exc)
            key = None
        self.set(key)
        self._spent(started)
        return key

    @staticmethod
    def _spent(started):
        ms = (time.perf_counter() - started) * 1000.0
        COSTS.append(ms)
        try:
            from hybriddesign.gui import responsiveness
            responsiveness.hook_spent("handle hover", ms)
        except Exception:
            pass

    def held(self):
        if getattr(self.owner, "dragging", False):
            self._cursor("drag")
        elif self.key is not None:
            self.asked = None
            self.set(None)

    def pressed(self):
        self._tip(False)

    def changed(self):
        self.asked = None
        if self.cursor_at is None or self.widget is None:
            return
        try:
            from PySide import QtCore
            if self.timer is None:
                self.timer = QtCore.QTimer()
                self.timer.setSingleShot(True)
                self.timer.setInterval(SETTLE_MS)
                self.timer.timeout.connect(self._again)
            self.timer.start()
        except Exception as exc:
            _log("not asked again (%s)" % exc)

    def _again(self):
        if self.cursor_at is not None and self.widget is not None and not getattr(self.owner, "dragging", False):
            self.asked = None
            self.moved(*self.cursor_at)

    def _stop_timer(self):
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass

    def set(self, key):
        if key == self.key:
            return
        self.key = key
        try:
            self.owner.set_hover(key)
        except Exception as exc:
            _log("look not changed (%s)" % exc)
        if getattr(self.owner, "dragging", False):
            return
        self._cursor("hover" if key is not None else None)
        self._tip(key is not None)

    def drag_started(self):
        self._tip(False)
        self._cursor("drag")
        try:
            from PySide import QtCore

            QtCore.QTimer.singleShot(0, lambda: getattr(self.owner, "dragging", False) and self._cursor("drag"))
        except Exception:
            pass

    def drag_ended(self):
        self._cursor("hover" if self.key is not None else None)
        self.changed()

    def _cursor(self, which):
        widget = self.widget
        if widget is None:
            self.cursor_set = False
            return
        try:
            from PySide import QtCore
            viewport = widget.viewport()
            if which is None:
                if self.cursor_set:
                    viewport.unsetCursor()
                self.cursor_set = False
                return
            shape = QtCore.Qt.OpenHandCursor if which == "hover" else QtCore.Qt.ClosedHandCursor
            if not (self.cursor_set and viewport.testAttribute(QtCore.Qt.WA_SetCursor)
                    and viewport.cursor().shape() == shape):
                viewport.setCursor(shape)
            self.cursor_set = True
        except RuntimeError:
            self.widget = None
            self.cursor_set = False
        except Exception as exc:
            _log("cursor not set (%s)" % exc)

    def _tip(self, on):
        try:
            from PySide import QtCore, QtWidgets
            if not on:
                if self.tip_shown:
                    QtWidgets.QToolTip.hideText()
                self.tip_shown = False
                return
            if self.widget is None or self.cursor_at is None or self.key is None:
                return
            text = self.owner.hover_tip(self.key)
            if not text:
                return
            x, y = self.cursor_at
            glob = self.widget.mapToGlobal(QtCore.QPoint(int(x) + TIP_OFFSET_PX[0], int(y) + TIP_OFFSET_PX[1]))
            QtWidgets.QToolTip.showText(glob, text, self.widget)
            self.tip_shown = True
        except RuntimeError:
            self.tip_shown = False
        except Exception as exc:
            _log("tooltip: %s" % exc)

    def cursor_shape(self):
        try:
            return self.widget.viewport().cursor().shape() if self.widget is not None else None
        except Exception:
            return None


def _cpp(widget):
    try:
        import shiboken6 as shiboken
    except ImportError:
        import shiboken2 as shiboken
    return shiboken.getCppPointer(widget)[0]


def handle_at(view, x, y):
    if not _LIVE:
        return None
    try:
        from hybriddesign.gui import viewhook
        target = _cpp(viewhook.graphics_view(view))
    except Exception as exc:
        _log("no widget for a handle look-up (%s)" % exc)
        return None
    for watch in list(_LIVE):
        widget, own_view = watch.widget, watch.view
        if widget is None or own_view is None:
            continue
        try:
            if _cpp(widget) != target:
                continue
            key = watch.owner.hover_probe(own_view, x, y)
        except Exception as exc:
            _log("handle look-up: %s" % exc)
            continue
        if key is not None:
            return watch.owner, key
    return None


def reach_hit(reach, x, y):
    for cx, cy, radius in reach:
        dx, dy = x - cx, y - cy
        if dx * dx + dy * dy <= radius * radius:
            return True
    return False
