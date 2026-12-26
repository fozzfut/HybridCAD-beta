# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Hole: pick a face and a point on it, no sketch needed."""
import math

import FreeCAD as App
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.gui import formula_box, preview, selection
from hybriddesign.ops import context, geometry, hole
from hybriddesign.gui.panels.base import BasePanel, Section, SegmentedChoice, combo, quantity_box
from hybriddesign.gui.panels.extrude_panel import hide_profile_sketch
from hybriddesign.gui.panels.component_dialog import (TargetPicker, object_text, pick_message, resolved_body,
                                                      target_text)

THREAD_TYPES = ["ISOMetricProfile", "ISOMetricFineProfile", "UNC", "UNF", "UNEF", "NPT", "BSP", "BSW", "BSF"]
SIZES = ["M2", "M2.5", "M3", "M4", "M5", "M6", "M8", "M10", "M12", "M16", "M20"]


PLACEMENTS = [("At Point", "At Point (single hole): a flat or cylindrical face and a point on it; "
                           "optionally a circle to be concentric to, or two edges to measure from", ""),
              ("From Sketch", "From Sketch (multiple holes): one hole at every sketch point you pick", "")]
HOLE_TYPES = [("Simple", "Simple hole", "PartDesign_Hole"),
              ("Counterbore", "Counterbore: a flat-bottomed seat for a cap screw head",
               "PartDesign_SubtractiveCylinder"),
              ("Countersink", "Countersink: a cone for a flat-head screw", "PartDesign_SubtractiveCone")]
TAP_TYPES = [("Simple", "Simple: the diameter is yours to give", "PartDesign_Hole"),
             ("Clearance", "Clearance: sized to pass a screw of the chosen size",
              "TechDraw_DiameterDimension"),
             ("Tapped", "Tapped: a threaded hole for the chosen size", "PartDesign_SubtractiveHelix")]
EXTENTS = [("Distance", "Distance: drilled to the depth below", "TechDraw_LengthDimension"),
           ("All", "All: through everything", "Part_Cut")]
DRILL_POINTS = [("Flat", "Flat bottom", "PartDesign_SubtractiveCylinder"),
                ("Angle", "Angled bottom, the 118 degree tip a twist drill leaves (Fusion's default)",
                 "PartDesign_SubtractiveCone")]
DEFAULT_DRILL_POINT = 1
FITS = [("Normal", "Normal fit", ""), ("Close", "Close fit", ""), ("Loose", "Loose fit", "")]


SEAT_FIELDS = {"counterbore": ("cb_dia", "cb_depth"), "countersink": ("cs_dia", "cs_angle")}

TOL = hole.TOL


class ChoiceRow(SegmentedChoice):
    def currentIndex(self):
        for index, button in enumerate(self.buttons):
            if button.isChecked():
                return index
        return 0

    def setCurrentIndex(self, index):
        if 0 <= index < len(self.buttons):
            self.buttons[index].setChecked(True)
            self._pick(index)

    def currentText(self):
        return str(self.value())


FacePicker = TargetPicker


def _feature(pick):
    owner = pick.owner
    return owner.Tip if owner.TypeId == "PartDesign::Body" else owner


