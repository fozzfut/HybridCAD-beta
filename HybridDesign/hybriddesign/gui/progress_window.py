# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The small window that says what FreeCAD is doing while it opens or imports a file - its own process."""
import json
import os
import sys
import threading
import time

try:
    from hybriddesign.leave import end_process
except ImportError:
    sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from leave import end_process

IS_WIN = sys.platform == "win32"


def _now():
    return time.time()


ITEM_SEPARATOR = " — "


def format_elapsed(seconds, cfg):
    s = max(0, int(seconds))
    if s < 60:
        return cfg.get("elapsed", "{s} s").format(s=s, m=s // 60, ss=s % 60)
    return cfg.get("elapsed_long", "{m}:{ss:02d}").format(s=s, m=s // 60, ss=s % 60)


def item_suffix(item_t0, now, cfg):
    if item_t0 is None:
        return "", False
    spent = now - float(item_t0)
    if spent < float(cfg.get("item_after", 1.0)):
        return "", False
    return ITEM_SEPARATOR + format_elapsed(spent, cfg), spent >= float(cfg.get("long_after", 5.0))


class StateLog(object):
    def __init__(self, path, t0):
        self.path = path
        self.t0 = t0

    def write(self, event, **data):
        if not self.path:
            return
        data["event"] = event
        data["t"] = round(_now() - self.t0, 4)
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(data, ensure_ascii=False) + "\n")
        except Exception:
            pass


def _stdin_fd():
    if sys.stdin is not None:
        try:
            return sys.stdin.fileno()
        except Exception:
            pass
    if IS_WIN:
        import ctypes
        import msvcrt
        handle = ctypes.windll.kernel32.GetStdHandle(-10)
        if handle and handle != -1:
            return msvcrt.open_osfhandle(handle, os.O_RDONLY)
    return None


_K32 = {}


def _stdin_pending_bytes(fd):
    if IS_WIN:
        import ctypes
        import msvcrt
        from ctypes import wintypes
        k32 = _K32.get("k32")
        if k32 is None:
            k32 = _K32["k32"] = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                          ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        avail = wintypes.DWORD(0)
        try:
            handle = msvcrt.get_osfhandle(fd)
        except OSError:
            return None
        if not k32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None):
            return None
        return int(avail.value)
    import select
    try:
        ready, _, _ = select.select([fd], [], [], 0.01)
    except Exception:
        return None
    return 4096 if ready else 0


