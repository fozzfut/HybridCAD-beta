# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Pattern: the panel of a pattern or a mirror on one that is there (ops/pattern_edit.py, gui/edit_extrude.py)."""
import FreeCAD as App

from hybriddesign.gui import selection
from hybriddesign.gui.panels import base
from hybriddesign.gui.panels.pattern_panel import CircularPatternPanel, MirrorPanel, RectangularPatternPanel, pick_ref
from hybriddesign.ops import context, feature_pick, pattern_edit, patterns, visibility

NUMBERS = ("quantity", "distance", "angle", "quantity2", "distance2")
SWITCHES = ("symmetric", "symmetric2")


class HeldPick(selection.Pick):
    __slots__ = ("held", "said")

    def __init__(self, feature, held):
        super().__init__(feature, feature, "", "")
        self.held, self.said = held, "as it was made"


def _pick(feature, ref):
    if isinstance(ref, patterns.Held):
        return HeldPick(feature, ref)
    return selection.Pick(ref[0], ref[0], ref[1], ref[1])


def _same(pick, ref):
    if isinstance(pick, HeldPick) or isinstance(ref, patterns.Held):
        return isinstance(pick, HeldPick) and (ref is None or isinstance(ref, patterns.Held))
    return (pick is not None and ref is not None and pick.owner.Name == ref[0].Name
            and pick.owner.Document is ref[0].Document and (pick.element or "") == ref[1])


class _Edit(object):
    bodies = False

    def __init__(self, ctx):
        self.feature, self._shown = ctx["edit_feature"], None
        self.edited = self.feature.Document.Name, self.feature.Name
        super().__init__(ctx)
        self._roll_back()

    def _roll_back(self):
        self._shown = visibility.roll_back(self.feature)
        if self._shown is None and self.bodies:
            self._shown = visibility.Shown([self.feature.Name] if self.feature.Visibility else [])
            self.feature.Visibility = False

    def build(self, form):
        super().build(form)
        self.form.setWindowTitle("Edit %s" % self.feature.Label)
        for row in (self.pattern_type, self.combine):
            row.setVisible(False)
            if form.labelForField(row) is not None:
                form.labelForField(row).setVisible(False)

    def prefill(self, picks):
        was = pattern_edit.read(self.feature)
        self.bodies = was["bodies"]
        self.pattern_type.set_value("Bodies" if self.bodies else "Features")
        self.type_changed()
        self.combine.setChecked(patterns.is_body_pattern(self.feature))
        self._put(self.objects, [(o, "") for o in was["objects"]])

        self.objects.setEnabled(not self.bodies and was["step"] is self.feature)
        self._put(self.direction, [was["direction"]])
        if self.quantity is not None:
            self.quantity.hd_set(was["count"])
            (self.distance if self.kind == "rectangular" else self.angle).hd_set(was["value"])
            self.symmetric.setChecked(was["symmetric"])
        if self.kind == "rectangular":
            self.distance_type.setCurrentIndex(0 if was["mode"] == "spacing" else 1)
            if was["direction2"] is not None and was["count2"] > 1:
                self._put(self.direction2, [was["direction2"]])
                self._dir2_key = self.direction2.first.owner.Name, self.direction2.first.element
                self.quantity2.hd_set(was["count2"])
                self.distance2.hd_set(was["value2"])
                self.symmetric2.setChecked(was["symmetric2"])
                self.expand_direction2()
        self.set_active_field(None)
        self.refresh_status()

    def _put(self, field, refs):
        field.items = [_pick(self.feature, ref) for ref in refs if ref is not None]
        field.refresh()

    def suggest_distance(self):
        pass

    def broken_base(self, body):
        return ""

    def occurrence_applies(self):
        return True

    def _ref_now(self, field, key):
        was = pattern_edit.read(self.feature)
        return was["held"][key] if _same(field.first, was[key]) else pick_ref(field.first)

    def direction_ref(self):
        if not self.bodies or self.direction.first is None:
            return super().direction_ref()
        return self._ref_now(self.direction, "direction")

    def second_ref(self, objects, bodies):
        if not self.bodies or self.second_count() < 2 or self.direction2.first is None:
            return super().second_ref(objects, bodies)
        return self._ref_now(self.direction2, "direction2")

    def check_direction(self, pick):
        if self.feature in pick.owner.OutListRecursive:
            return "%s is made of %s: pick something that is there before it" % (pick.owner.Label, self.feature.Label)
        return super().check_direction(pick)

    def preview_parts(self):
        if not self.bodies:
            return super().preview_parts()
        if self.validate():
            return []
        grid = {}
        if self.kind == "rectangular":
            grid = dict(count2=self.second_count(), ref2=self.second_ref(self.chosen(), True),
                        value2=self.distance2.hd_value(), symmetric2=self.symmetric2.isChecked(),
                        mode=self.distance_type.currentText().lower())
        if self.kind != "mirror":
            grid.update(count=self.quantity.value(), symmetric=self.symmetric.isChecked(),
                        value=(self.distance if self.kind == "rectangular" else self.angle).hd_value())
        return pattern_edit.preview(self.feature, self.direction_ref(), kind=self.kind, **grid)

    def refresh_status(self, *args):
        super().refresh_status(*args)
        if self.bodies and not self.validate() and patterns.is_body_mirror(self.feature):
            self.set_status("%s: the mirror image of %s" % (context.body_of(self.feature).Label, self.chosen()[0].Label))

    def _object_error(self, pick, others):
        if self.bodies:
            return None
        owner, rows = pick.owner, list(context.body_of(self.feature).Group)
        if feature_pick.is_group(owner) and self.objects.isEnabled():
            return "%s is a pattern: a pattern of it is an operation of its own" % owner.Label
        if owner in rows and self.feature in rows and rows.index(owner) >= rows.index(self.feature):
            return "%s comes after %s" % (owner.Label, self.feature.Label)
        return super()._object_error(pick, others)

    def arguments(self):
        was, body, out = pattern_edit.read(self.feature), context.body_of(self.feature), {}

        def ref_of(field):
            return pick_ref(field.first) if self.bodies else self.feature_ref(body, field)
        if self.objects.isEnabled() and [o.Name for o in self.chosen()] != [o.Name for o in was["objects"]]:
            out["objects"] = self.chosen()
        if not _same(self.direction.first, was["direction"]):
            out["direction"] = ref_of(self.direction)
        if self.kind == "mirror":
            return out
        out.update(count=self.quantity.value(), symmetric=self.symmetric.isChecked(),
                   value=(self.distance if self.kind == "rectangular" else self.angle).hd_value())
        if self.kind == "rectangular":
            out.update(mode=self.distance_type.currentText().lower(), count2=self.second_count())
            if self.second_count() > 1:
                out.update(value2=self.distance2.hd_value(), symmetric2=self.symmetric2.isChecked())
                if not _same(self.direction2.first, was["direction2"]):
                    out["direction2"] = ref_of(self.direction2)
        return out

    def _draw_as_it_was(self):
        shown, self._shown = self._shown, None
        if shown is not None:
            visibility.put_back(self.feature, shown)

    def cleanup(self):
        super().cleanup()
        self._draw_as_it_was()

    def apply(self):
        arguments = self.arguments()
        self._draw_as_it_was()
        self.open_step()
        try:
            if self.bodies:
                pattern_edit.change_bodies(self.feature, **arguments)
                self.say_what_follows_nothing()
            else:
                pattern_edit.change(self.feature, **arguments)
                self.follow_formulas(self.feature)
        except Exception:
            self.ctx["abort"]()
            self._roll_back()
            raise

    def form_values(self):
        return dict([(name, getattr(self, name).hd_value()) for name in NUMBERS if getattr(self, name) is not None],
                    distance_type=self.distance_type.currentIndex() if self.distance_type is not None else None,
                    switches=[getattr(self, name) is not None and getattr(self, name).isChecked() for name in SWITCHES],
                    picks=[[p.held if isinstance(p, HeldPick) else (p.owner.Name, p.element or "") for p in f.items]
                           for f in self.fields])

    def reopen_after(self, reason):
        from PySide import QtCore
        edited, values = self.edited, self.form_values()
        QtCore.QTimer.singleShot(0, lambda: reopen(edited, values, reason))
        return True


