# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What HybridDesign tells the start-up window (gui/startup_window.py) while FreeCAD starts."""
import json
import os
import sys
import time

import FreeCAD as App

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "StartupProgressWindow"
BANNER_KEY = "StartupBanner"
MSG_ENV = "HD_STARTUP_PROGRESS"
LOG_ENV = "HD_STARTUP_LOG"
T0_ENV = "HD_STARTUP_T0"
TEST_LOG_ENV = "HD_STARTUP_TEST_LOG"
READY_CALM = 0.3
READY_MAX = 15.0
BEAT_MS = 20
SHOW_AFTER = 0.5
HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "startup_window.py")


_session = [None]


def _russian():
    lang = App.ParamGet("User parameter:BaseApp/Preferences/General").GetString("Language", "")
    if lang:
        return lang.lower().startswith("russian")
    try:
        from PySide import QtCore
        return QtCore.QLocale.system().name().lower().startswith("ru")
    except Exception:
        return False


def _log(text):
    App.Console.PrintLog("[HD] start-up window: %s\n" % text)


def enabled():
    if os.environ.get("HD_STARTUP_WINDOW") == "0":
        return False
    return App.ParamGet(PARAM).GetBool(KEY, True)


class Session(object):
    def __init__(self, msg_path, ru):
        self.msg = msg_path
        self.ru = ru
        self.closed = False
        self.sequence = []
        self.pos = -1
        self.menu = {}
        self.timer = None
        self.loop_t = None
        self.beat = None
        self.calm_since = None
        self.log_path = os.environ.get(LOG_ENV)

    def t(self, text, **kw):
        return text.format(**kw) if kw else text

    def send(self, **msg):
        if self.closed or not self.msg:
            return
        try:
            with open(self.msg, "a", encoding="utf-8") as f:
                f.write(json.dumps(msg, ensure_ascii=False) + "\n")
        except Exception:
            self.msg = None

    def plan(self):
        import FreeCADGui as Gui
        wbs = Gui.listWorkbenches()
        self.sequence = startup_sequence()
        for name in set(self.sequence):
            try:
                self.menu[name] = getattr(wbs[name], "MenuText", "") or name.replace("Workbench", "")
            except Exception:
                self.menu[name] = name.replace("Workbench", "")
        self.announce(0)

    def announce(self, k):
        if not (0 <= k < len(self.sequence)):
            return
        self.pos = k
        name = self.menu.get(self.sequence[k], self.sequence[k])
        n_bg = len(self.sequence) - 2
        if k == 0 or k == len(self.sequence) - 1 or n_bg <= 0:
            self.send(stage="wb", text=self.t("Activating the workbench {name}", name=name))
        else:
            self.send(stage="wb", text=self.t("Loading workbench {i} of {n}: {name}", i=k, n=n_bg, name=name),
                      i=k - 1, n=n_bg)

    def activated(self, name):
        for k in range(max(self.pos, 0), len(self.sequence)):
            if self.sequence[k] == name:
                if k + 1 < len(self.sequence):
                    self.announce(k + 1)
                else:
                    self.pos = k + 1
                    self.send(stage="end", text=self.t("Finishing"))
                return

    def step(self, what):
        self.send(stage="hd", text=self.t("HybridDesign: {step}", step=self.t(what)))

    def watch(self):
        from PySide import QtCore
        self.timer = QtCore.QTimer()
        self.timer.timeout.connect(self._tick)
        self.timer.start(BEAT_MS)

    def _tick(self):
        import FreeCADGui as Gui
        now = time.time()
        if self.loop_t is None:
            mw = Gui.getMainWindow()
            if mw is None or not mw.property("eventLoop"):
                return
            self.loop_t = now
            self.beat = now
            self.calm_since = now
            if self.pos < len(self.sequence):
                self.send(stage="end", text=self.t("Finishing"))
            return
        if now - self.beat > 0.1:
            self.calm_since = now
        self.beat = now
        if now - self.calm_since >= READY_CALM or now - self.loop_t >= READY_MAX:
            self.finish("ready" if now - self.calm_since >= READY_CALM else "max")

    def finish(self, reason):
        if self.closed:
            return
        self.send(done=True, reason=reason, seconds=round(time.time() - _t0(), 3))
        self.closed = True
        if self.timer is not None:
            self.timer.stop()
            self.timer.deleteLater()
            self.timer = None
        _log_file_off(self.log_path)
        for key in (MSG_ENV, LOG_ENV, T0_ENV):
            os.environ.pop(key, None)
        _log("done (%s)" % reason)


