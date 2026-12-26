# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""GPU Boolean preview: while the Extrude panel is open, the parts are drawn ALREADY CUT, at frame rate."""
import ctypes
import os
import time

import FreeCAD as App

from hybriddesign.ops import csg_preview as geo

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "GpuBooleanPreview"
ENV = "HD_GPU_PREVIEW"
MAX_LAYERS = 16
PROFILE = False
EDGE_UNIT = 7
EDGES = True
CULL = True
HIDE_NAME = "HDGpuHide"
NODE_NAME = "HD_GpuBoolean"
TOOL_RGB = (0.85, 0.28, 0.22)
JOIN_RGB = (0.16, 0.65, 0.35)
INTERSECT_RGB = (0.20, 0.45, 0.80)
DEVIATION = 0.3
STYLES_DRAWN = ("As Is", "Shaded", "Flat Lines")
MODES_DRAWN = ("Flat Lines", "Shaded")

_capability = {"ok": None, "reason": "", "renderer": "", "version": ""}
_renderers = {}
_orphans = []

STATS = {"frames": 0, "layers_last": 0, "unresolved_last": False, "ms_last": 0.0, "errors": 0, "rect_last": None,
         "fallback": 0, "gl_errors": [], "released": 0, "drawn_targets_last": 0}


def enabled():
    forced = os.environ.get(ENV, "")
    if forced in ("0", "1"):
        return forced == "1"
    return App.ParamGet(PARAM).GetBool(KEY, True)


def available():
    return _capability["ok"] is not False


def _drawable_platform():
    try:
        from PySide6.QtGui import QGuiApplication
        return QGuiApplication.platformName() != "offscreen"
    except Exception:
        return True


def capability():
    return dict(_capability)


def _refuse(reason):
    if _capability["ok"] is not False:
        _capability["ok"] = False
        _capability["reason"] = reason
        App.Console.PrintLog("[HD] GPU preview: not available in this OpenGL context, the classic preview stays (%s)\n"
                             % reason)


def view_draw_style():
    try:
        import FreeCADGui as Gui
        cmd = Gui.Command.get("Std_DrawStyle")
        for action in cmd.getAction():
            if action.isCheckable() and action.isChecked():
                return str(action.text()).replace("&", "")
    except Exception:
        pass
    return ""


class Mesh(object):
    __slots__ = ("key", "positions", "normals", "triangles", "closed", "flip", "box", "source", "faces")

    def __init__(self, key, positions, normals, triangles, closed, flip, source, faces=None):
        import numpy as np
        self.key = key
        self.positions = np.ascontiguousarray(positions, dtype=np.float32).reshape(-1, 3)
        self.normals = None if normals is None else np.ascontiguousarray(normals, dtype=np.float32).reshape(-1, 3)
        self.triangles = np.ascontiguousarray(triangles, dtype=np.uint32).reshape(-1, 3)
        self.closed = bool(closed)
        self.flip = bool(flip)
        self.source = source
        self.faces = faces
        p = self.positions
        self.box = (tuple(float(v) for v in p.min(axis=0)), tuple(float(v) for v in p.max(axis=0))) if len(p) else None


def _shape_of(obj):
    try:
        shape = obj.Shape
        if shape is None or shape.isNull():
            return None
        from hybriddesign.ops import geometry
        return geometry.unnamed(shape)
    except Exception:
        return None


def drawing_view_provider(body):
    from hybriddesign.gui import mesh_nodes
    vp = getattr(body, "ViewObject", None)
    if vp is None:
        return None, None
    if mesh_nodes.draws_own(vp):
        return vp, body
    tip = getattr(body, "Tip", None)
    tvp = getattr(tip, "ViewObject", None) if tip is not None else None
    return (tvp, tip) if tvp is not None else (None, None)


def display_mode(body):
    vp, _obj = drawing_view_provider(body)
    try:
        return str(vp.DisplayMode)
    except Exception:
        return ""


def _mode_paths(vp):
    from pivy import coin
    from hybriddesign.gui import section_fast
    root = vp.RootNode
    switch = vp.SwitchNode
    if root is None or switch is None or root.findChild(switch) < 0:
        return [], []
    count = switch.getNumChildren()
    which = int(switch.whichChild.getValue())
    if not 0 <= which < count:
        which = int(vp.DefaultMode)
    if not 0 <= which < count:
        return [], []
    mode = switch.getChild(which)

    before = None
    coord_type = coin.SoCoordinate3.getClassTypeId()
    for i in range(root.getNumChildren()):
        child = root.getChild(i)
        if child == switch:
            break
        if child.isOfType(coord_type):
            before = coin.cast(child, "SoCoordinate3")
    found = [(c if c is not None else before, f, [root, switch] + p)
             for c, f, p in section_fast.drawn_face_sets(mode)]
    sep_type = coin.SoSeparator.getClassTypeId()
    child_root = coin.SoType.fromName("SoFCSelectionRoot")
    modes = []
    for i in range(count):
        child = switch.getChild(i)
        if child.isOfType(sep_type) and (child_root.isBad() or not child.isOfType(child_root)):
            modes.append(child)
    return found, hide_plan(modes)


LINE_TYPES = ("SoIndexedLineSet", "SoLineSet", "SoPointSet", "SoIndexedPointSet", "SoMarkerSet")
FACE_TYPES = ("SoIndexedFaceSet", "SoFaceSet", "SoIndexedTriangleStripSet", "SoTriangleStripSet")


def hide_plan(modes):
    from pivy import coin
    from pivy import _coin
    cast, get = coin.cast, _coin.SbPList_get
    sep_type = coin.SoSeparator.getClassTypeId()
    group_type = coin.SoGroup.getClassTypeId()
    child_root = coin.SoType.fromName("SoFCSelectionRoot")
    faces = [coin.SoType.fromName(n) for n in FACE_TYPES]
    lines = [coin.SoType.fromName(n) for n in LINE_TYPES]
    plan, seen = [], set()

    def kind_of(node, types):
        return any(not t.isBad() and node.isOfType(t) for t in types)

    def walk(node, seps, depth):
        if depth > 48 or not node.isOfType(group_type):
            return
        if node.isOfType(sep_type):
            seps = seps + [node]
        children = cast(node, "SoGroup").getChildren()
        count = children.getLength() if children is not None else 0
        for i in range(count):
            child = cast(get(children, i), "SoNode")
            if not child_root.isBad() and child.isOfType(child_root):
                continue
            if kind_of(child, faces):
                key = ("faces", _addr(seps[-1]))
                if key not in seen:
                    seen.add(key)
                    plan.append(("faces", cast(seps[-1], "SoSeparator")))
            elif kind_of(child, lines):
                key = ("lines", _addr(node), _addr(child))
                if key not in seen:
                    seen.add(key)
                    plan.append(("lines", cast(node, "SoGroup"), child))
            else:
                walk(child, seps, depth + 1)

    for m in modes:
        walk(m, [m], 0)
    hidden = set(_addr(e[1]) for e in plan if e[0] == "faces")

    return [e for e in plan if e[0] == "faces" or _addr(e[1]) not in hidden]


def _part_index(faceset):
    try:
        from pivy import coin
        field = faceset.getField("partIndex")
        if field is None:
            return None
        return [int(v) for v in coin.cast(field, "SoMFInt32").getValues()]
    except Exception:
        return None


def read_mesh(body):
    import numpy as np
    from hybriddesign.gui import section_fast
    from hybriddesign.ops import geometry
    vp, obj = drawing_view_provider(body)
    if vp is None:
        return None, "no view provider"
    shape = _shape_of(obj) or _shape_of(body)
    if shape is None or not shape.Solids:
        return None, "no solid"
    found, hide = _mode_paths(vp)
    if not hide:
        return None, "no display mode to hide"
    key = (body.Document.Name, body.Name)
    mesh = None
    try:
        own = getattr(obj, "Placement", None)
        world = geometry.global_placement(obj)
        above = np.eye(4)
        r, t = section_fast._matrix(world.multiply(own.inverse()))
        above[:3, :3] = r
        above[:3, 3] = t
        parts, faces_drawn = [], 0
        for coords, faceset, path in found:
            if coords is None or faceset.coordIndex.getNum() < 4:
                continue
            below = section_fast.drawn_matrix(path)
            total = above @ below
            local = section_fast._field_array(coords.point, "float32", 3, section_fast._floats)
            index = section_fast._field_array(faceset.coordIndex, "int32", 1,
                                              lambda value: [int(section_fast._text(value).strip() or 0)])
            if not (len(local) and len(index) and not len(index) % 4 and not np.any(index[3::4] != -1)):
                parts = None
                break
            tri = index.reshape(-1, 4)[:, :3]
            if tri.min() < 0 or tri.max() >= len(local):
                parts = None
                break
            normals = _normals_for(vp, len(local))
            drawn = section_fast._drawn_faces(faceset)
            faces_drawn = None if drawn is None or faces_drawn is None else faces_drawn + drawn
            parts.append((local, tri, normals, total, _part_index(faceset)))
        if parts:
            placed = [l @ m[:3, :3].T + m[:3, 3] for l, _t, _n, m, _pi in parts]
            pts = np.concatenate(placed)
            tolerance = max(section_fast._rounding(l, m, m) for l, _t, _n, m, _pi in parts)
            if section_fast._matches(pts, faces_drawn, shape, section_fast._to_world(world, shape), tolerance):
                tris, nrms, off, faces, first = [], [], 0, [], 0
                for (local, tri, normals, total, pidx) in parts:
                    tris.append(tri + off)
                    off += len(local)
                    if normals is not None and nrms is not None:
                        nrms.append(normals @ total[:3, :3].T)
                    else:
                        nrms = None
                    if pidx is not None and faces is not None and sum(pidx) == len(tri):
                        for n in pidx:
                            faces.append((first, n))
                            first += n
                    else:
                        faces = None
                positions = pts.astype(np.float32)
                triangles = np.concatenate(tris)
                normals = None if nrms is None else np.concatenate(nrms)
                mesh = _checked(key, positions, normals, triangles, "drawn", faces)
    except Exception as exc:
        App.Console.PrintLog("[HD] GPU preview: drawn mesh of %s not read (%s)\n" % (body.Label, exc))
        mesh = None
    if mesh is None or not mesh.closed:
        try:
            import math
            from hybriddesign.ops.meshing import triangulate

            chord = display_deflection(body) or DEVIATION
            try:
                angle = math.radians(float(vp.AngularDeflection))
            except Exception:
                angle = math.radians(28.5)
            points, facets = triangulate(geometry.unnamed(shape), chord, angle)
            p = np.asarray([(v.x, v.y, v.z) for v in points], dtype=np.float64)

            m = section_fast._to_world(geometry.global_placement(obj), shape)
            p = p @ m[:3, :3].T + m[:3, 3]
            tmesh = _checked(key, p, None, np.asarray(facets, dtype=np.int64).reshape(-1, 3), "tessellated")
            if tmesh.closed or mesh is None:
                mesh = tmesh
        except Exception as exc:
            App.Console.PrintLog("[HD] GPU preview: %s not tessellated (%s)\n" % (body.Label, exc))
    if mesh is None:
        return None, "no mesh"
    return mesh, hide


