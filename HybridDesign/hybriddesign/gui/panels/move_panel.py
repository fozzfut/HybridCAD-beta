# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Move/Copy: move or copy a component or a body."""
import math
import time

import FreeCAD as App
import Part
from PySide import QtCore, QtWidgets

from hybriddesign import HDError, warn
from hybriddesign.ops import context, geometry, joint_motion, move
from hybriddesign.ops.move import PIVOT_HINT, POINT_HINT
from hybriddesign.gui import model_revision, preview, status
from hybriddesign.gui.panels.base import BasePanel, PickerField, quantity_box, combo

OBJECT_TYPES = ["Component", "Body"]

MOVE_TYPES = ["Translate", "Rotate", "Free Move", "Point to Point", "Point to Position"]
TRANSLATE, ROTATE, FREE_MOVE, POINT_TO_POINT, POINT_TO_POSITION = range(len(MOVE_TYPES))
MOVE_TYPE_TIPS = [
    "Move by a distance along X, Y and Z",
    "Turn about X, Y or Z through the pivot, or about a straight edge",
    "Turn about the pivot (X, then Y, then Z), then move by the distances",
    "Move a point of the object onto another point",
    "Move a point of the object to typed coordinates",
]
AXES = ["X", "Y", "Z", "Select Edge"]
AXIS_VECTORS = {0: App.Vector(1, 0, 0), 1: App.Vector(0, 1, 0), 2: App.Vector(0, 0, 1)}
POINT_KINDS = ("Vertex", "Edge", "")
PIVOT_MODES = ["Selection Centre", "Origin", "Picked Element"]
PIVOT_CENTRE, PIVOT_ORIGIN, PIVOT_ELEMENT = range(len(PIVOT_MODES))
PIVOT_KINDS = ("Vertex", "Edge", "Face", "")
ANGLE_SNAP_DEG = 15.0
MAX_NAMED = 6


def component_target(obj):
    comp = context.component_of(obj)
    if comp is None or context.is_type(comp, context.ASSEMBLY_TYPE):
        return None
    return comp


def chain(obj):
    out, node = [], obj
    while node is not None:
        out.append(node)
        node = context.parent_container(node)
    return out


def inside(node, container):
    if node is None or container is None:
        return False
    return any(n.Name == container.Name for n in chain(node))


def names_of(objects):
    return tuple((o.Document.Name, o.Name) for o in objects)


def listed(objects):
    labels = [o.Label for o in objects]
    more = len(labels) - MAX_NAMED
    return ", ".join(labels) if more < 2 else "%s and %d more" % (", ".join(labels[:MAX_NAMED]), more)


def described(objects):
    kinds = set("component" if context.is_container(o) or o.TypeId == move.LINK_TYPE else "body" for o in objects)
    if len(objects) == 1:
        return "the %s %s" % (kinds.pop(), objects[0].Label)
    kind = "parts" if len(kinds) > 1 else "bodies" if "body" in kinds else "components"
    return "%d %s: %s" % (len(objects), kind, listed(objects))


def shape_parts(obj):
    if context.is_container(obj):
        return list(context.bodies_in(obj)) + links_in(obj)
    return [obj] if getattr(obj, "Shape", None) is not None else []


def links_in(container):
    out = []
    for o in getattr(container, "Group", []) or []:
        try:
            if o.TypeId == "App::Link":
                if getattr(o, "Visibility", True):
                    out.append(o)
            elif context.is_container(o):
                out.extend(links_in(o))
        except (ReferenceError, RuntimeError, AttributeError):
            continue
    return out


def world_shape(obj):
    shapes = []
    for part in shape_parts(obj):
        try:
            sh = geometry.global_unnamed(part)
        except Exception:
            continue
        if sh is not None and not sh.isNull():
            shapes.append(sh)
    if not shapes:
        return None
    return shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes)


def moved_shape(shape, delta):
    out = shape.copy()
    out.Placement = delta.multiply(out.Placement)
    return out


def panel_error(exc):
    hint = getattr(exc, "hint", "") or ""
    if "ignore_joints=True" not in hint:
        return exc
    hint = hint.replace("move with ignore_joints=True", "tick 'Release joints' to suppress them for this move")
    return HDError(exc.message, hint)


def active_frame(doc, targets):
    if not targets:
        return None, "world"
    try:
        active = context._active_obj(doc, "part")
    except Exception:
        return None, "world"
    try:
        if active is None or not context.is_container(active):
            return None, "world"
        if context.is_assembly(active) and context.parent_container(active) is None:
            return None, "world"
        if any(target.Name == active.Name or not inside(target, active) for target in targets):
            return None, "world"
        frame = move.global_placement(active)
    except (ReferenceError, RuntimeError, AttributeError):
        return None, "world"
    if frame.isIdentity():
        return None, "world"
    return App.Placement(frame), active.Label


def fmt(value):
    text = ("%.6f" % float(value)).rstrip("0").rstrip(".")
    return "0" if text in ("-0", "", "0") else text


def fmt_vec(vector):
    return "(%s, %s, %s)" % (fmt(vector.x), fmt(vector.y), fmt(vector.z))


def pick_point(pick):
    return App.Vector(move.point_of_pick(pick.root, pick.path, pick.owner, pick.element))


def triple(*widgets):
    holder = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    for widget in widgets:
        lay.addWidget(widget, 1)
    return holder


def constraint_report(targets):
    held = move.constraints_of_all(targets)
    return {"held": held["held"], "grounded": ["grounded (%s)" % j.Label for j in held["grounds"]],
            "joints": ["%s joint %s" % (getattr(j, "JointType", "") or "assembly", j.Label) for j in held["joints"]]}


class MovedField(PickerField):
    def identity(self, pick):
        return names_of([self.panel.moved_by(pick)])

    def _text(self):
        return listed(self.panel.targets())


