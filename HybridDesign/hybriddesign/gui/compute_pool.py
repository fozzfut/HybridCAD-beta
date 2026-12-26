# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A pool of geometry worker processes: model work off the window's thread, several jobs at once."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

import FreeCAD as App

from hybriddesign import exchange

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
IDLE_S = 300.0
SPARE_S = 60.0
START_S = 120.0
SLOW_S = 30.0
STARTS = 2
AGAIN_S = 10.0

_pool = None
_lock = threading.Lock()
_job_object = []


def workers_wanted():
    n = App.ParamGet(PREF).GetInt("ComputeWorkers", 0)
    if n <= 0:
        n = max(1, min(4, (os.cpu_count() or 2) // 2))
    return n


def contain(process):
    from hybriddesign.gui import mesh_process
    if not _job_object:
        _job_object.append(mesh_process._kill_on_close_job())
    return mesh_process._put_in_job(_job_object[0], process)


class Future(object):
    def __init__(self, callback=None, limit=None, urgent=False, since=0, progress=None):
        self.event = threading.Event()
        self.taken = threading.Event()
        self.value = None
        self.folder = None
        self.callback = callback
        self.progress = progress
        self.limit = limit
        self.urgent = urgent
        self.failed = []
        self.since = since
        self.again = 0.0

    def done(self):
        return self.event.is_set()

    def result(self, timeout=None):
        if not self.event.wait(timeout):
            raise TimeoutError("the geometry job did not finish in %s s" % timeout)
        return self.value

    def _say(self, value):
        try:
            from hybriddesign import main_thread
            main_thread.call_on_main(lambda: self.progress is not None and not self.event.is_set() and self.progress(value),
                                     label="compute_pool progress")
        except Exception as exc:
            App.Console.PrintLog("[HD] compute pool: what a job said on its way was not taken: %s\n" % exc)

    def _set(self, value, folder=None):
        self.value, self.folder = value, folder
        self.event.set()
        self.taken.set()
        if self.callback is not None:
            try:
                from hybriddesign import main_thread
                main_thread.call_on_main(self.callback, value, label="compute_pool callback")
            except Exception as exc:
                App.Console.PrintLog("[HD] compute pool: a callback failed: %s\n" % exc)


class _Worker(object):
    def __init__(self, pool, number, extra=False):
        self.pool = pool
        self.number = number
        self.extra = extra
        self.sound = False
        self.root = Path(tempfile.mkdtemp(prefix="hd-compute-%d-" % number))
        self.process = None
        self.job = None
        self.last = time.monotonic()
        self.log = None

    def start(self):
        from hybriddesign.ops import runtime_identity
        runtime = runtime_identity.current()
        exe = Path(runtime["executable"]).parent / ("FreeCADCmd.exe" if os.name == "nt" else "FreeCADCmd")
        if not exe.is_file():
            raise RuntimeError("FreeCADCmd is not available for the compute pool")
        profile = self.root / "profile"
        profile.mkdir(exist_ok=True)
        repo = str(Path(__file__).resolve().parents[2])
        shim = self.root / "worker.py"
        shim.write_text("import sys\nsys.path.insert(0, %r)\nfrom hybriddesign.gui.compute_pool import worker_main\n"
                        "worker_main(%r)\n" % (repo, str(self.root)), encoding="utf-8")
        env = os.environ.copy()
        env["FREECAD_USER_HOME"] = str(profile)
        env["FREECAD_USER_DATA"] = str(profile)
        env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")
        env["HD_COMPUTE_PARENT_PID"] = str(os.getpid())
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
        contain(self.process)
        self.started = time.monotonic()
        self.last = time.monotonic()

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def ready(self):
        return (self.root / "ready.json").exists()

    def give(self, token, future):
        exchange.write_json(self.root / ("command-%s.json" % token), {"token": token})
        self.job = (token, future, time.monotonic())
        future.taken.set()

    def took(self, token):
        return not (self.root / ("command-%s.json" % token)).exists()

    def last_words(self):
        try:
            said = (self.root / "worker.log").read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            said = []
        last = [line.strip() for line in said if line.strip()][-1:]
        return ": ".join(["FreeCADCmd ended with code %s" % self.process.poll()] + last)

    def close(self):
        if self.alive() and self.job is None and self.ready():
            try:
                (self.root / "stop").write_text("stop")
                self.process.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if self.alive():
            try:
                self.process.kill()
                self.process.wait(timeout=5.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.process = None
        if self.log is not None:
            self.log.close()
            self.log = None
        shutil.rmtree(self.root, ignore_errors=True)


class Pool(object):
    def __init__(self):
        self.queue = []
        self.workers = []
        self.cv = threading.Condition()
        self.stopped = False
        self.wanted = 0
        self.starts = 0
        self.inbox = Path(tempfile.mkdtemp(prefix="hd-compute-jobs-"))
        self.thread = threading.Thread(target=self._run, name="hd-compute-pool", daemon=True)
        self.thread.start()

    def submit(self, kind, shapes, request=None, callback=None, limit=None, urgent=False, progress=None):
        token = uuid.uuid4().hex
        folder = self.inbox / token
        folder.mkdir()
        names = []
        for name, shape in shapes.items():
            shape.exportBrep(str(folder / (name + ".brep")))
            names.append(name)
        body = dict(request or {})
        body.update(kind=kind, names=names)
        (folder / "input.json").write_text(json.dumps(body), encoding="utf-8")
        future = Future(callback, limit, urgent, self.starts, progress)
        self._enqueue((token, folder, future), front=urgent)
        return future

    def _enqueue(self, row, front):
        with self.cv:
            self.queue.insert(sum(1 for r in self.queue if r[2].urgent) if front else len(self.queue), row)
            self.cv.notify()

    def withdraw(self, future):
        with self.cv:
            for row in self.queue:
                if row[2] is future:
                    self.queue.remove(row)
                    shutil.rmtree(row[1], ignore_errors=True)
                    return True
        return False

    def cancel(self, future):
        future.callback = future.progress = None
        if not self.withdraw(future):
            future.limit = 0

    def warm(self):
        with self.cv:
            self.wanted = 1
            self.cv.notify()

    def _run(self):
        while not self.stopped:
            with self.cv:
                self.cv.wait(0.03)
            try:
                self._step()
            except Exception as exc:
                App.Console.PrintLog("[HD] compute pool: %s\n" % exc)
                time.sleep(0.5)

    def _step(self):
        now = time.monotonic()

        for w in list(self.workers):
            alive = w.alive()
            if w.job is not None:
                token, future, started = w.job
                took, out = w.took(token), w.root / token / "output.json"
                if took and not w.sound:
                    w.sound = True
                    self._afresh()
                if took and future.progress is not None:
                    for said in sorted((w.root / token).glob("said-*.json")):
                        future._say(exchange.read_json(said))
                        exchange.remove(said)
                if out.exists():
                    try:
                        value = exchange.read_json(out)
                    except Exception as exc:
                        value = {"ok": False, "error": "the answer could not be read: %s" % exc}
                    w.job = None
                    w.last = now
                    future._set(value, w.root / token)
                    shutil.rmtree(w.root / token, ignore_errors=True)
                elif not alive and not took:
                    folder, why = self.inbox / token, w.last_words()
                    try:
                        shutil.move(str(w.root / token), str(folder))
                        future.taken.clear()
                        self._enqueue((token, folder, future), front=True)
                    except OSError as exc:
                        future._set({"ok": False, "error": "%s, and the job's files were not there: %s" % (why, exc)})
                    self._lost(w, why)
                elif not alive:
                    why = w.last_words()
                    self._remove(w)
                    future._set({"ok": False, "died": True, "error": "the geometry worker ended over the job: %s" % why})
                elif future.limit is not None and now - started > future.limit:
                    self._remove(w)
                    future._set({"ok": False, "late": True, "error": "no answer in %g s" % future.limit})
                    self.wanted = 1
            elif not w.ready():
                if not alive:
                    self._lost(w, w.last_words())
                elif now - w.started > START_S:
                    self._lost(w, "FreeCADCmd was not ready in %g s" % START_S)
            elif not alive:
                App.Console.PrintLog("[HD] compute pool: an idle worker had ended: %s\n" % w.last_words())
                self._remove(w)
            elif now - w.last > (SPARE_S if w.extra else IDLE_S) and not self.queue:
                self._remove(w)

        with self.cv:
            ahead, self.wanted = self.wanted, 0
            free = [w for w in self.workers if w.job is None and w.ready()]
            if not self.queue and (free or not ahead):
                return
            most = workers_wanted()
            starting = sum(1 for w in self.workers if w.job is None and not w.ready()
                           and not (now - w.started > SLOW_S and self.queue and self.queue[0][2].urgent))
            others = sum(1 for w in self.workers if w.job is not None and not w.job[1].urgent)
            while self.queue and free and (self.queue[0][2].urgent or others < most):
                others += not self.queue[0][2].urgent
                self._give(free.pop(0))
            if not starting:
                self._tell_the_hopeless()
            asking = [row[2] for row in self.queue if len(row[2].failed) < STARTS or now > row[2].again]
            urgent = sum(1 for future in asking if future.urgent)

            needed = max(min(len(asking), most - len(self.workers) + starting), urgent, 1 if ahead and not free else 0)
            for _k in range(needed - starting):
                if not self._start(len(self.workers) >= most):
                    break

    def _give(self, w):
        token, folder, future = self.queue.pop(0)
        try:
            shutil.move(str(folder), str(w.root / token))
            w.give(token, future)
        except Exception as exc:
            future._set({"ok": False, "error": "the geometry worker was not given the job: %s" % exc})

    def _start(self, extra):
        self.starts += 1
        number, w = self.starts, None
        try:
            w = _Worker(self, number, extra)
            w.start()
        except Exception as exc:
            if w is not None:
                w.close()
            self._no_worker(number, str(exc))
            return False
        self.workers.append(w)
        return True

    def _remove(self, w):
        self.workers.remove(w)
        w.close()
        if w.sound:
            self._afresh()

    def _lost(self, w, why):
        self._remove(w)
        self._no_worker(w.number, why)

    def _no_worker(self, number, why):
        App.Console.PrintLog("[HD] compute pool: no worker: %s\n" % why)
        with self.cv:
            for _token, _folder, future in self.queue:
                if number > future.since:
                    future.failed.append(why)
                    future.since, future.again = self.starts, time.monotonic() + AGAIN_S

    def _afresh(self):
        with self.cv:
            for _token, _folder, future in self.queue:
                future.failed, future.since = [], self.starts

    def _tell_the_hopeless(self):
        for row in [r for r in self.queue if len(r[2].failed) >= STARTS and (r[2].urgent or not self.workers)]:
            _token, folder, future = row
            self.queue.remove(row)
            shutil.rmtree(folder, ignore_errors=True)
            future._set({"ok": False, "error": "no geometry worker could be started: %s" % future.failed[-1]})

    def close(self):
        self.stopped = True
        self.thread.join(10.0)
        with self.cv:
            left, self.queue = [row[2] for row in self.queue], []
        left += [w.job[1] for w in self.workers if w.job is not None]
        for w in list(self.workers):
            self._remove(w)
        shutil.rmtree(self.inbox, ignore_errors=True)
        for future in left:
            future.callback = future.progress = None
            future._set({"ok": False, "error": "HybridCAD is closing"})


def pool():
    global _pool
    with _lock:
        if _pool is None:
            _pool = Pool()
            import atexit
            atexit.register(_pool.close)
        return _pool


def submit(kind, shapes, request=None, callback=None, limit=None, urgent=False, progress=None):
    return pool().submit(kind, shapes, request, callback, limit, urgent, progress)


def close():
    if _pool is not None:
        _pool.close()


@contextlib.contextmanager
def _waited(request):
    wanted = os.name == "nt" and request.get("waited")

    def become(kind):
        import ctypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), kind)
    if wanted:
        become(0x00000020)
    try:
        yield
    finally:
        if wanted:
            become(0x00004000)


def worker_main(directory):
    import traceback
    root = Path(directory)
    (root / "ready.json").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    parent = os.environ.get("HD_COMPUTE_PARENT_PID")
    looked = time.monotonic()
    from hybriddesign.ops import compute_jobs
    while not (root / "stop").exists():
        commands = list(root.glob("command-*.json"))
        if not commands:
            time.sleep(0.02)
            if parent and time.monotonic() - looked > 1.0:
                looked = time.monotonic()
                from hybriddesign.ops.section import _process_alive
                if not _process_alive(int(parent)):
                    break
            continue
        command = commands[0]
        token = exchange.read_json(command)["token"]
        exchange.remove(command)
        folder = root / token
        try:
            request = exchange.read_json(folder / "input.json")
            with _waited(request):
                result = compute_jobs.run(folder, request)
        except Exception:
            result = {"ok": False, "error": traceback.format_exc()[-3000:]}
        exchange.write_json(folder / "output.json", result)
    from hybriddesign.leave import end_process
    end_process()
