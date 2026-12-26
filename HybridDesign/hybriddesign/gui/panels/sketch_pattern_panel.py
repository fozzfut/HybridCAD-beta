# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sketch patterns in a floating panel: Rectangular, Circular and Path Pattern, and the editing of one that is there."""
from hybriddesign.gui.provider_object import provider_object
import json
import time

import FreeCAD as App
from hybriddesign import main_thread
import FreeCADGui as Gui
import Part
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.ops import sketch_pattern as sp
from hybriddesign.ops import sketch_tools as st
from hybriddesign.gui import preview, selection, sketchmode, theme
from hybriddesign.gui.panels.base import PickerField, Section, combo, quantity_box
from hybriddesign.gui.panels.floating import FloatingPanel

MODES = [("spacing", "Spacing"), ("extent", "Extent")]
ORIENTATIONS = [("identical", "As the source"), ("path", "Tangent to the path")]
MANY = 200


def copies_word(n):
    return "copy" if abs(int(n)) == 1 else "copies"


def _geo(sketch, name):
    return st.element_ref(sketch, name)


def source_name(sketch, name):
    geo, pos = _geo(sketch, name)
    if geo >= 0 and pos != sp.EDGE and not isinstance(sketch.Geometry[geo], Part.Point):
        return "Edge%d" % (geo + 1)
    return name


def accept_source(sketch, name):
    try:
        ref = sp.ref_of(sketch, name)
    except HDError as exc:
        return exc.message
    if "geo" not in ref:
        return "Only the sketch's own geometry can be patterned, not the axes or external edges"
    return None


def accept_direction(sketch, name):
    try:
        geo, pos = _geo(sketch, name)
    except HDError as exc:
        return exc.message
    if geo in (sp.H_AXIS, sp.V_AXIS) and pos == sp.EDGE:
        return None
    if pos == sp.EDGE and isinstance(st.geometry(sketch, geo), Part.LineSegment):
        return None
    return "A direction is a line or the H / V axis"


def accept_center(sketch, name):
    try:
        geo, pos = _geo(sketch, name)
    except HDError as exc:
        return exc.message
    if pos != sp.EDGE:
        return None
    if isinstance(st.geometry(sketch, geo), (Part.Circle, Part.ArcOfCircle, Part.Point)):
        return None
    return "A centre is a point, a circle, an arc or the origin"


def accept_path(sketch, name):
    try:
        geo, pos = _geo(sketch, name)
    except HDError as exc:
        return exc.message
    if pos == sp.EDGE and geo not in (sp.H_AXIS, sp.V_AXIS) and not isinstance(st.geometry(sketch, geo), Part.Point):
        return None
    return "A path is a sketch curve: a line, an arc, a circle or a chain"