class Win32(object):
    SYNCHRONIZE = 0x00100000
    GWL_EXSTYLE = -20
    WS_EX_NOACTIVATE = 0x08000000
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_APPWINDOW = 0x00040000
    WS_EX_TOPMOST = 0x00000008
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x1, 0x2, 0x10, 0x200
    HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
    SMTO_ABORTIFHUNG = 0x2

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ctypes = ctypes
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        self.k32.OpenProcess.restype = wintypes.HANDLE
        self.k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        self.u32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        self.u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
        self.u32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        self.u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                          ctypes.c_int, wintypes.UINT]
        self.u32.GetForegroundWindow.restype = wintypes.HWND
        self.u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.u32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
        self.u32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                                 wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
        try:
            self.u32.HungWindowFromGhostWindow.restype = wintypes.HWND
            self.u32.HungWindowFromGhostWindow.argtypes = [wintypes.HWND]
            self.has_ghost = True
        except AttributeError:
            self.has_ghost = False
        self.wintypes = wintypes
        self._process = None

    def process_alive(self, pid):
        if self._process is None:
            self._process = self.k32.OpenProcess(self.SYNCHRONIZE, False, pid)
            if not self._process:
                return False
        return self.k32.WaitForSingleObject(self._process, 0) != 0

    def no_activate(self, hwnd):
        style = self.u32.GetWindowLongPtrW(hwnd, self.GWL_EXSTYLE)
        style = (style | self.WS_EX_NOACTIVATE | self.WS_EX_TOOLWINDOW | self.WS_EX_TRANSPARENT) & ~self.WS_EX_APPWINDOW
        self.u32.SetWindowLongPtrW(hwnd, self.GWL_EXSTYLE, style)
        return self.u32.GetWindowLongPtrW(hwnd, self.GWL_EXSTYLE)

    def pid_of(self, hwnd):
        pid = self.wintypes.DWORD(0)
        self.u32.GetWindowThreadProcessId(hwnd, self.ctypes.byref(pid))
        return pid.value

    def foreground_is_ours(self, freecad_pid, freecad_hwnd):
        fg = self.u32.GetForegroundWindow()
        if not fg:
            return True
        if self.pid_of(fg) in (freecad_pid, os.getpid()):
            return True
        if self.has_ghost and freecad_hwnd:
            hung = self.u32.HungWindowFromGhostWindow(fg)
            if hung and int(hung) == int(freecad_hwnd):
                return True
        return False

    def set_topmost(self, hwnd, on):
        flags = self.SWP_NOSIZE | self.SWP_NOMOVE | self.SWP_NOACTIVATE | self.SWP_NOOWNERZORDER
        self.u32.SetWindowPos(hwnd, self.HWND_TOPMOST if on else self.HWND_NOTOPMOST, 0, 0, 0, 0, flags)

    def responsive(self, hwnd, timeout_ms=250):
        result = self.ctypes.c_size_t(0)
        return bool(self.u32.SendMessageTimeoutW(hwnd, 0, 0, 0, self.SMTO_ABORTIFHUNG, timeout_ms,
                                                 self.ctypes.byref(result)))


