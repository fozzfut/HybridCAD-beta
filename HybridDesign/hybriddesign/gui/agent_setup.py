# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HD_AgentSetup: the window where the agent of the Review dock, the voice input and the terminal's access are set up."""
import json
import os
import subprocess
import threading

import FreeCAD as App
from PySide import QtCore, QtWidgets

from hybriddesign.agent import paths, providers, reading

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
SCRIPT = os.path.join(paths.HERE, "setup_env.py")
CHECK_SCRIPT = os.path.join(paths.HERE, "check.py")
MODELS_SCRIPT = os.path.join(paths.HERE, "providers.py")
PARTS = {"agent": ("bridge", "poppler"), "voice": ("voice",)}
BAD, GOOD = "#e53935", "#43a047"
HOW = ("To give the agent a task: select a part, press R (Review Parts), draw or pin on it what should be done, then "
       "Send to agent.")
_running = [None]
_window = [None]


def _pref():
    return App.ParamGet(PREF)


def _main(fn, *args):
    from hybriddesign import main_thread
    main_thread.call_on_main(fn, *args, label="agent setup")


def _tell(name, *args):
    if _window[0] is not None:
        getattr(_window[0], name)(*args)


def _clean_env():
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    for k in ("PYTHONHOME", "PYTHONPATH"):
        env.pop(k, None)
    return env


