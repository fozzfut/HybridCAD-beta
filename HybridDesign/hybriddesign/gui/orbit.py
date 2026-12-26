# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HybridDesign's own orbit: the horizon stays level, the view never turns upside down, and the model does not wander when the cursor is over empty background."""
import math
import time

import FreeCAD as App

from hybriddesign.gui import viewhook

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "HDOrbit"
PREF_GESTURE = "OrbitGesture"
PREF_LEVEL = "OrbitLevelHorizon"

SPEED_DEG_PER_PX = 0.4
CLAMP_DEG = 88.0
PICK_BUDGET_MS = 40.0


LEVEL_TOLERANCE_DEG = 0.01
LEVEL_FRACTION = 0.35
LEVEL_MAX_STEP_DEG = 2.5


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


GESTURES = {
    "Shift+MMB": "Shift and the middle mouse button",
    "MMB": "The middle mouse button (pan then needs another gesture)",
    "Alt+LMB": "Alt and the left mouse button",
}
DEFAULT_GESTURE = "Shift+MMB"


def gesture():
    name = App.ParamGet(PREF_GROUP).GetString(PREF_GESTURE, DEFAULT_GESTURE)
    return name if name in GESTURES else DEFAULT_GESTURE


def set_gesture(name):
    if name not in GESTURES:
        raise ValueError("unknown orbit gesture %r (expected one of %s)" % (name, sorted(GESTURES)))
    App.ParamGet(PREF_GROUP).SetString(PREF_GESTURE, name)
    return gesture()


def levelling():
    return App.ParamGet(PREF_GROUP).GetBool(PREF_LEVEL, True)


def set_levelling(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF_LEVEL, bool(on))
    return levelling()


def gesture_match(name, button_middle, button_left, shift, alt):
    if name == "MMB":
        return bool(button_middle) and not shift and not alt
    if name == "Alt+LMB":
        return bool(button_left) and bool(alt)
    return bool(button_middle) and bool(shift)


def set_enabled(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF, bool(on))
    return apply_preference()


def _rotate(rotation, vector):
    from pivy import coin
    try:
        return rotation.multVec(vector)
    except TypeError:
        return rotation.multVec(vector, coin.SbVec3f())


def axes(camera):
    from pivy import coin
    rotation = camera.orientation.getValue()
    return (_rotate(rotation, coin.SbVec3f(1, 0, 0)),
            _rotate(rotation, coin.SbVec3f(0, 1, 0)),
            _rotate(rotation, coin.SbVec3f(0, 0, -1)))


def horizon_tilt_deg(camera):
    right = axes(camera)[0]
    return math.degrees(math.asin(max(-1.0, min(1.0, right[2]))))


def upside_down(camera):
    return axes(camera)[1][2] < 0


def roll_deg(camera):
    right, _up, forward = axes(camera)
    horizontal = _cross(forward, (0.0, 0.0, 1.0))
    length = math.sqrt(sum(value * value for value in horizontal))
    if length < 1e-6:
        return 0.0
    horizontal = tuple(value / length for value in horizontal)
    right = (right[0], right[1], right[2])
    forward = (forward[0], forward[1], forward[2])
    sine = sum(forward[i] * _cross(horizontal, right)[i] for i in range(3))
    cosine = sum(horizontal[i] * right[i] for i in range(3))
    return math.degrees(math.atan2(sine, cosine))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def elevation_deg(camera):
    forward = axes(camera)[2]
    return math.degrees(math.asin(max(-1.0, min(1.0, -forward[2]))))


def pitch_step(elevation_rad, dy, speed=SPEED_DEG_PER_PX, clamp_deg=CLAMP_DEG):
    clamp = math.radians(clamp_deg)
    pitch = math.radians(-dy * speed)
    wanted = elevation_rad - pitch
    if wanted > clamp:
        return elevation_rad - clamp, True
    if wanted < -clamp:
        return elevation_rad + clamp, True
    return pitch, False


