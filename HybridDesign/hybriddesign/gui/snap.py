# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Magnetic snaps: the cursor sticks to the points a designer means, ends and midpoints of edges, centres of circles and faces, and a mark says which one it took."""
import math
import time

import FreeCAD as App
import FreeCADGui as Gui
from pivy import coin

from hybriddesign.gui import screen_size

RADIUS_PX = 11.0
TIE_PX = 1.5
FRESH_S = 3.0
CACHE_SIZE = 64

VERTEX, MIDPOINT, CENTRE, QUADRANT = "vertex", "midpoint", "centre", "quadrant"
FACE_CENTRE, AXIS, BOX_CENTRE, ORIGIN = "face centre", "axis", "box centre", "origin"

MARKERS = {
    VERTEX: ("SQUARE_FILLED", "SQUARE_FILLED_9_9"),
    MIDPOINT: ("HOURGLASS_FILLED", "DIAMOND_LINE_9_9"),
    CENTRE: ("CIRCLE_LINE", "CIRCLE_LINE_9_9"),
    QUADRANT: ("DIAMOND_FILLED", "DIAMOND_FILLED_9_9"),
    FACE_CENTRE: ("PLUS", "PLUS_9_9"),
    AXIS: ("CIRCLE_FILLED", "CIRCLE_FILLED_9_9"),
    BOX_CENTRE: ("CROSS", "CROSS_9_9"),
    ORIGIN: ("SQUARE_LINE", "SQUARE_LINE_9_9"),
}
MARKER_PX = 11
MARK_COLOR = (1.0, 0.85, 0.15)


def _log(text):
    App.Console.PrintLog("[HD] snap: %s\n" % text)


class Snap(object):
    __slots__ = ("kind", "point", "axis", "root", "sub", "pixels")

    def __init__(self, kind, point, axis=None, root=None, sub="", pixels=None):
        self.kind = kind
        self.point = App.Vector(point)
        self.axis = App.Vector(axis) if axis is not None else None
        self.root = root
        self.sub = sub
        self.pixels = pixels

    def __repr__(self):
        return "Snap(%s, %s, axis %s)" % (self.kind, tuple(round(c, 6) for c in self.point),
                                          None if self.axis is None else tuple(round(c, 6) for c in self.axis))


def _unit(vector):
    v = App.Vector(vector)
    return v.normalize() if v.Length > 1e-12 else None


def _edge_candidates(edge, out):
    curve = getattr(edge, "Curve", None)
    for v in edge.Vertexes:
        out.append((VERTEX, App.Vector(v.Point), None))
    first, last = edge.FirstParameter, edge.LastParameter
    if curve is not None and hasattr(curve, "Center") and hasattr(curve, "Axis"):
        axis = _unit(curve.Axis)
        out.append((CENTRE, App.Vector(curve.Center), axis))
        if hasattr(curve, "Radius"):
            span = last - first
            for k in range(4):
                t = k * math.pi / 2.0
                while t < first - 1e-9:
                    t += 2.0 * math.pi
                if span >= 2.0 * math.pi - 1e-9 or t <= last + 1e-9:
                    out.append((QUADRANT, App.Vector(edge.valueAt(t)), axis))
        return
    try:
        middle = App.Vector(edge.valueAt(0.5 * (first + last)))
    except Exception:
        return
    try:
        import Part
        if isinstance(curve, (Part.Line, Part.LineSegment)):
            direction = _unit(edge.valueAt(last) - edge.valueAt(first))
        else:
            direction = _unit(edge.tangentAt(0.5 * (first + last)))
    except Exception:
        direction = None
    out.append((MIDPOINT, middle, direction))


def _face_candidates(face, out):
    import Part
    surface = face.Surface
    u0, u1, v0, v1 = face.ParameterRange
    middle = App.Vector(face.CenterOfMass)
    if isinstance(surface, Part.Plane):
        out.append((FACE_CENTRE, middle, _unit(face.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1)))))
    else:
        axis = getattr(surface, "Axis", None)
        centre = getattr(surface, "Center", None)
        if centre is None:
            centre = getattr(surface, "Apex", None)
        a = _unit(axis) if axis is not None else None
        if a is not None and centre is not None:
            c = App.Vector(centre)
            out.append((AXIS, c + a * (middle - c).dot(a), a))
        else:
            out.append((FACE_CENTRE, middle, _unit(face.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1)))))
    for edge in face.Edges:
        _edge_candidates(edge, out)


