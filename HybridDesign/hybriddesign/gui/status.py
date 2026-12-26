# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HD's messages on the status bar that stay readable for as long as they were meant to."""
import time

HOLD = {"text": None, "deadline": 0.0, "progress": False}
LISTENERS = []
_connected = [None]


def _bar():
    import FreeCADGui as Gui
    window = Gui.getMainWindow()
    return window.statusBar() if window is not None else None


def add_permanent(widget):
    bar = _bar()
    if bar is None:
        return None
    widget.setVisible(True)
    bar.addPermanentWidget(widget)
    return widget


def _left():
    return HOLD["deadline"] - time.monotonic()


PLAIN_SHEET = "#statusBar{}"


def _restore(text):
    bar = _bar()
    if bar is None or HOLD["text"] != text:
        return
    if _left() <= 0.05:
        HOLD["text"] = None
        return
    if not bar.currentMessage():
        _write_back(bar, text, int(min(_left(), 1e6) * 1000) if _left() < 1e6 else 0)


def _write_back(bar, text, timeout_ms):
    try:
        plain = bar.styleSheet() == PLAIN_SHEET
    except Exception:
        plain = False
    if not plain:
        bar.showMessage(text, timeout_ms)
        return
    blocked = bar.blockSignals(True)
    try:
        bar.showMessage(text, timeout_ms)
    finally:
        bar.blockSignals(blocked)


def _on_changed(message):
    if message or not HOLD["text"]:
        return
    if _left() <= 0.05:
        HOLD["text"] = None
        return
    from PySide import QtCore
    QtCore.QTimer.singleShot(0, lambda text=HOLD["text"]: _restore(text))


def show(text, timeout_ms=8000):
    _tell(text)
    bar = _bar()
    if bar is None:
        return False
    if _connected[0] is not bar:
        bar.messageChanged.connect(_on_changed)
        _connected[0] = bar
    HOLD["text"] = text
    HOLD["deadline"] = time.monotonic() + (timeout_ms / 1000.0 if timeout_ms else 1e9)
    HOLD["progress"] = not timeout_ms
    bar.showMessage(text, int(timeout_ms))
    return True


def _tell(text):
    for listener in list(LISTENERS):
        try:
            listener(text)
        except Exception as exc:
            import FreeCAD as App
            App.Console.PrintLog("[HD] status: a listener failed (%s)\n" % exc)


def release():
    HOLD["text"] = None


def clear():
    HOLD["text"] = None
    bar = _bar()
    if bar is not None:
        bar.clearMessage()


def clear_progress():
    if HOLD["text"] is not None and not HOLD.get("progress"):
        return False
    clear()
    return True


def outdated():
    if HOLD["text"] is not None and not HOLD.get("progress"):
        clear()
