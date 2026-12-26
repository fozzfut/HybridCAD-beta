# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Two-stage display: a coarse picture in seconds, the exact one refined in the background."""
from hybriddesign.gui.provider_object import provider_object
import os
import time

import FreeCAD as App
from hybriddesign import main_thread

from hybriddesign.ops import display_mesh

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "ProgressiveDisplay"
KEY_BUDGET = "ProgressiveFirstPicture"
KEY_TRIANGLES = "ProgressiveTriangleBudget"
DEFAULT_BUDGET_S = 0.4
DEFAULT_TRIANGLES = 250000

TICK_MS = 16
IDLE_SLICE_MS = 40.0
SLICE_MS = 6.0
REPRIORITISE_S = 0.25
MAX_ATTEMPTS = 2
RESTORE_POLL_MS = 50
STAGE_ONE_GUARD_MS = 3000
OPENING_MAX_S = 120.0

_hook = None
_app_hook = None
_sessions = {}
_last = [None]
_seen = set()
_owed = {}
_opening = {}
_stand_ins = {}
_switching = {}


def _log(text):
    App.Console.PrintLog("[HD] progressive: %s\n" % text)


def _warn(text):
    App.Console.PrintWarning("[HD] progressive: %s\n" % text)


def _say(text):
    App.Console.PrintMessage("[HD] progressive: %s\n" % text)


def shape_signature(shape):
    if shape is None:
        return None
    try:
        return (int(shape.hashCode()), int(shape.countElement("Face")),
                int(shape.countElement("Edge")), int(shape.countElement("Vertex")))
    except Exception:
        return None


def paired_shape_signatures(first, second):
    a = shape_signature(first)
    if a is not None and second is not None and first.isPartner(second):
        return a, (int(second.hashCode()),) + a[1:]
    return a, shape_signature(second)


def _loud_since_handed(part):
    return part.loud != part.loud_handed


def _same_geometry(part, shape):
    handed = getattr(part, "handed", None)
    if shape is None or handed is None:
        return shape_signature(shape) == part.signature
    try:
        if shape.isNull() or not shape.isPartner(handed):
            return False
        old, new = part.signature, shape_signature(shape)
        return old is not None and new is not None and old[1:] == new[1:]
    except Exception:
        return False


def enabled():
    if os.environ.get("HD_PROGRESSIVE") == "0":
        return False
    return App.ParamGet(PARAM).GetBool(KEY, True)


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))
    return bool(on)


def budget_s():
    return max(0.02, App.ParamGet(PARAM).GetFloat(KEY_BUDGET, DEFAULT_BUDGET_S))


def set_budget_s(seconds):
    App.ParamGet(PARAM).SetFloat(KEY_BUDGET, float(seconds))


def triangle_budget():
    return max(1000, App.ParamGet(PARAM).GetInt(KEY_TRIANGLES, DEFAULT_TRIANGLES))


def set_triangle_budget(triangles):
    App.ParamGet(PARAM).SetInt(KEY_TRIANGLES, int(triangles))


DISABLE_NOTIFY = 18


NO_MODIFY = 9
QUIET_BITS = (DISABLE_NOTIFY, NO_MODIFY)


def quiet_set(vp, name, value):
    held = []
    try:
        for bit in QUIET_BITS:
            vp.setPropertyStatus(name, bit)
            held.append(bit)
    except Exception as exc:
        _log("%s cannot be written quietly (%s)" % (name, exc))
        _clear_bits(vp, name, held)
        return False
    try:
        setattr(vp, name, value)
        return True
    except Exception as exc:
        _log("%s was not written (%s)" % (name, exc))
        return False
    finally:
        _clear_bits(vp, name, held)


def _clear_bits(vp, name, bits):
    for bit in bits:
        try:
            vp.setPropertyStatus(name, -bit)
        except Exception as exc:
            _log("the status bit %d of %s was not cleared (%s)" % (bit, name, exc))


def _triangles(vp):
    from hybriddesign.gui import mesh_nodes
    try:
        return int(mesh_nodes.triangle_count(vp))
    except Exception:
        return 0


def _draws_own(vp):
    from hybriddesign.gui import mesh_nodes
    return mesh_nodes.draws_own(vp)


def _childless(obj):
    try:
        return not obj.hasExtension("App::GroupExtension")
    except Exception:
        return False


def _node_ids(vp):
    from hybriddesign.gui import mesh_nodes
    try:
        return mesh_nodes.node_ids(vp)
    except Exception:
        return None


def _drawn(vp):
    try:
        visible = bool(vp.Visibility)
    except Exception:
        visible = True
    return visible and _draws_own(vp)


def _angle_of(vp):
    try:
        return float(vp.AngularDeflection)
    except Exception:
        return None


def put_back(vp, part, now=None):
    live = _angle_of(vp)
    if live is None or abs(live - part.exact) > 1e-9:
        if not quiet_set(vp, "AngularDeflection", part.exact):
            return False
        live = _angle_of(vp)
        if live is None or abs(live - part.exact) > 1e-9:
            _log("%s still reads %s after the write of %s" % (part.name, live, part.exact))
            return False
    part.restored = True
    part.restored_at = time.perf_counter() if now is None else now
    return True