def apply_drag(camera, pivot, dx, dy, speed=SPEED_DEG_PER_PX, clamp_deg=CLAMP_DEG):
    from pivy import coin
    rotation = camera.orientation.getValue()
    right, _up, forward = axes(camera)
    elevation = math.asin(max(-1.0, min(1.0, -forward[2])))
    pitch_angle, clamped = pitch_step(elevation, dy, speed, clamp_deg)
    yaw = coin.SbRotation(coin.SbVec3f(0, 0, 1), math.radians(-dx * speed))
    pitch = coin.SbRotation(right, pitch_angle)
    step = pitch * yaw
    position = camera.position.getValue().getValue()
    offset = coin.SbVec3f(position[0] - pivot[0], position[1] - pivot[1], position[2] - pivot[2])
    turned = _rotate(step, offset)
    camera.position.setValue(coin.SbVec3f(pivot[0] + turned[0], pivot[1] + turned[1], pivot[2] + turned[2]))
    camera.orientation.setValue(rotation * step)
    return {"clamped": clamped, "elevation_deg": math.degrees(elevation),
            "pitch_deg": math.degrees(pitch_angle), "yaw_deg": -dx * speed}


def level_step(roll, fraction=LEVEL_FRACTION, max_step=LEVEL_MAX_STEP_DEG,
               tolerance=LEVEL_TOLERANCE_DEG):
    if abs(roll) <= tolerance:
        return 0.0
    step = roll * fraction
    if abs(step) > max_step:
        step = max_step if step > 0 else -max_step
    if abs(step) < tolerance:
        step = roll
    return step


def apply_level(camera, pivot, angle_deg):
    from pivy import coin
    if not angle_deg:
        return 0.0
    rotation = camera.orientation.getValue()
    forward = axes(camera)[2]
    step = coin.SbRotation(forward, math.radians(-angle_deg))
    position = camera.position.getValue().getValue()
    offset = coin.SbVec3f(position[0] - pivot[0], position[1] - pivot[1], position[2] - pivot[2])
    turned = _rotate(step, offset)
    camera.position.setValue(coin.SbVec3f(pivot[0] + turned[0], pivot[1] + turned[1],
                                          pivot[2] + turned[2]))
    camera.orientation.setValue(rotation * step)
    return angle_deg


def level_camera(camera, pivot=None, tolerance=LEVEL_TOLERANCE_DEG):
    roll = roll_deg(camera)
    if abs(roll) <= tolerance:
        return 0.0
    if pivot is None:
        position = camera.position.getValue().getValue()
        forward = axes(camera)[2]
        distance = float(camera.focalDistance.getValue()) if hasattr(camera, "focalDistance") else 0.0
        pivot = tuple(position[i] + forward[i] * distance for i in range(3))
    return apply_level(camera, pivot, roll)


def level_view(view=None, tolerance=LEVEL_TOLERANCE_DEG):
    if view is None:
        view = viewhook.active_view()
    if view is None:
        return 0.0
    camera = view.getCameraNode()
    pivot = None
    diagonal, centre = viewhook.scene_metrics(view)
    if diagonal:
        pivot = centre
    return level_camera(camera, pivot, tolerance)


def project_point(camera, point, width, height):
    from pivy import coin
    from hybriddesign.gui import screen_size
    volume = screen_size.view_volume(camera, width, height)
    try:
        screen = volume.projectToScreen(coin.SbVec3f(*point))
    except TypeError:
        screen = volume.projectToScreen(coin.SbVec3f(*point), coin.SbVec3f())
    return screen[0] * width, screen[1] * height


PIVOT_FRESH_PX = 24.0
EXACT_MAX_TRIANGLES = 100000
EXACT_FRESH_S = 3.0


def pivot_plan(presel_distance_px, exact_ok, fresh_px=PIVOT_FRESH_PX):
    if presel_distance_px is not None and presel_distance_px <= fresh_px:
        return "preselection"
    if exact_ok:
        return "exact"
    return "box"


def exact_affordable(largest_root, last_pick_ms, age_s, max_triangles=EXACT_MAX_TRIANGLES,
                     budget_ms=PICK_BUDGET_MS, fresh_s=EXACT_FRESH_S, pick_distance_px=None,
                     fresh_px=PIVOT_FRESH_PX):
    if largest_root is not None and largest_root <= max_triangles:
        return True
    if (last_pick_ms is not None and age_s is not None and last_pick_ms <= budget_ms and age_s <= fresh_s
            and pick_distance_px is not None and pick_distance_px <= fresh_px):
        return True
    return False


