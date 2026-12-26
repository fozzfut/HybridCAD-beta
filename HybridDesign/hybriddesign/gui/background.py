# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Background exact geometry: an operation's OK closes its panel at once and its exact result is built afterwards, a part per turn of the event loop, while the GPU preview of the result stays on screen."""
import os
import time

import FreeCAD as App
from .exact_report import Report
from . import job_progress, render_hold, static_objects

LISTENERS = []
STATS = {"jobs": 0, "slices": [], "cancelled": 0, "failed": 0, "dropped_on_reveal": 0, "dropped_after": 0,
         "restarted": 0, "inputs_changed": [], "batches": 0, "refreshed": 0, "pumps": 0}
PUMP_MS = 15


SLICE_S = 0.2

NOT_INPUTS = ("Visibility", "Label", "Label2", "ShapeAppearance", "ExpandedState", "Tip")
MAX_SLICES_KEPT = 500
GATED_COMMANDS = ("Std_Save", "Std_SaveAs", "Std_SaveAll", "Std_SaveCopy", "Std_Export", "Std_PrintPdf")


def precompute(job, phase, step=None):
    batch = getattr(job, "batch", None)
    if phase == "prepared":
        started = time.perf_counter()
        job.batch = _Batch.start(getattr(step, "features", None) or [], report=job.report)
        job.report.slice("native_start", time.perf_counter() - started)
        return True
    if batch is None:
        return True
    if phase == "ready":
        return batch.ready()
    if phase == "end":
        started = time.perf_counter()
        batch.release()
        job.report.slice("native_release", time.perf_counter() - started)
        job.batch = None
    return True


class _Batch(object):
    def __init__(self, batch, n, report=None, record=None, statistics=None):
        self.batch, self.n, self.refreshed = batch, n, 0
        self.report, self.record, self.statistics = report, record, statistics

    @classmethod
    def start(cls, features, report=None):
        if not features:
            return None
        try:
            import _PartDesign
            precompute_api = getattr(_PartDesign, "precompute", None)
        except Exception:
            precompute_api = None
        if precompute_api is None:
            if report is not None:
                report.problem("batch_start", "native precompute API unavailable")
            return None
        statistics = getattr(_PartDesign, "precomputeStatistics", None)
        record = report.begin_batch(len(features), statistics) if report is not None else None
        try:
            STATS["batches"] = STATS.get("batches", 0) + 1
            return cls(precompute_api(list(features)), len(features), report, record, statistics)
        except Exception as exc:
            if report is not None:
                report.problem("batch_start", exc)
            App.Console.PrintLog("[HD] background: no parallel precompute (%s)\n" % exc)
            return None

    def ready(self):
        try:
            if not self.batch.pump():
                return False
            if not self.batch.valid():
                if self.report is not None:
                    self.report.capture(self.record, self.batch, "before_refresh")
                self.refreshed += 1
                STATS["refreshed"] = STATS.get("refreshed", 0) + 1
                self.batch.refresh()
                return False
            return True
        except Exception as exc:
            if self.report is not None:
                self.report.problem("batch_ready", exc)
            App.Console.PrintLog("[HD] background: the parallel precompute gave up (%s)\n" % exc)
            self.release()
            return True

    def progress(self):
        try:
            return tuple(self.batch.progress())
        except Exception:
            return None

    def release(self):
        b, self.batch = self.batch, None
        if b is None:
            return
        if self.report is not None:
            self.report.capture(self.record, b, "before_release")
        try:
            b.release()
        except Exception as error:
            if self.report is not None:
                self.report.problem("batch_release", error)
        finally:
            if self.report is not None:
                self.report.counters(self.record, self.statistics)


class Part(object):
    __slots__ = ("key", "label", "state", "note", "seconds")

    PENDING, WORKING, DONE, LEFT = "pending", "working", "done", "left as it was"
    PREPARING = "preparing"

    def __init__(self, key, label):
        self.key, self.label, self.state, self.note, self.seconds = key, label, Part.PENDING, "", 0.0


