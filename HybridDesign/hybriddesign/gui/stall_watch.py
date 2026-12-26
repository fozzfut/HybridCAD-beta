# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Stalls of the GUI thread: when the window stopped answering, for how long, and what was running."""
import collections
import datetime
import faulthandler
import json
import os
import re
import sys
import threading
import time

import FreeCAD as App

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
TICK_MS = 50
STALL_MS = 200.0
LOG_MS = 1000.0
SAMPLE_MS = 100
SUSPEND_S = 300.0
MAX_SAMPLES = 8
PAUSE = 20.0

NATIVE_MS = 1500.0
NATIVE_MAX_S = 300.0

_state = {"timer": None, "last": None, "gui_tid": None, "watcher": None, "stop": False, "observer": None,
          "samples": [], "stalls": 0, "native_on": False, "native_tid": None, "python": None, "native": None}
_open = {}
_done = collections.deque(maxlen=400)
_ids = [0]
RECENT = collections.deque(maxlen=200)


def enabled():
    return App.ParamGet(PREF).GetBool("StallWatch", True)


def folder():
    return os.path.join(App.getUserAppDataDir(), "stalls")


def begin(label):
    _ids[0] += 1
    _open[_ids[0]] = (label, time.perf_counter())
    return _ids[0]


def end(key, label=None):
    item = _open.pop(key, None)
    if item is not None:
        _done.append((label or item[0], item[1], time.perf_counter()))


class doing(object):
    def __init__(self, label):
        self.label = label
        self.key = None

    def __enter__(self):
        self.key = begin(self.label)
        return self

    def __exit__(self, *exc):
        end(self.key)
        return False


def spent(label, ms):
    t1 = time.perf_counter()
    _done.append((label, t1 - ms / 1000.0, t1))


def _overlapping(t0, t1):
    out = {}
    for label, a, b in list(_done):
        if b >= t0 and a <= t1:
            out[label] = max(out.get(label, 0.0), (min(b, t1) - max(a, t0)) * 1000.0)
    for label, a in list(_open.values()):
        if a <= t1:
            out[label] = max(out.get(label, 0.0), (t1 - max(a, t0)) * 1000.0)
    return sorted(([k, round(v)] for k, v in out.items()), key=lambda x: -x[1])


def _tick():
    now = time.perf_counter()
    last = _state["last"]
    _state["last"] = now
    if last is None:
        return
    obs = _state["observer"]
    if obs is not None and obs.keys:
        try:
            obs.settle_opens()
        except Exception:
            pass
    gap_ms = (now - last) * 1000.0 - TICK_MS
    if gap_ms < STALL_MS or gap_ms > SUSPEND_S * 1000.0:
        _state["samples"] = []
        return
    samples, _state["samples"] = _state["samples"], []
    native = _native_stop()
    _record(last, now, gap_ms, samples, native)


def _record(t0, t1, ms, samples, native=None):
    try:
        docs = [d.Label for d in App.listDocuments().values() if not getattr(d, "Temporary", False)]
    except Exception:
        docs = []
    stall = {"at": datetime.datetime.now().isoformat(timespec="seconds"), "ms": round(ms),
             "activities": _overlapping(t0, t1), "samples": samples, "documents": docs[:12]}
    if native:
        stall["native"] = native
    RECENT.append(stall)
    _state["stalls"] += 1
    try:
        os.makedirs(folder(), exist_ok=True)
        path = os.path.join(folder(), "stalls-%s.jsonl" % datetime.date.today().isoformat())
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(stall, ensure_ascii=False) + "\n")
    except OSError as exc:
        App.Console.PrintLog("[HD] stall not written: %s\n" % exc)
    if ms >= LOG_MS:
        what = ", ".join("%s %d ms" % (a, b) for a, b in stall["activities"][:4]) or "nothing HD named"
        App.Console.PrintLog("[HD] stall: %d ms - %s%s\n" % (ms, what, "; native stacks " + native if native else ""))


