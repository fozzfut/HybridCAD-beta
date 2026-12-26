# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The closed region under the cursor, highlighted - so it is obvious what Extrude would take."""
from hybriddesign.gui.provider_object import provider_object
import time

import FreeCAD as App
from hybriddesign import kernel_gate, main_thread

from hybriddesign.gui import viewhook
from hybriddesign.ops import regions

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "RegionHighlight"

NODE_NAME = "HDRegionHighlight"
SKETCH_TYPE = "Sketcher::SketchObject"

THROTTLE_MS = 16.0
MOVE_PX = 2
INLINE_MS = 12.0
SLICE_MS = 20.0
DEVIATION = 0.2
OUTLINE_WIDTH = 3.0


ROLES = {
    "light": {
        "hover":  {"fill": (1.00, 0.60, 0.10), "line": (0.80, 0.36, 0.00), "transparency": 0.42},
        "picked": {"fill": (0.13, 0.47, 0.88), "line": (0.06, 0.29, 0.62), "transparency": 0.52},
    },
    "dark": {
        "hover":  {"fill": (1.00, 0.72, 0.26), "line": (1.00, 0.87, 0.52), "transparency": 0.40},
        "picked": {"fill": (0.36, 0.67, 1.00), "line": (0.68, 0.85, 1.00), "transparency": 0.50},
    },
}


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


def set_enabled(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF, bool(on))
    if not bool(on):
        stop_session()
    else:
        _apply()
    return bool(on)


def view_ray(view, x, y):
    point = App.Vector(view.getPoint(x, y))
    try:
        perspective = view.getCameraType() == "Perspective"
    except Exception:
        perspective = False
    if perspective:
        position = view.getCameraNode().position.getValue().getValue()
        eye = App.Vector(position[0], position[1], position[2])
        direction = point - eye
        if direction.Length <= 1e-12:
            return eye, App.Vector(view.getViewDirection()).normalize()
        return eye, direction.normalize()
    return point, App.Vector(view.getViewDirection()).normalize()


def coin_position(widget, x, y):
    return int(x), int(widget.height() - 1 - y)


def shown_frame(sketch, view_doc):
    try:
        if view_doc is None or sketch.Document is view_doc:
            return None
        from hybriddesign.gui import linked
        return linked.doc_frame(sketch.Document, view_doc)
    except Exception:
        return None


def view_document():
    try:
        import FreeCADGui as Gui
        gdoc = Gui.ActiveDocument
        return gdoc.Document if gdoc is not None else None
    except Exception:
        return None


class _Pending(object):
    def __repr__(self):
        return "PENDING"

    def __bool__(self):
        return False


PENDING = _Pending()


SAME_PLANE = 1e-4


def region_under(sketches, origin, direction, frame_of=None, deadline=None):
    from hybriddesign.ops import geometry
    best = None
    waiting = None
    same = SAME_PLANE / (direction.Length or 1.0)
    for sketch in sketches:
        try:
            frame = frame_of(sketch) if frame_of is not None else None
            if frame is not None:
                back = frame.inverse()
                origin_here, direction_here = back.multVec(origin), back.Rotation.multVec(direction)
            else:
                origin_here, direction_here = origin, direction
            plc = geometry.global_placement(sketch)
            normal = plc.Rotation.multVec(App.Vector(0, 0, 1))
            denom = direction_here.dot(normal)
            if abs(denom) < 1e-9:
                continue
            t = (plc.Base - origin_here).dot(normal) / denom
            local = regions.to_local(sketch, origin_here + direction_here * t)
            if deadline is None:
                region = regions.region_at(sketch, local, references=True)
            else:
                found = regions.regions(sketch, True, deadline)
                if found is None:
                    if waiting is None or t < waiting:
                        waiting = t
                    continue
                region = regions.region_at(sketch, local, found)
        except Exception:
            continue
        if region is not None and (best is None or t < best[0] - same
                                   or t < best[0] + same and region.area < best[2].area):
            best = (t, sketch, region)
    if waiting is not None and (best is None or waiting <= best[0] + same):
        return PENDING
    return None if best is None else (best[1], best[2])