class Job(object):
    def __init__(self, title, steps, parts, commit, abort, docs=(), preview=None, on_end=None, reopen=None,
                 restart=None, forget=None):
        self.title = title
        self.steps = steps
        self.parts = [Part(tuple(k), label) for k, label in parts]
        self.commit = commit
        self.abort = abort
        self._docs = docs
        self.preview = preview
        self.on_end = on_end
        self.reopen = reopen
        self.restart = restart
        self.forget = forget
        self.closing = set()
        self.planned = None
        self.hold = None
        self.now = None
        self.state = "running"
        self.error = None
        self.started = time.perf_counter()
        self.ended = None
        self.report = Report(started=self.started)

    @property
    def docs(self):
        try:
            return set(self._docs() if callable(self._docs) else self._docs) - self.closing
        except Exception:
            return set()

    def part(self, key):
        key = tuple(key)
        for p in self.parts:
            if p.key == key:
                return p
        return None

    def done_count(self):
        return sum(1 for p in self.parts if p.state in (Part.DONE, Part.LEFT))

    def pending_keys(self):
        return set(p.key for p in self.parts if p.state in (Part.PENDING, Part.WORKING))


class Manager(object):
    def __init__(self):
        self.job = None
        self.waiting = []
        self.last = None
        self._timer = None
        self._keys = None
        self._in_slice = False
        self._cancel_request = None

    def running(self):
        return self.job is not None and self.job.state == "running"

    def pending(self, key):
        return self.running() and tuple(key) in self.job.pending_keys()

    def busy_document(self, doc_name):
        return self.running() and doc_name in self.job.docs

    def text(self):
        job = self.job
        if job is None or job.state != "running":
            return "Model up to date"
        n = len(job.parts)
        batch = getattr(job, "batch", None)
        progress = batch.progress() if batch is not None else None
        if progress is not None and progress[0] < progress[1]:
            return "Exact geometry: computing %d of %d in parallel" % progress
        return "Exact geometry: %d of %d" % (job.done_count(), n) if n else "Exact geometry: preparing"

    def start(self, job):
        from hybriddesign import kernel_gate
        from hybriddesign.gui import undo_gate
        from hybriddesign.ops import context
        if self.running():
            self.finish_now()
        self.job = job
        self.last = job
        self._cancel_request = None
        STATS["jobs"] += 1

        job.hold = render_hold.hold(job.title, lambda j=job: j.docs, alive=lambda j=job: self.job is j)
        job_progress.show(job)
        try:
            job.gate = kernel_gate.operation()
            job.gate.__enter__()
            undo_gate.hold_finishing(job.title, undo=lambda j=job: self.undo_of(j))
            self._hold_saving()
            self._watch_close()
            context.REVEALED.append(self._revealed)
            self._watch_inputs()
            self._tell()
            self._schedule()
        except BaseException:
            render_hold.release(job.hold)
            job_progress.hide()
            raise

    def _schedule(self):
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, self._slice)

    def _slice(self, again=True):
        if getattr(self, '_in_slice', False):
            if not again:
                raise RuntimeError('Cannot synchronously finish an exact-geometry job inside its active step')
            return
        job = self.job
        if job is None or job.state != "running":
            return
        if self._stop_requested(job):
            return
        from hybriddesign.ops import extrude, progress
        t0 = time.perf_counter()
        ready = True
        if again:
            ready = precompute(job, "ready")
            job.report.slice("native_pump", time.perf_counter() - t0)
        if not ready:
            STATS["pumps"] += 1
            self._tell()
            from PySide import QtCore
            QtCore.QTimer.singleShot(PUMP_MS, self._slice)
            return
        current = next((p for p in job.parts if p.state == Part.PENDING), None)
        if current is not None:
            current.state = Part.WORKING
        self._in_slice = True
        step_started = time.perf_counter()
        try:
            rebook = getattr(getattr(job.commit, "__self__", None), "rebook", None)
            if rebook is not None:
                rebook()
            with _StepGuard(self, job.title):
                step = next(job.steps)

                while (isinstance(step, progress.Pause) and self._cancel_request is None
                       and time.perf_counter() - step_started < SLICE_S):
                    step = next(job.steps)
        except StopIteration:
            job.report.slice("generator_end", time.perf_counter() - step_started)
            self._in_slice = False
            if not self._stop_requested(job):
                self._end("done")
            return
        except progress.Cancelled as exc:
            job.report.slice("generator_cancelled", time.perf_counter() - step_started)
            self._in_slice = False
            if not self._stop_requested(job):
                self._stopped(job, getattr(exc, "message", None) or str(exc))
            return
        except Exception as exc:
            job.report.slice("generator_error", time.perf_counter() - step_started)
            self._in_slice = False
            request = self._cancel_request
            if request is not None:
                import traceback
                if request[2]:
                    App.Console.PrintLog("[HD] %s: a step failed after it was stopped:\n%s\n" % (
                        job.title, traceback.format_exc()))
                else:
                    App.Console.PrintLog("[HD] %s failed after it was stopped:\n%s\n" % (
                        job.title, traceback.format_exc()))
                    App.Console.PrintError("[HD] %s: %s (the operation is taken back: it was stopped)\n"
                                           % (job.title, _said(exc)))
                self._stop_requested(job)
                return
            self._fail(job, exc)
            return
        except _abort_types() as exc:
            job.report.slice("generator_abort", time.perf_counter() - step_started)
            self._in_slice = False
            App.Console.PrintWarning("[HD] %s: FreeCAD aborted a step (%s); the operation is taken back\n"
                                     % (job.title, exc))
            if not self._stop_requested(job):
                self._stopped(job, "%s stopped (FreeCAD aborted a step)" % job.title)
            return
        finally:
            self._in_slice = False
        if self.job is not job:
            return
        if self._stop_requested(job):
            return
        try:
            self._after_step(job, step, current, t0, step_started, again)
        except Exception as exc:
            if self.job is job and job.state == "running":
                self._fail(job, exc)
            else:
                import traceback
                App.Console.PrintError("[HD] %s: %s\n%s\n" % (job.title, exc, traceback.format_exc()))

    def _after_step(self, job, step, current, t0, step_started, again):
        from hybriddesign.ops import extrude, progress
        dt = time.perf_counter() - t0
        stage = (str(step[0]) if isinstance(step, tuple) and step and isinstance(step[0], str)
                 else "pause: %s" % step.stage if isinstance(step, progress.Pause) else type(step).__name__)
        job.report.slice(stage, time.perf_counter() - step_started)
        job.now = stage
        STATS["slices"].append(round(dt * 1000.0, 1))
        del STATS["slices"][:-MAX_SLICES_KEPT]
        if isinstance(step, extrude.Planned):
            job.parts = [Part((b.Document.Name, b.Name), b.Label) for b in step.bodies]
            job.planned = step
        if isinstance(step, extrude.Prepared):
            precompute(job, "prepared", step)
        if isinstance(step, extrude.Built):
            key = (step.body.Document.Name, step.body.Name)
            part = job.part(key) or current
            if part is not None:
                part.state = Part.LEFT if step.skipped is not None else Part.DONE
                part.seconds += dt
                if step.skipped is not None:
                    part.note = getattr(step.skipped, "message", str(step.skipped))
            self._drop(key, after=True)
        if current is not None and current.state == Part.WORKING and not isinstance(step, extrude.Built):
            current.state = Part.PENDING
        self._tell()
        self._run_waiting()
        if again:
            self._schedule()

    def _revealed(self, feature, body):
        if not self.running():
            return
        try:
            key = (body.Document.Name, body.Name)
        except Exception:
            return
        self._drop(key, after=False)

    def _drop(self, key, after):
        preview = self.job.preview if self.job is not None else None
        if preview is None:
            return
        try:
            if preview.drop([key]):
                STATS["dropped_after" if after else "dropped_on_reveal"] += 1
        except Exception as exc:
            App.Console.PrintLog("[HD] background: the preview of %s/%s not dropped (%s)\n" % (key[0], key[1], exc))

    def _end(self, state, error=None):
        from hybriddesign.gui import status, undo_gate
        from hybriddesign.ops import context
        job = self.job
        if job is None:
            return
        job.state = state
        job.error = error
        job.ended = time.perf_counter()
        lifecycle_error = None
        lifecycle_started = time.perf_counter()
        self._in_slice = True
        taken_back = None
        try:
            with _StepGuard(self, job.title):
                if state in ("done", "restarted"):
                    if job.commit() is False:
                        taken_back = getattr(getattr(job.commit, "__self__", None), "failed", None) or \
                            "%s was taken back" % job.title
                        state = job.state = "failed"
                else:
                    job.abort()
        except Exception as exc:
            lifecycle_error = exc
            App.Console.PrintError("[HD] %s: %s\n" % (job.title, exc))
        finally:
            try:
                job.report.slice("commit" if state in ("done", "restarted") else "abort",
                                 time.perf_counter() - lifecycle_started)
                self._in_slice = False
                self._unwatch_inputs()
                precompute(job, "end")
                while self._revealed in context.REVEALED:
                    context.REVEALED.remove(self._revealed)
                if job.preview is not None:
                    try:
                        job.preview.clear()
                    except Exception as exc:
                        App.Console.PrintLog("[HD] background: preview not cleared (%s)\n" % exc)
                try:
                    job.gate.__exit__(None, None, None)
                except Exception:
                    pass
                undo_gate.release_finishing()
                self._release_saving()
                self._unwatch_close()
            finally:
                self._in_slice = False
                self._cancel_request = None
                self.job = None
                render_hold.release(job.hold)
                job_progress.hide()
        if state == "done":
            status.clear_progress()
        if job.on_end is not None:
            try:
                job.on_end(state, error)
            except Exception as exc:
                App.Console.PrintError("[HD] %s: %s\n" % (job.title, exc))
        self._tell()
        job.report.emit(state, lifecycle_error)
        self._run_waiting(final=True)
        if taken_back is not None:
            STATS["failed"] += 1
            line = "HybridDesign: " + taken_back
            status.show(line, 15000)
            if job.reopen is not None:
                from PySide import QtCore
                names = set(job.docs) | set(job.closing)
                QtCore.QTimer.singleShot(0, lambda: self._reopen(job, taken_back, names, line))

    def _fail(self, job, exc):
        from hybriddesign import HDError
        from hybriddesign.gui import status
        STATS["failed"] += 1
        message = _said(exc)
        if not isinstance(exc, HDError):
            import traceback
            App.Console.PrintLog("[HD] %s failed:\n%s\n" % (job.title, traceback.format_exc()))
        App.Console.PrintError("[HD] %s was taken back: %s\n" % (job.title, message))
        if self.job is job:
            self._end("failed", exc)
        taken_back = "HybridDesign: %s was taken back: %s" % (job.title, message.rstrip("."))
        status.show(taken_back, 15000)
        if job.reopen is not None:
            from PySide import QtCore
            names = set(job.docs) | set(job.closing)
            QtCore.QTimer.singleShot(0, lambda: self._reopen(job, message, names, taken_back))

    def _reopen(self, job, message, names, taken_back=None):
        from hybriddesign.gui import status
        opened = False
        open_now = App.listDocuments()
        gone = sorted(n for n in names if n in job.closing or open_now.get(n) is None)
        busy = None if gone else _task_panel_busy()
        if gone:
            App.Console.PrintLog("[HD] %s: not opened again - %s closed meanwhile\n" % (job.title, ", ".join(gone)))
        elif busy:
            App.Console.PrintLog("[HD] %s: not opened again - %s\n" % (job.title, busy))
        else:
            try:
                opened = bool(job.reopen(message))
            except Exception as exc:
                App.Console.PrintError("[HD] %s could not be opened again: %s\n" % (job.title, exc))
            if not opened:
                App.Console.PrintLog("[HD] %s: its panel did not open again\n" % job.title)
        if taken_back is not None:
            if opened:
                status.show(taken_back + " - its panel is open again with the same values", 15000)
            elif not gone:
                status.show(taken_back + " - open it again from the Exact geometry indicator", 15000)
        return opened

    def cancel(self, why="stopped", keep_changes=False, closing=False):
        job = self.job
        if job is None or job.state != "running":
            return False
        if self._in_slice:
            if self._cancel_request is None:
                self._cancel_request = (why, keep_changes, closing)
            elif closing:
                self._cancel_request = (why, False, True)
            return "deferred"
        return self._stop(job, why, keep_changes, closing)

    def _stop_requested(self, job):
        request, self._cancel_request = self._cancel_request, None
        if request is None or self.job is not job or job.state != "running":
            return False
        why, keep_changes, closing = request
        self._stop(job, why, keep_changes, closing)
        return True

    def _stop(self, job, why, keep_changes=False, closing=False):
        from hybriddesign.gui import status
        from hybriddesign.ops import progress
        STATS["cancelled"] += 1
        self._in_slice = True
        try:
            with _StepGuard(self, job.title):
                if closing:
                    job.steps.close()
                else:
                    job.steps.throw(progress.Cancelled("%s %s: nothing was changed" % (job.title, why)))
        except (progress.Cancelled, StopIteration):
            pass
        except Exception as exc:
            App.Console.PrintError("[HD] %s: its roll-back failed (%s); the whole step is taken back\n"
                                   % (job.title, exc))
        finally:
            self._in_slice = False
        if self.job is job:
            self._end("restarted" if keep_changes else "cancelled")
        if not keep_changes:
            status.show("HybridDesign: %s %s - nothing was changed" % (job.title, why), 8000)
        return True

    def _stopped(self, job, text):
        from hybriddesign.gui import status
        STATS["cancelled"] += 1
        if self.job is job:
            self._end("cancelled")
        status.show("HybridDesign: %s" % text.rstrip().rstrip("."), 8000)

    def undo_of(self, job):
        if self.job is job and job.state == "running":
            return self.cancel()
        if job.state == "restarted" and self.running():
            return self.cancel()
        return False if job.state == "done" else None

    def document_closing(self, doc):
        job = self.job
        try:
            name, label = doc.Name, doc.Label
        except Exception:
            return False
        if job is None or name not in job.docs:
            return False
        job.closing.add(name)
        if job.forget is not None:
            try:
                job.forget(name)
            except Exception as exc:
                App.Console.PrintError("[HD] %s: %s is closing and could not be let go (%s)\n" % (job.title, label, exc))
        return self.cancel("stopped (%s was closed)" % label, closing=True)

    def document_saving(self, doc, filename):
        job = self.job
        try:
            name, own = doc.Name, doc.FileName
        except Exception:
            return False
        if job is None or job.state != "running" or self._in_slice or name not in job.docs:
            return False
        if not own or not _same_file(own, filename):
            return False
        App.Console.PrintLog("[HD] %s: %s is being saved - the save waits for the job\n" % (job.title, doc.Label))
        self.finish_now()
        if job.state == "done":
            self._say_unsaved(job, name)
        return True

    @staticmethod
    def _say_unsaved(job, saved):
        from hybriddesign.gui import status
        try:
            import FreeCADGui as Gui
        except ImportError:
            return []
        unsaved = []
        for name in sorted(set(job.docs) - set(job.closing) - {saved}):
            app_doc = App.listDocuments().get(name)
            gui_doc = Gui.getDocument(name) if app_doc is not None else None
            if gui_doc is not None and gui_doc.Modified:
                unsaved.append(app_doc.Label)
        if unsaved:
            App.Console.PrintLog("[HD] %s: changed and not saved by this save: %s\n" % (job.title, ", ".join(unsaved)))
            status.show("HybridDesign: %s is in the saved file; also changed by it and not saved yet: %s"
                        % (job.title, ", ".join(unsaved)), 15000)
        return unsaved

    def _watch_inputs(self):
        self._in_slice = False
        self._input_watch = _InputWatch(self)
        App.addDocumentObserver(self._input_watch)

    def _unwatch_inputs(self):
        watch, self._input_watch = getattr(self, "_input_watch", None), None
        if watch is not None:
            try:
                App.removeDocumentObserver(watch)
            except Exception:
                pass

    def inputs_changed(self, what):
        if not self.running() or getattr(self, "_restart_pending", False):
            return
        self._restart_pending = True
        STATS["inputs_changed"].append(what)
        del STATS["inputs_changed"][:-20]
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, lambda: self._restart("%s changed" % what))

    def _restart(self, why):
        from hybriddesign.gui import status
        job = self.job
        if job is None or job.state != "running":
            self._restart_pending = False
            return
        if self._in_slice:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, lambda: self._restart(why))
            return
        self._restart_pending = False
        restart = job.restart
        planned = getattr(job, "planned", None)
        self.cancel("restarted (%s)" % why, keep_changes=restart is not None)
        if restart is None:
            return
        try:
            again = restart(planned)
        except Exception as exc:
            App.Console.PrintError("[HD] %s could not be started again: %s\n" % (job.title, exc))
            return
        if again is not None:
            STATS["restarted"] += 1
            status.show("HybridDesign: %s started again: %s" % (job.title, why), 8000)
            self.start(again)

    def finish_now(self, timeout_s=None):
        from hybriddesign.gui import status
        job = self.job
        if job is None or job.state != "running":
            return True
        status.show("HybridDesign: finishing %s (exact geometry)" % job.title, 0)
        end = None if timeout_s is None else time.perf_counter() + timeout_s
        while self.job is job and job.state == "running":
            self._slice(again=False)
            if end is not None and time.perf_counter() > end:
                return False
        return True

    def wait_for(self, keys, action, text):
        from hybriddesign.gui import status
        keys = None if keys is None else set(tuple(k) for k in keys)

        if self.job is None or (keys is not None and self.running() and not (keys & self.job.pending_keys())):
            action()
            return True
        self.waiting.append((keys, action, text))
        status.show("HybridDesign: %s" % text, 0)
        self._tell()
        return False

    def _run_waiting(self, final=False):
        if not self.waiting:
            return
        from hybriddesign.gui import status
        pending = self.job.pending_keys() if self.running() else set()
        ready, still = [], []
        for keys, action, text in self.waiting:
            if final or not self.running() or (keys is not None and not (keys & pending)):
                ready.append(action)
            else:
                still.append((keys, action, text))
        self.waiting = still
        if not ready:
            return
        if not still:
            status.clear_progress()
        from PySide import QtCore
        for action in ready:
            QtCore.QTimer.singleShot(0, action)

    def _hold_saving(self):
        from PySide import QtCore, QtGui, QtWidgets
        try:
            import FreeCADGui as Gui
            window = Gui.getMainWindow()
            kind = getattr(QtGui, "QAction", None) or QtWidgets.QAction
            actions = [a for a in window.findChildren(kind) if a.objectName() in GATED_COMMANDS]
        except Exception:
            actions = []
        held = []

        def keep():
            for a, _was in held:
                try:
                    if self.running() and a.isEnabled():
                        a.setEnabled(False)
                except RuntimeError:
                    continue
        for a in actions:
            try:
                held.append((a, a.isEnabled()))
                a.changed.connect(keep)
                a.setEnabled(False)
            except RuntimeError:
                continue
        self._held = (held, keep)
        self._keys = _SaveKeys(self)
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.installEventFilter(self._keys)
        _ = QtCore

    def _release_saving(self):
        from PySide import QtWidgets
        held, keep = getattr(self, "_held", ([], None))
        self._held = ([], None)
        for a, was in held:
            try:
                a.changed.disconnect(keep)
            except Exception:
                pass
            try:
                a.setEnabled(was)
            except RuntimeError:
                pass
        keys, self._keys = self._keys, None
        if keys is not None:
            try:
                QtWidgets.QApplication.instance().removeEventFilter(keys)
            except Exception:
                pass

    def _watch_close(self):
        self._app_observer = _DocObserver(self)
        App.addDocumentObserver(self._app_observer)

    def _unwatch_close(self):
        obs, self._app_observer = getattr(self, "_app_observer", None), None
        if obs is not None:
            App.removeDocumentObserver(obs)

    def _tell(self):
        for listener in list(LISTENERS):
            try:
                listener(self)
            except Exception as exc:
                App.Console.PrintLog("[HD] background: an indicator failed (%s)\n" % exc)


