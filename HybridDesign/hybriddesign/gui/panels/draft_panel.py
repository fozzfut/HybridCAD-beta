# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Draft (hybriddesign/ops/draft.py); the feature stays a PartDesign::Draft."""
import time

import FreeCAD as App
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.ops import draft, geometry
from hybriddesign.gui import formula_box, preview
from hybriddesign.gui.preview_source import GeometrySource
from hybriddesign.gui.panels.base import BasePanel, quantity_box

PLANE_TYPES = ("App::Plane", "PartDesign::Plane")


class DraftPanel(BasePanel):
    title = "Draft"
    edits_body = True
    icon_name = "HD_Draft"

    def build(self, form):
        self.ghost = preview.Ghost()
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(120)
        self._ghost_timer.timeout.connect(self.update_preview)
        self._source = GeometrySource(self.doc, self.ghost, self.schedule_preview)
        self.arc = None
        self.quick = QuickFaces()
        self.quick_costs = []
        self._quick_timer = QtCore.QTimer()
        self._quick_timer.setSingleShot(True)
        self._quick_timer.setInterval(0)
        self._quick_timer.timeout.connect(self.quick_update)
        self._exact_key = None
        self.faces = self.picker("Faces", multiple=True, kinds=("Face",))
        form.addRow("Faces", self.faces)
        self.plane = self.picker("Fixed Plane", multiple=False, kinds=("Face",), owner_types=PLANE_TYPES)
        self.plane.origin, self.plane.flat = "App::Plane", True
        form.addRow("Pull Direction", self.plane)
        self.angle = quantity_box("deg", 1.5, -90.0, 90.0)
        form.addRow("Angle", self.angle)
        formula_box.keep(self.angle)
        self.flip = QtWidgets.QCheckBox("Flip pull direction")
        form.addRow("", self.flip)
        for name in ("valueChanged", "editingFinished"):
            signal = getattr(self.angle, name, None)
            if signal is not None:
                try:
                    signal.connect(self.values_changed)
                except Exception:
                    pass
        self.flip.toggled.connect(self.values_changed)

    def prefill(self, picks):
        self.faces.set_picks([p for p in picks if self.faces._accepts(p)])
        self.set_active_field(self.plane if self.faces.items else self.faces)
        self.schedule_preview()

    def values_changed(self, *args):
        self.refresh_ok()
        self.schedule_preview()

    def schedule_preview(self, *args):
        if self._finished or self._applying:
            return
        try:
            self._ghost_timer.start()
        except Exception:
            self.update_preview()
            return
        try:
            self._quick_timer.start()
        except (AttributeError, RuntimeError):
            pass

    def hinge(self, face, normal, on_plane):
        outward = self._normal(face)
        pull = normal * (-1.0 if self.flip.isChecked() else 1.0)
        away = pull * -1.0
        up = away - outward * away.dot(outward)
        if up.Length < 1e-9:
            return None
        up.normalize()
        across = up.dot(normal)
        if abs(across) < 1e-9:
            return None
        middle = App.Vector(face.CenterOfMass)
        axis = up.cross(outward)
        if axis.Length < 1e-9:
            return None
        return middle + up * ((on_plane - middle).dot(normal) / across), axis

    def _fixed(self, plane):
        owner, sub = plane
        if sub:
            fixed = geometry.global_shape(owner, sub)
            if fixed.ShapeType != "Face" or not geometry.is_planar(fixed):
                return None
            return self._normal(fixed), App.Vector(fixed.CenterOfMass)
        placement = geometry.global_placement(owner)
        return placement.Rotation.multVec(App.Vector(0, 0, 1)), App.Vector(placement.Base)

    def quick_update(self):
        if self._finished or self._applying:
            return
        started = time.perf_counter()
        try:
            inputs = self._inputs()
        except Exception:
            inputs = None
        view = self.ghost.target_view() if inputs is not None else None
        if inputs is None or view is None:
            self.quick.hide()
            return
        body, names, plane, key = inputs
        if key == self._exact_key:
            self.quick.hide()
            self.ghost.set_hidden(False)
            return
        try:
            layout = (body.Name, tuple(names), plane[0].Name, plane[1], bool(self.flip.isChecked()),
                      getattr(self._source, "_revision", None))
            if layout != self.quick.layout:
                fixed = self._fixed(plane)
                faces = []
                for name in names:
                    face = self.face_of(body, name)
                    turn = (self.hinge(face, fixed[0], fixed[1])
                            if fixed is not None and face.ShapeType == "Face" and geometry.is_planar(face) else None)
                    faces.append((face, turn))
                self.quick.build(layout, faces)
            self.quick.show(view, self.view_frame(view), float(self.angle.hd_value()))
        except Exception as exc:
            App.Console.PrintLog("[HD] draft: no quick ghost (%s)\n" % exc)
            self.quick.hide()
            return
        self.ghost.set_hidden(True)
        self.quick_costs.append((time.perf_counter() - started) * 1000.0)
        try:
            from hybriddesign.gui import responsiveness as rs
            tool = getattr(self, "_response_tool", None)
            if tool and rs.owed(tool) and not rs.updating():
                rs.settle(tool, "quick")
        except Exception:
            pass

    def _exact_drawn(self):
        try:
            inputs = self._inputs()
        except Exception:
            inputs = None
        self._exact_key = inputs[3] if inputs is not None else None
        self.quick.hide()

    def _inputs(self):
        body, names, plane = self.target()
        if body is None or plane is None or not names:
            return None
        key = (body.Name, tuple(names), plane[0].Name, plane[1], round(float(self.angle.hd_value()), 9),
               bool(self.flip.isChecked()))
        return body, names, plane, key

    def _prepared(self):
        inputs = self._inputs()
        if inputs is None:
            return None
        body, names, plane, key = inputs
        angle, flip = self.angle.hd_value(), self.flip.isChecked()

        def make():
            return self.built(body, names, plane, angle, flip)

        prepared = self._source.get(key, make)
        return None if prepared is None else (key, prepared)

    def update_preview(self):
        self._ghost_timer.stop()
        if self._applying:
            return
        if self._finished:
            self.ghost.clear()
            self.arc_hide()
            return
        self.arc_follow()
        try:
            if self.missing():
                self.ghost.clear()
                return
            prepared = self._prepared()
            if prepared is None:
                self.ghost.clear()
                return
            key, (token, (shape, why)) = prepared
        except Exception as exc:
            App.Console.PrintLog("[HD] draft preview skipped: %s\n" % exc)
            self.ghost.clear()
            return
        if shape is None or shape.isNull():
            text = "Draft does not build at %g deg%s" % (self.angle.hd_value(), (": %s" % why) if why else "")
            self._say_preview_refusal(key, text)
            self.ghost.clear()
            self._exact_drawn()
            return
        self._drop_preview_refusal()

        self.ghost.show(shape, operation="neutral", key=token)
        self._exact_drawn()

    def preview_refusal(self):
        said = getattr(self, "_preview_refusal", None)
        if not said:
            return None
        try:
            inputs = self._inputs()
        except Exception:
            return None
        return said[1] if inputs is not None and inputs[3] == said[0] else None

    def _say_preview_refusal(self, key, text):
        self._preview_refusal = (key, text)
        self._guidance = text
        self.refresh_ok()
        ok = getattr(self, "_ok_refusal", None)
        try:
            if ok is not None and ok[0] == key and self.status.text() == ok[1]:
                return
        except RuntimeError:
            return
        self.set_status(text, error=True, report=False)

    def _drop_preview_refusal(self):
        if getattr(self, "_preview_refusal", None) is None:
            return
        self._preview_refusal = None
        self.refresh_ok()

    def accept(self):
        try:
            self._ghost_timer.stop()
        except Exception:
            pass
        accepted = super().accept()
        if not accepted and not self._finished:
            try:
                inputs = self._inputs()
                self._ok_refusal = (inputs[3] if inputs is not None else None, self.status.text())
            except Exception:
                self._ok_refusal = None
        return accepted

    def cleanup(self):
        for timer in ("_ghost_timer", "_quick_timer"):
            try:
                getattr(self, timer).stop()
            except Exception:
                pass
        try:
            self.quick.close()
        except Exception as exc:
            App.Console.PrintLog("[HD] draft: the quick ghost was not taken away (%s)\n" % exc)
        self._source.close()
        self.ghost.clear(forget=True)
        if self.arc is not None:
            self.arc.close()

    def signed_angle(self):
        value = float(self.angle.hd_value())
        return -value if self.flip.isChecked() else value

    def set_signed_angle(self, value):
        flipped = value < 0
        if self.flip.isChecked() != flipped:
            self.flip.setChecked(flipped)
        self.angle.hd_set(abs(value))

    @staticmethod
    def _normal(face):
        u0, u1, v0, v1 = face.ParameterRange
        return App.Vector(face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0))

    def arc_spec(self):
        from hybriddesign.gui import draggers
        try:
            body, names, plane = self.target()
        except HDError:
            return None
        if body is None or not names or plane is None:
            return None
        face = self.face_of(body, names[0])
        if face.ShapeType != "Face" or not geometry.is_planar(face):
            return None
        outward = self._normal(face)
        owner, sub = plane
        if sub:
            fixed = geometry.global_shape(owner, sub)
            if fixed.ShapeType != "Face" or not geometry.is_planar(fixed):
                return None
            normal, on_plane = self._normal(fixed), App.Vector(fixed.CenterOfMass)
        else:
            placement = geometry.global_placement(owner)
            normal, on_plane = placement.Rotation.multVec(App.Vector(0, 0, 1)), App.Vector(placement.Base)
        flipped = self.flip.isChecked()
        pull = normal * (-1.0 if flipped else 1.0)
        away = pull * -1.0
        up = away - outward * away.dot(outward)
        if up.Length < 1e-9:
            return None
        up.normalize()
        across = up.dot(normal)
        if abs(across) < 1e-9:
            return None
        middle = App.Vector(face.CenterOfMass)
        hinge = middle + up * ((on_plane - middle).dot(normal) / across)
        axis = up.cross(outward)
        if axis.Length < 1e-9:
            return None
        return draggers.Spec("draft", draggers.ARC, hinge, axis, self.signed_angle, self.set_signed_angle, ref=up,
                             color=draggers.DRAFT_COLOR, unit="deg", factor=-1.0 if flipped else 1.0,
                             turn=float(self.angle.hd_value()), low=-89.9, high=89.9, span=(-25.0, 25.0),
                             spoke=True, snap=0.5, label="Draft angle")

    def arc_follow(self):
        if self._finished:
            self.arc_hide()
            return
        try:
            spec = self.arc_spec()
            if spec is None:
                self.arc_hide()
                return
            if self.arc is None:
                from hybriddesign.gui import draggers

                self.arc = draggers.Manipulator("HD_DraftArc", on_change=self.arc_soon, tag="draft arc")
            view = self.ghost.target_view()
            frame = self.view_frame(view) if view is not None else None
            self.arc.place(view, [spec], frame=frame)
        except Exception as exc:
            App.Console.PrintLog("[HD] the draft arc was not placed: %s\n" % exc)
            self.arc_hide()

    def arc_soon(self):
        QtCore.QTimer.singleShot(0, self.arc_follow)

    def arc_hide(self):
        if self.arc is not None:
            self.arc.clear()

    @staticmethod
    def face_of(body, name):
        return geometry.global_shape(body, name)

    @staticmethod
    def built(body, names, plane, angle, flip):
        return draft.preview(body, names, plane, angle, flip)

    def target(self):
        from hybriddesign.gui import commands
        body, names = None, []
        for pick in self.faces.items:
            owner_body, name = commands.body_element(pick)
            if body is None:
                body = owner_body
            elif owner_body is not body:
                raise HDError("Draft works on one body at a time", "Pick faces of %s only" % body.Label)
            if name not in names:
                names.append(name)
        plane = None
        pick = self.plane.first
        if pick is not None:
            if pick.element.startswith("Face"):
                plane_body, name = commands.body_element(pick)
                if body is not None and plane_body is not body:
                    raise HDError("The fixed face has to be a face of %s" % body.Label,
                                  "Or pick a construction plane")
                plane = (plane_body, name)
            else:
                plane = (pick.owner, "")
        return body, names, plane

    def validate(self):
        return self.missing() or self.preview_refusal() or ""

    def missing(self):
        if not self.faces.items:
            return "Select the faces to draft"
        if self.plane.first is None:
            return "Select the fixed plane: a planar face or a construction plane"
        angle = self.angle.hd_value()
        if not 0.0 < angle < 90.0:
            return "Enter an angle between 0 and 90 degrees"
        try:
            body, names, plane = self.target()
            draft.check_plane(names, plane)
        except HDError as exc:
            return exc.message
        return self.broken_base(body)

    def selection_changed(self):
        self.refresh_ok()
        self.schedule_preview()
        if not self.faces.items or self.plane.first is None:
            self.arc_hide()

    def apply(self):
        missing = self.missing()
        if missing:
            raise HDError(missing)
        body, names, plane = self.target()
        self.made = draft.create(body, names, plane, self.angle.hd_value(), self.flip.isChecked())
        self.follow(self.made, angle="Angle")