def visible_sketches(doc, first=()):
    out = [s for s in first if getattr(s, "TypeId", "") == SKETCH_TYPE]
    names = set(s.Name for s in out)
    for obj in doc.Objects:
        if obj.TypeId != SKETCH_TYPE or obj.Name in names:
            continue
        try:
            vobj = obj.ViewObject
            shown = vobj.isVisible() if hasattr(vobj, "isVisible") else vobj.Visibility
        except Exception:
            shown = False
        if shown:
            out.append(obj)
            names.add(obj.Name)
    return out


def _dark_background():
    try:
        from hybriddesign.gui import grid, theme
        background = grid.background_colour()
        return theme.contrast("#FFFFFF", background) > theme.contrast("#000000", background)
    except Exception:
        return False


def roles():
    return ROLES["dark" if _dark_background() else "light"]


def _world_face(sketch, region, frame=None):
    from hybriddesign.ops import geometry
    face = region.face.copy()
    plc = geometry.global_placement(sketch)
    face.Placement = frame.multiply(plc) if frame is not None else plc
    return face


def deviation_for(face):
    try:
        diagonal = face.BoundBox.DiagonalLength
    except Exception:
        return DEVIATION
    return max(0.01, min(DEVIATION, diagonal / 400.0))


def _role_node(face, role, deviation=None):
    from pivy import coin
    separator = coin.SoSeparator()
    hints = coin.SoShapeHints()
    hints.vertexOrdering = coin.SoShapeHints.UNKNOWN_ORDERING
    hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
    separator.addChild(hints)
    fill = coin.SoSeparator()
    material = coin.SoMaterial()
    material.diffuseColor.setValue(*role["fill"])
    material.emissiveColor.setValue(role["fill"][0] * 0.45, role["fill"][1] * 0.45, role["fill"][2] * 0.45)
    material.transparency.setValue(role["transparency"])
    fill.addChild(material)
    points, facets = face.tessellate(deviation_for(face) if deviation is None else deviation)
    if points and facets:
        coordinates = coin.SoCoordinate3()
        coordinates.point.setValues(0, len(points), [tuple(p) for p in points])
        fill.addChild(coordinates)
        faces = coin.SoIndexedFaceSet()
        indices = []
        for facet in facets:
            indices.extend(int(v) for v in facet)
            indices.append(-1)
        faces.coordIndex.setValues(0, len(indices), indices)
        fill.addChild(faces)
        separator.addChild(fill)
    outline = _outline_node(face, role)
    if outline is not None:
        separator.addChild(outline)
    return separator


def _outline_node(face, role):
    from pivy import coin
    deviation = deviation_for(face)
    polylines = []
    for wire in face.Wires:
        for edge in wire.Edges:
            try:
                poly = (edge.discretize(Deflection=deviation) if edge.Length > deviation
                        else [v.Point for v in edge.Vertexes])
            except Exception:
                poly = [v.Point for v in edge.Vertexes]
            if len(poly) >= 2:
                polylines.append(poly)
    if not polylines:
        return None
    separator = coin.SoSeparator()
    material = coin.SoMaterial()
    material.diffuseColor.setValue(*role["line"])
    material.emissiveColor.setValue(*role["line"])
    separator.addChild(material)
    style = coin.SoDrawStyle()
    style.lineWidth = OUTLINE_WIDTH
    separator.addChild(style)
    points, counts = [], []
    for poly in polylines:
        counts.append(len(poly))
        points.extend(tuple(p) for p in poly)
    coordinates = coin.SoCoordinate3()
    coordinates.point.setValues(0, len(points), points)
    separator.addChild(coordinates)
    lines = coin.SoLineSet()
    lines.numVertices.setValues(0, len(counts), counts)
    separator.addChild(lines)
    return separator


def _angular_deflection(deviation):
    return min(0.1, deviation * 5 + 0.005)


class _Mesher(object):
    def __init__(self, face, deviation):
        import threading
        import MeshPart
        self.face = face
        self.deviation = deviation
        self.error = None
        self.thread = threading.Thread(target=self._run, name="HD region mesh", daemon=True)
        self.thread.start()

    def _run(self):
        try:
            import MeshPart
            MeshPart.meshFromShape(Shape=self.face, LinearDeflection=self.deviation,
                                   AngularDeflection=_angular_deflection(self.deviation), Relative=False)
        except Exception as exc:
            self.error = exc

    def wait(self, ms):
        self.thread.join(max(0.0, ms) / 1000.0)
        return not self.thread.is_alive()


