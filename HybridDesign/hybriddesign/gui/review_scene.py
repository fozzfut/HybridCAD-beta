# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The review dock's mini scene: the parts under review drawn in a GL widget of their own; a click names the element (FaceN / EdgeN of the part's own shape)."""
import math
from dataclasses import dataclass, field

import FreeCAD as App
from pivy import coin
from PySide import QtCore, QtWidgets
from PySide6.QtOpenGLWidgets import QOpenGLWidget

FACE_RGB = (0.72, 0.75, 0.78)
EDGE_RGB = (0x15 / 255.0, 0x19 / 255.0, 0x1c / 255.0)
PICK_RADIUS_PX = 4
NARROW = 0.3
LOOK_RADIUS_PX = 12
HOVER_MS = 30
TURN_RAD_PER_PX = 0.008
ORBIT_RAD_PER_PX = 0.4 * math.pi / 180.0
CLAMP_DEG = 88.0
SEE_THROUGH = 0.65
GHOST_RGB = (1.0, 0.55, 0.1)
GHOST_TRANSPARENCY = 0.55
HOVER_RGB = (0.35, 0.75, 1.0)


@dataclass
class PartView:
    key: str
    shape: object
    placement: object
    label: str = ""
    owner: dict = field(default_factory=dict)
    deflection: float = 0.0
    mesh: dict = None
    source: tuple = None

    preview: bool = False


@dataclass
class Hit:
    part: str
    element: str
    point3: tuple
    normal3: tuple
    world3: tuple


def _vec(v):
    return (v[0], v[1], v[2])


def _tol(shape, deflection=0.0):
    if deflection and deflection > 0:
        return float(deflection) * 1.01
    b = shape.BoundBox
    dev = App.ParamGet("User parameter:BaseApp/Preferences/Mod/Part").GetFloat("MeshDeviation", 0.5)
    return max(1e-3, (b.XLength + b.YLength + b.ZLength) / 300.0 * dev * 1.01)


def pin_size(box):
    return max(0.3, 0.02 * box.DiagonalLength) if box.isValid() else 0.3


def _tessellate(shape, tol):
    import numpy as np
    vs, idx, counts, base = [], [], [], 0
    for f in shape.Faces:
        pts, tris = f.tessellate(tol)
        vs.append(np.array([(p.x, p.y, p.z) for p in pts], dtype=np.float32).reshape(-1, 3))
        t = np.array(tris, dtype=np.int32).reshape(-1, 3) + base
        idx.append(np.hstack([t, -np.ones((len(t), 1), dtype=np.int32)]).ravel())
        counts.append(len(t))
        base += len(pts)
    out = {"v": np.vstack(vs) if vs else np.zeros((0, 3), np.float32),
           "i": np.concatenate(idx) if idx else np.zeros(0, np.int32), "p": np.array(counts, dtype=np.int32)}
    out.update(_edge_lines(shape, tol))
    return out


def _edge_lines(shape, tol):
    import numpy as np
    vs, idx, base = [], [], 0
    for e in shape.Edges:
        pts = e.discretize(Deflection=tol) if e.Length > 0 else [e.Vertexes[0].Point]
        vs.append(np.array([(p.x, p.y, p.z) for p in pts], dtype=np.float32).reshape(-1, 3))
        idx.append(np.append(np.arange(base, base + len(pts), dtype=np.int32), -1))
        base += len(pts)
    return {"ev": np.vstack(vs) if vs else np.zeros((0, 3), np.float32),
            "e": np.concatenate(idx) if idx else np.zeros(0, np.int32)}


def _unplaced(arrays, shape):
    import numpy as np
    m = shape.Placement.inverse().toMatrix()
    rot = np.array([[m.A11, m.A12, m.A13], [m.A21, m.A22, m.A23], [m.A31, m.A32, m.A33]], dtype=np.float64)
    move = np.array([m.A14, m.A24, m.A34], dtype=np.float64)
    for key in ("v", "ev"):
        if key in arrays and len(arrays[key]):
            arrays[key] = (arrays[key].astype(np.float64) @ rot.T + move).astype(np.float32)
    return arrays


def _mesh_of(pv):
    m = pv.mesh
    tol = _tol(pv.shape, pv.deflection)
    faces, edges = len(pv.shape.Faces), len(pv.shape.Edges)
    if (m and m.get("v") is not None and len(m["v"]) and m.get("i") is not None and m.get("p") is not None
            and len(m["p"]) == faces and int(m["p"].sum()) * 4 == len(m["i"])):
        out = {"v": m["v"], "i": m["i"], "p": m["p"]}
        e = m.get("e")
        if e is not None and int((e < 0).sum()) == edges:
            out.update(ev=m["v"], e=e)
            return out, "the display"
        out.update(_unplaced(_edge_lines(pv.shape, tol), pv.shape))
        return out, "the display (its edges made here)"
    return _unplaced(_tessellate(pv.shape, tol), pv.shape), "a mesh made here"


