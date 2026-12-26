# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""No kernel work from an event FreeCAD delivers in the middle of other kernel work."""
import ctypes

import FreeCAD as App

_probe = []


def _sequencer_probe():
    if _probe:
        return _probe[0]
    fn = None
    try:
        dll = ctypes.CDLL("FreeCADBase.dll")
        instance = dll["?Instance@SequencerBase@Base@@SAAEAV12@XZ"]
        instance.restype = ctypes.c_void_p
        instance.argtypes = []
        running = dll["?isRunning@SequencerBase@Base@@QEBA_NXZ"]
        running.restype = ctypes.c_bool
        running.argtypes = [ctypes.c_void_p]

        def fn():
            return bool(running(instance()))
        fn()
    except Exception as exc:
        App.Console.PrintLog("[HD] kernel gate: the progress sequencer cannot be read (%s); recomputes only\n" % exc)
        fn = None
    _probe.append(fn)
    return fn


def sequencer_running():
    fn = _sequencer_probe()
    if fn is None:
        return None
    try:
        return fn()
    except Exception:
        return None


def recomputing():
    try:
        docs = App.listDocuments().values()
    except Exception:
        return False
    for doc in docs:
        try:
            if doc.Recomputing:
                return True
        except Exception:
            continue
    return False


_operation = [0]
STATS = {"operations": 0, "operation_s": 0.0}


class operation(object):
    def __enter__(self):
        import time
        _operation[0] += 1
        self._t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        import time
        _operation[0] = max(0, _operation[0] - 1)
        STATS["operations"] += 1
        STATS["operation_s"] += time.perf_counter() - self._t0
        return False


def in_operation():
    return _operation[0] > 0


def busy():
    return _operation[0] > 0 or bool(sequencer_running()) or recomputing()


stats = {"deferred": 0, "last": None}
_said = [0.0]
SAY_EVERY_S = 2.0


def why():
    names = []
    try:
        for name, doc in App.listDocuments().items():
            try:
                if doc.Recomputing:
                    names.append(name)
            except Exception:
                continue
    except Exception:
        pass
    return bool(sequencer_running()), names


def deferred(what=""):
    import time
    stats["deferred"] += 1
    now = time.monotonic()
    if now - _said[0] >= SAY_EVERY_S:
        _said[0] = now
        seq, docs = why()
        stats["last"] = (what, seq, docs)
        if seq:
            reason = "FreeCAD's progress is running"
        elif docs:
            reason = "%s is recomputing" % ", ".join(docs)
        else:
            reason = "busy"
        App.Console.PrintLog("[HD] kernel gate: %s put off - %s (%d put off so far)\n"
                             % (what or "work", reason, stats["deferred"]))
    return True