MESH_INLINE_MS = 10.0
MESH_POLL_MS = 10


class Overlay(object):
    def __init__(self, view):
        from pivy import coin
        self.view = view
        self.scene = None
        kind = coin.SoType.fromName("SoAnnotation")
        self.node = coin.SoAnnotation() if not kind.isBad() else coin.SoSeparator()
        self.node.setName(NODE_NAME)
        self.node.renderCaching = coin.SoSeparator.ON
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        self.node.addChild(pick)
        self.picked_group = coin.SoSeparator()
        self.hover_group = coin.SoSeparator()
        self.node.addChild(self.picked_group)
        self.node.addChild(self.hover_group)
        self._cache = {}
        self._shown = {"hover": None, "picked": ()}
        self.frame_of = None
        self._meshing = {}
        self._wanted = {"hover": None, "picked": None}
        self._poll = None

    def attach(self):
        if self.scene is not None:
            return True
        try:
            scene = self.view.getSceneGraph()
        except Exception as exc:
            App.Console.PrintLog("[HD] region highlight: no scene graph (%s)\n" % exc)
            return False
        for stray in _named_children(scene, NODE_NAME):
            scene.removeChild(stray)
        scene.addChild(self.node)
        self.scene = scene
        return True

    def detach(self):
        scene, self.scene = self.scene, None
        if scene is not None:
            try:
                scene.removeChild(self.node)
            except Exception:
                pass
        return True

    def attached(self):
        try:
            return self.scene is not None and self.scene.findChild(self.node) >= 0
        except Exception:
            return False

    def _subtree(self, sketch, region, role_name, palette, wait_ms=None):
        key = (sketch.Document.Name, sketch.Name, tuple(region.signature), role_name)
        node = self._cache.get(key)
        if node is not None:
            return node
        job = self._meshing.get(key)
        if job is None:
            frame = self.frame_of(sketch) if self.frame_of is not None else None
            face = _world_face(sketch, region, frame)
            if wait_ms is None:
                return self._keep(key, _role_node(face, palette[role_name]))
            try:
                job = _Mesher(face, deviation_for(face))
            except Exception as exc:
                App.Console.PrintLog("[HD] region highlight: face not meshed ahead (%s)\n" % exc)
                return self._keep(key, _role_node(face, palette[role_name]))
            self._meshing[key] = job
        if wait_ms is not None and not job.wait(wait_ms):
            self._arm_poll()
            return None
        job.wait(60000.0)
        self._meshing.pop(key, None)
        return self._keep(key, _role_node(job.face, palette[role_name], job.deviation))

    def _keep(self, key, node):
        if len(self._cache) > 64:
            self._cache.clear()
        self._cache[key] = node
        return node

    def _arm_poll(self):
        if self._poll is None:
            from PySide import QtCore
            self._poll = QtCore.QTimer()
            self._poll.setSingleShot(True)
            self._poll.timeout.connect(self._check_meshes)
        if not self._poll.isActive():
            self._poll.start(MESH_POLL_MS)

    def _check_meshes(self):
        if self.scene is None:
            return
        hover, picked = self._wanted["hover"], self._wanted["picked"]
        if hover is not None:
            self.show_hover(*hover)
        if picked is not None:
            self.show_picked(picked)
        if self._wanted["hover"] is not None or self._wanted["picked"] is not None:
            self._arm_poll()

    def pending(self):
        return self._wanted["hover"] is not None or self._wanted["picked"] is not None

    def show_hover(self, sketch, region):
        key = None if region is None else (sketch.Name, tuple(region.signature))
        if key == self._shown["hover"]:
            self._wanted["hover"] = None
            return False
        node = None
        if region is not None:
            node = self._subtree(sketch, region, "hover", roles(), wait_ms=MESH_INLINE_MS)
        self.hover_group.removeAllChildren()
        if region is not None and node is None:
            self._wanted["hover"] = (sketch, region)
            self._shown["hover"] = None
            return True
        self._wanted["hover"] = None
        if node is not None:
            self.hover_group.addChild(node)
        self._shown["hover"] = key
        return True

    def show_picked(self, pairs):
        pairs = list(pairs)
        key = tuple((s.Name, tuple(r.signature)) for s, r in pairs)
        if key == self._shown["picked"]:
            self._wanted["picked"] = None
            return False
        palette = roles()
        nodes = [self._subtree(sketch, region, "picked", palette, wait_ms=MESH_INLINE_MS) for sketch, region in pairs]
        self.picked_group.removeAllChildren()
        if any(node is None for node in nodes):
            self._wanted["picked"] = pairs
            self._shown["picked"] = None
            return True
        for node in nodes:
            self.picked_group.addChild(node)
        self._wanted["picked"] = None
        self._shown["picked"] = key
        return True

    def clear(self):
        self.hover_group.removeAllChildren()
        self.picked_group.removeAllChildren()
        self._shown = {"hover": None, "picked": ()}
        self._wanted = {"hover": None, "picked": None}
        return True

    def forget(self):
        self._cache = {}
        self._meshing = {}
        self._wanted = {"hover": None, "picked": None}
        return True

    def finish(self):
        for job in list(self._meshing.values()):
            job.wait(5000.0)
        self._meshing = {}
        self._wanted = {"hover": None, "picked": None}
        if self._poll is not None:
            try:
                self._poll.stop()
            except Exception:
                pass

    def counts(self):
        return {"hover": self.hover_group.getNumChildren(),
                "picked": self.picked_group.getNumChildren()}