_FRAME_LINE = re.compile(r'^  File "(.*)", line (\d+) in (.*)$')


def _gui_frames(fd):
    os.lseek(fd, 0, 0)
    os.ftruncate(fd, 0)
    faulthandler.dump_traceback(fd, all_threads=True)
    os.lseek(fd, 0, 0)
    chunks = []
    while True:
        chunk = os.read(fd, 1 << 16)
        if not chunk:
            break
        chunks.append(chunk)
    text = b"".join(chunks).decode("ascii", "replace")
    frames, inside = None, False
    for line in text.splitlines():
        if line.startswith(("Thread 0x", "Current thread 0x")):
            ident = line.split("0x", 1)[1].split(None, 1)[0]
            inside = int(ident, 16) == _state["gui_tid"]
            if inside:
                frames = []
            continue
        if inside:
            m = _FRAME_LINE.match(line)
            if m:
                frames.append((m.group(1), int(m.group(2)), m.group(3)))
    return frames


def _stack(frames):
    lines = []
    outer = None
    for path, line, func in frames:
        where = "%s:%d %s" % (os.path.basename(path.replace("\\", "/")), line, func)
        if "hybriddesign" in path.replace("\\", "/") and len(lines) < 6:
            lines.append(where)
        outer = where
    if not lines and frames:
        path, line, func = frames[0]
        lines.append("%s:%d %s" % (os.path.basename(path.replace("\\", "/")), line, func))
    if outer and outer not in lines:
        lines.append("... " + outer)
    return " < ".join(lines)


def _native_start(late):
    if _state["native"] is not None or not _state["python"] or not _state["native_tid"]:
        return
    import subprocess
    try:
        os.makedirs(folder(), exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        out = os.path.join(folder(), "native-%s.json" % stamp)
        stop = out + ".stop"
        script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "native_stall.py")
        proc = subprocess.Popen([_state["python"], "-I", script, str(os.getpid()), str(_state["native_tid"]), out, stop,
                                 str(NATIVE_MAX_S)], creationflags=0x08000000, close_fds=True)
        _state["native"] = (proc, out, stop)
    except Exception:
        _state["native"] = ("failed", None, None)


def _native_stop():
    item, _state["native"] = _state["native"], None
    if item is None or item[1] is None:
        return None
    try:
        with open(item[2], "w") as f:
            f.write("stop")
    except OSError:
        pass
    return os.path.basename(item[1])


def _watch():
    import tempfile
    fd = os.open(os.path.join(tempfile.gettempdir(), "hd_stall_watch_%d.txt" % os.getpid()),
                 os.O_RDWR | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0) | getattr(os, "O_TEMPORARY", 0))
    try:
        _watch_loop(fd)
    finally:
        os.close(fd)


def _watch_loop(fd):
    looks = after = 0
    while not _state["stop"]:
        time.sleep(SAMPLE_MS / 1000.0)
        last = _state["last"]
        if last is None:
            continue
        late = (time.perf_counter() - last) * 1000.0
        if late < STALL_MS:
            looks = after = 0
            continue
        if late >= NATIVE_MS and _state["native_on"]:
            _native_start(late)
        samples = _state["samples"]
        if len(samples) >= MAX_SAMPLES:
            continue
        if late < after:
            continue
        looks += 1
        began = time.perf_counter()
        frames = _gui_frames(fd)
        after = late + max(SAMPLE_MS * min(looks, 20), (time.perf_counter() - began) * 1000.0 * PAUSE)
        if not frames:
            continue
        text = _stack(frames)
        if len(samples) < MAX_SAMPLES and (not samples or samples[-1][1] != text):
            samples.append([round(late), text])