def element_candidates(shape):
    out = []
    if shape is None or shape.isNull():
        return out
    kind = shape.ShapeType
    if kind == "Face":
        _face_candidates(shape, out)
    elif kind == "Edge":
        _edge_candidates(shape, out)
    elif kind == "Vertex":
        out.append((VERTEX, App.Vector(shape.Point), None))

    seen, unique = set(), []
    for k, p, a in out:
        key = (k, round(p.x, 9), round(p.y, 9), round(p.z, 9))
        if key not in seen:
            seen.add(key)
            unique.append((k, p, a))
    return unique


def _split(sub):
    from hybriddesign.gui import selection
    return selection._split(sub or "")


def _owner_shape(root, prefix):
    from hybriddesign.ops import move
    try:
        owner = root.getSubObject(prefix, retType=1) if prefix else root
        shape = root.getSubObject(prefix) if prefix else getattr(root, "Shape", None)
    except Exception:
        return None, None
    if shape is None or not hasattr(shape, "ShapeType") or shape.isNull():
        return owner, None
    from hybriddesign.ops import geometry
    placement = move._parent_global(root).multiply(shape.Placement)
    shape = geometry.bare(shape)
    shape.Placement = placement
    return owner, shape


_cache = {}


def move_parent_matrix(root):
    from hybriddesign.ops import move
    try:
        return move._parent_global(root).toMatrix().A
    except Exception:
        return ()


def candidates(root, sub):
    prefix, element = _split(sub)
    if not element:
        return []
    from hybriddesign.gui import model_revision
    from hybriddesign.ops import geometry
    try:
        owner = root.getSubObject(prefix, retType=1) if prefix else root
    except Exception:
        owner = None

    stamp = (model_revision.value(), tuple(move_parent_matrix(root)))
    key = (root.Document.Name, root.Name, sub)
    held = _cache.get(key)
    if held is not None and held[0] == stamp:
        return held[1]
    from hybriddesign.ops import move
    try:
        shape = move.element_of_pick(root, sub, owner, element)
    except Exception as exc:
        _log("no element %s under %s: %s" % (sub, root.Label, exc))
        return []
    found = element_candidates(geometry.unnamed(shape))
    _owner, whole = _owner_shape(root, prefix)
    if whole is not None:
        try:
            found.append((BOX_CENTRE, App.Vector(whole.BoundBox.Center), None))
        except Exception:
            pass
    try:
        from hybriddesign.ops import context
        body = context.body_of(owner) if owner is not None else None
        anchor = body or owner
        if anchor is not None:
            found.append((ORIGIN, App.Vector(move.global_placement(anchor).Base), None))
    except Exception:
        pass
    if len(_cache) >= CACHE_SIZE:
        _cache.clear()
    _cache[key] = (stamp, found)
    return found


def nearest(view, x, y, found, radius_px=RADIUS_PX, frame=None):
    project = screen_size.projector(view)
    if project is None:
        return None
    ratio = screen_size.device_ratio(view)
    plc = App.Placement(frame) if frame is not None else None

    try:
        look = App.Vector(view.getViewDirection())
    except Exception as exc:
        App.Console.PrintLog("[HD] snap: no view direction, ties go to the first candidate: %s\n" % exc)
        look = None
    near = []
    for kind, point, axis in found:
        world = plc.multVec(point) if plc is not None else point
        at = project(world)
        d = math.hypot(at[0] - x, at[1] - y) / ratio
        if d <= radius_px:
            near.append((d, world.dot(look) if look is not None else 0.0, kind, point, axis))
    if not near:
        return None
    closest = min(item[0] for item in near)
    tied = [item for item in near if item[0] <= closest + TIE_PX]
    d, _depth, kind, point, axis = min(tied, key=lambda item: (item[1], item[0]))
    return (kind, point, axis, d)


MAX_FACES = 1500
MAX_POINTS = 4000
_objects = {}


def shape_candidates(shape, max_faces=None):
    out = []
    if shape is None or shape.isNull():
        return out
    from hybriddesign.ops import geometry

    shape = geometry.unnamed(shape)
    try:
        many = shape.countElement("Face") > (MAX_FACES if max_faces is None else max_faces)
    except Exception:
        many = True
    if many:
        out.extend((VERTEX, App.Vector(v.Point), None) for v in shape.Vertexes[:MAX_POINTS])
    else:
        for v in shape.Vertexes:
            out.append((VERTEX, App.Vector(v.Point), None))
        for edge in shape.Edges:
            found = []
            _edge_candidates(edge, found)
            out.extend(c for c in found if c[0] != VERTEX)
        for face in shape.Faces:
            found = []
            try:
                _face_candidates(face, found)
            except Exception:
                continue
            out.append(found[0])
        out = out[:MAX_POINTS]
    try:
        out.append((BOX_CENTRE, App.Vector(shape.BoundBox.Center), None))
    except Exception:
        pass
    return out


