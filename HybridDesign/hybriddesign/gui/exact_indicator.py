# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The "exact geometry" indicator: where an operation finishing in the background (gui/background.py) says how far it is - "Exact geometry: 3 of 12" while parts are being computed, "Model up to date" otherwise."""
import FreeCAD as App

NAME = "HD_ExactGeometry"
DOCK_NAME = "HD_ExactGeometryDock"
LABEL_NAME = "HD_ExactGeometryStatus"
UP_TO_DATE = "Model up to date"
_state = {"installed": False, "label": None, "dock": None}
_icons = {}


def _icon(busy):
    import os
    from hybriddesign.gui import commands
    name = "ExactGeometryBusy" if busy else NAME
    path = os.path.join(commands.ICON_DIR, name + ".svg")
    try:
        from hybriddesign.gui import theme
        return theme.icon_path(path)
    except Exception:
        return path


class Indicator(object):
    name = NAME
    accel = ""
    text = UP_TO_DATE

    def GetResources(self):
        return {"MenuText": UP_TO_DATE, "ToolTip": "Exact geometry: up to date. While an operation finishes in the "
                "background its parts are listed here.", "Pixmap": _icon(False)}

    def IsActive(self):
        return True

    def Activated(self):
        show_list()


def _actions():
    try:
        import FreeCADGui as Gui
        cmd = Gui.Command.get(NAME)
        return list(cmd.getAction()) if cmd is not None else []
    except Exception:
        return []


def lines(manager):
    job = manager.job if manager.job is not None else None
    if job is None:
        return []
    return [(p.label, p.state + ("" if not p.note else ": " + p.note)) for p in job.parts]


def update(manager):
    from PySide import QtGui
    text = manager.text()
    busy = manager.running()
    tip = text
    if busy:
        tip = "%s - %s.\nClick: the parts in work. Esc or Undo stops it and takes it back." % (text, manager.job.title)

    path = _icon(busy)
    icon = _icons.get(path)
    if icon is None:
        icon = _icons[path] = QtGui.QIcon(path)
    for a in _actions():
        try:
            a.setText(text)
            a.setToolTip(tip)
            a.setStatusTip(tip)
            if a.icon().cacheKey() != icon.cacheKey():
                a.setIcon(icon)
        except RuntimeError:
            continue
    label = _state.get("label")
    if label is not None:
        try:
            label.setText(text if busy else "")
            label.setToolTip(tip if busy else "")
        except RuntimeError:
            _state["label"] = None
    dock = _state.get("dock")
    if dock is not None:
        try:
            shown = (text, manager.job.title if busy else None, tuple(lines(manager)), busy)
            if _state.get("dock_shown") != shown:
                dock.widget().refresh(manager)
                _state["dock_shown"] = shown
        except RuntimeError:
            _state["dock"] = None


def show_list():
    from PySide import QtGui, QtWidgets
    from hybriddesign.gui import background
    m = background.manager()
    menu = QtWidgets.QMenu()
    menu.setObjectName("HD_ExactGeometryMenu")
    if not m.running():
        last = m.last
        title = UP_TO_DATE if last is None else "%s - %s" % (UP_TO_DATE, last.title)
        a = menu.addAction(title)
        a.setEnabled(False)
        if last is not None and last.state == "failed" and last.reopen is not None:
            menu.addSeparator()
            reason = background._said(last.error) if last.error is not None else None

            menu.addAction("Open %s again with the same values" % last.title, _call(last.reopen, reason))
    else:
        head = menu.addAction("%s - %s" % (m.text(), m.job.title))
        head.setEnabled(False)
        menu.addSeparator()
        for label, state in lines(m):
            a = menu.addAction("%s - %s" % (label, state))
            a.setEnabled(False)
        menu.addSeparator()
        menu.addAction("Stop and take it back (Esc)", lambda: m.cancel("stopped"))
    _state["menu"] = menu
    menu.popup(QtGui.QCursor.pos())
    return menu


def _make_label():
    from PySide import QtCore, QtWidgets

    class Label(QtWidgets.QLabel):
        def mousePressEvent(self, event):
            if self.text():
                QtCore.QTimer.singleShot(0, show_list)

    label = Label()
    label.setObjectName(LABEL_NAME)
    return label


def _make_dock():
    from PySide import QtCore, QtWidgets

    class Body(QtWidgets.QWidget):
        def __init__(self):
            super().__init__()
            layout = QtWidgets.QVBoxLayout(self)
            layout.setContentsMargins(6, 4, 6, 4)
            self.head = QtWidgets.QLabel(UP_TO_DATE)
            self.parts = QtWidgets.QListWidget()
            self.stop = QtWidgets.QPushButton("Stop and take it back")
            self.stop.clicked.connect(self._stop)
            layout.addWidget(self.head)
            layout.addWidget(self.parts)
            layout.addWidget(self.stop)
            self.stop.setEnabled(False)

        def _stop(self):
            from hybriddesign.gui import background
            background.manager().cancel("stopped")

        def refresh(self, manager):
            self.head.setText(manager.text() + ("" if not manager.running() else " - " + manager.job.title))
            self.parts.clear()
            for label, state in lines(manager):
                self.parts.addItem("%s - %s" % (label, state))
            self.stop.setEnabled(manager.running())

    dock = QtWidgets.QDockWidget("Exact geometry")
    dock.setObjectName(DOCK_NAME)
    dock.setWidget(Body())
    dock.setAllowedAreas(QtCore.Qt.AllDockWidgetAreas)
    return dock


def _adopt_held_views(_manager):
    from hybriddesign.gui import render_hold
    render_hold.adopt()


def install():
    if _state["installed"]:
        return True
    try:
        import FreeCADGui as Gui
        from PySide import QtCore
        from hybriddesign.gui import background
        window = Gui.getMainWindow()
        from hybriddesign.gui import status
        label = status.add_permanent(_make_label())
        _state["label"] = label
        dock = _make_dock()
        window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
        dock.hide()
        _state["dock"] = dock
        background.LISTENERS.append(update)

        from hybriddesign.gui import job_progress
        background.LISTENERS.append(job_progress.update)
        background.LISTENERS.append(_adopt_held_views)
        _state["installed"] = True
        update(background.manager())
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] the exact geometry indicator is not installed: %s\n" % exc)
        return False


def installed():
    return _state["installed"]


def _call(fn, *args):
    return lambda: fn(*args)
