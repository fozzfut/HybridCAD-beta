# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Handles on the model: arrows that drag a distance, arcs that drag an angle, and a value field at the handle."""
import math

import FreeCAD as App
from pivy import coin
from PySide import QtCore, QtWidgets

from hybriddesign.gui import handle_hover, screen_size

NAME = "HD_Draggers"
ARROW, ARC = "arrow", "arc"


ARROW_GAP_PX = 13.0
ARROW_SHAFT_PX = 54.6
ARROW_SHAFT_RADIUS_PX = 2.3
ARROW_HEAD_PX = 23.4
ARROW_HEAD_RADIUS_PX = 7.8
ARC_RADIUS_PX = 85.8
ARC_TUBE_PX = 2.9
ARC_BALL_PX = 8.5
ARC_SEGMENTS = 24
TUBE_SIDES = 8
ACTIVE_GAIN = 1.45
FIELD_OFFSET_PX = (18, 12)
BALL_CLEAR_PX = 26.0
BALL_SETTLE_MS = 80

X_COLOR = (0.90, 0.22, 0.20)
Y_COLOR = (0.25, 0.72, 0.22)
Z_COLOR = (0.22, 0.45, 0.95)
AXIS_COLORS = (X_COLOR, Y_COLOR, Z_COLOR)
EDGE_COLOR = (0.95, 0.75, 0.15)
DRAFT_COLOR = (1.00, 0.55, 0.10)

UNIT_TEXT = {"mm": "mm", "deg": "\u00b0"}


def _log(text):
    App.Console.PrintLog("[HD] draggers: %s\n" % text)


def _node(type_name, fallback):
    kind = coin.SoType.fromName(type_name)
    node = None if kind.isBad() else kind.createInstance()
    if node is not None:
        node.ref()
        return node
    _log("no %s in this Coin, a plain %s instead" % (type_name, fallback.__name__))
    return fallback()


def _sb_rotation(rotation):
    q = rotation.Q
    return coin.SbRotation(q[0], q[1], q[2], q[3])


def _unit(vector):
    v = App.Vector(vector)
    length = v.Length
    if not (length > 1e-12):
        return None
    return v * (1.0 / length)


def frame_rotation(xdir, zdir):
    z = _unit(zdir)
    x = App.Vector(xdir) - z * App.Vector(xdir).dot(z)
    x = _unit(x)
    if x is None:
        x = perpendicular(z)
    y = z.cross(x)
    m = App.Matrix(x.x, y.x, z.x, 0.0,
                   x.y, y.y, z.y, 0.0,
                   x.z, y.z, z.z, 0.0,
                   0.0, 0.0, 0.0, 1.0)
    return App.Placement(m).Rotation


def perpendicular(axis):
    a = _unit(axis)
    found = _unit(a.cross(App.Vector(1, 0, 0)))
    return found if found is not None else _unit(a.cross(App.Vector(0, 1, 0)))


def _cpp(obj):
    try:
        import shiboken6 as shiboken
    except ImportError:
        import shiboken2 as shiboken
    try:
        return shiboken.getCppPointer(obj)[0]
    except Exception:
        return id(obj)


def shift_held(dragger=None):
    if dragger is not None:
        try:
            event = dragger.getEvent()
            if event is not None:
                return bool(event.wasShiftDown())
        except Exception:
            pass
    try:
        return bool(QtWidgets.QApplication.queryKeyboardModifiers() & QtCore.Qt.ShiftModifier)
    except Exception:
        return False


def event_cursor(dragger):
    try:
        event = dragger.getEvent()
        if event is not None:
            at = event.getPosition()
            return float(at[0]), float(at[1])
    except Exception:
        pass
    return None


def format_value(value, unit):
    text = ("%.3f" % float(value)).rstrip("0").rstrip(".")
    if text in ("-0", ""):
        text = "0"
    return "%s %s" % (text, UNIT_TEXT.get(unit, unit or ""))


def parse_value(text, unit):
    raw = (text or "").strip()
    if not raw:
        raise ValueError("empty")
    from hybriddesign.gui import formula_box
    number = formula_box.named(raw, unit)
    if number is not None:
        return number
    if raw.count(",") == 1 and "." not in raw:
        raw = raw.replace(",", ".")
    plain = raw
    for suffix in ("mm", "deg", "\u00b0"):
        if plain.endswith(suffix):
            plain = plain[:-len(suffix)].strip()
            break
    try:
        return float(plain)
    except ValueError:
        pass
    try:
        quantity = App.Units.Quantity(raw.replace("\u00b0", "deg"))
        return float(quantity.getValueAs("deg" if unit == "deg" else "mm"))
    except Exception as exc:
        raise ValueError(str(exc))


class Spec(object):
    def __init__(self, key, kind, origin, axis, get, set, ref=None, color=X_COLOR, unit=None, factor=1.0,
                 turn=0.0, low=None, high=None, on_start=None, span=(15.0, 75.0), spoke=False, decimals=3,
                 snap=None, magnet=None, label=None, on_end=None):
        self.key = key
        self.label = label or key
        self.on_end = on_end
        self.kind = kind
        self.origin = App.Vector(origin)
        self.axis = _unit(axis)
        if self.axis is None:
            raise ValueError("a handle needs a direction")
        self.get = get
        self.set = set
        self.ref = _unit(ref) if ref is not None else None
        self.color = tuple(color)
        self.unit = unit or ("mm" if kind == ARROW else "deg")
        self.factor = float(factor)
        self.turn = float(turn)
        self.low = low
        self.high = high
        self.on_start = on_start
        self.span = (float(span[0]), float(span[1]))
        self.spoke = bool(spoke)
        self.decimals = int(decimals)
        self.snap = float(snap) if snap else None
        self.magnet = magnet

    def clamp(self, value):
        if self.low is not None:
            value = max(float(self.low), value)
        if self.high is not None:
            value = min(float(self.high), value)
        return round(value, self.decimals)

    def placement(self):
        if self.kind == ARROW:
            rotation = App.Rotation(App.Vector(1, 0, 0), self.axis)
        else:
            rotation = frame_rotation(self.ref or perpendicular(self.axis), self.axis)
        return App.Placement(self.origin, rotation)

    def look(self):
        return (self.kind, self.color, self.span, self.spoke)