def _normals_for(vp, count):
    try:
        from hybriddesign.gui import mesh_nodes, section_fast
        _coords, norm, _faces, _l, _p = mesh_nodes.find_nodes(vp)
        if norm is None or norm.vector.getNum() != count:
            return None
        return section_fast._field_array(norm.vector, "float32", 3, section_fast._floats)
    except Exception:
        return None


def _checked(key, positions, normals, triangles, source, faces=None):
    import numpy as np
    wp, wt = geo.weld(positions, triangles)
    closed = geo.closed_oriented(wt)
    flip = closed and geo.signed_volume(wp, wt) < 0.0
    return Mesh(key, positions, normals, np.asarray(triangles, dtype=np.int64), closed, flip, source, faces)


_mesh_cache = {}


def body_mesh(body):
    from hybriddesign.gui import mesh_nodes
    key = (body.Document.Name, body.Name)
    vp, obj = drawing_view_provider(body)
    shape = _shape_of(obj) if obj is not None else None
    try:
        from hybriddesign.ops import geometry
        ids = (mesh_nodes.node_ids(vp) if vp is not None else None,
               tuple(round(float(x), 12) for x in geometry.global_placement(obj).toMatrix().A) if obj is not None else None)
    except Exception:
        ids = None
    hit = _mesh_cache.get(key)
    if hit is not None and shape is not None and hit[0] is not None and hit[0].isPartner(shape) \
            and hit[0].Placement.isSame(shape.Placement, 1e-12) and hit[1] == ids:
        return hit[2], hit[3]
    STATS["mesh_reads"] = STATS.get("mesh_reads", 0) + 1
    mesh, hide = read_mesh(body)
    if mesh is not None:
        _mesh_cache[key] = (shape, ids, mesh, hide)
        while len(_mesh_cache) > 64:
            _mesh_cache.pop(next(iter(_mesh_cache)))
    return mesh, hide


def forget_meshes():
    _mesh_cache.clear()


def material(body):
    vp, _obj = drawing_view_provider(body)
    out = {"faces": None, "diffuse": (0.8, 0.8, 0.8), "ambient": (0.2, 0.2, 0.2), "specular": (0.0, 0.0, 0.0),
           "emissive": (0.0, 0.0, 0.0), "shininess": 0.2, "metal": 0.0, "rough": 0.5}
    if vp is None:
        return out
    try:
        mats = list(vp.ShapeAppearance)
        if mats:
            m = mats[0]
            out["diffuse"] = tuple(m.DiffuseColor[:3])
            out["ambient"] = tuple(m.AmbientColor[:3])
            out["specular"] = tuple(m.SpecularColor[:3])
            out["emissive"] = tuple(m.EmissiveColor[:3])
            out["shininess"] = float(m.Shininess)
            if len(mats) > 1:
                out["faces"] = [tuple(x.DiffuseColor[:3]) for x in mats]
    except Exception:
        try:
            out["diffuse"] = tuple(vp.ShapeColor[:3])
        except Exception:
            pass
    try:
        from hybriddesign.gui import realistic
        _cls, metal, rough = realistic.classify_view_provider(vp)
        out["metal"], out["rough"] = float(metal), float(rough)
    except Exception:
        pass
    return out


def vertex_colors(mesh, mat):
    import numpy as np
    out = np.empty((len(mesh.positions), 3), dtype=np.float32)
    out[:] = mat["diffuse"]
    faces = mat.get("faces")
    if faces and mesh.faces and len(faces) == len(mesh.faces):
        tri = mesh.triangles
        for (first, n), rgb in zip(mesh.faces, faces):
            out[tri[first:first + n].ravel()] = rgb
    return out


class _HideState(object):
    def __init__(self):
        self.head = None
        self.action = None


HIDE = _HideState()


def _addr_of(action):
    try:
        return int(action.this)
    except Exception:
        return None


def _ours(action):
    return HIDE.action is not None and _addr_of(action) == HIDE.action


def _head(action):
    try:
        return int(action.getCurPath().getHead().this)
    except Exception:
        return None


_GL_TYPE = []


def _is_gl(action):
    if not _GL_TYPE:
        from pivy import coin
        _GL_TYPE.append(coin.SoGLRenderAction.getClassTypeId())
    return action.isOfType(_GL_TYPE[0])


def _gl_render(action):
    from pivy import coin
    if not action.isOfType(coin.SoGLRenderAction.getClassTypeId()):
        return None
    return coin.cast(action, "SoGLRenderAction")


def _hide_callback(node):
    from pivy import coin

    def cb(_data, action):
        if not _is_gl(action):
            return
        state = action.getState()
        try:
            coin.SoCacheElement.invalidate(state)
        except Exception:
            pass
        if not _ours(action):
            return
        coin.SoOverrideElement.setDrawStyleOverride(state, node, True)
        coin.SoDrawStyleElement.set(state, node, coin.SoDrawStyleElement.INVISIBLE)
    return cb


class Hider(object):
    def __init__(self):
        from hybriddesign.gui import held_nodes
        self.inserted = held_nodes.Inserted()
        self.keys = []

    @staticmethod
    def _key(entry):
        return (entry[0],) + tuple(_addr(n) for n in entry[1:])

    def apply(self, plan):
        wanted = [self._key(e) for e in plan]
        if wanted == self.keys:
            return
        self.restore()
        from pivy import coin
        for entry in plan:
            if entry[0] == "faces":
                sep = entry[1]
                node = coin.SoCallback()
                node.setName(HIDE_NAME)
                node.setCallback(_hide_callback(node))
                self.inserted.put(sep, node, 0)
            elif EDGES:
                parent, shape = entry[1], entry[2]
                index = parent.findChild(shape)
                if index < 0:
                    continue
                bind, unbind = EDGE_CLIP.nodes()
                self.inserted.put(parent, unbind, index + 1)
                self.inserted.put(parent, bind, index)
        self.keys = wanted

    def restore(self):
        self.inserted.take_out("the cut's preview: a node")
        self.keys = []


def _addr(node):
    try:
        return int(node.this)
    except Exception:
        return id(node)


class Instance(object):
    __slots__ = ("mesh", "matrix", "target", "color", "flip", "offset", "mat", "colors", "ident", "color_key")

    def __init__(self, mesh, matrix, target, color, offset=True, mat=None, ident=None):
        import numpy as np
        self.mesh = mesh
        self.matrix = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
        self.target = bool(target)
        self.color = tuple(float(c) for c in color)
        self.flip = mesh.flip ^ bool(np.linalg.det(self.matrix[:3, :3]) < 0.0)
        self.offset = bool(offset)
        self.mat = dict(mat) if mat else {"diffuse": self.color, "ambient": (0.2, 0.2, 0.2),
                                          "specular": (0.0, 0.0, 0.0), "emissive": (0.0, 0.0, 0.0),
                                          "shininess": 0.2, "metal": 0.0, "rough": 0.5, "faces": None}
        if not mat:
            self.mat["diffuse"] = self.color
        self.colors = vertex_colors(mesh, self.mat)
        faces = self.mat.get("faces")
        self.color_key = (tuple(self.mat["diffuse"]), tuple(faces) if faces else None)
        self.ident = ident

    def face_of(self, doc, obj, sub):
        rest = None
        if self.ident is None:
            return None
        if self.ident[0] == "occ":
            _k, rd, rn, path = self.ident
            if doc == rd and obj == rn and sub.startswith(path):
                rest = sub[len(path):]
        elif self.ident[0] == "body":
            _k, bd, bn = self.ident
            element = sub.rsplit(".", 1)[-1] if sub else ""
            prefix = sub[:len(sub) - len(element)]
            try:
                top = App.getDocument(doc).getObject(obj)
                leaf = top.getSubObject(prefix, retType=1) if prefix else top
                from hybriddesign.ops import context
                body = context.body_of(leaf) if leaf is not None else None
            except Exception:
                body = None
            if body is not None and body.Name == bn and body.Document.Name == bd:
                rest = element
        if rest is None:
            return None
        element = rest.rsplit(".", 1)[-1]
        if not element:
            return -1
        if element.startswith("Face") and element[4:].isdigit():
            return int(element[4:]) - 1
        return None


class Tool(object):
    __slots__ = ("key", "vertices", "triangles", "forward", "ahead", "behind", "box_base", "ok", "outline", "tan",
                 "tan2", "miter_max", "walls", "chord", "eps", "angular")

    def __init__(self, key, base, t, triangles, forward, ok, miters=None):
        import numpy as np
        self.key = key
        self.vertices = geo.interleave(base, None, t, miters)
        self.triangles = np.ascontiguousarray(triangles, dtype=np.uint32).reshape(-1, 3)
        self.forward = tuple(float(v) for v in forward)
        self.ahead = 0.0
        self.behind = 0.0
        self.box_base = np.asarray(base, dtype=np.float64)
        self.ok = bool(ok)
        self.outline = None
        self.tan = 0.0
        self.tan2 = 0.0
        self.miter_max = float(np.abs(miters).max()) if miters is not None and len(miters) else 0.0

        self.walls = None
        self.chord = 0.0
        self.eps = 0.0
        self.angular = 28.5

    def span_key(self):
        return (round(self.ahead, 9), round(self.behind, 9), round(self.tan, 12), round(self.tan2, 12))

    def drawn(self):
        w = self.walls
        if w is not None and w[0] == self.span_key():
            return (self.key, "walls") + w[0], w[1], w[2]
        return self.key, self.vertices, self.triangles

    def tapered(self):
        return abs(self.tan) > 1e-12 or abs(self.tan2) > 1e-12


