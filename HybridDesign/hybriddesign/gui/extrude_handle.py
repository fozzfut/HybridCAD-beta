# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The distance handle on the Extrude arrow: grab it and drag the end of the extrude."""
import math

import FreeCAD as App
from pivy import coin

from hybriddesign.gui import handle_hover

NAME = "HD_ExtrudeHandle"


SHAFT_PX = 62.4
SHAFT_RADIUS_PX = 3.2
HEAD_PX = 26.0
HEAD_RADIUS_PX = 10.4
ACTIVE_GAIN = 1.5
CAMERA_FIELDS = ("position", "orientation", "height", "heightAngle", "focalDistance")
CAMERA_CHECK_MS = 300


def _rotation(forward):
    q = App.Rotation(App.Vector(1, 0, 0), App.Vector(forward).normalize()).Q
    return coin.SbRotation(q[0], q[1], q[2], q[3])


def _node(type_name, fallback):
    kind = coin.SoType.fromName(type_name)
    node = None if kind.isBad() else kind.createInstance()
    if node is not None:
        node.ref()
    if node is None:
        App.Console.PrintLog("[HD] extrude handle: no %s in this Coin, a plain %s instead\n"
                             % (type_name, fallback.__name__))
        node = fallback()
    return node


def _node_key(node):
    try:
        return int(node.this)
    except Exception:
        return id(node)


def pixel_mm(view, point):
    from hybriddesign.gui import orbit
    camera = view.getCameraNode()
    if camera is None:
        return None
    width, height = [int(v) for v in view.getSize()[:2]]
    if width <= 0 or height <= 0:
        return None
    q = camera.orientation.getValue().getValue()
    right = App.Rotation(q[0], q[1], q[2], q[3]).multVec(App.Vector(1, 0, 0))
    step = 10.0
    a = orbit.project_point(camera, App.Vector(point), width, height)
    b = orbit.project_point(camera, App.Vector(point) + right * step, width, height)
    pixels = math.hypot(b[0] - a[0], b[1] - a[1])
    if not (pixels > 1e-9 and math.isfinite(pixels)):
        return None
    return step / pixels


_ratio_said = []


def device_ratio(view):
    try:
        return float(view.graphicsView().devicePixelRatioF())
    except Exception as exc:
        if not _ratio_said:
            _ratio_said.append(str(exc))
            App.Console.PrintLog("[HD] extrude handle: no pixel ratio of the view (%s), the main window's\n" % exc)
    import FreeCADGui as Gui
    return float(Gui.getMainWindow().devicePixelRatioF())


class _Grip(object):
    def __init__(self, outline=None):
        self.root = coin.SoSeparator()
        self.material = coin.SoMaterial()
        self.root.addChild(self.material)
        turn = coin.SoTransform()

        turn.rotation.setValue(coin.SbVec3f(0, 0, 1), -math.pi / 2.0)
        self.root.addChild(turn)
        self.halo = None
        if outline is not None:
            group, paint = handle_hover.outline_group(outline)
            if group is not None:
                self.halo = (paint, coin.SoTranslation(), coin.SoCylinder(), coin.SoTranslation(), coin.SoCone())
                for at, shape in ((self.halo[1], self.halo[2]), (self.halo[3], self.halo[4])):
                    sep = coin.SoSeparator()
                    sep.addChild(at)
                    sep.addChild(shape)
                    group.addChild(sep)
                self.root.addChild(group)
        shaft_sep = coin.SoSeparator()
        self.shaft_at = coin.SoTranslation()
        self.shaft = coin.SoCylinder()
        shaft_sep.addChild(self.shaft_at)
        shaft_sep.addChild(self.shaft)
        self.root.addChild(shaft_sep)
        cone_sep = coin.SoSeparator()
        self.cone_at = coin.SoTranslation()
        self.cone = coin.SoCone()
        cone_sep.addChild(self.cone_at)
        cone_sep.addChild(self.cone)
        self.root.addChild(cone_sep)

    def size(self, shaft, shaft_radius, head, head_radius, grow=1.0, extra=0.0):
        shaft_radius, head, head_radius = shaft_radius * grow, head * grow, head_radius * grow
        self.shaft.height.setValue(shaft)
        self.shaft.radius.setValue(shaft_radius)
        self.shaft_at.translation.setValue(0.0, shaft / 2.0, 0.0)
        self.cone.height.setValue(head)
        self.cone.bottomRadius.setValue(head_radius)
        self.cone_at.translation.setValue(0.0, shaft + head / 2.0, 0.0)
        if self.halo is not None:
            _paint, shaft_at, cylinder, cone_at, cone = self.halo
            cylinder.height.setValue(shaft + 2.0 * extra)
            cylinder.radius.setValue(shaft_radius + extra)
            shaft_at.translation.setValue(0.0, shaft / 2.0, 0.0)
            cone.height.setValue(head + 2.0 * extra)
            cone.bottomRadius.setValue(head_radius + 1.6 * extra)
            cone_at.translation.setValue(0.0, shaft + head / 2.0, 0.0)

    def paint(self, color, gain=1.0, outline=None):
        self.material.diffuseColor.setValue(*[min(1.0, c * gain) for c in color])
        self.material.emissiveColor.setValue(*[min(1.0, c * gain) for c in color])
        if outline is not None and self.halo is not None:
            self.halo[0].rgb.setValue(*outline)


