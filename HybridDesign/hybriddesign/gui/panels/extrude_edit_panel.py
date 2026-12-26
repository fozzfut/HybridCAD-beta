# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Extrude: the Extrude panel on an Extrude HybridDesign made (ops/extrude_edit.py, gui/edit_extrude.py)."""
import FreeCAD as App

from hybriddesign import HDError
from hybriddesign.gui import selection
from hybriddesign.gui.panels import base, extrude_panel as ep
from hybriddesign.ops import context, extrude, extrude_edit, material_query, placed, regions, visibility


class Found(placed.Plain):
    __slots__ = ("under",)

    def __init__(self, body, under, place=None):
        shape = material_query.located(under)
        super().__init__(body, shape if place is None else shape.transformed(place.inverse().toMatrix(), False))
        object.__setattr__(self, "under", under)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "under" if name in ("ViewObject", "Tip") else "obj"), name)


class ExtrudeEditPanel(ep.ExtrudePanel):
    title = "Edit Extrude"
    icon_name = "HD_Extrude"

    def __init__(self, ctx):
        self._shown = None
        super().__init__(ctx)
        self._draw_as_found()

    def build(self, form):
        self.feature = self.ctx["edit_feature"]
        self.edited = self.feature.Document.Name, self.feature.Name
        self.meta = extrude_edit.read(self.feature) or {}
        self.edit_body = context.body_of(self.feature)
        self.under = self.feature.BaseFeature

        self.profile_place = extrude_edit.profile_place(self.feature)
        self.edit_operation = extrude_edit.operation_of(self.feature)
        super().build(form)
        self.form.setWindowTitle("Edit %s" % self.feature.Label)
        if self.under is None:
            item = self.operation.model().item(ep.OPERATION_CODES.index("new_component"))
            item.setEnabled(False)
            item.setToolTip("; ".join(extrude_edit.refusal(self.feature, "new_component")))
        self.operation.setCurrentIndex(ep.OPERATION_CODES.index(self.edit_operation))
        self.operation_taken = True
        self._fill_values()

    def view_frame(self, view):
        frame = super().view_frame(view)
        if self.profile_place is None:
            return frame
        place = self.profile_place.toMatrix()
        return place if frame is None else frame.multiply(place)

    def _fill_values(self):
        m = self.meta
        self.direction.setCurrentIndex(ep.DIRECTION_CODES.index(m.get("direction", "one")))
        self.measurement.setCurrentIndex(0 if m.get("measurement") == "half" else 1)
        if abs(float(m.get("start_offset", 0.0))) > 1e-9:
            self.start.setCurrentIndex(ep.START_OFFSET)
            self.start_offset.hd_set(float(m["start_offset"]))
        self.distance.hd_set(m.get("distance", 10.0))
        self.distance2.hd_set(m.get("distance2", 10.0))
        self.flip.setChecked(bool(m.get("flip")))
        self.taper.hd_set(m.get("taper", 0.0))
        self.to_offset.hd_set(float(m.get("to_offset", 0.0)))
        target = extrude_edit.to_object_of(m)
        if target is not None:
            self.to_object.items = [selection.Pick(target[0], target[0], target[1], "")]
            self.to_object.refresh()
        self.extent.setCurrentIndex(ep.EXTENT_CODES.index(m.get("extent", "distance")))
        if m.get("fixed_from"):
            self.set_status("%s was made To Object onto a face of another file: it is a fixed depth now"
                            % self.feature.Label)

    def prefill(self, picks):
        try:
            profile = extrude_edit.profile_of(self.meta)
        except HDError as exc:
            self.set_status("%s. %s" % (exc.message, exc.hint), error=True)
            self.set_active_field(self.profile)
            return
        if isinstance(profile, tuple):
            obj, parts = profile
            if parts and not isinstance(parts[0], str):
                for seed in parts:
                    region = regions.region_at(obj, seed, references=True)
                    if region is not None:
                        self.profile.add_region(obj, region, refresh=False)
                self.profile.refresh()
            else:
                self.profile.set_picks([selection.Pick(obj, obj, sub, "") for sub in parts])
        else:
            self.profile.set_picks([selection.Pick(profile, profile, "", "")])
        self.fill_cut_list()
        self.schedule_preview()

    def _draw_as_found(self):
        if self._shown is None:
            self._shown = [o.Name for o in self.edit_body.Group if o.isDerivedFrom("PartDesign::Feature") and o.Visibility]
            if self.under is not None:
                self._shown += [name for name in visibility.roll_back(self.feature) or () if name not in self._shown]
        if self.under is None and self.edit_body.Tip is self.feature:
            stays = self._operation() == "new_body"
            if self.feature.Visibility != stays:
                self.feature.Visibility = stays

    def _draw_as_it_was(self):
        shown, self._shown = self._shown, None
        if shown is not None:
            visibility.put_back(self.feature, shown)

    def refresh_visibility(self, *args):
        super().refresh_visibility(*args)
        if self._shown is not None:
            self._draw_as_found()

    def cleanup(self):
        super().cleanup()
        self._draw_as_it_was()

    def _cut_candidates_now(self):
        rows = []
        if self.under is not None:
            rows.append((Found(self.edit_body, self.under, self.profile_place), self.edit_body.Label))
            if self._operation() in ("cut", "intersect"):
                return rows
        for target, text in super()._cut_candidates_now():
            if target is self.edit_body or placed.is_placed(target):
                continue
            if self.profile_place is not None:
                if placed.is_plain(target):
                    continue
                target = placed.Placed(target, self.profile_place.inverse())
            rows.append((target, text))
        return rows

    def _reach_among(self):
        return [target for target, _text in self.cut_candidates()]

    def occurrence_applies(self):
        return True

    def refresh_scale_note(self):
        if self._operation() != "join":
            self.show_scale_note("")

    def fill_join_list(self, prepared=None):
        if self.under is None:
            return super().fill_join_list(prepared)
        self.join_list.clear()
        self._join_token = None
        self._join_bodies = {}
        self.layout.labelForField(self.join_list).setVisible(False)
        self.join_list.setVisible(False)
        self.show_scale_note("")

    def _join_target_now(self, obj, subs, frame, doc):
        met = [b for b in extrude._bodies_touched(doc, self._swept(obj, subs, frame)) if self._may_join(b)]
        active = self._join_body()
        return active if any(b is active for b in met) else (met[0] if met else None)

    def _may_join(self, body):
        return body is not self.edit_body

    def _swept(self, obj, subs, frame):
        prism = super()._swept(obj, subs, frame)
        if prism is None or self.profile_place is None:
            return prism
        return prism.transformed(self.profile_place.toMatrix(), False)

    def validate(self):
        operation = self._operation()
        refused = extrude_edit.refusal(self.feature, operation)
        if refused is not None:
            return ep.sentence(*refused)
        missing = super().validate()
        if not missing and self.under is None and operation == "join" and getattr(self, "_join_target", None) is None:
            return ep.sentence("%s meets no other body to join" % self.feature.Label,
                               "Change its size, or leave it a New Body")
        return missing

    def apply(self):
        profile = self._profile_arg()
        if self.under is None and self._operation() == "join":
            self.fill_join_list()
        self._draw_as_it_was()
        self.open_step()
        try:
            made = self._change(profile, self._operation(), dict(
                direction=self._direction(), distance2=self.distance2.hd_value(), extent=self._extent(),
                to_object=self.to_object.first.ref if self.to_object.first else None,
                to_offset=self.to_offset.hd_value(), taper=self.taper.hd_value(), flip=self.flip.isChecked(),
                measurement=self._measurement(), start_offset=self._start_offset()))
        except Exception:
            self.ctx["abort"]()
            self._draw_as_found()
            raise
        self.feature = made[0]
        visibility.hide_consumed(made)
        ep.hide_profile_sketch(profile)

    def _change(self, profile, operation, inputs):
        distance = self.distance.hd_value()
        if operation == self.edit_operation:
            return [extrude_edit.update(self.feature, profile, distance, **inputs)]
        targets = None
        if self.under is None and operation == "join":
            targets = [self._join_target] + (self.joined_bodies() or [])
        elif self.under is None:
            targets = self._ticked_targets()
            if any(placed.is_plain(t) for t in targets):
                prepared = self._prepared()
                targets = extrude.run_job(self._plain_to_bodies(targets, profile, prepared[1]["frame"][1:]))
            targets = [placed.body_of(t) for t in targets]
        return extrude_edit.change(self.feature, operation, profile, distance, targets=targets, **inputs)

    def reopen_after(self, reason):
        from PySide import QtCore
        edited, values = self.edited, dict(self.values(), profile=list(self.profile.items))
        QtCore.QTimer.singleShot(0, lambda: reopen(edited, values, reason))
        return True


def reopen(edited, values, reason):
    from hybriddesign.gui import edit_extrude
    doc = App.listDocuments().get(edited[0])
    feature = doc.getObject(edited[1]) if doc is not None else None
    if feature is None or not edit_extrude.edit(feature):
        App.Console.PrintLog("[HD] Edit Extrude did not open again on %s\n" % edited[1])
        return False
    panel = base.active_panel()
    if not isinstance(panel, ExtrudeEditPanel):
        return False
    panel.profile.items = values.pop("profile")
    panel.profile.refresh()
    ep.set_again(panel, values)
    panel._reported_refusal = reason
    panel.set_status(reason, error=True)
    return True


def open(ctx):
    ExtrudeEditPanel(ctx).show()