class Lowered(object):
    __slots__ = ("name", "label", "exact", "coarse", "cost", "diagonal", "centre", "refined",
                 "coarse_tris", "exact_tris", "ready_at", "applied_at", "dropped",
                 "install_ms", "slices", "signature", "attempts", "why", "restored",
                 "lowered_at", "restored_at", "source", "handed", "loud", "loud_handed")

    def __init__(self, name, label, exact, coarse, cost, diagonal, centre, source="restore"):
        self.name = name
        self.label = label
        self.exact = float(exact)
        self.coarse = coarse
        self.cost = cost
        self.diagonal = diagonal
        self.centre = centre
        self.refined = False
        self.dropped = False
        self.coarse_tris = None
        self.exact_tris = None
        self.ready_at = None
        self.applied_at = None
        self.install_ms = None
        self.slices = 0
        self.signature = None
        self.handed = None
        self.loud = 0
        self.loud_handed = 0
        self.attempts = 0
        self.why = ""
        self.restored = False
        self.lowered_at = time.perf_counter()
        self.restored_at = None
        self.source = source


class Refinement(object):
    def __init__(self, doc_name):
        self.doc_name = doc_name
        self.parts = {}
        self.job = None
        self.fillers = []
        self.timer = None
        self.started = None
        self.first_picture_at = None
        self.finished_at = None
        self.camera_at = 0.0
        self.last_order = []
        self.ticks = []
        self.applied = 0
        self.last_label = ""
        self.window = False
        self.camera_timer = None
        self.camera_eye = None
        self.stage_one_done = False
        self.guard_armed = False
        self.discarded = []
        self.pass_over = False
        self.retry_due = False
        self.spent = []
        self.restore_timer = None
        self.repaired = None

    def idle(self):
        return self.job is None and not self.fillers and not self.retry_due

    def document(self):
        return _document(self.doc_name)

    def lower(self, vp, obj, source="restore", will_draw=False):
        if not (will_draw or _childless(obj) or _draws_own(vp)):
            return None
        try:
            exact = float(vp.AngularDeflection)
            shape = obj.Shape
        except Exception:
            return None
        if shape is None or shape.isNull():
            return None
        cost, angle = _judge(shape, exact)
        if angle is None:
            return None
        if not quiet_set(vp, "AngularDeflection", angle):
            return None
        box = shape.BoundBox
        part = Lowered(obj.Name, getattr(obj, "Label", obj.Name), exact, angle, cost,
                       box.DiagonalLength, (box.Center.x, box.Center.y, box.Center.z), source)
        self.parts[obj.Name] = part
        _owed[(self.doc_name, obj.Name)] = exact
        self._arm_restore()
        return part

    def lower_for_build(self, vp, obj, source, will_draw=False):
        previous = self.parts.get(obj.Name)
        if previous is not None and not previous.restored:
            return None, previous
        return self.lower(vp, obj, source, will_draw), previous

    def after_switch(self, name, vp, before, previous):
        part = self.parts.get(name)
        if part is None or part.restored:
            return False
        after = _node_ids(vp)
        built = before is None or after is None or after != before
        if not self._restore(vp, part, _triangles(vp), time.perf_counter()):
            return built
        if not built:
            if previous is None:
                self.parts.pop(name, None)
            else:
                self.parts[name] = previous
            _log("%s: the switch built no mesh, so it owes nothing new" % name)
        return built

    def adopt(self, vp, obj, exact, source="repair"):
        part = self._adopt(vp, obj, exact, source)
        if not _draws_own(vp) and not part.refined:
            part.dropped = True
            part.why = "it draws its children, not its own shape: FreeCAD meshes it when it does"
        return part

    def _adopt(self, vp, obj, exact, source):
        live = _angle_of(vp)
        try:
            shape = obj.Shape
            box = shape.BoundBox
            cost = display_mesh.shape_cost(shape)
            diagonal, centre = box.DiagonalLength, (box.Center.x, box.Center.y, box.Center.z)
        except Exception:
            cost, diagonal, centre = 0.0, 1.0, (0.0, 0.0, 0.0)
        part = self.parts.get(obj.Name)
        if part is None:
            part = Lowered(obj.Name, getattr(obj, "Label", obj.Name), exact, live, cost, diagonal,
                           centre, source)
            self.parts[obj.Name] = part
        else:
            part.exact = float(exact)
            part.restored = False
            part.source = source
        _owed[(self.doc_name, obj.Name)] = float(exact)
        self._arm_restore()
        return part

    def unrestored(self):
        return [p.name for p in self.parts.values() if not p.restored]

    def _arm_restore(self):
        if self.restore_timer is not None or not _event_loop_runs():
            return
        try:
            from PySide import QtCore
            self.restore_timer = QtCore.QTimer()
            self.restore_timer.setInterval(RESTORE_POLL_MS)
            self.restore_timer.timeout.connect(self._poll_restore)
            self.restore_timer.start()
        except Exception:
            self.restore_timer = None

    def _stop_restore(self):
        if self.restore_timer is not None:
            try:
                self.restore_timer.stop()
            except Exception:
                pass
            self.restore_timer = None

    def _poll_restore(self):
        try:
            self.restore_ready()
        except Exception as exc:
            _log("the restore poll of %s failed (%s)" % (self.doc_name, exc))

    def restore_ready(self, force=False):
        doc = self.document()
        if doc is None:
            return 0
        now = time.perf_counter()
        opening_since = _opening.get(self.doc_name)
        done = 0
        for part in list(self.parts.values()):
            if part.restored:
                continue
            obj = doc.getObject(part.name)
            vp = getattr(obj, "ViewObject", None) if obj is not None else None
            if vp is None:
                part.restored = True
                part.dropped = True
                _owed.pop((self.doc_name, part.name), None)
                continue
            tris = _triangles(vp)
            if not force:
                waited = now - part.lowered_at
                if opening_since is not None and now - opening_since < OPENING_MAX_S:
                    overdue = False
                else:
                    overdue = waited * 1000.0 >= STAGE_ONE_GUARD_MS
                if not (tris > 0 or overdue or not _drawn(vp)):
                    continue
            if self._restore(vp, part, tris, now):
                done += 1
        if not self.unrestored():
            self._stop_restore()
            if not opening(self.doc_name):
                _later(lambda name=self.doc_name: start(name))
        return done

    def _restore(self, vp, part, tris, now):
        if part.coarse_tris is None:
            part.coarse_tris = tris
        if not put_back(vp, part, now):
            return False
        _owed.pop((self.doc_name, part.name), None)
        return True

    def finish_stage_one(self, doc=None):
        restored = self.restore_ready(force=True)
        if not self.stage_one_done:
            self.stage_one_done = True
            self.first_picture_at = time.perf_counter()
        return restored

    def start_stage_two(self, doc, env=None):
        from hybriddesign.gui import mesh_process
        wanted = {}
        shapes = {}
        for part in self.parts.values():
            if part.refined or part.dropped:
                continue
            obj = doc.getObject(part.name)
            vp = getattr(obj, "ViewObject", None) if obj is not None else None
            if vp is None:
                continue
            if not _drawn(vp):
                continue
            if part.attempts >= MAX_ATTEMPTS:
                continue
            shape = obj.Shape
            wanted[part.name] = {"deviation": float(vp.Deviation), "angular": part.exact}
            shapes[part.name] = shape

            part.signature = shape_signature(shape)
            part.handed = shape
            part.loud_handed = part.loud
            part.attempts += 1
        if not wanted:
            self.finished_at = time.perf_counter()
            return None
        self.pass_over = False
        order = self.priority(doc, list(wanted))
        self.started = self.started or time.perf_counter()
        self._report_to_window(0, len(wanted), hold=True)
        self.job = mesh_process.build(wanted, shapes, on_part=self._on_part, on_done=self._on_done,
                                      order=order, env=env)
        self._start_timer()
        self._watch_camera(doc)
        return self.job

    def _report_to_window(self, done, total, hold=False, release=False):
        try:
            from hybriddesign.gui import open_progress
            if hold:
                self.window = open_progress.hold_for_refinement(self.doc_name, total)
            elif release:
                if getattr(self, "window", False):
                    open_progress.release(self.doc_name)
                self.window = False
            elif getattr(self, "window", False):
                open_progress.refinement_progress(self.doc_name, done, total, self.last_label)
        except Exception as exc:
            _log("the progress window was not told (%s)" % exc)

    def priority(self, doc, names):
        eye = self.eye(doc)
        scored = []
        for name in names:
            part = self.parts.get(name)
            if part is None:
                continue
            size = max(part.diagonal, 1e-6)
            if eye is None:
                score = size
            else:
                dx = part.centre[0] - eye[0]
                dy = part.centre[1] - eye[1]
                dz = part.centre[2] - eye[2]
                distance = max((dx * dx + dy * dy + dz * dz) ** 0.5, 1e-6)
                score = size / distance
            scored.append((score, name))
        scored.sort(reverse=True)
        self.last_order = [name for _score, name in scored]
        return self.last_order

    def eye(self, doc):
        try:
            import FreeCADGui as Gui
            position = Gui.getDocument(doc.Name).ActiveView.getCameraNode().position.getValue()
            return tuple(position.getValue())
        except Exception:
            return None

    def _watch_camera(self, doc):
        if self.camera_timer is not None or not _event_loop_runs():
            return
        try:
            from PySide import QtCore
        except Exception:
            return
        name = doc.Name
        self.camera_eye = self.eye(doc)

        def look():
            if self.job is None or self.job.finished:
                self._stop_camera()
                return
            if name not in App.listDocuments():
                return
            document = App.getDocument(name)
            where = self.eye(document)
            if where is None or self.camera_eye is None:
                self.camera_eye = where
                return
            moved = sum((a - b) ** 2 for a, b in zip(where, self.camera_eye)) ** 0.5
            span = max(abs(v) for v in where) or 1.0
            if moved > 0.02 * span:
                self.camera_eye = where
                self.reprioritise(document, force=True)

        self.camera_timer = QtCore.QTimer()
        self.camera_timer.setInterval(int(REPRIORITISE_S * 1000))
        self.camera_timer.timeout.connect(look)
        self.camera_timer.start()

    def _stop_camera(self):
        if self.camera_timer is not None:
            try:
                self.camera_timer.stop()
            except Exception:
                pass
            self.camera_timer = None

    def reprioritise(self, doc, force=False):
        if self.job is None or self.job.finished:
            return None
        now = time.perf_counter()
        if not force and now - self.camera_at < REPRIORITISE_S:
            return None
        self.camera_at = now
        names = [n for n in self.job.parts if n not in self.job.taken]
        return self.job.prioritise(self.priority(doc, names))

    def hide(self, name):
        part = self.parts.get(name)
        if part is None or part.refined:
            return False

        part.attempts = 0
        if self.job is not None and not self.job.finished:
            self.job.drop([name])
        return True

    def follow(self, name, drawn):
        part = self.parts.get(name)
        if part is None:
            return False
        if not drawn:
            return self.hide(name)
        if part.refined or part.dropped:
            return False
        _later(lambda doc_name=self.doc_name: start(doc_name))
        return True

    def discard(self, name, why):
        part = self.parts.get(name)
        if part is None or part.dropped:
            return False
        part.dropped = True
        part.why = why
        part.handed = None
        if name not in self.discarded:
            self.discarded.append(name)
        self.fillers = [(p, f) for p, f in self.fillers if p.name != name]
        if self.job is not None and not self.job.finished:
            self.job.drop([name])
        _log("%s: %s, so the mesh it was being given was thrown away" % (name, why))
        return True

    def requeue(self, name, why):
        part = self.parts.get(name)
        if part is None or part.dropped or part.refined:
            return False
        self.fillers = [(p, f) for p, f in self.fillers if p.name != name]
        if self.job is not None and not getattr(self.job, "finished", False):
            self.job.drop([name])
        if part.signature is not None:
            part.attempts = max(0, part.attempts - 1)
        part.signature = None
        part.handed = None
        _log("%s: %s; it is meshed again" % (name, why))
        return True

    def settled(self, name, live):
        part = self.parts.get(name)
        if part is None:
            return False
        part.exact = float(live)
        part.restored = True
        part.restored_at = time.perf_counter()
        _owed.pop((self.doc_name, name), None)
        if not part.refined and not part.dropped:
            self.discard(name, "its display quality was set to %s while it was coarse" % live)
        return True

    def _on_part(self, name):
        from hybriddesign.gui import mesh_nodes
        part = self.parts.get(name)
        if part is None or self.job is None or part.dropped:
            return
        doc = App.getDocument(self.doc_name) if self.doc_name in App.listDocuments() else None
        obj = doc.getObject(name) if doc is not None else None
        vp = getattr(obj, "ViewObject", None) if obj is not None else None
        if vp is None:
            self.discard(name, "it is not in the document any more")
            return

        if part.signature is not None:
            now = getattr(obj, "Shape", None)
            if not _same_geometry(part, now):
                self.discard(name, "its shape changed while it was being refined")
                return
        if _loud_since_handed(part):
            self.requeue(name, "its Deviation was changed while it was being refined")
            return
        path = self.job.take(name)
        if path is None:
            return
        try:
            data = mesh_nodes.load(path)
        except Exception as exc:
            self.job.taken.discard(name)
            _log("the mesh of %s could not be read (%s); it will be meshed again" % (name, exc))
            return
        part.ready_at = time.perf_counter()
        self.fillers.append((part, mesh_nodes.Filler(vp, data, slice_ms=SLICE_MS)))
        self._start_timer()

    def _on_done(self, result):
        if self.job is not None:
            self.spent.append(self.job)
        self.job = None
        if _waiting:
            _later(_start_waiting)
        self._stop_camera()
        _log("refinement of %s: %d refined, %d left%s"
             % (self.doc_name, len(result["refined"]), len(result["pending"]),
                (", " + result["error"]) if result["error"] else ""))
        if not self.fillers:
            self._pass_over()

    def _pass_over(self):
        if self.pass_over:
            return False
        self.pass_over = True
        self.finished_at = time.perf_counter()
        self._sweep()
        again = [p for p in self.parts.values()
                 if not p.refined and not p.dropped and not self.hidden(p.name)
                 and p.attempts < MAX_ATTEMPTS]
        if again:
            _log("%s: %d part(s) are still coarse, another pass"
                 % (self.doc_name, len(again)))
            self.retry_due = True
            _later(lambda name=self.doc_name: _retry(name))
            return False
        stuck = [p for p in self.parts.values()
                 if not p.refined and not p.dropped and not self.hidden(p.name)]
        if stuck:
            _warn("%s stayed at the coarse display quality after %d attempts (%s). The model and "
                  "the saved file are unchanged; hide and show a part to try it again."
                  % (", ".join(sorted(p.label or p.name for p in stuck)), MAX_ATTEMPTS,
                     self.doc_name))
        self._report_to_window(self.applied, len(self.parts), release=True)
        return True

    def _start_timer(self):
        if self.timer is not None or not _event_loop_runs():
            return
        try:
            from PySide import QtCore
            self.timer = QtCore.QTimer()
            self.timer.setInterval(TICK_MS)
            self.timer.timeout.connect(self.drain)
            self.timer.start()
        except Exception:
            self.timer = None

    def _stop_timer(self):
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass
            self.timer = None

    def drain(self):
        from hybriddesign import kernel_gate
        if kernel_gate.in_operation():
            return
        from hybriddesign.gui import mesh_nodes
        started = time.perf_counter()
        from hybriddesign.gui import one_redraw

        slice_ms = IDLE_SLICE_MS if one_redraw.hands_off() else SLICE_MS
        while self.fillers and time.perf_counter() - started < slice_ms / 1000.0:
            part, filler = self.fillers[0]
            filler.slice_ms = max(1.0, slice_ms - (time.perf_counter() - started) * 1000.0)
            if filler.step():
                self.fillers.pop(0)
                part.refined = bool(filler.ok)
                if part.refined:
                    part.handed = None
                if not part.refined:
                    _log("the mesh of %s was not put in place; it will be meshed again"
                         % part.name)
                part.applied_at = time.perf_counter()
                part.install_ms = filler.install_ms
                part.slices = filler.steps
                if part.refined:
                    part.exact_tris = mesh_nodes.triangle_count(filler.vp)

                    try:
                        from hybriddesign.gui import render_cache
                        render_cache.reevaluate(filler.vp)
                    except Exception as exc:
                        _log("the render cache was not told about %s (%s)" % (part.name, exc))
                    self.applied += 1
                    self.last_label = part.label
                    self._report_to_window(self.applied, len(self.parts))
        self.ticks.append(time.perf_counter() - started)
        if not self.fillers:
            self._stop_timer()
            if self.job is None:
                self._pass_over()
        return not self.fillers

    def _sweep(self):
        for job in self.spent:
            try:
                job.cleanup()
            except Exception as exc:
                _log("a finished job was not cleaned up (%s)" % exc)
        self.spent = []

    def cancel(self, reason=""):
        self.pass_over = True
        self.retry_due = False
        for part in self.parts.values():
            part.handed = None
        self._report_to_window(self.applied, len(self.parts), release=True)
        self._stop_camera()
        self._stop_timer()
        self._stop_restore()
        self.fillers = []
        if self.job is not None:
            job, self.job = self.job, None
            job.cancel(reason)
            self.spent.append(job)
            if _waiting:
                _later(_start_waiting)
        self._sweep()
        self.finished_at = time.perf_counter()
        return self

    def pending(self):
        return [p.name for p in self.parts.values()
                if not p.refined and not p.dropped and not self.hidden(p.name)]

    def hidden(self, name):
        try:
            return not _drawn(self.document().getObject(name).ViewObject)
        except Exception:
            return False

    def report(self):
        return {
            "document": self.doc_name,
            "lowered": len(self.parts),
            "refined": len([p for p in self.parts.values() if p.refined]),
            "restored": len([p for p in self.parts.values() if p.restored]),
            "unrestored": self.unrestored(),
            "pending": self.pending(),
            "deferred_hidden": [p.name for p in self.parts.values()
                                if not p.refined and not p.dropped and self.hidden(p.name)],
            "discarded": list(self.discarded),
            "stuck": [p.name for p in self.parts.values()
                      if not p.refined and not p.dropped and not self.hidden(p.name)
                      and p.attempts >= MAX_ATTEMPTS],
            "repaired": self.repaired,
            "first_picture_s": (round(self.first_picture_at - self.started, 3)
                                if self.started and self.first_picture_at else None),
            "full_quality_s": (round(self.finished_at - self.started, 3)
                               if self.started and self.finished_at else None),
            "parts": [{"name": p.name, "label": p.label, "exact": p.exact, "coarse": p.coarse,
                       "cost": round(p.cost, 1), "coarse_tris": p.coarse_tris,
                       "exact_tris": p.exact_tris, "refined": p.refined, "restored": p.restored,
                       "source": p.source, "install_ms": p.install_ms, "slices": p.slices,
                       "attempts": p.attempts, "why": p.why}
                      for p in self.parts.values()],
        }