def _qobject():
    from PySide import QtCore
    return QtCore.QObject


class _SaveKeys(_qobject()):
    def __init__(self, manager):
        super().__init__()
        self.manager = manager

    def eventFilter(self, watched, event):
        from PySide import QtCore
        try:
            kind = event.type()
            if kind == QtCore.QEvent.Timer:
                static_objects.note(watched)
            if kind not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
                return False
            if self.manager.job is None:
                return False
            key, mods = event.key(), event.modifiers()
            if key == QtCore.Qt.Key_Escape and self.manager.running() and _esc_is_free():
                if kind == QtCore.QEvent.KeyPress:
                    QtCore.QTimer.singleShot(0, lambda: self.manager.cancel("stopped (Esc)"))
                event.accept()
                return True
            if key == QtCore.Qt.Key_S and mods & QtCore.Qt.ControlModifier:
                name = "Std_SaveAs" if mods & QtCore.Qt.ShiftModifier else "Std_Save"
                if kind == QtCore.QEvent.KeyPress:
                    import FreeCADGui as Gui
                    self.manager.wait_for(None, lambda n=name: Gui.runCommand(n, 0),
                                          "%s waits for the exact geometry of %s" % (
                                              "Save As" if name == "Std_SaveAs" else "Save", self.manager.job.title))
                event.accept()
                return True
        except Exception:
            return False
        return False


