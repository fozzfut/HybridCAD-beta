# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Undo and Redo while a Press Pull preview works: held back during a trial edit, and not repeated before the panel has put back the step a Ctrl+Z took."""
import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign.gui import static_objects

COMMANDS = ("Std_Undo", "Std_Redo")
_state = {"installed": False, "queued": [], "put_back": None, "held": [], "keys": None, "run": None,
          "panel_undo": None, "keeping": False, "finishing": None, "finishing_undo": None, "agent": False}


def blocked():
    from hybriddesign.ops import press_pull
    return (press_pull.trial_running() or _state["put_back"] is not None
            or _state["panel_undo"] is not None or _state["finishing"] is not None or _state["agent"])


def hold_agent(on):
    install()
    _state["agent"] = bool(on)
    if on:
        hold_keys()
        _hold_actions()
    else:
        _release_actions()
        if not blocked():
            release_keys()


def _agent_refuses():
    if not _state["agent"]:
        return False
    try:
        from hybriddesign.gui import agent_lock
        s = agent_lock.session_of(App.ActiveDocument)
        if s is not None:
            from hybriddesign.gui.commands import report_hint
            report_hint(agent_lock.message(s))
    except Exception:
        pass
    return True


def finishing():
    return _state["finishing"]


def hold_finishing(label, undo=None):
    install()
    _state["finishing"] = label
    _state["finishing_undo"] = undo
    hold_keys()
    _hold_actions()


def release_finishing():
    _state["finishing"] = None
    _state["finishing_undo"] = None
    _release_actions()
    if not blocked():
        release_keys()
    if _state["queued"] and not blocked():
        QtCore.QTimer.singleShot(0, _replay)


def hold_for_panel(cancel):
    install()
    _state["panel_undo"] = cancel
    hold_keys()
    _hold_actions()


def release_panel():
    _state["panel_undo"] = None
    _release_actions()
    if not blocked():
        release_keys()


def _panel_cancel(name="Std_Undo"):
    cancel = _state["panel_undo"]
    if cancel is None and _state["finishing_undo"] is not None:
        App.Console.PrintLog("[HD] Undo while %s finishes: it is stopped and taken back\n" % _state["finishing"])
        QtCore.QTimer.singleShot(0, lambda undo=_state["finishing_undo"]: _finishing_undo(undo, name))
        return True
    if cancel is None:
        return False
    App.Console.PrintLog("[HD] Undo with a preview panel open: the panel is cancelled instead\n")
    QtCore.QTimer.singleShot(0, cancel)
    return True


def _finishing_undo(undo, name):
    if undo() is False:
        _state["queued"].append(name)
        if not blocked():
            _replay()


def _recomputing():
    try:
        return any(getattr(doc, "Recomputing", False) for doc in App.listDocuments().values())
    except Exception:
        return False


def _actions():
    try:
        window = Gui.getMainWindow()
        kind = getattr(QtGui, "QAction", None) or QtWidgets.QAction
        return [a for a in window.findChildren(kind) if a.objectName() in COMMANDS]
    except Exception:
        return []


def _hold_actions():
    for action in _actions():
        try:
            if not any(a is action for a, _was in _state["held"]):
                _state["held"].append((action, action.isEnabled()))
                try:
                    action.changed.connect(_keep_held)
                except Exception:
                    pass
            if action.isEnabled():
                action.setEnabled(False)
        except RuntimeError:
            continue


def _keep_held():
    if _state["keeping"] or not blocked():
        return
    _state["keeping"] = True
    try:
        for action, _was in _state["held"]:
            try:
                if action.isEnabled():
                    action.setEnabled(False)
            except RuntimeError:
                continue
    finally:
        _state["keeping"] = False


def _release_actions():
    if blocked():
        return
    held, _state["held"] = _state["held"], []
    for action, was_enabled in held:
        try:
            action.changed.disconnect(_keep_held)
        except Exception:
            pass
        try:
            action.setEnabled(was_enabled)
        except RuntimeError:
            continue


def _key_command(event):
    try:
        key, modifiers = event.key(), event.modifiers()
    except Exception:
        return None
    if not modifiers & QtCore.Qt.ControlModifier:
        return None
    if key == QtCore.Qt.Key_Z:
        return "Std_Redo" if modifiers & QtCore.Qt.ShiftModifier else "Std_Undo"
    if key == QtCore.Qt.Key_Y:
        return "Std_Redo"
    return None


class _Keys(QtCore.QObject):
    def eventFilter(self, watched, event):
        try:
            kind = event.type()
            if kind == QtCore.QEvent.Timer:
                static_objects.note(watched)
            if kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
                return False
            name = _key_command(event)
            if name is None or not blocked():
                return False
            if _state["agent"]:
                if kind == QtCore.QEvent.KeyPress:
                    _agent_refuses()
                event.accept()
                return True
            if kind == QtCore.QEvent.KeyPress:
                if not _panel_cancel(name):
                    _state["queued"].append(name)
            event.accept()
            return True
        except Exception:
            return False


def install():
    if _state["installed"]:
        return
    from hybriddesign.ops import press_pull
    original = Gui.runCommand

    def run_command(name, *args, **kwargs):
        if name in COMMANDS and _agent_refuses():
            return None
        if name in COMMANDS and blocked():
            if not _panel_cancel(name):
                _state["queued"].append(name)
            return None
        return original(name, *args, **kwargs)
    Gui.runCommand = run_command
    _state["run"] = original
    press_pull.TRIAL_HOOKS.append(_trial_hook)
    _state["installed"] = True


def hold_keys():
    if _state["keys"] is not None:
        return
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    keys = _Keys()
    app.installEventFilter(keys)
    _state["keys"] = keys


def release_keys():
    keys, _state["keys"] = _state["keys"], None
    if keys is None:
        return
    try:
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.removeEventFilter(keys)
    except RuntimeError:
        pass


def _trial_hook(starting):
    if starting:
        _hold_actions()
        return
    _release_actions()
    if _state["queued"]:
        QtCore.QTimer.singleShot(0, _replay)


def _replay():
    from hybriddesign.ops import press_pull
    if blocked() or not _state["queued"]:
        return
    if _recomputing():
        QtCore.QTimer.singleShot(50, _replay)
        return
    queued, _state["queued"] = _state["queued"], []
    for name in queued:
        try:
            Gui.runCommand(name)
        except Exception as exc:
            App.Console.PrintLog("[HD] a held-back %s did not run: %s\n" % (name, exc))


def expect_put_back(callback):
    _state["put_back"] = callback
    _hold_actions()


def put_back_done(callback=None):
    if callback is None or _state["put_back"] == callback:
        _state["put_back"] = None
    _release_actions()
    if _state["queued"] and not blocked():
        QtCore.QTimer.singleShot(0, _replay)
