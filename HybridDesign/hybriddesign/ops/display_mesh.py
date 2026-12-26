# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a display mesh costs, how coarse stage 1 may be, and the worker that meshes stage 2."""
import collections


TRI_K = 6246.59
TRI_RATE = 106829
CHEAP_S = 0.05
MAX_COARSE_ANGLE = 60.0
MIN_COARSE_ANGLE = 1.0


LADDER = (10.0, 15.0, 20.0, 28.5, 40.0, 60.0)


def set_calibration(tri_k, tri_rate):
    global TRI_K, TRI_RATE
    TRI_K, TRI_RATE = float(tri_k), float(tri_rate)


def surface_cost(face):
    try:
        surface = face.Surface
    except Exception:
        return 1.0
    name = type(surface).__name__
    if name == "Plane":
        return 0.0
    if name in ("Cylinder", "Cone"):
        return 12.0
    if name in ("Sphere", "Toroid", "Torus"):
        return 48.0
    if name in ("BSplineSurface", "BezierSurface"):
        try:
            poles = int(surface.NbUPoles) * int(surface.NbVPoles)
        except Exception:
            poles = 64
        return float(max(poles, 16))
    if name in ("SurfaceOfRevolution", "SurfaceOfExtrusion", "OffsetSurface",
                "RectangularTrimmedSurface"):
        return 96.0
    return 24.0


_COSTS = collections.OrderedDict()
COST_CACHE_SIZE = 64
COST_CACHE_MIN_FACES = 64
COST_CACHE_FACES = 8000


def shape_cost(shape, face_limit=4000):
    if shape is None:
        return 0.0
    key = None
    if face_limit == 4000:
        try:
            key = shape.hashCode()
            hit = _COSTS.get(key)
            if hit is not None and hit[0].isPartner(shape):
                _COSTS.move_to_end(key)
                return hit[1]
        except Exception:
            key = None
    cost = _walk_cost(shape, face_limit)
    if key is not None and cost is not None:
        faces, total = cost
        if faces >= COST_CACHE_MIN_FACES:
            _COSTS[key] = (shape, total, faces)
            _COSTS.move_to_end(key)
            kept = sum(entry[2] for entry in _COSTS.values())
            while len(_COSTS) > 1 and (len(_COSTS) > COST_CACHE_SIZE or kept > COST_CACHE_FACES):
                kept -= _COSTS.popitem(last=False)[1][2]
    return cost[1] if cost is not None else 0.0


def _walk_cost(shape, face_limit):
    try:
        faces = shape.Faces
    except Exception:
        return None
    if not faces:
        return 0, 0.0
    total = 0.0
    for i, face in enumerate(faces):
        if i >= face_limit:
            total += surface_cost(faces[0]) * (len(faces) - face_limit)
            break
        total += surface_cost(face)
    return len(faces), total


def predicted_triangles(cost, angle_deg):
    angle = max(MIN_COARSE_ANGLE, float(angle_deg))
    return TRI_K * float(cost) / (angle * angle)


def predicted_seconds(cost, angle_deg):
    return predicted_triangles(cost, angle_deg) / max(TRI_RATE, 1.0)


def coarse_angle(cost, exact_angle, budget_s, triangle_budget=None):
    exact_angle = float(exact_angle)
    if cost <= 0.0:
        return None
    budget_s = max(float(budget_s), CHEAP_S)
    fits = predicted_seconds(cost, exact_angle) <= budget_s and (
        triangle_budget is None or predicted_triangles(cost, exact_angle) <= triangle_budget)
    if fits:
        return None
    for angle in LADDER:
        if angle <= exact_angle:
            continue
        if angle > MAX_COARSE_ANGLE:
            break
        if predicted_seconds(cost, angle) <= budget_s and (
                triangle_budget is None or predicted_triangles(cost, angle) <= triangle_budget):
            return angle
    if exact_angle >= MAX_COARSE_ANGLE:
        return None
    return MAX_COARSE_ANGLE