def _flat(root, color):
    light = coin.SoLightModel()
    light.model = coin.SoLightModel.BASE_COLOR
    root.addChild(light)
    paint = coin.SoBaseColor()
    paint.rgb.setValue(*color)
    root.addChild(paint)
    return paint


def _arrow_geometry(parent, grow=1.0, extra=0.0):
    shaft = coin.SoSeparator()
    at = coin.SoTranslation()
    at.translation.setValue(0.0, ARROW_GAP_PX + ARROW_SHAFT_PX / 2.0, 0.0)
    cylinder = coin.SoCylinder()
    cylinder.height.setValue(ARROW_SHAFT_PX + 2.0 * extra)
    cylinder.radius.setValue(ARROW_SHAFT_RADIUS_PX * grow + extra)
    shaft.addChild(at)
    shaft.addChild(cylinder)
    parent.addChild(shaft)
    head = coin.SoSeparator()
    at = coin.SoTranslation()
    at.translation.setValue(0.0, ARROW_GAP_PX + ARROW_SHAFT_PX + ARROW_HEAD_PX * grow / 2.0, 0.0)
    cone = coin.SoCone()
    cone.height.setValue(ARROW_HEAD_PX * grow + 2.0 * extra)
    cone.bottomRadius.setValue(ARROW_HEAD_RADIUS_PX * grow + 1.6 * extra)
    head.addChild(at)
    head.addChild(cone)
    parent.addChild(head)
    return cone


def _arrow_part(scale, color, grow=1.0, outline=None):
    root = coin.SoSeparator()
    paint = _flat(root, color)
    root.addChild(scale)
    turn = coin.SoTransform()
    turn.rotation.setValue(coin.SbVec3f(0, 0, 1), -math.pi / 2.0)
    root.addChild(turn)
    if outline is not None:
        group, _paint = handle_hover.outline_group(outline[0])
        if group is not None:
            _arrow_geometry(group, grow, outline[1])
            root.addChild(group)
    cone = _arrow_geometry(root, grow)
    return root, paint, cone


def _arc_point(angle_deg, radius=ARC_RADIUS_PX):
    a = math.radians(angle_deg)
    return App.Vector(radius * math.cos(a), radius * math.sin(a), 0.0)


def _arc_geometry(parent, span, ball_at, tube, ball_radius):
    start, end = span
    points = []
    for i in range(ARC_SEGMENTS + 1):
        a = math.radians(start + (end - start) * i / float(ARC_SEGMENTS))
        radial = App.Vector(math.cos(a), math.sin(a), 0.0)
        centre = radial * ARC_RADIUS_PX
        for j in range(TUBE_SIDES + 1):
            b = 2.0 * math.pi * j / float(TUBE_SIDES)
            p = centre + radial * (tube * math.cos(b)) + App.Vector(0, 0, tube * math.sin(b))
            points.append((p.x, p.y, p.z))
    tube_sep = coin.SoSeparator()
    coords = coin.SoCoordinate3()
    coords.point.setValues(0, len(points), points)
    tube_sep.addChild(coords)
    mesh = coin.SoQuadMesh()
    mesh.verticesPerRow.setValue(TUBE_SIDES + 1)
    mesh.verticesPerColumn.setValue(ARC_SEGMENTS + 1)
    tube_sep.addChild(mesh)
    parent.addChild(tube_sep)
    ball = coin.SoSeparator()
    sphere = coin.SoSphere()
    sphere.radius.setValue(ball_radius)
    ball.addChild(ball_at)
    ball.addChild(sphere)
    parent.addChild(ball)
    return sphere


def _arc_part(scale, color, span, spoke, ball_at, grow=1.0, outline=None):
    root = coin.SoSeparator()
    paint = _flat(root, color)
    root.addChild(scale)
    start, end = span
    if outline is not None:
        group, _paint = handle_hover.outline_group(outline[0])
        if group is not None:
            _arc_geometry(group, span, ball_at, ARC_TUBE_PX * grow + outline[1], ARC_BALL_PX * grow + outline[1])
            root.addChild(group)
    sphere = _arc_geometry(root, span, ball_at, ARC_TUBE_PX * grow, ARC_BALL_PX * grow)
    if spoke:
        line = coin.SoSeparator()
        unpickable = coin.SoPickStyle()
        unpickable.style = coin.SoPickStyle.UNPICKABLE
        line.addChild(unpickable)
        style = coin.SoDrawStyle()
        style.lineWidth.setValue(1.5)
        line.addChild(style)
        ends = coin.SoCoordinate3()
        inner = _arc_point((start + end) / 2.0, ARC_RADIUS_PX - ARC_BALL_PX)
        ends.point.setValues(0, 2, [(0.0, 0.0, 0.0), (inner.x, inner.y, inner.z)])
        line.addChild(ends)
        line.addChild(coin.SoLineSet())
        root.addChild(line)
    return root, paint, sphere