def _named_children(root, name):
    return [root.getChild(i) for i in range(root.getNumChildren())
            if root.getChild(i).getName().getString() == name]


def overlay_nodes(view):
    try:
        return _named_children(view.getSceneGraph(), NODE_NAME)
    except Exception:
        return []


class Session(object):
    def __init__(self, name, view, sketches, picks=None):
        self.name = name
        self.view = view
        self.sketches = sketches
        self.picks = picks if picks is not None else (lambda: [])
        self.widget = None
        self.filter = None
        self.overlay = None
        self.timer = None
        self.hover = None
        self.last_point = None
        self.last_run = 0.0
        self.events = 0
        self.resolutions = 0
        self.cost_ms = 0.0
        self.worst_ms = 0.0
        self.view_doc = view_document()
        self._frames = {}
        self._picks_owed = False
        self._owed = None
        self._prepare_owed = False

    def frame_of(self, sketch):
        key = sketch.Document.Name
        if key not in self._frames:
            self._frames[key] = shown_frame(sketch, self.view_doc)
        return self._frames[key]

    def attach(self):
        from PySide import QtCore
        if self.filter is not None:
            return True
        if self.view is None:
            return False
        self.overlay = Overlay(self.view)
        self.overlay.frame_of = self.frame_of
        if not self.overlay.attach():
            self.overlay = None
            return False
        self.widget = viewhook.graphics_view(self.view)
        self.filter = _hover_filter(self)

        self.widget.installEventFilter(self.filter)
        viewhook.forget_on_destroy(self, self.widget)
        self.timer = QtCore.QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._resolve_pending)
        self.refresh_picks()

        QtCore.QTimer.singleShot(0, self._prefetch_frames)
        return True

    def _prefetch_frames(self):
        if self.widget is None:
            return
        try:
            for sketch in self.sketches():
                self.frame_of(sketch)
        except Exception as exc:
            App.Console.PrintLog("[HD] region hover frames not read ahead: %s\n" % exc)
        self.prepare()

    def detach(self):
        if self.timer is not None:
            try:
                self.timer.stop()
            except Exception:
                pass
            self.timer = None
        if self.filter is not None and self.widget is not None:
            try:
                self.widget.removeEventFilter(self.filter)
            except Exception:
                pass
        self.filter = None
        self.widget = None
        if self.overlay is not None:
            self.overlay.clear()
            self.overlay.finish()
            self.overlay.detach()
            self.overlay = None
        self.hover = None
        self.last_point = None
        self._owed = None
        if self in _owing:
            _owing.remove(self)
        return True

    def moved(self, x, y):
        self.events += 1
        if self.widget is None:
            return False
        point = (int(x), int(y))
        if self.last_point is not None and abs(point[0] - self.last_point[0]) < MOVE_PX \
                and abs(point[1] - self.last_point[1]) < MOVE_PX:
            return False
        self.last_point = point
        if kernel_gate.busy():
            kernel_gate.deferred("hover")
            self._later()
            return False
        waited = (time.perf_counter() - self.last_run) * 1000.0
        if waited < THROTTLE_MS:
            if self.timer is not None and not self.timer.isActive():
                self.timer.start(int(THROTTLE_MS - waited) + 1)
            return False
        return self.resolve(*point)

    RETRY_MS = 100

    def _later(self, ms=None):
        if self.timer is None:
            return False
        try:
            if not self.timer.isActive():
                self.timer.start(int(self.RETRY_MS if ms is None else ms))
        except RuntimeError:
            return False
        return True

    def _resolve_pending(self):
        if kernel_gate.busy():
            kernel_gate.deferred("hover")
            self._later()
            return
        if self._picks_owed:
            self._picks_owed = False
            self.refresh_picks()
        if self.last_point is not None:
            self.resolve(*self.last_point)
        if self._prepare_owed:
            self.prepare()

    def resolve(self, x, y):
        if kernel_gate.busy():
            kernel_gate.deferred("hover")
            self.last_point = (int(x), int(y))
            self._later()
            return False
        self.last_run = time.perf_counter()
        start = self.last_run
        try:
            coin_x, coin_y = coin_position(self.widget, x, y)
            origin, direction = view_ray(self.view, coin_x, coin_y)
            found = region_under(self.sketches(), origin, direction, self.frame_of,
                                 deadline=start + INLINE_MS / 1000.0)
        except Exception as exc:
            App.Console.PrintLog("[HD] region hover skipped: %s\n" % exc)
            found = None
        if found is PENDING:
            self._owed = (int(x), int(y))
            if self not in _owing:
                _owing.append(self)
            found = None
            _drive()
        else:
            self._owed = None
        changed = self.set_hover(found)
        self.resolutions += 1
        cost = (time.perf_counter() - start) * 1000.0
        self.cost_ms += cost
        self.worst_ms = max(self.worst_ms, cost)
        return changed

    def pending(self):
        return self._owed is not None or (self.overlay is not None and self.overlay.pending())

    def resolve_owed(self):
        owed, self._owed = self._owed, None
        if owed is None or self.widget is None:
            return False
        if self.last_point is not None:
            owed = self.last_point
        return self.resolve(*owed)

    def prepare(self):
        self._prepare_owed = False
        if self.widget is None:
            return False
        try:
            from PySide import QtCore, QtWidgets
            held = QtWidgets.QApplication.mouseButtons() != QtCore.Qt.NoButton
        except Exception:
            held = False
        wait = _held_ms()
        if held or wait or kernel_gate.busy():
            if not held and not wait:
                kernel_gate.deferred("hover")
            self._prepare_owed = True
            self._later(int(wait) + 1 if wait else None)
            return False
        started = False
        try:
            for sketch in self.sketches():
                if regions.regions(sketch, True, deadline=0.0) is None:
                    started = True
        except Exception as exc:
            App.Console.PrintLog("[HD] region hover: regions not prepared (%s)\n" % exc)
        if started:
            _drive()
        return started

    def set_hover(self, found):
        self.hover = found
        if self.overlay is None:
            return False
        return self.overlay.show_hover(*(found if found is not None else (None, None)))

    def clear_hover(self):
        self._owed = None
        return self.set_hover(None)

    def refresh_picks(self):
        if self.overlay is None:
            return False
        if kernel_gate.busy():
            kernel_gate.deferred("hover")
            self._picks_owed = True
            self._later()
            return False
        try:
            pairs = [(s, r) for s, r in self.picks() if r is not None]
        except Exception as exc:
            App.Console.PrintLog("[HD] picked regions not drawn: %s\n" % exc)
            pairs = []
        return self.overlay.show_picked(pairs)

    def forget(self):
        self._frames = {}
        if self.overlay is not None:
            self.overlay.forget()
            self.overlay.clear()
        self.hover = None
        self._prepare_owed = True
        if self.timer is not None:
            self._picks_owed = True
            self._later(0)
            return True
        if kernel_gate.busy():
            kernel_gate.deferred("hover")
            return True
        self.refresh_picks()
        if self.last_point is not None:
            self.resolve(*self.last_point)
        return True

    def stats(self):
        return {"name": self.name, "move_events": self.events, "resolutions": self.resolutions,
                "ms_per_resolution": round(self.cost_ms / max(1, self.resolutions), 4),
                "worst_ms": round(self.worst_ms, 4)}