HEAVIEST_FACE = 96.0
NET_POINT_BYTES = 40.0


def light_for_sure(shape, exact_angle, budget_s, triangle_budget=None):
    try:
        weight = HEAVIEST_FACE * shape.countElement("Face")
        if coarse_angle(weight, exact_angle, budget_s, triangle_budget) is not None:
            return False
        weight += shape.MemSize / NET_POINT_BYTES
    except Exception:
        return False
    return coarse_angle(weight, exact_angle, budget_s, triangle_budget) is None


MIN_QUALITY_COUNT = 3


def is_ladder_value(value):
    try:
        value = float(value)
    except Exception:
        return False
    return any(abs(value - step) < 1e-6 for step in LADDER)


def document_quality(values):
    if not values:
        return None
    counts = {}
    for value in values.values():
        key = round(float(value), 6)
        counts[key] = counts.get(key, 0) + 1
    quality, count = max(counts.items(), key=lambda item: (item[1], -item[0]))
    if count < MIN_QUALITY_COUNT or count * 2 <= len(values):
        return None
    return float(quality)


def repair_plan(values, cost_of, budget_s, triangle_budget=None):
    quality = document_quality(values)
    plan = {"quality": quality, "repair": [], "skipped": []}
    if quality is None:
        plan["skipped"] = [(name, value, "no document quality") for name, value in sorted(values.items())
                           if is_ladder_value(value)]
        return plan
    for name, value in sorted(values.items()):
        value = float(value)
        if abs(value - quality) < 1e-6:
            continue
        if not is_ladder_value(value):
            plan["skipped"].append((name, value, "not a stage-1 value"))
            continue
        if value < quality:
            plan["skipped"].append((name, value, "finer than the document's quality"))
            continue
        cost = cost_of(name)
        if cost is None:
            plan["skipped"].append((name, value, "no shape"))
            continue
        if cost <= 0.0 or coarse_angle(cost, quality, budget_s, triangle_budget) is None:
            plan["skipped"].append((name, value, "stage 1 would not lower it (cost %.0f)" % cost))
            continue
        plan["repair"].append((name, value, cost))
    return plan


def worker_main(root):
    import FreeCAD as App
    import FreeCADGui as Gui

    doc = App.newDocument("hd_mesh_worker")
    obj = doc.addObject("Part::Feature", "Part")
    _mesh_job(str(root), obj)
    from hybriddesign.leave import end_process
    end_process()


HANDOVER_WAIT_S = 120.0


def _keep(npz, marker):
    import os
    import shutil
    try:
        with open(marker, encoding="utf-8") as f:
            target = f.read().strip()
        if not target.endswith(".npz"):
            return
        os.makedirs(os.path.dirname(target), exist_ok=True)
        temporary = target + ".part"
        shutil.copyfile(npz, temporary)
        os.replace(temporary, target)
    except Exception:
        pass


