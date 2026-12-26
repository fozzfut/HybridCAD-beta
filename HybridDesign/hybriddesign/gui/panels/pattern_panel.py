# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Rectangular Pattern, Circular Pattern and Mirror."""
import time

import FreeCAD as App
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.ops import context, driven, feature_pick, geometry, mesh_box, pattern_edit, patterns
from hybriddesign.gui import formula_box, preview, selection, theme
from hybriddesign.gui.panels.base import BasePanel, Section, SegmentedChoice, combo, count_box, quantity_box
from hybriddesign.gui.panels.component_dialog import (TargetPicker, add_target_picker, object_text, pick_message,
                                                      resolved_body, target_text)

ADDSUB_TYPE = "PartDesign::FeatureAddSub"
AXIS_TYPES = ("App::Line", "PartDesign::Line")
PLANE_TYPES = ("App::Plane", "PartDesign::Plane")
ORIGIN_TYPES = ("App::Line", "App::Plane")
TYPE_BUTTONS = [
    ("Bodies", "Bodies: every copy becomes a body of its own", "HD_NewBody"),
    ("Features", "Features: copies of a Pad, Pocket or Hole inside its body", "HD_Extrude"),
]
DISTANCE_TYPES = ["Spacing", "Extent"]
DEFAULT_DISTANCE = 20.0
TOL = 1e-9


def is_feature(obj):
    try:
        return obj.isDerivedFrom(ADDSUB_TYPE)
    except Exception:
        return False


def pick_ref(pick):
    if getattr(pick, "held", None) is not None:
        return pick.held
    owner = getattr(pick, "owner", pick)
    element = getattr(pick, "element", "") or ""
    return (owner, element) if element else owner


def _span(shape, direction):
    bb = mesh_box.geometric_box(shape)
    values = [App.Vector(x, y, z).dot(direction)
              for x in (bb.XMin, bb.XMax) for y in (bb.YMin, bb.YMax) for z in (bb.ZMin, bb.ZMax)]
    return min(values), max(values)


class ObjectsPicker(TargetPicker):
    _refusal = None

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self._refused = set()

    @staticmethod
    def _raw_key(pick):
        point = tuple(round(v, 6) for v in pick.point) if pick.point is not None else None
        return (getattr(pick.root, "Name", None), pick.owner.Name, pick.element, point)

    def add_picks(self, picks):
        keys = [self._raw_key(p) for p in picks]
        self._refused &= set(keys)
        fresh = [p for p, k in zip(picks, keys) if k not in self._refused]
        changed = super().add_picks(fresh)
        if keys and keys[-1] not in self._refused and self.panel.end_refusal():
            return True
        return changed

    def _normalize(self, pick):
        pick = super()._normalize(pick)
        if pick is None or self.panel.bodies_mode():
            return pick
        resolved, reason = self.panel.resolved(pick)
        if resolved is None:
            self._refusal = reason
        return resolved

    def add_pick(self, pick, refresh=True):
        self._refusal = None
        added = super().add_pick(pick, refresh=False)
        if not added:
            self._refused.add(self._raw_key(pick))
        if not added and self._refusal:
            self.panel.hd_pick_message = self._refusal
            self.panel.set_status(self._refusal)
            self.panel.set_objects_note(self._refusal)
        if added:
            self.panel.end_refusal()
            if not self.panel.bodies_mode():
                self.reduce()
        if refresh:
            self.refresh()
        return added

    def reduce(self):
        groups = [p.owner for p in self.items if feature_pick.is_group(p.owner)]
        covered = set(g.Name for g in groups if any(feature_pick.covers(h, g) for h in groups if h is not g))
        items = [p for p in self.items if p.owner.Name not in covered]
        keep = [g for g in groups if g.Name not in covered]
        if keep:
            group = keep[-1]
            items = [p for p in items if p.owner is group or p.owner not in list(group.Originals)]
        self.items = items

    def _text(self):
        return ", ".join(self.panel.object_label(p) for p in self.items)