class _Handle(object):
    def __init__(self, owner, key, kind):
        self.owner = owner
        self.key = key
        self.kind = kind
        self.spec = None
        self.look = None
        self.plc = App.Placement()
        self.mm = 0.0
        self.switch = coin.SoSwitch()
        self.switch.whichChild = -1
        sep = coin.SoSeparator()
        self.switch.addChild(sep)
        self.place_node = coin.SoTransform()
        sep.addChild(self.place_node)
        self.scale = coin.SoScale()
        self.ball_at = coin.SoTranslation()
        self.ball_angle = 0.0
        self.hover_switch = None
        self.hovered = False
        self.looks = {}
        if kind == ARROW:
            self.dragger = coin.SoTranslate1Dragger()
            self.parts = ("translator", "translatorActive")
            field = self.dragger.translation
        else:
            self.dragger = coin.SoRotateDiscDragger()
            self.parts = ("rotator", "rotatorActive")
            field = self.dragger.rotation
        self.dragger.setPart("feedback", coin.SoSeparator())
        self.dragger.setPart("feedbackActive", coin.SoSeparator())
        sep.addChild(self.dragger)

        self.sensors = []
        for watched, react in ((self.dragger.isActive, self._active_changed), (field, self._motion)):
            sensor = coin.SoFieldSensor(react, None)
            sensor.setPriority(0)
            sensor.attach(watched)
            self.sensors.append(sensor)

    def detach_sensors(self):
        sensors, self.sensors = self.sensors, []
        for sensor in sensors:
            try:
                sensor.detach()
            except Exception as exc:
                _log("a drag sensor not detached: %s" % exc)

    def _active_changed(self, *args):
        try:
            self.owner._active_changed(self)
        except Exception as exc:
            _log("grab of %s: %s" % (self.key, exc))

    def _motion(self, *args):
        try:
            self.owner._motion(self)
        except Exception as exc:
            _log("drag of %s: %s" % (self.key, exc))

    def apply(self, spec):
        look = spec.look()
        fresh = look != self.look
        if fresh:
            self._build_looks(spec)
            self.look = look
        self.spec = spec
        if self.kind == ARC and (fresh or not spec.span[0] <= self.ball_angle <= spec.span[1]):
            self.set_ball(0.5 * (spec.span[0] + spec.span[1]))
        self.plc = spec.placement()
        self.place_node.translation.setValue(self.plc.Base.x, self.plc.Base.y, self.plc.Base.z)
        self.place_node.rotation.setValue(_sb_rotation(self.plc.Rotation))
        if self.kind == ARROW:
            self.dragger.translation.setValue(0.0, 0.0, 0.0)
        else:
            self.dragger.rotation.setValue(coin.SbVec3f(0, 0, 1), math.radians(spec.turn))
        self.switch.whichChild = 0

    def _build_looks(self, spec):
        def build(color, grow, outline):
            if self.kind == ARROW:
                return _arrow_part(self.scale, color, grow, outline)
            return _arc_part(self.scale, color, spec.span, spec.spoke, self.ball_at, grow, outline)

        plain = build(spec.color, 1.0, None)
        hover = build(handle_hover.hover_colour(spec.color), handle_hover.HOVER_GROW,
                      (handle_hover.hover_outline(), handle_hover.HOVER_OUTLINE_PX))
        active = build(handle_hover.active_colour(spec.color), handle_hover.HOVER_GROW,
                       (handle_hover.active_outline(), handle_hover.ACTIVE_OUTLINE_PX))
        switch = coin.SoSwitch()
        switch.addChild(plain[0])
        switch.addChild(hover[0])
        switch.whichChild = 1 if self.hovered else 0
        holder = coin.SoSeparator()
        holder.addChild(switch)
        self.dragger.setPart(self.parts[0], holder)
        self.dragger.setPart(self.parts[1], active[0])
        self.hover_switch = switch
        self.looks = {"plain": plain[1:], "hover": hover[1:], "active": active[1:]}

    def set_hover(self, on):
        self.hovered = bool(on)
        if self.hover_switch is not None:
            want = 1 if self.hovered else 0
            if self.hover_switch.whichChild.getValue() != want:
                self.hover_switch.whichChild = want

    def shown_look(self):
        if not self.looks:
            return None
        if bool(self.dragger.isActive.getValue()):
            state = "active"
        else:
            lit = self.hover_switch is not None and self.hover_switch.whichChild.getValue() == 1
            state = "hover" if lit else "plain"
        paint, head = self.looks[state]
        size = head.bottomRadius.getValue() if self.kind == ARROW else head.radius.getValue()
        return state, handle_hover.rgb_of(paint), float(size)

    def reach_px(self):
        if self.kind == ARROW:
            length = ARROW_GAP_PX + ARROW_SHAFT_PX + ARROW_HEAD_PX * handle_hover.HOVER_GROW
            return length + ARROW_HEAD_RADIUS_PX * handle_hover.HOVER_GROW
        return ARC_RADIUS_PX + ARC_BALL_PX * handle_hover.HOVER_GROW

    def set_ball(self, angle_deg):
        self.ball_angle = float(angle_deg)
        p = _arc_point(self.ball_angle)
        self.ball_at.translation.setValue(p.x, p.y, p.z)

    def hide(self):
        self.spec = None
        self.set_hover(False)
        self.switch.whichChild = -1

    def shown(self):
        return self.spec is not None

    def resize(self, view, frame):
        point = frame.multVec(self.plc.Base)
        mm = screen_size.logical_mm(view, point)
        if mm is None:
            if self.mm > 0.0:
                return False
            mm = 0.05
            _log("no pixel size in this view, %.4f mm per pixel assumed" % mm)
        self.mm = mm
        self.scale.scaleFactor.setValue(mm, mm, mm)
        return True

    def raw(self):
        if self.kind == ARROW:
            return float(self.dragger.translation.getValue()[0])
        q = self.dragger.rotation.getValue().getValue()
        x = App.Rotation(q[0], q[1], q[2], q[3]).multVec(App.Vector(1, 0, 0))
        return math.atan2(x.y, x.x)

    def _motion_of(self, local):
        if self.kind == ARROW:
            return local + App.Vector(*self.dragger.translation.getValue().getValue())
        q = self.dragger.rotation.getValue().getValue()
        return App.Rotation(q[0], q[1], q[2], q[3]).multVec(local)

    def _world(self, local_px):
        local = self._motion_of(App.Vector(local_px) * self.mm)
        return self.owner.frame_plc.multVec(self.plc.multVec(local))

    def arc_point(self, angle_deg):
        return self._world(_arc_point(angle_deg))

    def grip_point(self):
        if self.kind == ARROW:
            return self._world(App.Vector(ARROW_GAP_PX + ARROW_SHAFT_PX + ARROW_HEAD_PX / 2.0, 0, 0))
        return self._world(_arc_point(self.ball_angle))

    def ends(self):
        if self.kind == ARROW:
            return (self._world(App.Vector(ARROW_GAP_PX, 0, 0)),
                    self._world(App.Vector(ARROW_GAP_PX + ARROW_SHAFT_PX + ARROW_HEAD_PX, 0, 0)))
        return self._world(App.Vector(0, 0, 0)), self.grip_point()

    def centre(self):
        return self.owner.frame_plc.multVec(self.plc.Base)

    def axis(self):
        rotation = self.owner.frame_plc.Rotation.multiply(self.plc.Rotation)
        return rotation.multVec(App.Vector(1, 0, 0) if self.kind == ARROW else App.Vector(0, 0, 1))


