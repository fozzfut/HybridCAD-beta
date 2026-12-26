# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A value typed in FreeCAD's property panel for an object of ANOTHER file is an operation like any other: one Undo in the assembly, and only the place picked changed."""
import FreeCAD as App

from hybriddesign import main_thread

try:
    import FreeCADGui as Gui
except ImportError:
    Gui = None

PANEL = "Gui::PropertyEditor::PropertyEditor"
POLL_MS = 150

NAMES = ("Label", "Label2", "Visibility")
STATS = {"steps": 0}
_state = {"app": None, "observer": None, "panel": None, "timer": None, "tx": None, "what": None}


def _log(text):
    App.Console.PrintLog("[HD] property panel: %s\n" % text)


def _panel_of(widget):
    from hybriddesign.gui import qtclass
    for _ in range(6):
        if widget is None:
            return None
        if qtclass.class_name(widget) == PANEL:
            return widget
        widget = widget.parentWidget()
    return None


def _focus_moved(_old, new):
    try:
        panel = _panel_of(new)
        if panel is None:
            return
        _state["panel"] = panel
        if _state["observer"] is None:
            _state["observer"] = _Changes()
            main_thread.add_app_observer(_state["observer"])
            _state["timer"].start()
    except Exception as exc:
        _log("the focus was not followed (%s)" % exc)


class _Changes(object):
    HD_COPY_SLOTS = {"slotBeforeChangeObject": main_thread.COPY_SKIP}

    def slotBeforeChangeObject(self, obj, prop):
        if _state["tx"] is None and obj.Document is not App.ActiveDocument:
            _begin(obj, prop)


def _editing():
    from PySide import QtWidgets
    try:
        return any(w.isVisible() for w in _state["panel"].viewport().findChildren(QtWidgets.QWidget))
    except (RuntimeError, AttributeError):
        return False


def _places(obj):
    from hybriddesign.gui import commands, occurrence_only
    found = []
    for doc_name, name, path in commands._selection_paths():
        root = App.getDocument(doc_name).getObject(name)
        shown = root.getSubObject(path, retType=1) if path else root
        if shown is None or (shown is not obj and shown.getLinkedObject(True) is not obj):
            continue
        prefix = occurrence_only.entry_path(root, path, obj.Document)
        if prefix is not None and (root, prefix) not in found:
            found.append((root, prefix))
    return found


def _begin(obj, prop):
    from hybriddesign.gui import context_gui, occurrence_only
    from hybriddesign.ops import context
    part, view = obj.Document, App.ActiveDocument
    try:
        if view is None or part.getBookedTransactionID() or part.HasPendingTransaction or not _editing():
            return
        places = _places(obj)
        if not places:
            return
        tx = context_gui.Transaction(part, "Edit %s.%s" % (obj.Label, prop), view_doc=view)
        if prop not in NAMES:
            if len(places) == 1:
                tx.occurrence = places[0] + (context.body_of(obj),)
            else:
                occurrence_only.say_reach(obj)
        tx.begin()
        _state["tx"], _state["what"] = tx, (obj.Name, prop)
        STATS["steps"] += 1
    except Exception as exc:
        App.Console.PrintWarning("[HD] %s of %s: no Undo step was opened in %s (%s)\n"
                                 % (prop, obj.Label, part.Label, exc))


def finish():
    tx, _state["tx"] = _state["tx"], None
    if tx is None:
        return
    try:
        tx.doc.Name
    except ReferenceError:
        return
    from hybriddesign.gui import commands
    paths = commands._selection_paths()
    try:
        if tx.doc.Partial:
            tx = _in_full_file(tx)
        if tx.doc.isTouched():
            tx.doc.recompute()
        if tx.commit() is False:
            return
    except Exception as exc:
        tx.abort()
        commands.report_error(exc)
        return
    if tx.moved:
        Gui.Selection.clearSelection()
        commands._restore_selection(paths)


def _in_full_file(tx):
    from hybriddesign.gui import context_gui, linked
    from hybriddesign.ops import context
    part, view = tx.doc, tx.view_doc
    name, prop = _state["what"]
    value = getattr(part.getObject(name), prop)
    doc_name, place = part.Name, tx.occurrence
    tx.abort()
    linked.reload_full(part, view)
    part = App.getDocument(doc_name)
    obj = part.getObject(name)
    again = context_gui.Transaction(part, tx.name, view_doc=view)
    if place is not None:
        again.occurrence = (place[0], place[1], context.body_of(obj))
    again.begin()
    setattr(obj, prop, value)
    return again


def _poll():
    from PySide import QtWidgets
    try:
        if _editing() or any(d.Recomputing for d in App.listDocuments().values()):
            return
        finish()
        if _panel_of(QtWidgets.QApplication.focusWidget()) is None:
            _rest()
    except Exception as exc:
        _log("the step was not closed (%s)" % exc)


def _rest():
    observer, _state["observer"] = _state["observer"], None
    if observer is not None:
        main_thread.remove_app_observer(observer)
    if _state["timer"] is not None:
        _state["timer"].stop()
    _state["panel"] = None


def start():
    if Gui is None or _state["app"] is not None:
        return
    from PySide import QtCore, QtWidgets
    _state["app"] = QtWidgets.QApplication.instance()
    timer = _state["timer"] = QtCore.QTimer()
    timer.setInterval(POLL_MS)
    timer.timeout.connect(_poll)
    _state["app"].focusChanged.connect(_focus_moved)


def stop():
    app, _state["app"] = _state["app"], None
    if app is None:
        return
    try:
        app.focusChanged.disconnect(_focus_moved)
    except (RuntimeError, TypeError):
        pass
    finish()
    _rest()
