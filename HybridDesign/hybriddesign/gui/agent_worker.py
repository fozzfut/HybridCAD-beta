# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HybridCAD's end of the review agent's own FreeCAD."""
import collections
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import uuid
import zipfile

import FreeCAD as App

from hybriddesign import exchange

START_S = 120.0
POLL_S = 0.02
RESTARTS = 5
SUFFIX = ".agent-copy.FCStd"


def work_path(part_file, taken=()):
    folder, name = os.path.split(os.path.abspath(part_file))
    taken, number = {os.path.normcase(os.path.abspath(path)) for path in taken}, 1
    while True:
        path = os.path.join(folder, os.path.splitext(name)[0] + ("" if number == 1 else "-%d" % number) + SUFFIX)
        if os.path.normcase(path) not in taken:
            return path
        number += 1


def stamp(path):
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return [st.st_mtime_ns, st.st_size]


def settle(work):
    folder, name = os.path.split(work)
    try:
        found = [os.path.join(folder, n) for n in os.listdir(folder) if re.fullmatch(re.escape(name) + r"\.[0-9a-fA-F-]{36}", n)]
        for left in sorted(found, key=os.path.getmtime, reverse=True):
            if os.path.exists(work) or not zipfile.is_zipfile(left):
                os.remove(left)
            else:
                os.replace(left, work)
    except OSError as exc:
        App.Console.PrintLog("[HD] agent worker: what a save of %s left was not cleared: %s\n" % (work, exc))


class WorkerGone(RuntimeError):
    restarted = False
    kept = False
    lost = ()