_FILTER_TYPE = None


def _hover_filter(owner):
    global _FILTER_TYPE
    if _FILTER_TYPE is None:
        from PySide import QtCore

        class _HoverFilter(QtCore.QObject):
            def __init__(self, session):
                super(_HoverFilter, self).__init__()
                self.session = session

            @staticmethod
            def _point(event):
                position = event.position() if hasattr(event, "position") else event.pos()
                return int(position.x()), int(position.y())

            def eventFilter(self, _obj, event):
                from PySide import QtCore as _C
                try:
                    kind = event.type()
                    if kind == _C.QEvent.MouseMove:
                        if event.buttons() != _C.Qt.NoButton:
                            self.session.clear_hover()
                        else:
                            self.session.moved(*self._point(event))
                    elif kind in (_C.QEvent.Leave, _C.QEvent.FocusOut):
                        self.session.clear_hover()
                except Exception as exc:
                    App.Console.PrintLog("[HD] region hover: move not handled (%s)\n" % exc)
                return False

        _FILTER_TYPE = _HoverFilter
    return _FILTER_TYPE(owner)


_driving = [False]
_owing = []
_held_until = [0.0]


def hold(ms):
    _held_until[0] = max(_held_until[0], time.perf_counter() + ms / 1000.0)


def _held_ms():
    return max(0.0, (_held_until[0] - time.perf_counter()) * 1000.0)