class _Docs(object):
    def __init__(self):
        self.keys = {}

    def _begin(self, what, doc):
        try:
            key = (what, doc.Name)
            if key in self.keys:
                end(self.keys.pop(key))
            self.keys[key] = begin("%s %s" % (what, doc.Label))
        except Exception:
            pass

    def _end(self, what, doc):
        try:
            end(self.keys.pop((what, doc.Name), None), "%s %s" % (what, doc.Label))
        except Exception:
            pass

    def slotBeforeRecomputeDocument(self, doc):
        self._begin("recompute", doc)

    def slotRecomputedDocument(self, doc):
        self._end("recompute", doc)

    def slotCreatedDocument(self, doc):
        self._begin("open", doc)

    def settle_opens(self):
        for (what, name) in [k for k in self.keys if k[0] == "open"]:
            doc = App.listDocuments().get(name)
            if doc is None:
                end(self.keys.pop((what, name), None))
            elif not doc.Restoring:
                self._end(what, doc)

    def slotStartSaveDocument(self, doc, path):
        self._begin("save", doc)

    def slotFinishSaveDocument(self, doc, path):
        self._end("save", doc)


def start():
    if _state["timer"] is not None or not enabled():
        return False
    from PySide import QtCore
    _state["gui_tid"] = threading.get_ident()
    _state["native_tid"] = threading.get_native_id()
    _state["native_on"] = os.name == "nt" and App.ParamGet(PREF).GetBool("StallNativeStacks", True)
    for cand in (os.path.join(os.path.dirname(sys.executable), "python.exe"),
                 os.path.join(App.getHomePath(), "bin", "python.exe")):
        if os.path.isfile(cand):
            _state["python"] = cand
            break
    _state["stop"] = False
    timer = QtCore.QTimer()
    timer.setInterval(TICK_MS)
    timer.timeout.connect(_tick)
    timer.start()
    _state["timer"] = timer
    watcher = threading.Thread(target=_watch, name="hd-stall-watch", daemon=True)
    watcher.start()
    _state["watcher"] = watcher
    try:
        from hybriddesign import main_thread
        _state["observer"] = _Docs()
        main_thread.add_app_observer(_state["observer"])
    except Exception as exc:
        App.Console.PrintLog("[HD] stall watch: documents not followed: %s\n" % exc)
    try:
        from hybriddesign.gui import warmup
        warmup.start()
    except Exception as exc:
        App.Console.PrintLog("[HD] warm-up not started: %s\n" % exc)
    return True


def stop():
    _state["stop"] = True
    timer = _state["timer"]
    if timer is not None:
        try:
            timer.stop()
            timer.timeout.disconnect(_tick)
        except (RuntimeError, TypeError):
            pass
    _state["timer"] = None
    _state["last"] = None
    if _state["observer"] is not None:
        try:
            from hybriddesign import main_thread
            main_thread.remove_app_observer(_state["observer"])
        except Exception:
            pass
        _state["observer"] = None


def running():
    return _state["timer"] is not None


def summary(days=7, path=None):
    files = [path] if path else []
    if not path and os.path.isdir(folder()):
        cut = datetime.date.today() - datetime.timedelta(days=days)
        for name in sorted(os.listdir(folder())):
            try:
                day = datetime.date.fromisoformat(name[len("stalls-"):-len(".jsonl")])
            except ValueError:
                continue
            if day >= cut:
                files.append(os.path.join(folder(), name))
    per = {}
    count, total = 0, 0
    for p in files:
        with open(p, encoding="utf-8") as f:
            for line in f:
                try:
                    s = json.loads(line)
                except ValueError:
                    continue
                count += 1
                total += s["ms"]
                labels = [a[0] for a in s.get("activities") or [] if a[1] >= 0.3 * s["ms"]] or ["(nothing HD named)"]
                main = labels[0]
                n, t, w = per.get(main, (0, 0, 0))
                per[main] = (n + 1, t + s["ms"], max(w, s["ms"]))
    rows = sorted(((k, v[0], v[1], v[2]) for k, v in per.items()), key=lambda r: -r[2])
    return {"stalls": count, "total_ms": total, "by_activity": rows}