class PatternPanel(BasePanel):
    kind = "rectangular"
    title = "Rectangular Pattern"
    icon_name = "HD_RectangularPattern"

    def build(self, form):
        self.ghost = preview.Ghost()
        self.preview_ms = None
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(120)
        self._ghost_timer.timeout.connect(self.update_preview)
        self._suggested = DEFAULT_DISTANCE
        self.pattern_type = SegmentedChoice(TYPE_BUTTONS)
        form.addRow("Pattern Type", self.pattern_type)
        self._resolved = {}
        self.objects = ObjectsPicker(self, "Objects", True, validate=self.check_object)
        self.fields.append(self.objects)
        form.addRow("Objects", self.objects)

        self.objects_note = QtWidgets.QLabel("")
        self.objects_note.setWordWrap(True)
        self.objects_note.setVisible(False)
        form.addRow("", self.objects_note)
        title = {"rectangular": "Direction", "circular": "Axis", "mirror": "Mirror Plane"}[self.kind]
        kinds = ("Face", "") if self.kind == "mirror" else ("Edge", "Face", "")
        self.direction = add_target_picker(self, title, kinds=kinds, validate=self.check_direction)
        self.direction.origin = "App::Plane" if self.kind == "mirror" else "App::Line"
        self.direction.flat = self.kind != "circular"
        self.direction.straight = self.kind == "rectangular"
        form.addRow(title, self.direction)
        self.distance_type = self.quantity = self.distance = self.angle = self.symmetric = None
        if self.kind == "rectangular":
            self.distance_type = combo(DISTANCE_TYPES, 0)
            form.addRow("Distance Type", self.distance_type)
            self.distance_type.currentIndexChanged.connect(self.refresh_status)
        if self.kind != "mirror":
            self.quantity = count_box(3)
            form.addRow("Quantity", self.quantity)
            self.quantity.valueChanged.connect(self._numbers_changed)
        if self.kind == "rectangular":
            self.distance = quantity_box("mm", DEFAULT_DISTANCE)
            form.addRow("Distance", self.distance)
        if self.kind == "circular":
            self.angle = quantity_box("deg", 360.0, -360.0, 360.0)
            form.addRow("Angle", self.angle)
        for box in (self.distance, self.angle):
            signal = getattr(box, "valueChanged", None) if box is not None else None
            if signal is not None:
                try:
                    signal.connect(self._numbers_changed)
                except Exception:
                    pass
        if self.kind != "mirror":
            self.symmetric = QtWidgets.QCheckBox("Symmetric")
            self.symmetric.setToolTip("Spread the instances on both sides of the original")
            form.addRow("", self.symmetric)
            self.symmetric.toggled.connect(self.refresh_status)
        self.dir2_section = self.direction2 = self.quantity2 = self.distance2 = self.symmetric2 = None
        self._suggested2 = DEFAULT_DISTANCE
        self._dir2_key = None
        if self.kind == "rectangular":
            self.dir2_section = Section("Direction 2", expanded=False)
            self.dir2_section.header.setToolTip("The second direction of the grid: a step and a quantity of its own")
            self.dir2_section.header.clicked.connect(self._direction2_clicked)
            self.direction2 = add_target_picker(self, "Direction 2", kinds=("Edge", "Face", ""),
                                                validate=self.check_direction2, required=False)
            self.direction2.origin = "App::Line"
            self.direction2.flat = self.direction2.straight = True
            self.dir2_section.add_row("Direction", self.direction2)
            self.quantity2 = count_box(1)
            self.quantity2.setToolTip("1 - no second direction")
            self.dir2_section.add_row("Quantity", self.quantity2)
            self.distance2 = quantity_box("mm", DEFAULT_DISTANCE)
            self.dir2_section.add_row("Distance", self.distance2)
            self.symmetric2 = QtWidgets.QCheckBox("Symmetric")
            self.symmetric2.setToolTip("Copies on both sides of the source along direction 2")
            self.dir2_section.add_row("", self.symmetric2)
            form.addRow(self.dir2_section)
            self.quantity2.valueChanged.connect(self._numbers_changed)
            signal = getattr(self.distance2, "valueChanged", None)
            if signal is not None:
                try:
                    signal.connect(self._numbers_changed)
                except Exception:
                    pass
            self.symmetric2.toggled.connect(self.refresh_status)
        formula_box.keep(*[b for b in (self.quantity, self.distance, self.angle, self.quantity2, self.distance2)
                           if b is not None])
        self.combine = QtWidgets.QCheckBox("Combine")
        self.combine.setToolTip("Fuse the copies into the source body instead of making a body per copy")
        form.addRow("", self.combine)
        self.combine.toggled.connect(self.refresh_status)
        self.pattern_type.changed.connect(self.type_changed)
        self.type_changed()

    def bodies_mode(self):
        return self.pattern_type.value() == "Bodies"

    def type_changed(self, *args):
        bodies = self.bodies_mode()
        self.combine.setEnabled(bodies)
        if not bodies and self.combine.isChecked():
            self.combine.setChecked(False)
        self.objects._refused.clear()
        if self.objects.items:
            kept, seen, refused = [], [], None
            for pick in self.objects.items:
                self.objects._refusal = None
                norm = self.objects._normalize(pick)
                if norm is None:
                    refused = refused or self.objects._refusal
                    continue
                if self._object_error(norm, seen) is None and all(norm.owner is not p.owner for p in kept):
                    kept.append(norm)
                    seen.append(norm)
            if [(p.owner, p.element) for p in kept] != [(p.owner, p.element) for p in self.objects.items]:
                self.objects.items = kept
                if not self.bodies_mode():
                    self.objects.reduce()
                self.objects.refresh()
            self.set_objects_note(refused)
        self.suggest_distance()
        self.refresh_status()

    def _numbers_changed(self, *args):
        self.suggest_distance()
        self.refresh_status()

    def chosen_bodies(self):
        return self.objects.bodies

    def chosen_features(self):
        out = []
        for pick in self.objects.items:
            if (is_feature(pick.owner) or feature_pick.is_group(pick.owner)) and all(pick.owner is not f for f in out):
                out.append(pick.owner)
        return out

    def chosen(self):
        return self.chosen_bodies() if self.bodies_mode() else self.chosen_features()

    def resolved(self, pick):
        if not pick.element:
            return pick, None
        try:
            shape = pick.owner.Shape
        except Exception:
            shape = None
        point = tuple(round(v, 6) for v in pick.point) if pick.point is not None else None
        key = (pick.element, point)
        traced = self._resolved.get(pick.owner.Name)
        if traced is not None and (shape is None or not traced[0].isPartner(shape)):
            del self._resolved[pick.owner.Name]
            traced = None
        hit = traced[1].get(key) if traced is not None else None
        if hit is None:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            try:
                found, kind = feature_pick.creating_feature(pick.owner, pick.element, pick.point)
            except Exception as exc:
                App.Console.PrintLog("[HD] no creating feature for %s: %s\n" % (pick.element, exc))
                found, kind = None, None
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
            hit = (found, None) if found is not None else (None, feature_pick.refusal(pick.owner, kind))
            if shape is not None:
                if traced is None:
                    traced = self._resolved[pick.owner.Name] = (shape, {})
                if len(traced[1]) >= 512:
                    traced[1].clear()
                traced[1][key] = hit
        found, reason = hit
        if found is None:
            return None, reason
        return selection.Pick(pick.root, found, "", pick.path, pick.point), None

    def object_label(self, pick):
        owner = pick.owner
        if not self.bodies_mode() and feature_pick.is_group(owner):
            return "%s (group, %d steps)" % (owner.Label, feature_pick.group_count(owner))
        return target_text(pick)

    def end_refusal(self):
        try:
            shown = self.objects_note.isVisibleTo(self.form)
        except RuntimeError:
            return False
        self.hd_pick_message = None
        self.set_objects_note(None)
        if shown:
            self.set_status(self._guidance or "")
        return shown

    def set_objects_note(self, text):
        try:
            self.objects_note.setText(text or "")
            self.objects_note.setStyleSheet("color: %s;" % theme.warning_ink() if text else "")
            self.objects_note.setVisible(bool(text))
        except RuntimeError:
            pass

    def direction_ref(self):
        return pick_ref(self.direction.first) if self.direction.first is not None else None

    def feature_ref(self, body, field=None):
        pick = (field or self.direction).first
        owner, element = pick.owner, pick.element or ""
        if not element and owner.TypeId in ORIGIN_TYPES and not context.is_inside(body, owner):
            try:
                return patterns.origin_feature(body, getattr(owner, "Role", ""))
            except HDError:
                pass
        return pick_ref(pick)

    def _object_error(self, pick, others):
        if self.bodies_mode():
            body = resolved_body(pick)
            if body is None:
                return "%s is not part of a body: pick a body or one of its faces" % pick.owner.Label
            if any(resolved_body(p) is body for p in others):
                return "%s is already in the list" % object_text(body)
            return None
        owner = pick.owner
        if context.is_body(owner):
            return "%s is a body: set Pattern Type to Bodies, or pick one of its features" % object_text(owner)
        if feature_pick.is_transformed(owner) and not feature_pick.is_group(owner):
            parent = feature_pick.step_owner(owner)
            if parent is None:
                return ("%s copies the whole body (mode 'Whole shape'): no pattern is made of it - pick a cut, a "
                        "boss or a pattern of them" % owner.Label)
            return "%s is a step of the pattern %s: pick the pattern itself" % (owner.Label, parent.Label)
        group = feature_pick.is_group(owner)
        if not group and not is_feature(owner):
            return ("%s cannot be patterned: pick a Pad, Pocket, Hole or another feature that adds or "
                    "removes material" % owner.Label)
        chosen = [p.owner for p in others if is_feature(p.owner) or feature_pick.is_group(p.owner)]
        if any(f is owner for f in chosen):
            return "%s is already in the list" % owner.Label
        if chosen and context.body_of(chosen[0]) is not context.body_of(owner):
            return "%s is in another body than %s: a feature pattern stays in one body" % (owner.Label, chosen[0].Label)
        groups = [f for f in chosen if feature_pick.is_group(f)]
        singles = [f for f in chosen if not feature_pick.is_group(f)]
        if group:
            unrelated = [g for g in groups if not (feature_pick.covers(owner, g) or feature_pick.covers(g, owner))]
            if unrelated:
                return "Pick one group: %s is in the list already" % unrelated[0].Label
            strangers = [f for f in singles if f not in list(owner.Originals)]
            if strangers:
                return ("A pattern of a pattern takes one group as a whole: remove %s or pick single "
                        "features only" % strangers[0].Label)
            return None
        if groups:
            if owner in list(groups[0].Originals):
                return None
            return ("A pattern of a pattern takes one group as a whole: %s is not in %s - remove %s or pick "
                    "single features only" % (owner.Label, groups[0].Label, groups[0].Label))
        return None

    def check_object(self, pick):
        message = self._object_error(pick, self.objects.items)
        self.set_objects_note(message)
        return message

    def check_direction(self, pick):
        owner, element = pick.owner, pick.element or ""
        try:
            if self.kind == "rectangular":
                patterns.world_direction(pick_ref(pick))
            elif self.kind == "circular":
                patterns.world_axis(pick_ref(pick))
            else:
                if not element and owner.TypeId not in PLANE_TYPES:
                    return "%s is not a plane: pick a flat face or a plane" % owner.Label
                patterns._plane_world(pick_ref(pick))
        except HDError as exc:
            return exc.message
        except Exception as exc:
            return str(exc)
        return None

    def check_direction2(self, pick):
        message = self.check_direction(pick)
        if message:
            return message
        if self.direction.first is not None:
            try:
                patterns.check_not_parallel(patterns.readable_direction(self.direction_ref()),
                                            patterns.readable_direction(pick_ref(pick)))
            except HDError as exc:
                return exc.message
        return None

    def expand_direction2(self):
        if self.dir2_section is not None and not self.dir2_section.expanded():
            self.dir2_section.header.setChecked(True)
            self.dir2_section._toggle()

    def _direction2_clicked(self, opened):
        if opened and self.direction.first is not None and self.direction2.first is None:
            self.set_active_field(self.direction2)
        elif not opened and self.active_field is self.direction2:
            self.set_active_field(self.direction)

    def advance_field(self):
        if (self.dir2_section is not None and not self.dir2_section.expanded()
                and self.active_field is self.direction):
            return
        super().advance_field()

    def second_count(self):
        return self.quantity2.value() if self.quantity2 is not None else 1

    def second_ref(self, objects, bodies):
        if self.second_count() < 2 or self.direction2.first is None:
            return None
        if bodies:
            return pick_ref(self.direction2.first)
        return self.feature_ref(context.body_of(objects[0]), self.direction2)

    def validate(self):
        if not self.objects.items:
            return "Select the %s to %s" % ("bodies" if self.bodies_mode() else "features",
                                            "mirror" if self.kind == "mirror" else "pattern")
        if not self.chosen():
            return "The selection holds nothing to %s" % ("mirror" if self.kind == "mirror" else "pattern")
        if not self.bodies_mode():
            refused = self.broken_base(context.body_of(self.chosen()[0]))
            if refused:
                return refused
        if not self.direction.items:
            return {"rectangular": "Select a direction", "circular": "Select an axis",
                    "mirror": "Select a mirror plane"}[self.kind]
        if self.quantity is not None and self.quantity.value() < 2:
            return "Quantity must be at least 2"
        if self.distance is not None and abs(self.distance.hd_value()) < TOL:
            return "Distance may not be zero"
        if self.angle is not None:
            angle = self.angle.hd_value()
            if abs(angle) < TOL:
                return "Angle may not be zero"
            if abs(angle) > 360.0 + 1e-6:
                return "Angle may not exceed 360 degrees"
        if self.second_count() > 1:
            if not self.direction2.items:
                return "Pick direction 2"
            if abs(self.distance2.hd_value()) < TOL:
                return "Distance 2 cannot be zero"
            try:
                patterns.check_not_parallel(patterns.readable_direction(self.direction_ref()),
                                            patterns.readable_direction(pick_ref(self.direction2.first)))
            except HDError as exc:
                return exc.message
        return ""

    def distance_for_objects(self, second=False):
        box = self.distance2 if second else self.distance
        if box is None:
            return None
        field = self.direction2 if second else self.direction
        count_box = self.quantity2 if second else self.quantity
        direction = App.Vector(0, 1, 0) if second else App.Vector(1, 0, 0)
        if field.first is not None:
            try:
                direction = patterns.world_direction(pick_ref(field.first))
            except Exception:
                pass
        count = max(count_box.value() if count_box is not None else 2, 2)
        if self.bodies_mode():
            shapes = [geometry.global_shape(b) for b in self.chosen_bodies()]
            if not shapes:
                return None
            size = max(hi - lo for lo, hi in (_span(s, direction) for s in shapes))
            value = 2.0 * size
        else:
            features = self.chosen_features()
            if not features:
                return None
            body = context.body_of(features[0])
            if body is None:
                return None
            spans = []
            for feature in features:
                if feature_pick.is_group(feature):
                    spans.append(_span(patterns.group_tool(feature), direction))
                    continue
                spans.append(_span(patterns.feature_tool(feature), direction))
            size = max(hi - lo for lo, hi in spans)
            value = 2.0 * size
            body_hi = _span(geometry.global_shape(body), direction)[1]
            room = body_hi - max(hi for lo, hi in spans)
            if room > TOL and value * (count - 1) > room:
                value = room / (count - 1)
        return round(value, 3) if value > 1e-6 else None

    def suggest_distance(self):
        for second in (False, True):
            box = self.distance2 if second else self.distance
            if box is None:
                continue
            suggested = self._suggested2 if second else self._suggested
            if suggested is not None and abs(box.hd_value() - suggested) > 1e-9:
                continue
            try:
                value = self.distance_for_objects(second)
            except Exception:
                value = None
            if value is None:
                continue
            if second:
                self._suggested2 = value
            else:
                self._suggested = value
            box.hd_set(value)

    def selection_changed(self):
        if self.direction2 is not None:
            first = self.direction2.first
            key = (first.owner.Name, first.element) if first is not None else None
            if key is not None and key != self._dir2_key and self.quantity2.value() == 1:
                self.quantity2.setValue(2)
            if key is not None:
                self.expand_direction2()
            self._dir2_key = key
        self.suggest_distance()
        self.refresh_status()

    def refresh_status(self, *args):
        self.refresh_ok()
        self.schedule_preview()
        refused = pick_message(self)
        if refused:
            self.set_status(refused)
            return
        if self.validate():
            return
        objects = self.chosen()
        names = ", ".join(self.object_label(selection.Pick(o, o, "", "")) if not context.is_body(o) else object_text(o)
                          for o in objects)
        where = target_text(self.direction.first)
        if self.kind == "rectangular":
            n, d = self.quantity.value(), self.distance.hd_value()
            spread = ("%g mm apart" % d) if self.distance_type.currentText() == "Spacing" else ("over %g mm" % d)
            text = "%d instances of %s along %s, %s" % (n, names, where, spread)
            if self.second_count() > 1:
                d2 = self.distance2.hd_value()
                how = ("every %g mm" % d2) if self.distance_type.currentText() == "Spacing" else ("over %g mm" % d2)
                text += "; direction 2: %d along %s, %s" % (self.second_count(),
                                                                  target_text(self.direction2.first), how)
                if self.symmetric2.isChecked():
                    text += ", both ways"
            warning = patterns.instances_warning(self.quantity.value(), self.second_count())
            if warning:
                text += "; " + warning
        elif self.kind == "circular":
            text = "%d instances of %s about %s over %g deg" % (self.quantity.value(), names, where,
                                                              self.angle.hd_value())
        else:
            text = "Mirror of %s about %s" % (names, where)
        if self.symmetric is not None and self.symmetric.isChecked():
            text += ", on both sides"
        text += "."
        if self.bodies_mode():
            if self.combine.isChecked():
                text += " Combine: the copies are fused into the source body."
            else:
                text += " Every copy becomes a body of its own."
        self.set_status(text)

    def schedule_preview(self, *args):
        if self._finished:
            return
        try:
            self._ghost_timer.start()
        except Exception:
            self.update_preview()

    def preview_parts(self):
        if self.validate():
            return []
        objects = self.chosen()
        bodies = self.bodies_mode()
        combine = bool(self.combine.isChecked() and bodies)
        ref = self.direction_ref() if bodies else self.feature_ref(context.body_of(objects[0]))
        if self.kind == "rectangular":
            ref2 = self.second_ref(objects, bodies)
            return patterns.preview_parts("rectangular", objects, ref, self.quantity.value(), self.distance.hd_value(),
                                          mode=self.distance_type.currentText().lower(),
                                          symmetric=self.symmetric.isChecked(), combine=combine,
                                          count2=self.second_count() if ref2 is not None else 1, ref2=ref2,
                                          value2=self.distance2.hd_value(), symmetric2=self.symmetric2.isChecked())
        if self.kind == "circular":
            return patterns.preview_parts("circular", objects, ref, self.quantity.value(), self.angle.hd_value(),
                                          symmetric=self.symmetric.isChecked(), combine=combine)
        return patterns.preview_parts("mirror", objects, ref, combine=combine)

    def update_preview(self):
        self._ghost_timer.stop()
        if self._finished:
            self.ghost.clear(forget=True)
            return
        start = time.perf_counter()
        try:
            parts = self.preview_parts()
        except Exception as exc:
            App.Console.PrintLog("[HD] pattern preview skipped: %s\n" % exc)
            parts = []
        if parts:
            self.ghost.show_instances(parts)
        else:
            self.ghost.clear()
        self.preview_ms = (time.perf_counter() - start) * 1000.0

    def _follow_picks(self):
        super()._follow_picks()
        if self._finished or self._applying or self.bodies_mode():
            return
        try:
            if any(feature_pick.is_group(p.owner) for p in self.objects.items):
                self.objects.refresh()
                self.refresh_status()
        except RuntimeError:
            pass
        except Exception as exc:
            App.Console.PrintLog("[HD] the group row was not refreshed after a recompute: %s\n" % exc)

    def cleanup(self):
        try:
            self._ghost_timer.stop()
        except Exception:
            pass
        self.ghost.clear(forget=True)
        feature_pick.clear_index()

    def prefill(self, picks):
        wanted = PLANE_TYPES if self.kind == "mirror" else AXIS_TYPES
        references = [p for p in picks if not p.element and p.owner.TypeId in wanted]
        rest = [p for p in picks if all(p is not r for r in references)]
        features = [p for p in rest if not p.element and (is_feature(p.owner) or feature_pick.is_group(p.owner))]
        if features and len(features) == len(rest):
            self.pattern_type.set_value("Features")
            self.type_changed()
        for pick in rest:
            self.objects.add_pick(pick, refresh=False)
        self.objects.refresh()
        if references:
            self.direction.set_picks([references[0]])
        if len(references) > 1 and self.direction2 is not None:
            self.direction2.set_picks([references[1]])
            self.selection_changed()
        self.set_active_field(self.direction if self.objects.items and not self.direction.items else self.objects)
        self.suggest_distance()
        self.refresh_status()

    def driven_by(self):
        if self.kind == "mirror":
            return {}
        symmetric, count = self.symmetric.isChecked(), self.quantity.value()
        if self.kind == "circular":
            angle = self.angle.hd_value()
            whole = count if abs(abs(angle) - 360.0) < 1e-6 else count - 1
            out = {"Offset": driven.part(angle, whole)} if symmetric else {"Angle": angle}
        else:
            spacing, out = self.distance_type.currentText() == "Spacing", {}
            rows = [("", count, self.distance, symmetric)]
            if self.second_count() > 1:
                rows.append(("2", self.second_count(), self.distance2, self.symmetric2.isChecked()))
                out["Occurrences2"] = self.quantity2.hd_value()
            for suffix, n, box, both in rows:
                value = box.hd_value()
                if spacing or both:
                    out["Offset" + suffix] = value if spacing else driven.part(value, n // 2)
                else:
                    out["Length" + suffix] = value
        out["Occurrences"] = self.quantity.hd_value()
        return out

    def follow_formulas(self, pattern):
        from hybriddesign.gui import commands
        step = pattern_edit.step_of(pattern)[0]
        for prop, number in self.driven_by().items():
            both = {"Occurrences": self.symmetric, "Occurrences2": self.symmetric2}.get(prop)
            if both is not None and both.isChecked() and isinstance(number, driven.Driven):
                commands.answer("%s has %d copies to both sides: how many of them stays a number, %s"
                                % (pattern.Label, driven.whole(number), number.formula))
            elif not driven.drive(step, prop, number):
                commands.answer("%s stays a number: %s of it does not follow %s" % (pattern.Label, prop, number.formula))

    def say_what_follows_nothing(self):
        boxes = [b for b in (self.quantity, self.distance, self.angle, self.quantity2, self.distance2) if b is not None]
        formulas = [v.formula for v in (b.hd_value() for b in boxes) if isinstance(v, driven.Driven)]
        if formulas:
            from hybriddesign.gui import commands
            commands.answer("Copies of a body stand where they were put: they do not follow %s" % ", ".join(formulas))

    def apply(self):
        missing = self.validate()
        if missing:
            raise HDError(missing)
        objects = self.chosen()
        bodies = self.bodies_mode()
        combine = bool(self.combine.isChecked() and bodies)
        ref = self.direction_ref() if bodies else self.feature_ref(context.body_of(objects[0]))
        if self.kind == "rectangular":
            ref2 = self.second_ref(objects, bodies)
            made = patterns.rectangular(objects, ref, self.quantity.value(), self.distance.hd_value(),
                                 count2=self.second_count() if ref2 is not None else 1, direction2_ref=ref2,
                                 spacing2=self.distance2.hd_value() if ref2 is not None else 0.0,
                                 mode=self.distance_type.currentText().lower(),
                                 symmetric=self.symmetric.isChecked(), symmetric2=self.symmetric2.isChecked(),
                                 combine=combine)
        elif self.kind == "circular":
            made = patterns.circular(objects, ref, self.quantity.value(), self.angle.hd_value(),
                                     symmetric=self.symmetric.isChecked(), combine=combine)
        else:
            made = patterns.mirror(objects, ref, combine=combine)
        if bodies:
            self.say_what_follows_nothing()
        else:
            self.follow_formulas(made)


class RectangularPatternPanel(PatternPanel):
    kind = "rectangular"
    title = "Rectangular Pattern"
    icon_name = "HD_RectangularPattern"


class CircularPatternPanel(PatternPanel):
    kind = "circular"
    title = "Circular Pattern"
    icon_name = "HD_CircularPattern"


class MirrorPanel(PatternPanel):
    kind = "mirror"
    title = "Mirror"
    icon_name = "HD_Mirror"


PANELS = {"rectangular": RectangularPatternPanel, "circular": CircularPatternPanel, "mirror": MirrorPanel}


def open(ctx, kind="rectangular"):
    PANELS[kind](ctx).show()
