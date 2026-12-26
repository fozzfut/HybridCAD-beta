# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Response-time budgets: how long HD makes the user wait, measured where HD does the work."""
import collections
import os
import time

R1_MS = 100.0
R1_ORBIT_MS = 33.0
R2_MS = 400.0
R3_MS = 1000.0
R4_MS = 10000.0


PHASE_CLASS = {
    "hover": "R1", "drag": "R1", "orbit_pivot": "R1", "orbit_move": "R1_orbit", "outline": "R1",
    "refine": "background",
    "quick": "R1",
    "exact": "background",
    "follow": "R1",
}


CLASS_MS = {"R1": R1_MS, "R1_orbit": R1_ORBIT_MS, "R2": R2_MS, "background": R4_MS}
FAST_LOG_GAP_S = 1.0

Record = collections.namedtuple("Record", "tool phase ms budget first progress cancel t")

RECORDS = collections.deque(maxlen=2000)
_seen = set()
_last_log = {}
_progress = [0, ""]
_cancels = [0]
_pending = {}
_input = {}
INPUT_WINDOW_S = 10.0
_state = {"in_update": 0, "awaiting": None}


def budget_ms(phase):
    return CLASS_MS[PHASE_CLASS.get(phase, "R2")]


def now():
    return time.perf_counter()


def progress(text=""):
    _progress[0] += 1
    _progress[1] = str(text or "")


def cancel_offered():
    _cancels[0] += 1


def marks():
    return (_progress[0], _cancels[0])


_hooks = {}
_hook_open = [0]


def hooks_begin():
    _hooks.clear()
    _hook_open[0] += 1


def hook_spent(name, ms=0.0):
    if not _hook_open[0]:
        return
    held = _hooks.get(name)
    if held is None:
        _hooks[name] = [float(ms), 1]
    else:
        held[0] += float(ms)
        held[1] += 1


def hooks_end():
    _hook_open[0] = max(0, _hook_open[0] - 1)
    out = {name: (held[0], held[1]) for name, held in _hooks.items()}
    _hooks.clear()
    return out


def hooks_text(spent, total_ms=None):
    if spent is None:
        return ""
    parts = []
    ours = 0.0
    for name in sorted(spent, key=lambda n: -spent[n][0]):
        ms, calls = spent[name]
        ours += ms
        parts.append("%s %.1f ms%s" % (name, ms, "" if calls == 1 else " (%d calls)" % calls))
    text = "in HD: %s" % (", ".join(parts) if parts else "nothing")
    if total_ms is not None:
        text += "; the rest (FreeCAD's pick and preselection) %.0f ms" % max(0.0, total_ms - ours)
    return text


def record(tool, phase, ms, budget=None, since=None, note=None):
    budget = float(budget if budget is not None else budget_ms(phase))
    key = (tool, phase)
    first = key not in _seen
    _seen.add(key)
    prog = cancel = False
    if since is not None:
        prog, cancel = _progress[0] != since[0], _cancels[0] != since[1]
    rec = Record(str(tool), str(phase), float(ms), budget, first, prog, cancel, time.time())
    RECORDS.append(rec)
    if ms >= 50.0:
        try:
            from hybriddesign.gui import stall_watch
            stall_watch.spent("%s %s" % (tool, phase), ms)
        except Exception:
            pass
    if note:
        NOTES.append((rec, str(note)))
    if ms > budget:
        _log_miss(rec, note)
    return rec


NOTES = collections.deque(maxlen=200)


def _log_miss(rec, note=None):
    try:
        import FreeCAD as App
    except Exception:
        return
    key = (rec.tool, rec.phase)
    fast = PHASE_CLASS.get(rec.phase) is not None
    t = time.monotonic()
    last, held = _last_log.get(key, (None, 0))
    if fast and last is not None and t - last < FAST_LOG_GAP_S:
        _last_log[key] = (last, held + 1)
        return
    _last_log[key] = (t, 0)
    extra = (" (+%d more since the last line)" % held) if held else ""
    if rec.ms > R3_MS:
        extra += "; progress shown: %s" % ("yes" if rec.progress else "no")
    if rec.ms > R4_MS:
        extra += "; cancel offered: %s" % ("yes" if rec.cancel else "no")
    if note:
        extra += "; " + str(note)
    try:
        App.Console.PrintLog("[HD] response: %s %s %d ms (budget %d)%s\n"
                             % (rec.tool, rec.phase, round(rec.ms), round(rec.budget), extra))
    except Exception:
        pass


class measure(object):
    __slots__ = ("tool", "phase", "budget", "t0", "since")

    def __init__(self, tool, phase, budget=None):
        self.tool, self.phase, self.budget = tool, phase, budget

    def __enter__(self):
        self.since = marks()
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        record(self.tool, self.phase, (time.perf_counter() - self.t0) * 1000.0, self.budget, self.since)
        return False


def until_idle(tool, phase, t0, since=None, budget=None):
    def done():
        record(tool, phase, (time.perf_counter() - t0) * 1000.0, budget, since)
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, done)
    except Exception:
        done()


def user_input(tool):
    _input[tool] = time.perf_counter()


def forget_input(tool):
    _input.pop(tool, None)


def started(tool, now_t=None):
    now_t = time.perf_counter() if now_t is None else now_t
    t = _input.pop(tool, None)
    if t is None or t > now_t or now_t - t > INPUT_WINDOW_S:
        return now_t
    return t


def change(tool):
    if _state["in_update"]:
        return
    _pending[tool] = (started(tool), marks())


def owed(tool):
    return tool in _pending


def owed_since(tool):
    owed = _pending.get(tool)
    return owed[0] if owed else None


def awaited(tool):
    return _state["awaiting"] == tool


def updating():
    return bool(_state["in_update"])


def drop(tool=None):
    if tool is None:
        _pending.clear()
        _input.clear()
        _state["awaiting"] = None
    else:
        _pending.pop(tool, None)
        _input.pop(tool, None)
        if _state["awaiting"] == tool:
            _state["awaiting"] = None


def settle(tool, phase="preview"):
    started = _pending.pop(tool, None)
    if _state["awaiting"] == tool:
        _state["awaiting"] = None
    if started is None:
        return None
    t0, since = started
    return record(tool, phase, (time.perf_counter() - t0) * 1000.0, None, since)


def awaiting(tool):
    _state["awaiting"] = tool


def ghost_changed():
    if _state["in_update"]:
        return
    tool = _state["awaiting"]
    if tool is not None:
        settle(tool)


class update(object):
    __slots__ = ("tool",)

    def __init__(self, tool):
        self.tool = tool

    def __enter__(self):
        if self.tool not in _pending and not _state["in_update"]:
            _pending[self.tool] = (started(self.tool), marks())
        _state["in_update"] += 1
        if _state["in_update"] == 1:
            if _state["awaiting"] == self.tool:
                _state["awaiting"] = None
        return self

    def __exit__(self, *exc):
        _state["in_update"] -= 1
        if _state["in_update"]:
            return False
        if _state["awaiting"] == self.tool:
            return False
        settle(self.tool)
        return False


def reset():
    RECORDS.clear()
    NOTES.clear()
    _seen.clear()
    _input.clear()
    _last_log.clear()
    _pending.clear()
    _state.update(in_update=0, awaiting=None)


def records(tool=None, phase=None, since=None):
    return [r for r in RECORDS
            if (tool is None or r.tool == tool) and (phase is None or r.phase == phase)
            and (since is None or r.t >= since)]


def misses(since=None):
    return [r for r in records(since=since) if r.ms > r.budget]
