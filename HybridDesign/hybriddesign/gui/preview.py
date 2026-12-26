# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Ghost preview drawn straight into the 3D view: where a command will add or remove material."""
import math

import FreeCAD as App
import FreeCADGui as Gui
from pivy import coin


COLORS = {
    "join": (0.16, 0.65, 0.35),
    "new_body": (0.24, 0.74, 0.48),
    "new_component": (0.24, 0.74, 0.48),
    "cut": (0.85, 0.28, 0.22),
    "intersect": (0.20, 0.45, 0.80),
    "neutral": (0.35, 0.55, 0.75),
    "plane": (0.93, 0.60, 0.20),
}
TRANSPARENCY = 0.65
DEVIATION = 0.3


def _view():
    try:
        gdoc = Gui.ActiveDocument
        return gdoc.ActiveView if gdoc is not None else None
    except Exception:
        return None


def _alive(view):
    if view is None:
        return False
    try:
        return view.getSceneGraph() is not None
    except Exception:
        return False


def _face_node(shape, color, mesh=None, indices=None):
    sep = coin.SoSeparator()
    hints = coin.SoShapeHints()
    hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
    hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
    sep.addChild(hints)
    mat = coin.SoMaterial()
    mat.diffuseColor.setValue(*color)
    mat.emissiveColor.setValue(color[0] * 0.35, color[1] * 0.35, color[2] * 0.35)
    mat.transparency.setValue(TRANSPARENCY)
    sep.addChild(mat)
    if mesh is None:
        from hybriddesign.ops.meshing import triangulate
        points, facets = triangulate(shape, DEVIATION)
    else:
        points, facets = mesh
    coords = coin.SoCoordinate3()

    coords.point.setValues(0, len(points), [tuple(p) for p in points] if indices is None else points)
    sep.addChild(coords)
    faces = coin.SoIndexedFaceSet()
    if indices is None:
        indices = []
        for f in facets:
            indices.extend(int(v) for v in f)
            indices.append(-1)
    faces.coordIndex.setValues(0, len(indices), indices)
    sep.addChild(faces)
    return sep


def _edges_node(shape, color, polylines=None):
    sep = coin.SoSeparator()
    mat = coin.SoMaterial()
    mat.diffuseColor.setValue(*color)
    mat.emissiveColor.setValue(*color)
    sep.addChild(mat)
    style = coin.SoDrawStyle()
    style.lineWidth = 2.0
    sep.addChild(style)
    pts, lines = [], []
    if polylines is None:
        from hybriddesign.ops.meshing import polyline
        polylines = [polyline(edge, DEVIATION) for edge in shape.Edges]
    for poly in polylines:
        if len(poly) < 2:
            continue
        lines.append(len(poly))
        pts.extend(poly)
    if not lines:
        return None
    coords = coin.SoCoordinate3()
    coords.point.setValues(0, len(pts), [tuple(p) for p in pts])
    sep.addChild(coords)
    ls = coin.SoLineSet()
    ls.numVertices.setValues(0, len(lines), lines)
    sep.addChild(ls)
    return sep


STEM_PX = 2.0
HEAD_PX = 26.0
HEAD_RADIUS_PX = 10.4
XRAY_TRANSPARENCY = 0.7
XRAY_NAME = "HD_PreviewXray"


def _device_ratio():
    try:
        return float(Gui.getMainWindow().devicePixelRatioF())
    except Exception:
        return 1.0


def _arrow_node(base, direction, length, color, head=True):
    if length <= 1e-6:
        return None, None
    sep = coin.SoSeparator()
    mat = coin.SoMaterial()
    mat.diffuseColor.setValue(*color)
    mat.emissiveColor.setValue(*color)
    sep.addChild(mat)
    tr = coin.SoTransform()
    d = App.Vector(direction).normalize()
    rot = App.Rotation(App.Vector(0, 1, 0), d)
    axis, angle = rot.Axis, rot.Angle
    tr.rotation.setValue(coin.SbVec3f(axis.x, axis.y, axis.z), angle)
    mid = App.Vector(base) + d * (length / 2.0)
    tr.translation.setValue(mid.x, mid.y, mid.z)
    sep.addChild(tr)
    shaft_sep = coin.SoSeparator()
    style = coin.SoDrawStyle()
    style.lineWidth = STEM_PX * _device_ratio()
    shaft_sep.addChild(style)
    coords = coin.SoCoordinate3()
    coords.point.setValues(0, 2, [(0.0, -length / 2.0, 0.0), (0.0, length / 2.0, 0.0)])
    shaft_sep.addChild(coords)
    line = coin.SoLineSet()
    line.numVertices.setValue(2)
    shaft_sep.addChild(line)
    sep.addChild(shaft_sep)
    if not head:
        return sep, None
    cone_sep = coin.SoSeparator()
    cone_shift = coin.SoTransform()
    cone_sep.addChild(cone_shift)
    cone = coin.SoCone()
    cone_sep.addChild(cone)
    sep.addChild(cone_sep)
    arrow_head = ArrowHead(App.Vector(base) + d * length, length, coords, cone_shift, cone)
    arrow_head.size(max(length * 0.25, 1e-3) / HEAD_PX)
    return sep, arrow_head


