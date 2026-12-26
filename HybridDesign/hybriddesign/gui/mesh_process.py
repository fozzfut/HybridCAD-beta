# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The private process that meshes parts at their exact display quality, and the queue that feeds it."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import FreeCAD as App

from hybriddesign import exchange
from hybriddesign.ops import mesh_cache, runtime_identity


CONFIG = ('<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
    '<FCParameters>\n'
    '  <FCParamGroup Name="Root">\n'
    '    <FCParamGroup Name="BaseApp">\n'
    '      <FCParamGroup Name="Preferences">\n'
    '        <FCParamGroup Name="Mod">\n'
    '          <FCParamGroup Name="CAM">\n'
    '            <FCParamGroup Name="Migration">\n'
    '              <FCText Name="OfferedToMigrateCAMAssets">1-1,1.1,v1-1</FCText>\n'
    '            </FCParamGroup>\n'
    '          </FCParamGroup>\n'
    '          <FCParamGroup Name="Start">\n'
    '            <FCBool Name="ShowOnStartup" Value="0"/>\n'
    '            <FCBool Name="ShowExamples" Value="0"/>\n'
    '            <FCBool Name="Migration2024Complete" Value="1"/>\n'
    '          </FCParamGroup>\n'
    '        </FCParamGroup>\n'
    '        <FCParamGroup Name="General">\n'
    '          <FCBool Name="ShowSplasherMessages" Value="0"/>\n'
    '          <FCBool Name="ConfirmAll" Value="0"/>\n'
    '        </FCParamGroup>\n'
    '      </FCParamGroup>\n'
    '    </FCParamGroup>\n'
    '  </FCParamGroup>\n'
    '</FCParameters>\n')


LEGACY_CAM_VERSIONS = "1-1,1.1,v1-1"


def cam_offered_versions():
    known = LEGACY_CAM_VERSIONS.split(",")
    try:
        directories = getattr(App, "ApplicationDirectories", None)
        major = int(App.ConfigGet("BuildVersionMajor"))
        minor = int(App.ConfigGet("BuildVersionMinor"))
        current = str(directories.versionStringForPath(major, minor)) if directories is not None else ""
    except Exception:
        current = ""
    if current and current not in known:
        known.append(current)
    return ",".join(known)


def worker_config():
    return CONFIG.replace(">%s<" % LEGACY_CAM_VERSIONS, ">%s<" % cam_offered_versions(), 1)

POLL_MS = 60


HANDOVER_SLICE_MS = 8.0


START_TIMEOUT_S = 90.0
STALL_TIMEOUT_S = 600.0


SHAPE_SUFFIX = ".bin"
EXPORTS_DONE = "exports.json"
STARTED = "started.json"


STALE_AFTER_S = 24 * 3600.0


def sweep_stale(parent=None, now=None):
    parent = parent or scratch_parent() or tempfile.gettempdir()
    now = time.time() if now is None else now
    gone = 0
    try:
        names = os.listdir(parent)
    except OSError:
        return 0
    for name in names:
        if not (name.startswith("hd-display-mesh-") or name.startswith("hd-mesh-host-")):
            continue
        path = os.path.join(parent, name)
        try:
            if not os.path.isdir(path) or now - os.path.getmtime(path) < STALE_AFTER_S:
                continue
            pids = []
            for marker, field in (("host.json", "pid"), ("host.json", "parent"), ("started.json", "pid")):
                try:
                    pids.append(int(json.loads(open(os.path.join(path, marker), encoding="utf-8").read())[field]))
                except Exception:
                    pass
            try:
                pids.append(int(open(os.path.join(path, "claimed"), encoding="utf-8").read().strip()))
            except Exception:
                pass
            if any(process_alive(pid) for pid in pids):
                continue
            shutil.rmtree(path, ignore_errors=True)
            gone += 1
        except Exception:
            continue
    return gone


def scratch_parent():
    try:
        path = App.getTempPath()
        if path and os.path.isdir(path):
            return path
    except Exception:
        pass
    return None