def _session(doc_name, create=True):
    session = _sessions.get(doc_name)
    if session is None and create:
        session = _sessions[doc_name] = Refinement(doc_name)
        session.started = time.perf_counter()
        _last[0] = session
    return session


class _GuiHook(object):
    HD_COPY_SLOTS = {"slotBeforeChangeObject": ("OnTopWhenSelected", "DisplayModeBody", "Visibility"),
                     "slotChangedObject": ("DisplayModeBody", "AngularDeflection", "Deviation")}
    HD_PROPS = HD_COPY_SLOTS

    def slotCreatedObject(self, vp):
        if not enabled():
            return
        obj = provider_object(vp)
        if obj is None:
            return
        doc_name = obj.Document.Name
        if not opening(doc_name):
            return

        try:
            shape = obj.Shape
            unrestored = shape is None or shape.isNull()
        except Exception:
            unrestored = False
        if unrestored:
            return
        if not _restored_shown(obj):
            return
        if "AngularDeflection" not in getattr(vp, "PropertiesList", []):
            return
        if "Shape" not in obj.PropertiesList:
            return
        shape = obj.Shape
        if shape is None or shape.isNull():
            return
        session = _session(doc_name)
        if obj.Name in session.parts:
            return
        try:
            session.lower(vp, obj, "restore")
        except Exception as exc:
            _log("%s was not lowered (%s)" % (obj.Name, exc))

    def slotBeforeChangeObject(self, vp, prop):
        if prop not in ("OnTopWhenSelected", "DisplayModeBody", "Visibility"):
            return
        obj = provider_object(vp)
        if obj is None:
            return
        if prop == "OnTopWhenSelected":
            _seen.add((obj.Document.Name, obj.Name))
            return
        if prop == "DisplayModeBody":
            try:
                lower_on_switch(vp, obj)
            except Exception as exc:
                _log("a body switched to Tip was not lowered (%s)" % exc)
            return
        if prop != "Visibility":
            return

        if "AngularDeflection" not in getattr(vp, "PropertiesList", []):
            return
        key = (obj.Document.Name, obj.Name)
        if key not in _seen:
            if getattr(vp, "TypeId", "") == "Gui::ViewProviderCoordinateSystem":
                return
            try:
                lower_on_show(vp, obj)
            except Exception as exc:
                _log("a shown part was not lowered (%s)" % exc)
            return
        _seen.discard(key)
        if not enabled():
            return
        if not _restored_shown(obj):
            return
        session = _session(key[0])
        if obj.Name in session.parts:
            return
        try:
            session.lower(vp, obj, "restore")
        except Exception as exc:
            _log("%s was not lowered (%s)" % (obj.Name, exc))

    def slotChangedObject(self, vp, prop):
        if prop == "DisplayModeBody":
            try:
                switched(vp)
            except Exception as exc:
                _log("a switched body was not followed (%s)" % exc)
            return
        if prop not in ("AngularDeflection", "Deviation"):
            return
        key = _key(vp)
        if key is None:
            return

        session = _sessions.get(key[0])
        part = session.parts.get(key[1]) if session is not None else None
        if part is not None and not part.refined and not part.dropped:
            part.loud += 1
            if part.restored:
                session.discard(key[1], "its display quality was set (%s) and FreeCAD meshed it" % prop)
                return

            if prop == "Deviation" and part.signature is not None:
                session.requeue(key[1], "its Deviation was changed while it was being refined")
        if prop != "AngularDeflection" or key not in _owed:
            return
        session = _sessions.get(key[0])
        if session is None:
            _owed.pop(key, None)
            return
        live = _angle_of(vp)
        if live is None:
            return
        session.settled(key[1], live)