def _process_alive_posix(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main(argv=None):
    argv = sys.argv if argv is None else argv
    cfg = json.loads(argv[1])
    if cfg.get("log"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen" and IS_WIN and not os.environ.get("QT_QPA_FONTDIR"):
        os.environ["QT_QPA_FONTDIR"] = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts")
    t0 = float(cfg.get("t0") or _now())
    log = StateLog(cfg.get("log"), t0)
    log.write("started", pid=os.getpid(), freecad_pid=int(cfg.get("pid") or 0), platform_env=os.environ.get("QT_QPA_PLATFORM", ""),
              spawn_delay=round(_now() - t0, 4))

    from PySide6 import QtCore, QtGui, QtWidgets

    app = QtWidgets.QApplication([argv[0]])
    app.setQuitOnLastWindowClosed(False)
    offscreen = app.platformName() == "offscreen"
    win32 = Win32() if IS_WIN and not offscreen else None
    win32_pid = Win32() if IS_WIN else None
    log.write("qt_ready", platform=app.platformName(), qt=QtCore.qVersion())

    class Bridge(QtCore.QObject):
        message = QtCore.Signal(object)
        closed = QtCore.Signal()

    bridge = Bridge()

    inbox = {"received": 0, "closed": False, "empty_at": 0.0, "coalesced": 0}

    def read_loop():
        fd = _stdin_fd()
        if fd is None:
            inbox["closed"] = True
            bridge.closed.emit()
            return
        buf = b""
        while True:
            avail = _stdin_pending_bytes(fd)
            if avail == 0:
                if b"\n" not in buf:
                    inbox["empty_at"] = _now()
                if IS_WIN:
                    time.sleep(0.01)
                continue
            try:
                chunk = os.read(fd, avail) if avail else b""
            except OSError:
                chunk = b""
            if not chunk:
                inbox["closed"] = True
                bridge.closed.emit()
                return
            buf += chunk
            if b"\n" not in buf:
                continue
            lines = buf.split(b"\n")
            buf = lines.pop()
            msgs = []
            for line in lines:
                if not line.strip():
                    continue
                try:
                    msg = json.loads(line.decode("utf-8"))
                except Exception:
                    continue
                if msgs and "item_t0" in msg and "item_t0" in msgs[-1] and msgs[-1].get("stage") == msg.get("stage"):
                    msgs[-1] = msg
                    inbox["coalesced"] += 1
                    continue
                msgs.append(msg)
            for msg in msgs:
                inbox["received"] += 1
                bridge.message.emit(msg)

    def news_pending():
        if inbox["received"] > state["msgs"]:
            return True
        if inbox["closed"]:
            return False
        return _now() - inbox["empty_at"] > 0.1

    widget = QtWidgets.QFrame()
    widget.setObjectName("HDProgress")
    flags = (QtCore.Qt.WindowType.Tool | QtCore.Qt.WindowType.FramelessWindowHint
             | QtCore.Qt.WindowType.WindowStaysOnTopHint | QtCore.Qt.WindowType.WindowDoesNotAcceptFocus
             | QtCore.Qt.WindowType.WindowTransparentForInput)
    widget.setWindowFlags(flags)
    widget.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    widget.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
    widget.setWindowTitle(cfg.get("title", "HybridDesign"))
    widget.setStyleSheet(
        "#HDProgress { background: #fbfbfd; border: 1px solid #b9bcc4; border-radius: 0px; }"
        "QLabel { color: #1f2329; background: transparent; }"
        "#Title { font-weight: 600; }"
        "#Elapsed { color: #5b616b; }"
        "QProgressBar { border: none; background: #e3e6ec; max-height: 6px; min-height: 6px; }"
        "QProgressBar::chunk { background: #3b6fd8; }")
    title = QtWidgets.QLabel(objectName="Title")
    elapsed = QtWidgets.QLabel(objectName="Elapsed")
    elapsed.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
    stage = QtWidgets.QLabel(objectName="Stage")
    bar = QtWidgets.QProgressBar()
    bar.setTextVisible(False)
    top = QtWidgets.QHBoxLayout()
    top.addWidget(title, 1)
    top.addWidget(elapsed)
    lay = QtWidgets.QVBoxLayout(widget)
    lay.setContentsMargins(16, 12, 16, 14)
    lay.setSpacing(8)
    lay.addLayout(top)
    lay.addWidget(stage)
    lay.addWidget(bar)

    size = app.font().pointSizeF()
    scale = max(1.0, size / 9.0) if size and size > 0 else 1.0
    width = int(round(400 * scale))
    widget.setFixedSize(width, max(int(round(96 * scale)), lay.sizeHint().height()))
    for w in (widget, title, elapsed, stage, bar):
        w.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)

    state = {"shown": False, "done": False, "text": cfg.get("text", ""), "i": None, "n": None, "last_msg": _now(),
             "busy": None, "grabs": 0, "last_grab_text": None, "idle_probes": 0, "topmost": None, "msgs": 0,
             "item_t0": None, "suffix": "", "long": False}

    def elide(label, text, room):
        return label.fontMetrics().elidedText(text, QtCore.Qt.TextElideMode.ElideMiddle, room)

    def elapsed_text():
        return format_elapsed(_now() - t0, cfg)

    def set_long(on):
        if state["long"] == on:
            return
        state["long"] = on
        stage.setStyleSheet("color: #9a4a00; font-weight: 600;" if on else "")
        if on:
            log.write("long_item", text=state["text"], seconds=round(_now() - float(state["item_t0"]), 2))

    def refresh_stage():
        suffix, long = item_suffix(state["item_t0"], _now(), cfg)
        set_long(long)
        state["suffix"] = suffix
        room = width - 32
        if suffix:
            room -= stage.fontMetrics().horizontalAdvance(suffix)
        stage.setText(elide(stage, state["text"], room) + suffix)

    def set_busy(busy):
        if state["busy"] == busy:
            return
        state["busy"] = busy
        if busy:
            bar.setRange(0, 0)
        elif state["n"]:
            bar.setRange(0, int(state["n"]))
            bar.setValue(int(state["i"] or 0))
        log.write("bar", busy=busy, i=state["i"], n=state["n"])

    def refresh():
        room = width - 32
        title.setText(elide(title, cfg.get("title", ""), room - 60))
        refresh_stage()
        elapsed.setText(elapsed_text())
        n = state["n"]
        if n:
            if not state["busy"]:
                bar.setRange(0, int(n))
                bar.setValue(min(int(state["i"] or 0), int(n)))
        else:
            set_busy(True)

    def grab(reason):
        grab_dir = cfg.get("grab_dir")
        if not grab_dir or not state["shown"] or state["grabs"] >= 300:
            return
        if reason == "stage" and state["text"] == state["last_grab_text"]:
            return
        try:
            os.makedirs(grab_dir, exist_ok=True)
            path = os.path.join(grab_dir, "progress_%03d.png" % state["grabs"])
            widget.grab().save(path)
            state["grabs"] += 1
            state["last_grab_text"] = state["text"]
            log.write("grab", path=path, text=state["text"], reason=reason, line=stage.text(), long=state["long"])
        except Exception as exc:
            log.write("grab_failed", error=str(exc))

    def place():
        geo = cfg.get("geometry") or [0, 0, 0, 0]
        x, y, w, h = [int(v) for v in geo]
        if w > 0 and h > 0:
            cx, cy = x + w // 2, y + h // 2
        else:
            screen = app.primaryScreen().availableGeometry()
            cx, cy = screen.center().x(), screen.center().y()
        left, topy = cx - widget.width() // 2, cy - widget.height() // 2
        screen = app.screenAt(QtCore.QPoint(cx, cy))
        if screen is not None:
            area = screen.availableGeometry()
            left = max(area.left(), min(left, area.right() - widget.width()))
            topy = max(area.top(), min(topy, area.bottom() - widget.height()))
        widget.move(left, topy)

    def flag_names():
        names = []
        wf = widget.windowFlags()
        for name in ("Tool", "FramelessWindowHint", "WindowStaysOnTopHint", "WindowDoesNotAcceptFocus",
                     "WindowTransparentForInput"):
            if wf & getattr(QtCore.Qt.WindowType, name):
                names.append(name)
        return names

    def focus_state():
        return {"isActiveWindow": widget.isActiveWindow(), "hasFocus": widget.hasFocus(),
                "focusWindow": None if app.focusWindow() is None else app.focusWindow().objectName() or "some",
                "activeWindow": None if app.activeWindow() is None else app.activeWindow().objectName() or "some",
                "focusWidget": None if app.focusWidget() is None else app.focusWidget().objectName() or "some"}

    def show():
        state["shown"] = True
        refresh()
        place()
        exstyle = None
        if win32 is not None:
            hwnd = int(widget.winId())
            exstyle = win32.no_activate(hwnd)
        widget.show()
        if win32 is not None:
            update_topmost()
        g = widget.frameGeometry()
        log.write("shown", geometry=[g.x(), g.y(), g.width(), g.height()], center=[g.center().x(), g.center().y()],
                  flags=flag_names(), show_without_activating=widget.testAttribute(
                      QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating),
                  exstyle=exstyle, visible=widget.isVisible(), text=state["text"], i=state["i"], n=state["n"],
                  **focus_state())
        QtCore.QTimer.singleShot(300, lambda: log.write("focus_after_show", **focus_state()))
        grab("shown")

    def update_topmost():
        if win32 is None or not state["shown"]:
            return
        hwnd = int(widget.winId())
        on = win32.foreground_is_ours(int(cfg.get("pid") or 0), int(cfg.get("hwnd") or 0))
        if on != state["topmost"]:
            win32.set_topmost(hwnd, on)
            state["topmost"] = on

    def leave(reason):
        if state.get("leaving"):
            return
        state["leaving"] = True
        log.write("exit", reason=reason, shown=state["shown"], messages=state["msgs"], coalesced=inbox["coalesced"])
        end_process()

    def on_message(msg):
        state["msgs"] += 1
        if msg.get("done"):
            state["done"] = True
            log.write("done", shown=state["shown"])
            leave("done")
            return
        state["last_msg"] = _now()
        state["idle_probes"] = 0
        if "text" in msg:
            state["text"] = msg["text"]
        state["i"], state["n"] = msg.get("i"), msg.get("n")
        state["item_t0"] = msg.get("item_t0")
        log.write("message", stage=msg.get("stage"), text=state["text"], i=state["i"], n=state["n"],
                  item_t0=state["item_t0"])
        if state["n"]:
            set_busy(False)
        if state["shown"]:
            refresh()
            grab("stage")

    ticks = {"alive": 0.0, "idle": 0.0}

    def tick():
        now = _now()
        if state["done"]:
            return
        if now - t0 > float(cfg.get("timeout", 1800)):
            leave("timeout")
            return
        if now - ticks["alive"] >= 0.5:
            ticks["alive"] = now
            pid = int(cfg.get("pid") or 0)
            if pid:
                alive = win32_pid.process_alive(pid) if win32_pid is not None else _process_alive_posix(pid)
                if not alive:
                    leave("freecad_gone")
                    return
        if not state["shown"] and now - t0 >= float(cfg.get("show_after", 1.0)):
            if news_pending() and now - state.setdefault("show_due", now) < 2.0:
                if not state.get("show_deferred"):
                    state["show_deferred"] = True
                    log.write("show_deferred", undelivered=inbox["received"] - state["msgs"],
                              empty_seen_ago=round(_now() - inbox["empty_at"], 4))
            else:
                show()
        if state["shown"]:
            if state["n"] and now - state["last_msg"] > float(cfg.get("busy_after", 1.0)):
                set_busy(True)
            elapsed.setText(elapsed_text())
            if state["item_t0"] is not None or state["suffix"]:
                was_long = state["long"]
                if item_suffix(state["item_t0"], now, cfg)[0] != state["suffix"]:
                    refresh_stage()
                if state["long"] and not was_long:
                    grab("long")
            update_topmost()
        hwnd = int(cfg.get("hwnd") or 0)
        if win32 is not None and hwnd and now - state["last_msg"] > 3.0 and now - ticks["idle"] >= 1.0:
            ticks["idle"] = now
            if win32.responsive(hwnd):
                state["idle_probes"] += 1
                if state["idle_probes"] >= 3:
                    leave("freecad_idle")
            else:
                state["idle_probes"] = 0

    if cfg.get("style_check"):
        refresh()
        place()
        report = {"platform": app.platformName(), "flags": flag_names(), "visible_before": widget.isVisible(),
                  "show_without_activating": widget.testAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)}
        if IS_WIN and not offscreen:
            hwnd = int(widget.winId())
            before = win32.u32.GetWindowLongPtrW(hwnd, Win32.GWL_EXSTYLE)
            after = win32.no_activate(hwnd)
            report.update(exstyle_qt=hex(before), exstyle=hex(after),
                          noactivate=bool(after & Win32.WS_EX_NOACTIVATE), toolwindow=bool(after & Win32.WS_EX_TOOLWINDOW),
                          transparent=bool(after & Win32.WS_EX_TRANSPARENT), appwindow=bool(after & Win32.WS_EX_APPWINDOW),
                          topmost_qt=bool(before & Win32.WS_EX_TOPMOST),
                          window_visible_flag=bool(win32.u32.IsWindowVisible(hwnd)))
        report["visible_after"] = widget.isVisible()
        with open(cfg["style_check"], "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
        end_process()

    bridge.message.connect(on_message)
    bridge.closed.connect(lambda: leave("input_closed"))
    timer = QtCore.QTimer()
    timer.timeout.connect(tick)
    timer.start(100)
    threading.Thread(target=read_loop, daemon=True).start()
    QtCore.QTimer.singleShot(0, tick)
    app.exec()
    leave("event_loop_ended")


if __name__ == "__main__":
    main()