class MovePanel(BasePanel):
    title = "Move/Copy"

    takes_linked_picks = True

    def build(self, form):
        self.ghost = preview.Ghost()
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(120)
        self._ghost_timer.timeout.connect(self.update_preview)
        from hybriddesign.gui.preview_source import GeometrySource
        self._preview_source = GeometrySource(self.doc, self.ghost, self.schedule_preview)
        self._read = {}
        self._pivot_read = None
        self.follow_ms = None

        self.draggers = None
        self._drag_centre = None
        self._drag_timer = QtCore.QTimer()
        self._drag_timer.setSingleShot(True)
        self._drag_timer.setInterval(0)
        self._drag_timer.timeout.connect(self.update_preview)

        self.object_type = combo(OBJECT_TYPES)
        form.addRow("Move Object", self.object_type)
        self.pick = MovedField(self, "Selection", multiple=True, kinds=("Face", "Edge", "Vertex", ""),
                               owner_types=("App::Part", "App::Link", "PartDesign::Body",
                                            "Assembly::AssemblyObject"))
        self.fields.append(self.pick)
        form.addRow("Selection", self.pick)
        self._type_chosen = False
        self._type_by_joints = False
        self.move_type = combo(MOVE_TYPES)
        self.move_type.activated.connect(self.move_type_chosen)
        for index, tip in enumerate(MOVE_TYPE_TIPS):
            self.move_type.setItemData(index, tip, QtCore.Qt.ToolTipRole)
        self.move_type.setToolTip("How the object moves. To move faces of a body, use Press Pull (Q): "
                                  "it offsets the faces (Offset Face)")
        form.addRow("Move Type", self.move_type)

        self.origin_pick = self.picker("Origin Point", kinds=POINT_KINDS, required=False)

        self.origin_pick.setToolTip("The point of the object that moves: pick %s" % POINT_HINT)
        form.addRow("Origin Point", self.origin_pick)
        self.target_pick = self.picker("Target Point", kinds=POINT_KINDS, required=False)
        self.target_pick.setToolTip("Where that point lands: pick %s" % POINT_HINT)
        form.addRow("Target Point", self.target_pick)
        self.ox, self.oy, self.oz = quantity_box("mm", 0.0), quantity_box("mm", 0.0), quantity_box("mm", 0.0)
        self.offset_row = triple(self.ox, self.oy, self.oz)
        self.offset_row.setToolTip("Added after the snap: the origin point lands this far from the "
                                   "target point. Typing here wins, as it does for the Pivot")
        form.addRow("Offset X / Y / Z", self.offset_row)
        self.tx, self.ty, self.tz = quantity_box("mm", 0.0), quantity_box("mm", 0.0), quantity_box("mm", 0.0)
        self.target_row = triple(self.tx, self.ty, self.tz)
        form.addRow("Target X / Y / Z", self.target_row)

        self.dx = quantity_box("mm", 0.0)
        form.addRow("Distance X", self.dx)
        self.dy = quantity_box("mm", 0.0)
        form.addRow("Distance Y", self.dy)
        self.dz = quantity_box("mm", 0.0)
        form.addRow("Distance Z", self.dz)
        self.axis = combo(AXES)
        form.addRow("Rotation Axis", self.axis)

        self.axis_pick = self.picker("Edge", kinds=("Edge",), required=False)
        self.axis_pick.straight = True
        form.addRow("Axis Edge", self.axis_pick)
        self.angle = quantity_box("deg", 0.0, -360.0, 360.0)
        form.addRow("Angle", self.angle)
        self.ax, self.ay, self.az = (quantity_box("deg", 0.0, -360.0, 360.0) for _ in range(3))
        self.angles_row = triple(self.ax, self.ay, self.az)
        form.addRow("Angle X / Y / Z", self.angles_row)

        self.pivot_mode = combo(PIVOT_MODES)
        self.pivot_mode.setToolTip("What the object turns and moves about - the handles stand there: the centre of "
                                   "the selection, the origin, or an element picked on the model")
        form.addRow("Pivot At", self.pivot_mode)
        self.pivot_pick = self.picker("Set Pivot", kinds=PIVOT_KINDS, required=False)
        self.pivot_pick.setToolTip("What to turn and move about: pick %s - the cursor snaps to ends, midpoints, "
                                   "centres; the handles go there and turn along it. Or type the coordinates below"
                                   % PIVOT_HINT)
        form.addRow("Pivot", self.pivot_pick)
        self.px, self.py, self.pz = quantity_box("mm", 0.0), quantity_box("mm", 0.0), quantity_box("mm", 0.0)
        self.pivot_row = triple(self.px, self.py, self.pz)
        form.addRow("Pivot X / Y / Z", self.pivot_row)

        self.flip = QtWidgets.QCheckBox("Flip")
        self.flip.setToolTip("Turn the whole motion round: the distances, the angle and the "
                             "point-to-point jump all change sign")
        form.addRow("", self.flip)
        self.copy = QtWidgets.QCheckBox("Create Copy")
        self.copy.setToolTip("Leave the original where it is and place a copy at the new position")
        form.addRow("", self.copy)
        self.release = QtWidgets.QCheckBox("Release joints")
        self.release.setToolTip("Move the object even though a joint or a grounding holds it")
        form.addRow("", self.release)

        self._pivot_axis = None
        self._pivot_centre_of = None
        self._pivot_filling = False
        self.snap_hover = None
        self.pivot_mode.currentIndexChanged.connect(self.pivot_mode_changed)
        self.object_type.currentIndexChanged.connect(self.target_changed)
        self.object_type.activated.connect(self.object_type_chosen)
        self.move_type.currentIndexChanged.connect(self.refresh_visibility)
        self.axis.currentIndexChanged.connect(self.refresh_visibility)
        self.flip.toggled.connect(self.value_changed)
        for box in (self.release, self.copy):
            box.toggled.connect(lambda _on: self.follow_joints())
            box.toggled.connect(self.refresh_ok)
            box.toggled.connect(self.refresh_status)
            box.toggled.connect(self.schedule_preview)
        for box in (self.dx, self.dy, self.dz, self.angle, self.ax, self.ay, self.az,
                    self.px, self.py, self.pz, self.tx, self.ty, self.tz,
                    self.ox, self.oy, self.oz):
            try:
                box.valueChanged.connect(self.value_changed)
            except Exception:
                pass
        self.refresh_visibility()

    def prefill(self, picks):
        usable = [p for p in picks if getattr(p, "owner", None) is not None]
        if usable and all(component_target(p.owner) is None for p in usable):
            self.object_type.setCurrentIndex(1)
        self.follow_whole_picks(usable)
        self.pick.set_picks(usable)
        self.set_active_field(self.pick, keep=True)
        self.follow_joints()
        self.follow_centre()
        self.refresh_status()
        self.schedule_preview()

    def mode(self):
        return "component" if self.object_type.currentIndex() == 0 else "body"

    def view_frame(self, view):
        return None

    def moved_by(self, pick):
        from hybriddesign.gui import linked
        occurrence = linked.occurrence(pick, self.doc)
        return occurrence if occurrence is not None else move.movable(pick.owner, mode=self.mode())

    def targets(self):
        key = model_revision.value(), self.mode(), tuple(self.pick.items)
        held = getattr(self, "_targets", None)
        if held is None or held[0] != key:
            held = self._targets = key, move.together([self.moved_by(p) for p in self.pick.items], mode=self.mode())
        return held[1]

    def target(self):
        return next(iter(self.targets()), None)

    def read_once(self, what, reader):
        targets = self.targets()
        key = model_revision.value(), names_of(targets)
        held = self._read.get(what)
        if held is None or held[0] != key:
            held = self._read[what] = key, reader(targets)
        return held[1]

    def follow_whole_picks(self, picks):
        key = [(p.owner.Document.Name, p.owner.Name, p.path) for p in picks]
        if getattr(self, "_object_type_chosen", False) or not picks or key == getattr(self, "_whole_picks_read", None):
            return
        self._whole_picks_read = key
        if self.mode() == "component" and all(not p.element and context.is_body(p.owner)
                                              and component_target(p.owner) is not None for p in picks):
            self.object_type.setCurrentIndex(1)
            App.Console.PrintLog("[HD] Move: %s picked whole in the tree - Move Object = Body\n"
                                 % listed([p.owner for p in picks]))

    def picked_body(self):
        if len(self.pick.items) != 1:
            return None
        pick = self.pick.first
        try:
            return context.body_of(pick.owner) if not context.is_body(pick.owner) else pick.owner
        except (ReferenceError, RuntimeError, AttributeError):
            return None

    def move_type_chosen(self, *args):
        self._type_chosen = True

    def object_type_chosen(self, *args):
        self._object_type_chosen = True

    def _land_picks(self, field, picks):
        first = field is self.pick and not field.items
        super()._land_picks(field, picks)
        if first and field.items and self.needed_field() is not None:
            QtCore.QTimer.singleShot(0, self.advance_field)

    def selection_changed(self):
        self.follow_whole_picks(self.pick.items)
        self.follow_joints()
        self.read_pivot_pick()
        self.follow_centre()
        self.refresh_ok()
        self.refresh_status()
        self.schedule_preview()

    def target_changed(self, *args):
        self.pick.refresh()
        self.follow_joints()
        self.follow_centre()
        self.refresh_ok()
        self.refresh_status()
        self.schedule_preview()

    def value_changed(self, *args):
        self.refresh_ok()
        self.refresh_status()
        self.schedule_preview()

    def kind(self):
        return self.move_type.currentIndex()

    def is_rotate(self):
        return self.kind() == ROTATE

    def about_edge(self):
        return self.is_rotate() and self.axis.currentIndex() == 3

    def uses_pivot(self):
        return self.kind() in (TRANSLATE, FREE_MOVE) or (self.is_rotate() and not self.about_edge())

    def relevant_fields(self):
        kind = self.kind()
        fields = [self.pick]
        if kind == ROTATE:
            fields.append(self.axis_pick if self.about_edge() else self.pivot_pick)
        elif kind in (TRANSLATE, FREE_MOVE):
            fields.append(self.pivot_pick)
        elif kind == POINT_TO_POINT:
            fields += [self.origin_pick, self.target_pick]
        elif kind == POINT_TO_POSITION:
            fields.append(self.origin_pick)
        return fields

    def needed_field(self):
        kind = self.kind()
        needed = []
        if self.about_edge():
            needed.append(self.axis_pick)
        if kind in (POINT_TO_POINT, POINT_TO_POSITION):
            needed.append(self.origin_pick)
        if kind == POINT_TO_POINT:
            needed.append(self.target_pick)
        return next((f for f in needed if f.first is None), None)

    def show_row(self, widget, visible):
        label = self.layout.labelForField(widget)
        if label is not None:
            label.setVisible(visible)
        widget.setVisible(visible)

    def refresh_visibility(self, *args):
        kind = self.kind()
        rows = {
            self.dx: kind in (TRANSLATE, FREE_MOVE),
            self.dy: kind in (TRANSLATE, FREE_MOVE),
            self.dz: kind in (TRANSLATE, FREE_MOVE),
            self.axis: kind == ROTATE,
            self.angle: kind == ROTATE,
            self.axis_pick: self.about_edge(),
            self.angles_row: kind == FREE_MOVE,
            self.pivot_mode: self.uses_pivot(),
            self.pivot_pick: self.uses_pivot(),
            self.pivot_row: self.uses_pivot(),
            self.origin_pick: kind in (POINT_TO_POINT, POINT_TO_POSITION),
            self.target_pick: kind == POINT_TO_POINT,
            self.target_row: kind == POINT_TO_POSITION,
            self.offset_row: kind == POINT_TO_POINT,
        }
        for widget, visible in rows.items():
            self.show_row(widget, visible)
        needed = self.needed_field()
        active = self.active_field
        choosing_object = active is self.pick and not self.pick.items
        if needed is not None and active is not needed and not choosing_object:
            self.set_active_field(needed)
        elif active is not None and active not in self.relevant_fields():
            self.set_active_field(None)

        self.refresh_status()
        self.refresh_ok()
        self.schedule_preview()

    def advance_field(self):
        if self._finished or self.active_field is None:
            return
        fields = self.relevant_fields()
        if self.active_field not in fields:
            return
        for field in fields[fields.index(self.active_field) + 1:]:
            if not field.items and field is not self.pivot_pick:
                self.set_active_field(field)
                return

    def lead(self):
        return self.read_once("lead", self._read_lead)

    @staticmethod
    def _read_lead(targets):
        if not targets or not constraint_report(targets)["joints"]:
            return None
        try:
            return joint_motion.lead(targets)
        except Exception as exc:
            App.Console.PrintLog("[HD] move: the joints were not read (%s)\n" % exc)
            return None

    def led(self):
        if self.copy.isChecked() or self.release.isChecked():
            return None
        lead = self.lead()
        return lead if lead is not None and lead.moves else None

    def moving(self):
        led = self.led()
        return led.parts if led is not None else self.targets()

    def follow_joints(self):
        led = self.led()
        if self._type_chosen or self.kind() not in (TRANSLATE, ROTATE):
            return
        if led is None:
            if self._type_by_joints:
                self._type_by_joints = False
                self.move_type.setCurrentIndex(TRANSLATE)
            return
        can = [any(ask(way) for way in AXIS_VECTORS.values()) for ask in (led.shifts_along, led.turns_about)]
        if can[0] != can[1] and self.kind() != (TRANSLATE if can[0] else ROTATE):
            self._type_by_joints = True
            self.move_type.setCurrentIndex(TRANSLATE if can[0] else ROTATE)

    def joint_axis(self):
        led = self.led()
        held = led.axis() if led is not None and self.kind() == ROTATE and not self.about_edge() else None
        if held is None:
            return None
        point, direction = held
        moving = self.motion_frame()
        chosen = App.Vector(AXIS_VECTORS[self.axis.currentIndex()])
        along = direction.dot(moving.Rotation.multVec(chosen) if moving is not None else chosen)
        if abs(along) < 0.1:
            along = max(direction, key=abs)
        return point, direction if along > 0 else direction.negative()

    def led_words(self, led):
        targets = self.targets()
        s, it = ("s", "it") if len(targets) == 1 else ("", "them")
        names = ", ".join(link.name() for link in led.joints)
        does = [word for word, free in (("slide", led.shifts), ("turn", led.turns)) if led.exact and len(free)]
        if not names:
            text = "Moves %s" % described(targets)
        elif does:
            text = "%s %s in %s" % (listed(targets), " and ".join(word + s for word in does), names)
        else:
            text = "%s %s as far as the joints let %s: %s" % (listed(targets), "goes" if s else "go", it, names)
        others = [p for p in led.parts if p not in targets]
        if others:
            text = "%s; %s %s with %s" % (text, listed(others), "goes" if len(others) == 1 else "go", it)
        return text

    def constraint_parts(self):
        return self.read_once("constraints", constraint_report)

    def constraint_texts(self):
        parts = self.constraint_parts()
        return parts["grounded"] + parts["joints"]

    def blocked(self):
        if self.copy.isChecked():
            return False
        return bool(self.constraint_texts()) and not self.release.isChecked() and self.led() is None

    def constraint_message(self):
        parts, lead = self.constraint_parts(), self.lead()
        if not parts["grounded"] and lead is not None and lead.grounded is not None:
            return "%s is held in place: %s to %s, which is grounded" % (
                listed(self.targets()[:1]), ", ".join("%s joint %s" % (j.JointType, j.Label) for j in lead.fast)
                or "in a rigid group", lead.grounded.Label)
        return "%s %s held in place: %s" % (listed(parts["held"]), "is" if len(parts["held"]) == 1 else "are",
                                            "; ".join(parts["grounded"] + parts["joints"]))

    def validate(self):
        if not self.targets():
            return "Select a component or a body to move"
        if self.about_edge() and self.axis_pick.first is None:
            return "Pick a straight edge for the rotation axis"
        kind = self.kind()
        if kind in (POINT_TO_POINT, POINT_TO_POSITION):
            if self.origin_pick.first is None:
                return "Pick the origin point: %s of the object" % POINT_HINT
            try:
                pick_point(self.origin_pick.first)
            except HDError as exc:
                return "The origin point: %s. %s" % (exc.message, exc.hint)
        if kind == POINT_TO_POINT:
            if self.target_pick.first is None:
                return "Pick the target point: %s" % POINT_HINT
            try:
                pick_point(self.target_pick.first)
            except HDError as exc:
                return "The target point: %s. %s" % (exc.message, exc.hint)
        why = self.driven()
        if why:
            return why
        if self.stands_still():
            if self.led() is not None and not self._zero(self.wished()):
                return "Its joints do not let it go that way"
            return ("Drag an arrow, or type how far to move" if kind in (TRANSLATE, FREE_MOVE)
                    else "Drag the arc, or type the angle" if kind == ROTATE
                    else "The object is already there: pick another point")
        return ""

    def driven(self):
        if self.copy.isChecked():
            return ""
        try:
            why = move.driven(self.moving(), self.delta())
        except HDError:
            return ""
        return "%s. %s" % (why.message, why.hint) if why is not None else ""

    def stands_still(self):
        if self.copy.isChecked() or self.release.isChecked():
            return False
        try:
            return self._zero(self.delta())
        except HDError:
            return False

    @staticmethod
    def _zero(delta):
        return delta.Base.Length < 1e-7 and abs(delta.Rotation.Angle) < 1e-9

    def motion_text(self):
        kind = self.kind()
        name = MOVE_TYPES[kind]
        frame, where = self.frame()
        of = "" if frame is None else " of %s" % where
        element = self.pivot_name() if self.pivot_turn() is not None else None
        try:
            if kind == TRANSLATE:
                if element is not None:
                    return "Translate by %s mm along the axes of the pivot %s" % (fmt_vec(self.translation()), element)
                return "Translate by %s mm%s" % (fmt_vec(self.translation()),
                                                 "" if frame is None else " along the axes of %s" % where)
            if kind == ROTATE:
                angle = fmt(self.angle.hd_value() * self.sign())
                if self.about_edge():
                    pick = self.axis_pick.first
                    if pick is None:
                        return "Rotate %s deg about an edge" % angle
                    point, direction = self.rotation_axis()
                    return "Rotate %s deg about %s of %s through %s along %s" % (
                        angle, pick.element, pick.owner.Label, fmt_vec(point), fmt_vec(direction))
                axis = AXES[self.axis.currentIndex()]
                led = self.joint_axis()
                if led is not None:
                    return "Rotate %s deg about the axis through %s along %s" % (
                        angle, fmt_vec(led[0]), fmt_vec(led[1]))
                if element is not None:
                    point, direction = self.rotation_axis()
                    return "Rotate %s deg about %s of the pivot %s through %s along %s" % (
                        angle, axis, element, fmt_vec(point), fmt_vec(direction))
                if frame is None:
                    return "Rotate %s deg about world %s through %s" % (angle, axis, fmt_vec(self.pivot()))
                return "Rotate %s deg about %s%s through %s%s" % (angle, axis, of, fmt_vec(self.pivot()), of)
            if kind == FREE_MOVE:
                axes = "world axes" if frame is None else "the axes of %s" % where
                if element is not None:
                    axes = "the axes of the pivot %s" % element
                turn = self.sign()
                return "Free Move: turn X %s, Y %s, Z %s deg about %s through %s%s, then translate by %s mm" % (
                    fmt(self.ax.hd_value() * turn), fmt(self.ay.hd_value() * turn),
                    fmt(self.az.hd_value() * turn), axes,
                    fmt_vec(self.pivot()), of, fmt_vec(self.translation()))
            origin, target = self.points()
            if origin is None:
                return name
            if target is None:
                return "%s from %s" % (name, fmt_vec(origin))
            offset, _rotation, _pivot, _frame = self.motion()
            nudge = self.point_offset() if kind == POINT_TO_POINT else App.Vector()
            return "%s: %s to %s, translate by %s mm%s%s" % (
                name, fmt_vec(origin), fmt_vec(target), fmt_vec(offset),
                "" if nudge.Length < 1e-9 else " (the snap plus an offset of %s mm)" % fmt_vec(nudge),
                "" if frame is None else " in the coordinates of %s" % where)
        except HDError as exc:
            return "%s: %s" % (name, exc.message)

    def refresh_status(self, *args):
        if self._finished:
            return
        targets = self.targets()
        if not targets:
            self.set_status("Select a component or a body to move")
            return
        texts, led = self.constraint_texts(), self.led()
        if led is not None:
            text = self.led_words(led)
        elif not texts:
            text = "%s %s" % ("Copies" if self.copy.isChecked() else "Moves", described(targets))
            alone, target = self.picked_body(), targets[0]
            if alone is not None and alone is not target \
                    and alone.Document is target.Document and inside(alone, target):
                text = "%s with everything in it (Move Object: Body moves %s alone)" % (text, alone.Label)
            if not self.copy.isChecked():
                riding = self.read_once("riders", move.riders)
                if riding:
                    text = "%s. %s" % (text, "; ".join(
                        "%s keeps following the shape of %s, at its new place" % (body.Label, ", ".join(sources))
                        for body, sources in riding))
        else:
            message = self.constraint_message()
            if self.copy.isChecked():
                text = "%s. Create Copy leaves %s there and places %s instead" % (
                    (message,) + (("it", "a copy") if len(targets) == 1 else ("all", "copies")))
            elif self.release.isChecked():
                text = "%s. 'Release joints' is on: the joints will be suppressed" % message
            else:
                text = "%s. Tick 'Release joints' to move it anyway, or delete the joint" % message
        text = "%s. %s" % (text, self.motion_text())
        if led is not None:
            stop = self.led_motion()[1]
            if stop is not None:
                text = "%s. The limit of %s stops it" % (text, stop.Label)
        missing = self.validate()
        if missing:
            text = "%s. %s" % (text, missing)
        self.set_status(text)

    def schedule_preview(self, *args):
        if self._finished or self._applying:
            return
        try:
            self._ghost_timer.start()
        except Exception:
            self.update_preview()

    def cleanup(self):
        timer = getattr(self, "_magnet_timer", None)
        if timer is not None:
            timer.stop()
        for timer in (self._ghost_timer, self._drag_timer):
            try:
                timer.stop()
            except Exception:
                pass
        self._preview_source.close()
        self.ghost.clear(forget=True)
        if self.draggers is not None:
            self.draggers.close()
        if self.snap_hover is not None:
            self.snap_hover.stop()

    def update_preview(self):
        self._ghost_timer.stop()
        if self._applying:
            return
        if self._finished:
            self.ghost.clear()
            self.draggers_hide()
            return
        if not self.targets():
            self.ghost.clear()
            self.draggers_hide()
            return
        try:
            delta = self.delta()
            prepared = self.prepared()
            if prepared is None:
                return
            key, (parts, shape) = prepared
            if shape is None:
                self.ghost.clear()
                self.draggers_hide()
                return
            if not self.ghost.has_geometry(key):
                self._seed_drawn_mesh(key, parts, shape)
        except Exception as exc:
            App.Console.PrintLog("[HD] move preview skipped: %s\n" % exc)
            self.ghost.clear()
            self.draggers_hide()
            return
        if self.follow_drag(key, delta):
            return
        self.ghost.show_instances([(key, shape, [delta], "neutral")])
        self.draggers_follow(key, shape, delta)

    def prepared(self):
        moving = self.moving()

        def build():
            parts = [(target, world_shape(target)) for target in moving]
            shapes = [shape for _target, shape in parts if shape is not None]
            return parts, shapes[0] if len(shapes) == 1 else Part.makeCompound(shapes) if shapes else None
        return self._preview_source.get(names_of(moving), build)

    def follow_drag(self, key, delta):
        if self.draggers is None or not getattr(self.draggers, "dragging", False):
            return False
        started = time.perf_counter()
        if not self.ghost.move_instances([(key, [delta], "neutral")]):
            return False
        ms = (time.perf_counter() - started) * 1000.0
        self.follow_ms = ms
        try:
            from hybriddesign.gui import responsiveness as rs
            rs.record(self.response_tool(), "follow", ms)
        except Exception:
            pass
        return True

    def drag_released(self):
        if self._finished or self._applying:
            return
        self.preview_soon()

    def _seed_drawn_mesh(self, key, parts, whole):
        try:
            targets = [target for target, _shape in parts]
            if (len(targets) > 1 or context.is_container(targets[0])) and self.ghost.seed_drawn(key, targets):
                return
            from hybriddesign.gui import section_fast
            points, triangles = [], []
            for target, shape in parts:
                if shape is None:
                    continue
                mesh = section_fast.drawn_mesh(target, shape)
                if mesh is None:
                    return
                triangles.extend((mesh[1] + len(points)).tolist())
                points.extend(mesh[0].tolist())
            self.ghost.seed_mesh(key, whole, (points, triangles))
        except Exception as exc:
            App.Console.PrintLog("[HD] move preview: the drawn mesh was not used (%s)\n" % exc)

    def draggers_hide(self):
        if self.draggers is not None:
            self.draggers.clear()

    def set_active_field(self, field, keep=False):
        super().set_active_field(field, keep)
        self.snap_follow()

    def snap_follow(self):
        try:
            wanted = (not getattr(self, "_finished", True) and getattr(self, "pivot_pick", None) is not None
                      and self.active_field is self.pivot_pick)
            if not wanted:
                if getattr(self, "snap_hover", None) is not None:
                    self.snap_hover.stop()
                return
            from hybriddesign.gui import snap
            if self.snap_hover is None:
                self.snap_hover = snap.Hover("move pivot")
            view = self.ghost.target_view()
            self.snap_hover.start(view)
        except Exception as exc:
            App.Console.PrintLog("[HD] move pivot snaps: %s\n" % exc)

    def preview_soon(self):
        if self._finished or self._applying:
            return
        try:
            self._drag_timer.start()
        except Exception:
            self.schedule_preview()

    def drag_centre(self, key, shape):
        if self._drag_centre is not None and self._drag_centre[0] == key:
            return self._drag_centre[1]
        box, picked, prepared = App.BoundBox(), self.targets(), self.prepared()
        for obj, part in prepared[1][0] if prepared is not None else ():
            if part is not None and obj in picked:
                box.add(part.BoundBox)
        centre = App.Vector(box.Center if box.isValid() else shape.BoundBox.Center)
        self._drag_centre = (key, centre)
        return centre

    def drag_specs(self, key, shape, delta):
        from hybriddesign.gui import draggers
        kind = self.kind()
        if kind not in (TRANSLATE, ROTATE, FREE_MOVE):
            return []
        moving = self.motion_frame()
        turn = moving.Rotation if moving is not None else App.Rotation()
        sign, led = self.sign(), self.led()
        if kind == ROTATE and (self.about_edge() or self.joint_axis() is not None):
            if self.about_edge() and self.axis_pick.first is None:
                return []
            centre = self.drag_centre(key, shape)
            point, direction = self.rotation_axis()
            foot = point + direction * (centre - point).dot(direction)
            ref = centre - foot
            ref = ref if ref.Length > 1e-9 else draggers.perpendicular(direction)
            return [draggers.Spec("angle", draggers.ARC, foot, direction, self.angle.hd_value, self.angle.hd_set,
                                  ref=ref, color=draggers.EDGE_COLOR, unit="deg", factor=sign, low=-360.0,
                                  high=360.0, snap=ANGLE_SNAP_DEG, label="Angle", on_end=self.drag_released)]
        at = delta.multVec(self.pivot_world())
        specs = []
        if kind in (TRANSLATE, FREE_MOVE):
            for i, box in enumerate((self.dx, self.dy, self.dz)):
                if led is not None and not led.shifts_along(turn.multVec(AXIS_VECTORS[i]), at):
                    continue
                specs.append(draggers.Spec("d" + "xyz"[i], draggers.ARROW, at, turn.multVec(AXIS_VECTORS[i]),
                                           box.hd_value, box.hd_set, color=draggers.AXIS_COLORS[i], unit="mm",
                                           factor=sign, magnet=self.magnet, label="Distance " + "XYZ"[i],
                                           on_end=self.drag_released))
        if kind == ROTATE:
            arcs = [(self.axis.currentIndex(), self.angle, "angle")]
        elif kind == FREE_MOVE:
            arcs = [(0, self.ax, "ax"), (1, self.ay, "ay"), (2, self.az, "az")]
        else:
            arcs = []
        for index, box, name in arcs:
            if led is not None and not led.turns_about(turn.multVec(AXIS_VECTORS[index])):
                continue
            specs.append(draggers.Spec(name, draggers.ARC, at, turn.multVec(AXIS_VECTORS[index]), box.hd_value,
                                       box.hd_set, ref=turn.multVec(AXIS_VECTORS[(index + 1) % 3]),
                                       color=draggers.AXIS_COLORS[index], unit="deg", factor=sign,
                                       low=-360.0, high=360.0, snap=ANGLE_SNAP_DEG,
                                       label="Angle" if name == "angle" else "Angle " + "XYZ"[index],
                                       on_end=self.drag_released))
        return specs

    MAGNET_WARM_MS = 8.0
    MAGNET_WARM_EVERY_MS = 40

    def magnet_candidates(self, targets):
        for obj in list(self.doc.Objects):
            try:
                if not getattr(obj, "Visibility", False):
                    continue
                kind = obj.TypeId
                if kind == "PartDesign::Body" or kind == "App::Link":
                    pass
                elif obj.isDerivedFrom("Part::Feature") and context.body_of(obj) is None \
                        and not context.is_container(obj) and not kind.startswith(("Sketcher::", "Part::Part2D")):
                    pass
                else:
                    continue
                if any(inside(obj, target) or inside(target, obj) for target in targets):
                    continue
            except (ReferenceError, RuntimeError, AttributeError):
                continue
            yield obj

    def magnet(self):
        from hybriddesign.gui import snap
        targets = self.moving()
        if not targets:
            return []
        stamp = (model_revision.value(), names_of(targets))
        held = getattr(self, "_magnet_held", None)
        if held is None or held[0] != stamp:
            held = (stamp, snap.Magnet(lambda: self.magnet_candidates(targets)))
            self._magnet_held = held
            self.magnet_warm_soon()
        return held[1]

    def magnet_warm_soon(self):
        timer = getattr(self, "_magnet_timer", None)
        if timer is None:
            timer = QtCore.QTimer()
            timer.setInterval(self.MAGNET_WARM_EVERY_MS)
            timer.timeout.connect(self.magnet_warm)
            self._magnet_timer = timer
        if not timer.isActive():
            timer.start()

    def magnet_warm(self):
        timer = getattr(self, "_magnet_timer", None)
        held = getattr(self, "_magnet_held", None)
        if self._finished or held is None:
            if timer is not None:
                timer.stop()
            return
        if self.draggers is not None and getattr(self.draggers, "dragging", False):
            return
        try:
            done = held[1].warm(self.MAGNET_WARM_MS)
        except Exception as exc:
            App.Console.PrintLog("[HD] move magnet: boxes not read (%s)\n" % exc)
            done = True
        if done and timer is not None:
            timer.stop()

    def pivot_mark(self, delta):
        if self.kind() == ROTATE and (self.about_edge() or self.joint_axis() is not None):
            return None
        axis = None
        if self.pivot_turn() is not None:
            axis = self.motion_frame().Rotation.multVec(App.Vector(0, 0, 1))
        return delta.multVec(self.pivot_world()), axis

    def draggers_follow(self, key, shape, delta):
        try:
            specs = self.drag_specs(key, shape, delta)
            if not specs:
                self.draggers_hide()
                return
            if any(getattr(spec, "magnet", None) is not None for spec in specs):
                self.magnet()
            if self.draggers is None:
                from hybriddesign.gui import draggers
                self.draggers = draggers.Manipulator("HD_MoveDraggers", on_change=self.preview_soon,
                                                     tag="move draggers")
            view = self.ghost.target_view()
            frame = self.view_frame(view) if view is not None else None
            self.draggers.place(view, specs, frame=frame, marker=self.pivot_mark(delta))
        except Exception as exc:
            App.Console.PrintLog("[HD] the move handles were not placed: %s\n" % exc)
            self.draggers_hide()

    def frame(self):
        return active_frame(self.doc, self.targets())

    def sign(self):
        return -1.0 if self.flip.isChecked() else 1.0

    def translation(self):
        return App.Vector(self.dx.hd_value(), self.dy.hd_value(), self.dz.hd_value()) * self.sign()

    def point_offset(self):
        return App.Vector(self.ox.hd_value(), self.oy.hd_value(), self.oz.hd_value())

    def pivot(self):
        return App.Vector(self.px.hd_value(), self.py.hd_value(), self.pz.hd_value())

    def read_pivot_pick(self):
        pick = self.pivot_pick.first
        key = None if pick is None else (pick.owner.Name, pick.element, pick.path)
        if key is None or key == self._pivot_read:
            return
        self._pivot_read = key
        try:
            point, axis = self.pivot_of(pick)
        except HDError as exc:
            self.pivot_pick.clear()
            self._pivot_read = None
            self.set_status("The pivot: %s. %s" % (exc.message, exc.hint), error=True)
            return
        self._pivot_axis = axis
        self.set_pivot_mode(PIVOT_ELEMENT)
        frame, _where = self.frame()
        if frame is not None:
            point = frame.inverse().multVec(point)
        self.fill_pivot(point)
        if axis is not None and self.axis.currentIndex() in (0, 1):
            self.axis.setCurrentIndex(2)

    def pivot_of(self, pick):
        hover = self.snap_hover
        if hover is not None:
            snapped = hover.taken(pick)
            if snapped is not None:
                App.Console.PrintLog("[HD] Move pivot snapped to the %s at %s\n" % (snapped.kind, fmt_vec(snapped.point)))
                return App.Vector(snapped.point), snapped.axis
        point, axis = move.pivot_of_pick(pick.root, pick.path, pick.owner, pick.element)
        return App.Vector(point), (App.Vector(axis) if axis is not None else None)

    def pivot_name(self):
        pick = self.pivot_pick.first
        if pick is None:
            return "(typed)"
        return "%s of %s" % (pick.element, pick.owner.Label) if pick.element else pick.owner.Label

    def set_pivot_mode(self, index):
        if self.pivot_mode.currentIndex() == index:
            return
        self.pivot_mode.blockSignals(True)
        try:
            self.pivot_mode.setCurrentIndex(index)
        finally:
            self.pivot_mode.blockSignals(False)

    def fill_pivot(self, point):
        self._pivot_filling = True
        try:
            for box, value in ((self.px, point.x), (self.py, point.y), (self.pz, point.z)):
                box.hd_set(round(float(value), 9))
        finally:
            self._pivot_filling = False
        self.value_changed()

    def pivot_mode_changed(self, *args):
        mode = self.pivot_mode.currentIndex()
        if mode in (PIVOT_CENTRE, PIVOT_ORIGIN):
            self._pivot_axis = None
            self._pivot_read = None
            if self.pivot_pick.items:
                self.pivot_pick.clear()
            if self.active_field is self.pivot_pick:
                self.set_active_field(None)
            if mode == PIVOT_CENTRE:
                self._pivot_centre_of = None
                self.follow_centre()
            else:
                self.fill_pivot(App.Vector())
        else:
            self.set_active_field(self.pivot_pick)
        self.refresh_status()
        self.schedule_preview()

    def object_centre(self):
        try:
            prepared = self.prepared()
        except Exception as exc:
            App.Console.PrintLog("[HD] no centre of %s: %s\n" % (listed(self.targets()), exc))
            return None
        if prepared is None or prepared[1][1] is None:
            return None
        return self.drag_centre(prepared[0], prepared[1][1])

    def follow_centre(self):
        if self._finished or self.pivot_mode.currentIndex() != PIVOT_CENTRE:
            return
        key = names_of(self.targets())
        if not key or key == self._pivot_centre_of:
            return
        centre = self.object_centre()
        if centre is None:
            return
        led = self.led()
        if led is not None and led.axis() is not None:
            point, direction = led.axis()
            centre = point + direction * (centre - point).dot(direction)
        self._pivot_centre_of = key
        frame, _where = self.frame()
        self.fill_pivot(frame.inverse().multVec(centre) if frame is not None else centre)

    def pivot_turn(self):
        axis = self._pivot_axis
        if axis is None or self.pivot_mode.currentIndex() != PIVOT_ELEMENT or self.pivot_pick.first is None:
            return None
        frame, _where = self.frame()
        local = frame.Rotation.inverted().multVec(axis) if frame is not None else App.Vector(axis)
        from hybriddesign.gui import draggers
        hint = App.Vector(0, 1, 0) if abs(local.normalize().x) > 0.9 else App.Vector(1, 0, 0)
        return draggers.frame_rotation(hint, local)

    def motion_frame(self):
        frame, _where = self.frame()
        turn = self.pivot_turn()
        if turn is None:
            return frame
        base = frame if frame is not None else App.Placement()
        return base.multiply(App.Placement(App.Vector(), turn))

    def motion_pivot(self):
        turn = self.pivot_turn()
        return turn.inverted().multVec(self.pivot()) if turn is not None else self.pivot()

    def pivot_world(self):
        frame, _where = self.frame()
        return frame.multVec(self.pivot()) if frame is not None else self.pivot()

    def points(self):
        frame, _where = self.frame()
        back = (lambda v: v) if frame is None else frame.inverse().multVec
        origin = back(pick_point(self.origin_pick.first)) if self.origin_pick.first is not None else None
        if self.kind() == POINT_TO_POSITION:
            target = App.Vector(self.tx.hd_value(), self.ty.hd_value(), self.tz.hd_value())
        else:
            target = back(pick_point(self.target_pick.first)) if self.target_pick.first is not None else None
        return origin, target

    def rotation_axis(self):
        index = self.axis.currentIndex()
        if index == 3:
            pick = self.axis_pick.first
            if pick is None:
                raise HDError("Pick an edge for the rotation axis", "Or choose axis X, Y or Z")

            key = (pick.owner.Document.Name, pick.owner.Name, pick.element, model_revision.value())
            held = getattr(self, "_axis_held", None)
            if held is not None and held[0] == key:
                return App.Vector(held[1]), App.Vector(held[2])
            whole = geometry.global_unnamed(pick.owner)
            if whole is None:
                raise HDError("%s has no shape to read the axis from" % pick.owner.Label, "Pick a straight edge")
            try:
                edge = whole.getElement(pick.element)
            except Exception:
                edge = None
            if edge is None or edge.isNull():
                raise HDError("Element %s not found on %s" % (pick.element, pick.owner.Label), "Pick the edge again")
            direction = getattr(edge.Curve, "Direction", None)
            if direction is None and len(edge.Vertexes) >= 2:
                direction = edge.Vertexes[-1].Point - edge.Vertexes[0].Point
            if direction is None or App.Vector(direction).Length < 1e-9:
                raise HDError("The picked edge has no straight direction", "Pick a straight edge")
            point = edge.Vertexes[0].Point if edge.Vertexes else edge.CenterOfMass
            self._axis_held = (key, App.Vector(point), App.Vector(direction).normalize())
            return App.Vector(point), App.Vector(direction).normalize()
        led = self.joint_axis()
        if led is not None:
            point, direction = led
            return point + direction * (self.pivot_world() - point).dot(direction), direction

        moving = self.motion_frame()
        direction = App.Vector(AXIS_VECTORS[index])
        if moving is not None:
            direction = moving.Rotation.multVec(direction)
        return self.pivot_world(), direction

    def rotation_arg(self):
        if not self.is_rotate():
            return None
        point, direction = self.rotation_axis()
        return (direction, self.angle.hd_value() * self.sign(), point)

    def motion(self):
        kind = self.kind()
        frame, _where = self.frame()
        moving = self.motion_frame()
        if kind == TRANSLATE:
            return self.translation(), None, None, moving
        turn = self.sign()
        if kind == ROTATE:
            if self.about_edge() or self.joint_axis() is not None:
                point, direction = self.rotation_axis()
                return App.Vector(), (direction, self.angle.hd_value() * turn, point), None, None
            return App.Vector(), (AXIS_VECTORS[self.axis.currentIndex()], self.angle.hd_value() * turn), \
                self.motion_pivot(), moving
        if kind == FREE_MOVE:
            turned = move.free_rotation(*(box.hd_value() * turn for box in (self.ax, self.ay, self.az)))
            return self.translation(), turned, self.motion_pivot(), moving
        origin, target = self.points()
        if origin is None or target is None:
            return App.Vector(), None, None, frame
        if kind == POINT_TO_POINT:
            return (target - origin) * turn + self.point_offset(), None, None, frame
        return (target - origin) * turn, None, None, frame

    def wished(self):
        return move.delta_placement(*self.motion())

    def led_motion(self):
        wished, led = self.wished(), self.led()
        if led is None:
            return wished, None
        return led.project(wished, self.rotation_axis()[0] if self.kind() == ROTATE else self.pivot_world())

    def delta(self):
        return self.led_motion()[0]

    def report_release(self, targets, parts):
        if parts["joints"]:
            message = ("Moved %s with 'Release joints': %s stay(s) suppressed - untick "
                       "Suppressed on the joint in the tree to switch it back on, or Ctrl+Z "
                       "to undo the whole move." % (listed(targets), ", ".join(parts["joints"])))
        elif parts["grounded"]:
            message = ("Moved %s although %s is %s: the grounding now fixes it at its new "
                       "position (Ctrl+Z undoes the move)."
                       % (listed(targets), "it" if len(targets) == 1 else listed(parts["held"]),
                          ", ".join(parts["grounded"])))
        else:
            return
        self.set_status(message)
        warn(message)

    @staticmethod
    def say_short_of(targets, asked, made):
        gap = (made.Base - asked.Base).Length
        turn = made.Rotation.multiply(asked.Rotation.inverted()).Angle
        if gap > 1e-3 or min(turn, abs(turn - 2 * math.pi)) > 1e-5:
            it = "it" if len(targets) == 1 else "them"
            status.show("%s went as far as the joints let %s" % (listed(targets), it))

    def apply(self):
        targets = self.targets()
        if not targets:
            raise HDError("Select a component or a body to move",
                          "Click a face of the part you want to move")
        missing = self.validate()
        if missing:
            raise HDError(missing)
        release, parts = self.release.isChecked(), self.constraint_parts()
        if self.blocked():
            raise HDError(self.constraint_message(), "Tick 'Release joints' to move it anyway, or delete the joint")
        offset, rotation, pivot, frame = self.motion()
        App.Console.PrintLog("[HD] Move/Copy %s: %s\n" % (listed(targets), self.motion_text()))
        how = dict(rotation=rotation, pivot=pivot, frame=frame, mode=self.mode())
        copy, led = self.copy.isChecked(), self.led()
        try:
            if led is not None:
                self.say_short_of(targets, self.delta(), move.move_led(led, self.delta()))
            elif copy:
                move.copy_all(targets, offset, **how)
            else:
                move.move_all(targets, offset, ignore_joints=release, **how)
        except HDError as exc:
            raise panel_error(exc)
        self.doc.recompute()
        if release and not copy:
            self.report_release(targets, parts)


AS_COPY = [False]


def open(ctx):
    panel = MovePanel(ctx)
    if AS_COPY[0]:
        panel.copy.setChecked(True)
    panel.show()