def ray_box_hit(origin, direction, low, high):
    t0, t1 = -float("inf"), float("inf")
    for i in range(3):
        d = direction[i]
        if abs(d) < 1e-12:
            if origin[i] < low[i] or origin[i] > high[i]:
                return None
            continue
        a = (low[i] - origin[i]) / d
        b = (high[i] - origin[i]) / d
        if a > b:
            a, b = b, a
        t0 = max(t0, a)
        t1 = min(t1, b)
        if t0 > t1:
            return None
    if t1 < 0:
        return None
    return max(t0, 0.0), t1


def box_pivot(origin, direction, boxes):
    best = None
    for low, high in boxes:
        hit = ray_box_hit(origin, direction, low, high)
        if hit is None:
            continue
        if best is None or hit[0] < best[0]:
            best = (hit[0], hit[1], low, high)
    if best is None:
        return None
    t_enter, t_exit, low, high = best
    centre = [(low[i] + high[i]) / 2.0 for i in range(3)]
    t = sum((centre[i] - origin[i]) * direction[i] for i in range(3))
    t = max(t_enter, min(t_exit, t))
    return tuple(origin[i] + direction[i] * t for i in range(3))


def preselection_point():
    try:
        import FreeCADGui as Gui
        presel = Gui.Selection.getPreselection()
    except Exception:
        return None
    if not presel:
        return None
    try:
        if not getattr(presel, "ObjectName", ""):
            return None
    except Exception:
        return None
    try:
        points = getattr(presel, "PickedPoints", None)
        if points:
            point = points[0]
            return (float(point.x), float(point.y), float(point.z))
    except Exception:
        pass
    try:
        return (float(presel.x), float(presel.y), float(presel.z))
    except Exception:
        return None


def screen_distance(view, point, x, y):
    try:
        width, height = view.getSize()
        sx, sy = project_point(view.getCameraNode(), point, width, height)
        return math.hypot(sx - x, (height - sy) - y)
    except Exception:
        return None


def visible_boxes(view):
    out = []
    try:
        doc = App.ActiveDocument
        for obj in doc.Objects:
            if "Shape" not in obj.PropertiesList:
                continue
            vp = getattr(obj, "ViewObject", None)
            try:
                if vp is None or not vp.isVisible():
                    continue
            except Exception:
                continue
            try:
                box = obj.Shape.BoundBox
            except Exception:
                continue
            if not box.isValid():
                continue
            out.append(((box.XMin, box.YMin, box.ZMin), (box.XMax, box.YMax, box.ZMax)))
    except Exception:
        pass
    return out


def cursor_ray(view, x, y):
    from hybriddesign.gui import region_hover
    _width, height = view.getSize()
    origin, direction = region_hover.view_ray(view, int(x), int(height - 1 - y))
    return (origin.x, origin.y, origin.z), (direction.x, direction.y, direction.z)


def exact_pick(view, x, y):
    try:
        _width, height = view.getSize()
        start = time.perf_counter()
        info = view.getObjectInfo((int(x), int(height - y)))
        cost = (time.perf_counter() - start) * 1000.0
    except Exception:
        return None, 0.0
    if info:
        try:
            return (float(info["x"]), float(info["y"]), float(info["z"])), cost
        except Exception:
            pass
    return None, cost


def scene_size(view):
    largest = None
    try:
        from hybriddesign.gui import render_cache
        _total, largest = render_cache.document_triangles(getattr(App.ActiveDocument, "Name", None))
        if not largest:
            largest = None
    except Exception:
        largest = None
    try:
        from hybriddesign.gui import hover_gate
        last_ms, age, point = hover_gate.last_pick(view)
    except Exception:
        last_ms, age, point = None, None, None
    return largest, last_ms, age, point