class RectangularPatternEdit(_Edit, RectangularPatternPanel):
    pass


class CircularPatternEdit(_Edit, CircularPatternPanel):
    pass


class MirrorEdit(_Edit, MirrorPanel):
    pass


PANELS = {"rectangular": RectangularPatternEdit, "circular": CircularPatternEdit, "mirror": MirrorEdit}


def reopen(edited, values, reason):
    from hybriddesign.gui import edit_extrude
    doc = App.listDocuments().get(edited[0])
    feature = doc.getObject(edited[1]) if doc is not None else None
    if feature is None or not edit_extrude.edit(feature):
        App.Console.PrintLog("[HD] Edit Pattern did not open again on %s\n" % edited[1])
        return False
    panel = base.active_panel()
    if not isinstance(panel, _Edit):
        return False
    for field, picks in zip(panel.fields, values["picks"]):
        panel._put(field, [p if isinstance(p, patterns.Held) else (doc.getObject(p[0]), p[1]) for p in picks
                           if isinstance(p, patterns.Held) or doc.getObject(p[0]) is not None])
    if values["distance_type"] is not None:
        panel.distance_type.setCurrentIndex(values["distance_type"])
    for name in NUMBERS:
        if name in values:
            getattr(panel, name).hd_set(values[name])
    for name, on in zip(SWITCHES, values["switches"]):
        if getattr(panel, name) is not None:
            getattr(panel, name).setChecked(on)
    panel._reported_refusal = reason
    panel.set_status(reason, error=True)
    return True


def open(ctx):
    PANELS[pattern_edit.read(ctx["edit_feature"])["kind"]](ctx).show()
