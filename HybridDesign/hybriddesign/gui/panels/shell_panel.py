# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Shell (hybriddesign/ops/shell.py)."""
from PySide import QtCore, QtWidgets

import FreeCAD as App

from hybriddesign import HDError
from hybriddesign.gui import compute_pool, formula_box, preview, see_through
from hybriddesign.ops import context, driven, geometry, shell, visibility
from hybriddesign.gui.panels.base import BasePanel, SegmentedChoice, quantity_box

DIRECTIONS = [
    ("Inside", "Walls inside the original surface"),
    ("Outside", "Walls outside the original surface"),
    ("Both", "An inside and an outside wall"),
]
CORNER_TYPES = [
    ("Sharp", "Sharp outer corners (Fusion's default)"),
    ("Rounded", "Rounded outer corners"),
]
TOL = 1e-6
PREVIEW_MS = 250
PREVIEW_S = 25


def _same_face(target, element):
    try:
        kind = element.Surface.TypeId
    except Exception:
        return None

    box = element.optimalBoundingBox(False, False)
    found = []
    for index, face in enumerate(target.Faces, 1):
        try:
            if face.Surface.TypeId != kind or abs(face.Area - element.Area) > TOL:
                continue
            if (face.CenterOfMass - element.CenterOfMass).Length > TOL:
                continue
            other = face.optimalBoundingBox(False, False)
            if max(abs(a - b) for a, b in zip((box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax),
                                              (other.XMin, other.YMin, other.ZMin, other.XMax, other.YMax,
                                               other.ZMax))) > TOL:
                continue
        except Exception:
            continue
        found.append("Face%d" % index)
    return found[0] if len(found) == 1 else None