class SketchPicker(PickerField):
    EMPTY_TEXT = "nothing selected"
    COUNT_TEXT = "%d selected: %s"

    def __init__(self, panel, title, multiple, accept, convert=None, required=True):
        super().__init__(panel, title, multiple, kinds=("Edge", "Vertex", ""), required=required)
        self.accept = accept
        self.convert = convert
        self._pairs = []
        self.clear_button.setToolTip("Clear the selection")

    def _normalize(self, pick):
        sketch = getattr(self.panel, "sketch", None)
        if sketch is None or pick.owner is not sketch:
            return None

        name = (pick.element or selection.sketch_element(pick.path)).split(".")[-1]
        if not name:
            return None
        if self.convert is not None:
            try:
                name = self.convert(sketch, name)
            except HDError:
                return pick
        return selection.Pick(pick.root, pick.owner, name, name, pick.point) if name != pick.element else pick

    def add_pick(self, pick, refresh=True):
        norm = self._normalize(pick)
        if norm is None:
            return False
        self.panel.hd_offer = None
        reason = self.accept(self.panel.sketch, norm.element)
        if reason:
            self.panel.hd_pick_message = reason
            self.panel.set_status(reason, error=True)
            return False
        self.panel.hd_pick_message = None
        added = super().add_pick(norm, refresh=False)
        self._sync_refs()
        if refresh:
            self.refresh()
        return added

    def _sync_refs(self):
        kept = []
        for p in self.items:
            ref = next((r for q, r in self._pairs if q is p), None)
            if ref is None:
                ref = sp.ref_of(self.panel.sketch, p.element)
            kept.append((p, ref))
        self._pairs = kept

    def sketch_refs(self):
        self._sync_refs()
        return [r for _p, r in self._pairs]

    def remember(self):
        try:
            self._sync_refs()
        except Exception:
            pass

    def follow(self):
        sketch = self.panel.sketch
        kept, pairs, changed = [], [], 0
        for pick, ref in list(self._pairs):
            if not any(pick is q for q in self.items):
                continue
            name = sp.name_of(sketch, ref)
            if name is None:
                changed += 1
                continue
            if name != pick.element:
                changed += 1
                pick = selection.Pick(pick.root, pick.owner, name, name, pick.point)
            kept.append(pick)
            pairs.append((pick, ref))
        if changed:
            self.items = kept
            self._pairs = pairs
            self.refresh()
        return changed, 0

    def _text(self):
        return ", ".join(sp.describe(self.panel.sketch, r) for r in self.sketch_refs())


def spin(value, minimum=1, maximum=1000):
    box = QtWidgets.QSpinBox()
    box.setRange(minimum, maximum)
    box.setValue(value)
    return box


class _EditWatch:
    def __init__(self, panel):
        self.panel = panel

    def slotResetEdit(self, vobj):
        self.panel.edit_ended(vobj)


