# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""On open: sketches an older HybridDesign left on a broken plane reference are put back on their plane."""
import os

import FreeCAD as App

from hybriddesign import main_thread

BUSY_RETRY_MS = 250

_hook = None


def _later(fn, ms=0):
    from PySide import QtCore
    QtCore.QTimer.singleShot(ms, fn)


def busy(doc):
    try:
        if App.isRestoring() or doc.Restoring or main_thread.restore_running():
            return "a document is being restored"
        if getattr(doc, "Recomputing", False):
            return "the document is recomputing"
        if getattr(doc, "Transacting", False):
            return "an undo or redo is running"
        if doc.HasPendingTransaction or App.getActiveTransaction() is not None:
            return "a transaction is open"
    except Exception as exc:
        return "its state cannot be read (%s)" % exc
    try:
        import FreeCADGui as Gui
        if Gui.Control.activeDialog():
            return "a task dialog is open"
    except Exception as exc:
        return "the task view cannot be read (%s)" % exc
    return ""


def file_key(doc):
    path = getattr(doc, "FileName", "") or ""
    return (os.path.normcase(os.path.abspath(path)) if path else "<unsaved %s>" % doc.Name,
            str(getattr(doc, "LastModifiedDate", "") or ""))


class _Opener(object):
    def __init__(self):
        self.partial = set()
        self.waiting = set()
        self.undo_at_open = {}
        self.said = {}

    def copy_restored(self, doc):
        kind = main_thread.restored_kind()
        if kind == main_thread.COPY or getattr(doc, "Temporary", False):
            return
        name = doc.Name
        self.undo_at_open[name] = doc.UndoCount
        if kind == main_thread.HD_OPEN:
            App.Console.PrintLog("[HD] %s was opened by an operation of HybridDesign: its sketches on planes are "
                                 "checked when you activate it\n" % doc.Label)
            self.partial.add(name)
            return
        _later(lambda n=name: self.run(n))

    def slotActivateDocument(self, doc):
        try:
            name = doc.Name
        except Exception:
            return
        if name in self.partial:
            _later(lambda n=name: self.run(n))

    def slotDeletedDocument(self, doc):
        try:
            name = doc.Name
        except Exception:
            return
        self.partial.discard(name)
        self.waiting.discard(name)
        self.undo_at_open.pop(name, None)

    @staticmethod
    def report_joined(doc, said):
        try:
            from hybriddesign.ops import broken, face_follow
            broken.remember(doc)
            face_follow.register_document(doc)
            from hybriddesign.gui import face_watch
            face_watch.remember_when_idle()
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: the faces its Extrudes keep are not looked after: %s\n" % (doc.Label, exc))
        try:
            from hybriddesign.ops import absorbed
            text = absorbed.joined_report(doc)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: its joined bodies were not looked at: %s\n" % (doc.Label, exc))
            return
        if not text or ("joined", text) in said:
            return
        said.add(("joined", text))

        App.Console.PrintMessage("[HD] %s\n" % text)

    @staticmethod
    def update_joints(doc):
        try:
            from hybriddesign.gui import agent_lock, status
            from hybriddesign.ops import joints_outdated
            if agent_lock.held(doc):
                return
            done, wrong = joints_outdated.update(doc)
            if done:
                App.Console.PrintMessage("[HD] %s\n" % done)
            if wrong:
                App.Console.PrintWarning("[HD] %s\n" % wrong)
            if done or wrong:
                status.show(wrong or done)
        except Exception as exc:
            App.Console.PrintWarning("[HD] %s: its joints were not checked: %s\n" % (doc.Label, exc))

    def run(self, name):
        doc = App.listDocuments().get(name)
        if doc is None:
            self.partial.discard(name)
            self.waiting.discard(name)
            self.undo_at_open.pop(name, None)
            return None
        if doc.Partial:
            if name not in self.partial:
                App.Console.PrintLog("[HD] %s is partly loaded: its sketches on planes are checked once it is loaded "
                                     "fully\n" % doc.Label)
            self.partial.add(name)
            return None
        self.partial.discard(name)
        why = busy(doc)
        if why:
            if name not in self.waiting:
                App.Console.PrintLog("[HD] %s: the check of its sketches on planes waits (%s)\n" % (doc.Label, why))
            self.waiting.add(name)
            _later(lambda n=name: self.run(n), BUSY_RETRY_MS)
            return None
        self.waiting.discard(name)
        steps = max(0, doc.UndoCount - self.undo_at_open.pop(name, doc.UndoCount))
        said = self.said.setdefault(file_key(doc), set())
        self.report_joined(doc, said)
        try:
            from hybriddesign.ops import external
            external.tuck_document_sources(doc)
        except Exception as exc:
            App.Console.PrintWarning("[HD] %s: its source shapes were not put into a folder: %s\n" % (doc.Label, exc))
        try:
            from hybriddesign.gui import joint_views
            joint_views.repair(doc)
        except Exception as exc:
            App.Console.PrintWarning("[HD] %s: the views of its joints were not checked: %s\n" % (doc.Label, exc))
        self.update_joints(doc)
        from hybriddesign.ops import sketch as sketch_ops
        try:
            return sketch_ops.repair_plane_sketches(doc, said=said, steps_since_open=steps)
        except Exception as exc:
            App.Console.PrintWarning("[HD] %s: the sketches on planes could not be repaired: %s\n" % (doc.Label, exc))
            return None


def install():
    global _hook
    if _hook is None:
        _hook = _Opener()
        main_thread.add_app_observer(_hook)
    return _hook


def uninstall():
    global _hook
    if _hook is not None:
        try:
            main_thread.remove_app_observer(_hook)
        except Exception as exc:
            App.Console.PrintLog("[HD] sketch repair observer not removed: %s\n" % exc)
        _hook = None
