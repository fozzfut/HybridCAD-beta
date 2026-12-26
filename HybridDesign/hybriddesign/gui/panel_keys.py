# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Enter = OK, Esc = Cancel for every HybridDesign tool, wherever the keyboard focus is."""
import time

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

KEYS = (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Escape)
NUMBER = "0123456789.,-"
POLL_MS = 250
REINSTALL_TICKS = 4
RELEASE_WAIT_S = 2.0

DISABLE_ENV = "HD_PANEL_KEYS_OFF"

_state = {"filter": None, "timer": None, "release": None, "routed": []}


def _floating_panel():
    try:
        from hybriddesign.gui.panels import base
        panel = base.active_panel()
    except Exception:
        return None
    if panel is None or getattr(panel, "_finished", True):
        return None
    return panel if getattr(panel, "host", None) is not None else None


def _hd_panel():
    try:
        from hybriddesign.gui.panels import base
        panel = base.active_panel()
    except Exception:
        return None
    if panel is None or getattr(panel, "_finished", True):
        return None
    return panel


def _editing_sketch():
    try:
        from hybriddesign.gui import sketchmode
        return sketchmode.editing_sketch()
    except Exception:
        return None


def _picker():
    try:
        from hybriddesign.gui import sketch_tools
        picker = sketch_tools.active_picker()
        if picker is None:
            return None
        if sketch_tools.tool_widget() is not None:
            return None
        return picker
    except Exception:
        return None


def _dialog_open():
    try:
        return bool(Gui.Control.activeDialog())
    except Exception:
        return False


def target():
    floating = _floating_panel()
    if floating is not None:
        return ("floating", floating)
    panel = _hd_panel()
    if panel is not None:
        return ("task", panel)
    if _editing_sketch() is not None:
        picker = _picker()
        return ("picker", picker) if picker is not None else None
    if _dialog_open():
        return ("task", None)
    if _sketch_gate_waiting():
        return ("gate", None)
    return None


_gate_failures = {}
GATE_FAILURES_KEPT = 32


def _stop_gate_after(exc, what, was_waiting=False):
    import sys
    stopped, stop_failed = False, None
    commands = sys.modules.get("hybriddesign.gui.commands")
    if commands is not None:
        try:
            stopped = bool(commands.stop_waiting())
        except Exception as stop_exc:
            stop_failed = stop_exc
    key = (what, str(exc))
    first = key not in _gate_failures
    if first:
        _gate_failures[key] = None
        while len(_gate_failures) > GATE_FAILURES_KEPT:
            del _gate_failures[next(iter(_gate_failures))]
    if stopped:
        App.Console.PrintWarning("[HD] Create Sketch stopped waiting: %s failed (%s)\n" % (what, exc))
    elif was_waiting:
        App.Console.PrintWarning("[HD] Create Sketch: %s failed (%s) while it waited; the wait was ended\n"
                                 % (what, exc))
    elif first and stop_failed is not None:
        App.Console.PrintWarning("[HD] Create Sketch: %s failed (%s)\n" % (what, exc))
    elif first:
        App.Console.PrintWarning("[HD] Create Sketch: %s failed (%s), nothing was waiting\n" % (what, exc))
    else:
        App.Console.PrintLog("[HD] Create Sketch: %s failed again (%s)%s\n"
                             % (what, exc, "" if stop_failed is not None else ", nothing was waiting"))
    if stop_failed is not None:
        (App.Console.PrintWarning if (stopped or was_waiting or first) else App.Console.PrintLog)(
            "[HD] Create Sketch could not end its wait cleanly: %s\n" % stop_failed)
    return stopped


def _sketch_gate_waiting():
    try:
        from hybriddesign.gui import commands
        return commands.sketch_gate_waiting()
    except Exception as exc:
        _stop_gate_after(exc, "the check for its wait")
        return False


def _is_editor(widget):
    if isinstance(widget, (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QTextEdit,
                           QtWidgets.QPlainTextEdit)):
        return True
    return isinstance(widget, QtWidgets.QComboBox) and widget.isEditable()


def scope(widget):
    if widget is None or not isinstance(widget, QtWidgets.QWidget):
        return None
    if _is_editor(widget):
        return None
    main = Gui.getMainWindow()
    if widget is main:
        return "main"
    w = widget
    while w is not None:
        if w.inherits("Gui::View3DInventorViewer") or w.inherits("Gui::View3DInventor"):
            return "view"
        if w.inherits("Gui::TreeWidget"):
            return "tree"
        if w.inherits("Gui::TaskView::TaskView"):
            return "tasks"
        if w.isWindow():
            return None
        w = w.parentWidget()
    return None