def _esc_is_free():
    try:
        import FreeCADGui as Gui
        from PySide import QtWidgets
        if QtWidgets.QApplication.activeModalWidget() is not None or QtWidgets.QApplication.activePopupWidget():
            return False
        return not Gui.Control.activeDialog()
    except Exception:
        return False


class _StepGuard(object):
    STEPS = 100

    def __init__(self, manager, title="Recompute"):
        self.manager = manager
        self.title = title
        self.launcher = None
        self.filter = None

    def __enter__(self):
        if not App.GuiUp or os.environ.get("HD_STEP_GUARD") == "0":
            return self
        try:
            from PySide import QtWidgets
            launcher = App.Base.ProgressIndicator()
            launcher.start(str(self.title), self.STEPS)
            self.launcher = launcher
            app = QtWidgets.QApplication.instance()
            if app is not None:
                step_filter = _StepInput(self.manager)
                app.installEventFilter(step_filter)
                self.filter = step_filter
        except Exception as exc:
            App.Console.PrintWarning("[HD] background: the step's input guard is off (%s)\n" % exc)
            try:
                self.__exit__(None, None, None)
            except Exception as again:
                App.Console.PrintWarning("[HD] background: the step's input guard not taken down (%s)\n" % again)
        return self

    def __exit__(self, *_exc):
        f, self.filter = self.filter, None
        launcher, self.launcher = self.launcher, None
        try:
            if f is not None:
                from PySide import QtWidgets
                QtWidgets.QApplication.instance().removeEventFilter(f)
        finally:
            if launcher is not None:
                launcher.stop()
            if f is not None:
                f.give_back_releases()
        return False