class ArrowHead(object):
    def __init__(self, tip, length, coords, shift, cone):
        self.tip = tip
        self.length = length
        self.coords, self.shift, self.cone = coords, shift, cone
        self.mm = None

    def size(self, mm):
        if self.mm is not None and abs(mm - self.mm) <= 1e-12 * max(mm, 1.0):
            return
        head = HEAD_PX * mm
        self.cone.height.setValue(head)
        self.cone.bottomRadius.setValue(HEAD_RADIUS_PX * mm)
        self.shift.translation.setValue(0.0, self.length / 2.0 - head / 2.0, 0.0)

        self.coords.point.set1Value(1, coin.SbVec3f(0.0, max(self.length / 2.0 - head, -self.length / 2.0), 0.0))
        self.mm = mm


INSTANCE_NAME = "HD_PreviewInstance"


def _transform_node(placement):
    node = coin.SoTransform()
    base = placement.Base
    node.translation.setValue(base.x, base.y, base.z)
    q = placement.Rotation.Q
    node.rotation.setValue(q[0], q[1], q[2], q[3])
    return node


def _shape_node(shape, color, mesh=None, edge_polylines=None, indices=None):
    from hybriddesign.ops.geometry import unnamed
    shape = unnamed(shape)
    sep = coin.SoSeparator()

    sep.renderCaching = coin.SoSeparator.ON
    sep.boundingBoxCaching = coin.SoSeparator.ON
    sep.addChild(_face_node(shape, color, mesh, indices))
    edges = _edges_node(shape, color, edge_polylines)
    if edges is not None:
        sep.addChild(edges)
    return sep


def _geometry_parts(node):
    face = node.getChild(0)
    faces = tuple(face.getChild(i) for i in (0, 2, 3))
    edges = None
    if node.getNumChildren() > 1:
        edge = node.getChild(1)
        edges = tuple(edge.getChild(i) for i in (1, 2, 3))
    return faces, edges


class _Drawn(object):
    def __init__(self, parts):
        self.parts = parts

    def node(self, color):
        root = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        material = coin.SoMaterial()
        material.diffuseColor.setValue(*color)
        material.emissiveColor.setValue(*(v * 0.35 for v in color))
        material.transparency.setValue(TRANSPARENCY)
        binding = coin.SoMaterialBinding()
        binding.value = coin.SoMaterialBinding.OVERALL
        for node in (pick, material, binding):
            node.setOverride(True)
            root.addChild(node)
        for above, drawn in self.parts:
            part = coin.SoSeparator()
            part.addChild(_transform_node(above))
            part.addChild(drawn)
            root.addChild(part)
        return root


def _painted_node(geometry, color):
    if isinstance(geometry, _Drawn):
        return geometry.node(color)
    root = coin.SoSeparator()
    root.renderCaching = coin.SoSeparator.ON
    root.boundingBoxCaching = coin.SoSeparator.ON
    faces, edges = geometry
    face = coin.SoSeparator()
    face.addChild(faces[0])
    material = coin.SoMaterial()
    material.diffuseColor.setValue(*color)
    material.emissiveColor.setValue(*(v * 0.35 for v in color))
    material.transparency.setValue(TRANSPARENCY)
    face.addChild(material)
    face.addChild(faces[1])
    face.addChild(faces[2])
    root.addChild(face)
    if edges is not None:
        edge = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor.setValue(*color)
        material.emissiveColor.setValue(*color)
        edge.addChild(material)
        for child in edges:
            edge.addChild(child)
        root.addChild(edge)
    return root


