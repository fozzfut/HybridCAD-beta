# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Coarse while editing, exact when idle: the display mesh of a recompute is made cheap and put right after the hand has stopped."""
import os
import time

import FreeCAD as App
from hybriddesign import main_thread

from hybriddesign.ops import display_mesh
from hybriddesign.gui import mesh_nodes
from hybriddesign.gui.progressive import quiet_set, put_back, Lowered, QUIET_BITS
from hybriddesign.gui.provider_object import provider_object

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "CoarseEdit"
KEY_QUIET_MS = "CoarseEditQuietMs"
DEFAULT_QUIET_MS = 400
EDIT_BUDGET_S = display_mesh.CHEAP_S
INLINE_S = 0.5

TICK_MS = 16

_hook = None
_sessions = {}
stats = {"lowered": 0, "restored": 0, "stale": 0, "inline": 0, "deferred": 0, "worker": 0, "cancelled": 0}


def _log(text):
    App.Console.PrintLog("[HD] coarse edit: %s\n" % text)


def enabled():
    if os.environ.get("HD_COARSE_EDIT") == "0":
        return False
    return App.ParamGet(PARAM).GetBool(KEY, True)


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))
    return bool(on)


def quiet_ms():
    return max(50, App.ParamGet(PARAM).GetInt(KEY_QUIET_MS, DEFAULT_QUIET_MS))


def set_quiet_ms(ms):
    App.ParamGet(PARAM).SetInt(KEY_QUIET_MS, int(ms))


def chain(doc):
    out = {}
    for obj in doc.Objects:
        try:
            state = obj.State
        except Exception:
            continue
        if "Touched" not in state and "Invalid" not in state:
            continue
        out[obj.Name] = obj
        try:
            for dep in obj.InListRecursive:
                out[dep.Name] = dep
        except Exception:
            pass
    return list(out.values())


def candidate(obj):
    try:
        vp = obj.ViewObject
        if vp is None or "AngularDeflection" not in vp.PropertiesList or not vp.Visibility:
            return None
        if not mesh_nodes.draws_own(vp):
            return None
        return vp, float(vp.AngularDeflection)
    except Exception:
        return None


def _view(doc, name):
    obj = doc.getObject(name)
    return getattr(obj, "ViewObject", None) if obj is not None else None


def remesh(vp):
    obj = provider_object(vp)
    features = []
    for feature in getattr(obj, "Group", ()) if obj is not None else ():
        fvp = getattr(feature, "ViewObject", None)
        if fvp is None or "AngularDeflection" not in fvp.PropertiesList:
            continue
        features.append((fvp, float(fvp.AngularDeflection)))
    held = []
    try:
        for fvp, _value in features:
            for bit in QUIET_BITS:
                fvp.setPropertyStatus("AngularDeflection", bit)
                held.append((fvp, bit))
        started = time.perf_counter()
        vp.AngularDeflection = float(vp.AngularDeflection)
        ms = (time.perf_counter() - started) * 1000.0
        for fvp, value in features:
            fvp.AngularDeflection = value
    finally:
        for fvp, bit in reversed(held):
            fvp.setPropertyStatus("AngularDeflection", -bit)
    return ms


def temporary(doc):
    try:
        return bool(getattr(doc, "Temporary", False))
    except Exception:
        return False


def coarse_for(doc, shape, exact):
    if temporary(doc):
        if float(exact) >= display_mesh.MAX_COARSE_ANGLE:
            return 0.0, None
        return 0.0, display_mesh.MAX_COARSE_ANGLE
    cost = display_mesh.shape_cost(shape)
    return cost, display_mesh.coarse_angle(cost, exact, EDIT_BUDGET_S)


def has_view(doc_name):
    try:
        import FreeCADGui as Gui
        return Gui.getDocument(doc_name).ActiveView is not None
    except Exception:
        return False


