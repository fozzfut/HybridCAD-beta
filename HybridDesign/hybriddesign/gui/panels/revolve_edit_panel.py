# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Revolve: the Revolve panel on a Revolution or a Groove that is there (ops/revolve_edit.py, edit_of.py)."""
from hybriddesign.gui.panels.edit_of import EditOf
from hybriddesign.gui.panels.revolve_panel import TYPE_CODES, RevolvePanel
from hybriddesign.ops import context, revolve_edit


class RevolveEditPanel(EditOf, RevolvePanel):
    title = "Edit Revolve"
    icon_name = "HD_Revolve"
    lists_targets = False

    def build(self, form):
        super().build(form)
        self.profile.setEnabled(False)
        self.hide_rows(self.operation)

    def prefill(self, picks):
        was = revolve_edit.read(self.feature)
        self.put(self.profile, [(self._profile_arg()[0], "")])
        self.put(self.axis, [was["axis"]])
        self._had = self._axis_key()
        self.direction.setCurrentIndex(TYPE_CODES.index(was["direction"]))
        self.angle.hd_set(was["angle"])
        self.angle2.hd_set(was["angle2"])
        self.flip.setChecked(was["flip"])
        self.set_active_field(None)
        self.schedule_preview()

    def _axis_key(self):
        pick = self.axis.first
        return None if pick is None else (pick.owner.Document.Name, pick.owner.Name, pick.element or "")

    def _operation(self):
        return "cut" if revolve_edit.cuts(self.feature) else "join"

    def _profile_arg(self):
        return revolve_edit.profile_of(self.feature)

    def _axis_ref(self):
        return revolve_edit.Axis(self.feature) if self._axis_key() == self._had else super()._axis_ref()

    def _targets(self):
        body = context.body_of(self.feature)
        return [body], [body]

    def change(self):
        axis = None if self._axis_key() == self._had else self._axis_ref()
        revolve_edit.change(self.feature, axis, self.angle.hd_value(), **self._revolve_args())
        self.follow(self.feature, **self.driven_by())


def open(ctx):
    RevolveEditPanel(ctx).show()