class MeshJob(object):
    def __init__(self, parts, shapes, on_part=None, on_done=None, order=None, env=None, persistent=False,
                 poll_ms=None, driven=False, known=None):
        self.persistent = bool(persistent)
        self.poll_ms = int(poll_ms or POLL_MS)
        self.driven = bool(driven)

        self.known = dict(known or {})
        self.host = None
        self.hung = False
        self.ticket = None
        self.crashed_on = None
        self.parts = dict(parts)
        self.order = list(order or sorted(self.parts))
        self.on_part = on_part
        self.on_done = on_done
        self.ready = {}
        self.taken = set()
        self.process = None
        self.timer = None
        self.log = None
        self.started = 0.0
        self.finished = False
        self.killed = False
        self.error = ""
        self.env = dict(env or {})
        self.temporary = tempfile.TemporaryDirectory(prefix="hd-display-mesh-", dir=scratch_parent(),
                                                     ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        self.keys = {}
        self.announced = set()
        self.from_cache = set()
        self.pid = None
        self.saw_start = False
        self.spawned_at = 0.0
        self.progress_at = 0.0
        self.seen = -1

        self.shapes = dict(shapes)
        self.steps = [step for n in self.order if n in self.shapes
                      for step in ((("known", n),) if n in self.known else (("export", n), ("key", n)))]
        self.exported = set()
        self.handed_over = False
        self.autostart = False
        self.wanted = list(self.order)
        self._write(self.root / "request.json",
                    {"parts": dict(self.parts), "order": self.wanted, "format": "binary"})
        self._write(self.root / "queue.json", {"order": self.wanted})

    @staticmethod
    def _write(path, obj):
        exchange.write_json(path, obj, held=0.1)

    def export_step(self):
        while self.steps:
            what, name = self.steps.pop(0)
            if name not in self.parts:
                continue
            target = self.root / (name + SHAPE_SUFFIX)
            if what == "known":
                stored = mesh_cache.get(self.known[name])
                if stored:
                    self.keys[name] = self.known[name]
                    self.ready[name] = stored
                    self.from_cache.add(name)
                    self.wanted = [n for n in self.wanted if n != name]
                    self.prioritise([n for n in self.order if n != name])
                else:
                    self.steps[0:0] = [("export", name), ("key", name)]
                return True
            if what == "export":
                shape = self.shapes.pop(name, None)
                if shape is None:
                    continue
                try:
                    shape.exportBinary(str(target))
                    self.exported.add(name)
                except Exception as exc:
                    App.Console.PrintLog("[HD] progressive: %s was not handed over (%s)\n"
                                         % (name, exc))
                    self.drop([name])
                return True

            if name not in self.exported:
                continue
            stored = None
            try:
                self.keys[name] = mesh_cache.key(str(target), self.parts[name]["deviation"],
                                                 self.parts[name]["angular"])
                stored = mesh_cache.get(self.keys[name])
            except Exception:
                stored = None
            if stored:
                self.ready[name] = stored
                self.from_cache.add(name)
                self.wanted = [n for n in self.wanted if n != name]
                self.prioritise([n for n in self.order if n != name])
            else:
                target = mesh_cache.path_for(self.keys[name]) if mesh_cache.enabled() else ""
                try:
                    (self.root / (name + ".ready")).write_text(target or "1", encoding="utf-8")
                except OSError as exc:
                    App.Console.PrintLog("[HD] progressive: %s was not handed over (%s)\n" % (name, exc))
                    self.drop([name])
                    return True
                if self.autostart:
                    self.spawn()
            return True
        if not (self.root / EXPORTS_DONE).is_file():
            self.wanted = [n for n in self.wanted if n in self.exported]
            try:
                self._write(self.root / EXPORTS_DONE, {"exported": sorted(self.exported)})
            except OSError as exc:
                App.Console.PrintLog("[HD] progressive: %s was not written (%s)\n"
                                     % (EXPORTS_DONE, exc))
        return False

    def handing_over(self):
        return not self.handed_over

    @staticmethod
    def _write_worker_config(path):
        path.write_text(worker_config(), encoding="utf-8")

    def start(self):
        self.autostart = True
        self.started = time.monotonic()
        self.progress_at = self.started
        if not self.driven:
            self._start_timer()
        return self

    def spawn(self):
        if self.process is not None or self.finished or self.error:
            return self.process is not None
        if self.persistent:
            host = host_service()
            ticket = host.submit(self.root, self.env)
            if ticket is None:
                self.error = host.error or "the persistent display-mesh worker did not start"
                self._finish()
                return False
            self.host = host
            self.ticket = ticket
            self.process = host.process
            self.pid = host.pid
            self.spawned_at = self.progress_at = time.monotonic()
            return True
        try:
            self.process, self.log = _launch(
                self.root, "from hybriddesign.ops.display_mesh import worker_main\nworker_main(%r)\n"
                % str(self.root), self.env, "worker.log", self._write_worker_config)
        except Exception as exc:
            self.error = str(exc)
            self._finish()
            return False
        self.pid = self.process.pid
        self.spawned_at = self.progress_at = time.monotonic()
        return True

    def _start_timer(self):
        try:
            from PySide import QtCore
            self.timer = QtCore.QTimer()
            self.timer.setInterval(self.poll_ms)
            self.timer.timeout.connect(self.poll)
            self.timer.start()
        except Exception:
            self.timer = None

    def elapsed(self):
        return time.monotonic() - self.started if self.started else 0.0

    def prioritise(self, order):
        self.order = [n for n in order if n in self.parts]
        if not self.finished:
            try:
                self._write(self.root / "queue.json", {"order": self.order})
            except OSError as exc:
                App.Console.PrintLog("[HD] progressive: the queue was not rewritten (%s)\n" % exc)
        return self.order

    def drop(self, names):
        names = set(names)
        for name in names:
            self.parts.pop(name, None)
            self.ready.pop(name, None)
        self.wanted = [n for n in self.wanted if n not in names]
        return self.prioritise([n for n in self.order if n not in names])

    def collect(self):
        try:
            present = set(os.listdir(self.root))
        except OSError:
            present = set()
        for name in list(self.parts):
            if name in self.taken or name in self.ready:
                continue
            if name + ".npz" not in present:
                continue
            path = self.root / (name + ".npz")
            self.ready[name] = str(path)
            if name in self.keys and not os.path.isfile(mesh_cache.path_for(self.keys[name])):
                mesh_cache.put(self.keys[name], str(path))
        fresh = [n for n in self.ready if n not in self.announced]
        self.announced.update(fresh)
        return fresh

    def take(self, name):
        path = self.ready.pop(name, None)
        if path is not None:
            self.taken.add(name)
        return path

    def records(self):
        out = []
        try:
            for line in (self.root / "worker.jsonl").read_text(encoding="utf-8").splitlines():
                if line.strip():
                    out.append(json.loads(line))
        except Exception:
            pass
        return out

    def poll(self, budget_ms=None):
        if self.finished:
            return True
        slice_ms = HANDOVER_SLICE_MS if budget_ms is None else min(HANDOVER_SLICE_MS, budget_ms)
        if not self.handed_over and slice_ms > 0.0:
            started = time.perf_counter()
            while True:
                step = time.perf_counter()
                more = self.export_step()
                if self.finished:
                    return True
                if not more:
                    self.handed_over = True
                    break
                now = time.perf_counter()

                if (now - started) * 1000.0 + (now - step) * 1000.0 >= slice_ms:
                    break
        self._announce(self.collect())
        done = (self.root / "done.json").is_file() or (self.handed_over and not self.wanted)
        if self.persistent and self.host is not None:
            dead = not done and not self.host.serving(self.root, self.ticket)
            self.process = self.host.process
            if dead:
                self.error = self.host.end_text(self.root)
                end = self.host.last_end or {}
                if end.get("job") == str(self.root):
                    self.crashed_on = end.get("part")
        else:
            dead = self.process is not None and self.process.poll() is not None
        if not done and not dead and self._gave_up():
            self.killed = True
            self.hung = True
            self._finish()
            return True
        if done or dead:
            if done and not self.error:
                try:
                    said = json.loads((self.root / "done.json").read_text(encoding="utf-8")).get("error")
                except Exception:
                    said = None
                if said:
                    self.error = str(said)
            self._announce(self.collect())
            self._finish()
            return True
        return False

    def _announce(self, names):
        for name in names:
            if self.on_part is not None:
                try:
                    self.on_part(name)
                except Exception as exc:
                    App.Console.PrintLog("[HD] progressive: a refined part was not used (%s)\n" % exc)

    def _gave_up(self):
        now = time.monotonic()
        if not self.saw_start and (self.root / STARTED).is_file():
            self.saw_start = True
            self.progress_at = now
        seen = len(self.ready) + len(self.taken)
        if seen != self.seen:
            self.seen = seen
            self.progress_at = now
        if self.process is None:
            return False
        if not self.saw_start and self.persistent and self.host is not None \
                and self.host.busy_elsewhere(self.root):
            self.spawned_at = now
            return False
        if not self.saw_start:
            if now - self.spawned_at <= START_TIMEOUT_S:
                return False
            self.error = "the display-mesh worker did not start within %.0f s" % START_TIMEOUT_S
            return True
        if now - self.progress_at <= STALL_TIMEOUT_S:
            return False
        self.error = ("the display-mesh worker showed no sign of life for %.0f s"
                      % STALL_TIMEOUT_S)
        return True

    def cancel(self, reason=""):
        if not self.finished:
            self.killed = True
            self.error = reason or self.error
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
        if self.persistent:
            if self.host is not None and self.hung:
                self.host.kill("stuck on a job: %s" % self.error)
                end = self.host.last_end or {}
                if end.get("job") == str(self.root):
                    self.crashed_on = end.get("part")
            elif not (self.root / "done.json").is_file():
                Host.withdraw(self.ticket)
                try:
                    (self.root / "cancel").write_text("1", encoding="utf-8")
                except OSError:
                    pass
        elif self.process is not None and self.process.poll() is None:
            try:
                self.process.kill()
                self.process.wait(timeout=1.0)
            except Exception:
                pass
        self.process = None
        if self.log is not None:
            try:
                self.log.close()
            except Exception:
                pass
            self.log = None
        try:
            mesh_cache.trim()
        except Exception:
            pass
        result = {"refined": sorted(self.taken), "from_cache": sorted(self.from_cache),
                  "pending": sorted(set(self.parts) - self.taken), "pid": self.pid,
                  "killed": self.killed, "error": self.error, "crashed_on": self.crashed_on,
                  "hung": self.hung,
                  "elapsed_s": round(self.elapsed(), 3), "records": self.records()}
        if self.on_done is not None:
            try:
                self.on_done(result)
            except Exception as exc:
                App.Console.PrintLog("[HD] progressive: the refinement was not closed off (%s)\n" % exc)
        return result

    def releasable(self):
        if not self.persistent or self.host is None or (self.root / "done.json").is_file():
            return True
        if self.ticket is not None and Path(self.ticket).is_file() and not Host.withdraw(self.ticket):
            return False
        return not self.host.on(self.root)

    def cleanup(self):
        if not self.releasable():
            return False
        try:
            self.temporary.cleanup()
        except OSError:
            shutil.rmtree(self.root, ignore_errors=True)
        return True


def _launch(root, script, env, log_name, write_config, append=False):
    executable = Path(App.getHomePath()) / "bin" / ("FreeCAD.exe" if os.name == "nt" else "FreeCAD")
    if not executable.is_file():
        raise RuntimeError("FreeCAD is not available for background display meshing")
    root = Path(root)
    repository = str(Path(__file__).resolve().parents[2])
    shim = root / (Path(log_name).stem + ".py")
    shim.write_text("import sys\nsys.path.insert(0, %r)\n%s" % (repository, script), encoding="utf-8")
    profile = root / "profile"
    (profile / "Mod").mkdir(parents=True, exist_ok=True)
    write_config(root / "user.cfg")
    environment = os.environ.copy()
    environment.update(env or {})
    environment["FREECAD_USER_HOME"] = str(profile)
    environment["FREECAD_USER_DATA"] = str(profile)
    environment["FREECAD_USER_TEMP"] = str(root / "temp")
    environment["QT_QPA_PLATFORM"] = "offscreen"
    (root / "temp").mkdir(exist_ok=True)
    log = (root / log_name).open("a" if append else "w", encoding="utf-8")
    kwargs = {}
    if os.name == "nt":
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        kwargs.update(startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        process = subprocess.Popen(
            runtime_identity.own_config_args(executable, shim, bare=True),
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            cwd=str(root), env=environment, **kwargs)
    except Exception:
        log.close()
        raise
    return process, log


from hybriddesign.ops.display_mesh import HOST_IDLE_S, HOST_MAX_JOBS, HOST_MAX_MB

MAX_FAILURES = 5
FAILURE_WINDOW_S = 600.0


_JOB_K32 = []


def _job_kernel32():
    if not _JOB_K32:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32")
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        k.SetInformationJobObject.restype = wintypes.BOOL
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.restype = wintypes.BOOL
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        _JOB_K32.append(k)
    return _JOB_K32[0]


def _kill_on_close_job():
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel32 = _job_kernel32()
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            return None
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000
        if not kernel32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            kernel32.CloseHandle(handle)
            return None
        return handle
    except Exception:
        return None


def _put_in_job(job, process):
    if job is None or process is None:
        return False
    try:
        return bool(_job_kernel32().AssignProcessToJobObject(job, int(process._handle)))
    except Exception:
        return False


def _close_handle(handle):
    if handle is None:
        return
    try:
        _job_kernel32().CloseHandle(handle)
    except Exception:
        pass


class Host(object):
    def __init__(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="hd-mesh-host-", dir=scratch_parent(),
                                                     ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        self.process = None
        self.log = None
        self.pid = None
        self.serial = 0
        self.starts = 0
        self.crashes = 0
        self.kills = 0
        self.failures = []
        self.last_end = {}
        self.lingering = None
        self.contained = False
        self.job_object = None
        self.error = ""
        self.closed = False
        try:
            from PySide import QtCore
            app = QtCore.QCoreApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self.close)
        except Exception:
            pass
        import atexit
        atexit.register(self.close)

    def alive(self):
        return self.process is not None and self.process.poll() is None

    def _read(self, name):
        try:
            return json.loads((self.root / name).read_text(encoding="utf-8"))
        except Exception:
            return None

    def busy(self):
        record = self._read("busy.json")
        if not record or self.process is None or record.get("pid") != self.pid:
            return None
        return record

    def _ended(self, how, why):
        busy = self.busy() or {}
        self.failures.append(time.monotonic())
        self.last_end = {"pid": self.pid, "how": how, "why": why, "job": busy.get("job"),
                         "part": busy.get("part")}
        App.Console.PrintLog("[HD] mesh worker %s %s: %s (job %s, part %s)\n"
                             % (self.pid, how, why, busy.get("job"), busy.get("part")))

    def _reap(self):
        if self.process is not None and self.process.poll() is not None:
            if not (self.root / "retired.json").is_file():
                self.crashes += 1
                self._ended("crashed", "ended without retiring (exit code %s)" % self.process.returncode)
            self.process = None
        if self.process is None and self.log is not None:
            try:
                self.log.close()
            except Exception:
                pass
            self.log = None

    def check(self):
        busy = self.busy()
        if busy and busy.get("part") is not None and self.alive() \
                and not (Path(str(busy.get("job"))) / "done.json").is_file() \
                and time.time() - float(busy.get("since") or time.time()) > STALL_TIMEOUT_S:
            self.kill("no sign of life for %.0f s in part %s" % (STALL_TIMEOUT_S, busy.get("part")))

    def ensure(self, env=None):
        if not getattr(self, "swept", False):
            self.swept = True
            try:
                gone = sweep_stale()
                if gone:
                    App.Console.PrintLog("[HD] mesh worker: %d leftover job folder(s) of ended sessions removed\n" % gone)
            except Exception:
                pass
        if self.closed:
            return False
        if self.alive():
            return True
        self._reap()
        if self.lingering is not None:
            if self.lingering.poll() is None:
                try:
                    self.lingering.kill()
                except Exception:
                    pass
                self.error = "the last display-mesh worker has not exited yet"
                return False
            self.lingering = None
        now = time.monotonic()
        self.failures = [t for t in self.failures if now - t < FAILURE_WINDOW_S]
        if len(self.failures) >= MAX_FAILURES:
            self.error = ("the display-mesh worker ended abnormally %d times in %.0f s; it is not started "
                          "again until %.0f s have passed" % (len(self.failures), FAILURE_WINDOW_S,
                                                              FAILURE_WINDOW_S - (now - self.failures[0])))
            return False
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        for stale in ("stop", "retired.json", "alive.json", "host.json", "busy.json"):
            try:
                (self.root / stale).unlink()
            except OSError:
                pass
        try:
            self.process, self.log = _launch(
                self.root, "from hybriddesign.ops.display_mesh import host_main\nhost_main(%r, %d, %r)\n"
                % (str(self.root), os.getpid(), {"idle_s": HOST_IDLE_S, "max_jobs": HOST_MAX_JOBS,
                                                 "max_mb": HOST_MAX_MB}),
                env, "host.log", MeshJob._write_worker_config, append=True)
        except Exception as exc:
            self.error = str(exc)
            self.process = None
            return False
        if self.job_object is None:
            self.job_object = _kill_on_close_job()
        self.contained = _put_in_job(self.job_object, self.process)
        self.pid = self.process.pid
        self.starts += 1
        self.error = ""
        App.Console.PrintLog("[HD] mesh worker started (pid %s, start %d%s)\n"
                             % (self.pid, self.starts, ", kill-on-close" if self.contained else ""))
        return True

    def submit(self, job_root, env=None):
        if not self.ensure(env):
            return None
        self.serial += 1
        ticket = self.root / ("ticket-%06d.json" % self.serial)
        MeshJob._write(ticket, {"job": str(job_root)})
        return ticket

    @staticmethod
    def withdraw(ticket):
        if ticket is None:
            return True
        try:
            Path(ticket).unlink()
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return False

    def on(self, job_root):
        if not self.alive():
            return False
        job_root = Path(job_root)
        if (job_root / "claimed").is_file() and not (job_root / "done.json").is_file():
            return True
        busy = self.busy()
        return bool(busy) and busy.get("job") == str(job_root)

    def busy_elsewhere(self, job_root):
        busy = self.busy() if self.alive() else None
        return bool(busy) and busy.get("job") not in (None, str(job_root))

    def serving(self, job_root, ticket=None):
        self.check()
        if self.alive():
            return True
        job_root = Path(job_root)
        if (job_root / "done.json").is_file():
            return True
        self._reap()
        if ticket is not None and Path(ticket).is_file():
            return self.ensure()
        if ticket is None and not (job_root / "started.json").is_file():
            return self.ensure()
        return False

    def end_text(self, job_root):
        end = self.last_end or {}
        if end.get("job") == str(job_root) and end.get("part"):
            return "the display-mesh worker %s in part %s (%s)" % (end.get("how"), end.get("part"), end.get("why"))
        return "the display-mesh worker ended during this job (%s)" % (end.get("why") or "no reason known")

    def kill(self, why=""):
        if self.process is not None and self.process.poll() is None:
            self.kills += 1
            self._ended("killed", why)
            try:
                self.process.kill()
            except Exception:
                pass
            try:
                self.process.wait(timeout=2.0)
            except Exception:
                self.lingering = self.process
        self.process = None
        self._reap()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.alive():
            try:
                (self.root / "stop").write_text("1", encoding="utf-8")
                self.process.wait(timeout=1.5)
            except Exception:
                pass
            if self.alive():
                try:
                    self.process.kill()
                    self.process.wait(timeout=2.0)
                except Exception:
                    pass
        for process in (self.process, self.lingering):
            if process is not None and process.poll() is None:
                try:
                    process.kill()
                except Exception:
                    pass
        if self.process is not None and self.process.poll() is not None:
            self.process = None
        if self.log is not None:
            try:
                self.log.close()
            except Exception:
                pass
            self.log = None
        _close_handle(self.job_object)
        self.job_object = None
        try:
            self.temporary.cleanup()
        except Exception:
            shutil.rmtree(self.root, ignore_errors=True)

    def report(self):
        now = time.monotonic()
        out = {"pid": self.pid, "alive": self.alive(), "starts": self.starts, "crashes": self.crashes,
               "kills": self.kills, "error": self.error, "contained": self.contained,
               "recent_failures": len([t for t in self.failures if now - t < FAILURE_WINDOW_S]),
               "last_end": dict(self.last_end)}
        for name in ("alive.json", "retired.json", "busy.json"):
            record = self._read(name)
            if record is not None:
                out[name[:-5]] = record
        return out


_host = None


def host_service():
    global _host
    if _host is None or _host.closed:
        _host = Host()
    return _host


def process_alive(pid):
    if not pid:
        return None
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION, STILL_ACTIVE = 0x1000, 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return None
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def build(parts, shapes, on_part=None, on_done=None, order=None, env=None, persistent=False, poll_ms=None,
          driven=False, known=None):
    return MeshJob(parts, shapes, on_part, on_done, order, env, persistent, poll_ms, driven, known).start()
