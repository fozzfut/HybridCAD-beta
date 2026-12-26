# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Many small changes of the scene, one new picture."""
import time

import FreeCAD as App

SHOW_MS = 400
REST_S = 0.25

_timer = [None]
_mouse = {"at": None, "since": 0.0}
STATS = {"changes": 0, "pictures": 0}


def _roots():
    from hybriddesign.gui import view_lod
    out = []
    for view in view_lod.all_3d_views():
        try:
            root = view.getViewer().getSoRenderManager().getSceneGraph()
            if root is not None and root.isNotifyEnabled():
                out.append(root)
        except Exception:
            continue
    return out


class changes(object):
    def __enter__(self):
        self.roots = _roots()
        for root in self.roots:
            root.enableNotify(False)
        return self

    def __exit__(self, *_exc):
        for root in self.roots:
            root.enableNotify(True)
        return False


def show_soon():
    STATS["changes"] += 1
    if _timer[0] is None:
        from PySide import QtCore
        t = QtCore.QTimer()
        t.setSingleShot(True)
        t.timeout.connect(show)
        _timer[0] = t
    if not _timer[0].isActive():
        _timer[0].start(SHOW_MS)


def show():
    if _timer[0] is not None:
        _timer[0].stop()
    from hybriddesign.gui import view_lod
    STATS["pictures"] += 1
    for view in view_lod.all_3d_views():
        try:
            view.getViewer().getSoRenderManager().scheduleRedraw()
        except Exception as exc:
            App.Console.PrintLog("[HD] a view was not drawn again: %s\n" % exc)


def owed():
    return _timer[0] is not None and _timer[0].isActive()


def hands_off():
    from PySide import QtCore, QtGui, QtWidgets
    if QtWidgets.QApplication.applicationState() != QtCore.Qt.ApplicationActive:
        return True
    now, at = time.perf_counter(), QtGui.QCursor.pos()
    where = at.x(), at.y()
    if where != _mouse["at"] or QtWidgets.QApplication.mouseButtons() != QtCore.Qt.NoButton:
        _mouse["at"], _mouse["since"] = where, now
        return False
    return now - _mouse["since"] >= REST_S