class HolePanel(BasePanel):
    title = "Hole"
    converts_external = True

    def build(self, form):
        self.ghost = preview.Ghost()
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(60)
        self._ghost_timer.timeout.connect(self.update_preview)
        self._surface = {}
        self._kinds = {}
        self._offset_pair = None
        self.placement = self._row(form, "Placement", ChoiceRow(PLACEMENTS))

        self.face = FacePicker(self, "Face / Point", kinds=("Face",))
        self.fields.append(self.face)
        self._row(form, "Face", self.face)
        self.refs = TargetPicker(self, "Reference", multiple=True, kinds=("Edge", "Face"),
                                 validate=self._reference_problem, required=False)
        self.fields.append(self.refs)
        self._row(form, "Reference", self.refs)
        self.offset1 = self._row(form, "Offset 1", quantity_box("mm", 0.0, 0.0))
        self.offset2 = self._row(form, "Offset 2", quantity_box("mm", 0.0, 0.0))
        self.points = TargetPicker(self, "Sketch Points", multiple=True, kinds=("Vertex",),
                                   validate=self._sketch_point_problem)
        self.points.sketch_points = True
        self.fields.append(self.points)
        self._row(form, "Sketch Points", self.points)
        self.hole_type = self._row(form, "Hole Type", ChoiceRow(HOLE_TYPES))
        self.tap = self._row(form, "Hole Tap Type", ChoiceRow(TAP_TYPES))
        self.size = QtWidgets.QComboBox()
        self.size.setEditable(True)
        for s in SIZES:
            self.size.addItem(s)
        self.size.setCurrentText("M6")
        self._row(form, "Size", self.size)
        self.diameter = self._row(form, "Diameter", quantity_box("mm", 6.0, 0.01))

        bore, sink = (hole.seat(kind, (THREAD_TYPES[0], "M6")) for kind in ("counterbore", "countersink"))
        self.cb_dia = self._row(form, "Counterbore Diameter", quantity_box("mm", bore[0], 0.01))
        self.cb_depth = self._row(form, "Counterbore Depth", quantity_box("mm", bore[1], 0.01))
        self.cs_dia = self._row(form, "Countersink Diameter", quantity_box("mm", sink[0], 0.01))
        self.cs_angle = self._row(form, "Countersink Angle", quantity_box("deg", sink[1], 1, 179))

        self._own, self._seating = set(), False
        self.seat_note = self._row(form, "", QtWidgets.QLabel())
        self.seat_note.setWordWrap(True)
        self.seat_note.linkActivated.connect(lambda *_a: self.follow_the_screw())
        self.extent = self._row(form, "Extents", ChoiceRow(EXTENTS))
        self.depth = self._row(form, "Depth", quantity_box("mm", 10.0, 0.01))
        self.drill = self._row(form, "Drill Point", ChoiceRow(DRILL_POINTS, DEFAULT_DRILL_POINT))
        formula_box.keep(self.diameter, self.cb_dia, self.cb_depth, self.cs_dia, self.cs_angle, self.depth)

        self.settings = Section("Shape Settings")
        self.thread_type = self._row(self.settings, "Thread Type", combo(THREAD_TYPES))
        self.fit = self._row(self.settings, "Fit", ChoiceRow(FITS))
        self.modeled = self._row(self.settings, "", QtWidgets.QCheckBox("Modeled thread"))
        form.addRow(self.settings)

        self.placement.changed.connect(self._placement_changed)
        for w in (self.hole_type, self.tap, self.extent, self.drill):
            w.changed.connect(self.refresh_visibility)

        self.size.currentTextChanged.connect(lambda *args: (self.fit_seat(), self.refresh_status()))
        self.thread_type.currentIndexChanged.connect(lambda *args: (self.fit_seat(), self.refresh_status()))
        for kind in SEAT_FIELDS:
            for name in SEAT_FIELDS[kind]:
                getattr(self, name).valueChanged.connect(lambda *_a, k=kind, n=name: self._seat_given(k, n))
        for w in (self.diameter, self.depth, self.cb_dia, self.cb_depth, self.cs_dia, self.cs_angle,
                  self.offset1, self.offset2):
            self._on_edit(w)
        self.refresh_visibility()

    def _row(self, form, label, widget):
        if isinstance(form, Section):
            form.add_row(label, widget)
            widget.hd_form = form.form
        else:
            form.addRow(label, widget)
            widget.hd_form = form
        widget.hd_wanted = True
        return widget

    def _on_edit(self, widget):
        typed = getattr(widget, "valueChanged", None)
        if typed is not None:
            typed.connect(self.schedule_preview)
        signal = getattr(widget, "editingFinished", None)
        if signal is None:
            return False
        try:
            signal.connect(self.refresh_status)
            return True
        except Exception:
            return False

    def _seat_kind(self):
        return (None, "counterbore", "countersink")[self.hole_type.currentIndex()]

    def _seat(self, kind):
        return hole.seat(kind, (self.thread_type.currentText(), self.size.currentText().strip()))

    def _seat_given(self, kind, name):
        if self._seating:
            return
        self._keep_own(kind, name, self._seat(kind))
        self._say_seat()

    def _keep_own(self, kind, name, seat):
        value = getattr(self, name).hd_value()
        wanted = seat[SEAT_FIELDS[kind].index(name)] if seat else None
        follows = wanted is not None and abs(float(value) - wanted) < 1e-6 and not getattr(value, "formula", "")
        (self._own.discard if follows else self._own.add)(name)

    def fit_seat(self):
        for kind, names in SEAT_FIELDS.items():
            seat = self._seat(kind)
            for n, name in enumerate(names):
                if name in self._own:
                    self._keep_own(kind, name, seat)
                elif seat is not None:
                    self._seating = True
                    try:
                        getattr(self, name).hd_set(seat[n])
                    finally:
                        self._seating = False
        self._say_seat()

    def follow_the_screw(self):
        self._own -= set(SEAT_FIELDS.get(self._seat_kind(), ()))
        self.fit_seat()
        self.refresh_status()

    def _say_seat(self):
        kind = self._seat_kind()
        seat, size = self._seat(kind) if kind else None, self.size.currentText().strip()
        text = ""
        if seat is not None and self.tap.currentIndex() > 0:
            what = "%g mm, %g mm deep" % seat[:2] if kind == "counterbore" else "%g mm, %g°" % seat[:2]
            text = "%s for %s" % (seat[2], size) if not self._own.intersection(SEAT_FIELDS[kind]) else \
                "%s for %s: %s. <a href=\"seat\">Use it</a>" % (seat[2], size, what)
        self.seat_note.setText(text)
        self._show(self.seat_note, bool(text))

    def _seat_problem(self):
        kind = self._seat_kind()
        if kind is None or self.tap.currentIndex() == 0 or self._seat(kind) is not None \
                or self._own.issuperset(SEAT_FIELDS[kind][:1 if kind == "countersink" else 2]):
            return ""
        return "There is no standard %s for %s here: enter its diameter%s" % (
            kind, self.size.currentText().strip(), " and depth" if kind == "counterbore" else "")

    def from_sketch(self):
        return self.placement.currentIndex() == 1

    def prefill(self, picks):
        vertices = [p for p in picks if p.element.startswith("Vertex")
                    and p.owner.isDerivedFrom("Part::Part2DObject")]
        faces = [p for p in picks if p.element.startswith("Face")]
        if vertices and not faces:
            self.placement.setCurrentIndex(1)
            self.points.set_picks(vertices)
        else:
            flat = [p for p in faces if self.surface_of(p) == "plane"]
            face = flat[0] if flat else (faces[0] if faces else None)
            self.face.set_picks([face] if face is not None else [])
            for p in picks:
                if p is face or not p.element.startswith(("Edge", "Face")):
                    continue
                self.refs.add_pick(p)
            self.set_active_field(self.face if not self.face.items else self.refs)
        self._sync_offsets()
        self.refresh_visibility()

    def _placement_changed(self, *args):
        if self.from_sketch():
            self.set_active_field(self.points)
        else:
            self.set_active_field(self.face if not self.face.items else self.refs)
        self.refresh_visibility()

    def addSelection(self, doc_name, obj_name, sub_name, pnt):
        if self.active_field is self.refs and not self._finished:
            try:
                last = selection.picks(self.doc)[-1:]
            except Exception:
                last = []
            if last and last[0].element.startswith("Face"):
                same = self.face.first is not None and (self.face.first.owner.Name, self.face.first.element) == \
                    (last[0].owner.Name, last[0].element)
                if same or self.reference_kind(last[0]) is None:
                    self.active_field = self.face
        super().addSelection(doc_name, obj_name, sub_name, pnt)

    def advance_field(self):
        if self._finished or self.active_field is None:
            return
        if self.active_field is self.face and not self.from_sketch():
            self.set_active_field(self.refs)
            return
        super().advance_field()

    def selection_changed(self):
        self._sync_offsets()
        self.refresh_visibility()

    def target_body(self, pick):
        face_body = resolved_body(pick) if pick is not None else None
        given = self.ctx.get("body")
        if given is not None:
            return given, face_body
        return context.active_body(self.doc) or face_body, face_body

    def surface_of(self, pick):
        key = (pick.owner.Name, pick.element)
        if key not in self._surface:
            answer = "plane"
            try:
                owner = _feature(pick)
                if owner is not None and pick.element:
                    face = geometry.sub_shape(owner, pick.element)
                    answer = ("plane" if geometry.is_planar(face)
                              else "cylinder" if geometry.is_cylindrical(face) else "other")
            except Exception:
                answer = "plane"
            self._surface[key] = answer
        return self._surface[key]

    def face_is_flat(self, pick):
        return self.surface_of(pick) == "plane"

    def reference_kind(self, pick):
        key = (pick.owner.Name, pick.element)
        if key not in self._kinds:
            answer = None
            try:
                shape = geometry.sub_shape(_feature(pick), pick.element)
                if pick.element.startswith("Edge"):
                    import Part
                    if isinstance(shape.Curve, Part.Circle):
                        answer = "circle"
                    elif isinstance(shape.Curve, Part.Line):
                        answer = "line"
                elif pick.element.startswith("Face") and geometry.is_cylindrical(shape):
                    answer = "circle"
            except Exception:
                answer = None
            self._kinds[key] = answer
        return self._kinds[key]

    def _reference_problem(self, pick):
        kind = self.reference_kind(pick)
        if kind is None:
            return "A reference is a circular edge, a cylindrical face or a straight edge"
        held = [self.reference_kind(p) for p in self.refs.items]
        if kind != "line" or "circle" in held:
            self.refs.items = []
        elif len(held) >= 2:
            self.refs.items = self.refs.items[1:]
        return None

    @staticmethod
    def _sketch_point_problem(pick):
        if not pick.owner.isDerivedFrom("Part::Part2DObject"):
            return "Pick points of a sketch"
        return None

    def _line(self, pick):
        edge = geometry.sub_shape(_feature(pick), pick.element)
        a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        direction = b - a
        direction.normalize()
        return a, direction

    def reference_state(self):
        items = self.refs.items
        if not items:
            return None, ""
        kinds = [self.reference_kind(p) for p in items]
        if kinds == ["circle"]:
            return "concentric", ""
        if kinds == ["line"]:
            return None, "Pick a second straight edge to measure the hole from"
        if kinds == ["line", "line"]:
            try:
                (_, u1), (_, u2) = self._line(items[0]), self._line(items[1])
                if u1.cross(u2).Length < 1e-9:
                    return None, "The two edges are parallel; pick two that meet at an angle"
            except Exception:
                pass
            return "offsets", ""
        return None, "Pick one circle, or two straight edges"

    def _sync_offsets(self):
        kind, _ = self.reference_state()
        pair = tuple((p.owner.Name, p.element) for p in self.refs.items) if kind == "offsets" else None
        if pair == self._offset_pair:
            return
        self._offset_pair = pair
        if pair is None or self.face.first is None:
            return
        try:
            point = self.point_on_face(self.face.first)
            face = geometry.sub_shape(_feature(self.face.first), self.face.first.element)
            _, normal = geometry.face_plane(face)
            for box, pick in zip((self.offset1, self.offset2), self.refs.items):
                a, u = self._line(pick)
                a = geometry.project_to_plane(a, point, normal)
                d = point - a
                box.hd_set(round((d - u * d.dot(u)).Length, 4))
        except Exception:
            pass

    def _value(self, widget, fallback=0.0):
        try:
            return float(widget.hd_value())
        except Exception:
            return fallback

    def validate(self):
        self._update_offset_rows()
        target, missing = self._place_problem()
        return missing or self._size_problem() or self.broken_base(target)

    def _place_problem(self):
        if self.from_sketch():
            if not self.points.items:
                return None, "Select sketch points"
            pick = self.points.first
            target, owner_body = self.target_body(pick)
            if target is None:
                return None, "Activate a body to put the holes in"
            if owner_body is None:
                return None, "%s does not belong to a body" % target_text(pick)
        else:
            kind, problem = self.reference_state()
            pick = self.face.first
            if pick is None and kind == "concentric":
                pick = self.refs.first
            if pick is None:
                return None, "Select a face for the hole"
            target, face_body = self.target_body(pick)
            if target is None:
                return None, "Activate a body to put the hole in"
            if face_body is None:
                return None, "%s does not belong to a body" % target_text(pick)
            if self.face.first is not None:
                surface = self.surface_of(self.face.first)
                if surface == "other":
                    return None, "Pick a flat or a cylindrical face"
                if surface == "cylinder" and self.refs.items:
                    return None, "A hole on a cylindrical face takes no reference; clear Reference"
            if problem:
                return None, problem
            if kind == "offsets" and self.face.first is None:
                return None, "Select the face the offsets lie on"
        return target, ""

    def _size_problem(self):
        tap = self.tap.currentIndex()
        if tap > 0 and not self.size.currentText().strip():
            return "Enter a thread size"
        no_seat = self._seat_problem()
        if no_seat:
            return no_seat
        hole_type = self.hole_type.currentIndex()
        through = self.extent.currentIndex() == 1
        depth = self._value(self.depth)
        diameter = self._value(self.diameter)
        if hole_type == 1:
            cb_depth = self._value(self.cb_depth)
            equal = not through and abs(cb_depth - depth) <= TOL
            if not through and cb_depth > depth + TOL:
                return "Counterbore depth cannot exceed the hole depth"
            if equal and self.drill.currentIndex() == 1:
                return "A counterbore as deep as the hole needs Drill Point Flat"
            if tap == 0 and not equal and self._value(self.cb_dia) <= diameter:
                return "Counterbore diameter must be larger than the hole diameter"
        elif hole_type == 2 and tap == 0:
            cs_dia = self._value(self.cs_dia)
            if cs_dia <= diameter:
                return "Countersink diameter must be larger than the hole diameter"
            angle = self._value(self.cs_angle, 90.0)
            if not through and 0 < angle < 180:
                reach = (cs_dia - diameter) / 2.0 / math.tan(math.radians(angle / 2.0))
                if reach >= depth - TOL:
                    return "The countersink is deeper than the hole"
        return ""

    def refresh_status(self, *args):
        self.schedule_preview()
        missing = self.refresh_ok()
        message = pick_message(self)
        if message:
            self.set_status(message)
            return
        if missing:
            return
        if self.from_sketch():
            pick = self.points.first
            target, owner_body = self.target_body(pick)
            count = len(self.points.items)
            where = "%d hole%s at points of %s" % (count, "" if count == 1 else "s", pick.owner.Label)
            if target is owner_body:
                self.set_status("%s, in %s." % (where, object_text(target)))
            else:
                self.set_status("%s: they go into %s (the active body), not into %s, which owns the sketch."
                                % (where, object_text(target), object_text(owner_body)))
            return
        kind, _ = self.reference_state()
        pick = self.face.first or self.refs.first
        how = ""
        if kind == "concentric":
            how = ", concentric to %s" % self.refs.first.element
        elif kind == "offsets":
            how = ", %g mm from %s and %g mm from %s" % (self._value(self.offset1), self.refs.items[0].element,
                                                        self._value(self.offset2), self.refs.items[1].element)
        elif self.face.first is not None and self.surface_of(self.face.first) == "cylinder":
            how = ", drilled along the surface normal"
        target, face_body = self.target_body(pick)
        if target is face_body:
            self.set_status("Hole in %s, on %s%s." % (object_text(target), target_text(pick), how))
        else:
            self.set_status("The hole goes into %s (the active body), not into %s, which owns the picked face."
                            % (object_text(target), object_text(face_body)))

    def schedule_preview(self, *args):
        if self._finished:
            return
        try:
            self._ghost_timer.start()
        except RuntimeError:
            pass

    def update_preview(self):
        self._ghost_timer.stop()
        parts = []
        if not self._finished and not self.validate():
            try:
                args, kwargs = self.arguments()
                key, solid, placements = self.tool(*args, **kwargs)
                parts = [(key, solid, placements, "cut")]
            except Exception as exc:
                App.Console.PrintLog("[HD] no preview of the hole: %s\n" % exc)
        if not parts or not self.ghost.show_instances(parts):
            self.ghost.clear()

    tool = staticmethod(hole.tool)

    def cleanup(self):
        try:
            self._ghost_timer.stop()
        except RuntimeError:
            pass
        self.ghost.clear(forget=True)

    def _show(self, widget, visible):
        widget.hd_wanted = bool(visible)
        form = getattr(widget, "hd_form", None)
        label = form.labelForField(widget) if form is not None else None
        if label is not None:
            label.setVisible(visible)
        widget.setVisible(visible)

    def _update_offset_rows(self):
        try:
            offsets = not self.from_sketch() and self.reference_state()[0] == "offsets"
            self._show(self.offset1, offsets)
            self._show(self.offset2, offsets)
        except RuntimeError:
            pass

    def refresh_visibility(self, *args):
        at_point = not self.from_sketch()
        ht = self.hole_type.currentIndex()
        tap = self.tap.currentIndex()
        distance = self.extent.currentIndex() == 0
        self._show(self.face, at_point)
        self._show(self.refs, at_point)
        self._show(self.points, not at_point)
        self._update_offset_rows()
        self._show(self.thread_type, tap > 0)
        self._show(self.size, tap > 0)
        self._show(self.fit, tap == 1)
        self._show(self.diameter, tap == 0)
        self._show(self.depth, distance)
        self._show(self.cb_dia, ht == 1)
        self._show(self.cb_depth, ht == 1)
        self._show(self.cs_dia, ht == 2)
        self._show(self.cs_angle, ht == 2)
        self._say_seat()
        self._show(self.drill, distance)
        self._show(self.modeled, tap == 2)

        self.settings.setVisible(any(w.hd_wanted for w in (self.thread_type, self.fit, self.modeled)))
        self.refresh_status()

    @staticmethod
    def point_on_face(pick, tol=1e-3):
        import Part
        face = geometry.global_shape(_feature(pick), pick.element)
        point = pick.point
        if point is not None:
            try:
                if face.distToShape(Part.Vertex(App.Vector(point)))[0] <= tol:
                    return App.Vector(point)
            except Exception:
                pass
        if geometry.is_cylindrical(face):
            u0, u1, v0, v1 = face.ParameterRange
            return face.valueAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        return face.CenterOfMass

    def sizes(self):
        tap = ["simple", "clearance", "tapped"][self.tap.currentIndex()]
        thread = None if tap == "simple" else (self.thread_type.currentText(), self.size.currentText().strip())
        kwargs = dict(through=self.extent.currentIndex() == 1, depth=self.depth.hd_value(), tap=tap, thread=thread,
                      fit=["normal", "close", "loose"][self.fit.currentIndex()],
                      drill_point="flat" if self.drill.currentIndex() == 0 else "angled",
                      model_thread=self.modeled.isChecked())
        if tap == "simple":
            kwargs["diameter"] = self.diameter.hd_value()
        ht = self.hole_type.currentIndex()
        if ht == 1:
            kwargs["counterbore"] = (self.cb_dia.hd_value(), self.cb_depth.hd_value())
        elif ht == 2:
            kwargs["countersink"] = (self.cs_dia.hd_value(), self.cs_angle.hd_value())
        return kwargs

    def arguments(self):
        kwargs = dict(self.sizes(), body=self.ctx.get("body"))
        if self.from_sketch():
            if not self.points.items:
                raise HDError("Select sketch points")
            return (None,), dict(kwargs, sketch_points=[p.ref for p in self.points.items])
        kind, problem = self.reference_state()
        if problem:
            raise HDError(problem)
        pick = self.face.first
        if kind == "concentric":
            return (pick.ref if pick is not None else None,), dict(kwargs, concentric=self.refs.first.ref)
        if pick is None:
            raise HDError("Pick a flat face")
        point = App.Vector(self.point_on_face(pick))
        if kind == "offsets":
            kwargs["offsets"] = [(self.refs.items[0].ref, self.offset1.hd_value()),
                                 (self.refs.items[1].ref, self.offset2.hd_value())]
        return (pick.ref, point), kwargs

    def apply(self):
        args, kwargs = self.arguments()
        made = hole.hole(*args, **kwargs)
        self.follow(made, **self.driven_by())
        for pick in self.points.items if self.from_sketch() else ():
            hide_profile_sketch(pick.owner)

    def driven_by(self):
        return {name: prop for name, prop in (
            ("diameter", "Diameter"), ("cb_dia", "HoleCutDiameter"), ("cb_depth", "HoleCutDepth"),
            ("cs_dia", "HoleCutDiameter"), ("cs_angle", "HoleCutCountersinkAngle"), ("depth", "Depth"))
            if not getattr(self, name).isHidden()}


def open(ctx):
    HolePanel(ctx).show()