MARK_DOT_PX = 4.5
MARK_AXIS_PX = 110.0
MARK_COLOR = (1.0, 0.85, 0.15)


class _PivotMark(object):
    def __init__(self):
        self.point = None
        self.axis = None
        self.mm = 0.0
        self.switch = coin.SoSwitch()
        self.switch.whichChild = -1
        sep = coin.SoSeparator()
        self.switch.addChild(sep)
        unpickable = coin.SoPickStyle()
        unpickable.style = coin.SoPickStyle.UNPICKABLE
        sep.addChild(unpickable)
        _flat(sep, MARK_COLOR)
        self.place_node = coin.SoTransform()
        sep.addChild(self.place_node)
        self.scale = coin.SoScale()
        sep.addChild(self.scale)
        self.dot = coin.SoSphere()
        self.dot.radius.setValue(MARK_DOT_PX)
        sep.addChild(self.dot)
        self.line_switch = coin.SoSwitch()
        self.line_switch.whichChild = -1
        line = coin.SoSeparator()
        style = coin.SoDrawStyle()
        style.lineWidth.setValue(1.5)
        style.linePattern.setValue(0xF0F0)
        line.addChild(style)
        ends = coin.SoCoordinate3()
        ends.point.setValues(0, 2, [(0.0, 0.0, -MARK_AXIS_PX), (0.0, 0.0, MARK_AXIS_PX)])
        line.addChild(ends)
        line.addChild(coin.SoLineSet())
        self.line_switch.addChild(line)
        sep.addChild(self.line_switch)

    def apply(self, marker):
        if not marker:
            self.point = self.axis = None
            self.switch.whichChild = -1
            return
        point, axis = marker
        self.point = App.Vector(point)
        self.axis = _unit(axis) if axis is not None else None
        rotation = App.Rotation(App.Vector(0, 0, 1), self.axis) if self.axis is not None else App.Rotation()
        self.place_node.translation.setValue(self.point.x, self.point.y, self.point.z)
        self.place_node.rotation.setValue(_sb_rotation(rotation))
        self.line_switch.whichChild = 0 if self.axis is not None else -1
        self.switch.whichChild = 0

    def shown(self):
        return self.point is not None

    def resize(self, view, frame):
        if self.point is None:
            return
        mm = screen_size.logical_mm(view, frame.multVec(self.point))
        if mm is not None:
            self.mm = mm
            self.scale.scaleFactor.setValue(mm, mm, mm)


class _MagnetMark(object):
    def __init__(self):
        self.snap = None
        self.switch = coin.SoSwitch()
        self.switch.whichChild = -1
        sep = coin.SoSeparator()
        self.switch.addChild(sep)
        unpickable = coin.SoPickStyle()
        unpickable.style = coin.SoPickStyle.UNPICKABLE
        sep.addChild(unpickable)
        _flat(sep, MARK_COLOR)
        self.coords = coin.SoCoordinate3()
        sep.addChild(self.coords)
        self.markers = coin.SoMarkerSet()
        self.markers.numPoints.setValue(1)
        sep.addChild(self.markers)
        style = coin.SoDrawStyle()
        style.lineWidth.setValue(1.0)
        style.linePattern.setValue(0xCCCC)
        sep.addChild(style)
        self.line = coin.SoLineSet()
        self.line.startIndex.setValue(1)
        self.line.numVertices.setValue(2)
        sep.addChild(self.line)

    def show(self, snapped, spec):
        if snapped is None or spec is None:
            self.snap = None
            self.switch.whichChild = -1
            return
        from hybriddesign.gui import snap
        point = App.Vector(snapped.point)
        foot = spec.origin + spec.axis * (point - spec.origin).dot(spec.axis)
        self.coords.point.setValues(0, 3, [(point.x, point.y, point.z), (point.x, point.y, point.z),
                                           (foot.x, foot.y, foot.z)])
        self.markers.markerIndex.setValue(snap._marker_index(snapped.kind))
        self.snap = snapped
        self.switch.whichChild = 0

    def shown(self):
        return self.snap is not None