def pivot_for(view, x, y, presel=preselection_point, size=scene_size, pick=exact_pick, boxes=visible_boxes):
    start = time.perf_counter()
    try:
        point = presel()
    except Exception:
        point = None
    distance = screen_distance(view, point, x, y) if point is not None else None
    try:
        known = tuple(size(view))
        largest, last_ms, age = known[:3]
        pick_point = known[3] if len(known) > 3 else None
    except Exception:
        largest, last_ms, age, pick_point = None, None, None, None
    pick_distance = None
    if pick_point is not None:
        try:
            pick_distance = math.hypot(float(pick_point[0]) - x, float(pick_point[1]) - y)
        except Exception:
            pick_distance = None

    affordable = exact_affordable(largest, last_ms, age, EXACT_MAX_TRIANGLES, PICK_BUDGET_MS, EXACT_FRESH_S,
                                  pick_distance, PIVOT_FRESH_PX)
    plan = pivot_plan(distance, affordable, PIVOT_FRESH_PX)
    if plan == "preselection":
        return point, ("preselection", (time.perf_counter() - start) * 1000.0)
    if plan == "exact":
        hit, cost = pick(view, x, y)
        if hit is not None:
            return hit, ("cursor", cost)
    else:
        try:
            origin, direction = cursor_ray(view, x, y)
            hit = box_pivot(origin, direction, boxes(view))
        except Exception as exc:
            App.Console.PrintLog("[HD] orbit: no box pivot (%s)\n" % exc)
            hit = None
        if hit is not None:
            return hit, ("box", (time.perf_counter() - start) * 1000.0)
    _diagonal, centre = viewhook.scene_metrics(view)
    return centre, ("scene box", (time.perf_counter() - start) * 1000.0)


def _response(phase, start):
    try:
        from hybriddesign.gui import responsiveness
        responsiveness.record("HD_Orbit", phase, (time.perf_counter() - start) * 1000.0)
    except Exception:
        pass


class ViewOrbit(object):
    @property
    def GESTURE(self):
        return GESTURES[gesture()]

    def __init__(self, view, speed=SPEED_DEG_PER_PX, clamp_deg=CLAMP_DEG, camera=None, widget=None):
        self.view = view

        self.widget = widget if (widget is not None or view is None) else viewhook.graphics_view(view)
        self.camera = camera if camera is not None else view.getCameraNode()
        self.speed = speed
        self.clamp_deg = clamp_deg
        self.filter = None
        self.dragging = False
        self.last = None
        self.pivot = None
        self.pivot_source = ""
        self.pivot_pick_ms = 0.0
        self.moves = 0
        self.drags = 0
        self.clamped = 0
        self.cost_ms = 0.0
        self.levelled_deg = 0.0
        self.level_events = 0
        self.level_jump_deg = 0.0

    def begin(self, x, y):
        start = time.perf_counter()
        self.pivot, (self.pivot_source, self.pivot_pick_ms) = pivot_for(self.view, x, y)
        _response("orbit_pivot", start)
        self.dragging = True
        self.last = (x, y)
        self.drags += 1
        return self.pivot

    def move(self, x, y):
        if not self.dragging or self.pivot is None:
            return None
        start = time.perf_counter()
        dx, dy = x - self.last[0], y - self.last[1]
        self.last = (x, y)
        if dx == 0 and dy == 0:
            return None
        step = apply_drag(self.camera, self.pivot, dx, dy, self.speed, self.clamp_deg)
        step["levelled_deg"] = self.level(eased=True)
        self.moves += 1
        if step["clamped"]:
            self.clamped += 1
        self.cost_ms += (time.perf_counter() - start) * 1000.0
        _response("orbit_move", start)
        return step

    def level(self, eased=True):
        if not levelling() or self.pivot is None:
            return 0.0
        roll = roll_deg(self.camera)
        angle = level_step(roll) if eased else (0.0 if abs(roll) <= LEVEL_TOLERANCE_DEG else roll)
        if not angle:
            return 0.0
        apply_level(self.camera, self.pivot, angle)
        self.levelled_deg += abs(angle)
        self.level_events += 1
        self.level_jump_deg = max(self.level_jump_deg, abs(angle))
        return angle

    def end(self):
        self.level(eased=False)
        self.dragging = False
        self.last = None
        return True

    def attach(self):
        if self.filter is None:
            self.filter = _orbit_filter(self)

            self.widget.installEventFilter(self.filter)
            viewhook.forget_on_destroy(self, self.widget)
        return self

    def detach(self):
        self.dragging = False
        if self.filter is not None:
            try:
                self.widget.removeEventFilter(self.filter)
            except Exception:
                pass
            self.filter = None
        return self

    def stats(self):
        return {"drags": self.drags, "move_events": self.moves, "pitch_clamped": self.clamped,
                "gesture": gesture(), "levelled_deg": round(self.levelled_deg, 3),
                "level_events": self.level_events,
                "largest_level_step_deg": round(self.level_jump_deg, 3),
                "ms_per_move": round(self.cost_ms / max(1, self.moves), 4),
                "pivot_source": self.pivot_source,
                "pivot_pick_ms": round(self.pivot_pick_ms, 3),
                "horizon_tilt_deg": round(horizon_tilt_deg(self.camera), 3),
                "roll_deg": round(roll_deg(self.camera), 3),
                "upside_down": upside_down(self.camera)}