class SketchPatternPanel(FloatingPanel):
    kind = None
    title = ""
    closes_with_sketch = True
    hd_pick_message = None
    hd_offer = None
    _loading = False

    def __init__(self, ctx, record=None):
        self.sketch = sketchmode.editing_sketch()
        if self.sketch is None:
            raise HDError("A sketch pattern works inside a sketch", "Open a sketch, or start one with Create Sketch")
        self.record = record
        self.result = None
        super().__init__(ctx)

    def show(self):
        super().show()
        self._edit_watch = _EditWatch(self)
        try:
            main_thread.add_gui_observer(self._edit_watch)
        except Exception as exc:
            self._edit_watch = None
            App.Console.PrintLog("[HD] the sketch pattern panel cannot watch the sketch edit: %s\n" % exc)

    def edit_ended(self, vobj):
        if self._finished or self._applying:
            return
        obj = provider_object(vobj)
        if obj is None:
            return
        try:
            ours = obj.Name == self.sketch.Name and obj.Document.Name == self.sketch.Document.Name
        except ReferenceError:
            ours = True
        if ours:
            QtCore.QTimer.singleShot(0, self.reject)

    def slotChangedObject(self, obj, prop):
        try:
            if obj.Name != self.sketch.Name or obj.Document.Name != self.sketch.Document.Name:
                return
            doc = obj.Document
        except Exception:
            return
        self._solved = False
        if prop != "Geometry":
            return
        self._schedule_follow(doc)

    def build(self, form):
        self.ghost = preview.Ghost()
        self.preview_ms = None
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(120)
        self._ghost_timer.timeout.connect(self.update_preview)
        self.objects = SketchPicker(self, "Objects", True, self.accept_object, convert=source_name)
        self.fields.append(self.objects)
        form.addRow("Objects", self.objects)
        self.build_kind(form)
        self.note = QtWidgets.QLabel("")
        self.note.setWordWrap(True)
        self.note.setVisible(False)
        form.addRow("", self.note)

    def accept_object(self, sketch, name):
        reason = accept_source(sketch, name)
        if reason:
            return reason
        gid = sp.ref_of(sketch, name).get("geo")
        owner = sp.members(sketch).get(gid)
        if owner is None:
            return None
        rec = sp.get(sketch, owner) or {}
        what = "a helper line" if gid in rec.get("helpers", []) else "a copy"
        element = sp.describe(sketch, {"geo": gid, "pos": sp.EDGE})
        if self.record is not None and owner == self.record["id"]:
            return ("%s is %s of this pattern %s: OK makes the copies again from the source, it need not be picked"
                    % (element, what, owner))
        self.hd_offer = owner
        return ("%s is %s of the pattern %s: pattern the source. To change the pattern %s, press Edit Pattern"
                % (element, what, owner, owner))

    def watch(self, *widgets):
        for w in widgets:
            for signal in ("valueChanged", "toggled", "currentIndexChanged"):
                s = getattr(w, signal, None)
                if s is not None:
                    try:
                        s.connect(self.refresh_status)
                        break
                    except Exception:
                        continue

    def spec_for_ops(self):
        spec = {"kind": self.kind, "source": [r["geo"] for r in self.objects.sketch_refs() if "geo" in r]}
        spec.update(self.kind_spec())
        if self.record is not None:
            spec["id"] = self.record["id"]
        return spec

    def validate(self):
        if not self.objects.items:
            return "Select the sketch curves or points to pattern"
        missing = self.kind_missing()
        if missing:
            return missing
        spec = self.spec_for_ops()
        try:
            sp.transforms(self.sketch, spec)
        except HDError as exc:
            return exc.message
        refusal = getattr(self, "_refusal", None)
        if refusal is not None and refusal[0] == self._refusal_key(spec):
            return refusal[1]
        return ""

    def _refusal_key(self, spec):
        return (json.dumps(spec, sort_keys=True, default=str), self.sketch.GeometryCount, self.sketch.ConstraintCount)

    def selection_changed(self):
        self.suggest()
        self.refresh_status()

    def refresh_ok(self):
        if self._loading:
            return ""
        return super().refresh_ok()

    def refresh_status(self, *args):
        if self._loading:
            return
        self._refusal = None
        self.refresh_ok()
        self.schedule_preview()
        refused, self.hd_pick_message = self.hd_pick_message, None
        if refused:
            self.set_status(refused, error=True)
            return
        if self.validate():
            self.set_note(None)
            return
        try:
            note = self.warning()
        except HDError as exc:
            self._refusal = (self._refusal_key(self.spec_for_ops()), exc.message)
            self.refresh_ok()
            self.set_status(exc.message, error=True)
            self.set_note(exc.hint or None)
            return
        self.set_status(self.summary())
        self.set_note(note)

    def set_note(self, text):
        try:
            self.note.setText(text or "")
            self.note.setStyleSheet("color: %s;" % theme.warning_ink() if text else "")
            self.note.setVisible(bool(text))
        except RuntimeError:
            pass

    def warning(self):
        spec = self.spec_for_ops()
        notes = []
        copies = len(sp.transforms(self.sketch, spec))
        elements = copies * len(self.objects.items)
        if elements > MANY:
            notes.append("Many copies (%d elements): the sketch will solve more slowly" % elements)

        solve = not getattr(self, "_solved", False)
        report = sp.carry(self.sketch, spec, solve=solve)
        self._solved = True
        if report["unmapped"]:
            notes.append("Constraints of the source the copies do not repeat: %d (tangency or symmetry with geometry "
                         "not selected, points of the source tied to geometry not selected, direction and "
                         "DistanceX/DistanceY on turned copies)" % report["unmapped"])
        if report["free"]:
            notes.append("Degrees of freedom left on the copies: %d - that part of their size or position does not "
                         "follow the source" % report["free"])
        elif report["unmapped"]:
            notes.append("The copies' size and direction follow the source all the same (Equal/Parallel), the copies "
                         "have no freedom left")
        if self.record is not None:
            current = sp.get(self.sketch, self.record["id"])
            users = sp.user_links(self.sketch, current) if current is not None else 0
            if users:
                notes.append("Your constraints on the old copies: %d - OK deletes them with the copies" % users)
        return ". ".join(notes)

    def slotActivateDocument(self, doc):
        super().slotActivateDocument(doc)
        try:
            other = doc.Name != self._doc_name
        except Exception:
            other = False
        if other and not self._finished and not self._applying:
            QtCore.QTimer.singleShot(0, self.reject)

    def schedule_preview(self, *args):
        if self._finished:
            return
        self._ghost_timer.start()

    def update_preview(self):
        self._ghost_timer.stop()
        if self._finished:
            self.ghost.clear(forget=True)
            return
        start = time.perf_counter()
        parts = []
        if not self.validate():
            try:
                parts = sp.preview_parts(self.sketch, self.spec_for_ops())
            except Exception as exc:
                App.Console.PrintLog("[HD] sketch pattern preview skipped: %s\n" % exc)
        if parts:
            self.ghost.show_instances(parts)
        else:
            self.ghost.clear()
        self.preview_ms = (time.perf_counter() - start) * 1000.0

    def cleanup(self):
        global _offer
        if self.hd_offer:
            try:
                _offer = (self.sketch.Document.Name, self.sketch.Name, self.hd_offer)
                QtCore.QTimer.singleShot(0, _drop_offer)
            except Exception:
                _offer = None
        watch, self._edit_watch = getattr(self, "_edit_watch", None), None
        if watch is not None:
            try:
                main_thread.remove_gui_observer(watch)
            except Exception:
                pass
        try:
            self._ghost_timer.stop()
        except Exception:
            pass
        self.ghost.clear(forget=True)

    def prefill(self, picks):
        self._loading = True
        try:
            if self.record is not None:
                names = [sp.name_of(self.sketch, {"geo": g, "pos": sp.EDGE}) for g in self.record["source"]]
                self.objects.set_picks([selection.Pick(self.sketch, self.sketch, n, n) for n in names if n])

                self.load_kind(sp.current_spec(self.sketch, self.record))
            else:
                for pick in picks:
                    self.objects.add_pick(pick, refresh=False)
                self.objects.refresh()
                self.prefill_kind(picks)
            self.set_active_field(next((f for f in self.fields if f.required and not f.items), self.objects))
            self.suggest()
        finally:
            self._loading = False
        self.refresh_status()

    def apply(self):
        from hybriddesign.gui import commands, context_gui
        missing = self.validate()
        if missing:
            raise HDError(missing)
        doc = self.sketch.Document

        tx = context_gui.Transaction(doc, "HD " + self.title).begin()
        try:
            if self.record is None:
                self.result = sp.create(self.sketch, self.spec_for_ops())
            else:
                self.result, _lost = sp.edit(self.sketch, self.record["id"], self.spec_for_ops())
        except Exception:
            tx.abort()
            raise
        tx.commit(recompute=False)
        try:
            self.sketch.recompute()
        except Exception as exc:
            App.Console.PrintLog("[HD] sketch %s not recomputed: %s\n" % (self.sketch.Label, exc))
        Gui.Selection.clearSelection()
        if self.result and self.result.get("free"):
            commands.report_hint("The pattern's copies have freedom left: %d (the source's constraints to geometry "
                                 "not selected were not carried over)" % self.result["free"],
                                 "Add constraints to the copies or the source")

    def build_kind(self, form):
        raise NotImplementedError

    def kind_spec(self):
        return {}

    def kind_missing(self):
        return ""

    def prefill_kind(self, picks):
        pass

    def load_kind(self, spec):
        pass

    def suggest(self):
        pass

    def summary(self):
        return ""

    def set_ref(self, field, ref):
        name = sp.name_of(self.sketch, ref) if ref else None
        field.set_picks([selection.Pick(self.sketch, self.sketch, name, name)] if name else [])


