# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""After any recompute: a feature HD built on a face whose name FreeCAD lost is linked to it again, or said once."""
import sys

import FreeCAD as App

from hybriddesign import joint_import, main_thread
from hybriddesign.ops import followed_expressions, joint_facing, riding

STEP = "HD Follow face"
BUSY_RETRY_MS = 250

_hook = None


class _Watch(object):
    HD_COPY_SLOTS = {"slotRecomputedDocument": main_thread.COPY_SKIP, "slotChangedObject": main_thread.COPY_SKIP,
                     "slotRecomputedObject": main_thread.COPY_SKIP, "slotBeforeChangeObject": main_thread.COPY_SKIP,
                     "slotBeforeRecomputeDocument": main_thread.COPY_SKIP, "slotDeletedObject": main_thread.COPY_SKIP}

    def slotBeforeChangeObject(self, obj, prop):
        if prop == "Placement":
            riding.before_change(obj)
        elif prop == "Shape":
            from hybriddesign.ops import face_follow
            try:
                face_follow.before_change(obj)
            except Exception as exc:
                App.Console.PrintLog("[HD] %s: what stands on it was not remembered: %s\n" % (obj.Name, exc))

    def slotBeforeRecomputeDocument(self, doc):
        from hybriddesign.ops import element_names
        try:
            element_names.name_saved(doc)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: what it was saved with got no names: %s\n" % (doc.Label, exc))
        followed_expressions.settle(doc)
        riding.before_recompute(doc)

    def slotOpenTransaction(self, doc, name):
        riding.step_opened(doc, name)

    def slotBeforeCloseTransaction(self, abort):
        riding.step_closing(abort)

    def slotRecomputedObject(self, obj):
        try:
            self.fresh.add((obj.Document.Name, obj.Name))
        except Exception:
            pass
        riding.solved(obj)

    def slotChangedObject(self, obj, prop):
        if prop == "Placement":
            riding.changed(obj)
        followed_expressions.changed(obj, prop)
        if prop != "Shape":
            return
        from hybriddesign.ops import face_follow, geometry, new_base
        geometry.forget_kept(obj)
        new_base.base_built(obj)
        try:
            followed_expressions.follow_now(obj)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: the expressions that read it were not looked at: %s\n" % (obj.Name, exc))
        if not face_follow.readers_of(obj):
            return
        joint_import.prepare()
        face_follow.follow_now(obj)

    def __init__(self):
        self.posted = set()
        self.said = set()
        self.fresh = set()

    def slotRecomputedDocument(self, doc):
        try:
            name = doc.Name
        except Exception:
            return
        riding.recomputed(doc)
        joint_facing.recomputed(doc)
        followed_expressions.remember(doc)
        from hybriddesign.ops import broken, face_follow
        broken.remember(doc)
        fresh = [k for k in self.fresh if k[0] == name]
        with face_follow.one_look():
            for key in fresh:
                self.fresh.discard(key)
                obj = doc.getObject(key[1])
                if obj is None:
                    continue
                try:
                    face_follow.after_recompute(obj)
                except Exception as exc:
                    App.Console.PrintLog("[HD] %s: its elements were not remembered: %s\n" % (key[1], exc))
        if name in self.posted:
            return
        try:
            if not face_follow.registered(doc):
                return
        except Exception:
            return
        self.posted.add(name)
        _later(lambda n=name: self.run(n))

    def slotDeletedObject(self, obj):
        joints = sys.modules.get("hybriddesign.ops.joints")
        if joints is not None:
            joints.object_left(obj.Document.Name)

    def slotDeletedDocument(self, doc):
        try:
            name = doc.Name
        except Exception:
            return
        self.posted.discard(name)
        riding.forget(name)
        joint_facing.forget_document(name)
        from hybriddesign.ops import broken, face_follow
        broken.forget(name)
        face_follow.forget_document(name)

    def run(self, name):
        doc = App.listDocuments().get(name)
        if doc is None:
            self.posted.discard(name)
            return None
        from hybriddesign.gui import sketch_repair
        if sketch_repair.busy(doc):
            _later(lambda n=name: self.run(n), BUSY_RETRY_MS)
            return None
        self.posted.discard(name)
        from hybriddesign.ops import broken, face_follow
        lost = [f for f in face_follow.registered(doc) if broken.is_broken(f) and face_follow.lost_links(f)]
        if not lost:
            return None
        doc.openTransaction(STEP)
        try:
            found, missing = face_follow.follow_all(lost)
        except Exception as exc:
            doc.abortTransaction()
            App.Console.PrintLog("[HD] %s: the lost faces were not looked for: %s\n" % (doc.Label, exc))
            return None
        if found:
            doc.commitTransaction()
        else:
            doc.abortTransaction()
        for answer in missing:
            key = (name, answer.feature.Name, answer.lost, answer.why)
            if key in self.said:
                continue
            self.said.add(key)
            App.Console.PrintError("[HD] %s (%s)\n" % (answer.sentence(), answer.hint()))
        return found, missing


_idle = {"timer": None}
PAUSE_S = 0.3


def remember_when_idle():
    from hybriddesign.ops import face_follow
    if _idle["timer"] is not None or not face_follow.pending():
        return
    from PySide import QtCore
    timer = QtCore.QTimer()
    timer.setInterval(40)

    def tick():
        try:
            from hybriddesign import main_thread as mt
            if mt.restore_running() or App.isRestoring():
                return
            import FreeCADGui as Gui
            if Gui.Control.activeDialog():
                return
            from hybriddesign.gui import prepared
            if prepared._idle_s() < PAUSE_S:
                return
        except Exception:
            pass
        try:
            left = face_follow.remember_some(8.0)
        except Exception as exc:
            App.Console.PrintLog("[HD] stable references: the idle pass stopped: %s\n" % exc)
            left = 0
        if not left:
            timer.stop()
            _idle["timer"] = None

    timer.timeout.connect(tick)
    timer.start()
    _idle["timer"] = timer


def _later(fn, ms=0):
    from PySide import QtCore
    QtCore.QTimer.singleShot(ms, fn)


def install():
    global _hook
    if _hook is None:
        _hook = _Watch()
        main_thread.add_app_observer(_hook)
        joint_import.install()
    return _hook


def uninstall():
    global _hook
    if _hook is not None:
        try:
            main_thread.remove_app_observer(_hook)
        except Exception as exc:
            App.Console.PrintLog("[HD] face watch not removed: %s\n" % exc)
        _hook = None
