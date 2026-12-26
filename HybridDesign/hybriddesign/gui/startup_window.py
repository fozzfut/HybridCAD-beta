# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
'The small window that says what FreeCAD is loading while it starts - its own process, alive while FreeCAD is blocked.'


import json
import os
import re
import subprocess
import sys
import time

T_LAUNCH = time.time()
IS_WIN = sys.platform == "win32"
TIMEOUT = 600.0
MSG_ENV = "HD_STARTUP_PROGRESS"
LOG_ENV = "HD_STARTUP_LOG"
T0_ENV = "HD_STARTUP_T0"
TEST_LOG_ENV = "HD_STARTUP_TEST_LOG"
GRAB_ENV = "HD_STARTUP_GRABS"
OFF_ENV = "HD_STARTUP_WINDOW"
LOG_PATH_ENV = "HD_STARTUP_LOG_PATH"


TEXTS = {
    "title": "Starting FreeCAD",
    "starting": "Starting",
    "module": "Loading module {i} of {n}: {name}",
    "module_gui": "Loading module interface {i} of {n}: {name}",
    "gui": "Starting the interface",
    "activating": "Activating the workbench {name}",
    "loading": "Loading {name}",
    "finishing": "Finishing",
    "{s} s": "{s} s",
}


def tr(key, lang_ru=False, **kw):
    text = TEXTS[key]
    return text.format(**kw) if kw else text


def short_path(path):
    if not IS_WIN:
        return path
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, 1024)
        if 0 < n < 1024:
            return buf.value
    except Exception:
        pass
    return path


def user_cfg_path(args):
    for i, a in enumerate(args):
        if a in ("-u", "--user-cfg") and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--user-cfg="):
            return a.split("=", 1)[1]
    home = os.environ.get("FREECAD_USER_HOME")
    if home:
        return os.path.join(home, "user.cfg")
    return None


def read_prefs(cfg_path):
    lang, wanted = "", True
    if not cfg_path:
        return lang, wanted
    try:
        with open(cfg_path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return lang, wanted
    m = re.search(r'<FCText Name="Language">([^<]*)</FCText>', text)
    if m:
        lang = m.group(1)
    m = re.search(r'<FCBool Name="StartupProgressWindow" Value="([01])"', text)
    if m:
        wanted = m.group(1) == "1"
    return lang, wanted


def read_banner_prefs(cfg_path):
    on, dpi_off = True, False
    if not cfg_path:
        return on, dpi_off
    try:
        with open(cfg_path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return on, dpi_off
    m = re.search(r'<FCBool Name="StartupBanner" Value="([01])"', text)
    if m:
        on = m.group(1) == "1"
    m = re.search(r'<FCBool Name="DisableDpiScaling" Value="([01])"', text)
    if m:
        dpi_off = m.group(1) == "1"
    return on, dpi_off


def splash_for(home, user_data, banner_on=True, dpi_off=False):
    if not banner_on or os.environ.get(BANNER_ENV) == "0":
        return None
    path = user_splash(user_data) or (branding_splash(home) if home else None)
    if not path:
        return None
    return {"path": path, "dpr": splash_dpr(path), "dpi_off": bool(dpi_off)}


def is_russian(lang):
    if lang:
        return lang.lower().startswith("russian")
    try:
        import locale
        return (locale.getlocale()[0] or "").lower().startswith(("ru", "russian"))
    except Exception:
        return False


def user_logs_itself(args):
    return any(a in ("-l", "--write-log") or a.startswith("--log-file") for a in args)


def user_log_file(args):
    for k, a in enumerate(args):
        if a == "--log-file" and k + 1 < len(args):
            return args[k + 1]
        if a.startswith("--log-file="):
            return a.split("=", 1)[1] or None
    return None


def module_order(exe, user_mod):
    names = []
    for base in (os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(exe))), "Mod"), user_mod):
        if not base or not os.path.isdir(base):
            continue
        try:
            entries = sorted(os.listdir(base), key=str.lower)
        except OSError:
            continue
        for d in entries:
            if os.path.isdir(os.path.join(base, d)) and d.lower() not in [n.lower() for n in names]:
                names.append(d)
    return names


def clean_old(tmp):
    try:
        for f in os.listdir(tmp):
            if f.startswith("hd-startup-") and f.endswith((".log", ".jsonl")):
                p = os.path.join(tmp, f)
                if time.time() - os.path.getmtime(p) > 60:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
    except OSError:
        pass


def launch(argv):
    exe, args = argv[0], list(argv[1:])
    env = dict(os.environ)
    extra = []
    cfg = None
    user_mod = None
    t_prep = time.time()

    try:
        lang, wanted = read_prefs(user_cfg_path(args))
        if os.environ.get(OFF_ENV) == "0":
            wanted = False
        if wanted:
            home = os.environ.get("FREECAD_USER_HOME")
            tmp = os.path.join(home, "temp") if home and os.path.isdir(os.path.join(home, "temp")) else None
            if tmp is None:
                tmp = os.environ.get("TEMP") or os.environ.get("TMP")
            if tmp is None or not os.path.isdir(tmp):
                import tempfile
                tmp = tempfile.gettempdir()
            tmp = short_path(tmp)
            tag = "%d-%d" % (os.getpid(), int(T_LAUNCH))
            msg = os.path.join(tmp, "hd-startup-%s.jsonl" % tag)
            open(msg, "w").close()
            log = None
            log_from = 0
            if user_logs_itself(args):
                log = user_log_file(args)
                try:
                    log_from = os.path.getsize(log) if log else 0
                except OSError:
                    log_from = 0
            else:
                log = os.environ.get(LOG_PATH_ENV) or os.path.join(tmp, "hd-startup-%s.log" % tag)
                extra = ["--log-file", log]
                env[LOG_ENV] = log
            env[MSG_ENV] = msg
            env[T0_ENV] = repr(T_LAUNCH)
            user_mod = os.path.join(os.environ["FREECAD_USER_DATA"], "Mod") if os.environ.get("FREECAD_USER_DATA") else None
            cfg = {"t0": T_LAUNCH, "msg": msg, "log": log, "log_from": log_from, "lang_ru": is_russian(lang),
                   "show_after": 0.0, "tmp": tmp}
    except Exception:
        cfg, extra, env = None, [], dict(os.environ)
    t_start = time.time()
    try:
        proc = subprocess.Popen([exe] + extra + args, env=env, close_fds=True)
    except Exception:
        if cfg is None:
            raise
        proc = subprocess.Popen([exe] + args, close_fds=True)
        cfg = None
    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(proc.pid)
        except Exception:
            pass
    t_started = time.time()
    if cfg is not None:
        cfg["pid"] = proc.pid
        try:
            cfg["modules"] = module_order(exe, user_mod)
        except Exception:
            cfg["modules"] = []
        try:
            banner_on, dpi_off = read_banner_prefs(user_cfg_path(args))
            cfg["splash"] = splash_for(os.path.dirname(os.path.dirname(os.path.abspath(exe))),
                                       os.environ.get("FREECAD_USER_DATA") or os.environ.get("FREECAD_USER_HOME"),
                                       banner_on, dpi_off)
        except Exception:
            cfg["splash"] = None
    test_log = os.environ.get(TEST_LOG_ENV)
    if test_log:
        try:
            with open(test_log, "a", encoding="utf-8") as f:
                f.write(json.dumps({"event": "launched", "freecad_pid": proc.pid, "window": cfg is not None,
                                    "prep": round(t_start - t_prep, 4), "popen": round(t_started - t_start, 4),
                                    "t": round(time.time() - T_LAUNCH, 4), "wall": round(time.time(), 4)}) + "\n")
        except Exception:
            pass
    return cfg