class _AppHook(object):
    HD_COPY_SLOTS = {"slotBeforeChangeObject": ("Visibility",), "slotChangedObject": ("Shape", "Visibility")}

    def slotCreatedDocument(self, doc):
        _opening[doc.Name] = time.perf_counter()

    def slotStartRestoreDocument(self, doc):
        _opening.setdefault(doc.Name, time.perf_counter())

    def slotFinishRestoreDocument(self, doc):
        _close_stage_one(doc.Name)

    def slotActivateDocument(self, doc):
        _close_stage_one(doc.Name)

    def slotStartSaveDocument(self, doc, filename=None):
        restored = restore_all(doc.Name, "the document is being saved")
        if restored:
            _log("%s: %d part(s) were given their display quality back before the save"
                 % (doc.Name, restored))
        left = coarse_left(doc.Name)
        if left:
            _warn("%s is being saved while %d part(s) still hold a coarse display quality: %s"
                  % (doc.Name, len(left), ", ".join("%s=%s" % (n, v) for _d, n, _e, v in left)))

    def slotBeforeChangeObject(self, obj, prop):
        if prop != "Visibility":
            return
        try:
            lower_on_show(obj.ViewObject, obj)
        except Exception as exc:
            _log("a shown part was not lowered (%s)" % exc)

    @staticmethod
    def _session_of(obj):
        try:
            doc_name = obj.Document.Name
        except Exception:
            return None
        if opening(doc_name):
            return None
        session = _sessions.get(doc_name)
        if session is None or obj.Name not in session.parts:
            return None
        return session

    def slotDeletedDocument(self, doc):
        _opening.pop(doc.Name, None)
        for book in (_owed, _switching):
            for key in [k for k in book if k[0] == doc.Name]:
                book.pop(key, None)
        session = _sessions.pop(doc.Name, None)
        if session is not None:
            session.cancel("the document was closed")

    def slotDeletedObject(self, obj):
        session = self._session_of(obj)
        if session is not None:
            session.discard(obj.Name, "it was deleted")
        try:
            _owed.pop((obj.Document.Name, obj.Name), None)
        except Exception:
            pass

    def slotChangedObject(self, obj, prop):
        if prop == "Shape":
            session = self._session_of(obj)
            if session is None:
                return
            part = session.parts[obj.Name]
            if part.signature is not None and not part.refined and not part.dropped:
                if _same_geometry(part, getattr(obj, "Shape", None)):
                    return
                session.discard(obj.Name, "its shape changed while it was being refined")
            return
        if prop != "Visibility":
            return
        try:
            session = _sessions.get(obj.Document.Name)
        except Exception:
            return
        if session is None or obj.Name not in session.parts:
            return
        try:
            visible = bool(obj.Visibility)
        except Exception:
            return
        session.follow(obj.Name, visible and _draws_own(getattr(obj, "ViewObject", None)))