class _StepInput(_qobject()):
    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.down = _buttons_down()
        self.kept = []

    def _keep_release(self, watched, event):
        button = _flag(event.button())
        if not button or not (button & self.down):
            return False
        self.down &= ~button
        self.kept.append((watched, event.clone()))
        return True

    def give_back_releases(self):
        from PySide import QtCore
        kept, self.kept = self.kept, []
        for watched, event in kept:
            try:
                QtCore.QCoreApplication.postEvent(watched, event)
            except RuntimeError as exc:
                App.Console.PrintLog("[HD] background: a release not given back (%s)\n" % exc)

    def eventFilter(self, watched, event):
        from PySide import QtCore
        try:
            kind = event.type()
            if kind == QtCore.QEvent.Timer:
                static_objects.note(watched)
                return False
            if kind in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
                if event.key() == QtCore.Qt.Key_Escape:
                    if kind == QtCore.QEvent.KeyPress and _esc_is_free():
                        self.manager.cancel("stopped (Esc)")
                    event.accept()
                    return True
                for keys in _job_key_filters(self.manager):
                    if keys.eventFilter(watched, event):
                        return True
                event.accept()
                return True
            if kind == QtCore.QEvent.KeyRelease:
                return True
            if kind in _STOP_CLICKS() and _is_stop(watched, event):
                from hybriddesign.gui import job_progress
                if kind == QtCore.QEvent.MouseButtonPress:
                    self.manager.cancel("stopped")
                elif kind == QtCore.QEvent.MouseButtonRelease and job_progress.release_stop():
                    self.manager.cancel("stopped")
                event.accept()
                return True
            if kind == QtCore.QEvent.Close:
                if _is_main_window(watched):
                    event.ignore()
                    return True
                return False
            if kind in _EATEN_INPUT() and not _in_modal_dialog(watched):
                if kind == QtCore.QEvent.MouseButtonPress:
                    _beep()
                elif kind == QtCore.QEvent.MouseButtonRelease:
                    self._keep_release(watched, event)
                return True
        except Exception as exc:
            App.Console.PrintWarning("[HD] background: the step filter failed (%s)\n" % exc)
        return False