def part_view(obj, key=None, placement=None, owner=None):
    from hybriddesign.gui import mesh_nodes
    from hybriddesign.ops import context, geometry
    drawn = obj
    if obj.isDerivedFrom("PartDesign::Body") and getattr(obj, "Tip", None) is not None:
        drawn = obj.Tip

    shape = geometry.unnamed_same(drawn.Shape)
    vo = getattr(drawn, "ViewObject", None)
    mesh, deflection = None, 0.0
    if vo is not None:
        mesh = mesh_nodes.read_arrays(vo)
        b = shape.BoundBox
        try:
            deflection = (b.XLength + b.YLength + b.ZLength) / 300.0 * float(vo.Deviation)
        except AttributeError:
            deflection = 0.0
    if placement is None:
        placement = geometry.global_placement(obj).toMatrix()

        placement = placement.multiply(obj.Placement.toMatrix().inverse().multiply(drawn.Placement.toMatrix()))
    return PartView(key=key or obj.Name, shape=shape, placement=placement, label=context.part_title(obj),
                    owner=dict(owner or {"doc": obj.Document.Name, "object": obj.Name,
                                         "file": obj.Document.FileName, "uid": obj.Document.Uid}),
                    deflection=deflection, mesh=mesh)


def _background():
    grp = App.ParamGet("User parameter:BaseApp/Preferences/View")
    packed = grp.GetUnsigned("BackgroundColor", 0xEDF0F3FF)
    return ((packed >> 24) & 255) / 255.0, ((packed >> 16) & 255) / 255.0, ((packed >> 8) & 255) / 255.0


class _GL(QOpenGLWidget):
    def __init__(self, owner):
        QOpenGLWidget.__init__(self, owner)

        self.owner = owner
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMinimumSize(200, 160)

    def paintGL(self):
        self.owner._paint()

    def _guarded(self, fn, *args):
        try:
            fn(*args)
        except Exception as exc:
            from hybriddesign.gui.commands import report_error
            report_error(exc)

    def mousePressEvent(self, e):
        self._guarded(self.owner._press, e)

    def mouseMoveEvent(self, e):
        self._guarded(self.owner._move, e)

    def mouseReleaseEvent(self, e):
        self._guarded(self.owner._release, e)

    def wheelEvent(self, e):
        p = e.position()
        self._guarded(self.owner.wheel, e.angleDelta().y(), p.x(), p.y())
        e.accept()

    def keyPressEvent(self, e):
        if e.key() == QtCore.Qt.Key_Control:
            self._guarded(self.owner.see_through, True)
        QOpenGLWidget.keyPressEvent(self, e)

    def keyReleaseEvent(self, e):
        if e.key() == QtCore.Qt.Key_Control:
            self._guarded(self.owner.see_through, False)
        QOpenGLWidget.keyReleaseEvent(self, e)

    def leaveEvent(self, e):
        self._guarded(self.owner.see_through, False)
        self._guarded(self.owner.hover_off)
        QOpenGLWidget.leaveEvent(self, e)