class ShellPanel(BasePanel):
    title = "Shell"
    converts_external = True
    icon_name = "HD_Shell"

    def __init__(self, ctx, feature=None):
        self.feature = feature
        self._shown = None
        self.ghost, self.see = preview.Ghost(), see_through.SeeThrough()
        self.ghost.on_clear = see_through.chained(self.ghost.on_clear, self.see)
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(PREVIEW_MS)
        self._ghost_timer.timeout.connect(self.update_preview)
        self._walls, self._asked, self._asked_key = {}, None, None
        super().__init__(ctx)
        if feature is not None:
            self._show_base()

    def build(self, form):
        self.faces = self.picker("Faces/Body", multiple=True, kinds=("Face", ""), required=False)
        self.faces.datums = False
        form.addRow("Faces/Body", self.faces)
        self.direction = SegmentedChoice(DIRECTIONS)
        form.addRow("Direction", self.direction)
        self.inside = quantity_box("mm", 1.0, 0.0)
        form.addRow("Inside Thickness", self.inside)
        self.outside = quantity_box("mm", 1.0, 0.0)
        form.addRow("Outside Thickness", self.outside)
        formula_box.keep(self.inside, self.outside)
        self.corners = SegmentedChoice(CORNER_TYPES)
        form.addRow("Shell Type", self.corners)
        self.direction.changed.connect(self._direction_changed)
        for box in (self.inside, self.outside):
            signal = getattr(box, "valueChanged", None)
            if signal is not None:
                try:
                    signal.connect(lambda *args: (self.refresh_ok(), self.schedule_preview()))
                except Exception:
                    pass
        self.corners.changed.connect(self.schedule_preview)
        self._direction_changed()

    def _direction_changed(self, *args):
        value = self.direction.value()
        self.inside.setEnabled(value in ("Inside", "Both"))
        self.outside.setEnabled(value in ("Outside", "Both"))
        self.refresh_ok()
        self.schedule_preview()

    def prefill(self, picks):
        from hybriddesign.gui.selection import Pick
        if self.feature is not None:
            base = self.feature.BaseFeature
            self.faces.set_picks([Pick(base, base, name, "") for name in shell.face_names(self.feature)])
            inside, outside = driven.now(self.feature, "Inside"), driven.now(self.feature, "Outside")
            self.direction.set_value("Both" if inside > 0 and outside > 0 else ("Outside" if outside > 0 else "Inside"))
            if inside > 0:
                self.inside.hd_set(inside)
            if outside > 0:
                self.outside.hd_set(outside)
            self.corners.set_value(self.feature.Corners)
            self._direction_changed()
        else:
            self.faces.set_picks([p for p in picks if self.faces._accepts(p)])
        self.set_active_field(self.faces)
        self.schedule_preview()

    def schedule_preview(self, *args):
        if not getattr(self, "_finished", True) and not self._applying:
            self._ghost_timer.start()

    def _wanted(self):
        if self.validate():
            return None
        body, names = self.target()
        base = self.feature.BaseFeature if self.feature is not None else body.Tip
        inside, outside = (float(v) for v in self.thicknesses())
        if base is None or base.Shape.isNull() or not base.Shape.Solids:
            return None
        request = {"faces": names, "inside": inside, "outside": outside, "corners": self.corners.value(), "label": body.Label}
        return (base.Name, base.Shape.hashCode(), tuple(names), inside, outside, self.corners.value()), base, request

    def update_preview(self):
        self._ghost_timer.stop()
        if self._finished or self._applying:
            return
        try:
            wanted = self._wanted()
        except Exception as exc:
            App.Console.PrintLog("[HD] shell: no preview (%s)\n" % exc)
            wanted = None
        if wanted is None:
            self._drop()
            self.ghost.clear()
            return
        key, base, request = wanted
        if key in self._walls:
            self._draw(key, base, request)
        elif key != self._asked_key:
            self._drop()
            shape = base.Shape.copy()
            shape.Placement = App.Placement()
            self._asked_key = key
            self._asked = compute_pool.submit("shell", {"base": shape}, request, limit=PREVIEW_S,
                                              callback=lambda answer: self._answered(key, answer))
            if self.ghost.root is not None:
                self.ghost.clear()

    def _answered(self, key, answer):
        if key != self._asked_key or self._finished:
            return
        self._asked = self._asked_key = None
        import Part
        why = answer.get("refused") or ("" if answer.get("ok") else "no preview: %s" % (
            "it takes longer than %d s" % PREVIEW_S if answer.get("late") else answer.get("error")))
        faces = None
        if not why:
            faces = Part.Shape()
            faces.importBrepFromString(answer["brep"])
        self._walls[key] = (faces, why)
        self.update_preview()

    def _draw(self, key, base, request):
        faces, why = self._walls[key]
        if faces is None:
            self.ghost.clear()
            self.set_status("%s%s" % (why[:1].upper(), why[1:]))
            App.Console.PrintLog("[HD] shell: %s\n" % why)
            return
        shown = faces.copy()
        shown.Placement = geometry.global_placement(base)
        self.set_status("")
        operation = "cut" if request["inside"] > 0 else "join"
        self.ghost.show(shown, operation=operation, key=key)
        if operation == "cut" and see_through.wanted("cut"):
            self.see.show(self.ghost.target_view(), [context.body_of(base)])
        else:
            self.see.clear()

    def _drop(self):
        if self._asked is not None:
            compute_pool.pool().cancel(self._asked)
        self._asked = self._asked_key = None

    def target(self):
        from hybriddesign.gui import commands
        body = context.body_of(self.feature) if self.feature is not None else None
        base = self.feature.BaseFeature if self.feature is not None else None
        names = []
        for pick in self.faces.items:
            owner_body = context.body_of(pick.owner)
            if owner_body is None:
                raise HDError("%s is not part of a body" % pick.owner.Label, "Pick faces of a body, or a body")
            if body is None:
                body = owner_body
            elif owner_body is not body:
                raise HDError("Shell works on one body at a time",
                              "Pick faces of %s only" % body.Label)
            if not pick.element.startswith("Face"):
                continue
            if base is not None:
                name = self._on_base(pick, body, base)
            else:
                name = commands.body_element(pick)[1]
            if name not in names:
                names.append(name)
        return body, names

    @staticmethod
    def _on_base(pick, body, base):
        if pick.owner is base:
            return pick.element
        element = pick.owner.Shape.getElement(pick.element).copy()
        if pick.owner is body:
            element.Placement = body.Placement.inverse().multiply(element.Placement)
        name = _same_face(base.Shape, element)
        if name is None:
            raise HDError("%s is not a face of %s, which the shell is built on" % (pick.element, base.Label),
                          "Pick the faces on %s" % base.Label)
        return name

    def thicknesses(self):
        value = self.direction.value()
        inside = self.inside.hd_value() if value in ("Inside", "Both") else 0.0
        outside = self.outside.hd_value() if value in ("Outside", "Both") else 0.0
        return inside, outside

    def validate(self):
        if self.feature is None and not self.faces.items:
            return "Select faces to remove, or a body to hollow"
        try:
            body, _names = self.target()
        except HDError as exc:
            return exc.message
        if body is None:
            return "Select faces to remove, or a body to hollow"
        inside, outside = self.thicknesses()
        value = self.direction.value()
        if value in ("Inside", "Both") and inside <= 0:
            return "Enter an inside thickness greater than zero"
        if value in ("Outside", "Both") and outside <= 0:
            return "Enter an outside thickness greater than zero"
        return self.broken_base(body) if self.feature is None else ""

    def selection_changed(self):
        self.refresh_ok()
        self.schedule_preview()

    def apply(self):
        missing = self.validate()
        if missing:
            raise HDError(missing)
        body, names = self.target()
        inside, outside = self.thicknesses()
        self._drop()
        self.ghost.clear()
        if self.feature is None:
            self.made = shell.create(body, names, inside, outside, self.corners.value())
        else:
            visibility.put_back(self.feature, self._shown or [])
            self.open_step()
            try:
                shell.update(self.feature, names, inside, outside, self.corners.value())
            except Exception:
                self._show_base()
                raise
        self.follow(self.feature or self.made, **{name: prop for name, prop, used in (
            ("inside", "Inside", inside), ("outside", "Outside", outside)) if used})

    def _show_base(self):
        self._shown = visibility.roll_back(self.feature)

    def cleanup(self):
        try:
            self._ghost_timer.stop()
        except RuntimeError:
            pass
        self._drop()
        self.ghost.clear(forget=True)
        if self.feature is None or self._shown is None:
            return
        visibility.put_back(self.feature, self._shown)
        self._shown = None

    def reject(self):
        shown = self._shown
        result = super().reject()
        if shown is not None:
            visibility.put_back(self.feature, shown)
        return result


def open(ctx, feature=None):
    from hybriddesign.gui import modify_view, shell_advice
    shell_advice.install()
    shell_advice.warm()
    ShellPanel(ctx, feature).show()