def object_candidates(obj, max_faces=None):
    from hybriddesign.gui import model_revision
    from hybriddesign.ops import geometry
    try:
        placement = geometry.global_placement(obj)
        key = (obj.Document.Name, obj.Name)

        stamp = (model_revision.value(), tuple(placement.toMatrix().A), max_faces)
    except Exception as exc:
        _log("no candidates of %s: %s" % (getattr(obj, "Label", obj), exc))
        return []
    held = _objects.get(key)
    if held is not None and held[0] == stamp:
        return held[1]
    try:
        found = shape_candidates(geometry.global_unnamed(obj), max_faces)
    except Exception as exc:
        _log("no candidates of %s: %s" % (obj.Label, exc))
        found = []
    if len(_objects) >= 256:
        _objects.clear()
    _objects[key] = (stamp, found)
    return found


class Magnet(object):
    BUDGET_MS = 12.0
    MAX_FACES = 300
    MARGIN_PX = RADIUS_PX

    def __init__(self, objects):
        self._objects = objects
        self._iter = None
        self.done = False
        self.items = []
        self.points = {}
        self.circles = {}
        self.view = None
        self.plc = None
        self.reads = 0
        self.boxes = 0

    def __bool__(self):
        return True

    def _enumerate(self, deadline):
        if self.done:
            return
        if self._iter is None:
            self._iter = iter(self._objects())
        while time.perf_counter() < deadline:
            try:
                obj = next(self._iter)
            except StopIteration:
                self.done = True
                return
            except Exception as exc:
                _log("magnet: objects not listed (%s)" % exc)
                self.done = True
                return
            box = object_box(obj)
            self.boxes += 1
            if box is not None:
                self.items.append((obj, App.Vector(box.Center), 0.5 * box.DiagonalLength))

    def warm(self, budget_ms=10.0):
        self._enumerate(time.perf_counter() + budget_ms / 1000.0)
        return self.done

    def begin(self, view, frame=None):
        self.view = view
        self.plc = App.Placement(frame) if frame is not None else None
        self.circles = {}

    def _circle(self, index, project, right):
        hit = self.circles.get(index)
        if hit is None:
            _obj, centre, radius = self.items[index]
            world = self.plc.multVec(centre) if self.plc is not None else centre
            cx, cy = project(world)
            ex, ey = project(world + right * max(radius, 1e-6))
            hit = (cx, cy, math.hypot(ex - cx, ey - cy))
            self.circles[index] = hit
        return hit

    def near(self, view, x, y, budget_ms=None):
        deadline = time.perf_counter() + (self.BUDGET_MS if budget_ms is None else budget_ms) / 1000.0
        if view is not self.view:
            self.begin(view, None if self.plc is None else self.plc)
        self._enumerate(deadline)
        project = screen_size.projector(view)
        if project is None:
            return []
        try:
            q = view.getCameraNode().orientation.getValue().getValue()
            right = App.Rotation(q[0], q[1], q[2], q[3]).multVec(App.Vector(1, 0, 0))
        except Exception:
            right = App.Vector(1, 0, 0)
        margin = self.MARGIN_PX * screen_size.device_ratio(view)
        out = []
        for index in range(len(self.items)):
            if index not in self.circles and time.perf_counter() > deadline:
                continue
            cx, cy, r = self._circle(index, project, right)
            if math.hypot(x - cx, y - cy) > r + margin:
                continue
            obj = self.items[index][0]
            key = _key(obj)
            found = self.points.get(key)
            if found is None:
                if time.perf_counter() > deadline:
                    continue
                found = object_candidates(obj, max_faces=self.MAX_FACES)
                self.points[key] = found
                self.reads += 1
            out.extend(found)
        return out


def _key(obj):
    try:
        return (obj.Document.Name, obj.Name)
    except Exception:
        return id(obj)


def object_box(obj):
    from hybriddesign.ops import geometry
    try:
        shape = geometry.global_unnamed(obj, exact=False)
        if shape is None or shape.isNull():
            return None
        return shape.BoundBox
    except Exception:
        return None


def snap_at(view, x, y, root, sub, radius_px=RADIUS_PX):
    if root is None or not sub:
        return None
    hit = nearest(view, x, y, candidates(root, sub), radius_px)
    if hit is None:
        return None
    return Snap(hit[0], hit[1], hit[2], root, sub, hit[3])


def _marker_index(kind):
    name, fallback = MARKERS.get(kind, MARKERS[VERTEX])
    try:
        return int(Gui.getMarkerIndex(name, MARKER_PX))
    except Exception:
        return int(getattr(coin.SoMarkerSet, fallback, coin.SoMarkerSet.CIRCLE_LINE_9_9))


