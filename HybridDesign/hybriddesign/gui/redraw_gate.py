# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""One picture per recompute: the 3D view is not painted in the middle of doc.recompute()."""
import os
import time

import FreeCAD as App
from hybriddesign import main_thread

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "RedrawGate"
GUARD_MS = 3000
BAR_AFTER_MS = 1500
BAR_REST_S = 1.0

_hook = None
_closed = {}
_in_effect = {}
_serial = [0]
stats = {"closed": 0, "opened": 0, "guarded": 0}
_bar = {"widget": None, "timer": None, "last": -1e9, "drawn": False}


def _log(text):
    App.Console.PrintLog("[HD] redraw gate: %s\n" % text)


def enabled():
    if os.environ.get("HD_REDRAW_GATE") == "0":
        return False
    return App.ParamGet(PARAM).GetBool(KEY, True)


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))
    return bool(on)


def widgets(doc_name):
    out = []
    try:
        import FreeCADGui as Gui
        gdoc = Gui.getDocument(doc_name)
    except Exception:
        return out
    try:
        views = gdoc.mdiViewsOfType("Gui::View3DInventor")
    except Exception:
        views = []
    for view in views:
        try:
            widget = view.graphicsView()
        except Exception:
            continue
        if widget is not None:
            out.append(widget)
    return out


def close(doc_name):
    if doc_name in _closed:
        return 0
    from hybriddesign.gui import render_hold
    stopped = []
    for widget in widgets(doc_name):
        if render_hold.holds(widget):
            continue
        try:
            if widget.updatesEnabled():
                widget.setUpdatesEnabled(False)
                stopped.append(widget)
        except Exception:
            pass
    if not stopped:
        return 0
    _closed[doc_name] = stopped
    _serial[0] += 1
    _in_effect[doc_name] = serial = _serial[0]
    stats["closed"] += 1
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(GUARD_MS, lambda name=doc_name, serial=serial: watchdog(name, serial))
    except Exception:
        pass
    return len(stopped)


def watchdog(doc_name, serial):
    if _in_effect.get(doc_name) != serial:
        return 0
    return open(doc_name, guarded=True)


def open(doc_name, guarded=False):
    _in_effect.pop(doc_name, None)
    stopped = _closed.pop(doc_name, None)
    if not stopped:
        return 0
    n = 0
    for widget in stopped:
        try:
            widget.setUpdatesEnabled(True)
            n += 1
        except Exception:
            pass
    if guarded:
        stats["guarded"] += 1
        _log("%s: the view was re-enabled by the watchdog" % doc_name)
    else:
        stats["opened"] += 1
    return n


def _progress_bar():
    from PySide import QtWidgets
    import FreeCADGui as Gui
    widget = _bar["widget"]
    try:
        if widget is not None:
            widget.objectName()
            return widget
    except RuntimeError:
        pass
    main = Gui.getMainWindow()
    _bar["widget"] = main.findChild(QtWidgets.QProgressBar, "progressBar") if main is not None else None
    return _bar["widget"]


def quiet_bar():
    now = time.perf_counter()
    more, _bar["last"] = now - _bar["last"] < BAR_REST_S, now
    if more and _bar["drawn"]:
        return False
    widget = _progress_bar()
    if widget is None or not widget.updatesEnabled():
        return False
    from PySide import QtCore
    if _bar["timer"] is None:
        _bar["timer"] = QtCore.QTimer()
        _bar["timer"].setSingleShot(True)
        _bar["timer"].timeout.connect(show_bar)
    _bar["drawn"] = False
    widget.setUpdatesEnabled(False)
    _bar["timer"].start(BAR_AFTER_MS)
    return True


def show_bar():
    _bar["drawn"] = True
    if _bar["timer"] is not None:
        _bar["timer"].stop()
    widget = _progress_bar()
    if widget is not None and not widget.updatesEnabled():
        widget.setUpdatesEnabled(True)


def open_all():
    for name in list(_closed):
        open(name)


def closed():
    return list(_closed)


class _AppHook(object):
    def slotBeforeRecomputeDocument(self, doc):
        if not enabled():
            return
        try:
            quiet_bar()
        except Exception as exc:
            _log("the progress bar was left as it is (%s)" % exc)
        try:
            close(doc.Name)
        except Exception as exc:
            _log("%s: not closed (%s)" % (doc.Name, exc))

    def slotRecomputedDocument(self, doc):
        _bar["last"] = time.perf_counter()
        try:
            open(doc.Name)
        except Exception as exc:
            _log("%s: not opened (%s)" % (doc.Name, exc))

    def slotDeletedDocument(self, doc):
        _closed.pop(doc.Name, None)
        _in_effect.pop(doc.Name, None)


def install():
    global _hook
    if not App.GuiUp:
        return None
    if _hook is None:
        _hook = _AppHook()
        main_thread.add_app_observer(_hook)
    return _hook


def uninstall():
    global _hook
    open_all()
    show_bar()
    if _hook is not None:
        try:
            main_thread.remove_app_observer(_hook)
        except Exception:
            pass
        _hook = None


def installed():
    return _hook is not None