def _key(vp):
    obj = provider_object(vp)
    return (obj.Document.Name, obj.Name) if obj is not None else None


def _document(doc_name):
    stand_in = _stand_ins.get(doc_name)
    if stand_in is not None:
        return stand_in
    if doc_name in App.listDocuments():
        return App.getDocument(doc_name)
    return None


def refining():
    if _waiting:
        return True
    for session in list(_sessions.values()):
        job = getattr(session, "job", None)
        if (job is not None and not getattr(job, "finished", False)) or getattr(session, "fillers", None):
            return True
    return False


def owes(doc_name, name):
    session = _sessions.get(doc_name)
    part = session.parts.get(name) if session is not None and not session.pass_over else None
    return part is not None and not part.refined and not part.dropped and not session.hidden(name)


def hands_full():
    if _waiting:
        return True
    for session in list(_sessions.values()):
        job = session.job
        if session.fillers or (job is not None and not job.finished and not job.handed_over):
            return True
        if job is None and not session.pass_over and any(owes(session.doc_name, n) for n in list(session.parts)):
            return True
    return False


def to_come():
    if refining():
        return True
    return any(not s.pass_over and any(not p.refined and not p.dropped and not s.hidden(n) for n, p in list(s.parts.items()))
               for s in list(_sessions.values()))


