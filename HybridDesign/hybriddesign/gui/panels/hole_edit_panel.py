# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Hole: the Hole panel on a hole that is there (ops/hole_edit.py, gui/edit_extrude.py)."""
import FreeCAD as App

from hybriddesign import HDError
from hybriddesign.gui.panels import base
from hybriddesign.gui.panels.hole_panel import THREAD_TYPES, HolePanel
from hybriddesign.ops import driven, hole, hole_edit, visibility

CHOICES = ("hole_type", "tap", "extent", "drill", "fit")
NUMBERS = ("diameter", "cb_dia", "cb_depth", "cs_dia", "cs_angle", "depth")


class HoleEditPanel(HolePanel):
    title = "Edit Hole"
    icon_name = "HD_Hole"

    def __init__(self, ctx):
        self.feature, self._shown = ctx["edit_feature"], None
        self.edited = self.feature.Document.Name, self.feature.Name
        super().__init__(ctx)
        self._shown = visibility.roll_back(self.feature)

    def build(self, form):
        super().build(form)
        self.form.setWindowTitle("Edit %s" % self.feature.Label)
        self._fill(hole_edit.values(self.feature))

    def _fill(self, was):
        h = self.feature
        self.hole_type.setCurrentIndex(1 if was["counterbore"] else 2 if was["countersink"] else 0)
        self.tap.setCurrentIndex(("simple", "clearance", "tapped").index(was["tap"]))
        if was["thread"]:
            self.thread_type.setCurrentIndex(THREAD_TYPES.index(was["thread"][0]))
            self.size.setCurrentText(self._called(was["thread"][1]))
        self.fit.setCurrentIndex(("normal", "close", "loose").index(was["fit"]))
        self.modeled.setChecked(was["model_thread"])
        self.extent.setCurrentIndex(1 if was["through"] else 0)
        self.drill.setCurrentIndex(0 if was["drill_point"] == "flat" else 1)
        if was["tap"] == "simple":
            self.diameter.hd_set(driven.now(h, "Diameter"))
        if not was["through"]:
            self.depth.hd_set(driven.now(h, "Depth"))
        if was["counterbore"]:
            self.cb_dia.hd_set(driven.now(h, "HoleCutDiameter"))
            self.cb_depth.hd_set(driven.now(h, "HoleCutDepth"))
        if was["countersink"]:
            self.cs_dia.hd_set(driven.now(h, "HoleCutDiameter"))
            self.cs_angle.hd_set(driven.now(h, "HoleCutCountersinkAngle"))

    def _called(self, size):
        for text in (self.size.itemText(i) for i in range(self.size.count())):
            try:
                if hole.pick_thread_size(self.feature, text) == size:
                    return text
            except HDError:
                continue
        return size

    def prefill(self, picks):
        self.set_active_field(None)

    def refresh_visibility(self, *args):
        super().refresh_visibility(*args)
        for widget in (self.placement, self.face, self.refs, self.offset1, self.offset2, self.points):
            self._show(widget, False)

    def _update_offset_rows(self):
        pass

    def _place_problem(self):
        return None, ""

    def refresh_status(self, *args):
        self.schedule_preview()
        if self.refresh_ok():
            return
        count, sketch = len(hole.hole_centers(self.feature)), hole_edit.sketch_of(self.feature)
        self.set_status("%s: %s. Where %s drawn in %s, an operation of its own in the Timeline"
                        % (self.feature.Label, "1 hole" if count == 1 else "%d holes" % count,
                           "it stands is" if count == 1 else "they stand is", sketch.Label))

    def arguments(self):
        return (), self.sizes()

    def tool(self, **sizes):
        return hole_edit.tool(self.feature, **sizes)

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
            hole_edit.change(self.feature, **self.sizes())
            self.follow(self.feature, **self.driven_by())
        except Exception:
            self.ctx["abort"]()
            self._shown = visibility.roll_back(self.feature)
            raise

    def form_values(self):
        return dict([(name, getattr(self, name).currentIndex()) for name in CHOICES]
                    + [(name, getattr(self, name).hd_value()) for name in NUMBERS],
                    thread_type=self.thread_type.currentIndex(), size=self.size.currentText(),
                    modeled=self.modeled.isChecked())

    def reopen_after(self, reason):
        from PySide import QtCore
        edited, values = self.edited, self.form_values()
        QtCore.QTimer.singleShot(0, lambda: reopen(edited, values, reason))
        return True


def reopen(edited, values, reason):
    from hybriddesign.gui import edit_extrude
    doc = App.listDocuments().get(edited[0])
    feature = doc.getObject(edited[1]) if doc is not None else None
    if feature is None or not edit_extrude.edit(feature):
        App.Console.PrintLog("[HD] Edit Hole did not open again on %s\n" % edited[1])
        return False
    panel = base.active_panel()
    if not isinstance(panel, HoleEditPanel):
        return False
    for name in CHOICES + ("thread_type",):
        getattr(panel, name).setCurrentIndex(values[name])
    for name in NUMBERS:
        getattr(panel, name).hd_set(values[name])
    panel.size.setCurrentText(values["size"])
    panel.modeled.setChecked(values["modeled"])
    panel._reported_refusal = reason
    panel.set_status(reason, error=True)
    return True


def open(ctx):
    HoleEditPanel(ctx).show()
