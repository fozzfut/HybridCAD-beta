# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Frames during a background job: the 3D views are painted at most once per FRAME_MS while the job runs."""
import os
import time

import FreeCAD as App

from hybriddesign.gui import static_objects

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "JobFrameMs"


FRAME_MS = 0
INTERACT_S = 0.5
stats = {"started": 0, "frames": 0, "interactions": 0}
_active = [None]


def _log(text):
    App.Console.PrintLog("[HD] job frames: %s\n" % text)


def frame_ms():
    if os.environ.get("HD_JOB_FRAMES") == "0":
        return 0
    return max(0, App.ParamGet(PARAM).GetInt(KEY, FRAME_MS))


def _views():
    from hybriddesign.gui import viewhook
    out = []
    for _name, gdoc in viewhook.gui_documents():
        try:
            views = gdoc.mdiViewsOfType("Gui::View3DInventor")
        except Exception:
            continue
        for view in views:
            try:
                widget = view.graphicsView()
                root = view.getViewer().getSoRenderManager().getSceneGraph()
            except Exception:
                continue
            if widget is not None and root is not None:
                out.append((widget, root))
    return out


def _make_throttle(period_ms):
    from PySide import QtCore, QtWidgets

    class Throttle(QtCore.QObject):
        INPUT = (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.MouseButtonDblClick,
                 QtCore.QEvent.Wheel, QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease, QtCore.QEvent.TouchBegin,
                 QtCore.QEvent.TouchUpdate, QtCore.QEvent.NativeGesture)

        def __init__(self):
            super().__init__()
            self.setObjectName("hdJobFrames")
            self.ports = {}
            self.until = 0.0
            self.period = period_ms / 1000.0
            self.timer = QtCore.QTimer(self)
            self.timer.setInterval(period_ms)
            self.timer.timeout.connect(self.frame)

        def start(self):
            now = time.perf_counter()
            for widget, _root in _views():
                port = widget.viewport() if hasattr(widget, "viewport") else widget
                if port is None or id(port) in self.ports:
                    continue
                port.installEventFilter(self)
                self.ports[id(port)] = [port, now, False]
            QtWidgets.QApplication.instance().installEventFilter(self)
            self.timer.start()

        def stop(self):
            self.timer.stop()
            app = QtWidgets.QApplication.instance()
            try:
                app.removeEventFilter(self)
            except Exception:
                pass
            for port, _last, held in list(self.ports.values()):
                try:
                    port.removeEventFilter(self)
                    if held:
                        port.update()
                except Exception:
                    pass
            self.ports = {}

        def frame(self):
            for entry in list(self.ports.values()):
                if entry[2]:
                    entry[2] = False
                    stats["frames"] += 1
                    try:
                        entry[0].update()
                    except Exception:
                        pass

        def eventFilter(self, watched, event):
            kind = event.type()
            if kind == QtCore.QEvent.Timer:
                static_objects.note(watched)
                return False
            if kind == QtCore.QEvent.Paint:
                entry = self.ports.get(id(watched))
                if entry is None or entry[0] is not watched:
                    return False
                now = time.perf_counter()
                if now < self.until or now - entry[1] >= self.period:
                    entry[1] = now
                    return False
                entry[2] = True
                return True
            if kind in self.INPUT or (kind == QtCore.QEvent.MouseMove and self._dragging(event)
                                      and self._over_view(watched)):
                if time.perf_counter() >= self.until:
                    stats["interactions"] += 1
                self.until = time.perf_counter() + INTERACT_S
                for entry in self.ports.values():
                    if entry[2]:
                        entry[2] = False
                        try:
                            entry[0].update()
                        except Exception:
                            pass
            return False

        @staticmethod
        def _dragging(event):
            try:
                return event.buttons() != QtCore.Qt.NoButton
            except Exception:
                return False

        def _over_view(self, watched):
            for port, _l, _h in self.ports.values():
                try:
                    if watched is port or port.isAncestorOf(watched) or watched.isAncestorOf(port):
                        return True
                except Exception:
                    pass
            return False

    return Throttle()


def start():
    stop()
    period = frame_ms()
    if period <= 0 or not App.GuiUp:
        return False
    try:
        throttle = _make_throttle(period)
        throttle.start()
    except Exception as exc:
        _log("not started (%s)" % exc)
        return False
    _active[0] = throttle
    stats["started"] += 1
    return True


def stop():
    throttle, _active[0] = _active[0], None
    if throttle is None:
        return
    try:
        throttle.stop()
    except Exception as exc:
        _log("not stopped cleanly (%s)" % exc)


def active():
    return _active[0] is not None
