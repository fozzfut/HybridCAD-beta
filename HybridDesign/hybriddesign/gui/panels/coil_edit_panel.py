# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Coil: the Coil panel on a coil that is there (ops/coil.change, edit_of.py), about the axis it has or another one."""
from hybriddesign.gui.panels.coil_panel import OPERATION_CODES, TYPE_CODES, CoilPanel
from hybriddesign.gui.panels.edit_of import EditOf
from hybriddesign.ops import coil, context, geometry


class CoilEditPanel(EditOf, CoilPanel):
    title = "Edit Coil"

    def build(self, form):
        super().build(form)
        self.hide_rows(self.operation)

    def prefill(self, picks):
        was = coil.read(self.feature)
        self.put(self.axis, [(coil.profile_of(self.feature), "")])
        self._had = self._axis_key()
        self.kind.setCurrentIndex(TYPE_CODES.index(was["kind"]))
        self.operation.setCurrentIndex(OPERATION_CODES.index(was["operation"]))
        self.section.set_value(was["section"])
        self.direction.set_value(was["left_handed"])
        for name in ("diameter", "section_size") + tuple(coil.PROPERTIES):
            getattr(self, name).hd_set(was[name])
        self.set_active_field(None)
        self.values_changed()

    def _axis_key(self):
        pick = self.axis.first
        return None if pick is None else (pick.owner.Document.Name, pick.owner.Name, pick.element or "")

    def _axis_ref(self):
        return coil.Axis(self.feature) if self._axis_key() == self._had else super()._axis_ref()

    def target_body(self):
        return context.body_of(self.feature)

    def base_shape(self, _body):
        base = self.feature.BaseFeature
        return geometry.global_shape(base) if base is not None and not base.Shape.isNull() else None

    def change(self):
        args = self._args()
        args.pop("operation")
        coil.change(self.feature, None if self._axis_key() == self._had else self._axis_ref(), **args)
        self.follow(self.feature, **self.driven_by())


def open(ctx):
    CoilEditPanel(ctx).show()