def opening(doc_name):
    since = _opening.get(doc_name)
    if since is None:
        return False
    if time.perf_counter() - since >= OPENING_MAX_S:
        _opening.pop(doc_name, None)
        return False
    return True


def lower_on_show(vp, obj):
    if vp is None or obj is None or not enabled():
        return None
    try:
        doc_name = obj.Document.Name
    except Exception:
        return None
    if "AngularDeflection" not in getattr(vp, "PropertiesList", []):
        return None
    if not opening(doc_name):
        try:
            if bool(obj.Visibility):
                return None
        except Exception:
            return None
    if doc_name in _sessions and _shape_not_restored(obj):
        return None
    if not _draws_own(vp):
        return None
    if doc_name in _sessions and _cheap_at_own_quality(vp, obj):
        return None
    if _triangles(vp) > 0:
        return None

    part, _previous = _session(doc_name).lower_for_build(vp, obj, "restore" if opening(doc_name) else "show")
    return part


def _restored_shown(obj):
    try:
        return bool(obj.Visibility)
    except Exception:
        return True


def _shape_not_restored(obj):
    try:
        shape = obj.Shape
    except Exception:
        return True
    return shape is None or shape.isNull()


def _cheap_at_own_quality(vp, obj):
    try:
        exact = float(vp.AngularDeflection)
        shape = obj.Shape
    except Exception:
        return True
    if shape is None or shape.isNull():
        return True
    return _judge(shape, exact)[1] is None