def tapered_walls(face, tool, angular=None):
    import math
    import numpy as np
    import Part
    from hybriddesign.ops.meshing import triangulate
    F = App.Vector(*tool.forward)
    sides = [(tool.ahead, tool.tan, F)]
    if tool.behind > 1e-9:
        sides.append((tool.behind, tool.tan2, F * -1.0))
    solids = []

    eps = float(tool.eps)

    def loft(wire, length, tan, direction):
        near = wire.copy()
        near.translate(direction * -eps)
        far = wire.copy()
        offset = length * tan
        if abs(offset) > 1e-9:
            far = far.makeOffset2D(offset, 2, False, False, False)
            if not far.isClosed():
                raise ValueError("the tapered end of the profile is empty")
        far.translate(direction * (length + eps))
        return Part.makeLoft([near, far], True, True)

    for f in face.Faces:
        for length, tan, direction in sides:
            if length <= 1e-9:
                continue
            if abs(tan) <= 1e-12:
                g = f.copy()
                g.translate(direction * -eps)
                solids.append(g.extrude(direction * (length + 2.0 * eps)))
                continue
            outer = loft(f.OuterWire, length, tan, direction)
            holes = [loft(w, length, tan, direction) for w in f.Wires if not w.isSame(f.OuterWire)]
            for h in holes:
                outer = outer.cut(h)
            solids.append(outer)
    if not solids:
        return None
    shape = solids[0] if len(solids) == 1 else Part.makeCompound(solids)
    p, t = triangulate(shape, tool.chord or 0.05, math.radians(angular or tool.angular or 28.5))
    if not p or not t:
        return None
    points = np.asarray([(v.x, v.y, v.z) for v in p], dtype=np.float64)
    tris = np.asarray(t, dtype=np.int64).reshape(-1, 3)
    points, tris = geo.weld(points, tris)
    if geo.signed_volume(points, tris) < 0.0:
        tris = tris[:, [0, 2, 1]]
    if not geo.closed_oriented(tris):
        return None
    return geo.interleave(points), np.ascontiguousarray(tris, dtype=np.uint32)


def display_deflection(body):
    vp, obj = drawing_view_provider(body)
    shape = _shape_of(obj) if obj is not None else None
    if vp is None or shape is None:
        return None
    try:
        b = shape.BoundBox
        return (b.XLength + b.YLength + b.ZLength) / 300.0 * float(vp.Deviation)
    except Exception:
        return None


def display_params(body, view=None):
    vp, obj = drawing_view_provider(body)
    if vp is None or obj is None:
        return None
    try:
        from hybriddesign.gui import view_lod
        m = view_lod.manager() if view_lod.enabled() else None
        got = m.resting_params((obj.Document.Name, obj.Name), view) if (m is not None and view is not None) else None
        if got:
            return got
    except Exception as exc:
        App.Console.PrintLog("[HD] GPU preview: the dynamic display's quality not read (%s)\n" % exc)
    chord = display_deflection(body)
    if not chord:
        return None
    try:
        angle = float(vp.AngularDeflection)
    except Exception:
        angle = 28.5
    return chord, angle


def tool_from_face(face, forward, deviation=0.05, angular=28.5):
    import math
    import numpy as np
    from hybriddesign.ops.meshing import triangulate
    pts, tris, off = [], [], 0
    for f in face.Faces:
        p, t = triangulate(f, deviation, math.radians(angular))
        if not p or not t:
            continue
        pts.append(np.asarray([(v.x, v.y, v.z) for v in p], dtype=np.float64))
        tris.append(np.asarray(t, dtype=np.int64).reshape(-1, 3) + off)
        off += len(p)
    if not pts:
        return None
    points, triangles = geo.weld(np.concatenate(pts), np.concatenate(tris))
    base, t, prism, ok = geo.prism_mesh(points, triangles, forward)
    corners = np.zeros(len(points), dtype=bool)
    try:
        vs = np.asarray([(v.Point.x, v.Point.y, v.Point.z) for v in face.Vertexes], dtype=np.float64)
        if len(vs):
            dist = np.linalg.norm(points[:, None, :] - vs[None, :, :], axis=2)
            corners = dist.min(axis=1) < 1e-6
    except Exception:
        corners = None
    miters = geo.outline_miters(points, triangles, forward, corners)
    key = ("tool", round(float(face.Area), 9), tuple(round(v, 9) for v in face.BoundBox.Center), len(prism),
           tuple(round(float(v), 12) for v in forward), round(float(deviation), 9), round(float(angular), 6))
    tool = Tool(key, base, t, prism, forward, ok, np.concatenate([miters, miters]))
    tool.outline = geo.profile_segments(points, triangles, forward)
    tool.chord = float(deviation)
    tool.angular = float(angular)
    return tool


class Scene(object):
    def __init__(self, instances, tool, op, eps_len):
        self.instances = instances
        self.tool = tool
        self.op = op
        self.eps_len = eps_len

        self.grow_len = eps_len * geo.GROW_REL / geo.EPS_REL
        self.version = 0

        self.offset = any(i.offset for i in instances if i.target) if instances else True
        self.edge_rgba = (0.1, 0.1, 0.1, 0.75)
        self.mat_key = tuple(id(i) for i in instances)


