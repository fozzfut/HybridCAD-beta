# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""An assembly follows the files of its parts."""
import FreeCAD as App

from hybriddesign import kernel_gate, main_thread
from hybriddesign.gui.provider_object import provider_object

_steps = {}
_followed = {}
_observers = [None, None]
STATS = {"in_step": 0, "on_return": 0}


def _in_edit(view):
    import FreeCADGui as Gui
    return provider_object(Gui.getDocument(view.Name).getInEdit())


def _compute(view, parts):
    from hybriddesign.gui import context_gui
    with kernel_gate.operation():
        for part in parts:
            context_gui.recompute_viewer(part)
    _followed.setdefault(view.Name, {}).update((part.Name, _steps.get(part.Name, 0)) for part in parts)


def in_the_step(view, part):
    try:
        if (view is not App.ActiveDocument or kernel_gate.busy()
                or getattr(_in_edit(view), "TypeId", "") == "Sketcher::SketchObject"):
            return
        _compute(view, [part])
        STATS["in_step"] += 1
    except Exception as exc:
        App.Console.PrintLog("[HD] %s was not computed after a step in %s: %s\n" % (view.Name, part.Name, exc))


def _returned(name):
    import FreeCADGui as Gui
    view = App.listDocuments().get(name)
    if view is None or view is not App.ActiveDocument or kernel_gate.busy() or Gui.Control.activeDialog():
        return
    seen = _followed.get(name, {})
    changed = [d for d in view.getDependentDocuments(False)
               if d is not view and _steps.get(d.Name, 0) > seen.get(d.Name, 0)]
    if changed and _in_edit(view) is None:
        _compute(view, changed)
        STATS["on_return"] += 1


class _Steps(object):
    def _changed(self, doc):
        _steps[doc.Name] = _steps.get(doc.Name, 0) + 1

    slotCommitTransaction = slotUndoDocument = slotRedoDocument = _changed

    def slotDeletedDocument(self, doc):
        _steps.pop(doc.Name, None)
        _followed.pop(doc.Name, None)


class _Tabs(object):
    def slotActivateDocument(self, gdoc):
        from PySide import QtCore
        if _steps:
            name = gdoc.Document.Name
            QtCore.QTimer.singleShot(0, lambda: _look(name))


def _look(name):
    try:
        _returned(name)
    except Exception as exc:
        App.Console.PrintLog("[HD] %s was not looked at when its tab came forward: %s\n" % (name, exc))


def start():
    if _observers[0] is None:
        _observers[:] = _Steps(), _Tabs()
        main_thread.add_app_observer(_observers[0])
        main_thread.add_gui_observer(_observers[1])


def stop():
    if _observers[0] is not None:
        main_thread.remove_app_observer(_observers[0])
        main_thread.remove_gui_observer(_observers[1])
        _observers[:] = None, None
    _steps.clear()
    _followed.clear()
