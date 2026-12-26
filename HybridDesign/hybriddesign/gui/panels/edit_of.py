# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of an operation on one that is there: what the Edit panels share (gui/edit_extrude.py opens them)."""
import importlib

import FreeCAD as App
from PySide import QtCore, QtWidgets

from hybriddesign.gui import selection
from hybriddesign.gui.panels import base
from hybriddesign.ops import coil, combine, draft, revolve_edit, stock_blend, visibility


KINDS = ((revolve_edit.read, "revolve_edit_panel"), (draft.read, "draft_edit_panel"), (combine.read, "combine_edit_panel"),
         (coil.read, "coil_edit_panel"), (stock_blend.read, "fillet_edit_panel"))


class EditOf(object):
    def __init__(self, ctx):
        self.feature, self._shown = ctx["edit_feature"], None
        self.edited = self.feature.Document.Name, self.feature.Name
        super().__init__(ctx)
        self._shown = visibility.roll_back(self.feature)

    def build(self, form):
        super().build(form)
        self.form.setWindowTitle("Edit %s" % self.feature.Label)

    def hide_rows(self, *widgets):
        for widget in widgets:
            widget.setVisible(False)
            if self.layout.labelForField(widget) is not None:
                self.layout.labelForField(widget).setVisible(False)

    def put(self, field, refs):
        field.items = [selection.Pick(obj, obj, element, element) for obj, element in refs if obj is not None]
        field.refresh()

    def broken_base(self, body):
        return ""

    def occurrence_applies(self):
        return True

    def _draw_as_it_was(self):
        shown, self._shown = self._shown, None
        if shown is not None:
            visibility.put_back(self.feature, shown)

    def cleanup(self):
        super().cleanup()
        self._draw_as_it_was()

    def apply(self):
        self._draw_as_it_was()
        self.open_step()
        try:
            self.change()
        except Exception:
            self.ctx["abort"]()
            self._shown = visibility.roll_back(self.feature)
            raise

    def form_values(self):
        out = {}
        for name, widget in vars(self).items():
            if hasattr(widget, "hd_value"):
                out[name] = widget.hd_value()
            elif isinstance(widget, QtWidgets.QAbstractButton):
                out[name] = widget.isChecked()
            elif hasattr(widget, "setCurrentIndex"):
                out[name] = widget.currentIndex()
        return out, [[(p.owner.Name, p.element or "") for p in field.items] for field in self.fields]

    def set_values(self, values):
        numbers, picks = values
        for field, held in zip(self.fields, picks):
            self.put(field, [(self.doc.getObject(name), element) for name, element in held])
        for name, value in numbers.items():
            widget = getattr(self, name)
            (widget.hd_set if hasattr(widget, "hd_value") else widget.setChecked if isinstance(widget, QtWidgets.QAbstractButton)
             else widget.setCurrentIndex)(value)

    def reopen_after(self, reason):
        edited, values = self.edited, self.form_values()
        QtCore.QTimer.singleShot(0, lambda: reopen(edited, values, reason))
        return True


def reopen(edited, values, reason):
    from hybriddesign.gui import edit_extrude
    doc = App.listDocuments().get(edited[0])
    feature = doc.getObject(edited[1]) if doc is not None else None
    if feature is None or not edit_extrude.edit(feature):
        App.Console.PrintLog("[HD] the Edit did not open again on %s\n" % edited[1])
        return False
    panel = base.active_panel()
    if not isinstance(panel, EditOf):
        return False
    panel.set_values(values)
    panel._reported_refusal = reason
    panel.set_status(reason, error=True)
    return True


def module_of(obj):
    return next((module for told, module in KINDS if told(obj) is not None), None)


def open(ctx):
    importlib.import_module("hybriddesign.gui.panels.%s" % module_of(ctx["edit_feature"])).open(ctx)
