# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Construct: one panel for every datum, the fields depend on the type."""
import os

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from hybriddesign import HDError, log
from hybriddesign.ops import context, construct, refs
from hybriddesign.gui import formula_box, preview
from hybriddesign.gui.panels.base import (BasePanel, SegmentedChoice, combo, quantity_box,
                                          icon as base_icon, ICON_DIR)
from hybriddesign.gui.panels.component_dialog import TargetPicker, object_text, resolved_body


KINDS = [
    ("offset_plane", "Offset Plane", "offset_plane", [("Plane", ("Face", ""))], "distance", "Plane"),
    ("plane_at_angle", "Plane at Angle", "plane_at_angle",
     [("Edge", ("Edge", "")), ("Reference Plane", ("Face", ""))], "angle", "Plane"),
    ("midplane", "Midplane", "midplane", [("Plane 1", ("Face", "")), ("Plane 2", ("Face", ""))], None, "Midplane"),
    ("tangent_plane", "Tangent Plane", "tangent_plane",
     [("Cylinder", ("Face",)), ("Reference Point", ("Vertex",))], None, "Plane"),
    ("three_point_plane", "Plane Through Three Points", "three_point_plane",
     [("Point 1", ("Vertex",)), ("Point 2", ("Vertex",)), ("Point 3", ("Vertex",))], None, "Plane"),
    ("axis_cylinder", "Axis Through Cylinder", "axis_cylinder", [("Cylinder", ("Face", "Edge"))], None, "Axis"),
    ("axis_edge", "Axis Through Edge", "axis_edge", [("Edge", ("Edge",))], None, "Axis"),
    ("axis_two_points", "Axis Through Two Points", "axis_two_points",
     [("Point 1", ("Vertex",)), ("Point 2", ("Vertex",))], None, "Axis"),
    ("point_vertex", "Point at Vertex", "point_vertex", [("Point", ("Vertex",))], None, "Point"),
    ("point_center", "Point at Center of Circle", "point_center", [("Circular Edge", ("Edge",))], None, "Point"),
]
MAX_REFS = 3
DEFAULT_ANGLE = 45.0


OPTIONAL_REFS = {"tangent_plane": (1,)}
ZERO = 1e-7
AXIS_TYPES = ("App::Line", "PartDesign::Line")


ROUND_EDGE_KINDS = {
    "axis_cylinder": "No circular edge on %s: pick a cylindrical face with a round edge",
    "point_center": "%s has no circular edge: pick a round edge or a cylindrical face",
}


FLAT_ROWS = {"offset_plane": (0,), "plane_at_angle": (1,), "midplane": (0, 1)}
STRAIGHT_ROWS = {"plane_at_angle": (0,)}


def flat_problem(pick):
    if pick is None or not str(pick.element).startswith("Face"):
        return ""
    try:
        from hybriddesign.ops import sketch
        if sketch.is_flat(pick.owner.Shape.getElement(pick.element)):
            return ""
    except Exception as exc:
        log("could not look whether %s is flat: %s" % (pick.element, exc))
        return ""
    return "%s of %s is not flat: pick a flat face or a plane" % (pick.element, pick.owner.Label)


def has_round_edge(pick):
    if pick is None or not pick.element:
        return True
    try:
        construct.circular_edge_of_face(pick.owner, pick.element)
        return True
    except HDError:
        return False
    except Exception as exc:
        log("could not look for a round edge on %s: %s" % (pick.element, exc))
        return True


FAMILIES = ("Plane", "Axis", "Point")
FAMILY_OF_PREFIX = {"Plane": "Plane", "Midplane": "Plane", "Axis": "Axis", "Point": "Point"}
FAMILY_ICON = {"Plane": "HD_OffsetPlane", "Axis": "HD_AxisEdge", "Point": "HD_PointVertex"}
FAMILY_OF_KIND = {k[0]: FAMILY_OF_PREFIX[k[5]] for k in KINDS}
KIND_INDEX = {k[0]: i for i, k in enumerate(KINDS)}


SHORT_KIND = {
    "offset_plane": "Offset",
    "plane_at_angle": "At Angle",
    "midplane": "Midplane",
    "tangent_plane": "Tangent",
    "three_point_plane": "3 Points",
    "axis_cylinder": "Cylinder",
    "axis_edge": "Edge",
    "axis_two_points": "2 Points",
    "point_vertex": "Vertex",
    "point_center": "Centre",
}


def kinds_of(family):
    return [k for k in KINDS if FAMILY_OF_KIND[k[0]] == family]


