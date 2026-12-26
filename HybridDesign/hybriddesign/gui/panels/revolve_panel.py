# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Revolve, on hybriddesign.ops.extrude.revolve."""
import FreeCAD as App
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.ops import context, extrude, visibility
from hybriddesign.gui import adaptive, formula_box, preview, see_through, selection
from hybriddesign.gui.preview_source import GeometrySource
from hybriddesign.gui.panels.base import BasePanel, icon_combo, quantity_box, set_item_icon
from hybriddesign.gui.panels.extrude_panel import (OPERATION_CODES, OPERATION_ROWS, PROFILES_FROM_ONE, SKETCH_TYPE,
                                                   RegionClicks, bodies_here, component_place, copy_place, hide_profile_sketch,
                                                   makes_component_beside, profile_argument,
                                                   picked_inputs, profile_owners, profiles_field, row_name, segmented,
                                                   sentence)

TYPE_BUTTONS = [
    ("One Side", "One Side: the profile turns one way by Angle", "HD_Extrude"),
    ("Two Sides", "Two Sides: Angle one way and Angle (side 2) the other", "HD_PressPull"),
    ("Symmetric", "Symmetric: Angle on each side of the profile", "HD_Mirror"),
]
TYPE_CODES = ["one", "two", "symmetric"]
AXIS_TYPES = ("App::Line", "PartDesign::Line")