def _judge(shape, exact):
    seconds, triangles = budget_s(), triangle_budget()
    if display_mesh.light_for_sure(shape, exact, seconds, triangles):
        return None, None
    cost = display_mesh.shape_cost(shape)
    return cost, display_mesh.coarse_angle(cost, exact, seconds, triangles)


def lower_on_switch(vp, obj):
    if vp is None or obj is None or not enabled():
        return None
    try:
        doc_name = obj.Document.Name
        shown = bool(vp.Visibility)
    except Exception:
        return None
    if not shown or opening(doc_name) or "AngularDeflection" not in getattr(vp, "PropertiesList", []):
        return None
    if _draws_own(vp):
        return None
    before = _node_ids(vp)
    part, previous = _session(doc_name).lower_for_build(vp, obj, "switch", will_draw=True)
    if part is not None:
        _switching[(doc_name, obj.Name)] = (before, previous)
    return part


def switched(vp):
    key = _key(vp)
    if key is None:
        return None
    pending = _switching.pop(key, None)
    session = _sessions.get(key[0])
    if session is None:
        return None
    if pending is not None:
        session.after_switch(key[1], vp, pending[0], pending[1])
    if key[1] in session.parts:
        session.follow(key[1], _drawn(vp))
    return session


def _retry(doc_name):
    session = _sessions.get(doc_name)
    if session is not None:
        session.retry_due = False
    start(doc_name)
    if session is None:
        return None
    if (session.job is None or session.job.finished) and not session.fillers:
        session.pass_over = False
        session._pass_over()
    return session


def _close_stage_one(doc_name, sweep=True):
    was_opening = _opening.pop(doc_name, None) is not None
    doc = _document(doc_name)
    if doc is None:
        return None
    session = _sessions.get(doc_name)
    if session is not None:
        try:
            session.finish_stage_one(doc)
        except Exception as exc:
            _log("stage 1 was not closed off (%s)" % exc)
    if was_opening and enabled():
        try:
            repair(doc, why="open")
        except Exception as exc:
            _log("the display quality of %s was not checked (%s)" % (doc_name, exc))
        session = _sessions.get(doc_name)
    if session is not None:
        _later(lambda: start(doc_name))
    if was_opening:
        if sweep:
            _close_opened_with(doc_name)
    return session


def _close_opened_with(doc_name):
    try:
        restoring = bool(App.isRestoring())
    except Exception:
        restoring = False
    if restoring:
        _later(lambda: _close_opened_with(doc_name), 200)
        return
    for other in [name for name in list(_opening) if name != doc_name]:
        _close_stage_one(other, sweep=False)


def _event_loop_runs():
    return bool(getattr(App, "GuiUp", False))


def _later(fn, ms=0):
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(ms, fn)
        return True
    except Exception:
        fn()
        return False


def owed(doc_name=None):
    out = []
    for (doc, name), exact in sorted(_owed.items()):
        if doc_name is not None and doc != doc_name:
            continue
        live = None
        document = _document(doc)
        if document is not None:
            obj = document.getObject(name)
            vp = getattr(obj, "ViewObject", None) if obj is not None else None
            live = _angle_of(vp) if vp is not None else None
        out.append((doc, name, exact, live))
    return out


def coarse_left(doc_name=None):
    return [(d, n, e, live) for d, n, e, live in owed(doc_name)
            if live is not None and abs(live - e) > 1e-9]


def ladder_holders(doc):
    values = _qualities(doc)
    quality = display_mesh.document_quality(values)
    if quality is None:
        return []
    return [(name, value) for name, value in sorted(values.items())
            if display_mesh.is_ladder_value(value) and value > quality + 1e-9]