def _lines(args, on_event, on_end=None, name="hd-agent-setup"):
    proc = subprocess.Popen(args, env=_clean_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def read():
        for raw in proc.stdout:
            try:
                ev = json.loads(raw.decode("utf-8"))
            except ValueError:
                _main(App.Console.PrintLog, "[HD] agent setup: %s\n" % raw.decode("utf-8", "replace").rstrip())
                continue
            _main(on_event, ev)
        code = proc.wait()
        if on_end is not None:
            _main(on_end, code)
    threading.Thread(target=read, name=name, daemon=True).start()
    return proc


def check_command(ask=None):
    if ask is not None and providers.split(ask)[0]:
        return [paths.plain_python(), MODELS_SCRIPT, "--ask", ask]
    exe = paths.env_python("bridge-env", windowless=False)
    if not exe or not paths.claude_exe():
        return None
    return [exe, CHECK_SCRIPT] + (["--ask", ask] if ask is not None else [])


def login_command():
    exe = paths.claude_exe()
    return [exe, "auth", "login", "--console"] if exe else None


def install_command(part):
    return [paths.plain_python(), SCRIPT] + [a for step in PARTS[part] for a in ("--only", step)]


def _install_line(ev):
    state, step = ev.get("state"), ev.get("step")
    if step == "all":
        if state == "done":
            App.Console.PrintMessage("[HD] Agent setup finished (%s)\n" % paths.root())
        return
    if state == "fail":
        App.Console.PrintError("[HD] Agent setup: %s failed: %s\n" % (step, ev.get("reason")))
        _tell("installing", "%s failed: %s" % (step, (ev.get("reason") or "").strip()[-300:]), True)
    elif state in ("start", "done", "skip"):
        word = {"start": "installing...", "done": "done", "skip": "already there"}[state]
        App.Console.PrintMessage("[HD] Agent setup: %s - %s\n" % (step, word))
        _tell("installing", "%s - %s" % (step, word), False)


def _install_end(code):
    _running[0] = None
    if code:
        App.Console.PrintError("[HD] Agent setup ended with code %d - see the lines above\n" % code)
    _tell("installed", code)


def install(part):
    if _running[0] is not None and _running[0].poll() is None:
        return None
    App.Console.PrintMessage("[HD] Agent setup started: %s into %s\n" % (part, paths.root()))
    _running[0] = _lines(install_command(part), _install_line, _install_end)
    return _running[0]


class SetupWindow(QtWidgets.QDialog):
    def __init__(self, parent=None):
        QtWidgets.QDialog.__init__(self, parent)
        self.setObjectName("HD_AgentSetupWindow")
        self.setWindowTitle("Agent and Voice")
        self.signed_in = None
        self._checks = 0
        self._asking = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(self._agent_box())
        lay.addWidget(self._voice_box())
        lay.addWidget(self._terminal_box())
        how = self._label(HOW)
        lay.addWidget(how)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.close_button = QtWidgets.QPushButton("Close", self)
        self.close_button.setToolTip("Close the window; every setting is kept already")
        self.close_button.clicked.connect(self.close)
        row.addWidget(self.close_button)
        lay.addLayout(row)
        self.setMinimumWidth(520)

    def _label(self, text=""):
        label = QtWidgets.QLabel(text, self)
        label.setWordWrap(True)
        return label

    def _button(self, text, tip, slot, name):
        button = QtWidgets.QPushButton(text, self)
        button.setObjectName(name)
        button.setToolTip(tip)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: self._safe(slot))
        return button

    def _switch(self, text, tip, key, default):
        box = QtWidgets.QCheckBox(text, self)
        box.setObjectName("HD_" + key)
        box.setToolTip(tip)
        box.setChecked(_pref().GetBool(key, default))
        box.toggled.connect(lambda on: self._keep(key, on))
        return box

    def _row(self, form, title, label, button=None):
        row = QtWidgets.QHBoxLayout()
        row.addWidget(label, 1)
        if button is not None:
            row.addWidget(button)
        form.addRow(title, row)

    def _agent_box(self):
        from hybriddesign.gui import agent_task
        box = QtWidgets.QGroupBox("Agent of the review", self)
        form = QtWidgets.QFormLayout(box)
        self.agent_state = self._label()
        self.agent_install = self._button("Install", "Download the bridge to Claude Code (about 0.4 GB, once) into %s"
                                          % paths.root(), lambda: self._install("agent"), "HD_AgentInstall")
        self._row(form, "Program", self.agent_state, self.agent_install)
        self.login_state = self._label()
        self.login_button = self._button("Sign In", "Open the sign-in of your Claude Console account in the browser: you pay Anthropic for what the agent uses. HybridCAD sees neither "
                                         "the password nor a key", self.sign_in, "HD_AgentSignIn")
        self._row(form, "Account", self.login_state, self.login_button)
        self.model = QtWidgets.QComboBox(self)
        self.model.setObjectName("HD_AgentModel")
        self.model.setToolTip("The model that works on the tasks sent from now on: Claude's, and those of Ollama, LM Studio, "
                              "DeepSeek and Qwen found now")
        self._claude, self._others = [], []
        current = _pref().GetString("AgentModel", "") or agent_task.DEFAULT_MODEL
        self.model.addItem(current, current)
        self.model.activated.connect(lambda _i: self._model_chosen())
        form.addRow("Model", self.model)
        self.model_note = self._label()
        form.addRow("", self.model_note)
        self.others_note = self._label()
        self.others_note.setObjectName("HD_AgentOtherModels")
        form.addRow("", self.others_note)
        self.full = self._switch("Full access: every file, the internet and the command line, without asking",
                                 "On: the agent has all the tools of Claude Code. Off: it works on the part only, and "
                                 "what stands below says what it may read", "AgentFullAccess", False)
        self.web = self._switch("May search the web", "Web search and pages: references, catalogues, drawings",
                                "AgentWeb", True)
        self.files = self._switch("May read files", "Reads the files of the project's folder: catalogues, drawings, "
                                  "pictures. It writes none. This keeps the agent to its work, it is no wall: its own code "
                                  "runs in HybridCAD, so do not let it work on a computer with other people's secrets",
                                  "AgentFiles", True)
        for w in (self.full, self.files):
            w.toggled.connect(lambda _on: self._access())
        for w in (self.full, self.web, self.files):
            form.addRow("Access" if w is self.full else "", w)
        self.folders = self._label()
        self.folders.setObjectName("HD_AgentFolders")
        self.more_folders = self._button("Add Folder...", "Let the agent read one more folder with all that is in it: your "
                                         "catalogues, your library of parts", self.add_folder, "HD_AgentAddFolder")
        self.no_folders = self._button("Project Only", "Take the added folders off again: the agent reads the project's "
                                       "folder alone", lambda: self._read_folders([]), "HD_AgentProjectOnly")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.folders, 1)
        row.addWidget(self.more_folders)
        row.addWidget(self.no_folders)
        form.addRow("", row)
        self._access()
        self.answer = self._label("Not checked yet")
        self.check_button = self._button("Check the Agent", "Ask the chosen model one short question, as a task would",
                                         self.ask, "HD_AgentCheck")
        self._row(form, "Check", self.answer, self.check_button)
        return box

    def _voice_box(self):
        box = QtWidgets.QGroupBox("Voice input (on this computer, the sound goes nowhere)", self)
        form = QtWidgets.QFormLayout(box)
        self.voice_state = self._label()
        self.voice_install = self._button("Install", "Download the speech recognition (Whisper, about 3.6 GB, once) "
                                          "into %s" % paths.root(), lambda: self._install("voice"), "HD_VoiceInstall")
        self._row(form, "Program", self.voice_state, self.voice_install)
        self.listen = self._switch("Listen as soon as the window of a mark opens", "Off: the microphone button starts it",
                                   "VoiceListenAtOnce", False)
        form.addRow("", self.listen)
        from hybriddesign.gui import voice
        names = dict(voice.LANGUAGES)
        self.spoken = QtWidgets.QComboBox(self)
        self.spoken.setObjectName("HD_VoiceLanguage")
        self.spoken.setToolTip("The language you speak")
        self.spoken.addItem("Automatic (%s)" % names[voice.own_language()], "")
        for code, name in voice.LANGUAGES:
            self.spoken.addItem(name, code)
        self.spoken.setCurrentIndex(max(0, self.spoken.findData(_pref().GetString("VoiceLanguage", ""))))
        self.spoken.activated.connect(lambda _i: _pref().SetString("VoiceLanguage", self.spoken.currentData()))
        form.addRow("Language", self.spoken)
        return box

    def _terminal_box(self):
        box = QtWidgets.QGroupBox("Claude Code in your own terminal", self)
        form = QtWidgets.QFormLayout(box)
        self.access = QtWidgets.QCheckBox("May look at the open model (read only)", self)
        self.access.setObjectName("HD_AgentAccessSwitch")
        self.access.setToolTip("The same switch as Agent Access on the ribbon")
        self.access.toggled.connect(lambda on: self._safe(lambda: self._terminal(on)))
        self.copy_button = self._button("Copy Command", "The command to paste once into the terminal", self.copy_command,
                                        "HD_AgentCopy")
        self._row(form, "", self.access, self.copy_button)
        return box

    def _safe(self, slot):
        try:
            slot()
        except Exception as exc:
            from hybriddesign.gui.commands import report_error
            report_error(exc)

    @staticmethod
    def _say(label, text, good=None):
        label.setText(text)
        label.setStyleSheet("" if good is None else "color:%s;font-weight:bold" % (GOOD if good else BAD))

    def _keep(self, key, on):
        _pref().SetBool(key, bool(on))

    def _access(self):
        claude = providers.split(self.model.currentData())[0] is None
        full = claude and self.full.isChecked()
        self.full.setEnabled(claude)
        self.web.setEnabled(claude and not full)
        self.files.setEnabled(not full)
        added = reading.added(_pref().GetString("AgentReadDirs", ""))
        self.folders.setText("Reads: " + ", ".join(["the project's folder"] + added))
        for w in (self.folders, self.more_folders, self.no_folders):
            w.setEnabled(not full and self.files.isChecked())
        self.no_folders.setVisible(bool(added))

    def add_folder(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "A folder the agent may read")
        if folder:
            self._read_folders(reading.added(_pref().GetString("AgentReadDirs", "")) + [os.path.abspath(folder)])

    def _read_folders(self, folders):
        _pref().SetString("AgentReadDirs", ";".join(reading.unique(folders)))
        self._access()
        self._fit()

    def _model_chosen(self):
        _pref().SetString("AgentModel", self.model.currentData())
        self._say(self.answer, "Not checked yet")
        self._say_model()

    def _say_model(self):
        provider, _name = providers.split(self.model.currentData())
        text = ""
        here = True
        if provider is not None:
            here, place = providers.where(self.model.currentData())
            text = "Works with the part's tools only: no web, no command line. " + (
                "It runs on this computer, nothing leaves it." if here else
                "The task, the numbers and the pictures of the part leave this computer: they go to %s." % place)
        self._say(self.model_note, text, None if here else False)
        self.model_note.setVisible(bool(text))
        self._access()
        self._sync_check()
        self._fit()

    def _sync_check(self):
        self.check_button.setEnabled(self._asking is None and check_command(ask=self.model.currentData() or "") is not None)

    def _fit(self):
        lay = self.layout()
        lay.activate()
        self.resize(self.width(), max(self.height(), lay.totalHeightForWidth(self.width())))

    def refresh(self):
        busy = _running[0] is not None and _running[0].poll() is None
        for part, label, button in (("agent", self.agent_state, self.agent_install),
                                    ("voice", self.voice_state, self.voice_install)):
            lacks = paths.missing(part)
            button.setVisible(bool(lacks))
            button.setEnabled(not busy)
            if not lacks:
                self._say(label, "Installed", True)
            elif not busy:
                self._say(label, "Not installed: %s" % ", ".join(lacks), False)
        self.sync_terminal()
        self.check()

    def sync_terminal(self):
        from hybriddesign.gui import agent_server
        on = agent_server.enabled() and agent_server.running()
        self.access.blockSignals(True)
        self.access.setChecked(on)
        self.access.blockSignals(False)
        self.copy_button.setEnabled(on)

    def event(self, ev):
        if ev.type() == QtCore.QEvent.WindowActivate and hasattr(self, "copy_button"):
            self.sync_terminal()
        return QtWidgets.QDialog.event(self, ev)

    def check(self):
        cmd = check_command()
        self._checks += 1
        mine = self._checks
        self.signed_in = None
        self.login_button.setEnabled(cmd is not None)
        self._say_model()
        _lines([paths.plain_python(), MODELS_SCRIPT, "--list"], lambda ev: _tell("others_found", mine, ev), name="hd-agent-models")
        if cmd is None:
            self._say(self.login_state, "Install the agent first")
            return
        self._say(self.login_state, "Checking...")
        _lines(cmd, lambda ev: _tell("checked", mine, ev), lambda code: _tell("check_ended", mine, code),
               name="hd-agent-check")

    def checked(self, number, ev):
        if number != self._checks:
            return
        if ev.get("step") == "account":
            self.signed_in = ev.get("signed_in")
            if self.signed_in:
                plan = ev.get("plan")
                self._say(self.login_state, "Signed in%s" % (" (Claude %s)" % plan.capitalize() if plan else ""), True)
            elif self.signed_in is None:
                self._say(self.login_state, "Not known: %s" % ev.get("reason"), False)
            else:
                self._say(self.login_state, "Not signed in, or the sign-in ran out: press Sign In", False)
            self.login_button.setText("Sign In Again" if self.signed_in else "Sign In")
        elif ev.get("step") == "models" and ev.get("models"):
            self._fill_models(ev["models"])
        elif ev.get("reason"):
            App.Console.PrintLog("[HD] agent setup: %s: %s\n" % (ev.get("step"), ev.get("reason")))

    def check_ended(self, number, code):
        if number == self._checks and self.login_state.text() == "Checking...":
            self._say(self.login_state, "Not known: the check ended with code %s (see the Report view)" % code, False)

    def others_found(self, number, ev):
        if number == self._checks and ev.get("step") == "others":
            self._others = ev.get("models") or []
            self.others_note.setText("; ".join(ev.get("silent") or []))
            self.others_note.setVisible(bool(ev.get("silent")))
            self._fill_models()

    def _fill_models(self, claude=None):
        self._claude = claude if claude is not None else self._claude
        groups = [self._claude, [m for m in self._others if m["here"]], [m for m in self._others if not m["here"]]]
        current = self.model.currentData()
        self.model.clear()
        if current not in [m["id"] for g in groups for m in g]:
            self.model.addItem(current, current)
        for group in groups:
            if group and self.model.count():
                self.model.insertSeparator(self.model.count())
            for m in group:
                self.model.addItem(m["text"], m["id"])
        self.model.setCurrentIndex(max(0, self.model.findData(current)))
        self._say_model()

    def sign_in(self):
        cmd = login_command()
        if cmd is None:
            return
        proc = subprocess.Popen(cmd, env=_clean_env(), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        self.login_button.setEnabled(False)
        self._say(self.login_state, "Finish the sign-in in the browser; the console window closes by itself")

        def wait():
            code = proc.wait()
            _main(_tell, "login_ended", code)
        threading.Thread(target=wait, name="hd-agent-login", daemon=True).start()

    def login_ended(self, code):
        App.Console.PrintLog("[HD] agent setup: the sign-in ended with code %s\n" % code)
        self._say(self.answer, "Not checked yet")
        self.check()

    def ask(self):
        cmd = check_command(ask=self.model.currentData() or "")
        if cmd is None or self._asking is not None:
            return
        _lines(cmd, lambda ev: _tell("answered", ev), lambda code: _tell("ask_ended", code), name="hd-agent-ask")
        self._asking = self.model.currentData() or ""
        self._sync_check()
        self._say(self.answer, "Asking...")

    def answered(self, ev):
        if self._asking != (self.model.currentData() or ""):
            return
        if ev.get("ok"):
            self._say(self.answer, "The agent answers (%.0f s): tasks can be sent" % (ev.get("seconds") or 0), True)
        elif ev.get("auth"):
            self._say(self.answer, "Claude did not let the agent in: press Sign In", False)
        else:
            self._say(self.answer, "No answer: %s" % ev.get("text"), False)

    def ask_ended(self, code):
        self._asking = None
        self._sync_check()
        if self.answer.text() == "Asking...":
            self._say(self.answer, "No answer: the check ended with code %s (see the Report view)" % code, False)

    def _install(self, part):
        if install(part) is None:
            return
        self._part = part
        for button in (self.agent_install, self.voice_install):
            button.setEnabled(False)
        self.installing("starting...", False)

    def installing(self, text, failed):
        label = self.voice_state if getattr(self, "_part", "agent") == "voice" else self.agent_state
        self._failed = failed or getattr(self, "_failed", False)
        self._say(label, text, False if failed else None)

    def installed(self, code):
        failed, self._failed = getattr(self, "_failed", False), False
        label = self.voice_state if getattr(self, "_part", "agent") == "voice" else self.agent_state
        reason = label.text()
        self.refresh()
        if code or failed:
            self._say(label, reason if failed else "The install ended with code %s (see the Report view)" % code, False)

    def _terminal(self, on):
        from hybriddesign.gui import agent_server
        agent_server.set_enabled(on)
        agent_server.sync_command()
        self.sync_terminal()

    def copy_command(self):
        from hybriddesign.gui import agent_server, status
        QtWidgets.QApplication.clipboard().setText(agent_server.add_command(agent_server._state["port"]))
        status.show("HybridDesign: the command is in the clipboard - paste it once into the terminal", 8000)


def run():
    import FreeCADGui as Gui
    w = _window[0]
    if w is None:
        w = _window[0] = SetupWindow(Gui.getMainWindow())
        w.setAttribute(QtCore.Qt.WA_DeleteOnClose, False)
    w.show()
    w.raise_()
    w.activateWindow()
    w.refresh()
    return w