class RevolvePanel(RegionClicks, BasePanel):
    title = "Revolve"
    converts_external = True
    lists_targets = True

    def build(self, form):
        self.ghost = preview.Ghost()

        self.see = see_through.SeeThrough()
        self.ghost.on_clear = see_through.chained(self.ghost.on_clear, self.see)
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(120)
        self._ghost_timer.timeout.connect(self.update_preview)
        self._source = GeometrySource(self.doc, self.ghost, self.schedule_preview)
        self.profile = profiles_field(self)
        form.addRow("Profiles", self.profile)
        self.axis = self.picker("Axis", kinds=("Edge", ""))
        self.axis.origin, self.axis.straight = "App::Line", True
        form.addRow("Axis", self.axis)
        self.direction = segmented(TYPE_BUTTONS)
        form.addRow("Type", self.direction)
        self.angle = quantity_box("deg", 360.0, -360.0, 360.0)
        form.addRow("Angle", self.angle)
        formula_box.keep(self.angle)
        self.angle2 = quantity_box("deg", 90.0, -360.0, 360.0)
        form.addRow("Angle (side 2)", self.angle2)
        formula_box.keep(self.angle2)
        self.flip = QtWidgets.QCheckBox("Flip")
        self.flip.setToolTip("Flip: the profile turns the other way about the axis")
        form.addRow(self.flip)
        self.operation = icon_combo([(label, "") for label, _ in OPERATION_ROWS])
        for index, (_, name) in enumerate(OPERATION_ROWS):
            set_item_icon(self.operation, index, name)
        form.addRow("Operation", self.operation)
        self.cut_list = QtWidgets.QListWidget()
        adaptive.cap_height(self.cut_list, adaptive.px(110))
        form.addRow("Objects To Cut", self.cut_list)
        self._listed = None
        self.cut_list.itemChanged.connect(self.values_changed)
        self.direction.changed.connect(self.refresh_visibility)
        self.operation.currentIndexChanged.connect(self.refresh_visibility)
        for box in (self.angle, self.angle2):
            try:
                box.valueChanged.connect(self.values_changed)
            except Exception:
                pass
        self.flip.toggled.connect(self.values_changed)
        self.refresh_visibility()

    def _direction(self):
        return TYPE_CODES[self.direction.currentIndex()]

    def _operation(self):
        return OPERATION_CODES[self.operation.currentIndex()]

    def occurrence_applies(self):
        return not makes_component_beside(self)

    def _profile_arg(self):
        return profile_argument(self.profile)

    def _axis_ref(self):
        return self.axis.first.ref if self.axis.first else None

    def _revolve_args(self):
        return dict(direction=self._direction(), angle2=self.angle2.hd_value(), flip=self.flip.isChecked())

    def swept(self):
        prepared = self._prepared()
        return prepared[1]["shape"] if prepared is not None else None

    def _prepared(self):
        profile, axis, angle = self._profile_arg(), self._axis_ref(), self.angle.hd_value()
        args = self._revolve_args()
        needs_targets = self.lists_targets and self._operation() in ("cut", "intersect")
        key = (picked_inputs(self.profile), picked_inputs(self.axis), angle, tuple(args.items()), needs_targets)

        def build():
            shape = extrude.revolve_preview(profile, axis, angle, **args)
            crossed = extrude.revolve_crossed(self.doc, shape, bodies_here(self)) if needs_targets else None
            return dict(shape=shape, crossed=crossed)

        return self._source.get(key, build)

    def _targets(self):
        prepared = self._prepared()
        if prepared is None:
            return [], []
        token, result = prepared
        crossed = list(result["crossed"] or [])
        items = [self.cut_list.item(i) for i in range(self.cut_list.count())]
        off = set(i.data(QtCore.Qt.UserRole) for i in items if i.checkState() != QtCore.Qt.Checked)
        if token is not self._listed:
            self._listed = token
            blocked = self.cut_list.blockSignals(True)
            self.cut_list.clear()
            for body in crossed:
                item = QtWidgets.QListWidgetItem(row_name(body))
                item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                item.setCheckState(QtCore.Qt.Unchecked if body.Name in off else QtCore.Qt.Checked)
                item.setData(QtCore.Qt.UserRole, body.Name)
                self.cut_list.addItem(item)
            self.cut_list.blockSignals(blocked)
        return crossed, [body for body in crossed if body.Name not in off]

    def refresh_visibility(self, *args):
        d = self.direction.currentIndex()
        self.layout.labelForField(self.angle2).setVisible(d == 1)
        self.angle2.setVisible(d == 1)

        self.flip.setVisible(d != 2)
        listed = self.lists_targets and self._operation() in ("cut", "intersect")
        self.layout.labelForField(self.cut_list).setVisible(listed)
        self.cut_list.setVisible(listed)
        self.refresh_ok()
        self.schedule_preview()

    def values_changed(self, *args):
        self.refresh_ok()
        self.schedule_preview()

    def selection_changed(self):
        self.schedule_preview()

    def schedule_preview(self):
        if self._finished or self._applying:
            return
        try:
            self._ghost_timer.start()
        except Exception:
            self.update_preview()

    def update_preview(self):
        self._ghost_timer.stop()
        if self._finished or self._applying or not self.profile.items or not self.axis.items:
            self.ghost.clear()
            return
        try:
            if self.refresh_ok():
                self.ghost.clear()
                return
            prepared = self._prepared()
            if prepared is None:
                self.ghost.clear()
                return
            token, shape = prepared[0], prepared[1]["shape"]
        except Exception as exc:
            App.Console.PrintLog("[HD] revolve preview skipped: %s\n" % exc)
            self.ghost.clear()
            return
        if shape is None or shape.isNull():
            self.ghost.clear()
            return
        op = self._operation()
        see = see_through.wanted(op)
        self.ghost.show(shape, operation=op, key=token, xray=see)
        if see and self.ghost.root is not None:
            try:
                self.see.show(self.ghost.target_view(), self._targets()[1])
            except Exception as exc:
                App.Console.PrintLog("[HD] see-through revolve preview not drawn: %s\n" % exc)
                self.see.clear()
        else:
            self.see.clear()

    def cleanup(self):
        try:
            self._ghost_timer.stop()
        except Exception:
            pass
        super().cleanup()
        self.see.clear()
        self._source.close()
        self.ghost.clear()

    def prefill(self, picks):
        profiles, axes = [], []
        if self.ctx.get("sketch") is not None:
            sk = self.ctx["sketch"]
            profiles.append(selection.Pick(sk, sk, "", ""))
        else:
            for p in picks:
                if p.owner.TypeId in AXIS_TYPES or (p.element.startswith("Edge") and p.owner.TypeId != SKETCH_TYPE):
                    axes.append(p)
                elif p.owner.TypeId == SKETCH_TYPE or p.element.startswith(("Face", "Wire")):
                    profiles.append(p)
        self.profile.set_picks(profiles)
        if axes:
            self.axis.set_picks(axes[-1:])
        if not self.profile.items:
            self.set_active_field(self.profile)
        elif not self.axis.items:
            self.set_active_field(self.axis)
        self.schedule_preview()

    def validate(self):
        if not self.profile.items:
            return "Select a profile"
        owners = profile_owners(self.profile)
        if len(owners) > 1:
            return PROFILES_FROM_ONE % ", ".join(o.Label for o in owners)
        body = context.body_of(self.ctx["body"]) if self._operation() == "join" and self.ctx.get("body") is not None else None
        refused = self.broken_base(body) if body is not None and extrude._has_material(body) else ""
        if refused:
            return refused
        if not self.axis.items:
            return "Select the axis"
        profile, axis = self._profile_arg(), self._axis_ref()
        problem = extrude.revolve_problem(profile, axis, self.angle.hd_value(), direction=self._direction(),
                                          angle2=self.angle2.hd_value())
        if problem:
            return sentence(*problem)
        operation = self._operation()
        if self.lists_targets and operation in ("cut", "intersect"):
            try:
                crossed, ticked = self._targets()
            except HDError as exc:
                return sentence(exc.message, exc.hint)
            if not crossed:
                return sentence("The revolved profile does not cross any body in view to %s"
                                % ("cut" if operation == "cut" else "intersect with"),
                                "Move the profile or the axis over a body, or use New Body")
            if not ticked:
                return "Tick at least one body under Objects To Cut"
        return ""

    def driven_by(self):
        return dict(angle="Angle", angle2="Angle2") if self._direction() == "two" else dict(angle="Angle")

    def apply(self):
        profile = self._profile_arg()
        operation = self._operation()
        body = self.ctx.get("body")

        if operation != "join" or body is None or not extrude._has_material(context.body_of(body) or body):
            body = None
        targets = self._targets()[1] if operation in ("cut", "intersect") else None
        if targets == []:
            raise HDError("There is no body to %s any more" % operation, "Look at Objects To Cut again")
        where = {"place": copy_place(self) if operation in ("new_body", "new_component") else None}
        if operation == "new_component":
            where.update(component_place(self))
        features = extrude.revolve(profile, self._axis_ref(), self.angle.hd_value(), body=body, operation=operation,
                                   objects_to_cut=targets, **where, **self._revolve_args())
        self.follow(features, **self.driven_by())
        visibility.hide_consumed(features)
        hide_profile_sketch(profile)


def open(ctx):
    RevolvePanel(ctx).show()