class _Drag(object):
    def __init__(self, handle, spec, start, raw):
        self.handle = handle
        self.spec = spec
        self.start = start
        self.value = start
        self.last_raw = raw
        self.travel = 0.0
        self.cancelled = False
        self.magnet = None
        self.snapped = None
        self.typed = False
        self.released = False
        self.off_screen = 0


class _FieldKeys(QtCore.QObject):
    def __init__(self, field):
        super().__init__()
        self.field = field

    def eventFilter(self, watched, event):
        try:
            kind = event.type()
            if kind in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
                key = event.key()
                if key in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter, QtCore.Qt.Key_Escape):
                    event.accept()
                    if kind == QtCore.QEvent.KeyPress and not event.isAutoRepeat():
                        if key == QtCore.Qt.Key_Escape:
                            self.field.owner._field_cancel()
                        else:
                            self.field.owner._field_commit(self.field.text())
                    return True
            elif kind == QtCore.QEvent.FocusOut:
                self.field.owner._field_left()
        except Exception as exc:
            _log("value field key: %s" % exc)
        return False


class ValueField(object):
    OBJECT_NAME = "HD_DragValue"

    def __init__(self, owner):
        self.owner = owner
        self.edit = None
        self.keys = _FieldKeys(self)
        self.unit = "mm"
        self._quiet = False

    def _widget(self, view):
        try:
            parent = view.graphicsView()
        except Exception as exc:
            _log("no widget for the value field: %s" % exc)
            return None
        edit = self.edit
        try:
            if edit is not None and _cpp(edit.parentWidget()) == _cpp(parent):
                return edit
        except RuntimeError:
            edit = None
        self.close()
        edit = QtWidgets.QLineEdit(parent)
        edit.setObjectName(self.OBJECT_NAME)
        edit.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
        edit.setFixedWidth(max(84, edit.fontMetrics().horizontalAdvance("-0000.000 mm") + 14))
        edit.setToolTip("Type a value: Enter applies it, Esc puts back the value before the drag")
        edit.installEventFilter(self.keys)
        edit.textEdited.connect(self._typed)
        edit.hide()
        self.edit = edit
        return edit

    def _typed(self, *args):
        self.owner.field_typing()

    def open(self, view, value, unit):
        edit = self._widget(view)
        if edit is None:
            return
        self.unit = unit
        self.show_value(value)
        self.follow()
        edit.show()
        edit.raise_()
        edit.setFocus(QtCore.Qt.OtherFocusReason)
        edit.selectAll()

    def visible(self):
        try:
            return self.edit is not None and self.edit.isVisible()
        except RuntimeError:
            return False

    def text(self):
        try:
            return self.edit.text() if self.edit is not None else ""
        except RuntimeError:
            return ""

    def show_value(self, value):
        if self.edit is None:
            return
        try:
            self.edit.setStyleSheet("")
            self.edit.setText(format_value(value, self.unit))
            if self.edit.hasFocus():
                self.edit.selectAll()
        except RuntimeError:
            self.edit = None

    def refuse(self):
        try:
            self.edit.setStyleSheet("QLineEdit#%s { border: 1px solid #d03c32; }" % self.OBJECT_NAME)
            self.edit.selectAll()
        except (RuntimeError, AttributeError):
            pass

    def follow(self):
        edit, view = self.edit, self.owner.view
        if edit is None or view is None:
            return
        try:
            anchor = self.owner.field_anchor()
            if anchor is None:
                return
            at = screen_size.to_widget(view, anchor)
            if at is None:
                return
            viewport = view.graphicsView().viewport()
            parent = edit.parentWidget()
            corner = viewport.mapTo(parent, QtCore.QPoint(int(round(at[0] + FIELD_OFFSET_PX[0])),
                                                          int(round(at[1] + FIELD_OFFSET_PX[1]))))
            area = viewport.geometry()
            x = min(max(corner.x(), area.left()), area.right() - edit.width())
            y = min(max(corner.y(), area.top()), area.bottom() - edit.height())
            edit.move(int(x), int(y))
        except RuntimeError:
            self.edit = None
        except Exception as exc:
            _log("value field not moved: %s: %s" % (type(exc).__name__, exc))

    def hide(self, refocus=False):
        edit = self.edit
        if edit is None:
            return
        try:
            had_focus = edit.hasFocus()
            self._quiet = True
            edit.hide()
            if refocus and had_focus and self.owner.view is not None:
                self.owner.view.graphicsView().setFocus(QtCore.Qt.OtherFocusReason)
        except RuntimeError:
            self.edit = None
        except Exception as exc:
            _log("value field not hidden: %s" % exc)
        finally:
            self._quiet = False

    def close(self):
        edit, self.edit = self.edit, None
        if edit is None:
            return
        try:
            edit.removeEventFilter(self.keys)
            edit.hide()
            edit.deleteLater()
        except RuntimeError:
            pass


