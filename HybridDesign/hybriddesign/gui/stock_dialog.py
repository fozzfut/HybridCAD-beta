# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""FreeCAD's own dialog of a feature - Hole, patterns, Draft, Loft, Sweep, ... - closed after a look at it."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import kernel_gate, main_thread
from hybriddesign.gui import edit_guard, occurrence_only, undo_state
from hybriddesign.gui.provider_object import provider_object


FEATURE = "PartDesignGui::TaskPreviewParameters"

OTHERS = ("PartDesignGui::TaskBooleanParameters",)

_observers = [None, None]
_watch = [None]
_placed = {}
STATS = {"cancelled": 0, "computed": 0}


def _fields(widgets):
    from PySide import QtWidgets
    shown = []
    for widget in widgets:
        if widget.metaObject().className() == FEATURE:
            continue
        for w in widget.findChildren(QtWidgets.QWidget):
            if isinstance(w, QtWidgets.QComboBox):
                shown.append((w.currentIndex(), w.currentText()))
            elif isinstance(w, (QtWidgets.QAbstractSpinBox, QtWidgets.QLineEdit)):
                shown.append(w.text())
            elif isinstance(w, QtWidgets.QAbstractButton) and w.isCheckable():
                shown.append(w.isChecked())
            elif isinstance(w, QtWidgets.QListWidget):
                shown.append([w.item(i).text() for i in range(w.count())])
    return shown


def _button_box(window):
    from PySide import QtWidgets
    from hybriddesign.gui.commands import TASK_BUTTONS_PARENT
    for box in window.findChildren(QtWidgets.QDialogButtonBox):
        if box.isVisible() and box.parentWidget().metaObject().className() == TASK_BUTTONS_PARENT:
            return box
    return None


class _Watch(object):
    def __init__(self, obj, widgets, box, window, attachment):
        from PySide import QtWidgets
        self.obj, self.widgets, self.box, self.attachment = obj, widgets, box, attachment
        self.window = window
        self.held = self.passing = False
        self.new = occurrence_only.made_by_stock_tool(obj)
        self.fields = _fields(widgets)
        self.shown = dict((o.Name, o.Visibility) for o in obj.Document.Objects)
        self.doc_name = obj.Document.Name
        self.before = [] if obj.Name in undo_state.made_in_step(obj.Document) else [
            n for n in undo_state.shown_before_step(obj.Document) if self._of_the_body(obj.Document.getObject(n))]
        self.cancel = box.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.ok = box.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)

        self.ok.pressed.connect(self.pressed)
        self.ok.released.connect(self.released)
        self.ok.clicked.connect(self.clicked)
        widgets[0].destroyed.connect(lambda *_args: self.closed())

    def unchanged(self):
        if self.new or not self.obj.isValid() or _fields(self.widgets) != self.fields:
            return False
        changed = undo_state.changed_in_step(self.obj.Document)
        return changed is not None and not changed

    def pressed(self):
        if self.passing:
            return
        try:
            self.held = self.attachment or self.unchanged()
            self.box.blockSignals(self.held)
        except Exception as exc:
            App.Console.PrintLog("[HD] whether the dialog was changed is not known, OK is FreeCAD's: %s\n" % exc)

    def released(self):
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, self.box, lambda: self.box.blockSignals(False))

    def clicked(self):
        if self.passing or not self.held:
            return
        self.held = False
        self.box.blockSignals(False)
        if self.attachment and not self.unchanged():
            self.compute()
        else:
            self.leave()

    def compute(self):
        doc, name = self.obj.Document, self.obj.Name
        with kernel_gate.operation():
            doc.recompute()
        STATS["computed"] += 1
        self.passing = True
        try:
            self.ok.click()
        finally:
            self.passing = False
        if not doc.HasPendingTransaction:
            undo_state.is_computed(doc, name)

    def leave(self):
        doc, name = self.obj.Document, self.obj.Name
        now = dict((o.Name, o.Visibility) for o in doc.Objects)
        looked_at = [n for n in now if now[n] != self.shown.get(n) and not self._of_the_body(doc.getObject(n))]
        STATS["cancelled"] += 1
        self.cancel.click()
        for n in looked_at:
            doc.getObject(n).Visibility = now[n]
        App.Console.PrintLog("[HD] %s.%s: OK with nothing changed\n" % (doc.Name, name))

    def closed(self):
        from PySide import QtCore
        if _watch[0] is self:
            _watch[0] = None
        QtCore.QTimer.singleShot(0, self.show_again)

    def show_again(self):
        doc = App.listDocuments().get(self.doc_name)
        for obj in [doc.getObject(n) for n in self.before] if doc is not None else []:
            if obj is not None and not obj.Visibility:
                obj.Visibility = True

    def _of_the_body(self, other):
        body = self.obj.getParentGeoFeatureGroup()
        return other.isDerivedFrom("PartDesign::Feature") and other.getParentGeoFeatureGroup() == body


def _arm(obj, widgets):
    from PySide import QtWidgets
    try:
        kinds = set(w.metaObject().className() for w in widgets)
        attachment = bool(kinds & set(edit_guard.ATTACHMENTS))
        if not attachment and FEATURE not in kinds or kinds & set(OTHERS):
            return
        window = Gui.getMainWindow()
        box = _button_box(window)
        if box is None or box.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel) is None:
            return
        _watch[0] = _Watch(obj, widgets, box, window, attachment)
    except Exception as exc:
        App.Console.PrintLog("[HD] the dialog's OK is FreeCAD's: %s\n" % exc)


def _arm_placed():
    placed = dict(_placed)
    _placed.clear()
    if kernel_gate.busy():
        return
    dialog = Gui.Control.activeTaskDialog()
    widgets = dialog.getDialogContent() if dialog is not None else []
    if not any(w.metaObject().className() in edit_guard.ATTACHMENTS for w in widgets):
        return
    for (doc_name, name), (marked, placement) in placed.items():
        doc = App.listDocuments().get(doc_name)
        obj = doc.getObject(name) if doc is not None else None
        if obj is None:
            continue
        if not marked and not doc.HasPendingTransaction and obj.isValid() and obj.Placement.isSame(placement, 1e-9):
            obj.purgeTouched()
        if _watch[0] is None and len(placed) == 1:
            _arm(obj, widgets)


class _GuiObserver(object):
    def slotInEdit(self, vobj):
        from PySide import QtCore
        _watch[0] = None

        def begun():
            obj = provider_object(vobj)
            _arm(obj, edit_guard.dialog_of(obj))
        QtCore.QTimer.singleShot(0, begun)


class _AppObserver(object):
    HD_COPY_SLOTS = {"slotBeforeChangeObject": main_thread.COPY_SKIP}

    def slotBeforeChangeObject(self, obj, prop):
        if prop != "Placement" or (obj.Document.Name, obj.Name) in _placed \
                or not obj.hasExtension("Part::AttachExtension"):
            return
        if not _placed:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, _arm_placed)
        _placed[obj.Document.Name, obj.Name] = ("Touched" in obj.State, obj.Placement)


def start():
    if _observers[0] is None:
        _observers[:] = _GuiObserver(), _AppObserver()
        main_thread.add_gui_observer(_observers[0])
        main_thread.add_app_observer(_observers[1])


def stop():
    if _observers[0] is not None:
        main_thread.remove_gui_observer(_observers[0])
        main_thread.remove_app_observer(_observers[1])
        _observers[:] = None, None
        _watch[0] = None