LINE_DONE = re.compile(r"Init:\s+Initializing (.+?)(?:\.\.\. done|\.\.\. failed| \((?:Init|InitGui)\.py not found\)\.\.\. ignore)\s*$")
LINE_LOADING = re.compile(r"Loading (?:GUI of )?(.+?)(?: module| workbench)?(?:[.…]+|,)\s*done")


class Tracker(object):
    def __init__(self, cfg):
        self.ru = bool(cfg.get("lang_ru"))
        self.modules = list(cfg.get("modules") or [])
        self.phase = "app"
        self.done_mods = []
        self.text = tr("starting", self.ru)
        self.i = self.n = None
        self.loop = False
        self.hd_seen = False
        self.hd_done = False
        self.hd_last = 0.0
        self.last_line = time.time()
        self.changed = True

    def _set(self, text, i=None, n=None):
        if (text, i, n) != (self.text, self.i, self.n):
            self.text, self.i, self.n = text, i, n
            self.changed = True

    def _next_module(self):
        done = set(m.lower() for m in self.done_mods)
        for m in self.modules:
            if m.lower() not in done:
                return m
        return None

    def log_line(self, line):
        self.last_line = time.time()
        body = line.split(":", 1)[1].strip() if line.startswith(("Log:", "Msg:", "Wrn:", "Err:")) else line.strip()
        if "Creating Gui::Application" in body:
            self.phase = "qt"
            self.done_mods = []
            self._set(tr("gui", self.ru))
            return
        if "Running FreeCADGuiInit.py start script" in body and not body.rstrip().endswith("done"):
            self.phase = "gui"
            self.done_mods = []
            nxt = self._next_module()
            if nxt and self.modules:
                self._set(tr("module_gui", self.ru, i=1, n=len(self.modules), name=nxt), 0, len(self.modules))
            return
        if body.startswith("Init: Activating default workbench"):
            self.phase = "wb"
            if not self.hd_seen:
                self._set(tr("activating", self.ru, name=body.rsplit(" ", 1)[-1].replace("Workbench", "")))
            return
        if "Entering event loop" in body or "Executing event loop" in body:
            self.loop = True
            if not self.hd_seen or self.hd_done:
                self._set(tr("finishing", self.ru))
            return
        m = LINE_DONE.search(body)
        if m and self.phase in ("app", "gui"):
            name = os.path.basename(m.group(1).rstrip("\\/"))
            if name.lower() not in [d.lower() for d in self.done_mods]:
                self.done_mods.append(name)
            nxt = self._next_module()
            n = len(self.modules)
            if nxt and n:
                key = "module" if self.phase == "app" else "module_gui"
                k = min(len(self.done_mods) + 1, n)
                self._set(tr(key, self.ru, i=k, n=n, name=nxt), len(self.done_mods), n)
            return
        if self.phase == "wb" and not self.hd_seen:
            m = LINE_LOADING.search(body)
            if m:
                self._set(tr("loading", self.ru, name=m.group(1).strip()))

    def hd_message(self, msg):
        self.hd_seen = True
        self.hd_last = time.time()
        if msg.get("done"):
            self.hd_done = True
            return
        if "text" in msg:
            self._set(msg["text"], msg.get("i"), msg.get("n"))


class Tail(object):
    def __init__(self, path, start=0):
        self.path = path
        self.pos = start or 0
        self.buf = b""

    def lines(self):
        if not self.path:
            return []
        try:
            with open(self.path, "rb") as f:
                f.seek(0, 2)
                if f.tell() < self.pos:
                    self.pos, self.buf = 0, b""
                f.seek(self.pos)
                chunk = f.read()
        except OSError:
            return []
        if not chunk:
            return []
        self.pos += len(chunk)
        self.buf += chunk
        parts = self.buf.split(b"\n")
        self.buf = parts.pop()
        return [p.decode("utf-8", "replace").rstrip("\r") for p in parts]


def _main_window_of(win32, pid):
    import ctypes
    from ctypes import wintypes
    u32 = win32.u32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if u32.IsWindowVisible(hwnd) and win32.pid_of(hwnd) == pid:
            r = wintypes.RECT()
            u32.GetWindowRect(hwnd, ctypes.byref(r))
            area = (r.right - r.left) * (r.bottom - r.top)
            if r.right - r.left > 400 and r.bottom - r.top > 300:
                found.append((area, hwnd))
        return True
    u32.EnumWindows(cb, 0)
    return max(found)[1] if found else 0


def reraise_wanted(kind, mode):
    return kind == "banner" and mode == "launch"


def freecad_splash_up(win32, pid, geometry):
    import ctypes
    from ctypes import wintypes
    u32 = win32.u32
    left, top, w, h = geometry
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if u32.IsWindowVisible(hwnd) and win32.pid_of(hwnd) == pid:
            r = wintypes.RECT()
            u32.GetWindowRect(hwnd, ctypes.byref(r))
            if max(abs(r.left - left), abs(r.top - top), abs(r.right - left - w), abs(r.bottom - top - h)) <= 4:
                found.append(hwnd)
                return False
        return True
    u32.EnumWindows(cb, 0)
    return bool(found)


BG, BORDER, TEXT, MUTED, TRACK, CHUNK = "#fbfbfd", "#b9bcc4", "#1f2329", "#5b616b", "#e3e6ec", "#3b6fd8"
CARD_W, CARD_H, MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM, SPACING, ROW_H, BAR_H = 400, 96, 16, 12, 14, 8, 18, 6
BUSY_PERIOD = 1.6
CREEP_TAU = 3.0
CREEP_MAX = 0.85