class _Renderer(object):
    def __init__(self, ctx):
        from hybriddesign.gui import gpu_gl as G
        self.G = G
        self.ctx = ctx
        import shiboken6
        self.share = shiboken6.getCppPointer(ctx.shareGroup())[0] if ctx.shareGroup() is not None else None
        gl = G.GL(ctx)
        self.gl = gl
        major, minor = gl.version()
        _capability["renderer"] = gl.string(G.GL_RENDERER)
        _capability["version"] = gl.string(G.GL_VERSION)
        if (major, minor) < (3, 3):
            raise G.Unavailable("OpenGL %d.%d (3.3 needed)" % (major, minor))
        self.state = G.State()
        self.size = (0, 0)
        self.textures = {}
        self.fbos = {}
        self.meshes = {}
        self.tool = None
        self.mats = None
        self.empty_vao = 0
        self.query = 0
        self.query2 = 0
        self.programs = {}
        self.edge = None
        self.segs = None
        self.sdf = None
        self.edge_base = None
        self.edge_key = None
        self._mcache = {}
        self.state.save(gl)
        try:
            self._programs()
            self.empty_vao = gl.gen_vertex_array()
            self.query = gl.gen_query()
            self.query2 = gl.gen_query()
            self._targets(64, 64)
            errors = gl.errors()
            if errors:
                raise G.Unavailable("GL errors at set-up: %s" % ", ".join("0x%04X" % e for e in errors))
        finally:
            self.state.restore(gl)

    def _programs(self):
        gl = self.gl
        common = ["uMVP", "uMV", "uModel", "uFwd", "uAhead", "uBehind", "uTan", "uTan2", "uGrow", "uNClip", "uClip",
                  "uLook", "uProj", "uNHi", "uHi", "uHiCol", "uNLight", "uLightPos", "uLightDif", "uLightSpe", "uAmbient"]
        names = {
            "plain": common + ["uRect", "uRectOn", "uM0", "uM1", "uM2"],
            "peel": common + ["uPrev", "uDone", "uEps", "uId", "uSdf", "uSdfBox", "uOutBox", "uSdfErr", "uO", "uU", "uV",
                              "uCull",
                              "uMargin"],
            "count": common + ["uTool", "uFlip"],
            "open": ["uPrev", "uDone", "uFirst"],
            "sdf": ["uSeg", "uNSeg", "uSegW", "uSdfBox", "uRes"],
            "resolve": ["uNI", "uDepth", "uCount", "uMat", "uCol", "uOp", "uToolColor", "uInvProj", "uSize",
                        "uNClip", "uClip", "uLook", "uProj", "uNLight", "uLightPos", "uLightDif", "uLightSpe", "uAmbient"],
            "compose": ["uColor", "uDepth", "uOrigin", "uEdge", "uSize"],
        }
        for name, (vs, fs) in geo.sources().items():
            prog = gl.program(vs, fs)
            self.programs[name] = (prog, gl.uniforms(prog, names[name]))
        gl.glUseProgram(self.programs["peel"][0])
        u = self.programs["peel"][1]
        gl.glUniform1i(u["uPrev"], 0)
        gl.glUniform1i(u["uDone"], 1)
        gl.glUniform1i(u["uSdf"], 2)
        gl.glUseProgram(self.programs["sdf"][0])
        gl.glUniform1i(self.programs["sdf"][1]["uSeg"], 0)
        gl.glUseProgram(self.programs["open"][0])
        u = self.programs["open"][1]
        gl.glUniform1i(u["uPrev"], 0)
        gl.glUniform1i(u["uDone"], 1)
        gl.glUseProgram(self.programs["resolve"][0])
        u = self.programs["resolve"][1]
        for i, n in enumerate(("uNI", "uDepth", "uCount", "uMat", "uCol")):
            gl.glUniform1i(u[n], i)
        gl.glUseProgram(self.programs["compose"][0])
        u = self.programs["compose"][1]
        gl.glUniform1i(u["uColor"], 0)
        gl.glUniform1i(u["uDepth"], 1)
        gl.glUseProgram(0)

    def _targets(self, w, h):
        G, gl = self.G, self.gl
        if self.size == (w, h) and self.fbos:
            return
        self._free_targets()
        T = self.textures
        for k in ("0", "1"):
            T["ni" + k] = gl.texture_2d(w, h, G.GL_RGBA16F, G.GL_RGBA, G.GL_FLOAT)
            T["col" + k] = gl.texture_2d(w, h, G.GL_RGBA8, G.GL_RGBA, G.GL_UNSIGNED_BYTE)
            T["d" + k] = gl.texture_2d(w, h, G.GL_DEPTH_COMPONENT32F, G.GL_DEPTH_COMPONENT, G.GL_FLOAT)
        T["count"] = gl.texture_2d(w, h, G.GL_RG16F, G.GL_RG, G.GL_FLOAT)
        T["rc"] = gl.texture_2d(w, h, G.GL_RGBA8, G.GL_RGBA, G.GL_UNSIGNED_BYTE)
        T["rd"] = gl.texture_2d(w, h, G.GL_DEPTH_COMPONENT32F, G.GL_DEPTH_COMPONENT, G.GL_FLOAT)
        F = self.fbos
        F["peel0"] = gl.framebuffer([T["ni0"], T["col0"]], T["d0"])
        F["peel1"] = gl.framebuffer([T["ni1"], T["col1"]], T["d1"])
        F["count0"] = gl.framebuffer([T["count"]], T["d0"])
        F["count1"] = gl.framebuffer([T["count"]], T["d1"])
        F["result"] = gl.framebuffer([T["rc"]], T["rd"])
        self.size = (w, h)

    def _free_targets(self):
        gl = self.gl
        for name in list(self.fbos.values()):
            gl.delete_framebuffer(name)
        for name in list(self.textures.values()):
            gl.delete_texture(name)
        self.fbos = {}
        self.textures = {}
        self.size = (0, 0)

    def release(self, shared_only=False):
        gl = self.gl
        if shared_only:
            for name in list(self.textures.values()):
                gl.delete_texture(name)
            self.fbos, self.textures, self.size = {}, {}, (0, 0)
        else:
            self._free_targets()
        for vao, vbo, ibo, _n, _m, _c in self.meshes.values():
            if not shared_only:
                gl.delete_vertex_array(vao)
            gl.delete_buffer(vbo)
            gl.delete_buffer(ibo)
        self.meshes = {}
        if self.tool is not None:
            if not shared_only:
                gl.delete_vertex_array(self.tool[1])
            gl.delete_buffer(self.tool[2])
            gl.delete_buffer(self.tool[3])
            self.tool = None
        if self.mats is not None:
            gl.delete_texture(self.mats[1])
            self.mats = None
        if self.empty_vao and not shared_only:
            gl.delete_vertex_array(self.empty_vao)
        self.empty_vao = 0
        if self.query and not shared_only:
            gl.delete_query(self.query)
        if self.query2 and not shared_only:
            gl.delete_query(self.query2)
        self.query = self.query2 = 0
        for prog, _u in self.programs.values():
            gl.glDeleteProgram(prog)
        self.programs = {}
        if self.edge is not None and self.edge[0]:
            gl.glDeleteProgram(self.edge[0])
        self.edge = None
        self.edge_base = None
        self.edge_key = None
        if self.segs is not None:
            gl.delete_texture(self.segs[1])
            self.segs = None
        if self.sdf is not None:
            gl.delete_texture(self.sdf[1])
            if not shared_only:
                gl.delete_framebuffer(self.sdf[2])
            self.sdf = None
        STATS["released"] += 1

    def _vao(self, vertices, triangles):
        G, gl = self.G, self.gl
        vao = gl.gen_vertex_array()
        gl.glBindVertexArray(vao)
        vbo = gl.buffer(G.GL_ARRAY_BUFFER, vertices.tobytes())
        ibo = gl.buffer(G.GL_ELEMENT_ARRAY_BUFFER, triangles.tobytes())
        stride = geo.STRIDE * 4
        for loc, (size, offset) in enumerate(((3, 0), (3, 3), (1, 6), (3, 7), (3, 10))):
            gl.glVertexAttribPointer(loc, size, G.GL_FLOAT, 0, stride, ctypes.c_void_p(offset * 4))
            gl.glEnableVertexAttribArray(loc)
        gl.glBindVertexArray(0)
        return vao, vbo, ibo, int(triangles.size)

    def mesh_vao(self, inst):
        mesh = inst.mesh
        key = (mesh.key, inst.color_key)
        hit = self.meshes.get(key)
        if hit is not None and hit[4] is mesh:
            return hit
        if hit is not None:
            self.gl.delete_vertex_array(hit[0])
            self.gl.delete_buffer(hit[1])
            self.gl.delete_buffer(hit[2])
        t0 = time.perf_counter()
        vao, vbo, ibo, n = self._vao(geo.interleave(mesh.positions, mesh.normals, colors=inst.colors), mesh.triangles)
        STATS["uploads"] = STATS.get("uploads", 0) + 1
        STATS["upload_ms"] = round(STATS.get("upload_ms", 0.0) + (time.perf_counter() - t0) * 1000.0, 2)
        entry = (vao, vbo, ibo, n, mesh, inst.colors)
        self.meshes[key] = entry
        return entry

    def tool_vao(self, tool):
        key, vertices, triangles = tool.drawn()
        if self.tool is not None and self.tool[0] == key:
            return self.tool
        if self.tool is not None:
            self.gl.delete_vertex_array(self.tool[1])
            self.gl.delete_buffer(self.tool[2])
            self.gl.delete_buffer(self.tool[3])
        vao, vbo, ibo, n = self._vao(vertices, triangles)
        self.tool = (key, vao, vbo, ibo, n)
        return self.tool

    def materials_texture(self, scene):
        import numpy as np
        G, gl = self.G, self.gl
        if self.mats is not None and self.mats[0] == scene.mat_key:
            return self.mats[1]
        n = len(scene.instances) + 1
        data = np.zeros((3, n, 4), dtype=np.float32)
        data[:, 0] = [(0.2, 0.2, 0.2, 0.2), (0.3, 0.3, 0.3, 0.0), (0.0, 0.0, 0.0, 0.5)]
        for i, inst in enumerate(scene.instances):
            m = inst.mat
            data[0, i + 1] = tuple(m["ambient"]) + (m["shininess"],)
            data[1, i + 1] = tuple(m["specular"]) + (m["metal"],)
            data[2, i + 1] = tuple(m["emissive"]) + (m["rough"],)
        if self.mats is not None:
            gl.delete_texture(self.mats[1])
        tex = gl.texture_2d(n, 3, G.GL_RGBA32F, G.GL_RGBA, G.GL_FLOAT)
        gl.upload_texture(tex, n, 3, G.GL_RGBA32F, G.GL_RGBA, G.GL_FLOAT, data.ctypes.data_as(ctypes.c_void_p))
        self.mats = (scene.mat_key, tex)
        return tex

    def edge_bind(self, scene, obj_to_profile):
        import numpy as np
        G, gl = self.G, self.gl
        if self.edge is None:
            try:
                prog = gl.program(geo.EDGE_VERTEX, geo.EDGE_FRAGMENT)
                names = ["uObjToProfile", "uSeg", "uNSeg", "uO", "uU", "uV", "uF", "uAhead", "uBehind", "uSegW", "uTan",
                         "uTan2", "uGrow"]
                self.edge = (prog, gl.uniforms(prog, names))
            except G.Unavailable as exc:
                App.Console.PrintLog("[HD] GPU preview: the edges are not cut in this context (%s)\n" % exc)
                self.edge = (0, {})
        prog, u = self.edge
        if not prog:
            return None
        tool = scene.tool
        origin, uu, vv, _segs = tool.outline
        segs = self.segs_texture(tool)

        if self.edge_base is None:
            base = (gl.integer(G.GL_CURRENT_PROGRAM), gl.integer(G.GL_ACTIVE_TEXTURE))
            gl.glActiveTexture(G.GL_TEXTURE0 + EDGE_UNIT)
            base = base + (gl.integer(G.GL_TEXTURE_BINDING_2D),)
            gl.glBindTexture(G.GL_TEXTURE_2D, segs)
            gl.glActiveTexture(base[1])
            self.edge_base = base
        gl.glUseProgram(prog)
        key = (scene.version, tool.key, tool.ahead, tool.behind, tool.tan, tool.tan2, scene.grow_len, segs)
        if key != self.edge_key:
            gl.glUniform1i(u["uSeg"], EDGE_UNIT)
            gl.glUniform1i(u["uNSeg"], int(self.segs[2]))
            gl.glUniform1f(u["uSegW"], float(max(self.segs[2], 1)))
            gl.glUniform3f(u["uO"], *[float(x) for x in origin])
            gl.glUniform3f(u["uU"], *[float(x) for x in uu])
            gl.glUniform3f(u["uV"], *[float(x) for x in vv])
            gl.glUniform3f(u["uF"], *tool.forward)
            gl.glUniform1f(u["uAhead"], tool.ahead + scene.eps_len)
            gl.glUniform1f(u["uBehind"], tool.behind + scene.eps_len)
            gl.glUniform1f(u["uTan"], float(tool.tan))
            gl.glUniform1f(u["uTan2"], float(tool.tan2))
            gl.glUniform1f(u["uGrow"], float(scene.grow_len))
            self.edge_key = key
        m = np.ascontiguousarray(obj_to_profile, dtype=np.float32)
        gl.glUniformMatrix4fv(u["uObjToProfile"], 1, 1, m.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
        return self.edge_base[0]

    def edge_frame_end(self):
        base = self.edge_base
        if base is None:
            return
        G, gl = self.G, self.gl
        self.edge_base = None
        gl.glActiveTexture(G.GL_TEXTURE0 + EDGE_UNIT)
        gl.glBindTexture(G.GL_TEXTURE_2D, base[2])
        gl.glActiveTexture(base[1])

    def segs_texture(self, tool):
        import numpy as np
        G, gl = self.G, self.gl
        if self.segs is not None and self.segs[0] == tool.key:
            return self.segs[1]
        _o, _u, _v, segs = tool.outline
        data = np.ascontiguousarray(segs, dtype=np.float32).reshape(-1, 4)
        if self.segs is not None:
            gl.delete_texture(self.segs[1])
        active = gl.integer(G.GL_ACTIVE_TEXTURE)
        gl.glActiveTexture(G.GL_TEXTURE0)
        keep = gl.integer(G.GL_TEXTURE_BINDING_2D)
        tex = gl.texture_2d(max(len(data), 1), 1, G.GL_RGBA32F, G.GL_RGBA, G.GL_FLOAT)
        if len(data):
            gl.upload_texture(tex, len(data), 1, G.GL_RGBA32F, G.GL_RGBA, G.GL_FLOAT,
                              data.ctypes.data_as(ctypes.c_void_p))
        gl.glBindTexture(G.GL_TEXTURE_2D, keep)
        gl.glActiveTexture(active)
        self.segs = (tool.key, tex, len(data))
        return tex

    SDF_SIZE = 256

    def sdf_texture(self, tool):
        import numpy as np
        G, gl = self.G, self.gl
        if self.sdf is not None and self.sdf[0] == tool.key:
            return (self.sdf[1],) + self.sdf[3:]
        segtex = self.segs_texture(tool)
        segs = np.asarray(tool.outline[3], dtype=np.float64).reshape(-1, 4)
        if len(segs):
            lo = np.minimum(segs[:, :2].min(axis=0), segs[:, 2:].min(axis=0))
            hi = np.maximum(segs[:, :2].max(axis=0), segs[:, 2:].max(axis=0))
        else:
            lo = hi = np.zeros(2)
        span = max(float((hi - lo).max()), 1e-6)
        pad = 0.05 * span
        box = (float(lo[0] - pad), float(lo[1] - pad), float(hi[0] + pad), float(hi[1] + pad))
        n = self.SDF_SIZE
        texel = ((box[2] - box[0]) / n, (box[3] - box[1]) / n)
        err = float(np.hypot(*texel))
        if self.sdf is not None:
            gl.delete_texture(self.sdf[1])
            gl.delete_framebuffer(self.sdf[2])
            self.sdf = None
        tex = gl.texture_2d(n, n, G.GL_R32F, G.GL_RED, G.GL_FLOAT)
        fbo = gl.framebuffer([tex], 0)
        gl.glBindFramebuffer(G.GL_FRAMEBUFFER, fbo)
        gl.glViewport(0, 0, n, n)
        prog, u = self.programs["sdf"]
        gl.glUseProgram(prog)
        gl.glUniform1i(u["uNSeg"], int(self.segs[2]))
        gl.glUniform1f(u["uSegW"], float(max(self.segs[2], 1)))
        gl.glUniform4f(u["uSdfBox"], *box)
        gl.glUniform2f(u["uRes"], float(n), float(n))
        gl.glActiveTexture(G.GL_TEXTURE0)
        gl.glBindTexture(G.GL_TEXTURE_2D, segtex)
        gl.glBindVertexArray(self.empty_vao)
        gl.glDrawArrays(G.GL_TRIANGLES, 0, 3)
        gl.glBindTexture(G.GL_TEXTURE_2D, 0)
        outbox = (float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1]))
        self.sdf = (tool.key, tex, fbo, box, outbox, err)
        STATS["sdf_built"] = STATS.get("sdf_built", 0) + 1
        return (tex, box, outbox, err)

    def edge_unbind(self, program):
        self.gl.glUseProgram(program)

    def _prune(self, scene, keep=48):
        if len(self.meshes) <= keep:
            return
        wanted = set(i.mesh.key for i in scene.instances)
        for key in [k for k in self.meshes if k[0] not in wanted]:
            vao, vbo, ibo, _n, _m, _c = self.meshes.pop(key)
            self.gl.delete_vertex_array(vao)
            self.gl.delete_buffer(vbo)
            self.gl.delete_buffer(ibo)

    def draw(self, scene, model, view, proj, look=0, highlights=(), finish=False, world_planes=()):
        G, gl = self.G, self.gl
        st = self.state
        self._stamps = []
        self._tick("start")
        before = gl.errors()
        if before:
            STATS["gl_errors_before"] = before
        st.save(gl)
        self._tick("save")
        self._mcache = {}
        info = {"layers": 0, "unresolved": False, "rect": None}
        try:
            v = st.values
            vx, vy, vw, vh = v["viewport"]
            if vw <= 0 or vh <= 0:
                return info
            window_fb = v["draw_fb"]
            mv_row = model @ view
            mvp_row = mv_row @ proj
            MV = mv_row.T
            MVP = mvp_row.T
            P = proj.T

            clips = []
            for cap, on in v["clip"]:
                if on and hasattr(gl, "glGetClipPlane"):
                    eq = (ctypes.c_double * 4)()
                    gl.glGetClipPlane(cap, eq)
                    clips.append(tuple(float(x) for x in eq))

            if world_planes:
                import numpy as np
                vinv = np.linalg.inv(view.T)
                for plane in world_planes:
                    eq = np.asarray(plane, dtype=np.float64) @ vinv
                    clips.append(tuple(float(x) for x in eq))
            clips = clips[:8]
            STATS["clips_last"] = len(clips)
            clip_flat = (ctypes.c_float * 32)(*([c for plane in clips for c in plane] + [0.0] * (32 - 4 * len(clips))))
            for cap in (G.GL_BLEND, G.GL_CULL_FACE, G.GL_STENCIL_TEST,
                        G.GL_SAMPLE_ALPHA_TO_COVERAGE, G.GL_COLOR_LOGIC_OP, G.GL_RASTERIZER_DISCARD,
                        G.GL_PRIMITIVE_RESTART, G.GL_DEPTH_CLAMP, G.GL_SCISSOR_TEST, G.GL_FRAMEBUFFER_SRGB):
                gl.glDisable(cap)
            for cap, _on in v["compat_enables"] + v["clip"]:
                gl.glDisable(cap)
            gl.glPolygonMode(G.GL_FRONT_AND_BACK, G.GL_FILL)
            gl.glFrontFace(G.GL_CCW)

            if scene.offset:
                gl.glEnable(G.GL_POLYGON_OFFSET_FILL)
                gl.glPolygonOffset(1.0, 1.0)
            else:
                gl.glDisable(G.GL_POLYGON_OFFSET_FILL)
            gl.glColorMask(1, 1, 1, 1)
            gl.glEnable(G.GL_DEPTH_TEST)
            gl.glDepthMask(1)
            for unit in range(G.UNITS):
                if hasattr(gl, "glBindSampler"):
                    gl.glBindSampler(unit, 0)
            self._prune(scene)
            ctx = dict(MVP=MVP, MV=MV, P=P, clips=clips, clip_flat=clip_flat, look=int(look),
                       hi=self._highlight_ranges(scene, highlights), lights=self._lights())
            tool = scene.tool
            targets = [i for i in scene.instances if i.target and i.mesh.closed]
            rect = None
            if tool is not None and targets and scene.op != "none":
                rect = geo.screen_rect(tool_corners(tool, scene.eps_len), MVP, (vx, vy, vw, vh))
            info["rect"] = rect

            prog, u = self.programs["plain"]
            gl.glUseProgram(prog)
            self._common(u, ctx, tool, scene)
            gl.glDepthFunc(G.GL_LEQUAL)
            if rect is not None:
                gl.glUniform4f(u["uRect"], rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3])
            for k, inst in enumerate(scene.instances):
                cut = inst.target and inst.mesh.closed
                if cut and scene.op == "intersect":
                    continue
                vao, _vbo, _ibo, n, _m, _c = self.mesh_vao(inst)
                self._set_matrices(u, MVP, MV, inst.matrix)
                self._set_material(u, inst)
                self._set_highlight(u, ctx, k)
                gl.glUniform1f(u["uRectOn"], 1.0 if (rect is not None and cut) else 0.0)
                gl.glBindVertexArray(vao)
                gl.glDrawElements(G.GL_TRIANGLES, n, G.GL_UNSIGNED_INT, None)
            self._tick("plain")

            if rect is not None:
                info.update(self._csg(scene, targets, tool, ctx, rect, (vx, vy, vw, vh), window_fb))
            if finish:
                gl.glFinish()
            errors = gl.errors()
            if errors:
                STATS["gl_errors"] = errors
                info["gl_errors"] = errors
        finally:
            st.restore(gl)
            self._tick("restore")
            if PROFILE:
                self._ticks_read()
        return info

    def _common(self, u, ctx, tool, scene):
        import numpy as np
        gl = self.gl
        self._set_span(u, tool, scene)
        if u.get("uNClip", -1) >= 0:
            gl.glUniform1i(u["uNClip"], len(ctx["clips"]))
        if u.get("uClip", -1) >= 0:
            self.gl_uniform4fv(u["uClip"], 8, ctx["clip_flat"])
        if u.get("uLook", -1) >= 0:
            gl.glUniform1i(u["uLook"], ctx["look"])
        if u.get("uProj", -1) >= 0:
            p = np.ascontiguousarray(ctx["P"], dtype=np.float32)
            gl.glUniformMatrix4fv(u["uProj"], 1, 1, p.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
        if u.get("uNLight", -1) >= 0:
            n, pos, dif, spe, amb = ctx["lights"]
            gl.glUniform1i(u["uNLight"], n)
            gl.glUniform4fv(u["uLightPos"], 8, pos)
            gl.glUniform3fv(u["uLightDif"], 8, dif)
            gl.glUniform3fv(u["uLightSpe"], 8, spe)
            gl.glUniform3f(u["uAmbient"], *amb)

    def _lights(self):
        gl = self.gl
        GL_LIGHT0, GL_AMBIENT, GL_DIFFUSE, GL_SPECULAR, GL_POSITION = 0x4000, 0x1200, 0x1201, 0x1202, 0x1203
        GL_LIGHT_MODEL_AMBIENT = 0x0B53
        pos, dif, spe = [], [], []
        amb = [0.2, 0.2, 0.2]
        if hasattr(gl, "glGetLightfv") and self.state.compat:
            buf = (ctypes.c_float * 4)()
            gl.glGetFloatv(GL_LIGHT_MODEL_AMBIENT, buf)
            amb = [buf[0], buf[1], buf[2]]
            for i in range(8):
                if not gl.enabled(GL_LIGHT0 + i):
                    continue
                gl.glGetLightfv(GL_LIGHT0 + i, GL_POSITION, buf)
                p = [buf[0], buf[1], buf[2], buf[3]]
                gl.glGetLightfv(GL_LIGHT0 + i, GL_DIFFUSE, buf)
                d = [buf[0], buf[1], buf[2]]
                gl.glGetLightfv(GL_LIGHT0 + i, GL_SPECULAR, buf)
                s = [buf[0], buf[1], buf[2]]
                gl.glGetLightfv(GL_LIGHT0 + i, GL_AMBIENT, buf)
                amb = [a + b for a, b in zip(amb, buf[:3])]
                pos.append(p)
                dif.append(d)
                spe.append(s)
            gl.errors()
        if not pos:
            pos, dif, spe = [[0.0, 0.0, 1.0, 0.0]], [[1.0, 1.0, 1.0]], [[1.0, 1.0, 1.0]]
        n = len(pos)
        flat = lambda rows, w: [c for r in rows for c in r] + [0.0] * (w * 8 - w * len(rows))
        STATS["lights_last"] = n
        return (n, (ctypes.c_float * 32)(*flat(pos, 4)), (ctypes.c_float * 24)(*flat(dif, 3)),
                (ctypes.c_float * 24)(*flat(spe, 3)), tuple(float(a) for a in amb))

    def gl_uniform4fv(self, loc, count, data):
        self.gl.glUniform4fv(loc, count, data)

    def _set_material(self, u, inst):
        m = inst.mat
        gl = self.gl
        gl.glUniform4f(u["uM0"], *(tuple(m["ambient"]) + (m["shininess"],)))
        gl.glUniform4f(u["uM1"], *(tuple(m["specular"]) + (m["metal"],)))
        gl.glUniform4f(u["uM2"], *(tuple(m["emissive"]) + (m["rough"],)))

    def _set_span(self, u, tool, scene):
        gl = self.gl

        def put(name, *values):
            loc = u.get(name, -1)
            if loc >= 0:
                (gl.glUniform3f if len(values) == 3 else gl.glUniform1f)(loc, *values)
        if tool is None:
            put("uFwd", 0.0, 0.0, 1.0)
            for name in ("uAhead", "uBehind", "uTan", "uTan2", "uGrow"):
                put(name, 0.0)
            return
        put("uFwd", *tool.forward)
        put("uAhead", tool.ahead + scene.eps_len)
        put("uBehind", tool.behind + scene.eps_len)
        put("uTan", float(tool.tan))
        put("uTan2", float(tool.tan2))

        put("uGrow", float(scene.grow_len))

    def _set_matrices(self, u, MVP, MV, matrix):
        gl = self.gl

        got = self._mcache.get(id(matrix))
        if got is None or got[0] is not matrix or got[1] is not MVP:
            import numpy as np
            fp = ctypes.POINTER(ctypes.c_float)
            arrays = (np.ascontiguousarray(MVP @ matrix, dtype=np.float32),
                      np.ascontiguousarray(MV @ matrix, dtype=np.float32),
                      np.ascontiguousarray(matrix, dtype=np.float32))
            got = (matrix, MVP, arrays, tuple(a.ctypes.data_as(fp) for a in arrays))
            self._mcache[id(matrix)] = got
        mvp, mv, m = got[3]
        gl.glUniformMatrix4fv(u["uMVP"], 1, 1, mvp)
        gl.glUniformMatrix4fv(u["uMV"], 1, 1, mv)
        loc = u.get("uModel", -1)
        if loc >= 0:
            gl.glUniformMatrix4fv(loc, 1, 1, m)

    def _highlight_ranges(self, scene, highlights):
        out = {}
        for k, face, rgb in highlights:
            if not 0 <= k < len(scene.instances):
                continue
            mesh = scene.instances[k].mesh
            if face < 0:
                rng = (0, len(mesh.triangles))
            elif mesh.faces and face < len(mesh.faces):
                rng = mesh.faces[face]
            else:
                continue
            ranges, colours = out.setdefault(k, ([], []))
            rgb = tuple(float(c) for c in rgb)
            if rgb not in colours:
                if len(colours) >= 4:
                    continue
                colours.append(rgb)
            if len(ranges) < 8:
                ranges.append((int(rng[0]), int(rng[1]), colours.index(rgb)))
        return out

    def _set_highlight(self, u, ctx, k):
        gl = self.gl
        loc = u.get("uNHi", -1)
        if loc < 0:
            return
        ranges, colours = ctx["hi"].get(k, ([], []))
        gl.glUniform1i(loc, len(ranges))
        if ranges:
            data = (ctypes.c_int * 24)(*([v for r in ranges for v in r] + [0] * (24 - 3 * len(ranges))))
            gl.glUniform3iv(u["uHi"], 8, data)
            cols = (ctypes.c_float * 12)(*([c for rgb in colours for c in rgb] + [0.0] * (12 - 3 * len(colours))))
            gl.glUniform3fv(u["uHiCol"], 4, cols)

    def _tick(self, name):
        if not PROFILE or not hasattr(self.gl, "glQueryCounter"):
            return
        q = self.gl.gen_query()
        self.gl.glQueryCounter(q, 0x8E28)
        self._stamps.append((name, q, time.perf_counter()))

    def _ticks_read(self):
        stamps, self._stamps = self._stamps, []
        if not stamps:
            return
        gl = self.gl
        out = ctypes.c_uint64(0)
        prof = STATS.setdefault("passes_ms", {})
        last = None
        for name, q, cpu in stamps:
            gl.glGetQueryObjectui64v(q, 0x8866, ctypes.byref(out))
            t = out.value
            if last is not None:
                prof[name] = round(prof.get(name, 0.0) + (t - last[0]) / 1.0e6, 3)
                prof[name + "_cpu"] = round(prof.get(name + "_cpu", 0.0) + (cpu - last[1]) * 1000.0, 3)
            last = (t, cpu)
            gl.delete_query(q)

    def _csg(self, scene, targets, tool, ctx, rect, viewport, window_fb):
        import numpy as np
        G, gl = self.G, self.gl
        MVP, MV = ctx["MVP"], ctx["MV"]
        vx, vy, vw, vh = viewport
        self._targets(vw, vh)
        T, F = self.textures, self.fbos
        cull = {"cut": 1, "join": 1, "intersect": 2}.get(scene.op, 0) if (CULL and tool.outline is not None) else 0
        sdf = self.sdf_texture(tool) if cull else None
        identity = np.eye(4)
        gl.glViewport(0, 0, vw, vh)
        gl.glEnable(G.GL_SCISSOR_TEST)
        gl.glScissor(rect[0] - vx, rect[1] - vy, rect[2], rect[3])
        one = (ctypes.c_float * 4)(1.0, 0.0, 0.0, 0.0)
        zero = (ctypes.c_float * 4)(0.0, 0.0, 0.0, 0.0)
        none = (ctypes.c_float * 4)(0.0, 0.0, 0.0, -1.0)
        GL_COLOR, GL_DEPTH = 0x1800, 0x1801
        gl.glBindFramebuffer(G.GL_FRAMEBUFFER, F["result"])
        gl.glClearBufferfv(GL_COLOR, 0, zero)
        gl.glClearBufferfv(GL_DEPTH, 0, one)
        gl.glBindFramebuffer(G.GL_FRAMEBUFFER, F["peel1"])
        gl.glClearBufferfv(GL_DEPTH, 0, zero)
        mats = self.materials_texture(scene)
        tvao = self.tool_vao(tool)

        draws = []
        for k, inst in enumerate(scene.instances):
            if not (inst.target and inst.mesh.closed) or inst.mesh.box is None:
                continue
            lo, hi = inst.mesh.box
            r = geo.screen_rect(geo.transform_corners(geo.box_corners([lo + hi]), inst.matrix), MVP, viewport)
            if r is None or r[0] >= rect[0] + rect[2] or r[0] + r[2] <= rect[0] or r[1] >= rect[1] + rect[3] \
                    or r[1] + r[3] <= rect[1]:
                continue
            draws.append((self.mesh_vao(inst), inst.matrix, float(k + 1), inst.flip, False))
        STATS["drawn_targets_last"] = len(draws)
        draws.append(((tvao[1], tvao[2], tvao[3], tvao[4], None, None), identity, 0.0, False, True))
        layers = 0
        unresolved = False
        op = geo.OPS.get(scene.op, 0)

        margin = 4.0 * scene.eps_len
        if tool.tapered():
            margin += 2.0 * tool.chord
        cond = hasattr(gl, "glBeginConditionalRender") and hasattr(gl, "glEndConditionalRender")
        GL_QUERY_WAIT = 0x8E13
        for k in range(MAX_LAYERS + 1):
            cur, prev = k % 2, 1 - k % 2

            gl.glBindFramebuffer(G.GL_FRAMEBUFFER, F["peel%d" % cur])
            gl.glClearBufferfv(GL_COLOR, 0, none)
            gl.glClearBufferfv(GL_COLOR, 1, zero)

            gl.glDepthFunc(G.GL_ALWAYS)
            gl.glDepthMask(1)
            gl.glColorMask(0, 0, 0, 0)
            gl.glUseProgram(self.programs["open"][0])
            gl.glUniform1i(self.programs["open"][1]["uFirst"], 1 if k == 0 else 0)
            gl.glActiveTexture(G.GL_TEXTURE0)
            gl.glBindTexture(G.GL_TEXTURE_2D, T["d%d" % prev])
            gl.glActiveTexture(G.GL_TEXTURE0 + 1)
            gl.glBindTexture(G.GL_TEXTURE_2D, T["rd"])
            gl.glBindVertexArray(self.empty_vao)
            gl.glDrawArrays(G.GL_TRIANGLES, 0, 3)
            gl.glColorMask(1, 1, 1, 1)
            gl.glDepthFunc(G.GL_LESS)
            prog, u = self.programs["peel"]
            gl.glUseProgram(prog)
            self._common(u, ctx, tool, scene)
            gl.glUniform1f(u["uEps"], 0.0)
            gl.glUniform1i(u["uCull"], cull)
            if cull:
                origin, uu, vv, _segs = tool.outline
                sdf_tex, box, outbox, err = sdf
                gl.glUniform4f(u["uSdfBox"], *box)
                gl.glUniform4f(u["uOutBox"], *outbox)
                gl.glUniform1f(u["uSdfErr"], err)
                gl.glUniform3f(u["uO"], *[float(x) for x in origin])
                gl.glUniform3f(u["uU"], *[float(x) for x in uu])
                gl.glUniform3f(u["uV"], *[float(x) for x in vv])
                gl.glUniform1f(u["uMargin"], margin)
                gl.glActiveTexture(G.GL_TEXTURE0 + 2)
                gl.glBindTexture(G.GL_TEXTURE_2D, sdf_tex)
            gl.glActiveTexture(G.GL_TEXTURE0)
            gl.glBindTexture(G.GL_TEXTURE_2D, T["d%d" % prev])
            gl.glActiveTexture(G.GL_TEXTURE0 + 1)
            gl.glBindTexture(G.GL_TEXTURE_2D, T["rd"])
            query = (self.query, self.query2)[k % 2]
            gl.glBeginQuery(G.GL_SAMPLES_PASSED, query)
            for (vao, _vbo, _ibo, n, _m, _c), matrix, ident, _flip, _is_tool in draws:
                self._set_matrices(u, MVP, MV, matrix)
                gl.glUniform1f(u["uId"], ident)
                self._set_highlight(u, ctx, int(ident) - 1 if not _is_tool else -1)
                gl.glBindVertexArray(vao)
                gl.glDrawElements(G.GL_TRIANGLES, n, G.GL_UNSIGNED_INT, None)
            gl.glEndQuery(G.GL_SAMPLES_PASSED)
            for unit in (2, 1, 0):
                gl.glActiveTexture(G.GL_TEXTURE0 + unit)
                gl.glBindTexture(G.GL_TEXTURE_2D, 0)
            self._tick("peel%d" % k)
            if k == MAX_LAYERS:
                if gl.query_result((self.query, self.query2)[(k - 1) % 2]) > 0:
                    layers += 1
                    unresolved = gl.query_result(query) > 0
                break

            if cond:
                gl.glBeginConditionalRender(query, GL_QUERY_WAIT)

            gl.glBindFramebuffer(G.GL_FRAMEBUFFER, F["count%d" % cur])
            gl.glClearBufferfv(GL_COLOR, 0, zero)
            gl.glDepthMask(0)
            gl.glEnable(G.GL_BLEND)
            gl.glBlendFuncSeparate(G.GL_ONE, G.GL_ONE, G.GL_ONE, G.GL_ONE)
            gl.glBlendEquationSeparate(G.GL_FUNC_ADD, G.GL_FUNC_ADD)
            prog, u = self.programs["count"]
            gl.glUseProgram(prog)
            self._set_span(u, tool, scene)
            for (vao, _vbo, _ibo, n, _m, _c), matrix, _ident, flip, is_tool in draws:
                self._set_matrices(u, MVP, MV, matrix)
                gl.glUniform1f(u["uTool"], 1.0 if is_tool else 0.0)
                gl.glUniform1f(u["uFlip"], -1.0 if flip else 1.0)
                gl.glBindVertexArray(vao)
                gl.glDrawElements(G.GL_TRIANGLES, n, G.GL_UNSIGNED_INT, None)
            gl.glDisable(G.GL_BLEND)
            gl.glDepthMask(1)
            self._tick("count%d" % k)

            gl.glBindFramebuffer(G.GL_FRAMEBUFFER, F["result"])
            prog, u = self.programs["resolve"]
            gl.glUseProgram(prog)
            self._common(u, ctx, None, scene)
            gl.glUniform1i(u["uOp"], op)
            rgb = TOOL_RGB if scene.op == "cut" else (JOIN_RGB if scene.op == "join" else INTERSECT_RGB)
            gl.glUniform3f(u["uToolColor"], *rgb)
            inv = np.ascontiguousarray(np.linalg.inv(ctx["P"]), dtype=np.float32)
            gl.glUniformMatrix4fv(u["uInvProj"], 1, 1, inv.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
            gl.glUniform2f(u["uSize"], float(vw), float(vh))
            for unit, tex in enumerate((T["ni%d" % cur], T["d%d" % cur], T["count"], mats, T["col%d" % cur])):
                gl.glActiveTexture(G.GL_TEXTURE0 + unit)
                gl.glBindTexture(G.GL_TEXTURE_2D, tex)
            gl.glBindVertexArray(self.empty_vao)
            gl.glDrawArrays(G.GL_TRIANGLES, 0, 3)
            for unit in range(4, -1, -1):
                gl.glActiveTexture(G.GL_TEXTURE0 + unit)
                gl.glBindTexture(G.GL_TEXTURE_2D, 0)
            if cond:
                gl.glEndConditionalRender()
            self._tick("resolve")

            if k >= 1:
                if gl.query_result((self.query, self.query2)[(k - 1) % 2]) == 0:
                    break
                layers += 1

        gl.glBindFramebuffer(G.GL_FRAMEBUFFER, window_fb)
        gl.glViewport(vx, vy, vw, vh)
        gl.glScissor(rect[0], rect[1], rect[2], rect[3])
        gl.glDepthFunc(G.GL_LEQUAL)
        gl.glDepthMask(1)
        prog, u = self.programs["compose"]
        gl.glUseProgram(prog)
        gl.glUniform2f(u["uOrigin"], float(vx), float(vy))
        if u.get("uSize", -1) >= 0:
            gl.glUniform2i(u["uSize"], int(vw), int(vh))
        e = scene.edge_rgba
        gl.glUniform4f(u["uEdge"], e[0], e[1], e[2], e[3])
        gl.glActiveTexture(G.GL_TEXTURE0)
        gl.glBindTexture(G.GL_TEXTURE_2D, T["rc"])
        gl.glActiveTexture(G.GL_TEXTURE0 + 1)
        gl.glBindTexture(G.GL_TEXTURE_2D, T["rd"])
        gl.glBindVertexArray(self.empty_vao)
        gl.glDrawArrays(G.GL_TRIANGLES, 0, 3)
        gl.glDisable(G.GL_SCISSOR_TEST)
        self._tick("compose")
        return {"layers": layers, "unresolved": unresolved}


def tool_corners(tool, eps_len):
    import numpy as np
    b = tool.box_base
    lo, hi = b.min(axis=0), b.max(axis=0)
    a, be = tool.ahead + eps_len, tool.behind + eps_len
    grow = max(tool.tan, tool.tan2, 0.0) * max(a, be) * max(tool.miter_max, 1.0) + eps_len * max(tool.miter_max, 1.0)
    lo, hi = lo - grow, hi + grow
    base = geo.box_corners([(lo[0], lo[1], lo[2], hi[0], hi[1], hi[2])])
    f = np.asarray(tool.forward, dtype=np.float64)
    return np.concatenate([base + f * a, base - f * be])


def _renderer(ctx):
    import shiboken6
    key = shiboken6.getCppPointer(ctx)[0]
    r = _renderers.get(key)
    if r is None:
        from hybriddesign.gui import gpu_gl
        try:
            r = _Renderer(ctx)
        except gpu_gl.Unavailable as exc:
            _refuse(str(exc))
            return None
        except Exception as exc:
            _refuse("%s: %s" % (type(exc).__name__, exc))
            return None
        _renderers[key] = r
        _capability["ok"] = True
        try:
            from PySide6.QtCore import Qt
            ctx.aboutToBeDestroyed.connect(lambda key=key: _context_dying(key), Qt.DirectConnection)
        except Exception:
            pass
    return r


def _context_dying(key):
    r = _renderers.pop(key, None)
    EDGE_CLIP._ctx = None
    if r is not None:
        _orphans.append(r)


def release_orphans(ctx=None):
    if not _orphans:
        return
    try:
        import shiboken6
        from PySide6.QtGui import QOffscreenSurface, QOpenGLContext
        if ctx is not None:
            share = shiboken6.getCppPointer(ctx.shareGroup())[0] if ctx.shareGroup() is not None else None
            for r in [r for r in _orphans if r.share == share]:
                _orphans.remove(r)
                r.gl = r.G.GL(ctx)
                r.release(shared_only=True)
            return
        glob = QOpenGLContext.globalShareContext()
        if glob is None:
            return
        share = shiboken6.getCppPointer(glob.shareGroup())[0] if glob.shareGroup() is not None else None
        mine = [r for r in _orphans if r.share == share]
        if not mine:
            return
        current = QOpenGLContext.currentContext()
        surface_before = current.surface() if current is not None else None
        surf = QOffscreenSurface()
        surf.setFormat(glob.format())
        surf.create()
        try:
            if glob.makeCurrent(surf):
                from hybriddesign.gui import gpu_gl
                gl = gpu_gl.GL(glob)
                for r in mine:
                    _orphans.remove(r)
                    r.gl = gl
                    r.release(shared_only=True)
                glob.doneCurrent()
        finally:
            if current is not None and surface_before is not None:
                current.makeCurrent(surface_before)
            surf.destroy()
    except Exception as exc:
        App.Console.PrintLog("[HD] GPU preview: GL objects of a closed view not released (%s)\n" % exc)


def _release(r):
    try:
        import shiboken6
        from PySide6.QtGui import QOffscreenSurface, QOpenGLContext
        ctx = r.ctx
        if not shiboken6.isValid(ctx):
            _orphans.append(r)
            return
        current = QOpenGLContext.currentContext()
        if current is not None and current is ctx:
            r.release()
            return
        surface_before = current.surface() if current is not None else None
        surf = QOffscreenSurface()
        surf.setFormat(ctx.format())
        surf.create()
        try:
            if ctx.makeCurrent(surf):
                r.release()
                ctx.doneCurrent()
        finally:
            if current is not None and surface_before is not None:
                current.makeCurrent(surface_before)
            surf.destroy()
    except Exception as exc:
        App.Console.PrintLog("[HD] GPU preview: GL objects not released (%s)\n" % exc)


def release_all():
    EDGE_CLIP._ctx = None
    for key in list(_renderers):
        r = _renderers.pop(key)
        _release(r)
    release_orphans()


class EdgeClip(object):
    def __init__(self):
        self.preview = None
        self.frame_inv = None
        self.calls = 0
        self._stack = []
        self._ctx = None

    def nodes(self):
        from pivy import coin
        bind = coin.SoCallback()
        bind.setName("HDGpuEdgeBind")
        bind.setCallback(self._bind)
        unbind = coin.SoCallback()
        unbind.setName("HDGpuEdgeUnbind")
        unbind.setCallback(self._unbind)
        return bind, unbind

    def _bind(self, _data, action):
        from pivy import coin
        if not _is_gl(action):
            return
        state = action.getState()
        try:
            coin.SoCacheElement.invalidate(state)
        except Exception:
            pass
        r = None
        saved = None
        try:
            pv = self.preview
            scene = pv.scene if pv is not None and pv.active else None
            if scene is not None and scene.tool is not None and scene.tool.outline is not None \
                    and _ours(action):
                from PySide6.QtGui import QOpenGLContext
                ctx = QOpenGLContext.currentContext()
                cached = self._ctx
                if cached is not None and cached[0] is ctx:
                    r = cached[1]
                else:
                    r = _renderer(ctx) if ctx is not None else None
                    self._ctx = (ctx, r) if r is not None else None
                if r is not None:
                    import numpy as np
                    model = np.array(coin.SoModelMatrixElement.get(state).getValue(), dtype=np.float64).T
                    m = model if self.frame_inv is None else self.frame_inv @ model
                    saved = r.edge_bind(scene, m)
        except Exception as exc:
            STATS["errors"] += 1
            if STATS["errors"] <= 3:
                App.Console.PrintLog("[HD] GPU preview: edges not cut (%s: %s)\n" % (type(exc).__name__, exc))
            saved = None
        self._stack.append((r, saved))
        self.calls += 1

    def _unbind(self, _data, action):
        if not _is_gl(action):
            return
        if not self._stack:
            return
        r, saved = self._stack.pop()
        if r is not None and saved is not None:
            try:
                r.edge_unbind(saved)
            except Exception:
                pass


EDGE_CLIP = EdgeClip()


def _colours():
    try:
        from hybriddesign.gui import realistic
        return realistic._pass_colours()
    except Exception:
        return (0.88, 0.88, 0.05), (0.11, 0.68, 0.11)


def highlights(instances):
    try:
        import FreeCADGui as Gui
    except Exception:
        return []
    pre_rgb, sel_rgb = _colours()
    items = []
    try:
        pre = Gui.Selection.getPreselection()
        if pre is not None and pre.ObjectName:
            items.append((pre.DocumentName, pre.ObjectName, list(pre.SubElementNames) or [""], pre_rgb))
    except Exception:
        pass
    try:
        for s in Gui.Selection.getSelectionEx("", 0):
            items.append((s.DocumentName, s.ObjectName, list(s.SubElementNames) or [""], sel_rgb))
    except Exception:
        pass
    out = []
    places = [(k, i) for k, i in enumerate(instances) if i.ident and i.ident[0] == "occ"]
    bodies = [(k, i) for k, i in enumerate(instances) if i.ident and i.ident[0] == "body"]
    for doc, obj, subs, rgb in items:
        for sub in subs:
            found = False
            for group in (places, bodies):
                for k, inst in group:
                    face = inst.face_of(doc, obj, sub)
                    if face is not None:
                        out.append((k, face, rgb))
                        found = True
                if found:
                    break

    return sorted(out, key=lambda o: o[2] == pre_rgb)


def scene_planes(view):
    out = []
    if view is None:
        return out
    try:
        from pivy import coin
        clip = coin.SoClipPlane.getClassTypeId()
        group = coin.SoGroup.getClassTypeId()
        switch = coin.SoSwitch.getClassTypeId()
        sg = view.getSceneGraph()

        def visit(node, depth):
            if node.isOfType(clip):
                node = coin.cast(node, "SoClipPlane")
                if node.on.getValue():
                    plane = node.plane.getValue()
                    n = plane.getNormal().getValue()
                    out.append((n[0], n[1], n[2], -plane.getDistanceFromOrigin()))
                return
            if depth >= 2 or not node.isOfType(group) or node.isOfType(switch):
                return
            g = coin.cast(node, "SoGroup")
            for k in range(g.getNumChildren()):
                visit(g.getChild(k), depth + 1)

        visit(sg, 0)
    except Exception:
        return out
    return out


class Overlay(object):
    def __init__(self, owner):
        from pivy import coin
        self.owner = owner
        self.node = coin.SoSeparator()
        self.node.setName(NODE_NAME)
        self.node.renderCaching = coin.SoSeparator.OFF
        self.node.boundingBoxCaching = coin.SoSeparator.OFF
        self.node.renderCulling = coin.SoSeparator.OFF
        self.callback = coin.SoCallback()
        self.callback.setCallback(self._render)
        self.node.addChild(self.callback)

    def touch(self):
        try:
            self.callback.touch()
        except Exception:
            pass

    def _render(self, _data, action):
        from pivy import coin
        ra = _gl_render(action)
        if ra is None:
            return
        state = action.getState()
        try:
            coin.SoCacheElement.invalidate(state)
        except Exception:
            pass
        if ra.isRenderingDelayedPaths() or ra.isRenderingTranspPaths():
            return
        scene = self.owner.scene
        if scene is None or not self.owner.active:
            return
        head = _head(action)
        if head is None or head != HIDE.head:
            return
        addr = _addr_of(action)
        if addr != HIDE.action:
            HIDE.action = addr
            self.touch()
        try:
            from PySide6.QtGui import QOpenGLContext
            ctx = QOpenGLContext.currentContext()
            if ctx is None:
                return
            release_orphans(ctx)
            r = _renderer(ctx)
            if r is None:
                self.owner.fallback()
                return
            r.edge_frame_end()
            import numpy as np
            model = np.array(coin.SoModelMatrixElement.get(state).getValue(), dtype=np.float64)
            view = np.array(coin.SoViewingMatrixElement.get(state).getValue(), dtype=np.float64)
            proj = np.array(coin.SoProjectionMatrixElement.get(state).getValue(), dtype=np.float64)
            look = 0
            try:
                from hybriddesign.gui import realistic
                look = 1 if realistic.active() else 0
            except Exception:
                pass
            hi = highlights(scene.instances)
            t0 = time.perf_counter()
            info = r.draw(scene, model, view, proj, look=look, highlights=hi, finish=self.owner.finish,
                          world_planes=scene_planes(self.owner.view))
            ms = (time.perf_counter() - t0) * 1000.0
            STATS["frames"] += 1
            STATS["ms_last"] = round(ms, 3)
            STATS["layers_last"] = info.get("layers", 0)
            STATS["unresolved_last"] = info.get("unresolved", False)
            STATS["rect_last"] = info.get("rect")
            STATS["highlights_last"] = len(hi)
            self.owner.drawn(info, ms, scene)
        except Exception as exc:
            STATS["errors"] += 1
            if STATS["errors"] <= 3:
                App.Console.PrintLog("[HD] GPU preview: frame failed (%s: %s)\n" % (type(exc).__name__, exc))
            self.owner.fallback()


class Preview(object):
    def __init__(self):
        self.scene = None
        self.active = False
        self.failed = False
        self.overlay = None
        self.hider = Hider()
        self.finish = False
        self.frames = []
        self.problem = ""
        self.on_fallback = None
        self.on_change = None
        self._version = 0
        self.unresolved = False
        self.view = None

    def usable(self):
        return enabled() and available() and not self.failed and _drawable_platform()

    def node(self):
        if self.overlay is None:
            self.overlay = Overlay(self)
        return self.overlay.node

    def set(self, instances, tool, op, eps_len, hide, frame=None, view=None):
        if isinstance(hide, dict):
            self.hide_by_key = dict((k, list(v)) for k, v in hide.items())
            hide = [e for entries in self.hide_by_key.values() for e in entries]
        else:
            self.hide_by_key = None
        if not self.usable():
            return False
        import numpy as np
        head = action = None
        try:
            rm = view.getViewer().getSoRenderManager() if view is not None else None
            head = int(rm.getSceneGraph().this)
            action = _addr_of(rm.getGLRenderAction())
        except Exception:
            head = None
        if head is None:
            return False
        self.view = view
        HIDE.head = head
        HIDE.action = action
        EDGE_CLIP.preview = self
        EDGE_CLIP.frame_inv = None if frame is None else np.linalg.inv(np.asarray(frame, dtype=np.float64))
        self._version += 1
        self.scene = Scene(instances, tool, op, eps_len)
        self.scene.version = self._version
        self.hider.apply(hide)
        self.active = True
        self.redraw()
        return True

    def drop(self, keys):
        if self.scene is None:
            return 0
        keys = set(tuple(k) for k in keys)
        kept = [i for i in self.scene.instances if tuple(i.mesh.key) not in keys]
        gone = len(self.scene.instances) - len(kept)
        hide_by_key = getattr(self, "hide_by_key", None)
        if hide_by_key is not None:
            for k in keys:
                hide_by_key.pop(k, None)
        if not any(i.target for i in kept):
            self.clear()
            return gone
        if gone == 0:
            return 0
        old = self.scene
        self._version += 1
        self.scene = Scene(kept, old.tool, old.op, old.eps_len)
        self.scene.version = self._version
        self.scene.edge_rgba = old.edge_rgba
        if hide_by_key is not None:
            self.hider.apply([e for entries in hide_by_key.values() for e in entries])
        self.redraw()
        return gone

    def rebind(self, old_key, matrix, new_key, hide_entries, replace=False):
        import copy
        import numpy as np
        if self.scene is None:
            return 0
        matrix = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
        moved = 0
        out = []
        clones = {}
        for inst in self.scene.instances:
            if tuple(inst.mesh.key) == tuple(old_key) and np.allclose(inst.matrix, matrix, atol=1e-7):
                mesh = clones.get(id(inst.mesh))
                if mesh is None:
                    mesh = copy.copy(inst.mesh)
                    mesh.key = tuple(new_key)
                    clones[id(inst.mesh)] = mesh
                twin = copy.copy(inst)
                twin.mesh = mesh
                out.append(twin)
                moved += 1
            else:
                out.append(inst)
        if not moved:
            return 0
        old = self.scene
        self._version += 1
        self.scene = Scene(out, old.tool, old.op, old.eps_len)
        self.scene.version = self._version
        self.scene.edge_rgba = old.edge_rgba
        if getattr(self, "hide_by_key", None) is not None:
            if replace:
                self.hide_by_key[tuple(new_key)] = list(hide_entries or [])
            else:
                self.hide_by_key.setdefault(tuple(new_key), []).extend(hide_entries or [])
            self.hider.apply([e for entries in self.hide_by_key.values() for e in entries])
        self.redraw()
        return moved

    def keys(self):
        if self.scene is None:
            return set()
        return set(tuple(i.mesh.key) for i in self.scene.instances if i.target)

    def span(self, ahead, behind, forward=None):
        if self.scene is None or self.scene.tool is None:
            return False
        tool = self.scene.tool
        if forward is not None and tuple(round(float(v), 12) for v in forward) != \
                tuple(round(v, 12) for v in tool.forward):
            return False
        self._version += 1
        tool.ahead, tool.behind = float(ahead), float(behind)
        self.scene.version = self._version
        self.redraw()
        return True

    def walls(self, tool_walls, span_key):
        if self.scene is None or self.scene.tool is None or tool_walls is None:
            return False
        tool = self.scene.tool
        if tool.span_key() != span_key:
            return False
        tool.walls = (span_key,) + tuple(tool_walls)
        self._version += 1
        self.scene.version = self._version
        self.redraw()
        return True

    def redraw(self):
        if self.overlay is not None:
            self.overlay.touch()

    def drawn(self, info, ms, scene):
        unresolved = bool(info.get("unresolved"))
        if unresolved != self.unresolved:
            self.unresolved = unresolved
            cb = self.on_change
            if cb is not None:
                from PySide import QtCore
                QtCore.QTimer.singleShot(0, cb)
        self.frames.append((time.perf_counter(), scene.version, ms, info.get("layers", 0)))
        if len(self.frames) > 400:
            del self.frames[:200]

    def fallback(self):
        if self.failed:
            return
        self.failed = True
        STATS["fallback"] += 1
        self.clear()
        cb = self.on_fallback
        if cb is not None:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, cb)

    def clear(self):
        self.active = False
        self.scene = None
        self.hider.restore()
        HIDE.head = None
        HIDE.action = None
        if EDGE_CLIP.preview is self:
            EDGE_CLIP.preview = None
        EDGE_CLIP._ctx = None

    def release_gl(self):
        release_all()