_FILTER_TYPE = None


def _orbit_filter(owner):
    global _FILTER_TYPE
    if _FILTER_TYPE is None:
        from PySide import QtCore

        class _OrbitFilter(QtCore.QObject):
            def __init__(self, orbit):
                super(_OrbitFilter, self).__init__()
                self.orbit = orbit

            @staticmethod
            def _point(event):
                position = event.position() if hasattr(event, "position") else event.pos()
                return int(position.x()), int(position.y())

            @staticmethod
            def _is_orbit(event):
                from PySide import QtCore as _C
                modifiers = event.modifiers()
                return gesture_match(gesture(),
                                     event.button() == _C.Qt.MiddleButton,
                                     event.button() == _C.Qt.LeftButton,
                                     bool(modifiers & _C.Qt.ShiftModifier),
                                     bool(modifiers & _C.Qt.AltModifier))

            def eventFilter(self, _obj, event):
                from PySide import QtCore as _C
                try:
                    kind = event.type()
                    if kind == _C.QEvent.MouseButtonPress and self._is_orbit(event):
                        self.orbit.begin(*self._point(event))
                        event.accept()
                        return True
                    if kind == _C.QEvent.MouseMove and self.orbit.dragging:
                        self.orbit.move(*self._point(event))
                        event.accept()
                        return True
                    if kind == _C.QEvent.MouseButtonRelease and self.orbit.dragging:
                        self.orbit.end()
                        event.accept()
                        return True
                except Exception as exc:
                    self.orbit.end()
                    App.Console.PrintLog("[HD] orbit: gesture not handled (%s)\n" % exc)
                return False

        _FILTER_TYPE = _OrbitFilter
    return _FILTER_TYPE(owner)


_instances = {}
_active = False


def instances():
    return dict(_instances)


def attach_all():
    if not _active or not enabled():
        return 0

    return viewhook.attach_views(
        _instances, lambda doc_name, view, widget: ViewOrbit(view, widget=widget), "orbit")


def detach_all():
    removed = 0
    for identity in list(_instances):
        try:
            _instances.pop(identity).detach()
            removed += 1
        except Exception:
            pass
    _instances.clear()
    return removed


def apply_preference():
    on = enabled()
    if _active:
        attach_all() if on else detach_all()
    return on


class _PrefObserver(object):
    def onChange(self, _group, name):
        if name == PREF:
            viewhook._later(apply_preference)


_pref_observer = None


def start():
    global _active, _pref_observer
    _active = True
    viewhook.register("orbit", attach_all)
    if _pref_observer is None:
        group = App.ParamGet(PREF_GROUP)
        observer = _PrefObserver()
        try:
            group.Attach(observer)
            _pref_observer = (group, observer)
        except Exception:
            _pref_observer = None
    return attach_all()


def stop():
    global _active, _pref_observer
    _active = False
    removed = detach_all()
    viewhook.unregister("orbit")
    if _pref_observer is not None:
        group, observer = _pref_observer
        try:
            group.Detach(observer)
        except Exception:
            pass
        _pref_observer = None
    return removed


def active():
    return _active