def _held(type_name, fallback):
    kind = coin.SoType.fromName(type_name)
    node = None if kind.isBad() else kind.createInstance()
    if node is not None:
        node.ref()
        return node
    return fallback()


class Mark(object):
    NAME = "HD_SnapMark"

    def __init__(self):
        self.view = self.scene = None
        self.root = _held("SoSkipBoundingGroup", coin.SoGroup)
        self.root.setName(self.NAME)
        annotation = _held("So3DAnnotation", coin.SoAnnotation)
        self.root.addChild(annotation)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        annotation.addChild(pick)
        light = coin.SoLightModel()
        light.model = coin.SoLightModel.BASE_COLOR
        annotation.addChild(light)
        color = coin.SoBaseColor()
        color.rgb.setValue(*MARK_COLOR)
        annotation.addChild(color)
        self.frame = coin.SoTransform()
        annotation.addChild(self.frame)
        self.coords = coin.SoCoordinate3()
        annotation.addChild(self.coords)
        self.markers = coin.SoMarkerSet()
        annotation.addChild(self.markers)
        self.snap = None

    def show(self, view, snap, frame=None):
        if view is None or snap is None:
            self.hide()
            return
        plc = App.Placement(frame) if frame is not None else App.Placement()
        q = plc.Rotation.Q
        self.frame.translation.setValue(plc.Base.x, plc.Base.y, plc.Base.z)
        self.frame.rotation.setValue(q[0], q[1], q[2], q[3])
        p = snap.point
        self.coords.point.setValues(0, 1, [(p.x, p.y, p.z)])
        self.markers.markerIndex.setValue(_marker_index(snap.kind))
        scene = view.getSceneGraph()
        if self.scene is not None and self.scene is not scene:
            self.hide()
        if scene.findChild(self.root) < 0:
            scene.addChild(self.root)
        self.view, self.scene, self.snap = view, scene, snap

    def hide(self):
        self.snap = None
        if self.scene is not None:
            try:
                index = self.scene.findChild(self.root)
                if index >= 0:
                    self.scene.removeChild(index)
            except Exception as exc:
                _log("mark not taken out: %s" % exc)
        self.view = self.scene = None

    def shown(self):
        return self.snap is not None and self.scene is not None and self.scene.findChild(self.root) >= 0


class Hover(object):
    def __init__(self, tag="snap"):
        self.tag = tag
        self.view = None
        self.callback = None
        self.mark = Mark()
        self.last = None
        self._queued = None

    def start(self, view):
        if view is None:
            self.stop()
            return
        if self.callback is not None and self.view is view:
            return
        self.stop()
        try:
            self.callback = view.addEventCallback("SoLocation2Event", self._moved)
            self.view = view
        except Exception as exc:
            _log("%s: cursor not followed (%s)" % (self.tag, exc))
            self.callback = None

    def stop(self):
        view, callback = self.view, self.callback
        self.view = self.callback = None
        if view is not None and callback is not None:
            try:
                view.removeEventCallback("SoLocation2Event", callback)
            except Exception as exc:
                _log("%s: cursor callback not removed (%s)" % (self.tag, exc))
        self.mark.hide()
        self.last = None
        self._queued = None

    def active(self):
        return self.callback is not None

    def _moved(self, info):
        try:
            x, y = info.get("Position", (0, 0))[:2]
        except Exception:
            return
        first = self._queued is None
        self._queued = (int(x), int(y))
        if first:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, self._settle)

    def _settle(self):
        at, self._queued = self._queued, None
        if at is None or self.view is None:
            return
        try:
            self.update(self.view, at[0], at[1])
        except Exception as exc:
            _log("%s: %s" % (self.tag, exc))

    def update(self, view, x, y, root=None, sub=None):
        if root is None:
            root, sub = self._preselection()
        snap = snap_at(view, x, y, root, sub) if root is not None else None
        self.last = (snap, x, y, view, time.monotonic())
        if snap is None:
            self.mark.hide()
        else:
            self.mark.show(view, snap)
        return snap

    @staticmethod
    def _preselection():
        try:
            presel = Gui.Selection.getPreselection()
        except Exception:
            return None, None
        root = getattr(presel, "Object", None)
        subs = list(getattr(presel, "SubElementNames", []) or [])
        if root is None or not subs:
            return None, None
        return root, subs[0]

    def taken(self, pick):
        if self.last is None or pick is None or pick.root is None or not pick.path:
            return None
        _snap, x, y, view, when = self.last
        if time.monotonic() - when > FRESH_S or view is None:
            return None
        try:
            return snap_at(view, x, y, pick.root, pick.path)
        except Exception as exc:
            _log("%s: the click not snapped (%s)" % (self.tag, exc))
            return None