def _xray_node(geometry, color):
    faces, edges = _geometry_parts(geometry)
    node = coin.SoAnnotation()
    node.setName(XRAY_NAME)
    face = coin.SoSeparator()
    face.addChild(faces[0])
    material = coin.SoMaterial()
    material.diffuseColor.setValue(*color)
    material.emissiveColor.setValue(*(v * 0.5 for v in color))
    material.transparency.setValue(XRAY_TRANSPARENCY)
    face.addChild(material)
    face.addChild(faces[1])
    face.addChild(faces[2])
    node.addChild(face)
    if edges is not None:
        edge = coin.SoSeparator()
        material = coin.SoMaterial()
        material.diffuseColor.setValue(*color)
        material.emissiveColor.setValue(*color)
        edge.addChild(material)
        for child in edges:
            edge.addChild(child)
        node.addChild(edge)
    return node


def instance_nodes(root):
    if root is None:
        return []
    out = []
    for i in range(root.getNumChildren()):
        child = root.getChild(i)
        if child.getName().getString() == INSTANCE_NAME:
            out.append(child)
    return out


def instance_placement(node):
    tr = node.getChild(0)
    t = tr.translation.getValue().getValue()
    q = tr.rotation.getValue().getValue()
    return App.Placement(App.Vector(t[0], t[1], t[2]), App.Rotation(q[0], q[1], q[2], q[3]))


def _response_drawn():
    try:
        from hybriddesign.gui import responsiveness
        responsiveness.ghost_changed()
    except Exception:
        pass


def stretch_rows(point, forward, old, new):
    a0, b0 = float(old[0]), float(old[1])
    a1, b1 = float(new[0]), float(new[1])
    if b0 - a0 <= 1e-9:
        return None
    f = App.Vector(forward)
    f.normalize()
    k = (b1 - a1) / (b0 - a0)
    along = f.dot(App.Vector(point))
    shift = a1 - k * a0 - (k - 1.0) * along
    v = (f.x, f.y, f.z)
    rows = []
    for i in range(3):
        rows += [(1.0 if i == j else 0.0) + (k - 1.0) * v[i] * v[j] for j in range(3)] + [0.0]
    rows += [shift * v[0], shift * v[1], shift * v[2], 1.0]
    return rows


