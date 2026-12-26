# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Several agents over one assembly: who works now and who waits."""
import os
import time

import FreeCAD as App

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PARALLEL = (1, 2)
RESERVE_MB = 1024


NEED_MB = 1000
SETTLES_S = 60.0
POLL_MS = 3000

QUEUE = []
_timer = [None]
_soon = [False]
_started = []


def reserve_mb():
    return App.ParamGet(PREF).GetInt("AgentReserveMB", RESERVE_MB)


def most():
    n = max(PARALLEL[0], (os.cpu_count() or 2) - 1)
    total = _memory("total")
    return n if total is None else max(PARALLEL[0], min(n, int((total - RESERVE_MB) / NEED_MB)))


def parallel():
    n = App.ParamGet(PREF).GetInt("AgentParallel", PARALLEL[1])
    return max(PARALLEL[0], min(most(), n))


def free_mb():
    return _memory("avail")


def _memory(what):
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("total", "avail", "total_page", "avail_page", "total_virtual",
                                              "avail_virtual", "avail_extended")]
    try:
        s = Status()
        s.length = ctypes.sizeof(Status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            return None
        return getattr(s, what) / 1048576.0
    except (AttributeError, OSError):
        return None


def at_work():
    from hybriddesign.gui import agent_task
    return [s for s in agent_task.SESSIONS.values() if s.status == "working" and not s.LEAD]


def why_waiting():
    busy = len(at_work())
    if busy >= parallel():
        return "%d agent%s at work" % (busy, "" if busy == 1 else "s")
    if busy:
        free, needs = free_mb(), reserve_mb() + NEED_MB
        if free is not None:
            new = _settling()
            free = max(0.0, free - NEED_MB * new)
            if free < needs:
                return "%.1f GB of memory free%s, the next agent needs %.1f" % (
                    free / 1024.0, " beside what the last ones started will take" if new else "", needs / 1024.0)
    return None


def _settling():
    now = time.monotonic()
    _started[:] = [t for t in _started if now - t < SETTLES_S]
    return min(len(_started), len(at_work()))


def enqueue(sessions, rework=None, by="user"):
    for s in sessions:
        s.sender = by
    if len(sessions) == 1 and not QUEUE and why_waiting() is None:
        sessions[0].start(rework)
        _started.append(time.monotonic())
        return
    for s in sessions:
        s.check()
    for s in sessions:
        s.rework = rework
        if s not in QUEUE:
            QUEUE.append(s)
    pump()
    for s in sessions:
        if s in QUEUE:
            s.queued(rework)


def leave(session):
    if session in QUEUE:
        QUEUE.remove(session)


def clear():
    del QUEUE[:], _started[:]
    _watch(False)


def pump():
    _soon[0] = False
    while QUEUE and why_waiting() is None:
        s = QUEUE.pop(0)
        try:
            s.start()
            _started.append(time.monotonic())
        except Exception as exc:
            s.fail(str(exc) or type(exc).__name__)
    if QUEUE and at_work() and len(at_work()) < parallel():
        _rest()
    _watch(bool(QUEUE))


def _rest():
    from hybriddesign.gui import agent_task
    for s in list(agent_task.SESSIONS.values()):
        if s.status == "review" and s.proc is not None and s.turns_done >= s.turns_sent:
            s.rest()


def changed():
    if QUEUE and not _soon[0]:
        _soon[0] = True
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, _pump_safe)


def _pump_safe():
    try:
        pump()
    except Exception as exc:
        App.Console.PrintError("[HD] The agents' queue: %s\n" % exc)


def _watch(on):
    from PySide import QtCore
    if on and _timer[0] is None:
        _timer[0] = QtCore.QTimer()
        _timer[0].setInterval(POLL_MS)
        _timer[0].timeout.connect(_pump_safe)
    if _timer[0] is not None:
        _timer[0].start() if on else _timer[0].stop()


def neighbours(session):
    from hybriddesign.gui import agent_task
    out = []
    for s in agent_task.SESSIONS.values():
        if s is session or s.LEAD:
            continue
        done = [title for title, _t in s.edits[-5:]] if s.status == "review" and s.find_doc() is not None else []
        if done or s in QUEUE or s.status in ("queued", "working", "waiting"):
            out.append((s.part_label, " ".join((s.data.get("text") or s.data.get("title") or "").split()), done))
    return out