def bar_geometry(i, n, since_change, now):
    import math
    if n:
        k = max(0, min(int(i or 0), int(n)))
        creep = CREEP_MAX * (1.0 - math.exp(-max(0.0, since_change) / CREEP_TAU)) if k < n else 0.0
        return 0.0, min(1.0, (k + creep) / float(n))
    block = 0.25
    x = (now % BUSY_PERIOD) / BUSY_PERIOD * (1.0 + block) - block
    return max(0.0, x), min(1.0, x + block)


def _rgb(hexcolour):
    v = int(hexcolour.lstrip("#"), 16)
    return ((v & 0xFF) << 16) | (v & 0xFF00) | ((v >> 16) & 0xFF)


class NativeCard(object):
    kind = "win32"

    def __init__(self, title, visible):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.visible = visible
        u32 = self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi = self.gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        H = ctypes.c_void_p
        for dll, name, res, args in (
                (u32, "DefWindowProcW", ctypes.c_ssize_t, [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]),
                (u32, "CreateWindowExW", wintypes.HWND, [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                                         ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                                         wintypes.HWND, H, H, H]),
                (u32, "BeginPaint", H, [wintypes.HWND, H]),
                (u32, "EndPaint", wintypes.BOOL, [wintypes.HWND, H]),
                (u32, "GetDC", H, [wintypes.HWND]),
                (u32, "ReleaseDC", ctypes.c_int, [wintypes.HWND, H]),
                (u32, "FillRect", ctypes.c_int, [H, ctypes.POINTER(wintypes.RECT), H]),
                (u32, "FrameRect", ctypes.c_int, [H, ctypes.POINTER(wintypes.RECT), H]),
                (u32, "DrawTextW", ctypes.c_int, [H, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT),
                                                  wintypes.UINT]),
                (u32, "InvalidateRect", wintypes.BOOL, [wintypes.HWND, H, wintypes.BOOL]),
                (u32, "SetTimer", ctypes.c_size_t, [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, H]),
                (u32, "GetMessageW", wintypes.BOOL, [H, wintypes.HWND, wintypes.UINT, wintypes.UINT]),
                (u32, "TranslateMessage", wintypes.BOOL, [H]),
                (u32, "DispatchMessageW", ctypes.c_ssize_t, [H]),
                (u32, "ShowWindow", wintypes.BOOL, [wintypes.HWND, ctypes.c_int]),
                (u32, "UpdateWindow", wintypes.BOOL, [wintypes.HWND]),
                (u32, "GetCursorPos", wintypes.BOOL, [H]),
                (u32, "RegisterClassW", wintypes.ATOM, [H]),
                (u32, "SetLayeredWindowAttributes", wintypes.BOOL, [wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte,
                                                                   wintypes.DWORD]),
                (u32, "GetForegroundWindow", wintypes.HWND, []),
                (u32, "MonitorFromPoint", H, [wintypes.POINT, wintypes.DWORD]),
                (u32, "GetMonitorInfoW", wintypes.BOOL, [H, H]),
                (gdi, "CreateCompatibleDC", H, [H]),
                (gdi, "CreateCompatibleBitmap", H, [H, ctypes.c_int, ctypes.c_int]),
                (gdi, "SelectObject", H, [H, H]),
                (gdi, "DeleteObject", wintypes.BOOL, [H]),
                (gdi, "DeleteDC", wintypes.BOOL, [H]),
                (gdi, "CreateSolidBrush", H, [wintypes.DWORD]),
                (gdi, "SetTextColor", wintypes.DWORD, [H, wintypes.DWORD]),
                (gdi, "SetBkMode", ctypes.c_int, [H, ctypes.c_int]),
                (gdi, "BitBlt", wintypes.BOOL, [H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, H,
                                                ctypes.c_int, ctypes.c_int, wintypes.DWORD]),
                (gdi, "CreateFontW", H, [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]),
                (gdi, "GetDIBits", ctypes.c_int, [H, H, wintypes.UINT, wintypes.UINT, H, H, wintypes.UINT]),
                (gdi, "CreateDIBSection", H, [H, H, wintypes.UINT, H, H, wintypes.DWORD]),
                (u32, "UpdateLayeredWindow", wintypes.BOOL, [wintypes.HWND, H, H, H, H, H, wintypes.DWORD, H,
                                                            wintypes.DWORD]),
                (k32, "GetModuleHandleW", H, [wintypes.LPCWSTR])):
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = res, args
        self.texts = {"title": title, "elapsed": "", "stage": ""}
        self.bar = (0.0, 0.0)
        self.tick_cb = None
        self._dpi_aware()
        left, top = self._place()
        self._prepare()
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        self._proc = WNDPROC(self._wndproc)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", H), ("hIcon", H), ("hCursor", H),
                        ("hbrBackground", H), ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = k32.GetModuleHandleW(None)
        wc.lpszClassName = self.CLASS_NAME
        u32.RegisterClassW(ctypes.byref(wc))

        ex = 0x00000080 | 0x08000000 | 0x00000008 | 0x00080000 | 0x00000020
        self.hwnd = u32.CreateWindowExW(ex, wc.lpszClassName, title, 0x80000000, left, top, self.w, self.h,
                                        None, None, wc.hInstance, None)
        if not self.hwnd:
            raise OSError("CreateWindowExW failed: %d" % ctypes.get_last_error())
        self.geometry = [left, top, self.w, self.h]
        self._created()

    CLASS_NAME = "HybridDesignStartupCard"

    def _monitor(self, point=None):
        ct, wt, u32 = self.ct, self.wt, self.u32
        if point is None:
            pt = wt.POINT()
            u32.GetCursorPos(ct.byref(pt))
            mon = u32.MonitorFromPoint(pt, 2)
        else:
            mon = u32.MonitorFromPoint(wt.POINT(*point), 1)

        class MONITORINFO(ct.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
        mi = MONITORINFO()
        mi.cbSize = ct.sizeof(mi)
        if mon and u32.GetMonitorInfoW(mon, ct.byref(mi)):
            full, work = mi.rcMonitor, mi.rcWork
        else:
            full = work = wt.RECT(0, 0, u32.GetSystemMetrics(0), u32.GetSystemMetrics(1))
        dpi = 96
        try:
            x, y = wt.UINT(), wt.UINT()
            shcore = ct.WinDLL("shcore")
            shcore.GetDpiForMonitor.argtypes = [ct.c_void_p, ct.c_int, ct.c_void_p, ct.c_void_p]
            if shcore.GetDpiForMonitor(mon, 0, ct.byref(x), ct.byref(y)) == 0 and x.value:
                dpi = x.value
        except Exception:
            try:
                dpi = u32.GetDpiForSystem() or 96
            except Exception:
                pass
        return full, work, dpi

    def _place(self):
        full, work, dpi = self._monitor()
        self.dpi = dpi
        s = self.scale = max(1.0, dpi / 96.0)
        self.w, self.h = int(round(CARD_W * s)), int(round(CARD_H * s))
        left = work.left + (work.right - work.left - self.w) // 2

        top = min(work.top + int((work.bottom - work.top) * 0.64), work.bottom - self.h - int(8 * s))
        return left, top

    def _prepare(self):
        gdi, dpi = self.gdi, self.dpi
        self.fonts = {
            "title": gdi.CreateFontW(-int(round(9 * dpi / 72.0)), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI"),
            "text": gdi.CreateFontW(-int(round(9 * dpi / 72.0)), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")}
        self.brushes = dict((c, gdi.CreateSolidBrush(_rgb(c))) for c in (BG, BORDER, TRACK, CHUNK))

    def _created(self):
        self.u32.SetLayeredWindowAttributes(self.hwnd, 0, 255, 2)

    def _dpi_aware(self):
        try:
            if self.u32.SetProcessDpiAwarenessContext(self.ct.c_void_p(-4)):
                return
        except Exception:
            pass
        try:
            self.ct.WinDLL("shcore").SetProcessDpiAwareness(2)
        except Exception:
            try:
                self.u32.SetProcessDPIAware()
            except Exception:
                pass

    def _draw(self, dc):
        u32, gdi, wt, ct, s = self.u32, self.gdi, self.wt, self.ct, self.scale
        w, h = self.w, self.h
        r = wt.RECT(0, 0, w, h)
        u32.FillRect(dc, ct.byref(r), self.brushes[BG])
        u32.FrameRect(dc, ct.byref(r), self.brushes[BORDER])
        gdi.SetBkMode(dc, 1)
        mx, top, row = int(MARGIN_X * s), int(MARGIN_TOP * s), int(ROW_H * s)
        flags = 0x20 | 0x800 | 0x4
        old = gdi.SelectObject(dc, self.fonts["text"])
        gdi.SetTextColor(dc, _rgb(MUTED))
        er = wt.RECT(mx, top, w - mx, top + row)
        u32.DrawTextW(dc, self.texts["elapsed"], -1, ct.byref(er), flags | 0x2)
        gdi.SelectObject(dc, self.fonts["title"])
        gdi.SetTextColor(dc, _rgb(TEXT))
        tr_ = wt.RECT(mx, top, w - mx - int(60 * s), top + row)
        u32.DrawTextW(dc, self.texts["title"], -1, ct.byref(tr_), flags | 0x8000)
        gdi.SelectObject(dc, self.fonts["text"])
        sr = wt.RECT(mx, top + row + int(SPACING * s), w - mx, top + 2 * row + int(SPACING * s))
        u32.DrawTextW(dc, self.texts["stage"], -1, ct.byref(sr), flags | 0x4000)
        gdi.SelectObject(dc, old)
        by = h - int(MARGIN_BOTTOM * s) - int(BAR_H * s)
        track = wt.RECT(mx, by, w - mx, by + int(BAR_H * s))
        u32.FillRect(dc, ct.byref(track), self.brushes[TRACK])
        a, b = self.bar
        width = track.right - track.left
        x0, x1 = track.left + int(round(a * width)), track.left + int(round(b * width))
        if x1 > x0:
            u32.FillRect(dc, ct.byref(wt.RECT(x0, track.top, x1, track.bottom)), self.brushes[CHUNK])

    def _paint(self, hwnd):
        ps = (self.ct.c_byte * 72)()
        dc = self.u32.BeginPaint(hwnd, self.ct.byref(ps))
        try:
            self._blit(dc)
        finally:
            self.u32.EndPaint(hwnd, self.ct.byref(ps))

    def _blit(self, dc):
        gdi = self.gdi
        mem = gdi.CreateCompatibleDC(dc)
        bmp = gdi.CreateCompatibleBitmap(dc, self.w, self.h)
        old = gdi.SelectObject(mem, bmp)
        try:
            self._draw(mem)
            gdi.BitBlt(dc, 0, 0, self.w, self.h, mem, 0, 0, 0x00CC0020)
        finally:
            gdi.SelectObject(mem, old)
            gdi.DeleteObject(bmp)
            gdi.DeleteDC(mem)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == 0x000F:
                self._paint(hwnd)
                return 0
            if msg == 0x0014:
                return 1
            if msg == 0x0113 and self.tick_cb is not None:
                self.tick_cb()
                return 0
            if msg == 0x0021:
                return 3
        except SystemExit:
            raise
        except Exception:
            pass
        return self.u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def set_content(self, stage, elapsed, bar):
        if (stage, elapsed, bar) != (self.texts["stage"], self.texts["elapsed"], self.bar):
            self.texts["stage"], self.texts["elapsed"], self.bar = stage, elapsed, bar
            self.u32.InvalidateRect(self.hwnd, None, False)

    def text_shown(self):
        return self.texts["stage"]

    def show(self):
        if self.visible:
            self.u32.ShowWindow(self.hwnd, 4)
            self.u32.UpdateWindow(self.hwnd)

    def active(self):
        return bool(self.visible) and int(self.u32.GetForegroundWindow() or 0) == int(self.hwnd)

    def win_id(self):
        return int(self.hwnd)

    def grab(self, path):
        import struct
        ct, gdi, u32 = self.ct, self.gdi, self.u32
        path = os.path.splitext(path)[0] + ".bmp"
        screen = u32.GetDC(None)
        mem = gdi.CreateCompatibleDC(screen)
        bmp = gdi.CreateCompatibleBitmap(screen, self.w, self.h)
        old = gdi.SelectObject(mem, bmp)
        try:
            self._draw(mem)
            gdi.SelectObject(mem, old)
            stride = (self.w * 3 + 3) & ~3
            header = struct.pack("<IiiHHIIiiII", 40, self.w, self.h, 1, 24, 0, stride * self.h, 2835, 2835, 0, 0)
            bits = ct.create_string_buffer(stride * self.h)
            info = ct.create_string_buffer(header + b"\0" * 16)
            gdi.GetDIBits(mem, bmp, 0, self.h, ct.byref(bits), ct.byref(info), 0)
            with open(path, "wb") as f:
                f.write(b"BM" + struct.pack("<IHHI", 14 + 40 + len(bits.raw), 0, 0, 54) + header + bits.raw)
        finally:
            gdi.DeleteObject(bmp)
            gdi.DeleteDC(mem)
            u32.ReleaseDC(None, screen)
        return path

    def run(self, tick, interval_ms):
        self.tick_cb = tick
        self.u32.SetTimer(self.hwnd, 1, interval_ms, None)
        tick()
        msg = (self.ct.c_byte * 48)()
        pmsg = self.ct.byref(msg)
        while self.u32.GetMessageW(pmsg, None, 0, 0) > 0:
            self.u32.TranslateMessage(pmsg)
            self.u32.DispatchMessageW(pmsg)


BANNER_STAGE = (82 / 1600.0, 688 / 900.0, 620 / 1600.0, 724 / 900.0)
BANNER_BAR = (82 / 1600.0, 734 / 900.0, 620 / 1600.0, 740 / 900.0)
BANNER_KEEP_CLEAR = {
    "license": (80 / 1600.0, 758 / 900.0, 462 / 1600.0, 854 / 900.0),
    "logo": (108 / 1600.0, 136 / 900.0, 250 / 1600.0, 284 / 900.0),
    "title": (300 / 1600.0, 190 / 900.0, 1010 / 1600.0, 395 / 900.0),
}
BANNER_SECONDS_W = 0.07
BANNER_INK = 0xFF59636D
BANNER_TRACK = 0xFFD3D8DC
BANNER_FILL = 0xFF106681
BANNER_HEAD = 0xFFD97032
BANNER_ENV = "HD_STARTUP_BANNER"
TEST_DPI_ENV = "HD_STARTUP_TEST_DPI"


def splash_dpr(path):
    base = os.path.basename(path).split(".", 1)[0]
    tail = base[-3:]
    if len(tail) == 3 and tail[0] == "@" and "2" <= tail[1] <= "9" and tail[2] == "x":
        return int(tail[1])
    return 1


def _qround(x):
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


def banner_pixels(img_w, img_h, dpr, dpi, dpi_off=False):
    lw, lh = _qround(img_w / float(dpr)), _qround(img_h / float(dpr))
    f = 1.0 if dpi_off else dpi / 96.0
    return _qround(lw * f), _qround(lh * f)


def splash_position(monitor, w, h, dpi, dpi_off=False):
    f = 1.0 if dpi_off else dpi / 96.0
    left, top, right, bottom = monitor
    sw, sh = _qround((right - left) / f), _qround((bottom - top) / f)
    lw, lh = _qround(w / f), _qround(h / f)
    x = (sw - 1) // 2 - (lw - 1) // 2
    y = (sh - 1) // 2 - (lh - 1) // 2
    return left + _qround(x * f), top + _qround(y * f)


def banner_layout(w, h):
    def px(r):
        return [int(round(r[0] * w)), int(round(r[1] * h)), int(round(r[2] * w)), int(round(r[3] * h))]
    stage, bar = px(BANNER_STAGE), px(BANNER_BAR)
    sec = int(round(BANNER_SECONDS_W * w))
    return {"stage": [stage[0], stage[1], stage[2] - sec, stage[3]],
            "seconds": [stage[2] - sec, stage[1], stage[2], stage[3]],
            "bar": [bar[0], bar[1], bar[2], max(bar[3], bar[1] + 2)]}


def branding_splash(home):
    try:
        with open(os.path.join(home, "bin", "branding.xml"), "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    m = re.search(r"<SplashScreen>\s*([^<]*?)\s*</SplashScreen>", text)
    if not m or not m.group(1) or m.group(1) == "freecadsplash":
        return None
    path = m.group(1)
    if not os.path.isabs(path):
        path = os.path.join(home, path)
    return os.path.normpath(path) if os.path.isfile(path) else None


def user_splash(user_data):
    if not user_data:
        return None
    for sub in (("Gui", "images"), ("pixmaps",)):
        p = os.path.join(user_data, *(sub + ("splash_image.png",)))
        if os.path.isfile(p):
            return p
    return None


class _GdiPlus(object):
    PARGB = 0x000E200B

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct = ctypes
        d = self.dll = ctypes.WinDLL("gdiplus")
        P, PP, I, F, U = ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_int, ctypes.c_float, ctypes.c_uint
        for name, args in (
                ("GdiplusStartup", [ctypes.POINTER(ctypes.c_size_t), P, P]),
                ("GdipCreateBitmapFromFile", [wintypes.LPCWSTR, PP]),
                ("GdipGetImageWidth", [P, ctypes.POINTER(U)]),
                ("GdipGetImageHeight", [P, ctypes.POINTER(U)]),
                ("GdipCreateBitmapFromScan0", [I, I, I, I, P, PP]),
                ("GdipGetImageGraphicsContext", [P, PP]),
                ("GdipSetInterpolationMode", [P, I]),
                ("GdipSetPixelOffsetMode", [P, I]),
                ("GdipSetSmoothingMode", [P, I]),
                ("GdipSetTextRenderingHint", [P, I]),
                ("GdipCreateImageAttributes", [PP]),
                ("GdipSetImageAttributesWrapMode", [P, I, U, I]),
                ("GdipDisposeImageAttributes", [P]),
                ("GdipDrawImageRectRectI", [P, P, I, I, I, I, I, I, I, I, I, P, P, P]),
                ("GdipDeleteGraphics", [P]),
                ("GdipDisposeImage", [P]),
                ("GdipCreateSolidFill", [U, PP]),
                ("GdipDeleteBrush", [P]),
                ("GdipFillRectangle", [P, P, F, F, F, F]),
                ("GdipCreateFontFamilyFromName", [wintypes.LPCWSTR, P, PP]),
                ("GdipGetGenericFontFamilySansSerif", [PP]),
                ("GdipCreateFont", [P, F, I, I, PP]),
                ("GdipCreateStringFormat", [I, ctypes.c_ushort, PP]),
                ("GdipSetStringFormatAlign", [P, I]),
                ("GdipSetStringFormatLineAlign", [P, I]),
                ("GdipSetStringFormatTrimming", [P, I]),
                ("GdipDrawString", [P, wintypes.LPCWSTR, I, P, P, P, P]),
                ("GdipFlush", [P, I])):
            fn = getattr(d, name)
            fn.restype, fn.argtypes = I, args

        class StartupInput(ctypes.Structure):
            _fields_ = [("GdiplusVersion", ctypes.c_uint32), ("DebugEventCallback", ctypes.c_void_p),
                        ("SuppressBackgroundThread", wintypes.BOOL), ("SuppressExternalCodecs", wintypes.BOOL)]
        self.token = ctypes.c_size_t(0)
        self._input = StartupInput(1, None, False, False)
        self.check("GdiplusStartup", ctypes.byref(self.token), ctypes.byref(self._input), None)

    def check(self, name, *args):
        status = getattr(self.dll, name)(*args)
        if status != 0:
            raise OSError("%s failed: GDI+ status %d" % (name, status))

    def new(self, name, *args):
        out = self.ct.c_void_p()
        self.check(name, *(args + (self.ct.byref(out),)))
        return out

    def image_size(self, path):
        img = self.new("GdipCreateBitmapFromFile", path)
        try:
            iw, ih = self.ct.c_uint(), self.ct.c_uint()
            self.check("GdipGetImageWidth", img, self.ct.byref(iw))
            self.check("GdipGetImageHeight", img, self.ct.byref(ih))
            return iw.value, ih.value
        finally:
            self.dll.GdipDisposeImage(img)

    def load_scaled(self, path, w, h, buf):
        ct = self.ct
        img = self.new("GdipCreateBitmapFromFile", path)
        try:
            iw, ih = ct.c_uint(), ct.c_uint()
            self.check("GdipGetImageWidth", img, ct.byref(iw))
            self.check("GdipGetImageHeight", img, ct.byref(ih))
            target = self.new("GdipCreateBitmapFromScan0", w, h, w * 4, self.PARGB, ct.cast(buf, ct.c_void_p))
            try:
                g = self.new("GdipGetImageGraphicsContext", target)
                try:
                    attrs = self.new("GdipCreateImageAttributes")
                    try:
                        self.check("GdipSetInterpolationMode", g, 7)
                        self.check("GdipSetPixelOffsetMode", g, 2)
                        self.check("GdipSetImageAttributesWrapMode", attrs, 3, 0, 0)
                        self.check("GdipDrawImageRectRectI", g, img, 0, 0, w, h, 0, 0, iw.value, ih.value, 2, attrs,
                                   None, None)
                        self.check("GdipFlush", g, 1)
                    finally:
                        self.dll.GdipDisposeImageAttributes(attrs)
                finally:
                    self.dll.GdipDeleteGraphics(g)
            finally:
                self.dll.GdipDisposeImage(target)
        finally:
            self.dll.GdipDisposeImage(img)


class BannerCard(NativeCard):
    kind = "banner"
    CLASS_NAME = "HybridDesignStartupBanner"

    def __init__(self, title, visible, splash):
        self.splash = dict(splash)
        self.gp = _GdiPlus()
        NativeCard.__init__(self, title, visible)

    def _place(self):
        full, work, dpi = self._monitor(point=(0, 0))
        try:
            dpi = int(os.environ.get(TEST_DPI_ENV) or dpi)
        except ValueError:
            pass
        self.dpi = dpi
        dpi_off = bool(self.splash.get("dpi_off"))
        self.scale = 1.0 if dpi_off else dpi / 96.0
        path = self.splash["path"]
        self.image_size = self.gp.image_size(path)
        dpr = int(self.splash.get("dpr") or splash_dpr(path))
        self.w, self.h = banner_pixels(self.image_size[0], self.image_size[1], dpr, dpi, dpi_off)
        if self.w < 64 or self.h < 32 or self.w > 8192 or self.h > 8192:
            raise ValueError("splash %dx%d px is no banner" % (self.w, self.h))
        return splash_position((full.left, full.top, full.right, full.bottom), self.w, self.h, dpi, dpi_off)

    def _prepare(self):
        import struct
        ct, gp, w, h = self.ct, self.gp, self.w, self.h
        size = w * h * 4
        self.base = (ct.c_ubyte * size)()
        gp.load_scaled(self.splash["path"], w, h, self.base)

        info = ct.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0) + b"\0" * 4)
        bits = ct.c_void_p()
        screen = self.u32.GetDC(None)
        try:
            self.dib = self.gdi.CreateDIBSection(screen, info, 0, ct.byref(bits), None, 0)
            self.memdc = self.gdi.CreateCompatibleDC(screen)
        finally:
            self.u32.ReleaseDC(None, screen)
        if not self.dib or not bits.value or not self.memdc:
            raise OSError("no DIB for the banner")
        self.gdi.SelectObject(self.memdc, self.dib)
        self.bits, self.size = bits.value, size
        self.frame = gp.new("GdipCreateBitmapFromScan0", w, h, w * 4, gp.PARGB, ct.c_void_p(self.bits))
        g = self.g = gp.new("GdipGetImageGraphicsContext", self.frame)
        gp.check("GdipSetSmoothingMode", g, 4)
        gp.check("GdipSetTextRenderingHint", g, 4)
        self.layout = banner_layout(w, h)
        family = ct.c_void_p()
        if gp.dll.GdipCreateFontFamilyFromName("Segoe UI", None, ct.byref(family)) != 0:
            family = gp.new("GdipGetGenericFontFamilySansSerif")
        st = self.layout["stage"]
        em = (st[3] - st[1]) * 0.6
        self.font = gp.new("GdipCreateFont", family, em, 0, 2)
        self.pad = em / 6.0
        self.formats = {}
        for key, align in (("stage", 0), ("seconds", 2)):
            fmt = gp.new("GdipCreateStringFormat", 0x1000 | 0x2000, 0)
            gp.check("GdipSetStringFormatAlign", fmt, align)
            gp.check("GdipSetStringFormatLineAlign", fmt, 1)
            gp.check("GdipSetStringFormatTrimming", fmt, 5 if key == "stage" else 3)
            self.formats[key] = fmt
        self.gbrushes = dict((c, gp.new("GdipCreateSolidFill", c))
                             for c in (BANNER_INK, BANNER_TRACK, BANNER_FILL, BANNER_HEAD))
        self.layered_ok = None

    def _created(self):
        self._compose()

    def _compose(self):
        ct, gp, g = self.ct, self.gp, self.g
        ct.memmove(self.bits, self.base, self.size)
        for key in ("stage", "seconds"):
            x0, y0, x1, y1 = self.layout[key]
            text = self.texts["stage" if key == "stage" else "elapsed"]
            if text:
                if key == "stage":
                    rect = (ct.c_float * 4)(x0 - self.pad, y0, x1 - x0 + self.pad, y1 - y0)
                else:
                    rect = (ct.c_float * 4)(x0, y0, x1 - x0 + self.pad, y1 - y0)
                gp.dll.GdipDrawString(g, text, -1, self.font, ct.byref(rect), self.formats[key],
                                      self.gbrushes[BANNER_INK])
        x0, y0, x1, y1 = self.layout["bar"]
        bh = float(y1 - y0)
        gp.dll.GdipFillRectangle(g, self.gbrushes[BANNER_TRACK], x0, y0, x1 - x0, bh)
        a, b = self.bar
        f0, f1 = x0 + a * (x1 - x0), x0 + b * (x1 - x0)
        if f1 - f0 >= 0.5:
            head = min(f1 - f0, bh * 4.0)
            if f1 - f0 - head > 0:
                gp.dll.GdipFillRectangle(g, self.gbrushes[BANNER_FILL], f0, y0, f1 - f0 - head, bh)
            gp.dll.GdipFillRectangle(g, self.gbrushes[BANNER_HEAD], f1 - head, y0, head, bh)
        gp.dll.GdipFlush(g, 1)
        self._present()

    def _present(self):
        ct, wt, u32 = self.ct, self.wt, self.u32
        left, top = self.geometry[0], self.geometry[1]
        blend = (ct.c_ubyte * 4)(0, 0, 255, 1)
        screen = u32.GetDC(None)
        try:
            ok = u32.UpdateLayeredWindow(self.hwnd, screen, ct.byref(wt.POINT(left, top)),
                                         ct.byref(wt.SIZE(self.w, self.h)), self.memdc, ct.byref(wt.POINT(0, 0)), 0,
                                         ct.byref(blend), 2)
        finally:
            u32.ReleaseDC(None, screen)
        if self.layered_ok is None or not ok:
            self.layered_ok = bool(ok)

    def _blit(self, dc):
        pass

    def set_content(self, stage, elapsed, bar):
        if (stage, elapsed, bar) != (self.texts["stage"], self.texts["elapsed"], self.bar):
            self.texts["stage"], self.texts["elapsed"], self.bar = stage, elapsed, bar
            self._compose()

    def grab(self, path):
        import struct
        path = os.path.splitext(path)[0] + ".bmp"
        raw = self.ct.string_at(self.bits, self.size)
        header = struct.pack("<IiiHHIIiiII", 40, self.w, -self.h, 1, 32, 0, len(raw), 2835, 2835, 0, 0)
        with open(path, "wb") as f:
            f.write(b"BM" + struct.pack("<IHHI", 14 + 40 + len(raw), 0, 0, 54) + header + raw)
        return path


class QtCard(object):
    kind = "qt"

    def __init__(self, title, visible):
        from PySide6 import QtCore, QtWidgets
        self.QtCore = QtCore
        self.app = QtWidgets.QApplication([sys.argv[0]])
        self.app.setQuitOnLastWindowClosed(False)
        self.visible = visible
        w = self.widget = QtWidgets.QFrame()
        w.setObjectName("HDProgress")
        flags = (QtCore.Qt.WindowType.Tool | QtCore.Qt.WindowType.FramelessWindowHint
                 | QtCore.Qt.WindowType.WindowStaysOnTopHint | QtCore.Qt.WindowType.WindowDoesNotAcceptFocus
                 | QtCore.Qt.WindowType.WindowTransparentForInput)
        w.setWindowFlags(flags)
        w.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        w.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        w.setWindowTitle(title)
        w.setStyleSheet(
            "#HDProgress { background: %s; border: 1px solid %s; border-radius: 0px; }"
            "QLabel { color: %s; background: transparent; }"
            "#Title { font-weight: 600; }"
            "#Elapsed { color: %s; }"
            "QProgressBar { border: none; background: %s; max-height: %dpx; min-height: %dpx; }"
            "QProgressBar::chunk { background: %s; }" % (BG, BORDER, TEXT, MUTED, TRACK, BAR_H, BAR_H, CHUNK))
        self.title = QtWidgets.QLabel(objectName="Title")
        self.elapsed = QtWidgets.QLabel(objectName="Elapsed")
        self.elapsed.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.stage = QtWidgets.QLabel(objectName="Stage")
        self.bar_w = QtWidgets.QProgressBar()
        self.bar_w.setTextVisible(False)
        self.bar_w.setRange(0, 1000)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.title, 1)
        top.addWidget(self.elapsed)
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(MARGIN_X, MARGIN_TOP, MARGIN_X, MARGIN_BOTTOM)
        lay.setSpacing(SPACING)
        lay.addLayout(top)
        lay.addWidget(self.stage)
        lay.addWidget(self.bar_w)
        size = self.app.font().pointSizeF()
        scale = max(1.0, size / 9.0) if size and size > 0 else 1.0
        self.width = int(round(CARD_W * scale))
        w.setFixedSize(self.width, max(int(round(CARD_H * scale)), lay.sizeHint().height()))
        self.title.setText(title)
        area = self.app.primaryScreen().availableGeometry()
        w.move(area.center().x() - w.width() // 2,
               min(area.top() + int(area.height() * 0.64), area.bottom() - w.height() - 8))
        g = w.frameGeometry()
        self.geometry = [g.x(), g.y(), g.width(), g.height()]

    def set_content(self, stage, elapsed, bar):
        room = self.width - 2 * MARGIN_X
        self.stage.setText(self.stage.fontMetrics().elidedText(stage, self.QtCore.Qt.TextElideMode.ElideMiddle, room))
        self.elapsed.setText(elapsed)
        a, b = bar
        self.bar_w.setValue(int(round(b * 1000)))

    def text_shown(self):
        return self.stage.text()

    def show(self):
        if self.visible:
            self.widget.show()

    def active(self):
        return self.widget.isActiveWindow()

    def win_id(self):
        return int(self.widget.winId())

    def grab(self, path):
        path = os.path.splitext(path)[0] + ".png"
        self.widget.grab().save(path)
        return path

    def run(self, tick, interval_ms):
        timer = self.QtCore.QTimer()
        timer.timeout.connect(tick)
        timer.start(interval_ms)
        self.QtCore.QTimer.singleShot(0, tick)
        self._timer = timer
        self.app.exec()


def run_window(cfg):
    test_log = os.environ.get(TEST_LOG_ENV)

    visible = not test_log or os.environ.get("HD_STARTUP_TEST_SHOW") == "1"
    if not IS_WIN:
        if test_log:
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
    t0 = float(cfg.get("t0") or T_LAUNCH)
    pid = int(cfg.get("pid") or 0)

    def state(event, **data):
        if not test_log:
            return
        data["event"] = event
        data["t"] = round(time.time() - t0, 4)
        data["wall"] = round(time.time(), 4)
        try:
            with open(test_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(data, ensure_ascii=False) + "\n")
        except Exception:
            pass

    state("started", pid=os.getpid(), freecad_pid=pid, since_launch=round(time.time() - T_LAUNCH, 4))
    try:
        from hybriddesign.gui import progress_window as pw
    except Exception:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import progress_window as pw
    tracker = Tracker(cfg)
    ru = tracker.ru
    card = None
    splash = cfg.get("splash")
    if IS_WIN and splash and splash.get("path") and os.environ.get(BANNER_ENV) != "0":
        try:
            card = BannerCard(tr("title", ru), visible, splash)
        except Exception as exc:
            state("banner_failed", error="%s: %s" % (type(exc).__name__, exc))
    if card is None:
        card = (NativeCard if IS_WIN else QtCard)(tr("title", ru), visible)
    live = IS_WIN and visible
    win32 = pw.Win32() if live else None
    win32_pid = pw.Win32() if IS_WIN else None
    log_tail = Tail(cfg.get("log"), cfg.get("log_from"))
    msg_tail = Tail(cfg.get("msg"))
    state("ui_ready", backend=card.kind)

    st = {"shown": False, "topmost": None, "grabs": 0, "responsive": 0, "leaving": False, "initial_fg": 0,
          "main_hwnd": 0, "last_probe": 0.0, "lines": 0, "bar_key": None, "bar_t": time.time(), "raise_t": 0.0,
          "raises": 0}
    if win32 is not None:
        try:
            st["initial_fg"] = int(win32.u32.GetForegroundWindow() or 0)
        except Exception:
            pass

    def refresh():
        now = time.time()
        key = (tracker.i, tracker.n)
        if key != st["bar_key"]:
            st["bar_key"], st["bar_t"] = key, now
        bar = bar_geometry(tracker.i, tracker.n, now - st["bar_t"], now)
        card.set_content(tracker.text, tr("{s} s", ru).format(s=max(0, int(now - t0))), bar)

    def grab(reason):
        grab_dir = os.environ.get(GRAB_ENV)
        if not grab_dir or not st["shown"] or st["grabs"] >= 200:
            return
        try:
            os.makedirs(grab_dir, exist_ok=True)
            path = card.grab(os.path.join(grab_dir, "startup_%03d" % st["grabs"]))
            st["grabs"] += 1
            state("grab", path=path, reason=reason, line=card.text_shown())
        except Exception as exc:
            state("grab_failed", error=str(exc))

    def update_topmost():
        if win32 is None or not st["shown"]:
            return
        on = win32.foreground_is_ours(pid, st["main_hwnd"])
        if not on and st["initial_fg"]:
            try:
                on = int(win32.u32.GetForegroundWindow() or 0) == st["initial_fg"]
            except Exception:
                pass
        now = time.time()
        if on != st["topmost"]:
            win32.set_topmost(card.win_id(), on)
            st["topmost"], st["raise_t"] = on, now
        elif on and reraise_wanted(card.kind, cfg.get("mode")) and now - st["raise_t"] >= 0.25:
            st["raise_t"] = now
            if freecad_splash_up(win32, pid, card.geometry):
                win32.set_topmost(card.win_id(), True)
                st["raises"] += 1

    def show():
        st["shown"] = True
        refresh()
        card.show()
        update_topmost()
        extra = {}
        if card.kind == "banner":
            extra = {"dpi": card.dpi, "layout": card.layout, "image": list(card.image_size),
                     "splash": card.splash.get("path"), "layered_ok": card.layered_ok}
        state("shown", geometry=card.geometry, backend=card.kind, visible=visible, text=tracker.text,
              active=card.active(), since_launch=round(time.time() - T_LAUNCH, 4), **extra)
        grab("shown")
        if cfg.get("tmp"):
            clean_old(cfg["tmp"])

    def leave(reason):
        if st["leaving"]:
            return
        st["leaving"] = True
        state("exit", reason=reason, shown=st["shown"], text=tracker.text, lines=st["lines"], raises=st["raises"],
              mode=cfg.get("mode"))
        try:
            if cfg.get("msg") and cfg.get("own_msg", True):
                os.remove(cfg["msg"])
        except OSError:
            pass
        pw.end_process()

    def tick():
        now = time.time()
        if now - t0 > float(cfg.get("timeout", TIMEOUT)):
            leave("timeout")
            return
        for line in log_tail.lines():
            st["lines"] += 1
            tracker.log_line(line)
        for line in msg_tail.lines():
            try:
                tracker.hd_message(json.loads(line))
            except Exception:
                continue
        if tracker.hd_done:
            leave("done")
            return
        if pid and now - st.get("alive_t", 0) >= 0.25:
            st["alive_t"] = now
            alive = win32_pid.process_alive(pid) if win32_pid is not None else pw._process_alive_posix(pid)
            if not alive:
                leave("freecad_gone")
                return
        if not st["shown"] and now - t0 >= float(cfg.get("show_after", 0.0)):
            show()
        if tracker.changed:
            tracker.changed = False
            state("stage", text=tracker.text, i=tracker.i, n=tracker.n)
            if st["shown"]:
                refresh()
                grab("stage")
        if st["shown"]:
            refresh()
            update_topmost()

        if tracker.loop and (not tracker.hd_seen or now - tracker.hd_last > 5.0) and now - st["last_probe"] >= 0.2:
            st["last_probe"] = now
            if win32 is not None:
                if not st["main_hwnd"]:
                    st["main_hwnd"] = _main_window_of(win32, pid)
                ok = bool(st["main_hwnd"]) and win32.responsive(st["main_hwnd"], 100)
                st["responsive"] = st["responsive"] + 1 if ok else 0
                if st["responsive"] >= 3:
                    leave("freecad_responsive")
            elif now - tracker.last_line > 1.0:
                leave("log_quiet")
        elif win32 is not None and not st["main_hwnd"] and now - st["last_probe"] >= 0.5:
            st["last_probe"] = now
            st["main_hwnd"] = _main_window_of(win32, pid)

    card.run(tick, 50)
    leave("event_loop_ended")


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if len(argv) >= 3 and argv[1] == "--launch":
        cfg = launch(argv[2:])
        if cfg is None:
            return 0
        cfg["mode"] = "launch"
    elif len(argv) >= 3 and argv[1] == "--attach":
        cfg = json.loads(argv[2])
        cfg["own_msg"] = True
        cfg["mode"] = "attach"
    else:
        sys.stderr.write(__doc__)
        return 2
    try:
        run_window(cfg)
    except Exception:
        try:
            import traceback
            p = os.environ.get(TEST_LOG_ENV)
            if p:
                with open(p, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"event": "crash", "tb": traceback.format_exc()}) + "\n")
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