class EditSession(object):
    def __init__(self, doc_name):
        self.doc_name = doc_name
        self.lowered = {}
        self.shapes = {}
        self.stale = {}
        self.queue = []
        self.idle = None
        self.tick = None
        self.last_recompute = None
        self.refined = []

    def lower_all(self, doc):
        self.cancel()
        n = 0
        for obj in chain(doc):
            found = candidate(obj)
            if found is None:
                continue
            vp, exact = found
            try:
                shape = obj.Shape
            except Exception:
                continue
            if shape is None or shape.isNull():
                continue
            cost, angle = coarse_for(doc, shape, exact)
            if angle is None:
                continue
            if not quiet_set(vp, "AngularDeflection", angle):
                continue
            box = shape.BoundBox
            part = Lowered(obj.Name, getattr(obj, "Label", obj.Name), exact, angle, cost,
                           box.DiagonalLength, (box.Center.x, box.Center.y, box.Center.z), "edit")
            self.lowered[obj.Name] = part
            self.shapes[obj.Name] = shape
            n += 1
        stats["lowered"] += n
        return n

    def restore_all(self, doc):
        n = 0
        new_stale = 0
        now = time.perf_counter()
        for name, part in list(self.lowered.items()):
            obj = doc.getObject(name)
            vp = getattr(obj, "ViewObject", None) if obj is not None else None
            if vp is not None:
                if put_back(vp, part, now):
                    n += 1

                try:
                    changed = not obj.Shape.isPartner(self.shapes[name])
                except Exception:
                    changed = True
                if changed and vp.Visibility:
                    new_stale += name not in self.stale
                    self.stale[name] = part
        self.lowered = {}
        self.shapes = {}
        stats["restored"] += n
        stats["stale"] += new_stale
        self.last_recompute = time.perf_counter()
        if self.stale and has_view(self.doc_name):
            self.arm()
        return n

    def arm(self):
        try:
            from PySide import QtCore
        except Exception:
            return False
        if self.idle is None:
            self.idle = QtCore.QTimer()
            self.idle.setSingleShot(True)
            self.idle.timeout.connect(self.start_refining)
        self.idle.start(quiet_ms())
        return True

    def start_refining(self):
        if not self.stale:
            return
        self.queue = self.order(list(self.stale))
        try:
            from PySide import QtCore
        except Exception:
            return
        if self.tick is None:
            self.tick = QtCore.QTimer()
            self.tick.setInterval(TICK_MS)
            self.tick.timeout.connect(self.refine_one)
        self.tick.start()

    def order(self, names):
        return sorted(names, key=lambda n: -self.stale[n].diagonal)

    def refine_one(self):
        if not self.queue:
            self.stop_tick()
            return
        if self.doc_name not in App.listDocuments():
            self.cancel()
            return
        doc = App.getDocument(self.doc_name)
        name = self.queue.pop(0)
        part = self.stale.pop(name, None)
        if part is None:
            return
        vp = _view(doc, name)
        if vp is None:
            return
        how = self.route(vp, part)
        if how == "worker":
            heavy = [(name, part)]
            for other in list(self.queue):
                p = self.stale.get(other)
                if p is not None and self.route(_view(doc, other), p) == "worker":
                    heavy.append((other, self.stale.pop(other)))
                    self.queue.remove(other)
            self.hand_to_worker(doc, heavy)
            return
        try:
            ms = remesh(vp)
        except Exception as exc:
            _log("%s was not meshed again (%s)" % (name, exc))
            return
        self.refined.append((name, how, ms))
        stats[how] += 1

    def route(self, vp, part):
        own = vp is not None and mesh_nodes.draws_own(vp)
        if own and display_mesh.predicted_seconds(part.cost, part.exact) > INLINE_S and self.worker_ok():
            return "worker"
        try:
            shown = bool(vp.Visibility)
        except Exception:
            shown = False
        return "inline" if own and shown else "deferred"

    @staticmethod
    def worker_ok():
        from hybriddesign.gui import progressive
        return progressive.enabled()

    def hand_to_worker(self, doc, parts):
        from hybriddesign.gui import progressive
        session = progressive._sessions.get(self.doc_name)
        if session is None:
            session = progressive.Refinement(self.doc_name)
            session.stage_one_done = True
            session.started = time.perf_counter()
            session.first_picture_at = session.started
            progressive._sessions[self.doc_name] = session
            progressive._last[0] = session
        for name, part in parts:
            part.refined = False
            part.attempts = 0
            session.parts[name] = part
            self.refined.append((name, "worker", None))
            stats["worker"] += 1
        progressive.start(self.doc_name)

    def stop_tick(self):
        if self.tick is not None:
            try:
                self.tick.stop()
            except Exception:
                pass

    @staticmethod
    def _active(timer):
        try:
            return timer is not None and timer.isActive()
        except Exception:
            return False

    def cancel(self):
        was_pending = bool(self.queue) or self._active(self.idle) or self._active(self.tick)
        if self.idle is not None:
            try:
                self.idle.stop()
            except Exception:
                pass
        self.stop_tick()
        if was_pending:
            stats["cancelled"] += 1
        self.queue = []

    def forget(self):
        self.cancel()
        stats["cancelled"] += len(self.stale)
        self.stale = {}

    def meshed_exactly(self, name):
        if name in self.stale and name not in self.lowered:
            self.stale.pop(name, None)
            if name in self.queue:
                self.queue.remove(name)
            return True
        return False

    def pending(self):
        return list(self.stale)


class _AppHook(object):
    HD_COPY_SLOTS = {"slotChangedObject": ("Shape",)}

    def slotBeforeRecomputeDocument(self, doc):
        if not enabled():
            return
        try:
            session = _sessions.get(doc.Name)
            if session is None:
                session = _sessions[doc.Name] = EditSession(doc.Name)
            session.lower_all(doc)
        except Exception as exc:
            _log("nothing lowered for %s (%s)" % (doc.Name, exc))

    def slotRecomputedDocument(self, doc):
        session = _sessions.get(doc.Name)
        if session is None:
            return
        try:
            if session.lowered:
                session.restore_all(doc)
            elif session.stale and has_view(session.doc_name):
                session.arm()
        except Exception as exc:
            _log("%s: the values were not all put back (%s)" % (doc.Name, exc))

    def slotDeletedDocument(self, doc):
        session = _sessions.pop(doc.Name, None)
        if session is not None:
            session.forget()

    def slotChangedObject(self, obj, prop):
        if prop != "Shape":
            return
        try:
            session = _sessions.get(obj.Document.Name)
        except Exception:
            return
        if session is not None:
            session.meshed_exactly(obj.Name)

    def slotDeletedObject(self, obj):
        try:
            session = _sessions.get(obj.Document.Name)
        except Exception:
            return
        if session is not None:
            session.lowered.pop(obj.Name, None)
            session.shapes.pop(obj.Name, None)
            session.stale.pop(obj.Name, None)


def session(doc_name):
    return _sessions.get(doc_name)


def restore_everything():
    for name, s in list(_sessions.items()):
        if s.lowered and name in App.listDocuments():
            s.restore_all(App.getDocument(name))
        s.forget()


def install():
    global _hook
    if not App.GuiUp:
        return None
    if _hook is None:
        _hook = _AppHook()
        main_thread.add_app_observer(_hook)
    return _hook


def uninstall():
    global _hook
    restore_everything()
    _sessions.clear()
    if _hook is not None:
        try:
            main_thread.remove_app_observer(_hook)
        except Exception:
            pass
        _hook = None


def installed():
    return _hook is not None