def kind_icon(kind):
    return "HD_" + "".join(part.capitalize() for part in kind.split("_"))


def hd_icon(name):
    return base_icon(name)


def segmented(options, current=0):
    return SegmentedChoice(list(options), current)


def on_change(widget, slot):
    connected = []
    for name in ("valueChanged", "editingFinished"):
        signal = getattr(widget, name, None)
        if signal is None:
            continue
        try:
            signal.connect(lambda *args: slot())
            connected.append(name)
        except Exception:
            pass
    return connected


def datum_label(doc, prefix):
    if prefix != "Midplane":
        return context.next_label(doc, prefix)
    fn = getattr(construct, "_midplane_label", None)
    if fn is not None:
        try:
            return fn(doc, None)
        except Exception:
            pass
    return "%s (static)" % context.next_label(doc, "Midplane")


class ReferenceField(TargetPicker):
    def __init__(self, panel, title):
        super().__init__(panel, title, validate=self.whole_object)

    def whole_object(self, pick):
        types, said = {"App::Plane": (refs.PLANE_TYPES, "a plane: pick a flat face or a plane"),
                       "App::Line": (AXIS_TYPES, "an axis: pick a straight edge or an axis")}.get(self.origin, ((), ""))
        if pick.element or pick.owner.TypeId in types:
            return None
        return "%s is not %s" % (pick.owner.Label, said)

    def _accepts(self, pick):
        return super()._accepts(pick) and self.whole_object(pick) is None

    def fits(self, picks=None):
        return all(self._accepts(p) for p in (self.items if picks is None else picks))


