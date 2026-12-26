# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Warm-up in idle time: HybridDesign's modules imported while the user does nothing, not at their first use."""
import os
import pkgutil
import sys
import time

import FreeCAD as App

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
IDLE_S = 2.0
TICK_MS = 150
START_DELAY_MS = 4000
PACKAGES = ("hybriddesign.ops", "hybriddesign.gui.panels")

_state = {"timer": None, "todo": None, "done": 0, "failed": []}


def _todo():
    import importlib
    names = []
    for package in PACKAGES:
        try:
            pkg = importlib.import_module(package)
        except Exception:
            continue
        for info in pkgutil.iter_modules(pkg.__path__):
            name = "%s.%s" % (package, info.name)
            if name not in sys.modules:
                names.append(name)
    return names


def _idle_s():
    try:
        from hybriddesign.gui import prepared
        return prepared._idle_s()
    except Exception:
        return IDLE_S


def _busy():
    try:
        import FreeCADGui as Gui
        if Gui.Control.activeDialog():
            return True
        from hybriddesign import main_thread
        if main_thread.restore_running() or App.isRestoring():
            return True
    except Exception:
        return False
    return False


def _tick():
    if _state["todo"] is None:
        _state["todo"] = _todo()
    if not _state["todo"]:
        stop()
        return
    if _idle_s() < IDLE_S or _busy():
        return
    name = _state["todo"].pop(0)
    if name in sys.modules:
        return
    t0 = time.perf_counter()
    try:
        import importlib
        from hybriddesign.gui import stall_watch
        with stall_watch.doing("warm-up import " + name):
            importlib.import_module(name)
        _state["done"] += 1
    except Exception as exc:
        _state["failed"].append(name)
        App.Console.PrintLog("[HD] warm-up: %s not imported ahead (%s)\n" % (name, exc))
    ms = (time.perf_counter() - t0) * 1000.0
    if ms > 300:
        App.Console.PrintLog("[HD] warm-up: %s took %.0f ms\n" % (name, ms))


def start():
    if _state["timer"] is not None or not App.ParamGet(PREF).GetBool("WarmUp", True):
        return False
    from PySide import QtCore
    timer = QtCore.QTimer()
    timer.setInterval(TICK_MS)
    timer.timeout.connect(_tick)
    QtCore.QTimer.singleShot(START_DELAY_MS, timer.start)
    _state["timer"] = timer
    return True


def stop():
    timer = _state["timer"]
    if timer is not None:
        try:
            timer.stop()
        except RuntimeError:
            pass
    _state["timer"] = None


def done():
    return _state["done"], list(_state["failed"]), len(_state["todo"] or [])