class WorkerLink(object):
    def __init__(self, folder):
        self.root = Path(folder) / "worker"
        self.process = None
        self.log = None
        self.ready = None
        self.lock = threading.Lock()
        self.calls = 0
        self.life = threading.Lock()
        self.stopped = False
        self.with_what = None
        self.restarts = 0
        self.news = collections.deque()
        self.held = []

    def start(self, work, cfg):
        with self.life:
            self.stopped, self.restarts = False, 0
            return self._start(work, cfg)

    def _start(self, work, cfg):
        from hybriddesign.gui import compute_pool
        from hybriddesign.ops import runtime_identity
        self._end(3.0)
        self.with_what = (work, dict(cfg))
        runtime = runtime_identity.current()
        exe = Path(runtime["executable"]).parent / ("FreeCADCmd.exe" if os.name == "nt" else "FreeCADCmd")
        if not exe.is_file():
            raise RuntimeError("FreeCADCmd is not in this installation (%s): the agent cannot have its own FreeCAD"
                               % exe.parent)
        if self.root.exists():
            shutil.rmtree(str(self.root), ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)
        conf = dict(cfg, work=str(work), parent_pid=os.getpid())
        (self.root / "worker.json").write_text(json.dumps(conf, ensure_ascii=False, default=str), encoding="utf-8")
        repo = str(Path(__file__).resolve().parents[2])
        shim = self.root / "worker.py"
        shim.write_text("import sys\nsys.path.insert(0, %r)\nfrom hybriddesign.agent.worker import main\nmain(%r)\n"
                        % (repo, str(self.root)), encoding="utf-8")
        user_cfg = App.ConfigGet("UserParameter") or ""
        if user_cfg and os.path.isfile(user_cfg):
            shutil.copy2(user_cfg, str(self.root / "user.cfg"))
        env = os.environ.copy()
        env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")
        for k in ("PYTHONHOME", "PYTHONPATH"):
            env.pop(k, None)
        self.log = (self.root / "worker.log").open("w", encoding="utf-8")
        kw = {}
        if os.name == "nt":
            info = subprocess.STARTUPINFO()
            info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            info.wShowWindow = subprocess.SW_HIDE
            kw.update(startupinfo=info, creationflags=subprocess.CREATE_NO_WINDOW | 0x00004000)
        self.process = subprocess.Popen(runtime_identity.own_config_args(exe, shim),
                                        stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT,
                                        cwd=str(self.root), env=env, **kw)
        compute_pool.contain(self.process)
        self.ready = None
        App.Console.PrintLog("[HD] agent worker started for task %s (pid %d) on %s\n"
                             % (cfg.get("task_id"), self.process.pid, work))
        return self.process.pid

    def _again(self, what, name, before):
        said = str(self._gone(what))
        if not self.stopped:
            App.Console.PrintLog("[HD] agent worker: %s\n" % said)
            self._end(0.0)
        kept, lost = self._over(before)
        if lost:
            said += ". Lost with it, because your copy could not be saved: %s" % ", ".join(lost)

        def gone(more="", restarted=False):
            out = WorkerGone(said + more)
            out.restarted, out.kept, out.lost = restarted, kept, lost
            return out
        if self.stopped:
            return gone()
        if self.restarts >= RESTARTS:
            return gone(". It has crashed or hung %d times now and is not started again: finish with what is kept"
                        % (RESTARTS + 1))
        self.restarts += 1
        try:
            try:
                shutil.copy2(str(self.root / "worker.log"), str(self.root.parent / ("worker-%d.log" % self.restarts)))
            except OSError:
                pass
            self._start(*self.with_what)
        except Exception as exc:
            return gone(". It could not be started again: %s" % exc)
        return gone(". It has been started again on your copy, with the edits kept before. Look at the part first (tree): "
                    "%s. Do not repeat the same call, it may end the same way" % (
                        "%s saved the copy before that, so its edit is in it" if kept else "%s was most likely not done") % name,
                    True)

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def log_tail(self, n=2000):
        try:
            lines = (self.root / "worker.log").read_bytes()[-n:].decode("utf-8", "replace").splitlines()
        except OSError:
            return ""
        return next((line.strip() for line in reversed(lines) if re.search("error|exception|violation|abort", line, re.I)), "")

    def _gone(self, what):
        code = self.process.poll() if self.process is not None else None
        tail = self.log_tail()
        return WorkerGone("the agent's own FreeCAD %s (code %s)%s" % (what, code, (": " + tail) if tail else ""))

    def wait_ready(self, timeout=START_S):
        if self.ready is not None:
            return self.ready
        if self.process is None:
            raise WorkerGone("the agent's own FreeCAD is not running")
        end = time.monotonic() + timeout
        path = self.root / "ready.json"
        while time.monotonic() < end:
            if path.exists():
                ready = exchange.read_json(path)
                if not ready.get("ok"):
                    raise WorkerGone("the agent's own FreeCAD did not open the part: %s" % ready.get("error"))
                self.ready = ready
                return ready
            if not self.alive():
                raise self._gone("ended before it was ready")
            time.sleep(POLL_S)
        raise WorkerGone("the agent's own FreeCAD did not start in %.0f s" % timeout)

    def _ready_for(self, name):
        while True:
            try:
                self.wait_ready()
                if self.alive():
                    return
            except WorkerGone:
                if self.process is None or self.alive() or (self.root / "ready.json").exists():
                    raise
            with self.life:
                gone = self._again("ended before %s" % name, name, stamp(self.with_what[0]))
            if gone.lost or not gone.restarted:
                raise gone

    def call(self, name, args, timeout):
        with self.lock:
            self._ready_for(name)
            before, title = stamp(self.with_what[0]), "Agent: %s" % (args.get("title") or name)
            try:
                answer = self._ask(name, args, timeout, before)
                written = self._written(before)
                if written:
                    self._saved()

                    if not answer.get("ok") and not self._ask("save", {}, timeout, before).get("ok"):
                        self.news.append({"edited": [title]})
            except WorkerGone as gone:
                if gone.kept and name != "save":
                    self.news.append({"edited": [title]})
                raise
            if answer.get("save_error") and not written:
                if answer.get("created_files"):
                    self.news.append({"created_files": answer["created_files"]})
                self.held.append(answer)
            else:
                self._tell(answer)
            return answer

    def _ask(self, name, args, timeout, before):
        rid = uuid.uuid4().hex
        exchange.write_json(self.root / ("req-%s.json" % rid), {"name": name, "args": args}, ensure_ascii=False, default=str)
        self.calls += 1
        ans = self.root / ("ans-%s.json" % rid)
        end = time.monotonic() + timeout
        while not ans.exists() and self.alive() and time.monotonic() < end:
            time.sleep(POLL_S)
        if not ans.exists():
            what = "did not answer %s in %.0f s" % (name, timeout) if self.alive() else "ended while it ran %s" % name
            with self.life:
                if not ans.exists():
                    raise self._again(what, name, before)
        answer = exchange.read_json(ans)
        self.with_what[1]["active"] = answer.pop("active", None)
        try:
            ans.unlink()
        except OSError:
            pass
        return answer

    def _written(self, before):
        return stamp(self.with_what[0]) not in (None, before)

    def _tell(self, answer):
        if answer.get("part_name"):
            self.with_what[1]["part_name"] = answer["part_name"]
        if answer.get("edited") or answer.get("created_files") or answer.get("part_name"):
            self.news.append(answer)

    def not_saved(self):
        return [title for answer in self.held for title in answer["edited"]]

    def _saved(self):
        held, self.held = self.held, []
        for answer in held:
            self._tell(answer)

    def _over(self, before):
        kept = self._written(before)
        if kept:
            self._saved()
        lost, self.held = self.not_saved(), []
        if lost:
            self.news.append({"lost": lost})
        return kept, lost

    def stop(self, timeout=3.0):
        self.stopped = True
        before = stamp(self.with_what[0]) if self.with_what else None
        with self.life:
            self._end(timeout)
        with self.lock:
            if self.held:
                self._over(before)

    def _end(self, timeout):
        proc, self.process = self.process, None
        if proc is not None and proc.poll() is None:
            try:
                (self.root / "stop").write_text("stop")
                proc.wait(timeout=timeout)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=5.0)
                except Exception:
                    pass
        if proc is not None:
            settle(self.with_what[0])
        if self.log is not None:
            try:
                self.log.close()
            except OSError:
                pass
            self.log = None
        self.ready = None