def _STOP_CLICKS():
    from PySide import QtCore
    return (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease, QtCore.QEvent.MouseButtonDblClick)


def _EATEN_INPUT():
    from PySide import QtCore
    E = QtCore.QEvent
    return (E.MouseButtonPress, E.MouseButtonRelease, E.MouseButtonDblClick, E.MouseMove, E.Wheel, E.Enter, E.Leave,
            E.NativeGesture, E.ContextMenu)


def _flag(value):
    return int(getattr(value, "value", value) or 0)


def _buttons_down():
    from PySide import QtGui
    if QtGui.QGuiApplication.instance() is None:
        return 0
    return _flag(QtGui.QGuiApplication.mouseButtons())


def _beep():
    from PySide import QtWidgets
    QtWidgets.QApplication.beep()


def _in_modal_dialog(watched):
    from PySide import QtWidgets
    try:
        widget = watched if watched.isWidgetType() else QtWidgets.QWidget.find(watched.winId())
    except AttributeError:
        return False
    except Exception as exc:
        App.Console.PrintLog("[HD] background: the window of an input not found (%s)\n" % exc)
        return False
    while widget is not None:
        if isinstance(widget, QtWidgets.QMessageBox) and widget.isModal():
            return True
        if isinstance(widget, QtWidgets.QProgressDialog):
            return True
        widget = widget.parentWidget()
    return False