class Ghost:
    def __init__(self):
        self.root = None
        self.sg = None

        self.home = None
        self.frame_for = None
        self._last_view = None
        self.on_clear = None
        self._revision = 0
        self._meshes = {}
        self._geometry = {}
        self._seeded = []
        self._layout = None
        self._framed = False
        self._follow = None
        self._frame = None
        self._head = None
        self._watch = None

    def clear(self, forget=False):
        self._revision += 1
        if self.on_clear is not None:
            try:
                self.on_clear()
            except Exception:
                pass
        if self.root is not None and self.sg is not None:
            try:
                index = self.sg.findChild(self.root)
                if index >= 0:
                    self.sg.removeChild(index)
            except Exception:
                pass
        self.root = None
        self.sg = None
        self._layout = None
        self._drop_head()
        if forget:
            self._meshes = {}
            self._geometry = {}
            self._seeded = []
        _response_drawn()

    def set_hidden(self, hidden):
        root, scene = self.root, self.sg
        if root is None or scene is None:
            return False
        try:
            index = scene.findChild(root)
            if hidden and index >= 0:
                scene.removeChild(index)
            elif not hidden and index < 0:
                scene.addChild(root)
        except Exception as exc:
            App.Console.PrintLog("[HD] preview not %s: %s\n" % ("hidden" if hidden else "shown again", exc))
            return False
        return True

    def hidden(self):
        try:
            return self.root is not None and self.sg is not None and self.sg.findChild(self.root) < 0
        except Exception:
            return False

    def has_geometry(self, key):
        return key is not None and key in self._geometry

    def forget_geometry(self, key):
        self._geometry.pop(key, None)
        for cache in [cache for cache in self._meshes if cache[0] == key]:
            self._meshes.pop(cache, None)
        self._seeded = [cache for cache in self._seeded if cache[0] != key]

    def _cached_geometry(self, key, shape, color, revision):
        cache = None if key is None else (key, color)
        node = self._meshes.get(cache) if cache is not None else None
        if node is None:
            geometry = self._geometry.get(key) if key is not None else None
            node = _painted_node(geometry, color) if geometry is not None else _shape_node(shape, color)
            if revision != self._revision:
                return None
            if cache is not None:
                self._geometry[key] = geometry if geometry is not None else _geometry_parts(node)
                self._meshes[cache] = node
        return node

    def seed_drawn(self, key, objects):
        from hybriddesign.ops import geometry
        parts = []
        for obj in objects:
            view = getattr(obj, "ViewObject", None)
            if view is None or not view.Visibility or not hasattr(obj, "Placement"):
                return False
            parts.append((geometry.global_placement(obj) * obj.Placement.inverse(), view.RootNode))
        self.forget_geometry(key)
        self._geometry[key] = _Drawn(parts)
        return bool(parts)

    def seed_mesh(self, key, shape, mesh, operation="neutral", edge_polylines=None):
        revision = self._revision
        try:
            if key is None:
                return False
            color = COLORS.get(operation, COLORS["neutral"])
            cache = (key, color)
            hash(cache)

            def point(value):
                x, y, z = value
                x, y, z = float(x), float(y), float(z)
                if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                    raise ValueError("nonfinite mesh coordinate")
                return x, y, z

            points, facets = mesh
            points = [point(p) for p in points]
            count = len(points)
            if not count:
                return False

            indices = []
            for facet in facets:
                a, b, c = facet
                if (type(a) is not int or type(b) is not int or type(c) is not int
                        or not (0 <= a < count and 0 <= b < count and 0 <= c < count)):
                    raise ValueError("invalid mesh triangle indices")
                indices.extend((a, b, c, -1))
            if not indices:
                return False
            if edge_polylines is not None:
                edge_polylines = [[point(p) for p in poly] for poly in edge_polylines]
                if any(len(poly) < 2 for poly in edge_polylines):
                    raise ValueError("an edge polyline needs at least two points")
            node = _shape_node(shape, color, (points, None), edge_polylines, indices)
            if revision != self._revision:
                return False
            self.forget_geometry(key)
            self._geometry[key] = _geometry_parts(node)
            self._meshes[cache] = node
            if cache in self._seeded:
                self._seeded.remove(cache)
            self._seeded.append(cache)
            while len(self._seeded) > 8:
                self.forget_geometry(self._seeded[0][0])
            return True
        except Exception as exc:
            App.Console.PrintLog("[HD] preview mesh ignored: %s\n" % exc)
            return False

    def target_view(self):
        if not App.GuiUp:
            return None
        view = _view()
        if self.home is not None:
            try:
                active = Gui.ActiveDocument.Document.Name if Gui.ActiveDocument is not None else None
            except Exception:
                active = None
            if active != self.home:
                view = self._last_view if _alive(self._last_view) else None
        return view

    def _begin(self):
        self._revision += 1
        view = self.target_view()
        if view is None:
            self.clear()
        else:
            self._last_view = view
        return self._revision, view

    def _failed(self, revision):
        if revision == self._revision:
            self.clear()
        return False

    def _publish(self, root, view, revision):
        if revision != self._revision:
            return False
        try:
            from hybriddesign.gui import linked
            frame = self.frame_for(view) if self.frame_for is not None else linked.view_frame(view)
            framed = frame is not None
            if framed:
                root.insertChild(_transform_node(App.Placement(frame)), 0)
        except Exception as exc:
            framed, frame = False, None
            App.Console.PrintLog("[HD] preview frame: %s\n" % exc)
        try:
            scene = view.getSceneGraph()
            previous, previous_scene = self.root, self.sg
            index = scene.findChild(previous) if previous is not None else -1
            if index >= 0:
                scene.replaceChild(index, root)
            else:
                scene.addChild(root)
            if revision != self._revision:
                scene.removeChild(root)
                return False
            self.root, self.sg = root, scene
            self._framed = framed
            self._frame = App.Placement(frame) if framed else None
            self._follow = None
            self._drop_head()
            if index < 0 and previous is not None and previous_scene is not None:
                try:
                    gone = previous_scene.findChild(previous)
                    if gone >= 0:
                        previous_scene.removeChild(gone)
                except Exception:
                    pass
            _response_drawn()
            return True
        except Exception as exc:
            App.Console.PrintLog("[HD] preview could not be attached: %s\n" % exc)
            return self._failed(revision)

    def show_instances(self, parts):
        revision, view = self._begin()
        if view is None:
            return False
        root = coin.SoSeparator()
        root.setName("HD_Preview")
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        root.addChild(pick)
        layout = []
        try:
            for key, shape, placements, operation in parts:
                if shape is None or shape.isNull() or not placements:
                    continue
                color = COLORS.get(operation, COLORS["neutral"])
                geometry = self._cached_geometry(key, shape, color, revision)
                if geometry is None:
                    return False
                over = _xray_node(geometry, color) if operation == "cut" else None
                for placement in placements:
                    inst = coin.SoSeparator()
                    inst.setName(INSTANCE_NAME)
                    inst.addChild(_transform_node(placement))
                    inst.addChild(geometry)
                    if over is not None:
                        inst.addChild(over)
                    root.addChild(inst)
                layout.append((key, operation, len(placements)))
        except Exception as exc:
            App.Console.PrintLog("[HD] preview could not be built: %s\n" % exc)
            return self._failed(revision)
        if root.getNumChildren() <= 1:
            return self._failed(revision)
        published = self._publish(root, view, revision)
        self._layout = layout if published and all(key is not None for key, _o, _n in layout) else None
        return published

    def stretch(self, rows):
        root, scene = self.root, self.sg
        if root is None or scene is None or rows is None:
            return False
        try:
            if scene.findChild(root) < 0:
                return False
            held = self._follow
            if held is None or held[0] is not root:
                node = coin.SoMatrixTransform()
                root.insertChild(node, 1 if self._framed else 0)
                held = self._follow = (root, node)
            held[1].matrix.setValue(coin.SbMatrix(*[float(v) for v in rows]))
        except Exception as exc:
            App.Console.PrintLog("[HD] preview not stretched: %s\n" % exc)
            return False
        return True

    def move_instances(self, parts):
        layout = self._layout
        root, scene = self.root, self.sg
        if layout is None or root is None or scene is None or len(parts) != len(layout):
            return False
        if any(key != lkey or operation != lop or len(placements) != count
               for (key, placements, operation), (lkey, lop, count) in zip(parts, layout)):
            return False
        try:
            if scene.findChild(root) < 0:
                return False
            instances = instance_nodes(root)
            wanted = [placement for _key, placements, _op in parts for placement in placements]
            if len(instances) != len(wanted):
                return False
            for inst, placement in zip(instances, wanted):
                node = inst.getChild(0)
                base = placement.Base
                q = placement.Rotation.Q
                node.translation.setValue(base.x, base.y, base.z)
                node.rotation.setValue(q[0], q[1], q[2], q[3])
        except Exception as exc:
            App.Console.PrintLog("[HD] preview not moved: %s\n" % exc)
            return False
        self._revision += 1
        return True

    def show(self, shape, *, operation="neutral", arrow=None, key=None, faces=True, edges=True, overlay=None,
             arrow_head=True, xray=False):
        revision, view = self._begin()
        if view is None:
            return False
        color = COLORS.get(operation, COLORS["neutral"])
        root = coin.SoSeparator()
        root.setName("HD_Preview")

        root.renderCaching = coin.SoSeparator.ON if overlay is None else coin.SoSeparator.OFF
        if overlay is not None:
            root.renderCulling = coin.SoSeparator.OFF
        root.boundingBoxCaching = coin.SoSeparator.ON

        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        root.addChild(pick)
        try:
            xray_of = None
            if shape is not None and not shape.isNull() and (faces or edges):
                if key is None and not xray:
                    if faces:
                        root.addChild(_face_node(shape, color))
                    edge_node = _edges_node(shape, color) if edges else None
                    if edge_node is not None:
                        root.addChild(edge_node)
                else:
                    if key is None:
                        geometry = _shape_node(shape, color)
                    else:
                        geometry = self._cached_geometry(key, shape, color, revision)
                    if geometry is None:
                        return False

                    for i in range(geometry.getNumChildren()):
                        if (i == 0 and faces) or (i > 0 and edges):
                            root.addChild(geometry.getChild(i))
                    if xray and faces:
                        xray_of = geometry
            head = None
            if arrow is not None:
                node, head = _arrow_node(arrow[0], arrow[1], arrow[2], color, head=arrow_head)
                if node is not None:
                    root.addChild(node)
            if xray_of is not None:
                root.addChild(_xray_node(xray_of, color))
            if overlay is not None:
                root.addChild(overlay)
        except Exception as exc:
            App.Console.PrintLog("[HD] preview could not be built: %s\n" % exc)
            return self._failed(revision)
        if root.getNumChildren() <= 1:
            return self._failed(revision)
        published = self._publish(root, view, revision)
        if published and head is not None:
            self._keep_head(view, head)
        return published

    def _keep_head(self, view, head):
        from hybriddesign.gui import screen_size

        self._head = (view, head, screen_size.device_ratio(view))
        if self._watch is None:
            self._watch = screen_size.CameraWatch(self._size_head, "preview arrow")
        self._watch.watch(view)
        self._size_head()

    def _size_head(self):
        if self._head is None:
            return
        view, head, ratio = self._head
        from hybriddesign.gui import screen_size
        tip = self._frame.multVec(head.tip) if self._frame is not None else head.tip
        mm = screen_size.pixel_mm(view, tip)
        if mm is not None and mm > 0.0:
            head.size(mm * ratio)

    def _drop_head(self):
        self._head = None
        if self._watch is not None:
            self._watch.unwatch()
