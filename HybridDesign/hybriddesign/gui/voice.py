# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Voice input in HybridCAD: the microphone button of the review dock's comment window and of the agent chat."""
import json
import os
import secrets
import subprocess
import threading
import time
import urllib.error
import urllib.request

import FreeCAD as App

from hybriddesign.agent import paths, reading

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
POLL_S = 0.4
START_TIMEOUT_S = 20.0
NOT_SET_UP = "Voice input is not set up: press Install in %s (it installs the local speech recognition)" % reading.WHERE


def _pref():
    return App.ParamGet(PREF)


def say_log(text):
    App.Console.PrintLog("[HD] voice: %s\n" % text)


class Client(object):
    def __init__(self):
        self.proc = None
        self.port = None
        self.token = None
        self.lock = threading.Lock()
        self.listening = False
        self.session = 0
        self.errors_said = set()

    def python(self):
        own = _pref().GetString("VoicePython", "")
        if own:
            return own if os.path.isfile(own) else None
        return paths.env_python("voice-env")

    def _alive(self):
        return self.proc is not None and self.proc.poll() is None and self.port is not None

    def ensure_started(self):
        with self.lock:
            if self._alive():
                return
            exe = self.python()
            if not exe:
                raise LookupError(NOT_SET_UP)
            run = os.path.join(paths.root(), "run")
            os.makedirs(run, exist_ok=True)
            state = os.path.join(run, "voice-%d.json" % os.getpid())
            try:
                os.remove(state)
            except OSError:
                pass
            self.token = secrets.token_hex(32)
            args = [exe, paths.VOICE_SCRIPT, "--state", state, "--parent", str(os.getpid()),
                    "--model", _pref().GetString("VoiceModel", "large-v3-turbo") or "large-v3-turbo",
                    "--idle-unload", str(_pref().GetInt("VoiceIdleUnload", 300) or 300)]
            fake = _pref().GetString("VoiceFakeText", "")
            if fake:
                args += ["--fake-text", fake]
            env = dict(os.environ, HD_VOICE_TOKEN=self.token)
            for key in ("PYTHONHOME", "PYTHONPATH"):
                env.pop(key, None)
            self.proc = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            end = time.time() + START_TIMEOUT_S
            while time.time() < end:
                if self.proc.poll() is not None:
                    raise RuntimeError("the voice service quit at start (code %s); its log: %s"
                                       % (self.proc.returncode, os.path.splitext(state)[0] + ".log"))
                if os.path.isfile(state):
                    with open(state, encoding="utf-8") as f:
                        self.port = int(json.load(f)["port"])
                    say_log("service started (pid %d, port %d)" % (self.proc.pid, self.port))
                    return
                time.sleep(0.05)
            self.proc.kill()
            raise RuntimeError("the voice service did not start in %.0f s" % START_TIMEOUT_S)

    def call(self, path, body=None, timeout=60.0):
        data = json.dumps(body or {}).encode("utf-8")
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                reason = json.loads(exc.read().decode("utf-8")).get("error")
            except Exception:
                reason = None
            raise RuntimeError("%s: %s" % (path, reason or exc))

    def quit(self):
        if self._alive():
            try:
                self.call("/quit", timeout=2.0)
            except Exception as exc:
                say_log("quit: %s" % exc)
        self.proc = None
        self.port = None

    def listen(self, prompt, on_partial, on_failed, on_ready=None):
        self.session += 1
        session = self.session
        self.listening = True
        spoken = language()

        def work():
            try:
                self.ensure_started()
                if self.session != session:
                    return
                self.call("/listen", {"prompt": prompt, "language": spoken})
                if self.session != session:
                    self.call("/cancel", timeout=10.0)
                    return
                ready = False
                while self.listening and self.session == session:
                    p = self.call("/partial", timeout=10.0)
                    if p.get("error"):
                        raise RuntimeError(p["error"])
                    if p.get("loaded") and not ready:
                        ready = True
                        if on_ready:
                            _main(on_ready)
                    if p.get("text") and self.session == session:
                        _main(on_partial, p["text"])
                    time.sleep(POLL_S)
            except Exception as exc:
                if self.session == session:
                    self.listening = False
                    _main(on_failed, str(exc))
        threading.Thread(target=work, name="hd-voice-listen", daemon=True).start()

    def stop(self, on_final, on_failed):
        self.listening = False
        self.session += 1

        if not self._alive():
            _main(on_final, "")
            return

        def work():
            try:
                out = self.call("/stop", timeout=120.0)
                _main(on_final, out.get("text", ""))
            except Exception as exc:
                _main(on_failed, str(exc))
        threading.Thread(target=work, name="hd-voice-stop", daemon=True).start()

    def cancel(self):
        self.listening = False
        self.session += 1
        if not self._alive():
            return

        def work():
            try:
                self.call("/cancel", timeout=10.0)
            except Exception as exc:
                say_log("cancel: %s" % exc)
        threading.Thread(target=work, name="hd-voice-cancel", daemon=True).start()


def _main(fn, *args):
    from hybriddesign import main_thread
    main_thread.call_on_main(fn, *args, label="voice")


_client = [None]


