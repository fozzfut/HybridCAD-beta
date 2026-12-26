# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Coil (hybriddesign/ops/coil.py), built like the one of Revolve."""
import time

import FreeCAD as App
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.ops import coil, context, geometry, visibility
from hybriddesign.gui import formula_box, preview
from hybriddesign.gui.preview_source import GeometrySource
from hybriddesign.gui.panels.base import BasePanel, SegmentedChoice, icon_combo, quantity_box, set_item_icon
from hybriddesign.gui.panels.extrude_panel import component_place, copy_place, makes_component_beside


TYPE_ROWS = [
    ("revolutions_height", "Revolutions and Height",
     "Revolutions and Height: the coil makes this many turns over this height, and the pitch follows"),
    ("revolutions_pitch", "Revolutions and Pitch",
     "Revolutions and Pitch: this many turns at this pitch, and the height follows"),
    ("height_pitch", "Height and Pitch",
     "Height and Pitch: this tall at this pitch, and the number of turns follows"),
    ("spiral", "Spiral",
     "Spiral: flat, the radius growing by Growth every revolution"),
]
TYPE_CODES = [row[0] for row in TYPE_ROWS]


SECTION_BUTTONS = [
    ("circular", "Circular: a round wire, the commonest coil", "HD_Sketch_Circle", "Circular"),
    ("square", "Square: a flat spring or a square thread", "HD_Sketch_Rectangle", "Square"),
    ("triangular", "Triangular: the apex points away from the axis, which is a V thread",
     "HD_Sketch_Polygon", "Triangular"),
]

DIRECTION_BUTTONS = [
    (False, "Right hand: the coil turns the way a normal screw does", "", "Right hand"),
    (True, "Left hand: the coil turns the other way", "", "Left hand"),
]


OPERATION_ROWS = [("Join", "Part_Fuse"), ("Cut", "Part_Cut"), ("New Body", "HD_NewBody"),
                  ("New Component", "HD_NewComponent")]
OPERATION_CODES = ["join", "cut", "new_body", "new_component"]

AXIS_TYPES = ("App::Line", "PartDesign::Line")


