# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A constant size on screen for things HD draws into the 3D view (handles, draggers, their value fields)."""
import math

import FreeCAD as App

CAMERA_FIELDS = ("position", "orientation", "height", "heightAngle", "focalDistance")
STEP_MM = 10.0
WIDGET_LIMIT_PX = 1.0e6
REACH_VIEWPORTS = 2.0

_ratio_said = []


def node_key(node):
    try:
        return int(node.this)
    except Exception:
        return id(node)


def device_ratio(view):
    try:
        return float(view.graphicsView().devicePixelRatioF())
    except Exception as exc:
        if not _ratio_said:
            _ratio_said.append(str(exc))
            App.Console.PrintLog("[HD] screen size: no pixel ratio of the view (%s), the main window's\n" % exc)
    import FreeCADGui as Gui
    return float(Gui.getMainWindow().devicePixelRatioF())


def viewport_size(view):
    try:
        width, height = [int(v) for v in view.getSize()[:2]]
    except Exception:
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height


def view_volume(camera, width, height):
    aspect = float(width) / float(height)
    volume = camera.getViewVolume(aspect)
    if aspect < 1.0 and camera.viewportMapping.getValue() == camera.ADJUST_CAMERA:
        volume.scale(1.0 / aspect)
    return volume


def project(view, point):
    at = projector(view)
    return None if at is None else at(point)


def pixel(view, point):
    at = project(view, point)
    return None if at is None else (int(round(at[0])), int(round(at[1])))


def projector(view):
    from pivy import coin
    camera = view.getCameraNode()
    size = viewport_size(view)
    if camera is None or size is None:
        return None
    width, height = size
    volume = view_volume(camera, width, height)

    def at(point):
        p = App.Vector(point)
        try:
            screen = volume.projectToScreen(coin.SbVec3f(p.x, p.y, p.z))
        except TypeError:
            screen = volume.projectToScreen(coin.SbVec3f(p.x, p.y, p.z), coin.SbVec3f())
        return screen[0] * width, screen[1] * height
    return at


def pixel_mm(view, point):
    camera = view.getCameraNode()
    if camera is None:
        return None
    q = camera.orientation.getValue().getValue()
    right = App.Rotation(q[0], q[1], q[2], q[3]).multVec(App.Vector(1, 0, 0))
    a = project(view, App.Vector(point))
    b = project(view, App.Vector(point) + right * STEP_MM)
    if a is None or b is None:
        return None
    pixels = math.hypot(b[0] - a[0], b[1] - a[1])
    if not (pixels > 1e-9 and math.isfinite(pixels)):
        return None
    return STEP_MM / pixels


def logical_mm(view, point):
    mm = pixel_mm(view, point)
    return None if mm is None else mm * device_ratio(view)


def to_widget(view, point):
    p = project(view, point)
    size = viewport_size(view)
    if p is None or size is None:
        return None
    ratio = device_ratio(view)
    x, y = p[0] / ratio, (size[1] - p[1]) / ratio
    if not (math.isfinite(x) and math.isfinite(y)) or abs(x) > WIDGET_LIMIT_PX or abs(y) > WIDGET_LIMIT_PX:
        return None
    return x, y


def held_point_on_screen(view, point):
    size = viewport_size(view)
    if size is None:
        return True
    xy = project(view, point)
    if xy is None:
        return True
    x, y = float(xy[0]), float(xy[1])
    if not (math.isfinite(x) and math.isfinite(y)):
        return False
    reach = REACH_VIEWPORTS * float(max(size))
    return -reach <= x <= size[0] + reach and -reach <= y <= size[1] + reach


class CameraWatch(object):
    def __init__(self, callback, tag="screen size"):
        self.callback = callback
        self.tag = tag
        self.sensors = []
        self.camera = None

    def watch(self, view):
        camera = view.getCameraNode() if view is not None else None
        if camera is None:
            self.unwatch()
            return False
        key = node_key(camera)
        if self.sensors and key == self.camera:
            return True
        self.unwatch()
        from pivy import coin
        for name in CAMERA_FIELDS:
            field = camera.getField(name)
            if field is None:
                continue
            sensor = coin.SoFieldSensor(self._changed, None)
            sensor.setPriority(0)
            sensor.attach(field)
            self.sensors.append(sensor)
        self.camera = key
        return True

    def unwatch(self):
        sensors, self.sensors, self.camera = self.sensors, [], None
        for sensor in sensors:
            try:
                sensor.detach()
            except Exception as exc:
                App.Console.PrintLog("[HD] %s: a camera sensor not detached: %s\n" % (self.tag, exc))

    def _changed(self, *args):
        try:
            self.callback()
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: not resized: %s\n" % (self.tag, exc))