def _busy():
    app = QtWidgets.QApplication
    if app.activePopupWidget() is not None or app.activeModalWidget() is not None:
        return True
    return app.mouseButtons() != QtCore.Qt.NoButton


def _in_edit():
    try:
        gdoc = Gui.ActiveDocument
        return gdoc is not None and gdoc.getInEdit() is not None
    except Exception:
        return False


def decide(widget, key):
    if key not in KEYS or _busy():
        return None
    where = scope(widget)
    if where is None:
        return None
    goal = target()
    if goal is None:
        return None
    kind, thing = goal
    if where == "tasks" and kind != "floating":
        return None
    escape = key == QtCore.Qt.Key_Escape
    if kind == "picker":
        return ("cancel_picker", thing) if escape else None
    if kind == "gate":
        return ("cancel_gate", None) if escape else None
    if kind == "task" and thing is None and escape and where == "view" and _in_edit():
        return None
    return (("cancel" if escape else "ok"), goal)


def number_box(form):
    boxes = [box for box in form.findChildren(QtWidgets.QAbstractSpinBox)
             if box.isVisible() and box.isEnabled() and not box.isReadOnly()]
    last = form.focusWidget()
    return next((box for box in boxes if box == last), boxes[0] if boxes else None)


def _box_for(widget, event):
    text = event.text()
    if len(text) != 1 or text not in NUMBER or _busy() or scope(widget) is None or isinstance(widget, QtWidgets.QComboBox):
        return None
    if event.modifiers() not in (QtCore.Qt.NoModifier, QtCore.Qt.KeypadModifier):
        return None
    goal = target()
    if goal is None or goal[0] not in ("floating", "task"):
        return None
    form = goal[1].form if goal[1] is not None else _task_view()
    return number_box(form) if form is not None else None


def _task_view(panel=None):
    if panel is not None:
        try:
            w = panel.form
            while w is not None:
                if w.inherits("Gui::TaskView::TaskView"):
                    return w
                w = w.parentWidget()
        except RuntimeError:
            return None

    main = Gui.getMainWindow()
    dock = main.findChild(QtWidgets.QDockWidget, "Tasks")
    found = None
    for root in ([dock] if dock is not None else []) + [main]:
        for w in root.findChildren(QtWidgets.QWidget):
            try:
                if not w.inherits("Gui::TaskView::TaskView"):
                    continue
                if w.isVisible() and any(b.isVisible() for b in w.findChildren(QtWidgets.QDialogButtonBox)):
                    return w
                found = found or w
            except RuntimeError:
                continue
    return found


def _say(message):
    try:
        from hybriddesign.gui import commands
        commands.report_hint(message)
    except Exception:
        pass


def _ok_blocked(panel):
    if panel is None:
        return ""
    try:
        button = panel.ok_button()
        if button is not None and not button.isEnabled():
            missing = panel.refresh_ok()
            if not missing and button.isEnabled():
                return ""
            return missing or getattr(panel, "_guidance", "") or "OK is not available yet"
    except RuntimeError:
        pass
    return ""


def run(action, goal):
    _state["routed"].append(action)
    del _state["routed"][:-20]
    if action == "cancel_gate":
        try:
            from hybriddesign.gui import commands
            commands.cancel_sketch_gate(say=True)
        except Exception as exc:
            _stop_gate_after(exc, "Esc", was_waiting=True)
        return
    if action == "cancel_picker":
        tool = goal
        try:
            if tool.active:
                tool.cancel()
                tool._clear()
                _say("%s cancelled" % tool.title)
        except Exception as exc:
            App.Console.PrintLog("[HD] Esc: the picking tool did not stop: %s\n" % exc)
        return
    kind, panel = goal
    if panel is not None and getattr(panel, "_finished", True):
        return
    if kind == "floating":
        host = getattr(panel, "host", None)
        if host is None:
            return
        try:
            if action == "cancel":
                host.reject()
                return
            button = host.buttons.button(QtWidgets.QDialogButtonBox.Ok)
            if button is not None and button.isEnabled():
                button.click()
            else:
                _say(_ok_blocked(panel) or "OK is not available yet")
        except RuntimeError:
            pass
        return
    if action == "ok":
        blocked = _ok_blocked(panel)
        if blocked:
            _say(blocked)
            return
    view = _task_view(panel)
    if view is None:
        if panel is not None:
            (panel.reject if action == "cancel" else panel.accept)()
        return
    key = QtCore.Qt.Key_Escape if action == "cancel" else QtCore.Qt.Key_Return
    QtWidgets.QApplication.sendEvent(view, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, key, QtCore.Qt.NoModifier))