def _is_main_window(watched):
    try:
        import FreeCADGui as Gui
    except ImportError:
        return False
    get = getattr(Gui, 'getMainWindow', None)
    main = get() if get is not None else None
    return main is not None and watched is main


def _is_stop(watched, event):
    from hybriddesign.gui import job_progress
    try:
        if watched.isWidgetType():
            return watched.objectName() == job_progress.STOP_NAME
        where = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        return job_progress.stop_at(where, window=watched)
    except Exception as exc:
        App.Console.PrintLog("[HD] background: a click not matched with Stop (%s)\n" % exc)
        return False


def _job_key_filters(manager):
    out = [manager._keys] if manager._keys is not None else []
    try:
        from hybriddesign.gui import undo_gate
        keys = undo_gate._state.get("keys")
    except ImportError:
        keys = None
    if keys is not None:
        out.append(keys)
    return out


def _said(exc):
    from hybriddesign import HDError
    if isinstance(exc, HDError):
        message = (exc.message or "").rstrip()
        return "%s. %s" % (message.rstrip("."), exc.hint) if exc.hint else message
    return str(exc)


def _task_panel_busy():
    try:
        import FreeCADGui as Gui
    except ImportError:
        return None
    from hybriddesign.gui.panels import base
    panel = base.active_panel()
    if panel is not None:
        return "the %s panel is open" % getattr(panel, "title", "HD")
    if Gui.Control.activeDialog():
        return "a task panel is open"
    return None