class ConstructPanel(BasePanel):
    title = "Construct"

    def __init__(self, ctx, kind="offset_plane"):
        self.initial_kind = kind
        super().__init__(ctx)

    def command_icon_name(self):
        name = kind_icon(getattr(self, "initial_kind", "") or "offset_plane")
        if os.path.isfile(os.path.join(ICON_DIR, name + ".svg")):
            return name
        return super().command_icon_name()

    def build(self, form):
        self.ghost = preview.Ghost()
        self.preview_placement = None
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(30)
        self._ghost_timer.timeout.connect(self.update_preview)
        from hybriddesign.gui.preview_source import GeometrySource
        self._preview_source = GeometrySource(self.doc, self.ghost, self.schedule_preview)

        self.kind = combo([k[1] for k in KINDS], KIND_INDEX.get(self.initial_kind, 0))
        self.kind.setParent(self.form)
        self.kind.hide()

        self.family = segmented(
            [(f, "%s: %s" % (f, ", ".join(k[1] for k in kinds_of(f))), FAMILY_ICON[f], f)
             for f in FAMILIES],
            FAMILIES.index(FAMILY_OF_KIND.get(self.initial_kind, "Plane")))
        form.addRow("Datum", self.family)

        self.kind_rows = {}
        self.kind_stack = QtWidgets.QStackedWidget()
        for family in FAMILIES:
            row = segmented([(k[0], k[1], kind_icon(k[0]), SHORT_KIND.get(k[0], k[1]))
                             for k in kinds_of(family)])
            row.changed.connect(self.set_kind)
            self.kind_rows[family] = row
            self.kind_stack.addWidget(row)
        form.addRow("Type", self.kind_stack)
        self.family.changed.connect(self.set_family)

        self.refs = []
        for i in range(MAX_REFS):
            f = ReferenceField(self, "Reference %d" % (i + 1))
            self.fields.append(f)
            self.refs.append(f)
            form.addRow("Reference %d" % (i + 1), f)
        self.distance = quantity_box("mm", 10.0)
        formula_box.keep(self.distance)
        form.addRow("Distance", self.distance)
        self.angle = quantity_box("deg", DEFAULT_ANGLE, minimum=-360.0, maximum=360.0)
        form.addRow("Angle", self.angle)
        for box in (self.distance, self.angle):
            on_change(box, self.refresh_ok)
        self.kind.currentIndexChanged.connect(self.refresh_visibility)
        self.refresh_visibility()

    def spec(self):
        return KINDS[self.kind.currentIndex()]

    def set_kind(self, kind):
        self.kind.setCurrentIndex(KIND_INDEX[kind])

    def set_family(self, family):
        self.set_kind(self.kind_rows[family].value())

    def show_kind(self):
        kind = self.spec()[0]
        family = FAMILY_OF_KIND[kind]
        self.family.set_value(family)
        self.kind_stack.setCurrentWidget(self.kind_rows[family])
        self.kind_rows[family].set_value(kind)

    def refresh_visibility(self, *args):
        _, _, _, fields, value, _ = self.spec()
        self.show_kind()
        for i, f in enumerate(self.refs):
            used = i < len(fields)
            lab = self.layout.labelForField(f)
            if used:
                f.kinds = fields[i][1]
                f.origin = {"Face": "App::Plane", "Edge": "App::Line"}[f.kinds[0]] if "" in f.kinds else None
                f.flat = i in FLAT_ROWS.get(self.spec()[0], ())
                f.straight = i in STRAIGHT_ROWS.get(self.spec()[0], ())
                f.button.setText(fields[i][0])
                lab.setText(fields[i][0])

            f.required = used and i not in OPTIONAL_REFS.get(self.spec()[0], ())
            if f.items and not (used and f.fits()):
                f.set_picks([])
            f.setVisible(used)
            lab.setVisible(used)
        for name, widget in (("distance", self.distance), ("angle", self.angle)):
            self.layout.labelForField(widget).setVisible(value == name)
            widget.setVisible(value == name)
        self._follow_field()
        self.refresh_ok()

    def validate(self):
        _, _, _, fields, value, _ = self.spec()
        optional = OPTIONAL_REFS.get(self.spec()[0], ())
        for i, (field_label, _) in enumerate(fields):
            if not self.refs[i].items and i not in optional:
                return "Select %s" % field_label.lower()
        seen = {}
        for i, (field_label, _) in enumerate(fields):
            pick = self.refs[i].first
            if pick is None:
                continue
            key = (pick.owner.Name, pick.element)
            if key in seen:
                return "%s and %s must be different" % (seen[key], field_label)
            seen[key] = field_label
        for i in FLAT_ROWS.get(self.spec()[0], ()):
            problem = flat_problem(self.refs[i].first)
            if problem:
                return problem
        if value == "distance" and abs(self.distance.hd_value()) < ZERO:
            return "Distance may not be zero"
        round_edge = ROUND_EDGE_KINDS.get(self.spec()[0])
        if round_edge is not None and not has_round_edge(self.refs[0].first):
            return round_edge % self.refs[0].first.element
        return ""

    def refresh_ok(self, *args):
        if self._finished:
            return ""
        missing = super().refresh_ok()
        self.refresh_status()
        self.schedule_preview()
        return missing

    def schedule_preview(self, *args):
        if self._finished or self._applying:
            return
        try:
            self._ghost_timer.start()
        except Exception:
            self.update_preview()

    def preview_plane(self):
        prepared = self._prepared_plane()
        return prepared[1] if prepared is not None else None

    def _prepared_plane(self):
        kind, _, _, fields, _, _ = self.spec()
        picks = [self.refs[i].first for i in range(len(fields))]
        body = self.target_body()
        key = (kind, tuple((p.owner.Document.Name, p.owner.Name, p.element, p.path) if p else None for p in picks),
               getattr(body, "Name", None),
               tuple(body.Placement.Matrix.A) if body is not None else None)

        def build():
            if kind == "plane_at_angle" and picks[0] is not None:
                return construct.plane_at_angle_preview(picks[0].ref, picks[1].ref if picks[1] else None, 0.0)
            if kind == "offset_plane" and picks[0] is not None:
                return construct.offset_plane_preview(picks[0].ref, 0.0)
            if kind == "midplane" and all(p is not None for p in picks):
                return construct.midplane_preview(picks[0].ref, picks[1].ref)
            if kind == "tangent_plane" and picks[0] is not None:
                return construct.tangent_plane_preview(picks[0].ref,
                                                       picks[1].ref if picks[1] else None, body)
            if kind in ("three_point_plane", "axis_cylinder", "axis_edge", "axis_two_points",
                        "point_vertex", "point_center") and all(p is not None for p in picks):
                return construct.datum_preview(kind, [pick.ref for pick in picks])
            return None

        prepared = self._preview_source.get(key, build)
        if prepared is None:
            return None
        token, plane = prepared
        if plane is None:
            return token, None
        base, glyph = plane
        placement = App.Placement(base)
        if kind == "offset_plane":
            placement.Base = base.Base + base.Rotation.multVec(App.Vector(0, 0, self.distance.hd_value()))
        elif kind == "plane_at_angle":
            placement.Rotation = base.Rotation.multiply(App.Rotation(App.Vector(1, 0, 0), self.angle.hd_value()))
        return token, (placement, glyph)

    def update_preview(self):
        self._ghost_timer.stop()
        if self._applying:
            return
        if self._finished:
            self.ghost.clear()
            return
        try:
            prepared = self._prepared_plane()
            if prepared is None:
                return
            key, plane = prepared
        except Exception as exc:
            App.Console.PrintLog("[HD] plane preview skipped: %s\n" % exc)
            plane = None
        if plane is None:
            self.preview_placement = None
            self.ghost.clear()
            return
        self.preview_placement, glyph = plane
        self.ghost.show_instances([(key, glyph, [self.preview_placement], "plane")])

    def cleanup(self):
        try:
            self._ghost_timer.stop()
        except Exception:
            pass
        self._preview_source.close()
        self.ghost.clear(forget=True)

    def advance_field(self):
        used = self.refs[:len(self.spec()[3])]
        if self._finished or self.active_field not in used:
            return
        for f in used[used.index(self.active_field) + 1:]:
            if not f.items:
                self.set_active_field(f)
                return

    def target_body(self):
        given = self.ctx.get("body")
        if given is not None:
            return given
        active = context.active_body(self.doc)
        if active is not None:
            return active
        first = next((f.first for f in self.refs if f.first is not None), None)
        return resolved_body(first) if first is not None else None

    def occurrence_body(self):
        body = self.target_body()
        return context.body_of(body) if body is not None else None

    def selection_changed(self):
        self.refresh_ok()

    def refresh_status(self, *args):
        _, label, _, fields, _, prefix = self.spec()
        name = datum_label(self.doc, prefix)
        body = self.target_body()
        where = "in %s" % object_text(body) if body is not None else "in a new body"
        optional = OPTIONAL_REFS.get(self.spec()[0], ())
        missing = [fields[i][0] for i in range(len(fields))
                   if not self.refs[i].items and i not in optional]
        text = "%s creates %s %s." % (label, name, where)
        if self.spec()[0] == "tangent_plane" and not self.refs[1].items:
            text += (" The plane faces the origin of %s; pick a Reference Point - on this "
                     "component or on another - to aim it at that point instead."
                     % (body.Label if body is not None else "the body"))
        if missing:
            text += " Still to pick: %s." % ", ".join(missing)
        else:
            blocked = self.validate()
            if blocked:
                text += " %s." % blocked
        self.set_status(text)

    def own_part(self):
        from hybriddesign.gui import linked
        if self.view_doc is None:
            return linked.users_own(Gui.getDocument(self.doc.Name))
        gdoc = Gui.getDocument(self.view_doc.Name)
        body = linked.active_body(gdoc)[0]
        return body if body is not None and body.Document is self.doc and not linked.is_auto(gdoc) else None

    def prefill(self, picks):
        own = self.own_part()
        if own is not None:
            from hybriddesign.gui import linked, shown_parts
            picks = shown_parts.into(own, picks, self.shown_copies, linked.into_file(self.view_doc, self.doc))
        self.refresh_visibility()
        _, _, _, fields, _, _ = self.spec()
        remaining = list(picks)
        for i, (_, kinds) in enumerate(fields):
            for p in remaining:
                if self.refs[i]._accepts(p):
                    self.refs[i].set_picks([p])
                    remaining.remove(p)
                    break
        empty = next((self.refs[i] for i in range(len(fields)) if not self.refs[i].items), None)
        if empty is not None:
            self.set_active_field(empty)
        self.refresh_ok()

    def apply(self):
        kind, label, fn_name, fields, value, _ = self.spec()
        optional = OPTIONAL_REFS.get(kind, ())
        args = []
        for i, (field_label, _) in enumerate(fields):
            pick = self.refs[i].first
            if pick is None:
                if i in optional:
                    args.append(None)
                    continue
                raise HDError("%s: pick %s" % (label, field_label.lower()))
            args.append(pick.ref)
        if value == "distance":
            args.append(self.distance.hd_value())
        elif value == "angle":
            args.append(self.angle.hd_value())
        body = self.ctx.get("body")
        made = getattr(construct, fn_name)(body, *args)
        if kind == "offset_plane":
            self.follow(made, distance="AttachmentOffset.Base.z")
        if self.shown_copies:
            from hybriddesign.gui import shown_parts
            used = shown_parts.keep_used(self.shown_copies)
            if used:
                shown_parts.say(context.body_of(made) or made, used, made.Label)


def open(ctx, kind="offset_plane"):
    ConstructPanel(ctx, kind=kind).show()
