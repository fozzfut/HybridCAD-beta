# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Scale (hybriddesign/ops/scale.py)."""
import FreeCAD as App
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.ops import context, geometry, scale
from hybriddesign.gui import decimals, preview
from hybriddesign.gui.panels.base import BasePanel, SegmentedChoice, quantity_box

SCALE_TYPES = [
    ("Uniform", "One factor for every axis"),
    ("Non-uniform", "A factor per axis"),
]


def factor_box(value=1.0):
    box = QtWidgets.QDoubleSpinBox()
    box.setDecimals(6)
    box.setRange(-1e6, 1e6)
    box.setSingleStep(0.1)
    box.setValue(float(value))
    box.hd_value = lambda: float(box.value())
    box.hd_set = lambda v: box.setValue(float(v))
    decimals.fix(box)
    return box


def _row(*widgets):
    holder = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    for widget in widgets:
        lay.addWidget(widget, 1)
    return holder


class ScalePanel(BasePanel):
    title = "Scale"
    edits_body = True
    icon_name = "HD_Scale"

    def __init__(self, ctx, feature=None):
        self.feature = feature
        super().__init__(ctx)

    def build(self, form):
        self.ghost = preview.Ghost()
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(30)
        self._ghost_timer.timeout.connect(self.update_preview)
        from hybriddesign.gui.preview_source import GeometrySource
        self._preview_source = GeometrySource(self.doc, self.ghost, self.schedule_preview)
        self.entities = self.picker("Entities", multiple=True, kinds=("Face", "Edge", "Vertex", ""))
        form.addRow("Entities", self.entities)
        self.point = self.picker("Point", multiple=False, kinds=("Vertex",), required=False)
        form.addRow("Point", self.point)
        self.px = quantity_box("mm", 0.0)
        self.py = quantity_box("mm", 0.0)
        self.pz = quantity_box("mm", 0.0)
        form.addRow("X / Y / Z", _row(self.px, self.py, self.pz))
        self.scale_type = SegmentedChoice(SCALE_TYPES)
        form.addRow("Scale Type", self.scale_type)
        self.factor = factor_box()
        form.addRow("Scale Factor", self.factor)
        self.fx, self.fy, self.fz = factor_box(), factor_box(), factor_box()
        form.addRow("X / Y / Z Scale", _row(self.fx, self.fy, self.fz))
        for box in (self.factor, self.fx, self.fy, self.fz, self.px, self.py, self.pz):
            box.valueChanged.connect(self.value_changed)
        self.scale_type.changed.connect(self._type_changed)
        self._type_changed()

    def value_changed(self, *args):
        self.refresh_ok()
        self.schedule_preview()

    def _type_changed(self, *args):
        uniform = self.scale_type.value() == "Uniform"
        self.factor.setEnabled(uniform)
        for box in (self.fx, self.fy, self.fz):
            box.setEnabled(not uniform)
        self.refresh_ok()
        self.schedule_preview()

    def prefill(self, picks):
        from hybriddesign.gui.selection import Pick
        if self.feature is not None:
            body = context.body_of(self.feature)
            self.entities.set_picks([Pick(body, body, "", "")])
            centre = scale.world_center(self.feature)
            self.px.hd_set(centre.x)
            self.py.hd_set(centre.y)
            self.pz.hd_set(centre.z)
            self.scale_type.set_value("Uniform" if self.feature.Uniform else "Non-uniform")
            self.factor.hd_set(self.feature.Factor)
            self.fx.hd_set(self.feature.XFactor)
            self.fy.hd_set(self.feature.YFactor)
            self.fz.hd_set(self.feature.ZFactor)
            self._type_changed()
            self.set_active_field(self.point)
            self.schedule_preview()
            return
        self.entities.set_picks([p for p in picks if self.entities._accepts(p)])
        self.set_active_field(self.point if self.entities.items else self.entities)
        self.schedule_preview()

    def schedule_preview(self, *args):
        if self._finished or self._applying:
            return
        try:
            self._ghost_timer.start()
        except Exception:
            self.update_preview()

    def preview_shape(self):
        bodies, bad = self.bodies()
        if bad or not bodies:
            return None
        triple, one = self.factors()
        factors = triple if triple is not None else (one, one, one)
        centre = self.centre()
        key = (tuple(b.Name for b in bodies),
               tuple(tuple(b.Placement.Matrix.A) for b in bodies),
               tuple(float(f) for f in factors), tuple(float(c) for c in centre))

        def make():
            import Part
            shapes = [scale.build(geometry.global_shape(b), factors, App.Vector(*centre)) for b in bodies]

            return shapes[0] if len(shapes) == 1 else Part.Compound(shapes)

        prepared = self._preview_source.get(key, make)
        if prepared is None:
            return None
        token, shape = prepared
        return None if shape is None else (token, shape)

    def update_preview(self):
        self._ghost_timer.stop()
        if self._applying:
            return
        if self._finished:
            self.ghost.clear()
            return
        try:
            part = self.preview_shape()
        except Exception as exc:
            App.Console.PrintLog("[HD] scale preview skipped: %s\n" % exc)
            part = None
        if not part:
            self.ghost.clear()
            return
        key, shape = part
        self.ghost.show_instances([(key, shape, [App.Placement()], "neutral")])

    def cleanup(self):
        try:
            self._ghost_timer.stop()
        except Exception:
            pass
        self._preview_source.close()
        self.ghost.clear(forget=True)

    def bodies(self):
        out, bad = [], []
        for pick in self.entities.items:
            body = context.body_of(pick.owner)
            if body is None:
                bad.append(pick.owner.Label)
            elif all(body is not b for b in out):
                out.append(body)
        return out, bad

    def factors(self):
        if self.scale_type.value() == "Uniform":
            return None, self.factor.hd_value()
        return (self.fx.hd_value(), self.fy.hd_value(), self.fz.hd_value()), None

    def centre(self):
        return (self.px.hd_value(), self.py.hd_value(), self.pz.hd_value())

    def selection_changed(self):
        pick = self.point.first
        if pick is not None:
            try:
                path = pick.path
                shape = pick.root.getSubObject(path) if path else pick.owner.Shape.getElement(pick.element)
                if shape is not None and shape.ShapeType == "Vertex":
                    self.px.hd_set(shape.Point.x)
                    self.py.hd_set(shape.Point.y)
                    self.pz.hd_set(shape.Point.z)
            except Exception as exc:
                self.set_status("The point could not be read: %s" % exc, error=True)
        self.refresh_ok()
        self.schedule_preview()

    def validate(self):
        bodies, bad = self.bodies()
        if bad:
            return "%s is not a body: Scale works on bodies" % bad[0]
        if not bodies:
            return "Select a body to scale"
        triple, one = self.factors()
        try:
            scale.check(*(triple if triple is not None else (one, one, one)))
        except scale.ScaleRefused as exc:
            text = str(exc)
            return text[:1].upper() + text[1:]
        if self.feature is None:
            for body in bodies:
                refused = self.broken_base(body)
                if refused:
                    return refused
        return ""

    def apply(self):
        missing = self.validate()
        if missing:
            raise HDError(missing)
        bodies, _bad = self.bodies()
        triple, one = self.factors()
        if self.feature is not None:
            self.open_step()
            if triple is not None:
                scale.update(self.feature, factors=triple, center=self.centre())
            else:
                scale.update(self.feature, factor=one, center=self.centre())
            return
        self.made = []
        for body in bodies:
            if triple is not None:
                self.made.append(scale.create(body, factors=triple, center=self.centre()))
            else:
                self.made.append(scale.create(body, factor=one, center=self.centre()))


def open(ctx, feature=None):
    from hybriddesign.gui import modify_view
    ScalePanel(ctx, feature).show()