def _drive(delay_ms=0):
    if _driving[0]:
        return False
    try:
        from PySide import QtCore
    except Exception:
        return False
    _driving[0] = True
    QtCore.QTimer.singleShot(int(delay_ms), _drive_slice)
    return True


def _drive_slice():
    _driving[0] = False
    if regions.pending():
        wait = _held_ms()
        if wait:
            _drive(int(wait) + 1)
            return
        if kernel_gate.busy():
            kernel_gate.deferred("hover")
            _drive(Session.RETRY_MS)
            return
        left = regions.advance(time.perf_counter() + SLICE_MS / 1000.0)
        if left:
            _drive(0)
            return
    for session in list(_owing):
        try:
            _owing.remove(session)
        except ValueError:
            continue
        try:
            session.resolve_owed()
        except Exception as exc:
            App.Console.PrintLog("[HD] region hover: owed position not resolved (%s)\n" % exc)


_session = None
_owners = {}
_active = False
_observer = None
_gui_observer = None

PRIORITY = {"panel": 30, "edit": 20, "selection": 10}


def session():
    return _session


def follow(name, sketches, picks=None, view=None):
    _owners[name] = (PRIORITY.get(name, 0), sketches, picks)
    return _apply(view)


def release(name):
    _owners.pop(name, None)
    return _apply()


def refresh(name=None):
    if _session is not None and (name is None or _session.name == name):
        return _session.refresh_picks()
    return False


def _on_current_view(session, view=None):
    target = view if view is not None else viewhook.active_view()
    if target is None:
        return True
    try:
        return viewhook.key(viewhook.graphics_view(target)) == viewhook.key(session.widget)
    except Exception:
        return True


def _apply(view=None):
    global _session
    wanted = None
    if _active and enabled() and _owners:
        wanted = max(_owners.items(), key=lambda item: item[1][0])[0]

    if _session is not None and _session.name == wanted and not _on_current_view(_session, view):
        _session.detach()
        _session = None
    if _session is not None and _session.name == wanted:
        _session.sketches = _owners[wanted][1]
        wanted_picks = _owners[wanted][2]
        _session.picks = wanted_picks if wanted_picks is not None else (lambda: [])
        _session.refresh_picks()
        return _session
    if _session is not None:
        _session.detach()
        _session = None
    if wanted is None:
        return None
    target = view if view is not None else viewhook.active_view()
    if target is None:
        return None
    _priority, sketches, picks = _owners[wanted]
    candidate = Session(wanted, target, sketches, picks)
    if not candidate.attach():
        return None
    _session = candidate
    return _session


def _edit_sketch():
    try:
        import FreeCADGui as Gui
        vobj = Gui.ActiveDocument.getInEdit() if Gui.ActiveDocument is not None else None
    except Exception:
        return None
    obj = provider_object(vobj)
    return obj if getattr(obj, "TypeId", "") == SKETCH_TYPE else None