def _qualities(doc):
    values = {}
    for obj in doc.Objects:
        vp = getattr(obj, "ViewObject", None)
        if vp is None:
            continue
        try:
            if "AngularDeflection" not in vp.PropertiesList:
                continue
        except Exception:
            continue
        exact = _owed.get((doc.Name, obj.Name))
        value = exact if exact is not None else _angle_of(vp)
        if value is not None:
            values[obj.Name] = float(value)
    return values


def restore_all(doc_name, why=""):
    restored = 0
    session = _sessions.get(doc_name)
    if session is not None:
        try:
            restored += session.finish_stage_one()
        except Exception as exc:
            _log("%s: the debts were not paid through the session (%s)" % (doc_name, exc))

    doc = _document(doc_name)
    if doc is not None:
        for key in [k for k in _owed if k[0] == doc_name]:
            exact = _owed[key]
            obj = doc.getObject(key[1])
            vp = getattr(obj, "ViewObject", None) if obj is not None else None
            if vp is None:
                _owed.pop(key, None)
                continue
            live = _angle_of(vp)
            if live is not None and abs(live - exact) <= 1e-9:
                _owed.pop(key, None)
                continue
            if quiet_set(vp, "AngularDeflection", exact):
                live = _angle_of(vp)
                if live is not None and abs(live - exact) <= 1e-9:
                    _owed.pop(key, None)
                    restored += 1
    if restored and why:
        _log("%s: %d display quality value(s) put back (%s)" % (doc_name, restored, why))
    return restored


def repair(doc, why="open", mark_modified=False):
    session = _sessions.get(doc.Name)
    values = _qualities(doc)

    def cost_of(name):
        obj = doc.getObject(name)
        try:
            shape = obj.Shape
        except Exception:
            return None
        if shape is None or shape.isNull():
            return None
        return display_mesh.shape_cost(shape)

    plan = display_mesh.repair_plan(values, cost_of, budget_s(), triangle_budget())
    plan["restored"] = []
    if not plan["repair"]:
        if session is not None:
            session.repaired = plan
        return plan
    session = _session(doc.Name)
    quality = plan["quality"]
    for name, live, _cost in plan["repair"]:
        obj = doc.getObject(name)
        vp = getattr(obj, "ViewObject", None) if obj is not None else None
        if vp is None:
            continue
        session.adopt(vp, obj, quality, "repair")
    session.finish_stage_one(doc)
    for name, live, _cost in plan["repair"]:
        part = session.parts.get(name)
        if part is not None and part.restored:
            plan["restored"].append((name, live, quality))
    session.repaired = plan
    if plan["restored"]:
        _say("%s: %d view provider(s) held a coarse display quality left by an earlier session "
             "(%s) and were given the document's own %.4g deg back: %s"
             % (doc.Name, len(plan["restored"]), why,
                quality, ", ".join(sorted(n for n, _l, _q in plan["restored"]))))
        if mark_modified:
            try:
                import FreeCADGui as Gui
                Gui.getDocument(doc.Name).Modified = True
            except Exception as exc:
                _log("the document was not marked modified (%s)" % exc)
        if not opening(doc.Name):
            _later(lambda name=doc.Name: start(name))
    return plan


def start(doc_name, env=None):
    session = _sessions.get(doc_name)
    if session is None or not enabled():
        return None
    if doc_name not in App.listDocuments():
        return None
    if session.job is not None and not session.job.finished:
        return session
    if _busy_elsewhere(doc_name):
        if doc_name not in _waiting:
            _waiting.append(doc_name)
        return session
    doc = App.getDocument(doc_name)
    try:
        session.start_stage_two(doc, env=env)
    except Exception as exc:
        _log("the refinement of %s did not start (%s)" % (doc_name, exc))
    return session


_waiting = []


def _busy_elsewhere(doc_name):
    for name, other in list(_sessions.items()):
        if name != doc_name and other.job is not None and not getattr(other.job, "finished", False):
            return True
    return False


def _start_waiting():
    while _waiting and not _busy_elsewhere(None):
        name = _waiting.pop(0)
        session = _sessions.get(name)
        if session is None:
            continue
        start(name)
        if session.job is not None and not getattr(session.job, "finished", False):
            break


def session(doc_name):
    return _sessions.get(doc_name)


def last_session():
    return _last[0]


def sessions():
    return dict(_sessions)


def forget(doc_name):
    session = _sessions.pop(doc_name, None)
    if session is not None:
        session.cancel("forgotten")
    return session


def install():
    global _hook, _app_hook
    if not App.GuiUp:
        return None
    import FreeCADGui as Gui
    if _hook is None:
        _hook = _GuiHook()
        main_thread.add_gui_observer(_hook)
    if _app_hook is None:
        _app_hook = _AppHook()
        main_thread.add_app_observer(_app_hook)
    _log("watching opens")
    return _hook


def uninstall():
    global _hook, _app_hook
    for name in list(_sessions):
        forget(name)
    _seen.clear()
    _owed.clear()
    _opening.clear()
    _stand_ins.clear()
    _switching.clear()
    if _hook is not None:
        try:
            import FreeCADGui as Gui
            main_thread.remove_gui_observer(_hook)
        except Exception:
            pass
        _hook = None
    if _app_hook is not None:
        try:
            main_thread.remove_app_observer(_app_hook)
        except Exception:
            pass
        _app_hook = None


def installed():
    return _hook is not None