def _abort_types():
    base = getattr(App, "Base", None)
    kind = getattr(base, "FreeCADAbort", None)
    return (kind,) if isinstance(kind, type) else ()


def _same_file(a, b):
    import os
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except Exception:
        return False


class _InputWatch(object):
    def __init__(self, manager):
        self.manager = manager

    def _seen(self, obj, prop=None):
        m = self.manager
        if getattr(m, "_in_slice", False) or not m.running():
            return
        try:
            if prop in NOT_INPUTS or (prop or "").startswith("_"):
                return
            if getattr(obj.Document, "Recomputing", False):
                return
            doc = obj.Document.Name
        except Exception:
            return
        if doc in m.job.docs:
            m.inputs_changed("%s.%s" % (obj.Label, prop) if prop else obj.Label)

    def slotChangedObject(self, obj, prop):
        self._seen(obj, prop)

    def slotCreatedObject(self, obj):
        self._seen(obj, "created")

    def slotDeletedObject(self, obj):
        self._seen(obj, "deleted")


class _DocObserver(object):
    def __init__(self, manager):
        self.manager = manager

    def slotDeletedDocument(self, doc):
        self.manager.document_closing(doc)

    def slotStartSaveDocument(self, doc, filename):
        self.manager.document_saving(doc, filename)


_manager = Manager()


def manager():
    return _manager


def running():
    return _manager.running()


def pending(key):
    return _manager.pending(key)