class CoilPanel(BasePanel):
    title = "Coil"
    edits_body = True
    icon_name = "HD_Coil"

    def build(self, form):
        self.ghost = preview.Ghost()
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(120)
        self._ghost_timer.timeout.connect(self.update_preview)
        self._source = GeometrySource(self.doc, self.ghost, self.schedule_preview)

        self._ms_per_mm = None
        self._builds = 0
        self._longest_built = None
        self._declined = None

        self.axis = self.picker("Axis", kinds=("Edge", ""))
        self.axis.origin, self.axis.straight = "App::Line", True
        form.addRow("Axis", self.axis)
        self.kind = icon_combo([(row[1], "") for row in TYPE_ROWS])
        for index, row in enumerate(TYPE_ROWS):
            self.kind.setItemData(index, row[2], QtCore.Qt.ItemDataRole.ToolTipRole)
        form.addRow("Type", self.kind)

        d = coil.DEFAULTS
        self.diameter = quantity_box("mm", d["diameter"], 0.0, 1e6)
        form.addRow("Diameter", self.diameter)
        self.revolutions = self._plain(d["revolutions"], 0.001, 1e4, 0.5)
        form.addRow("Revolutions", self.revolutions)
        self.height = quantity_box("mm", d["height"], -1e6, 1e6)
        form.addRow("Height", self.height)
        self.pitch = quantity_box("mm", d["pitch"], -1e6, 1e6)
        form.addRow("Pitch", self.pitch)
        self.growth = quantity_box("mm", d["growth"], -1e6, 1e6)
        form.addRow("Growth", self.growth)
        self.taper = quantity_box("deg", d["taper"], -89.0, 89.0)
        form.addRow("Taper Angle", self.taper)
        for box in (self.height, self.pitch, self.growth, self.taper):
            formula_box.keep(box)

        self.section = SegmentedChoice(SECTION_BUTTONS)
        form.addRow("Section", self.section)
        self.section_size = quantity_box("mm", d["section_size"], 0.0, 1e6)
        form.addRow("Section Size", self.section_size)
        self.direction = SegmentedChoice(DIRECTION_BUTTONS)
        form.addRow("Direction", self.direction)
        self.operation = icon_combo([(label, "") for label, _ in OPERATION_ROWS])
        for index, (_, name) in enumerate(OPERATION_ROWS):
            set_item_icon(self.operation, index, name)
        form.addRow("Operation", self.operation)

        for box in (self.diameter, self.revolutions, self.height, self.pitch, self.growth,
                    self.taper, self.section_size):
            signal = getattr(box, "valueChanged", None)
            if signal is not None:
                try:
                    signal.connect(self.values_changed)
                except Exception:
                    pass
        self.kind.currentIndexChanged.connect(self.refresh_visibility)
        self.section.changed.connect(self.values_changed)
        self.direction.changed.connect(self.values_changed)
        self.operation.currentIndexChanged.connect(self.values_changed)
        self.refresh_visibility()

    def _plain(self, value, low, high, step):
        from hybriddesign.gui import decimals
        box = QtWidgets.QDoubleSpinBox()
        box.setDecimals(3)
        box.setRange(low, high)
        box.setSingleStep(step)
        box.setValue(float(value))
        box.hd_value = lambda: float(box.value())
        box.hd_set = lambda v: box.setValue(float(v))
        decimals.fix(box)
        return box

    def _kind(self):
        return TYPE_CODES[self.kind.currentIndex()]

    def _operation(self):
        return OPERATION_CODES[self.operation.currentIndex()]

    def _axis_ref(self):
        return self.axis.first.ref if self.axis.first else None

    def _args(self):
        return dict(kind=self._kind(), diameter=self.diameter.hd_value(),
                    revolutions=self.revolutions.hd_value(), height=self.height.hd_value(),
                    pitch=self.pitch.hd_value(), taper=self.taper.hd_value(),
                    section=self.section.value(), section_size=self.section_size.hd_value(),
                    growth=self.growth.hd_value(), left_handed=bool(self.direction.value()),
                    operation=self._operation())

    def target_body(self):
        given = self.ctx.get("body")
        if given is not None:
            return context.body_of(given) or given
        active = context.active_body(self.doc)
        if active is not None:
            return active
        pick = self.axis.first
        return context.body_of(pick.owner) if pick is not None else None

    def occurrence_applies(self):
        return not makes_component_beside(self)

    PREVIEW_BUDGET_MS = 300.0

    SEED_MS_PER_MM = 0.5

    PREVIEW_CEILING_MS = 3000.0

    def _affordable(self, args):
        try:
            wire = coil.length(args["diameter"], args["kind"], args["revolutions"],
                               args["height"], args["pitch"])
        except HDError:
            return True, None
        if self._longest_built is not None and wire <= self._longest_built:
            return True, None
        estimate = wire * (self._ms_per_mm or self.SEED_MS_PER_MM)
        return estimate <= self.PREVIEW_CEILING_MS, estimate

    def _learn(self, args, elapsed_ms):
        try:
            wire = coil.length(args["diameter"], args["kind"], args["revolutions"],
                               args["height"], args["pitch"])
        except HDError:
            return
        if wire <= 0.0:
            return
        if self._builds:
            rate = elapsed_ms / wire
            self._ms_per_mm = max(self._ms_per_mm or self.SEED_MS_PER_MM, rate)
        self._builds += 1
        self._longest_built = (wire if self._longest_built is None
                               else max(self._longest_built, wire))

    def _prepared(self):
        axis = self._axis_ref()
        if axis is None:
            return None
        args = self._args()

        body = (self.target_body() if args["operation"] in ("join", "cut") else None)

        base = self.base_shape(body) if body is not None else None
        pick = self.axis.first
        key = ((pick.owner.Document.Name, pick.owner.Name, pick.element, pick.path),
               tuple(sorted(args.items(), key=lambda kv: kv[0])),
               getattr(body, "Name", None))

        def build():
            import time
            started = time.perf_counter()
            shape, why = coil.preview_shape(axis, base=base, **args)
            self._learn(args, (time.perf_counter() - started) * 1000.0)
            return dict(shape=shape, why=why)

        return self._source.get(key, build)

    @staticmethod
    def base_shape(body):
        return geometry.global_shape(body) if body.Tip is not None else None

    def schedule_preview(self, *args):
        if self._finished or self._applying:
            return
        try:
            self._ghost_timer.start()
        except Exception:
            self.update_preview()

    def update_preview(self):
        self._ghost_timer.stop()
        if self._applying:
            return
        if self._finished or not self.axis.items:
            self.ghost.clear()
            return
        try:
            if self.refresh_ok():
                self.ghost.clear()
                return
            affordable, estimate = self._affordable(self._args())
            if not affordable:
                self._declined = estimate
                self.ghost.clear()
                self.refresh_status()
                return
            self._declined = None
            started = time.perf_counter()
            announced = self._announce_preview(estimate)
            prepared = self._prepared()
            if prepared is None:
                self.ghost.clear()
                return
            token, result = prepared
            shape = result["shape"]
        except Exception as exc:
            App.Console.PrintLog("[HD] coil preview skipped: %s\n" % exc)
            self.ghost.clear()
            return
        if shape is None or shape.isNull():
            self.ghost.clear()
            return
        self.ghost.show(shape, operation=self._operation(), key=token)
        self._preview_took_ms = (time.perf_counter() - started) * 1000.0
        if announced:
            self.refresh_status()

    PREVIEW_SAY_MS = 300.0
    BUILD_SAY_MS = 100.0

    def _announce_preview(self, estimate=None):
        last = getattr(self, "_preview_took_ms", None)
        if last is not None and last < self.PREVIEW_SAY_MS and (estimate or 0.0) < self.BUILD_SAY_MS:
            return False
        try:
            from hybriddesign.gui import responsiveness
            text = "Building the coil's preview..."
            self.status.setText(text)
            self.status.setVisible(True)
            self.status.repaint()
            responsiveness.progress(text)
            return True
        except RuntimeError:
            return False

    def cleanup(self):
        try:
            self._ghost_timer.stop()
        except Exception:
            pass
        self._source.close()
        self.ghost.clear(forget=True)

    USED = {
        "revolutions_height": ("revolutions", "height"),
        "revolutions_pitch": ("revolutions", "pitch"),
        "height_pitch": ("height", "pitch"),
        "spiral": ("revolutions", "growth"),
    }

    def refresh_visibility(self, *args):
        used = self.USED[self._kind()]
        for name in ("revolutions", "height", "pitch", "growth"):
            widget = getattr(self, name)
            shown = name in used
            self.layout.labelForField(widget).setVisible(shown)
            widget.setVisible(shown)

        spiral = self._kind() == "spiral"
        self.layout.labelForField(self.taper).setVisible(not spiral)
        self.taper.setVisible(not spiral)
        self.values_changed()

    def values_changed(self, *args):
        self.refresh_ok()
        self.refresh_status()
        self.schedule_preview()

    def selection_changed(self):
        self.values_changed()

    def prefill(self, picks):
        axes = [p for p in picks
                if p.owner.TypeId in AXIS_TYPES or p.element.startswith("Edge")]
        if axes:
            self.axis.set_picks(axes[-1:])
        self.set_active_field(self.axis)
        self.values_changed()

    def refresh_status(self, *args):
        if self._finished:
            return
        if not self.axis.items:
            self.set_status("Coil turns about an axis: pick a straight edge or a datum axis.")
            return
        blocked = self.validate()
        if blocked:
            self.set_status(blocked + ".")
            return
        args = self._args()
        try:
            swept = coil.length(args["diameter"], args["kind"], args["revolutions"],
                                args["height"], args["pitch"])
        except HDError:
            swept = None
        where = self.target_body()
        verb = {"join": "adds to", "cut": "cuts",
                "new_body": "makes a new body in", "new_component": "makes a new component in"}[args["operation"]]
        text = "%s %s" % (TYPE_ROWS[self.kind.currentIndex()][1], verb)
        text += " %s" % (where.Label if where is not None and args["operation"] in ("join", "cut")
                         else "the design")
        if swept is not None:
            text += ": %.1f mm of %s wire" % (swept, args["section"])
        text += "."
        if self._declined is not None:
            text += (" Not previewed: this coil would take about %.0f s to build, past the "
                     "%.0f s a preview may spend. Press OK to build it anyway."
                     % (self._declined / 1000.0, self.PREVIEW_CEILING_MS / 1000.0))
        self.set_status(text)

    def validate(self):
        if not self.axis.items:
            return "Select the axis"
        args = self._args()
        try:
            coil.resolve_axis(self._axis_ref())
            coil._helix_parameters(args["kind"], args["revolutions"], args["height"],
                                   args["pitch"], args["taper"], args["growth"])
            coil._profile_geometry(args["diameter"], args["section"], args["section_size"])
        except HDError as exc:
            return exc.message
        if args["operation"] == "cut":
            body = self.target_body()
            if body is None or body.Tip is None or not body.Tip.Shape.Solids:
                return "There is nothing for the coil to cut: choose Join, or pick an axis in a body with material"
        return self.broken_base(self.target_body()) if args["operation"] in ("join", "cut") else ""

    def driven_by(self):
        names = [n for n in self.USED[self._kind()] if n != "revolutions"] + (["taper"] if self._kind() != "spiral" else [])
        return {name: coil.PROPERTIES[name] for name in names}

    def apply(self):
        missing = self.validate()
        if missing:
            raise HDError(missing)
        args = self._args()
        operation = args.pop("operation")
        body = self.target_body() if operation in ("join", "cut") else None
        where = {"place": copy_place(self)} if body is None else {}
        if operation == "new_component":
            where.update(component_place(self))
        self.made = coil.create(body, self._axis_ref(), operation=operation, **where, **args)
        self.follow(self.made, **self.driven_by())
        visibility.hide_consumed([self.made])


def open(ctx):
    CoilPanel(ctx).show()
