# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The action journal of the review box: the last ~300 things the user did, for a remark to carry (review_box.Journal)."""
import functools

import FreeCAD as App

from hybriddesign import main_thread, review_box

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PROPERTY = "hdReviewJournal"
JOURNAL = review_box.Journal(300)
_state = {"doc": None, "sel": None, "connected": 0, "wb": None}


def journal():
    return JOURNAL


def note_command(name, source="hd"):
    try:
        JOURNAL.command(name, source)
    except Exception:
        pass


def _hd_own(doc):
    try:
        if bool(getattr(doc, "Temporary", False)):
            return True
        from hybriddesign.gui import prepared
        return bool(prepared.hidden_copy(doc))
    except Exception:
        return False


def _add(kind, doc, **fields):
    if _hd_own(doc):
        JOURNAL.add("hd-internal", signal=kind, doc=doc.Name, **fields)
    else:
        JOURNAL.add(kind, doc=doc.Name, **fields)


class _DocObserver(object):
    def slotCreatedDocument(self, doc):
        _add("document", doc, what="created", label=doc.Label, file=doc.FileName)

    def slotDeletedDocument(self, doc):
        _add("document", doc, what="closed", label=doc.Label)

    def slotActivateDocument(self, doc):
        _add("document", doc, what="activated")

    def slotFinishSaveDocument(self, doc, path):
        _add("document", doc, what="saved", file=path)

    def slotUndoDocument(self, doc):
        names = list(getattr(doc, "RedoNames", []) or [])
        _add("undo", doc, step=names[0] if names else "")

    def slotRedoDocument(self, doc):
        names = list(getattr(doc, "UndoNames", []) or [])
        _add("redo", doc, step=names[0] if names else "")

    def slotOpenTransaction(self, doc, name):
        _add("transaction", doc, what="open", step=name)

    def slotCommitTransaction(self, doc):
        _add("transaction", doc, what="commit")

    def slotAbortTransaction(self, doc):
        _add("transaction", doc, what="abort")


class _SelObserver(object):
    def addSelection(self, doc, obj, sub, pnt):
        point = None
        try:
            if pnt and any(pnt):
                point = [round(float(x), 4) for x in pnt]
        except Exception:
            point = None
        JOURNAL.add("selection", what="add", doc=doc, obj=obj, sub=sub, point=point)

    def clearSelection(self, doc):
        JOURNAL.add("selection", what="clear", doc=doc)


def _on_action(name, *_args):
    if name.startswith("HD_Review"):
        return
    JOURNAL.command(name, "action")


def connect_actions():
    try:
        import FreeCADGui as Gui
        from PySide import QtGui
        try:
            action_type = QtGui.QAction
        except AttributeError:
            from PySide import QtWidgets
            action_type = QtWidgets.QAction
        mw = Gui.getMainWindow()
    except Exception:
        return 0
    new = 0
    for action in mw.findChildren(action_type):
        try:
            name = action.objectName()
            if not name or action.property(PROPERTY):
                continue
            action.setProperty(PROPERTY, True)
            action.triggered.connect(functools.partial(_on_action, name))
            new += 1
        except RuntimeError:
            continue
    _state["connected"] += new
    return new


def _on_workbench(name):
    JOURNAL.add("workbench", name=name)
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, connect_actions)
    except Exception:
        pass


def enabled():
    return App.ParamGet(PREF).GetBool("ReviewJournal", True)


def install():
    if _state["doc"] is not None or not enabled():
        return
    obs = _DocObserver()
    main_thread.add_app_observer(obs)
    _state["doc"] = obs
    try:
        import FreeCADGui as Gui
        sel = _SelObserver()
        Gui.Selection.addObserver(sel, 0)
        _state["sel"] = sel
    except Exception as exc:
        App.Console.PrintLog("[HD] review journal: no selection observer: %s\n" % exc)
    try:
        import FreeCADGui as Gui
        mw = Gui.getMainWindow()
        mw.workbenchActivated.connect(_on_workbench)
        _state["wb"] = mw
    except Exception as exc:
        App.Console.PrintLog("[HD] review journal: workbench switches not followed: %s\n" % exc)
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, connect_actions)
    except Exception as exc:
        App.Console.PrintLog("[HD] review journal: actions not connected: %s\n" % exc)
    JOURNAL.add("session", what="journal started", session=review_box.SESSION_ID)


def uninstall():
    if _state["doc"] is not None:
        main_thread.remove_app_observer(_state["doc"])
        _state["doc"] = None
    if _state["sel"] is not None:
        try:
            import FreeCADGui as Gui
            Gui.Selection.removeObserver(_state["sel"])
        except Exception:
            pass
        _state["sel"] = None
    if _state["wb"] is not None:
        try:
            _state["wb"].workbenchActivated.disconnect(_on_workbench)
        except Exception:
            pass
        _state["wb"] = None


def installed():
    return _state["doc"] is not None
