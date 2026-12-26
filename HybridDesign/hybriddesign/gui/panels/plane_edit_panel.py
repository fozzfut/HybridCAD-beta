# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Offset Plane: how far a construction plane stands from what it was made on (ops/construct.distance_of, gui/edit_extrude.py)."""
from PySide import QtCore

from hybriddesign.gui import formula_box, preview
from hybriddesign.gui.panels.base import BasePanel, quantity_box
from hybriddesign.ops import construct, geometry

import FreeCAD as App


class PlaneEditPanel(BasePanel):
    title = "Edit Offset Plane"
    icon_name = "HD_OffsetPlane"

    def build(self, form):
        self.feature = self.ctx["edit_feature"]
        self.form.setWindowTitle("Edit %s" % self.feature.Label)
        self.ghost = preview.Ghost()
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(30)
        self._ghost_timer.timeout.connect(self.update_preview)
        self.distance = quantity_box("mm", 0.0)
        self.distance.hd_set(construct.distance_of(self.feature))
        formula_box.keep(self.distance)
        form.addRow("Distance", self.distance)
        self.distance.valueChanged.connect(lambda *_a: self.refresh_status())
        self.refresh_status()

    def prefill(self, picks):
        self.set_active_field(None)

    def occurrence_applies(self):
        return True

    def refresh_status(self, *args):
        if self._finished:
            return
        self._ghost_timer.start()
        if not self.refresh_ok():
            self.set_status("%s stands %g mm from %s" % (self.feature.Label, self.distance.hd_value(),
                                                         construct.stands_on(self.feature)))

    def update_preview(self):
        if self._finished or self._applying:
            return
        try:
            here = geometry.global_placement(self.feature)
            there = here * self.feature.AttachmentOffset.inverse() * construct.offset_of(self.distance.hd_value())
            self.ghost.show_instances([("plane", construct.plane_glyph(None), [there], "plane")])
        except Exception as exc:
            App.Console.PrintLog("[HD] no preview of the plane: %s\n" % exc)
            self.ghost.clear()

    def cleanup(self):
        try:
            self._ghost_timer.stop()
        except RuntimeError:
            pass
        self.ghost.clear(forget=True)

    def apply(self):
        self.open_step()
        construct.set_distance(self.feature, self.distance.hd_value())
        self.follow(self.feature, distance=construct.DISTANCE)
        self.feature.Document.recompute()


def open(ctx):
    PlaneEditPanel(ctx).show()