class _Press(object):
    def __init__(self, owner):
        self.owner = owner
        self.scene = coin.SoSeparator()
        self.before, self.after = coin.SoEventCallback(), coin.SoEventCallback()
        kind = coin.SoMouseButtonEvent.getClassTypeId()
        self.callbacks = [(node, node.addEventCallback(kind, react))
                          for node, react in ((self.before, self._begins), (self.after, self._passed))]
        self.former = None

    def _begins(self, _user, node):
        try:
            if self.owner.view is None or not coin.SoMouseButtonEvent.isButtonPressEvent(
                    node.getEvent(), coin.SoMouseButtonEvent.BUTTON1):
                return
            action = node.getAction()
            self.scene.removeAllChildren()
            self.scene.addChild(self.owner.view.getCameraNode())
            self.scene.addChild(self.owner.root)
            self.former = action.getPickRoot()
            action.setPickRoot(self.scene)
        except Exception as exc:
            _log("press: %s" % exc)

    def _passed(self, _user, node):
        if self.former is not None:
            self._back(node.getAction())

    def _back(self, action):
        former, self.former = self.former, None
        action.setPickRoot(former)
        self.scene.removeAllChildren()

    def whole_scene(self):
        if self.former is None:
            return
        try:
            self._back(self.owner.view.getViewer().getSoEventManager().getHandleEventAction())
        except Exception as exc:
            self.former = None
            _log("after the press: %s" % exc)

    def close(self):
        for node, callback in self.callbacks:
            node.removeEventCallback(coin.SoMouseButtonEvent.getClassTypeId(), callback)
        self.callbacks = []