class RectangularSketchPatternPanel(SketchPatternPanel):
    kind = "rectangular"
    title = "Rectangular Pattern"
    icon_name = "HD_Sketch_RectangularPattern"

    def build_kind(self, form):
        self._suggested = 20.0
        self._dir2_key = None
        self.direction = SketchPicker(self, "Direction 1", False, accept_direction)
        self.fields.append(self.direction)
        form.addRow("Direction 1", self.direction)
        self.mode = combo([text for _k, text in MODES])
        form.addRow("Distance Type", self.mode)
        self.count = spin(3)
        form.addRow("Quantity 1", self.count)
        self.distance = quantity_box("mm", 20.0)
        form.addRow("Distance 1", self.distance)
        self.symmetric = QtWidgets.QCheckBox("Symmetric")
        form.addRow("", self.symmetric)
        self.second = Section("Direction 2", expanded=True)
        self.direction2 = SketchPicker(self, "Direction 2", False, accept_direction, required=False)
        self.direction2.setToolTip("Empty - perpendicular to direction 1")
        self.fields.append(self.direction2)
        self.second.add_row("Direction", self.direction2)
        self.count2 = spin(1)
        self.count2.setToolTip("1 - no second direction")
        self.second.add_row("Quantity", self.count2)
        self.distance2 = quantity_box("mm", 20.0)
        self.second.add_row("Distance", self.distance2)
        self.symmetric2 = QtWidgets.QCheckBox("Symmetric")
        self.second.add_row("", self.symmetric2)
        form.addRow(self.second)
        self.watch(self.mode, self.count, self.distance, self.symmetric, self.count2, self.distance2, self.symmetric2)

    def kind_spec(self):
        d1, d2 = self.direction.sketch_refs(), self.direction2.sketch_refs()
        return {"direction": d1[0] if d1 else None, "direction2": d2[0] if d2 else None,
                "mode": MODES[self.mode.currentIndex()][0], "count": self.count.value(),
                "distance": self.distance.hd_value(), "symmetric": self.symmetric.isChecked(),
                "count2": self.count2.value(), "distance2": self.distance2.hd_value(),
                "symmetric2": self.symmetric2.isChecked()}

    def kind_missing(self):
        if not self.direction.items:
            return "Pick direction 1: a line or the H / V axis"
        return ""

    def prefill_kind(self, picks):
        self.set_ref(self.direction, {"axis": "H"})

    def load_kind(self, spec):
        self.set_ref(self.direction, spec.get("direction"))
        self.set_ref(self.direction2, spec.get("direction2"))
        self.mode.setCurrentIndex([k for k, _t in MODES].index(spec.get("mode", "spacing")))
        self.count.setValue(spec.get("count", 3))
        self.distance.hd_set(spec.get("distance", 20.0))
        self.symmetric.setChecked(bool(spec.get("symmetric")))
        self.count2.setValue(spec.get("count2", 1))
        self.distance2.hd_set(spec.get("distance2", 20.0))
        self.symmetric2.setChecked(bool(spec.get("symmetric2")))
        self._suggested = None

    def selection_changed(self):
        first = self.direction2.first
        key = first.element if first is not None else None
        if key is not None and key != self._dir2_key and self.count2.value() == 1:
            self.count2.setValue(2)
        self._dir2_key = key
        super().selection_changed()

    def suggest(self):
        if self._suggested is None or abs(self.distance.hd_value() - self._suggested) > 1e-9:
            return
        refs = self.objects.sketch_refs()
        d = self.direction.sketch_refs()
        if not refs or not d:
            return
        try:
            u = sp.direction_of(self.sketch, d[0])
            ids = sp.gid_map(self.sketch)
            edges = [self.sketch.Geometry[ids[r["geo"]]].toShape() for r in refs if r.get("geo") in ids]
            size = max(e.BoundBox.XLength * abs(u.x) + e.BoundBox.YLength * abs(u.y) for e in edges)
        except Exception:
            return
        value = round(2.0 * size, 3) if size > 1e-6 else 20.0
        self._suggested = value
        self.distance.hd_set(value)

    def summary(self):
        n1, n2 = self.count.value(), self.count2.value()
        d1 = sp.describe(self.sketch, self.direction.sketch_refs()[0])
        how = "every" if MODES[self.mode.currentIndex()][0] == "spacing" else "over"
        text = ("%d x %d %s: %s %g mm along '%s'" % (n1, n2, copies_word(n2), how, self.distance.hd_value(), d1)
                if n2 > 1 else "%d %s: %s %g mm along '%s'" % (n1, copies_word(n1), how, self.distance.hd_value(), d1))
        if n2 > 1:
            d2 = self.direction2.sketch_refs()
            where = sp.describe(self.sketch, d2[0]) if d2 else "the perpendicular"
            text += ", %s %g mm along '%s'" % (how, self.distance2.hd_value(), where)
        return text + ". The copies are constrained to the source: size and step change together."