class PartsScene:
    hover_ms = HOVER_MS

    def _init_parts(self, parent=None):
        self._alive = True
        self.on_left = None
        self._drag = None
        self.hovered = None
        self._hover_key = None
        self._hover_at = 0.0
        self._hover_next = None
        self._hover_timer = QtCore.QTimer(parent)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._hover_rest)
        self._model_size = None
        self.on_frame = None
        self._see = False
        self._face_mats = []
        self._parts = []
        self._part_no = -1

    def set_parts(self, parts):
        self.model.removeAllChildren()
        self._parts = []
        self._part_no = -1
        self.hovered = self._hover_key = None
        self._model_size = None
        self._face_mats = []
        for pv in parts:
            self._add_part(pv)

    def _add_part(self, pv):
        import time
        import numpy as np
        t0 = time.perf_counter()
        mesh, source = _mesh_of(pv)
        t1 = time.perf_counter()
        sep = coin.SoSeparator()
        self._part_no += 1
        name = "HDPart_%d" % self._part_no
        sep.setName(name)
        sep.addChild(self._place_node(pv.placement))
        faces = self._faces_node(mesh)
        edges = self._edges_node(mesh)
        sep.addChild(faces)
        sep.addChild(edges)
        self.model.addChild(sep)
        ends = np.flatnonzero(mesh["e"] < 0)
        part = {"view": pv, "inv": pv.placement.inverse(), "tol": _tol(pv.shape, pv.deflection),
                "first_tri": np.concatenate(([0], np.cumsum(mesh["p"])[:-1])),
                "faces": len(mesh["p"]), "edges": int(len(ends)),
                "edge_start": np.concatenate(([0], ends[:-1] + 1)), "edge_end": ends,
                "shape_pl": pv.shape.Placement.toMatrix(), "mesh": mesh, "name": name,
                "sep": self._drawing_of(pv, sep),
                "face_coords": faces.getChild(3), "edge_coords": edges.getChild(3), "highlight": None}
        self._parts.append(part)
        App.Console.PrintLog("HD review scene: %s - %d faces, %d edges, %d triangles from %s in %.0f ms, nodes "
                             "%.0f ms\n" % (pv.label or pv.key, len(mesh["p"]), part["edges"], len(mesh["i"]) // 4,
                                            source, 1000 * (t1 - t0), 1000 * (time.perf_counter() - t1)))
        return part

    def _drawing_of(self, pv, sep):
        return sep

    def pin_radius(self, part):
        return pin_size(self.bound_box())

    @staticmethod
    def _place_node(placement):
        pl = App.Placement(placement)
        tr = coin.SoTransform()
        tr.translation.setValue(pl.Base.x, pl.Base.y, pl.Base.z)
        q = pl.Rotation.Q
        tr.rotation.setValue(coin.SbRotation(q[0], q[1], q[2], q[3]))
        return tr

    def _faces_node(self, mesh):
        faces = coin.SoSeparator()
        mat = coin.SoMaterial()
        mat.transparency.setValue(SEE_THROUGH if self._see else 0.0)
        self._face_mats.append(mat)
        mat.diffuseColor.setValue(*FACE_RGB)
        mat.specularColor.setValue(0.25, 0.25, 0.25)
        mat.shininess.setValue(0.3)
        hints = coin.SoShapeHints()

        hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
        hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
        hints.creaseAngle = 0.6
        c = coin.SoCoordinate3()
        c.point.setValues(0, len(mesh["v"]), mesh["v"])
        ifs = coin.SoIndexedFaceSet()
        ifs.setName("HDFaces")
        ifs.coordIndex.setValues(0, len(mesh["i"]), mesh["i"])
        for n in (mat, hints, coin.SoPolygonOffset(), c, ifs):
            faces.addChild(n)
        return faces

    def _edges_node(self, mesh):
        edges = coin.SoSeparator()
        lm = coin.SoLightModel()
        lm.model = coin.SoLightModel.BASE_COLOR
        col = coin.SoBaseColor()
        col.rgb.setValue(*EDGE_RGB)
        ds = coin.SoDrawStyle()
        ds.lineWidth = 1.5 * self._dpr()
        c = coin.SoCoordinate3()
        c.point.setValues(0, len(mesh["ev"]), mesh["ev"])
        ls = coin.SoIndexedLineSet()
        ls.setName("HDEdges")
        ls.coordIndex.setValues(0, len(mesh["e"]), mesh["e"])
        for n in (lm, col, ds, c, ls):
            edges.addChild(n)
        return edges

    def show_ghost(self, part, shape):
        p = self._parts[part]
        if p.get("ghost") is not None:
            p["sep"].removeChild(p["ghost"])
            p["ghost"] = None
        if shape is None or shape.isNull():
            self.see_through(False, why="ghost")
            self.request()
            return 0
        arrays = _unplaced(_tessellate(shape, p["tol"]), shape)
        node = coin.SoSeparator()
        node.setName("HD_ReviewGhost")
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        node.addChild(pick)
        mat = coin.SoMaterial()
        mat.diffuseColor.setValue(*GHOST_RGB)
        mat.transparency.setValue(GHOST_TRANSPARENCY)
        node.addChild(mat)
        hints = coin.SoShapeHints()
        hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
        node.addChild(hints)
        c = coin.SoCoordinate3()
        c.point.setValues(0, len(arrays["v"]), arrays["v"])
        node.addChild(c)
        ifs = coin.SoIndexedFaceSet()
        ifs.coordIndex.setValues(0, len(arrays["i"]), arrays["i"])
        node.addChild(ifs)
        lines = coin.SoSeparator()
        lm = coin.SoLightModel()
        lm.model = coin.SoLightModel.BASE_COLOR
        col = coin.SoBaseColor()
        col.rgb.setValue(*GHOST_RGB)
        ds = coin.SoDrawStyle()
        ds.lineWidth = 2.5 * self._dpr()
        nodepth = coin.SoDepthBuffer()
        nodepth.test = False
        lines.addChild(nodepth)
        ec = coin.SoCoordinate3()
        ec.point.setValues(0, len(arrays["ev"]), arrays["ev"])
        ls = coin.SoIndexedLineSet()
        ls.coordIndex.setValues(0, len(arrays["e"]), arrays["e"])
        for n in (lm, col, ds, ec, ls):
            lines.addChild(n)
        node.addChild(lines)
        p["sep"].addChild(node)
        p["ghost"] = node
        self.see_through(True, why="ghost")
        self.request()
        return len(shape.Faces)

    def hover(self, x, y, deep=False):
        import time as _t
        now = _t.perf_counter()
        wait = self.hover_ms - 1000.0 * (now - self._hover_at)
        if wait > 0:
            self._hover_next = (x, y, deep)
            if not self._hover_timer.isActive():
                self._hover_timer.start(int(wait) + 1)
            return
        self._hover_at = now
        self._hover_next = None
        hit = self.pick(x, y, deep=1 if deep else 0)
        key = (hit.part, hit.element) if hit is not None else None
        if key == self._hover_key:
            return
        self._hover_key = key
        self.show_hover(hit, inside=deep)

    def _hover_rest(self):
        at, self._hover_next = self._hover_next, None
        if at is not None and self._alive and self._drag is None:
            self._hover_at = 0.0
            self._guarded(self.hover, *at)

    def hover_off(self):
        self._hover_timer.stop()
        self._hover_next = None
        self._hover_key = None
        if self.hovered is not None and self._alive:
            self.show_hover(None)

    def show_hover(self, hit, inside=False):
        for p in self._parts:
            if p.get("hover") is not None:
                p["sep"].removeChild(p["hover"])
                p["hover"] = None
        self.hovered = hit
        if hit is None:
            self.request()
            return
        k = self.part_index(hit.part)
        if k is not None:
            node = self._element_node(k, [hit.element], HOVER_RGB, "HD_ReviewHover", inside)
            self._parts[k]["sep"].addChild(node)
            self._parts[k]["hover"] = node
        self.request()

    def count(self, prefix):
        return sum(p["faces"] if prefix == "Face" else p["edges"] for p in self._parts)

    def part_index(self, key):
        for i, p in enumerate(self._parts):
            if p["view"].key == key:
                return i
        return None

    def highlight(self, part, elements, rgb=(1.0, 0.55, 0.1), inside=False):
        p = self._parts[part]
        if p["highlight"] is not None:
            p["sep"].removeChild(p["highlight"])
            p["highlight"] = None
        if not elements:
            self.request()
            return
        node = self._element_node(part, elements, rgb, "HD_ReviewHighlight", inside)
        p["sep"].addChild(node)
        p["highlight"] = node
        self.request()

    def _element_node(self, part, elements, rgb, name, inside=False):
        import numpy as np
        p = self._parts[part]
        node = coin.SoSeparator()
        node.setName(name)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        lm = coin.SoLightModel()
        lm.model = coin.SoLightModel.BASE_COLOR
        col = coin.SoBaseColor()
        col.rgb.setValue(*rgb)
        off = coin.SoPolygonOffset()
        off.factor = -1.0
        off.units = -1.0
        ds = coin.SoDrawStyle()
        ds.lineWidth = 3.0 * self._dpr()
        for n in (pick, lm, col, off, ds):
            node.addChild(n)
        tris, lines = [], []
        mesh = p["mesh"]
        for el in elements:
            k = int(el[4:]) - 1
            if el.startswith("Face"):
                a = int(p["first_tri"][k])
                tris.append(mesh["i"][4 * a:4 * (a + int(mesh["p"][k]))])
            else:
                lines.append(mesh["e"][int(p["edge_start"][k]):int(p["edge_end"][k]) + 1])
        if tris:
            idx = np.concatenate(tris)
            fs = coin.SoIndexedFaceSet()
            fs.coordIndex.setValues(0, len(idx), idx)
            node.addChild(p["face_coords"])
            node.addChild(fs)
        if lines:
            idx = np.concatenate(lines)
            ls = coin.SoIndexedLineSet()
            ls.coordIndex.setValues(0, len(idx), idx)
            node.addChild(p["edge_coords"])
            node.addChild(ls)
        return node

    def bound_box(self, parts=None):
        ba = coin.SoGetBoundingBoxAction(self._viewport())
        ba.apply(self.model)
        lo, hi = ba.getBoundingBox().getMin(), ba.getBoundingBox().getMax()
        return App.BoundBox(lo[0], lo[1], lo[2], hi[0], hi[1], hi[2])

    def _volume(self):
        from hybriddesign.gui import screen_size
        return screen_size.view_volume(self.camera, *self._size())

    def ortho(self):
        return self.camera.isOfType(coin.SoOrthographicCamera.getClassTypeId())

    def focus(self):
        cam = self.camera
        d = cam.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
        return cam.position.getValue() + d * cam.focalDistance.getValue()

    def _normalized(self, x, y):
        w, h = self._size()
        return float(x) / w, 1.0 - float(y) / h

    def project(self, p3):
        s = self._volume().projectToScreen(coin.SbVec3f(*p3))
        w, h = self._size()
        return s[0] * w, (1.0 - s[1]) * h

    def ray(self, x, y):
        vv = self._volume()
        nx, ny = self._normalized(x, y)
        n = self.camera.nearDistance.getValue()
        a = vv.getPlanePoint(n, coin.SbVec2f(nx, ny))
        b = vv.getPlanePoint(n + 1.0, coin.SbVec2f(nx, ny))
        d = b - a
        d.normalize()
        return _vec(a), _vec(d)

    def pick(self, x, y, faces_only=False, deep=0, part=None):
        if deep > 0:
            inside = self.elements_along(x, y)
            if not inside:
                return None
            return self._hit(inside[(deep - 1) % len(inside)])
        rp = coin.SoRayPickAction(self._viewport())
        rp.setNormalizedPoint(coin.SbVec2f(*self._normalized(x, y)))
        rp.setRadius((PICK_RADIUS_PX if faces_only else LOOK_RADIUS_PX) * self._dpr())
        rp.setPickAll(True)
        rp.apply(self.root)
        eye = self.camera.position.getValue()
        face, edges = None, []
        lst = rp.getPickedPointList()
        for k in range(lst.getLength()):
            pp = lst[k]
            where = self._element_of(pp)
            if where is None:
                continue
            if where[1].startswith("Face"):
                depth = (pp.getPoint() - eye).length()
                if face is None or depth < face[0]:
                    face = (depth, where, pp.getPoint())
            elif not faces_only:
                edges.append((where, pp.getPoint()))
        best = self._edge_at(x, y, face, edges) or face
        if best is None:
            return None
        return self._hit(best)

    def _edge_at(self, x, y, face, edges):
        near = []
        vv = self._volume()
        w, h = self._size()
        for where, point in edges:
            s = vv.projectToScreen(point)
            dx, dy = s[0] * w - x, (1.0 - s[1]) * h - y
            near.append((math.hypot(dx, dy), dx, dy, where, point))
        near.sort(key=lambda n: n[0])
        tried = set()
        for px, dx, dy, where, point in near:
            if px > PICK_RADIUS_PX:
                break
            if where in tried:
                continue
            tried.add(where)
            if self._hidden(point, self._parts[where[0]]["tol"]):
                continue
            limit = PICK_RADIUS_PX
            if face is not None:
                own = self._edges_of(*face[1])
                across = next((n[0] for n in near if n[3][0] == face[1][0] and n[3][1] in own
                               and n[1] * dx + n[2] * dy < 0), None)
                if across is not None:
                    limit = min(limit, NARROW * (px + across))
            return (0.0, where, point) if px <= limit else None
        return None

    def _hidden(self, point, tol):
        look = self.camera.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
        eye = self.camera.position.getValue()
        if self.ortho():
            eye = point - look * max(1.0, (point - eye).length() + self.model_size())
        else:
            look = point - eye
            look.normalize()
        rp = coin.SoRayPickAction(self._viewport())
        rp.setRay(eye, look)
        rp.setPickAll(True)
        rp.apply(self.model)
        limit = (point - eye).length() - 2.0 * tol
        lst = rp.getPickedPointList()
        for k in range(lst.getLength()):
            pp = lst[k]
            if (pp.getPoint() - eye).length() >= limit:
                return False
            where = self._element_of(pp)
            if where is not None and where[1].startswith("Face"):
                return True
        return False

    def model_size(self):
        if self._model_size is None:
            b = self.bound_box()
            self._model_size = b.DiagonalLength if b.isValid() else 1.0
        return self._model_size

    def _edges_of(self, part, face):
        p = self._parts[part]
        shape = p["view"].shape
        if "edge_names" not in p:
            p["edge_names"] = dict((e.hashCode(), "Edge%d" % (n + 1)) for n, e in enumerate(shape.Edges))
            p["face_edges"] = {}
        if face not in p["face_edges"]:
            p["face_edges"][face] = set(p["edge_names"].get(e.hashCode()) for e in shape.Faces[int(face[4:]) - 1].Edges)
        return p["face_edges"][face]

    def elements_along(self, x, y):
        rp = coin.SoRayPickAction(self._viewport())
        rp.setNormalizedPoint(coin.SbVec2f(*self._normalized(x, y)))
        rp.setRadius(PICK_RADIUS_PX * self._dpr())
        rp.setPickAll(True)
        rp.apply(self.root)
        eye = self.camera.position.getValue()
        seen, out = set(), []
        lst = rp.getPickedPointList()
        for k in range(lst.getLength()):
            pp = lst[k]
            where = self._element_of(pp)
            if where is None or where in seen:
                continue
            seen.add(where)
            out.append(((pp.getPoint() - eye).length(), where, pp.getPoint()))
        out.sort(key=lambda t: t[0])
        front = next((t for t in out if t[1][1].startswith("Face")), None)
        if front is None:
            return out
        tol = 2.0 * self._parts[front[1][0]]["tol"]
        return [t for t in out if t is not front and t[0] > front[0] + tol]

    def _hit(self, best):
        i, name = best[1]
        part = self._parts[i]
        world = best[2]
        local = part["inv"].multVec(App.Vector(world[0], world[1], world[2]))
        normal = None

        shape = part["view"].shape
        to_part = part["shape_pl"].inverse()
        at = part["shape_pl"].multVec(local)
        if name.startswith("Face"):
            f = shape.Faces[int(name[4:]) - 1]
            u, v = f.Surface.parameter(at)
            n = App.Placement(part["shape_pl"]).Rotation.inverted().multVec(f.normalAt(u, v))
            normal = (n.x, n.y, n.z)
            local = to_part.multVec(f.Surface.value(u, v))
        else:
            e = shape.Edges[int(name[4:]) - 1]
            if e.Length > 0:
                local = to_part.multVec(e.Curve.value(e.Curve.parameter(at)))
        world = part["view"].placement.multVec(local)
        return Hit(part=part["view"].key, element=name, point3=(local.x, local.y, local.z), normal3=normal,
                   world3=(world.x, world.y, world.z))

    def _element_of(self, pp):
        import numpy as np
        path = pp.getPath()
        part = None
        for k in range(path.getLength()):
            nm = path.getNode(k).getName().getString()
            if nm.startswith("HDPart_"):
                part = next((i for i, p in enumerate(self._parts) if p["name"] == nm), None)
        tail = path.getTail().getName().getString()
        if part is None or tail not in ("HDFaces", "HDEdges"):
            return None
        detail = pp.getDetail()
        if detail is None:
            return None
        if tail == "HDFaces":
            tri = int(coin.cast(detail, "SoFaceDetail").getFaceIndex())
            face = int(np.searchsorted(self._parts[part]["first_tri"], tri, side="right"))
            return part, "Face%d" % face

        line = int(coin.cast(detail, "SoLineDetail").getLineIndex())
        return part, "Edge%d" % (line + 1)