def _mesh_job(root, obj, keep_going=None, on_part=None):
    import json
    import os
    import time

    import Part
    import numpy as np

    from hybriddesign.gui import mesh_nodes
    from hybriddesign.ops import closed_mesh

    root = str(root)
    persistent = keep_going is not None
    keep_going = keep_going or (lambda: True)

    with open(os.path.join(root, "started.json"), "w", encoding="utf-8") as f:
        json.dump({"pid": os.getpid(), "at": time.time()}, f)
    with open(os.path.join(root, "request.json"), encoding="utf-8") as f:
        request = json.load(f)
    parts = request["parts"]
    binary = request.get("format") == "binary"
    order = list(request.get("order") or sorted(parts))
    doc = obj.Document
    done = []
    log = open(os.path.join(root, "worker.jsonl"), "a", encoding="utf-8")

    def ready(name):
        return os.path.isfile(os.path.join(root, name + ".ready"))

    def busy(name):
        if on_part is not None:
            on_part(name)

    waited_since = time.monotonic()
    last_order = None
    stopped = False
    try:
        while keep_going() and not os.path.isfile(os.path.join(root, "cancel")) \
                and os.path.isfile(os.path.join(root, "request.json")):
            try:
                with open(os.path.join(root, "queue.json"), encoding="utf-8") as f:
                    wanted = json.load(f).get("order", [])

                order = [n for n in wanted if n in parts and n not in done]
            except Exception:
                order = [n for n in order if n not in done]
            if order != last_order:
                last_order = order
                waited_since = time.monotonic()
            available = [n for n in order if ready(n)]
            if not available:
                if order and not os.path.isfile(os.path.join(root, "exports.json")):
                    if persistent and time.monotonic() - waited_since > HANDOVER_WAIT_S:
                        break
                    time.sleep(0.05)
                    continue
                break
            name = available[0]
            busy(name)
            started = time.perf_counter()
            try:
                shape = Part.Shape()
                if binary:
                    shape.importBinary(os.path.join(root, name + ".bin"))
                else:
                    shape.importBrep(os.path.join(root, name + ".brep"))
                view = obj.ViewObject

                view.Visibility = False
                obj.Shape = shape
                doc.recompute()
                view.Deviation = float(parts[name]["deviation"])
                view.AngularDeflection = float(parts[name]["angular"])
                view.Visibility = True
                data = mesh_nodes.read_arrays(view)
                try:
                    data["c"] = np.array([closed_mesh.proved(shape, data)], dtype=np.int8)
                except Exception:
                    pass
                temporary = os.path.join(root, name + ".part")
                np.savez(temporary, **{k: v for k, v in data.items() if v is not None})
                _keep(temporary + ".npz", os.path.join(root, name + ".ready"))
                os.replace(temporary + ".npz", os.path.join(root, name + ".npz"))
                record = {"name": name, "s": round(time.perf_counter() - started, 3),
                          "tris": int(len(data["i"]) // 4) if data.get("i") is not None else 0}
            except Exception as exc:
                record = {"name": name, "s": round(time.perf_counter() - started, 3), "error": repr(exc)}
            done.append(name)
            waited_since = time.monotonic()
            log.write(json.dumps(record) + "\n")
            log.flush()
        stopped = not keep_going()
    finally:
        log.close()
    try:
        if os.path.isdir(root):
            verdict = {"parts": done}
            if stopped:
                verdict["error"] = "the display-mesh worker was stopped (its FreeCAD ended or the session closed it)"
            with open(os.path.join(root, "done.json"), "w", encoding="utf-8") as f:
                json.dump(verdict, f)
    finally:
        try:
            obj.Shape = Part.Shape()
        except Exception:
            pass
    return done


HOST_IDLE_S = 120.0
HOST_MAX_JOBS = 25
HOST_MAX_MB = 700.0
HOST_POLL_S = 0.05

_COUNTERS = None
_KERNEL32 = None


def _k32():
    global _KERNEL32
    if _KERNEL32 is None:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.GetCurrentProcess.argtypes = []
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.K32GetProcessMemoryInfo.restype = wintypes.BOOL
        k.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        _KERNEL32 = k
    return _KERNEL32


def _counters_type():
    global _COUNTERS
    if _COUNTERS is None:
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]

        _COUNTERS = Counters
    return _COUNTERS


def private_mb(pid=None):
    import os
    if os.name != "nt":
        return None
    try:
        import ctypes
        Counters = _counters_type()
        kernel32 = _k32()
        handle = kernel32.GetCurrentProcess() if pid is None else kernel32.OpenProcess(0x1000 | 0x0010, False, int(pid))
        if not handle:
            return None
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        ok = kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        if pid is not None:
            kernel32.CloseHandle(handle)
        return round(counters.PrivateUsage / 1048576.0, 1) if ok else None
    except Exception:
        return None


def _pid_alive(pid):
    import os
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel32 = _k32()
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def host_main(spool, parent_pid, limits=None):
    limits = limits or {}
    idle_s = float(limits.get("idle_s", HOST_IDLE_S))
    max_jobs = int(limits.get("max_jobs", HOST_MAX_JOBS))
    max_mb = float(limits.get("max_mb", HOST_MAX_MB))
    import glob
    import json
    import os
    import time
    import traceback

    import FreeCAD as App
    import FreeCADGui as Gui

    spool = str(spool)
    try:
        from PySide import QtCore
        app = QtCore.QCoreApplication.instance()
    except Exception:
        app = None

    def write(name, data):
        temporary = os.path.join(spool, name + ".writing")
        try:
            with open(temporary, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except OSError:
            return False
        for _attempt in range(50):
            try:
                os.replace(temporary, os.path.join(spool, name))
                return True
            except PermissionError:
                time.sleep(0.01)
            except OSError:
                break
        try:
            os.remove(temporary)
        except OSError:
            pass
        return False

    def note(text):
        try:
            with open(os.path.join(spool, "host.log"), "a", encoding="utf-8") as f:
                f.write(text.rstrip("\n") + "\n")
        except Exception:
            pass

    doc = App.newDocument("hd_mesh_host")
    obj = doc.addObject("Part::Feature", "Part")
    jobs = 0
    idle_since = time.monotonic()
    checked = 0.0
    why = "idle"
    write("host.json", {"pid": os.getpid(), "parent": int(parent_pid), "at": time.time()})

    def parent_and_stop():
        return _pid_alive(parent_pid) and not os.path.isfile(os.path.join(spool, "stop"))

    while True:
        now = time.monotonic()
        if now - checked >= 0.5:
            checked = now
            if not _pid_alive(parent_pid):
                why = "the parent FreeCAD is gone"
                break
            if os.path.isfile(os.path.join(spool, "stop")):
                why = "stopped by the session"
                break
            if app is not None:
                try:
                    app.processEvents()
                except Exception:
                    pass
        tickets = sorted(glob.glob(os.path.join(spool, "ticket-*.json")))
        if not tickets:
            mb = private_mb()
            if jobs >= max_jobs or (jobs and (mb or 0.0) > max_mb):
                why = "retired after %d jobs at %s MB" % (jobs, mb)
                break
            if now - idle_since > idle_s:
                why = "idle %.0f s" % (now - idle_since)
                break
            time.sleep(HOST_POLL_S)
            continue
        ticket = tickets[0]
        try:
            with open(ticket, encoding="utf-8") as f:
                job = json.load(f)["job"]
        except Exception:
            time.sleep(HOST_POLL_S)
            continue

        try:
            with open(os.path.join(job, "claimed"), "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
        except OSError:
            pass
        write("busy.json", {"job": job, "part": None, "since": time.time(), "pid": os.getpid()})
        try:
            os.remove(ticket)
        except OSError:
            write("busy.json", {"job": None, "part": None, "since": time.time(), "pid": os.getpid()})
            continue
        started = time.perf_counter()

        def on_part(name, job=job):
            write("busy.json", {"job": job, "part": name, "since": time.time(), "pid": os.getpid()})

        try:
            if os.path.isdir(job):
                _mesh_job(job, obj, keep_going=parent_and_stop, on_part=on_part)
        except Exception as exc:
            note("job %s failed:\n%s" % (job, traceback.format_exc()))
            try:
                if os.path.isdir(job):
                    with open(os.path.join(job, "done.json"), "w", encoding="utf-8") as f:
                        json.dump({"parts": [], "error": "the job failed in the worker (%r)" % exc}, f)
            except Exception:
                pass
        jobs += 1
        idle_since = time.monotonic()
        write("busy.json", {"job": None, "part": None, "since": time.time(), "pid": os.getpid()})
        write("alive.json", {"pid": os.getpid(), "jobs": jobs, "private_mb": private_mb(),
                             "last_job_s": round(time.perf_counter() - started, 3), "at": time.time()})
    write("retired.json", {"pid": os.getpid(), "jobs": jobs, "private_mb": private_mb(), "why": why,
                           "at": time.time()})
    note("retired: %s" % why)
    from hybriddesign.leave import end_process
    end_process()