class CircularSketchPatternPanel(SketchPatternPanel):
    kind = "circular"
    title = "Circular Pattern"
    icon_name = "HD_Sketch_CircularPattern"

    def build_kind(self, form):
        self.center = SketchPicker(self, "Centre", False, accept_center)
        self.fields.append(self.center)
        form.addRow("Centre", self.center)
        self.count = spin(3)
        form.addRow("Quantity", self.count)
        self.angle = quantity_box("deg", 360.0, -360.0, 360.0)
        self.angle.setToolTip("360° - a full circle")
        form.addRow("Angle", self.angle)
        self.symmetric = QtWidgets.QCheckBox("Symmetric")
        form.addRow("", self.symmetric)
        self.watch(self.count, self.angle, self.symmetric)

    def kind_spec(self):
        c = self.center.sketch_refs()
        return {"center": c[0] if c else None, "count": self.count.value(), "angle": self.angle.hd_value(),
                "symmetric": self.symmetric.isChecked()}

    def kind_missing(self):
        return "" if self.center.items else "Pick the centre: a point, a circle, an arc or the origin"

    def load_kind(self, spec):
        self.set_ref(self.center, spec.get("center"))
        self.count.setValue(spec.get("count", 3))
        self.angle.hd_set(spec.get("angle", 360.0))
        self.symmetric.setChecked(bool(spec.get("symmetric")))

    def summary(self):
        a = self.angle.hd_value()
        span = "a full circle" if abs(abs(a) - 360.0) < 1e-9 else "over %g°" % a
        n = self.count.value()
        return ("%d %s around '%s', %s. The copies are constrained to the source: size and step angle change together."
                % (n, copies_word(n), sp.describe(self.sketch, self.center.sketch_refs()[0]), span))