def _origin(focus, watched):
    if focus is None or watched is None:
        return focus or watched
    try:
        if focus is watched or watched.isAncestorOf(focus) or focus.isAncestorOf(watched):
            return focus
        if focus.window() is not watched.window():
            return watched
    except (RuntimeError, AttributeError, TypeError):
        return focus
    return focus


class _Keys(QtCore.QObject):
    def eventFilter(self, watched, event):
        try:
            kind = event.type()
            if kind == QtCore.QEvent.KeyRelease:
                return self._release(event)
            if kind != QtCore.QEvent.KeyPress and kind != QtCore.QEvent.ShortcutOverride:
                return False
            key = event.key()
            if key not in KEYS:
                box = _box_for(_origin(QtWidgets.QApplication.focusWidget(), watched), event)
                if box is None:
                    return False
                event.accept()
                if kind == QtCore.QEvent.KeyPress:
                    box.setFocus()
                    box.selectAll()
                    QtWidgets.QApplication.sendEvent(
                        box, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, key, event.modifiers(), event.text()))
                return True
            if event.modifiers() not in (QtCore.Qt.NoModifier, QtCore.Qt.KeypadModifier):
                return False

            origin = _origin(QtWidgets.QApplication.focusWidget(), watched)
            decision = decide(origin, key)
            if decision is None:
                return False
            if decision[1] is not None and getattr(decision[1], "__getitem__", None) and decision[1][0] == "task" \
                    and watched.inherits("Gui::TaskView::TaskView"):
                return False
            event.accept()
            if kind == QtCore.QEvent.KeyPress:
                _state["release"] = (key, time.monotonic())
                if not event.isAutoRepeat():
                    action, goal = decision
                    QtCore.QTimer.singleShot(0, lambda a=action, g=goal: run(a, g))
            return True
        except Exception:
            return False

    @staticmethod
    def _release(event):
        held = _state["release"]
        try:
            if held is not None and event.key() == held[0]:
                if not event.isAutoRepeat():
                    _state["release"] = None
                event.accept()
                return True
        except Exception:
            pass
        return False


def disabled():
    import os
    return bool(os.environ.get(DISABLE_ENV))


def _watched(goal):
    main = Gui.getMainWindow()
    if main is None:
        return []
    out = [main]
    groups = [(QtWidgets.QGraphicsView, "Gui::View3DInventorViewer", main),
              (QtWidgets.QTreeWidget, "Gui::TreeWidget", main)]
    if goal is not None and goal[0] in ("floating", "task"):
        dock = main.findChild(QtWidgets.QDockWidget, "Tasks")
        if dock is not None:
            groups.append((QtWidgets.QWidget, "Gui::TaskView::TaskView", dock))
    for kind, name, root in groups:
        try:
            found = root.findChildren(kind)
        except RuntimeError:
            continue
        for w in found:
            try:
                if w.inherits(name):
                    out.append(w)
            except RuntimeError:
                continue
    return out


def _install(goal):
    keys = _state["filter"]
    for widget in _watched(goal):
        try:
            widget.installEventFilter(keys)
        except RuntimeError:
            continue


def arm():
    if disabled():
        return False
    goal = target()
    if goal is None:
        return _state["filter"] is not None
    if _state["filter"] is None:
        _state["filter"] = _Keys()
        timer = QtCore.QTimer()
        timer.setInterval(POLL_MS)
        timer.timeout.connect(_check)
        timer.start()
        _state["timer"] = timer
    _install(goal)
    return True


def _check():
    held = _state["release"]
    if held is not None and time.monotonic() - held[1] < RELEASE_WAIT_S:
        return
    _state["release"] = None
    goal = target()
    if goal is None:
        disarm()
        return
    _state["ticks"] = _state.get("ticks", 0) + 1
    if _state["ticks"] % REINSTALL_TICKS == 0:
        _install(goal)


def disarm():
    keys, _state["filter"] = _state["filter"], None
    timer, _state["timer"] = _state["timer"], None
    _state["release"] = None
    if timer is not None:
        try:
            timer.stop()
        except RuntimeError:
            pass
    if keys is not None:
        for widget in _watched(("floating", None)):
            try:
                widget.removeEventFilter(keys)
            except RuntimeError:
                continue


def armed():
    return _state["filter"] is not None


def routed():
    return list(_state["routed"])