class MiniScene(PartsScene, QtWidgets.QWidget):
    def __init__(self, parent=None):
        QtWidgets.QWidget.__init__(self, parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.gl = _GL(self)
        lay.addWidget(self.gl)
        self._init_parts(self)
        self.view_mode = False
        self.root = coin.SoSeparator()
        self.root.ref()

        ortho = App.ParamGet("User parameter:BaseApp/Preferences/View").GetBool("Orthographic", True)
        self.camera = coin.SoOrthographicCamera() if ortho else coin.SoPerspectiveCamera()
        self.light = coin.SoDirectionalLight()
        self.model = coin.SoSeparator()
        self.overlay = coin.SoSeparator()

        depth = coin.SoDepthBuffer()
        depth.test = True
        depth.write = True
        depth.function = coin.SoDepthBuffer.LESS
        for n in (depth, self.camera, self.light, self.model, self.overlay):
            self.root.addChild(n)
        self.rm = coin.SoRenderManager()
        self.rm.getGLRenderAction().setCacheContext(coin.SoGLCacheContextElement.getUniqueCacheContext())
        self.rm.getGLRenderAction().setTransparencyType(coin.SoGLRenderAction.SORTED_OBJECT_BLEND)
        self.rm.setSceneGraph(self.root)
        self.rm.setCamera(self.camera)
        self.rm.setAutoClipping(coin.SoRenderManager.VARIABLE_NEAR_PLANE)
        r, g, b = _background()
        self.rm.setBackgroundColor(coin.SbColor4f(r, g, b, 1.0))

    def layer(self, part=None):
        return self.overlay

    def clear_marks(self):
        self.overlay.removeAllChildren()

    def set_cursor(self, mode):
        self.gl.setCursor(QtCore.Qt.CrossCursor if mode != "view" else QtCore.Qt.OpenHandCursor)

    def look(self):
        cam = self.camera
        return cam.orientation.getValue(), cam.position.getValue(), cam.focalDistance.getValue()

    def put_look(self, look):
        cam = self.camera
        cam.orientation.setValue(look[0])
        cam.position.setValue(look[1])
        cam.focalDistance.setValue(look[2])
        self.request()

    def release(self):
        if not self._alive:
            return
        self._alive = False
        self.on_frame = None
        self._hover_timer.stop()
        self._parts = []
        self.model.removeAllChildren()
        self.overlay.removeAllChildren()
        self.root.unref()

    def _dpr(self):
        return self.gl.devicePixelRatioF() if self.gl is not None else 1.0

    def _size(self):
        w, h = self.gl.width(), self.gl.height()
        return (w, h) if w > 0 and h > 0 else (640, 480)

    def _viewport(self):
        w, h = self._size()
        dpr = self._dpr()
        return coin.SbViewportRegion(int(round(w * dpr)), int(round(h * dpr)))

    def fit(self):
        self.camera.orientation.setValue(self._iso())
        self.camera.viewAll(self.model, self._viewport())
        self.request()

    def set_projection(self, ortho):
        if bool(ortho) == self.ortho():
            return
        old = self.camera
        new = coin.SoOrthographicCamera() if ortho else coin.SoPerspectiveCamera()
        new.orientation.setValue(old.orientation.getValue())
        new.position.setValue(old.position.getValue())
        new.focalDistance.setValue(old.focalDistance.getValue())
        i = self.root.findChild(old)
        self.root.replaceChild(i, new)
        self.camera = new
        self.rm.setCamera(new)
        new.viewAll(self.model, self._viewport())
        self.request()

    VIEWS = {"Isometric": ((-1, 1, -1), (0, 0, 1)), "Top": ((0, 0, -1), (0, 1, 0)), "Bottom": ((0, 0, 1), (0, 1, 0)),
             "Front": ((0, 1, 0), (0, 0, 1)), "Rear": ((0, -1, 0), (0, 0, 1)), "Right": ((-1, 0, 0), (0, 0, 1)),
             "Left": ((1, 0, 0), (0, 0, 1))}

    def set_view(self, name):
        look, up = self.VIEWS[name]
        self.camera.orientation.setValue(self._look(look, up))
        self.camera.viewAll(self.model, self._viewport())
        self.request()

    @staticmethod
    def _look(look, upward):
        look = coin.SbVec3f(*look)
        look.normalize()
        r1 = coin.SbRotation(coin.SbVec3f(0, 0, -1), look)
        up = r1.multVec(coin.SbVec3f(0, 1, 0))
        u = coin.SbVec3f(*upward)
        want = u - look * look.dot(u)
        want.normalize()
        r2 = coin.SbRotation(up, want)
        return r1 * r2

    def _iso(self):
        look = coin.SbVec3f(-1, 1, -1)
        look.normalize()
        r1 = coin.SbRotation(coin.SbVec3f(0, 0, -1), look)
        up = r1.multVec(coin.SbVec3f(0, 1, 0))
        want = coin.SbVec3f(0, 0, 1) - look * look.dot(coin.SbVec3f(0, 0, 1))
        want.normalize()
        r2 = coin.SbRotation(up, want)
        return r1 * r2

    def wheel(self, delta, x=None, y=None):
        from hybriddesign.gui import review_nav
        cam = self.camera
        at_cursor, factor = review_nav.wheel()
        k = factor ** (delta / 120.0)
        p = cam.position.getValue()
        f = self.focus()
        if at_cursor and x is not None:
            o, d = self.ray(x, y)
            o, d = coin.SbVec3f(*o), coin.SbVec3f(*d)
            v = cam.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
            dist = cam.focalDistance.getValue()
            plane = p + v * dist
            t = (plane - o).dot(v) / max(1e-12, d.dot(v))
            f = o + d * t
            cam.position.setValue(f + (p - f) * k)
            cam.focalDistance.setValue(dist * k)
            if self.ortho():
                cam.height.setValue(cam.height.getValue() * k)
        else:
            cam.position.setValue(f + (p - f) * k)
            cam.focalDistance.setValue(cam.focalDistance.getValue() * k)
            if self.ortho():
                cam.height.setValue(cam.height.getValue() * k)
        self.request()

    def orbit(self, dx, dy, pivot=None):
        from hybriddesign.gui import review_nav
        if not review_nav.level_orbit():
            return self.turn(dx, dy)
        cam = self.camera
        o = cam.orientation.getValue()
        p = cam.position.getValue()
        c = pivot if pivot is not None else self.focus()
        yaw = coin.SbRotation(coin.SbVec3f(0, 0, 1), -dx * ORBIT_RAD_PER_PX)
        o1 = o * yaw
        right = o1.multVec(coin.SbVec3f(1, 0, 0))
        look = o1.multVec(coin.SbVec3f(0, 0, -1))
        elev = math.degrees(math.asin(max(-1.0, min(1.0, look[2]))))
        a = -dy * ORBIT_RAD_PER_PX
        new_elev = elev - math.degrees(a)
        if abs(new_elev) > CLAMP_DEG:
            a = 0.0
        rot = yaw * coin.SbRotation(right, a)
        cam.orientation.setValue(o * rot)
        cam.position.setValue(c + rot.multVec(p - c))
        self.request()

    def see_through(self, on, why="ctrl"):
        if not hasattr(self, "_see_why"):
            self._see_why = set()
        if on:
            self._see_why.add(why)
        else:
            self._see_why.discard(why)
        on = bool(self._see_why)
        if on == self._see:
            return
        self._see = on
        for mat in self._face_mats:
            mat.transparency.setValue(SEE_THROUGH if on else 0.0)
        self.request()

    def turn(self, dx, dy):
        cam = self.camera
        f = self.focus()
        o = cam.orientation.getValue()
        up = o.multVec(coin.SbVec3f(0, 1, 0))
        right = o.multVec(coin.SbVec3f(1, 0, 0))
        r = coin.SbRotation(up, -dx * TURN_RAD_PER_PX) * coin.SbRotation(right, -dy * TURN_RAD_PER_PX)
        o2 = o * r
        cam.orientation.setValue(o2)
        back = o2.multVec(coin.SbVec3f(0, 0, 1))
        cam.position.setValue(f + back * cam.focalDistance.getValue())
        self.request()

    def pan(self, dx, dy):
        cam = self.camera
        h = min(self._size())
        o = cam.orientation.getValue()
        if self.ortho():
            scale = cam.height.getValue() / h
        else:
            scale = 2.0 * cam.focalDistance.getValue() * math.tan(cam.heightAngle.getValue() / 2.0) / h
        move = o.multVec(coin.SbVec3f(1, 0, 0)) * (-dx * scale) + o.multVec(coin.SbVec3f(0, 1, 0)) * (dy * scale)
        cam.position.setValue(cam.position.getValue() + move)
        self.request()

    def request(self):
        if self._alive:
            self.gl.update()

    def _guarded(self, fn, *args):
        self.gl._guarded(fn, *args)

    def render_now(self):
        if self._alive:
            self.gl.repaint()
            QtWidgets.QApplication.processEvents()

    def grab(self, parts=None):
        return self.gl.grabFramebuffer()

    def to_front(self):
        pass

    def grab_around(self):
        return None

    def _paint(self):
        if not self._alive:
            return
        self.rm.setViewportRegion(self._viewport())
        look = self.camera.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
        self.light.direction.setValue(look)
        if self.on_frame is not None:
            self.on_frame(_vec(look))
        self.rm.render(True, True)

    def _xy(self, e):
        p = e.position()
        return p.x(), p.y()

    @staticmethod
    def _buttons(e):
        out, bs = "", e.buttons()
        for letter, b in (("L", QtCore.Qt.LeftButton), ("M", QtCore.Qt.MiddleButton), ("R", QtCore.Qt.RightButton)):
            if bs & b:
                out += letter
        return out

    @staticmethod
    def _mods(e):
        m, out = e.modifiers(), set()
        if m & QtCore.Qt.ShiftModifier:
            out.add("shift")
        if m & QtCore.Qt.ControlModifier:
            out.add("ctrl")
        if m & QtCore.Qt.AltModifier:
            out.add("alt")
        return out

    def _press(self, e):
        from hybriddesign.gui import review_nav
        x, y = self._xy(e)
        self.gl.setFocus(QtCore.Qt.MouseFocusReason)
        action = review_nav.action_for(self._buttons(e), self._mods(e), self.view_mode)
        if self._drag is not None and self._drag[0] == "left" and action is None:
            return
        if action is not None:
            if self._drag is not None and self._drag[0] == "left" and self.on_left:
                self.on_left("release", x, y, e.modifiers())
            pivot = None
            if action == "orbit" and review_nav.orbit_at_cursor():
                hit = self.pick(x, y, faces_only=True)
                if hit is not None:
                    pivot = coin.SbVec3f(*hit.world3)
            self._drag = (action, x, y, pivot)
        elif e.button() == QtCore.Qt.LeftButton:
            self._drag = ("left", x, y, None)
            if self.on_left:
                self.on_left("press", x, y, e.modifiers())

    def _move(self, e):
        x, y = self._xy(e)
        self.see_through(bool(e.modifiers() & QtCore.Qt.ControlModifier) and self.gl.underMouse())
        if self._drag is None:
            self.hover(x, y, bool(e.modifiers() & QtCore.Qt.ControlModifier))
            return
        kind, x0, y0, pivot = self._drag
        if kind == "orbit":
            self.orbit(x - x0, y - y0, pivot)
        elif kind == "pan":
            self.pan(x - x0, y - y0)
        elif kind == "zoom":
            self.wheel(-(y - y0) * 4.0)
        elif kind == "left" and self.on_left:
            self.on_left("move", x, y, e.modifiers())
        self._drag = (kind, x, y, pivot)

    def _release(self, e):
        x, y = self._xy(e)
        if self._drag is not None and self._drag[0] == "left" and self.on_left:
            self.on_left("release", x, y, e.modifiers())
        if self._buttons(e):
            from hybriddesign.gui import review_nav
            action = review_nav.action_for(self._buttons(e), self._mods(e), self.view_mode)
            self._drag = (action, x, y, None) if action else None
            return
        self._drag = None
