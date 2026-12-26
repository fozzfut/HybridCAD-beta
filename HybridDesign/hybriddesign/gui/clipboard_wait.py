# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The window does not stand still because another program holds the clipboard."""
import os
import time

import FreeCAD as App

HELD_S = 10.0
_state = {"filter": None, "timer": None, "since": None}
STATS = {"put off": 0, "gave up": 0}
_user32 = []


def held():
    if not _user32:
        import ctypes
        from ctypes import wintypes
        lib = ctypes.WinDLL("user32")
        lib.OpenClipboard.restype, lib.OpenClipboard.argtypes = wintypes.BOOL, [wintypes.HWND]
        lib.CloseClipboard.restype, lib.CloseClipboard.argtypes = wintypes.BOOL, []
        _user32.append(lib)
    if _user32[0].OpenClipboard(None):
        _user32[0].CloseClipboard()
        return False
    return True


def _put_off():
    if not held():
        _state["since"] = None
        return False
    now = time.monotonic()
    if _state["since"] is None:
        _state["since"] = now
    if now - _state["since"] > HELD_S:
        STATS["gave up"] += 1
        return False
    STATS["put off"] += 1
    return True


def start():
    if os.name != "nt" or _state["filter"] is not None:
        return
    import FreeCADGui as Gui
    from PySide import QtCore

    timer = Gui.getMainWindow().findChild(QtCore.QTimer, "activityTimer")
    if timer is None:
        App.Console.PrintLog("[HD] the timer of the buttons was not found: a held clipboard may stop the window\n")
        return

    class _Filter(QtCore.QObject):
        def eventFilter(self, _obj, event):
            try:
                return event.type() == QtCore.QEvent.Timer and _put_off()
            except Exception as exc:
                App.Console.PrintLog("[HD] the clipboard was not tried: %s\n" % exc)
                return False
    _state["filter"], _state["timer"] = _Filter(), timer
    timer.installEventFilter(_state["filter"])


def stop():
    if _state["filter"] is not None:
        try:
            _state["timer"].removeEventFilter(_state["filter"])
        except Exception:
            pass
        _state["filter"] = _state["timer"] = None