class DistanceHandle(object):
    def __init__(self, on_start, on_drag, on_set=None, label="Distance"):
        self.on_start = on_start
        self.on_drag = on_drag
        self.on_set = on_set
        self.label = label
        self.hover = handle_hover.HoverWatch(self)
        self.hovered = None
        self._reach = None
        self.typed = False
        self.cancelled = False
        self.off_screen = 0
        from hybriddesign.gui import draggers
        self.field = draggers.ValueField(self)
        self.clear_after = False
        self.view = None
        self.scene = None
        self.dragging = False
        self.start_length = 0.0
        self.start_distance = 0.0
        self.length = 0.0
        self.pending = None
        self.shaft_mm = self.head_mm = 0.0
        self.mm = 0.0
        self.sensors = []
        self.camera = None
        self.ratio = None
        self.camera_timer = None
        self.root = _node("SoSkipBoundingGroup", coin.SoGroup)
        self.root.setName(NAME)
        annotation = _node("So3DAnnotation", coin.SoAnnotation)
        self.root.addChild(annotation)
        pick = coin.SoPickStyle()

        pick.style = coin.SoPickStyle.SHAPE_ON_TOP
        annotation.addChild(pick)
        self.frame = coin.SoTransform()
        annotation.addChild(self.frame)
        self.place_node = coin.SoTransform()
        annotation.addChild(self.place_node)
        self.dragger = coin.SoTranslate1Dragger()

        self.grip, self.grip_hover = _Grip(), _Grip(outline=handle_hover.hover_outline())
        self.grip_active = _Grip(outline=handle_hover.active_outline())
        self.hover_switch = coin.SoSwitch()
        self.hover_switch.addChild(self.grip.root)
        self.hover_switch.addChild(self.grip_hover.root)
        self.hover_switch.whichChild = 0
        plain = coin.SoSeparator()
        plain.addChild(self.hover_switch)
        self.dragger.setPart("translator", plain)
        self.dragger.setPart("translatorActive", self.grip_active.root)
        self.dragger.setPart("feedback", coin.SoSeparator())
        self.dragger.setPart("feedbackActive", coin.SoSeparator())
        annotation.addChild(self.dragger)

        self.drag_sensors = []
        for field, react in ((self.dragger.isActive, self._active_changed),
                             (self.dragger.translation, self._translation_changed)):
            sensor = coin.SoFieldSensor(react, None)
            sensor.setPriority(0)
            sensor.attach(field)
            self.drag_sensors.append(sensor)

    def place(self, view, base, forward, length, color, frame=None):
        request = (view, App.Vector(base), App.Vector(forward), float(length), tuple(color), frame)
        if self.dragging:
            self.pending = request
            return False
        return self._apply(request)

    def _apply(self, request):
        view, base, forward, length, color, frame = request
        if view is None:
            self.clear()
            return False
        if frame is not None:
            plc = App.Placement(frame)
            q = plc.Rotation.Q
            self.frame.translation.setValue(plc.Base.x, plc.Base.y, plc.Base.z)
            self.frame.rotation.setValue(q[0], q[1], q[2], q[3])
        else:
            self.frame.translation.setValue(0.0, 0.0, 0.0)
            self.frame.rotation.setValue(0.0, 0.0, 0.0, 1.0)
        self.place_node.translation.setValue(base.x, base.y, base.z)
        self.place_node.rotation.setValue(_rotation(forward))
        self.grip.paint(color)
        self.grip_hover.paint(handle_hover.hover_colour(color), outline=handle_hover.hover_outline())
        self.grip_active.paint(handle_hover.active_colour(color), outline=handle_hover.active_outline())
        self.length = length
        self.dragger.translation.setValue(length, 0.0, 0.0)
        self._attach(view)
        self.ratio = device_ratio(view)
        self._watch(view)
        self.resize()
        self._reach = None
        self.hover.changed()
        return True

    def _attach(self, view):
        scene = view.getSceneGraph()
        if self.scene is not None and self.scene is not scene:
            self._detach()
        if self.scene is None or self.scene.findChild(self.root) < 0:
            scene.addChild(self.root)
        self.view, self.scene = view, scene
        self.hover.attach(view)

    def _detach(self):
        self.hover.detach()
        self._reach = None
        self._unwatch()
        if self.scene is not None:
            try:
                index = self.scene.findChild(self.root)
                if index >= 0:
                    self.scene.removeChild(index)
            except Exception as exc:
                App.Console.PrintLog("[HD] extrude handle: not taken out of its view: %s\n" % exc)
        self.view = self.scene = None

    def clear(self):
        self.pending = None
        if self.dragging:
            self.clear_after = True
            return
        self.field.hide(refocus=True)
        self._detach()

    def close(self):
        self.clear()
        self.hover.detach()
        self.field.close()

    def shown(self):
        return self.scene is not None and self.scene.findChild(self.root) >= 0

    def _watch(self, view):
        camera = view.getCameraNode()
        if camera is None:
            self._unwatch()
            return
        key = _node_key(camera)
        self._start_camera_check()
        if self.sensors and key == self.camera:
            return
        self._unwatch_sensors()
        for name in CAMERA_FIELDS:
            field = camera.getField(name)
            if field is None:
                continue
            sensor = coin.SoFieldSensor(self._camera_moved, None)
            sensor.setPriority(0)
            sensor.attach(field)
            self.sensors.append(sensor)
        self.camera = key

    def _unwatch(self):
        self._stop_camera_check()
        self._unwatch_sensors()

    def _start_camera_check(self):
        if self.camera_timer is None:
            from PySide import QtCore
            self.camera_timer = QtCore.QTimer()
            self.camera_timer.setInterval(CAMERA_CHECK_MS)
            self.camera_timer.timeout.connect(self._check_camera)
        if not self.camera_timer.isActive():
            self.camera_timer.start()

    def _stop_camera_check(self):
        if self.camera_timer is not None:
            try:
                self.camera_timer.stop()
            except Exception:
                pass

    def _check_camera(self):
        try:
            if self.view is None or not self.shown():
                self._stop_camera_check()
                return
            camera = self.view.getCameraNode()
            if camera is None or _node_key(camera) == self.camera:
                return
            self.ratio = device_ratio(self.view)
            self._watch(self.view)
            if not self.dragging:
                self.resize()
        except Exception as exc:
            self._stop_camera_check()
            App.Console.PrintLog("[HD] extrude handle: the view's camera not followed: %s\n" % exc)

    def _unwatch_sensors(self):
        sensors, self.sensors, self.camera = self.sensors, [], None
        for sensor in sensors:
            try:
                sensor.detach()
            except Exception as exc:
                App.Console.PrintLog("[HD] extrude handle: a camera sensor not detached: %s\n" % exc)

    def _camera_moved(self, *args):
        try:
            self._reach = None
            self.hover.changed()
            if self.shown():
                self.resize()
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude handle not resized: %s\n" % exc)

    def resize(self):
        if self.view is None:
            return False
        tip = self.tip()
        mm = pixel_mm(self.view, tip) if tip is not None else None
        if mm is None:
            if self.shaft_mm > 0.0:
                return False
            mm = max(abs(self.length), 1.0) * 0.01
            App.Console.PrintLog("[HD] extrude handle: no pixel size in this view, %.4f mm per pixel assumed\n" % mm)
        mm *= self.ratio if self.ratio else device_ratio(self.view)
        self.shaft_mm, self.head_mm = SHAFT_PX * mm, HEAD_PX * mm
        self.grip.size(self.shaft_mm, SHAFT_RADIUS_PX * mm, self.head_mm, HEAD_RADIUS_PX * mm)
        self.grip_hover.size(self.shaft_mm, SHAFT_RADIUS_PX * mm, self.head_mm, HEAD_RADIUS_PX * mm,
                             handle_hover.HOVER_GROW, handle_hover.HOVER_OUTLINE_PX * mm)
        self.grip_active.size(self.shaft_mm, SHAFT_RADIUS_PX * mm, self.head_mm, HEAD_RADIUS_PX * mm,
                              handle_hover.HOVER_GROW, handle_hover.ACTIVE_OUTLINE_PX * mm)
        self.mm = mm
        return True

    def _world(self, along):
        base = App.Vector(*self.place_node.translation.getValue().getValue())
        q = self.place_node.rotation.getValue().getValue()
        forward = App.Rotation(q[0], q[1], q[2], q[3]).multVec(App.Vector(1, 0, 0))
        local = base + forward * (float(self.dragger.translation.getValue()[0]) + along)
        t = self.frame.translation.getValue().getValue()
        r = self.frame.rotation.getValue().getValue()
        return App.Placement(App.Vector(*t), App.Rotation(r[0], r[1], r[2], r[3])).multVec(local)

    def tip(self):
        if not self.shown():
            return None
        return self._world(0.0)

    def head_ends(self):
        if not self.shown():
            return None
        return self._world(self.shaft_mm), self._world(self.shaft_mm + self.head_mm)

    def grip_point(self):
        if not self.shown():
            return None
        return self._world(self.shaft_mm + self.head_mm / 2.0)

    def under(self, view, x, y, radius=5.0):
        if not self.shown() or view is None:
            return False
        try:
            camera = view.getCameraNode()
            width, height = view.getSize()[:2]
            probe = coin.SoSeparator()
            probe.ref()
            probe.addChild(camera)
            probe.addChild(self.root)
            try:
                action = coin.SoRayPickAction(coin.SbViewportRegion(int(width), int(height)))
                action.setPoint(coin.SbVec2s(int(x), int(y)))
                action.setRadius(radius)
                action.apply(probe)
                return action.getPickedPoint() is not None
            finally:
                probe.removeAllChildren()
                probe.unref()
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude handle pick: %s\n" % exc)
            return False

    def hover_probe(self, view, x, y):
        if self.dragging or view is None or view is not self.view or not self.shown():
            return None
        if self._reach is None:
            from hybriddesign.gui import screen_size
            tip = self.tip()
            at = screen_size.project(view, tip) if tip is not None else None
            if at is None:
                self._reach = []
            else:
                reach = (SHAFT_PX + HEAD_PX * handle_hover.HOVER_GROW + HEAD_RADIUS_PX) * handle_hover.REACH_SLACK
                ratio = self.ratio or device_ratio(view)
                self._reach = [(at[0], at[1], (reach + handle_hover.REACH_MARGIN_PX) * ratio)]
        if not handle_hover.reach_hit(self._reach, x, y):
            return None
        handle_hover.STATS["picks"] += 1
        return "distance" if self.under(view, x, y) else None

    def set_hover(self, key):
        self.hovered = key
        want = 1 if key is not None else 0
        if self.hover_switch.whichChild.getValue() != want:
            self.hover_switch.whichChild = want

    def hover_tip(self, key):
        from hybriddesign.gui import draggers
        try:
            value = draggers.format_value(self.on_start(), "mm")
        except Exception:
            value = ""
        text = "Drag to change %s%s" % (self.label, (": " + value) if value else "")
        if self.on_set is not None:
            text += "\nWhile it is held, type a number: Enter applies it, Esc puts back the value before the drag"
        return text

    def shown_look(self):
        if bool(self.dragger.isActive.getValue()):
            state, grip = "active", self.grip_active
        elif self.hover_switch.whichChild.getValue() == 1:
            state, grip = "hover", self.grip_hover
        else:
            state, grip = "plain", self.grip
        mm = getattr(self, "mm", 0.0) or 1.0
        return state, handle_hover.rgb_of(grip.material), float(grip.cone.bottomRadius.getValue()) / mm

    def field_anchor(self):
        return self.grip_point()

    def field_typing(self):
        if self.dragging:
            self.typed = True

    def _field_commit(self, text):
        from hybriddesign.gui import draggers
        try:
            value = round(draggers.parse_value(text, "mm"), 3)
        except ValueError:
            self.field.refuse()
            return
        self.typed = True
        try:
            self.on_set(value)
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude handle: %s not set (%s)\n" % (value, exc))
        self.field.hide(refocus=True)

    def _field_cancel(self):
        self.cancelled = True
        try:
            if abs(float(self.on_start()) - self.start_distance) > 1e-12:
                self.on_set(self.start_distance)
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude handle: Esc not applied (%s)\n" % exc)
        self.field.hide(refocus=True)

    def _field_left(self):
        if self.field._quiet or self.dragging:
            return
        self.field.hide()

    def _active_changed(self, *args):
        active = bool(self.dragger.isActive.getValue())
        if active and not self.dragging:
            self._started()
        elif not active and self.dragging:
            self._finished()

    def _translation_changed(self, *args):
        if self.dragging:
            self._moved()

    def _started(self, *args):
        self.dragging = True
        self.clear_after = False
        self.typed = self.cancelled = False
        self.off_screen = 0
        self.hover.drag_started()
        self.start_length = float(self.dragger.translation.getValue()[0])
        try:
            self.start_distance = float(self.on_start())
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude handle grab: %s\n" % exc)
            self.start_distance = self.start_length
        if self.on_set is not None and self.view is not None:
            self.field.open(self.view, self.start_distance, "mm")

    def _moved(self, *args):
        from hybriddesign.gui import screen_size
        grip = self.grip_point()
        if grip is not None and self.view is not None and not screen_size.held_point_on_screen(self.view, grip):
            self.off_screen += 1
            if self.off_screen == 1:
                try:
                    self.off_screen_at = (tuple(grip), screen_size.project(self.view, grip),
                                          screen_size.viewport_size(self.view))
                except Exception as exc:
                    self.off_screen_at = repr(exc)
            return
        if self.field.visible():
            self.field.follow()
        if self.typed or self.cancelled:
            return
        length = float(self.dragger.translation.getValue()[0])
        try:
            self.on_drag(self.start_length, length, self.start_distance)
        except Exception as exc:
            App.Console.PrintLog("[HD] extrude handle drag: %s\n" % exc)
            return
        if self.field.visible():
            try:
                self.field.show_value(self.on_start())
            except Exception:
                pass

    def _finished(self, *args):
        self.dragging = False
        self.hover.drag_ended()
        if self.off_screen:
            App.Console.PrintLog("[HD] extrude handle: %d motion(s) of the drag not taken - the dragger put the grip "
                                 "where no cursor is (its line almost along the view?); the first: grip, its "
                                 "pixel, the viewport %s\n" % (self.off_screen, getattr(self, "off_screen_at", None)))
            self.off_screen = 0
        if self.field.visible() and not (self.typed or self.cancelled):
            try:
                self.field.edit.setFocus()
                self.field.edit.selectAll()
            except (RuntimeError, AttributeError):
                pass
        pending, self.pending = self.pending, None
        clear, self.clear_after = self.clear_after, False

        from PySide import QtCore
        if clear:
            QtCore.QTimer.singleShot(0, lambda: (not self.dragging) and self._detach())
        elif pending is not None:
            QtCore.QTimer.singleShot(0, lambda: (not self.dragging) and self._apply(pending))