def entered_edit(obj):
    if getattr(obj, "TypeId", "") != SKETCH_TYPE:
        return False
    follow("edit", lambda o=obj: [o] if _alive(o) else [])
    return True


def left_edit(_obj=None):
    return release("edit")


def _alive(obj):
    try:
        return obj.Document is not None and obj.Document.getObject(obj.Name) is not None
    except Exception:
        return False


def selected_sketches():
    try:
        from hybriddesign.gui import selection
        out = []
        for sketch in selection.sketches():
            try:
                vobj = sketch.ViewObject
                shown = vobj.isVisible() if hasattr(vobj, "isVisible") else vobj.Visibility
            except Exception:
                shown = False
            if shown and all(sketch.Name != s.Name for s in out):
                out.append(sketch)
        return out
    except Exception:
        return []


def selection_changed():
    if not _active:
        return False
    found = selected_sketches()
    if found:
        return follow("selection", selected_sketches) is not None
    return release("selection")


_pending_selection = False


def _selection_later():
    global _pending_selection
    if _pending_selection or not _active:
        return False
    try:
        from PySide import QtCore
    except Exception:
        return selection_changed()

    def run():
        global _pending_selection
        _pending_selection = False
        try:
            selection_changed()
        except Exception as exc:
            App.Console.PrintLog("[HD] region highlight: selection not answered (%s)\n" % exc)

    _pending_selection = True
    QtCore.QTimer.singleShot(0, run)
    return True


class _GuiObserver(object):
    def slotInEdit(self, vobj):
        entered_edit(provider_object(vobj))

    def slotResetEdit(self, vobj):
        left_edit(provider_object(vobj))


class _Observer(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP}

    def copy_restored(self, doc):
        if any(getattr(o, "TypeId", "") == SKETCH_TYPE for o in doc.Objects):
            _forget_session()

    def addSelection(self, *_args):
        _selection_later()

    def removeSelection(self, *_args):
        _selection_later()

    def setSelection(self, *_args):
        _selection_later()

    def clearSelection(self, *_args):
        _selection_later()

    def setPreselection(self, *_args):
        pass

    def removePreselection(self, *_args):
        pass

    def onSelectionChanged(self, *_args):
        _selection_later()

    def slotChangedObject(self, obj, _prop):
        if getattr(obj, "TypeId", "") == SKETCH_TYPE:
            _forget_session()

    def slotRecomputedDocument(self, _doc):
        _forget_session()

    def slotUndoDocument(self, _doc):
        _forget_session()

    def slotRedoDocument(self, _doc):
        _forget_session()

    def slotDeletedDocument(self, _doc):
        stop_session()

    def slotDeletedObject(self, obj):
        if getattr(obj, "TypeId", "") == SKETCH_TYPE:
            _forget_session()


def _forget_session():
    if _session is not None:
        try:
            _session.forget()
        except Exception as exc:
            App.Console.PrintLog("[HD] region highlight not refreshed: %s\n" % exc)
    return True


def stop_session():
    global _session
    if _session is not None:
        _session.detach()
        _session = None
    return True


def start():
    global _active, _observer, _gui_observer
    _active = True
    if _observer is None:
        candidate = _Observer()
        gui_candidate = _GuiObserver()
        try:
            import FreeCADGui as Gui
            main_thread.add_app_observer(candidate)
            main_thread.add_gui_observer(gui_candidate)
            Gui.Selection.addObserver(candidate)
        except Exception as exc:
            App.Console.PrintLog("[HD] region highlight observers not installed: %s\n" % exc)
        _observer = candidate
        _gui_observer = gui_candidate
    regions.watch()
    editing = _edit_sketch()
    if editing is not None:
        entered_edit(editing)
    selection_changed()
    return True


def stop():
    global _active, _observer, _gui_observer
    _active = False
    stop_session()
    _owners.clear()
    if _observer is not None:
        try:
            import FreeCADGui as Gui
            main_thread.remove_app_observer(_observer)
            main_thread.remove_gui_observer(_gui_observer)
            Gui.Selection.removeObserver(_observer)
        except Exception:
            pass
        _observer = None
        _gui_observer = None
    removed = 0
    for _doc_name, view in viewhook.views():
        try:
            scene = view.getSceneGraph()
        except Exception:
            continue
        for node in _named_children(scene, NODE_NAME):
            scene.removeChild(node)
            removed += 1
    return removed


def active():
    return _active