class PathSketchPatternPanel(SketchPatternPanel):
    kind = "path"
    title = "Path Pattern"
    icon_name = "HD_Sketch_PathPattern"

    def build_kind(self, form):
        self._suggested = None
        self._shown = None
        self.path = SketchPicker(self, "Path", True, accept_path)
        self.fields.append(self.path)
        form.addRow("Path", self.path)
        self.mode = combo([text for _k, text in MODES], 1)
        form.addRow("Distance Type", self.mode)
        self.count = spin(3)
        form.addRow("Quantity", self.count)
        self.distance = quantity_box("mm", 20.0)
        form.addRow("Distance", self.distance)
        self.orientation = combo([text for _k, text in ORIENTATIONS])
        form.addRow("Orientation", self.orientation)
        self.flip = QtWidgets.QCheckBox("Reverse Direction")
        form.addRow("", self.flip)
        self.watch(self.mode, self.count, self.distance, self.orientation, self.flip)

        self.mode.currentIndexChanged.connect(self._suggest_and_refresh)
        self.flip.toggled.connect(self._suggest_and_refresh)

    def _suggest_and_refresh(self, *_args):
        if self.suggest():
            self.refresh_status()

    def _typed(self):
        return self._suggested is None or abs(self.distance.hd_value() - self._shown) > 1e-9

    def _distance(self):
        return self.distance.hd_value() if self._typed() else self._suggested

    def kind_spec(self):
        return {"path": self.path.sketch_refs(), "mode": MODES[self.mode.currentIndex()][0],
                "count": self.count.value(), "distance": self._distance(),
                "orientation": ORIENTATIONS[self.orientation.currentIndex()][0], "flip": self.flip.isChecked()}

    def kind_missing(self):
        return "" if self.path.items else "Pick the path: a sketch curve or a chain of curves"

    def load_kind(self, spec):
        names = [sp.name_of(self.sketch, r) for r in spec.get("path", [])]
        self.path.set_picks([selection.Pick(self.sketch, self.sketch, n, n) for n in names if n])
        self.mode.setCurrentIndex([k for k, _t in MODES].index(spec.get("mode", "spacing")))
        self.count.setValue(spec.get("count", 3))
        self.distance.hd_set(spec.get("distance", 20.0))
        self.orientation.setCurrentIndex([k for k, _t in ORIENTATIONS].index(spec.get("orientation", "identical")))
        self.flip.setChecked(bool(spec.get("flip")))
        self._suggested = self._shown = None

    def suggest(self):
        if MODES[self.mode.currentIndex()][0] != "extent" or not self.path.items or not self.objects.items:
            return False
        if self._suggested is not None and self._typed():
            return False
        if self._suggested is None and self.record is not None:
            return False
        try:
            room = sp.path_room(self.sketch, dict(self.spec_for_ops(), distance=1.0, mode="spacing"))
        except HDError:
            return False
        held = self.distance.blockSignals(True)
        try:
            self.distance.hd_set(room)
        finally:
            self.distance.blockSignals(held)
        self._suggested, self._shown = room, self.distance.hd_value()
        return True

    def summary(self):
        how = "every" if MODES[self.mode.currentIndex()][0] == "spacing" else "over"
        n = self.count.value()
        return ("%d %s along the path, %s %g mm, orientation: %s. The copies are constrained to the source: size and step change together."
                % (n, copies_word(n), how, self.distance.hd_value(),
                   ORIENTATIONS[self.orientation.currentIndex()][1].lower()))