def client():
    if _client[0] is None:
        _client[0] = Client()
        try:
            from PySide import QtWidgets
            QtWidgets.QApplication.instance().aboutToQuit.connect(_client[0].quit)
        except Exception as exc:
            say_log("no quit hook: %s" % exc)
    return _client[0]


def listen_at_once():
    return _pref().GetBool("VoiceListenAtOnce", False)


LANGUAGES = (("ru", "Russian"), ("en", "English"), ("de", "German"), ("fr", "French"), ("es", "Spanish"), ("it", "Italian"),
             ("pt", "Portuguese"), ("pl", "Polish"), ("tr", "Turkish"), ("uk", "Ukrainian"), ("zh", "Chinese"), ("ja", "Japanese"),
             ("ko", "Korean"))


def own_language():
    import FreeCADGui as Gui
    from PySide import QtCore
    chosen = App.ParamGet("User parameter:BaseApp/Preferences/General").GetString("Language", "")
    code = (dict(Gui.supportedLocales()).get(chosen) or "en")[:2].lower()
    if code == "en":
        code = QtCore.QLocale.system().name()[:2].lower()
    return code if code in dict(LANGUAGES) else "en"


def language():
    own = _pref().GetString("VoiceLanguage", "")
    return own if own in dict(LANGUAGES) else own_language()


def prompt_for(labels=()):
    from hybriddesign.agent import voice_text
    extra = ", ".join(l for l in labels if l)[:300]
    return " ".join(t for t in (voice_text.VOCABULARIES.get(language(), ""), extra and extra + ".") if t)


def make_button(parent, target, labels=lambda: ()):
    from PySide import QtWidgets

    class MicButton(QtWidgets.QToolButton):
        TIP = ("Dictate: press and speak - the text appears as you speak; press again to finish (the full pass "
               "corrects it). Recognised on this computer (Whisper), the sound is not sent anywhere.")

        def __init__(self):
            QtWidgets.QToolButton.__init__(self, parent)
            self.setObjectName("HD_ReviewMic")
            self.setText("\U0001F3A4")
            self.setCheckable(True)
            self.setToolTip(self.TIP)
            self.target = target
            self.labels = labels
            self.span = None
            self.state = "idle"
            self.after = None
            self.clicked.connect(self._clicked)

        def _text(self):
            return self.target.toPlainText() if hasattr(self.target, "toPlainText") else self.target.text()

        def _set_text(self, text, cursor):
            if hasattr(self.target, "setPlainText"):
                self.target.setPlainText(text)
                c = self.target.textCursor()
                c.setPosition(min(cursor, len(text)))
                self.target.setTextCursor(c)
            else:
                self.target.setText(text)
                self.target.setCursorPosition(min(cursor, len(text)))

        def _cursor(self):
            if hasattr(self.target, "textCursor"):
                return self.target.textCursor().position()
            return self.target.cursorPosition()

        def _put(self, words):
            if self.span is None:
                return
            start, old = self.span
            text = self._text()
            if text[start:start + len(old)] != old:
                start, old = len(text), ""
            new = words.strip()
            if new and start > 0 and not text[start - 1].isspace():
                new = " " + new
            text = text[:start] + new + text[start + len(old):]
            self.span = (start, new)
            self._set_text(text, start + len(new))

        def _clicked(self, checked):
            if checked:
                self.start()
            else:
                self.finish()

        def start(self):
            if self.state != "idle":
                return
            self.setChecked(True)
            self.state = "starting"
            self.span = (self._cursor(), "")
            self.setToolTip("Starting the voice service and loading the model (the first time about 6 s)...")
            client().listen(prompt_for(self.labels()), self._partial, self._failed, self._ready)

        def _ready(self):
            if self.state == "starting":
                self.state = "listening"
                self.setToolTip("Listening - press again to finish")

        def _partial(self, text):
            if self.state in ("starting", "listening"):
                self._put(text)

        def finish(self, after=None):
            if self.state not in ("starting", "listening"):
                if after:
                    after()
                return
            self.after = after
            self.state = "finishing"
            self.setChecked(False)
            self.setEnabled(False)
            self.setToolTip("Finishing the phrase...")
            client().stop(self._final, self._failed)

        def cancel(self):
            if self.state in ("starting", "listening", "finishing"):
                client().cancel()
            self._idle()

        def _final(self, text):
            if self.state == "finishing":
                self._put(text)
            after = self.after
            self._idle()
            if after:
                after()

        def _failed(self, reason):
            after = self.after
            self._idle()
            if reason == NOT_SET_UP:
                from hybriddesign.gui.commands import report_hint
                report_hint(reason)
            else:
                key = reason.split(":")[0]
                if key not in client().errors_said:
                    client().errors_said.add(key)
                    App.Console.PrintError("[HD] Voice input failed: %s\n" % reason)
                else:
                    say_log("failed again: %s" % reason)
                from hybriddesign.gui import status
                status.show("HybridDesign: voice input failed - %s" % reason, 8000)
            if after:
                after()

        def _idle(self):
            self.state = "idle"
            self.span = None
            self.after = None
            self.setChecked(False)
            self.setEnabled(True)
            self.setToolTip(self.TIP)

        @property
        def busy(self):
            return self.state != "idle"

    return MicButton()