class QuickFaces(object):
    NAME = "HD_DraftQuick"

    def __init__(self):
        self.root = None
        self.scene = None
        self.layout = None
        self.turns = []
        self.angle = None

    def build(self, layout, faces):
        from pivy import coin
        if self.root is None:
            self.root = coin.SoSeparator()
            self.root.setName(self.NAME)
            pick = coin.SoPickStyle()
            pick.style = coin.SoPickStyle.UNPICKABLE
            self.root.addChild(pick)
            hints = coin.SoShapeHints()
            hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
            self.root.addChild(hints)
            self.frame = coin.SoTransform()
            self.root.addChild(self.frame)
            self.switch = coin.SoSwitch()
            self.switch.whichChild = -1
            self.root.addChild(self.switch)
        self.switch.removeAllChildren()
        content = coin.SoSeparator()
        self.switch.addChild(content)
        self.turns = []
        color = preview.COLORS["neutral"]
        for face, turn in faces:
            if turn is None:
                continue
            sep = coin.SoSeparator()
            node = coin.SoTransform()
            sep.addChild(node)
            sep.addChild(preview._shape_node(face, color))
            content.addChild(sep)
            self.turns.append((node, turn[0], turn[1]))
        self.layout = layout
        self.angle = None

    def show(self, view, frame, angle):
        if self.root is None or not self.turns:
            self.hide()
            return False
        plc = App.Placement(frame) if frame is not None else App.Placement()
        q = plc.Rotation.Q
        self.frame.translation.setValue(plc.Base.x, plc.Base.y, plc.Base.z)
        self.frame.rotation.setValue(q[0], q[1], q[2], q[3])
        for node, hinge, axis in self.turns:
            turned = App.Placement(App.Vector(), App.Rotation(axis, float(angle)), hinge)
            q = turned.Rotation.Q
            node.translation.setValue(turned.Base.x, turned.Base.y, turned.Base.z)
            node.rotation.setValue(q[0], q[1], q[2], q[3])
        self.angle = float(angle)
        scene = view.getSceneGraph()
        if self.scene is not None and self.scene is not scene:
            self._detach()
        if scene.findChild(self.root) < 0:
            scene.addChild(self.root)
        self.scene = scene
        if self.switch.whichChild.getValue() != 0:
            self.switch.whichChild = 0
        return True

    def hide(self):
        if self.root is not None and self.switch.whichChild.getValue() != -1:
            self.switch.whichChild = -1

    def shown(self):
        return (self.root is not None and self.scene is not None and self.scene.findChild(self.root) >= 0
                and self.switch.whichChild.getValue() == 0)

    def _detach(self):
        if self.scene is not None and self.root is not None:
            try:
                index = self.scene.findChild(self.root)
                if index >= 0:
                    self.scene.removeChild(index)
            except Exception:
                pass
        self.scene = None

    def close(self):
        self.hide()
        self._detach()
        self.layout = None
        self.turns = []


def open(ctx):
    DraftPanel(ctx).show()
