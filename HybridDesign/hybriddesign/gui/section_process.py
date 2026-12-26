# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The private process that builds the section caps, with a hard time budget and cancellation."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import FreeCAD as App

from hybriddesign.ops import runtime_identity, section

POLL_MS = 60


class CapJob(object):
    def __init__(self, shapes, base, normal, span, budget_s=None, on_cap=None, on_done=None,
                 workspace=None, parts=None, part_budget_s=None, order=None, shown=None):
        self.base = tuple(base)
        self.normal = tuple(normal)
        self.span = float(span)
        self.budget_s = float(section.DEFAULT_BUDGET_S if budget_s is None else budget_s)
        self.part_budget_s = float(section.DEFAULT_PART_BUDGET_S if part_budget_s is None
                                   else part_budget_s)
        self.quick_limit_s = self.budget_s * section.QUICK_LIMIT_FACTOR
        self.on_cap = on_cap
        self.on_done = on_done
        self.names = list(parts if shapes is None else shapes)

        self.shown = set(shown or ())
        self.caps = {}
        self.exact = set()
        self.processed = []
        self.process = None
        self.quick_process = None
        self.executable = None
        self.spawns = 0
        self.running = None
        self.running_since = 0.0
        self.timed_out = []
        self.failed = []
        self.exact_over = False
        self.timer = None
        self.log = None
        self.quick_log = None
        self.logs = []
        self.started = 0.0
        self.finished = False
        self.killed = False
        self.error = ""
        self.workspace = workspace
        if workspace is None:
            self.temporary = tempfile.TemporaryDirectory(prefix="hd-section-cap-", ignore_cleanup_errors=True)
            self.root = Path(self.temporary.name)
            self.out = self.root
            for name, shape in shapes.items():
                shape.exportBrep(str(self.root / (name + ".brep")))
        else:
            self.temporary = None
            self.root = workspace.root
            self.out = workspace.root / ("pass%03d" % workspace.passes)
            self.out.mkdir(exist_ok=True)
        sizes = {}
        for name in self.names:
            try:
                sizes[name] = (self.root / (name + ".brep")).stat().st_size
            except OSError:
                sizes[name] = 0
        if order:
            self.order = [name for name in order if name in self.names]
            self.order += [name for name in self.names if name not in self.order]
        else:
            self.order = section.cost_order(self.names, sizes)
        request = {"base": list(self.base), "normal": list(self.normal), "span": self.span,
                   "parts": self.order,
                   "quick_parts": [name for name in reversed(self.order) if name not in self.shown],
                   "out": str(self.out)}
        if self.workspace is not None:
            request["shapes"] = str(self.root)
        self.request = request
        (self.out / "input.json").write_text(json.dumps(request), encoding="utf-8")

    def start(self):
        executable = Path(App.getHomePath()) / "bin" / ("FreeCADCmd.exe" if os.name == "nt" else "FreeCADCmd")
        if not executable.is_file():
            self.error = "FreeCADCmd is not available for background section caps"
            self._finish()
            return self
        self.executable = executable
        try:
            self.process, self.log = self._spawn(executable, "worker_main", "worker")
        except Exception as exc:
            self.error = str(exc)
            self._finish()
            return self

        try:
            if self.workspace is None and self.request["quick_parts"]:
                self.quick_process, self.quick_log = self._spawn(executable, "quick_main", "quick")
        except Exception as exc:
            App.Console.PrintLog("[HD] section: no quick caps this pass (%s)\n" % exc)
        self.started = time.monotonic()
        self._start_timer()
        return self

    def _spawn(self, executable, entry, tag, request_name=None):
        ready = _take_standby(executable)
        if ready is not None:
            try:
                return ready.go(entry, self.out, request_name)
            except Exception as exc:
                ready.close()
                App.Console.PrintLog("[HD] section: the waiting cap process was not used (%s)\n" % exc)
        repository = str(Path(__file__).resolve().parents[2])
        shim = self.out / (tag + ".py")
        arguments = repr(str(self.out)) + ("" if request_name is None else ", %r" % request_name)
        shim.write_text("import sys\nsys.path.insert(0, %r)\n"
                        "from hybriddesign.ops.section import %s\n%s(%s)\n"
                        % (repository, entry, entry, arguments), encoding="utf-8")
        profile = self.out / ("profile" if tag == "worker" else "profile-" + tag)
        profile.mkdir(exist_ok=True)
        environment = os.environ.copy()
        environment["FREECAD_USER_HOME"] = str(profile)
        environment["FREECAD_USER_DATA"] = str(profile)
        prefix = "" if tag == "worker" else tag + "-"
        log = (self.out / (tag + ".log")).open("w", encoding="utf-8")
        kwargs = {}
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
            kwargs.update(startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            process = subprocess.Popen(
                runtime_identity.own_config_args(executable, shim, prefix),
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                cwd=str(self.out), env=environment, **kwargs)
        except Exception:
            log.close()
            raise
        return process, log

    def _start_timer(self):
        self.timer = None
        try:
            from PySide import QtCore, QtWidgets
            if QtWidgets.QApplication.instance() is None:
                return
            self.timer = QtCore.QTimer()
            self.timer.setInterval(POLL_MS)
            self.timer.timeout.connect(self.poll)
            self.timer.start()
        except Exception:
            self.timer = None

    def elapsed(self):
        return time.monotonic() - self.started

    def collect(self):
        fresh = []
        for name in self.names:
            if name in self.exact:
                continue
            for suffix, final in ((".cap.json", True), (".quick.json", False)):
                if not final and name in self.caps:
                    continue
                path = self.out / (name + suffix)
                if not path.is_file():
                    continue
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    break
                self.caps[name] = payload
                if final:
                    self.exact.add(name)
                fresh.append(name)
                if self.on_cap is not None:
                    try:
                        self.on_cap(name, payload)
                    except Exception as exc:
                        App.Console.PrintLog("[HD] section: a cap was not shown (%s)\n" % exc)
                break
        return fresh

    def _marked(self, name, suffix):
        return (self.out / (name + suffix)).is_file()

    def _answered(self, name):
        return (self._marked(name, ".cap.json") or self._marked(name, ".none")
                or self._marked(name, ".fail") or self._marked(name, ".timeout"))

    def _current(self):
        for name in self.order:
            if self._marked(name, ".run") and not self._answered(name):
                return name
        return None

    def _left(self):
        return [name for name in self.order
                if not self._marked(name, ".run") and not self._answered(name)]

    def _next_exact(self):
        left = self._left()
        if self.log is not None:
            self.logs.append(self.log)
        self.process = self.log = None
        self.running = None
        if not left or self.executable is None:
            self.exact_over = True
            return None
        self.spawns += 1
        tag = "worker%d" % (self.spawns + 1)
        request = dict(self.request)
        request["parts"] = left
        request_name = "input-%s.json" % tag
        (self.out / request_name).write_text(json.dumps(request), encoding="utf-8")
        try:
            self.process, self.log = self._spawn(self.executable, "worker_main", tag, request_name)
        except Exception as exc:
            App.Console.PrintLog("[HD] section: the exact pass did not go on (%s)\n" % exc)
            self.exact_over = True
            return None
        return self.process

    @staticmethod
    def _kill(process):
        if process is not None and process.poll() is None:
            try:
                process.kill()
                process.wait(timeout=0.5)
            except Exception:
                pass

    def _watch_exact(self):
        if self.process is None or self.exact_over:
            return
        if self.process.poll() is not None:
            current = self._current()
            if current is not None:
                self.failed.append(current)
                (self.out / (current + ".fail")).write_text("", encoding="utf-8")
            self._next_exact()
            return
        current = self._current()
        now = time.monotonic()
        if current != self.running:
            self.running, self.running_since = current, now
            return
        if current is None or now - self.running_since <= self.part_budget_s:
            return
        if not self._left():
            return
        self._kill(self.process)
        self.timed_out.append(current)

        (self.out / (current + ".timeout")).write_text("", encoding="utf-8")
        App.Console.PrintLog("[HD] section: %s had its %.0f s; its quick cap stands in\n"
                             % (current, self.part_budget_s))
        self._next_exact()

    def poll(self):
        if self.finished:
            return True
        self.collect()
        done = (self.out / "done.json").is_file()
        if done and not self.processed:
            try:
                self.processed = json.loads((self.out / "done.json").read_text(encoding="utf-8")).get("parts", [])
            except Exception:
                self.processed = []
        if not done:
            self._watch_exact()
        quick_alive = self.quick_process is not None and self.quick_process.poll() is None

        waiting = [n for n in self.names if n not in self.caps and n not in self.shown
                   and not self._marked(n, ".none")]
        elapsed = self.elapsed()
        if done or self.exact_over:
            if waiting and quick_alive and elapsed <= self.quick_limit_s:
                return False
            self.collect()
            self._finish()
            return True
        if elapsed > self.budget_s:
            if not self.killed:
                self.killed = True
                self.error = "the section caps ran out of their %.0f s budget" % self.budget_s
                self._kill(self.process)
            if waiting and quick_alive and elapsed <= self.quick_limit_s:
                return False
            self.collect()
            self._finish()
            return True
        return False

    def cancel(self):
        if not self.finished:
            self.killed = True
            self._finish()
        return self

    def _finish(self):
        self.finished = True
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass
            self.timer = None
        processes = [p for p in (self.process, self.quick_process) if p is not None]
        for process in processes:
            try:
                if process.poll() is None:
                    process.kill()
            except Exception:
                pass
        self.process = self.quick_process = None
        logs = [log for log in [self.log, self.quick_log] + self.logs if log is not None]
        self.log = self.quick_log = None
        self.logs = []

        no_section = [n for n in self.names if n not in self.caps and self._marked(n, ".none")]
        result = {"caps": dict(self.caps), "requested": list(self.names),
                  "no_section": no_section,
                  "skipped": [n for n in self.names if n not in self.caps and n not in no_section],
                  "timed_out": list(self.timed_out), "failed": list(self.failed),
                  "order": list(self.order),
                  "killed": self.killed, "error": self.error,
                  "elapsed_s": round(self.elapsed(), 3) if self.started else 0.0}
        if self.on_done is not None:
            try:
                self.on_done(result)
            except Exception as exc:
                App.Console.PrintLog("[HD] section: the cap pass was not finished off (%s)\n" % exc)
        temporary, root, out = self.temporary, self.root, self.out

        def reap():
            for process in processes:
                try:
                    process.wait(timeout=0.5)
                except Exception:
                    pass
            for log in logs:
                try:
                    log.close()
                except Exception:
                    pass
            if temporary is not None:
                try:
                    temporary.cleanup()
                except OSError:
                    shutil.rmtree(root, ignore_errors=True)
            elif out.is_dir():
                shutil.rmtree(out, ignore_errors=True)
        _after(reap, REAP_MS if self.killed else 0)
        return result


REAP_MS = 300


def _after(callback, delay_ms):
    try:
        from PySide import QtCore, QtWidgets
        if QtWidgets.QApplication.instance() is not None:
            QtCore.QTimer.singleShot(int(delay_ms), callback)
            return
    except Exception:
        pass
    callback()


STANDBY_COUNT = 2
STANDBY_IDLE_S = 600.0
_standby = []


class _Standby(object):
    def __init__(self, executable):
        self.executable = executable

        self.temporary = tempfile.TemporaryDirectory(prefix="hd-section-standby-", ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        repository = str(Path(__file__).resolve().parents[2])
        shim = self.root / "standby.py"
        shim.write_text("import sys\nsys.path.insert(0, %r)\n"
                        "from hybriddesign.ops.section import standby_main\nstandby_main(%r, %d, %r)\n"
                        % (repository, str(self.root), os.getpid(), STANDBY_IDLE_S), encoding="utf-8")
        profile = self.root / "profile"
        profile.mkdir(exist_ok=True)
        environment = os.environ.copy()
        environment["FREECAD_USER_HOME"] = str(profile)
        environment["FREECAD_USER_DATA"] = str(profile)
        self.log = (self.root / "standby.log").open("w", encoding="utf-8")
        kwargs = {}
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = subprocess.SW_HIDE
            kwargs.update(startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.process = subprocess.Popen(
                runtime_identity.own_config_args(executable, shim),
                stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT,
                cwd=str(self.root), env=environment, **kwargs)
        except Exception:
            self.log.close()
            self.temporary.cleanup()
            raise
        self.taken = False

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def go(self, entry, folder, request_name=None):
        from hybriddesign.ops.preview_ipc import write_json
        self.taken = True
        write_json(self.root / "go.json", {"entry": entry, "folder": str(folder),
                                           "request": request_name or "input.json"})
        return self.process, _SharedLog(self)

    def close(self):
        try:
            if self.process is not None and self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=0.5)
        except Exception:
            pass
        try:
            self.log.close()
        except Exception:
            pass
        try:
            self.temporary.cleanup()
        except OSError:
            shutil.rmtree(self.root, ignore_errors=True)


class _SharedLog(object):
    def __init__(self, standby):
        self.standby = standby

    def close(self):
        self.standby.close()


def prestart(executable=None):
    try:
        if executable is None:
            executable = Path(App.getHomePath()) / "bin" / ("FreeCADCmd.exe" if os.name == "nt" else "FreeCADCmd")
        if not Path(executable).is_file():
            return 0
        for waiting in [w for w in _standby if not w.alive()]:
            _standby.remove(waiting)
            waiting.close()
        while len(_standby) < STANDBY_COUNT:
            _standby.append(_Standby(executable))
        return len(_standby)
    except Exception as exc:
        App.Console.PrintLog("[HD] section: no cap process started ahead (%s)\n" % exc)
        return 0


def _take_standby(executable):
    while _standby:
        waiting = _standby.pop(0)
        if waiting.alive() and Path(waiting.executable) == Path(executable):
            _later(prestart)
            return waiting
        waiting.close()
    return None


def _later(callback):
    try:
        from PySide import QtCore, QtWidgets
        if QtWidgets.QApplication.instance() is not None:
            QtCore.QTimer.singleShot(0, callback)
            return
    except Exception:
        pass
    callback()


def close_standby():
    while _standby:
        _standby.pop().close()


import atexit
atexit.register(close_standby)


def build(shapes, base, normal, span, budget_s=None, on_cap=None, on_done=None, shown=None):
    return CapJob(shapes, base, normal, span, budget_s, on_cap, on_done, shown=shown).start()


class Workspace(object):
    def __init__(self, shapes, span):
        self.span = float(span)
        self.names = list(shapes)
        self.temporary = tempfile.TemporaryDirectory(prefix="hd-section-drag-", ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        self.passes = 0
        started = time.monotonic()
        for name, shape in shapes.items():
            shape.exportBrep(str(self.root / (name + ".brep")))
        self.export_s = round(time.monotonic() - started, 3)

    def job(self, base, normal, budget_s=None, on_cap=None, on_done=None, parts=None):
        self.passes += 1
        return CapJob(None, base, normal, self.span, budget_s, on_cap, on_done,
                      workspace=self, parts=parts or self.names).start()

    def close(self):
        try:
            self.temporary.cleanup()
        except OSError:
            shutil.rmtree(self.root, ignore_errors=True)
        return True