PANELS = {"rectangular": RectangularSketchPatternPanel, "circular": CircularSketchPatternPanel,
          "path": PathSketchPatternPanel}


def open(ctx, kind):
    PANELS[kind](ctx).show()


_offer = None


def _drop_offer():
    global _offer
    _offer = None


def _selected_pattern(sketch):
    from hybriddesign.gui import sketch_tools
    for name in sketch_tools.selected_elements(sketch):
        if name.startswith("Constraint"):
            try:
                rec = sp.find_by_constraint(sketch, int(name[len("Constraint"):]) - 1)
            except ValueError:
                rec = None
        else:
            try:
                geo, _pos = st.element_ref(sketch, name)
            except HDError:
                continue
            rec = sp.find(sketch, geo) if geo >= 0 else None
        if rec is not None:
            return rec
    return None


def open_edit(ctx):
    from hybriddesign.gui import commands
    global _offer
    offer, _offer = _offer, None
    sketch = sketchmode.editing_sketch()
    if sketch is None:
        commands.report_hint("Edit Pattern works inside a sketch", "Open the sketch that holds the pattern")
        return None
    rec = _selected_pattern(sketch)
    if rec is None and offer is not None and offer[:2] == (sketch.Document.Name, sketch.Name):
        rec = sp.get(sketch, offer[2])
    if rec is not None:
        PANELS[rec["kind"]](ctx, record=rec).show()
        return True
    commands.report_hint("Edit Pattern: select an element of the pattern - its source, a copy, a helper line "
                         "or a dimension",
                         "Then press Edit Pattern again")
    return None


def left_sketch():
    from hybriddesign.gui.panels import base
    panel = base.active_panel()
    if panel is not None and getattr(panel, "closes_with_sketch", False):
        panel.reject()