def startup_sequence():
    import FreeCADGui as Gui
    general = App.ParamGet("User parameter:BaseApp/Preferences/General")
    wbs = Gui.listWorkbenches()
    start = App.ConfigGet("StartWorkbench") or ""
    autoload = general.GetString("AutoloadModule", start)
    start = general.GetString("LastModule", start) if autoload == "$LastModule" else autoload
    if start not in wbs:
        start = App.ConfigGet("StartWorkbench") or ""
    background = [w for w in general.GetString("BackgroundAutoloadModules", "").split(",") if w in wbs]
    return [start] + background + [start]


def effective_activations(sequence):
    out = []
    for name in sequence:
        if not out or out[-1] != name:
            out.append(name)
    return out


def _t0():
    try:
        return float(os.environ.get(T0_ENV) or 0) or _process_start()
    except ValueError:
        return _process_start()


def _process_start():
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            c, e, k, u = (wintypes.FILETIME() for _ in range(4))
            if k32.GetProcessTimes(k32.GetCurrentProcess(), ctypes.byref(c), ctypes.byref(e), ctypes.byref(k),
                                   ctypes.byref(u)):
                ft = (c.dwHighDateTime << 32) | c.dwLowDateTime
                return ft / 1e7 - 11644473600.0
        except Exception:
            pass
    return time.time()


def _log_file_off(path):
    if not path:
        return
    try:
        current = App.ConfigGet("LoggingFileName") or ""
        if os.path.normcase(os.path.abspath(current)) != os.path.normcase(os.path.abspath(path)):
            return
    except Exception:
        return
    for kind in ("Log", "Msg", "Wrn", "Err", "Critical", "Notification"):
        try:
            App.Console.SetStatus("File", kind, False)
        except Exception:
            pass


def splash_spec():
    if not App.ParamGet(PARAM).GetBool(BANNER_KEY, True):
        return None
    from hybriddesign.gui import startup_window as sw
    path = sw.user_splash(App.getUserAppDataDir())
    if not path:
        value = App.ConfigGet("SplashScreen") or ""
        if not value or value == "freecadsplash":
            return None
        path = value if os.path.isabs(value) else os.path.join(App.getHomePath(), value)
        if not os.path.isfile(path):
            return None
    dpi_off = App.ParamGet("User parameter:BaseApp/Preferences/HighDPI").GetBool("DisableDpiScaling", False)
    return {"path": os.path.normpath(path), "dpr": sw.splash_dpr(path), "dpi_off": dpi_off}


def _spawn_window(ru):
    import subprocess
    import tempfile
    try:
        from hybriddesign.gui import open_progress
        python = open_progress.helper_python()
    except Exception:
        python = None
    if not python or not os.path.isfile(HELPER):
        return None
    msg = os.path.join(tempfile.gettempdir(), "hd-startup-%d-%d.jsonl" % (os.getpid(), int(time.time())))
    try:
        open(msg, "w").close()
        try:
            splash = splash_spec()
        except Exception as exc:
            _log("no banner: %s" % exc)
            splash = None

        cfg = {"pid": os.getpid(), "msg": msg, "t0": _process_start(), "lang_ru": ru, "splash": splash,
               "show_after": time.time() - _process_start() + (0.0 if splash else SHOW_AFTER)}
        env = dict(os.environ)
        for key in ("PYTHONHOME", "PYTHONPATH"):
            env.pop(key, None)
        subprocess.Popen([python, HELPER, "--attach", json.dumps(cfg)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, env=env,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:
        _log("window not started: %s" % exc)
        return None
    return msg


def install():
    if _session[0] is not None or not enabled():
        return
    try:
        import FreeCADGui as Gui
        mw = Gui.getMainWindow()
        if mw is None or mw.property("eventLoop"):
            return
        ru = _russian()
        msg = os.environ.get(MSG_ENV)
        if not msg:
            msg = _spawn_window(ru)
        if not msg:
            return
        s = Session(msg, ru)
        _session[0] = s
        s.step("add-on hooks")
        mw.workbenchActivated.connect(s.activated)
        s.watch()
    except Exception as exc:
        _log("not installed: %s" % exc)


def plan():
    s = _session[0]
    if s is None or s.closed:
        return
    try:
        s.plan()
    except Exception as exc:
        _log("no workbench sequence: %s" % exc)


def step(what):
    s = _session[0]
    if s is not None and not s.closed:
        s.step(what)


def active():
    s = _session[0]
    return s is not None and not s.closed


def session():
    return _session[0]