class Manipulator(object):
    def __init__(self, name=NAME, on_change=None, tag="draggers"):
        self.name = name
        self.tag = tag
        self.on_change = on_change
        self.view = None
        self.scene = None
        self.handles = {}
        self.frame_plc = App.Placement()
        self.dragging = False
        self.drag = None
        self.pending = None
        self.last = None
        self.clear_after = False
        self.root = _node("SoSkipBoundingGroup", coin.SoGroup)
        self.root.setName(name)
        self.annotation = _node("So3DAnnotation", coin.SoAnnotation)
        self.press = _Press(self)
        self.root.addChild(self.press.before)
        self.root.addChild(self.annotation)
        self.root.addChild(self.press.after)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.SHAPE_ON_TOP
        self.annotation.addChild(pick)
        self.frame = coin.SoTransform()
        self.annotation.addChild(self.frame)
        self.mark = _PivotMark()
        self.annotation.addChild(self.mark.switch)
        self.magnet_mark = _MagnetMark()
        self.annotation.addChild(self.magnet_mark.switch)
        self.camera = screen_size.CameraWatch(self._camera_moved, tag)
        self.field = ValueField(self)
        self.hover = handle_hover.HoverWatch(self)
        self.hovered = None
        self._reach = None
        self._arrange_timer = QtCore.QTimer()
        self._arrange_timer.setSingleShot(True)
        self._arrange_timer.setInterval(BALL_SETTLE_MS)
        self._arrange_timer.timeout.connect(self.arrange)

    def place(self, view, specs, frame=None, marker=None):
        request = (view, list(specs or []), frame, marker)
        if self.dragging:
            self.pending = request
            return False
        return self._apply(request)

    def _apply(self, request):
        view, specs, frame, marker = request
        if view is None or not specs:
            self.clear()
            return False
        self.last = request
        self.frame_plc = App.Placement(frame) if frame is not None else App.Placement()
        q = self.frame_plc.Rotation.Q
        base = self.frame_plc.Base
        self.frame.translation.setValue(base.x, base.y, base.z)
        self.frame.rotation.setValue(q[0], q[1], q[2], q[3])
        keys = set()
        for spec in specs:
            self._handle(spec.key, spec.kind).apply(spec)
            keys.add(spec.key)
        for key, handle in self.handles.items():
            if key not in keys:
                handle.hide()
        self.mark.apply(marker)
        self._attach(view)
        self.camera.watch(view)
        self.resize()
        self.arrange()
        self._reach = None
        self.hover.changed()
        drag = self.drag
        if drag is not None and not self.dragging:
            if drag.handle.shown():
                self.field.follow()
            else:
                self._end_field()
        return True

    def _handle(self, key, kind):
        handle = self.handles.get(key)
        if handle is not None and handle.kind != kind:
            handle.detach_sensors()
            index = self.annotation.findChild(handle.switch)
            if index >= 0:
                self.annotation.removeChild(index)
            handle = None
        if handle is None:
            handle = _Handle(self, key, kind)
            self.annotation.addChild(handle.switch)
            self.handles[key] = handle
        return handle

    def _attach(self, view):
        scene = view.getSceneGraph()
        if self.scene is not None and self.scene is not scene:
            self._detach()
        if self.scene is None or self.scene.findChild(self.root) < 0:
            scene.addChild(self.root)
        self.view, self.scene = view, scene
        self.hover.attach(view)

    def _detach(self):
        self.press.whole_scene()
        self.hover.detach()
        self._reach = None
        self.camera.unwatch()
        if self.scene is not None:
            try:
                index = self.scene.findChild(self.root)
                if index >= 0:
                    self.scene.removeChild(index)
            except Exception as exc:
                _log("not taken out of its view: %s" % exc)
        self.view = self.scene = None

    def clear(self):
        self.pending = None
        if self.dragging:
            self.clear_after = True
            return
        self._end_field()
        for handle in self.handles.values():
            handle.hide()
        self.mark.apply(None)
        self.last = None
        self._detach()

    def close(self):
        self._arrange_timer.stop()
        self.clear()
        self.press.close()
        self.hover.detach()
        self.field.close()
        if not self.dragging:
            for handle in self.handles.values():
                handle.detach_sensors()

    def shown(self):
        return self.scene is not None and self.scene.findChild(self.root) >= 0 and any(
            h.shown() for h in self.handles.values())

    def handle(self, key):
        handle = self.handles.get(key)
        return handle if handle is not None and handle.shown() and self.shown() else None

    def shown_keys(self):
        return sorted(k for k, h in self.handles.items() if h.shown()) if self.shown() else []

    def _camera_moved(self):
        if self.view is None:
            return
        self._reach = None
        self.hover.changed()
        self.resize()
        if self.field.visible():
            self.field.follow()
        self._arrange_timer.start()

    def arrange(self):
        if self.dragging or self.view is None:
            return False
        arcs = [h for h in self.handles.values() if h.shown() and h.kind == ARC and not h.spec.spoke]
        if not arcs:
            return False
        project = screen_size.projector(self.view)
        if project is None:
            return False
        ratio = screen_size.device_ratio(self.view)

        def samples(handle, skip_ball=False):
            if handle.kind == ARROW:
                steps = [ARROW_GAP_PX + (ARROW_SHAFT_PX + ARROW_HEAD_PX) * i / 5.0 for i in range(6)]
                return [handle._world(App.Vector(t, 0, 0)) for t in steps]
            start, end = handle.spec.span
            out = [handle._world(_arc_point(start + (end - start) * i / 6.0)) for i in range(7)]
            if not skip_ball:
                out.append(handle.grip_point())
            return out

        others = {}
        for key, handle in self.handles.items():
            if handle.shown():
                others[key] = [project(p) for p in samples(handle, skip_ball=handle in arcs)]
        moved = False
        for handle in sorted(arcs, key=lambda h: h.key):
            obstacles = [xy for key, points in others.items() if key != handle.key for xy in points]
            start, end = handle.spec.span
            middle = 0.5 * (start + end)
            places = [middle] + [start + 10.0 + (end - start - 20.0) * i / 4.0 for i in range(5)]

            def clearance(angle):
                x, y = project(handle._world(_arc_point(angle)))
                if not obstacles:
                    return float("inf")
                return min(math.hypot(x - ox, y - oy) for ox, oy in obstacles) / ratio

            best = middle if clearance(middle) >= BALL_CLEAR_PX else max(places, key=clearance)
            if abs(best - handle.ball_angle) > 1e-9:
                handle.set_ball(best)
                moved = True
            others[handle.key] = others.get(handle.key, []) + [project(handle.grip_point())]
        return moved

    def resize(self):
        if self.view is None:
            return False
        done = False
        for handle in self.handles.values():
            if handle.shown():
                done = handle.resize(self.view, self.frame_plc) or done
        self.mark.resize(self.view, self.frame_plc)
        return done

    def handle_under(self, view, x, y, radius=5.0):
        if not self.shown() or view is None:
            return None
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
                picked = action.getPickedPoint()
                if picked is None:
                    return None
                path = picked.getPath()
                nodes = set(screen_size.node_key(path.getNode(i)) for i in range(path.getLength()))
                for key, handle in self.handles.items():
                    if handle.shown() and screen_size.node_key(handle.dragger) in nodes:
                        return key
                return None
            finally:
                probe.removeAllChildren()
                probe.unref()
        except Exception as exc:
            _log("pick: %s" % exc)
            return None

    def under(self, view, x, y, radius=5.0):
        return self.handle_under(view, x, y, radius) is not None

    def hover_reach(self, view):
        project = screen_size.projector(view)
        if project is None:
            return []
        ratio = screen_size.device_ratio(view)
        out = []
        for handle in self.handles.values():
            if handle.shown():
                x, y = project(handle.centre())
                out.append((x, y, (handle.reach_px() * handle_hover.REACH_SLACK + handle_hover.REACH_MARGIN_PX)
                            * ratio))
        return out

    def hover_probe(self, view, x, y):
        if self.dragging or view is None or view is not self.view or not self.shown():
            return None
        if self._reach is None:
            self._reach = self.hover_reach(view)
        if not handle_hover.reach_hit(self._reach, x, y):
            return None
        handle_hover.STATS["picks"] += 1
        return self.handle_under(view, x, y)

    def set_hover(self, key):
        self.hovered = key
        for name, handle in self.handles.items():
            handle.set_hover(name == key and handle.shown())

    def hover_tip(self, key):
        handle = self.handles.get(key)
        spec = handle.spec if handle is not None else None
        if spec is None:
            return ""
        try:
            value = format_value(spec.get(), spec.unit)
        except Exception:
            value = ""
        text = "Drag to change %s%s" % (spec.label, (": " + value) if value else "")
        if spec.snap:
            text += " (steps of %s; Shift: free)" % format_value(spec.snap, spec.unit)
        return text + "\nWhile it is held, type a number: Enter applies it, Esc puts back the value before the drag"

    def field_anchor(self):
        drag = self.drag
        if drag is None or not drag.handle.shown():
            return None
        return drag.handle.grip_point()

    def field_typing(self):
        if self.drag is not None and self.dragging:
            self.drag.typed = True

    def _active_changed(self, handle):
        active = bool(handle.dragger.isActive.getValue())
        if active and not self.dragging:
            self._started(handle)
        elif not active and self.dragging and self.drag is not None and self.drag.handle is handle:
            self._finished()

    def _started(self, handle):
        spec = handle.spec
        if spec is None:
            return
        self.dragging = True
        self.clear_after = False
        self.hover.drag_started()
        if spec.on_start is not None:
            try:
                spec.on_start()
            except Exception as exc:
                _log("%s grabbed: %s" % (spec.key, exc))
        try:
            start = float(spec.get())
        except Exception as exc:
            _log("%s: no value to start from (%s)" % (spec.key, exc))
            start = 0.0
        self.drag = _Drag(handle, spec, start, handle.raw())
        if spec.magnet is not None and handle.kind == ARROW:
            try:
                found = spec.magnet()
                if hasattr(found, "near"):
                    found.begin(self.view, self.frame_plc)
                    self.drag.magnet = found
                else:
                    self.drag.magnet = list(found or [])
            except Exception as exc:
                _log("%s: no magnet (%s)" % (spec.key, exc))
        if self.view is not None:
            self.field.open(self.view, start, spec.unit)

    def _motion(self, handle):
        drag = self.drag
        if not self.dragging or drag is None or drag.handle is not handle:
            return
        if handle.kind == ARROW and self.view is not None and not screen_size.held_point_on_screen(
                self.view, handle.grip_point()):
            drag.off_screen += 1
            return
        raw = handle.raw()
        step = raw - drag.last_raw
        if handle.kind == ARC:
            step = math.atan2(math.sin(step), math.cos(step))
        drag.last_raw = raw
        drag.travel += step
        if self.field.visible():
            self.field.follow()
        if drag.cancelled or drag.typed:
            return
        amount = drag.travel if handle.kind == ARROW else math.degrees(drag.travel)
        free = shift_held(handle.dragger)
        drag.snapped = None
        if drag.magnet and not free:
            hit = self._magnet(handle, drag)
            if hit is not None:
                drag.snapped, amount = hit
        self.magnet_mark.show(drag.snapped, handle.spec)
        value = drag.start + drag.spec.factor * amount
        if drag.spec.snap and not free:
            value = round(value / drag.spec.snap) * drag.spec.snap
        value = drag.spec.clamp(value)
        if value == drag.value:
            return
        drag.value = value
        self._write(drag.spec, value)
        self.field.show_value(value)

    def cursor(self, handle):
        at = event_cursor(handle.dragger) if self.dragging else None
        if at is not None:
            return at
        return screen_size.project(self.view, handle.grip_point()) if self.view is not None else None

    def _magnet(self, handle, drag):
        from hybriddesign.gui import snap
        at = self.cursor(handle)
        if at is None or self.view is None:
            return None
        found = drag.magnet
        if hasattr(found, "near"):
            found = found.near(self.view, at[0], at[1])
        hit = snap.nearest(self.view, at[0], at[1], found, frame=self.frame_plc)
        if hit is None:
            return None
        kind, point, axis, pixels = hit
        spec = handle.spec
        along = (App.Vector(point) - spec.origin).dot(spec.axis)
        return snap.Snap(kind, point, axis, pixels=pixels), along

    def _write(self, spec, value):
        try:
            spec.set(value)
        except Exception as exc:
            _log("%s not set to %s: %s" % (spec.key, value, exc))
            return
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception as exc:
                _log("after %s: %s" % (spec.key, exc))

    def _finished(self):
        self.dragging = False
        self.press.whole_scene()
        self.magnet_mark.show(None, None)
        drag = self.drag
        request = self.pending or self.last
        self.pending = None
        clear, self.clear_after = self.clear_after, False
        if drag is not None and drag.off_screen:
            _log("%s: %d motion(s) of the drag not taken - the dragger put the handle where no cursor is (its line "
                 "almost along the view?); the value stayed %s" % (drag.spec.key, drag.off_screen,
                                                                   format_value(drag.value, drag.spec.unit)))
        if drag is not None:
            drag.released = True
            if drag.cancelled or not self.field.visible():
                self.drag = None
            else:
                try:
                    self.field.edit.setFocus(QtCore.Qt.OtherFocusReason)
                    self.field.edit.selectAll()
                except (RuntimeError, AttributeError):
                    pass
        self.hover.drag_ended()
        ended = drag.spec.on_end if drag is not None else None

        QtCore.QTimer.singleShot(0, lambda: self._after_drag(clear, request, ended))

    def _after_drag(self, clear, request, ended=None):
        if not self.dragging:
            if clear:
                self.clear()
            elif request is not None:
                self._apply(request)
        if ended is not None:
            try:
                ended()
            except Exception as exc:
                _log("after the release: %s" % exc)

    def _field_commit(self, text):
        drag = self.drag
        if drag is None:
            self.field.hide(refocus=True)
            return
        try:
            value = drag.spec.clamp(parse_value(text, drag.spec.unit))
        except ValueError:
            self.field.refuse()
            return
        drag.typed = True
        drag.value = value
        self._write(drag.spec, value)
        self._end_field()

    def _field_cancel(self):
        drag = self.drag
        if drag is None:
            self.field.hide(refocus=True)
            return
        drag.cancelled = True
        try:
            now = float(drag.spec.get())
        except Exception:
            now = None
        if now is None or abs(now - drag.start) > 1e-12:
            self._write(drag.spec, drag.start)
        drag.value = drag.start
        self._end_field()

    def _field_left(self):
        if self.field._quiet or self.dragging:
            return
        self.drag = None
        self.field.hide()

    def _end_field(self):
        self.field.hide(refocus=True)
        if not self.dragging:
            self.drag = None
