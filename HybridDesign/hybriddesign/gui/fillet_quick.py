# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The Fillet panel's quick ghost: the rolling ball's surface, drawn at once while the radius changes."""
import time

ARC_SEGMENTS = 8
CURVED_SAMPLES = 24
SECTION_EVERY = 6
BOUNDARY_POINTS = 12
KNIFE = 1e-6
SMOOTH = 1e-6
SLICE_MS = 25.0
NAME = "HD_FilletQuick"
TRANSPARENCY = 0.6
LINE_PX = 2.0
DIM_COLOR = (0.62, 0.62, 0.62)
DIM_TRANSPARENCY = 0.85
DIM_PATTERN = 0x0F0F
LIVE, DIM = "live", "dim"


def _np():
    import numpy
    return numpy


def solve(points, n1, n2, convex, radius, segments=ARC_SEGMENTS):
    np = _np()
    sign = np.where(np.asarray(convex, dtype=bool), 1.0, -1.0)
    radius = np.asarray(radius, dtype=float)
    cos = np.clip(np.einsum("ij,ij->i", n1, n2), -1.0, 1.0)
    denom = 1.0 + cos
    theta = np.arccos(cos)
    sin = np.sin(theta)
    ok = (denom > KNIFE) & (sin > SMOOTH)
    safe_denom = np.where(ok, denom, 1.0)
    safe_sin = np.where(ok, sin, 1.0)
    centre = points - ((sign * radius / safe_denom)[:, None]) * (n1 + n2)
    a = sign[:, None] * n1
    b = sign[:, None] * n2
    w = np.linspace(0.0, 1.0, segments + 1)
    wa = np.sin(np.outer(theta, 1.0 - w)) / safe_sin[:, None]
    wb = np.sin(np.outer(theta, w)) / safe_sin[:, None]
    dirs = wa[:, :, None] * a[:, None, :] + wb[:, :, None] * b[:, None, :]
    grid = centre[:, None, :] + radius[:, None, None] * dirs
    return grid, ok


def solve_chamfer(points, n1, n2, convex, size, segments=ARC_SEGMENTS):
    np = _np()
    sign = np.where(np.asarray(convex, dtype=bool), 1.0, -1.0)
    size = np.asarray(size, dtype=float)
    cos = np.clip(np.einsum("ij,ij->i", n1, n2), -1.0, 1.0)
    across1 = n2 - cos[:, None] * n1
    across2 = n1 - cos[:, None] * n2
    len1 = np.linalg.norm(across1, axis=1)
    len2 = np.linalg.norm(across2, axis=1)
    ok = (1.0 + cos > KNIFE) & (len1 > SMOOTH) & (len2 > SMOOTH)
    e1 = -sign[:, None] * across1 / np.where(ok, len1, 1.0)[:, None]
    e2 = -sign[:, None] * across2 / np.where(ok, len2, 1.0)[:, None]
    c1 = points + size[:, None] * e1
    c2 = points + size[:, None] * e2
    w = np.linspace(0.0, 1.0, segments + 1)
    grid = c1[:, None, :] + w[None, :, None] * (c2 - c1)[:, None, :]
    return grid, ok


def distance_to_polyline(points, line):
    np = _np()
    if len(line) == 1:
        return np.linalg.norm(points - line[0], axis=1)
    a, b = line[:-1], line[1:]
    ab = b - a
    length2 = np.maximum(np.einsum("ij,ij->i", ab, ab), 1e-300)
    aq = points[:, None, :] - a[None, :, :]
    t = np.clip(np.einsum("kij,ij->ki", aq, ab) / length2[None, :], 0.0, 1.0)
    nearest = a[None, :, :] + t[:, :, None] * ab[None, :, :]
    return np.linalg.norm(points[:, None, :] - nearest, axis=2).min(axis=1)


class Sample(object):
    __slots__ = ("index", "points", "n1", "n2", "convex", "closed", "widths", "why")

    def __init__(self, index):
        self.index = index
        self.points = self.n1 = self.n2 = None
        self.convex = True
        self.closed = False
        self.widths = (float("inf"), float("inf"))
        self.why = ""

    @property
    def ok(self):
        return self.points is not None


def _is(geometry, name):
    return type(geometry).__name__ == name


class Sampler(object):
    def __init__(self, shape):
        self.shape = shape
        self.edges = shape.Edges
        self.faces = None
        self.by_edge = None
        self.samples = {}
        self.bounds = {}
        self.ms = 0.0

    def same(self, shape):
        try:
            return shape is self.shape or bool(shape.isSame(self.shape))
        except Exception:
            return False

    def _map(self):
        faces = self.shape.Faces
        by = {}
        for position, face in enumerate(faces):
            for edge in face.Edges:
                by.setdefault(edge.hashCode(), []).append((position, edge))
        self.faces, self.by_edge = faces, by

    def faces_of(self, edge):
        if self.by_edge is None:
            self._map()
        return [(position, held) for position, held in self.by_edge.get(edge.hashCode(), ()) if held.isSame(edge)]

    def sample(self, index):
        found = self.samples.get(index)
        if found is None:
            started = time.perf_counter()
            found = Sample(index)
            try:
                self._read(found)
            except Exception as exc:
                found.points = None
                found.why = str(exc) or type(exc).__name__
            self.samples[index] = found
            self.ms += (time.perf_counter() - started) * 1000.0
        return found

    def _read(self, out):
        import FreeCAD as App
        np = _np()
        edge = self.edges[out.index - 1]
        pairs = self.faces_of(edge)
        if len(pairs) != 2 or pairs[0][0] == pairs[1][0]:
            raise ValueError("%s is not between two faces" % ("Edge%d" % out.index))
        (f1, held1), (f2, held2) = pairs
        face1, face2 = self.faces[f1], self.faces[f2]
        surface1, surface2 = face1.Surface, face2.Surface
        plane1, plane2 = _is(surface1, "Plane"), _is(surface2, "Plane")
        first, last = edge.FirstParameter, edge.LastParameter
        try:
            line = _is(edge.Curve, "Line")
        except Exception:
            line = False
        count = 2 if (line and plane1 and plane2) else CURVED_SAMPLES
        params = [first + (last - first) * i / float(count - 1) for i in range(count)]
        points = [edge.valueAt(t) for t in params]

        def normals(face, surface, plane):
            if plane:
                u, v = surface.parameter(points[0])
                n = App.Vector(face.normalAt(u, v))
                n.normalize()
                return [n] * len(points)
            out_n = []
            for p in points:
                u, v = surface.parameter(p)
                n = App.Vector(face.normalAt(u, v))
                n.normalize()
                out_n.append(n)
            return out_n

        n1 = normals(face1, surface1, plane1)
        n2 = normals(face2, surface2, plane2)

        middle = (first + last) / 2.0
        at = edge.valueAt(middle)
        u, v = surface1.parameter(at)
        m1 = App.Vector(face1.normalAt(u, v))
        u, v = surface2.parameter(at)
        m2 = App.Vector(face2.normalAt(u, v))
        t1 = App.Vector(held1.tangentAt(middle))
        if held1.Orientation == "Reversed":
            t1 = t1 * -1.0
        d1 = m1.cross(t1)
        if d1.Length < 1e-12:
            raise ValueError("no direction into the face at Edge%d" % out.index)
        lean = d1.dot(m2) / (d1.Length * max(m2.Length, 1e-12))
        if abs(lean) < SMOOTH:
            raise ValueError("the faces at Edge%d meet smoothly" % out.index)
        out.convex = lean < 0.0
        out.closed = bool(edge.isClosed())
        out.points = np.array([(p.x, p.y, p.z) for p in points], dtype=float)
        out.n1 = np.array([(n.x, n.y, n.z) for n in n1], dtype=float)
        out.n2 = np.array([(n.x, n.y, n.z) for n in n2], dtype=float)
        out.widths = (self._width(f1, edge, out.points), self._width(f2, edge, out.points))

    def _boundary(self, position):
        found = self.bounds.get(position)
        if found is None:
            np = _np()
            found = []
            for edge in self.faces[position].Edges:
                try:
                    if edge.Length > 1e-9:
                        pts = edge.discretize(Number=BOUNDARY_POINTS)
                    else:
                        pts = [v.Point for v in edge.Vertexes]
                except Exception:
                    continue
                if not pts:
                    continue
                found.append((edge, set(v.hashCode() for v in edge.Vertexes),
                              np.array([(p.x, p.y, p.z) for p in pts], dtype=float)))
            self.bounds[position] = found
        return found

    def _width(self, position, edge, line):
        np = _np()
        ends = set(v.hashCode() for v in edge.Vertexes)
        others = [pts for held, verts, pts in self._boundary(position) if not (verts & ends) and not held.isSame(edge)]
        if not others:
            return float("inf")
        return float(distance_to_polyline(np.concatenate(others), line).min())


class _Group(object):
    def __init__(self, op):
        from pivy import coin
        self.op = op
        self.root = coin.SoSeparator()
        self.material = coin.SoMaterial()
        self.root.addChild(self.material)
        self.coords = coin.SoCoordinate3()
        self.root.addChild(self.coords)
        self.faces = coin.SoIndexedFaceSet()
        self.root.addChild(self.faces)
        lines = coin.SoSeparator()
        self.line_material = coin.SoMaterial()
        lines.addChild(self.line_material)
        self.style = coin.SoDrawStyle()
        self.style.lineWidth.setValue(LINE_PX)
        lines.addChild(self.style)
        self.lines = coin.SoIndexedLineSet()
        lines.addChild(self.lines)
        self.root.addChild(lines)
        self.rows = []
        self.count = 0
        self.points = None

    def paint(self, state):
        from hybriddesign.gui import preview
        color = preview.COLORS.get(self.op, preview.COLORS["neutral"]) if state == LIVE else DIM_COLOR
        self.material.diffuseColor.setValue(*color)
        self.material.emissiveColor.setValue(color[0] * 0.35, color[1] * 0.35, color[2] * 0.35)
        self.material.transparency.setValue(TRANSPARENCY if state == LIVE else DIM_TRANSPARENCY)
        self.line_material.diffuseColor.setValue(*color)
        self.line_material.emissiveColor.setValue(*color)
        self.line_material.transparency.setValue(0.0 if state == LIVE else 0.4)
        self.style.linePattern.setValue(0xFFFF if state == LIVE else DIM_PATTERN)

    def structure(self, rows, segments=ARC_SEGMENTS):
        self.rows = []
        start = 0
        for sample in rows:
            self.rows.append((sample, start))
            start += len(sample.points)
        self.count = start
        m = segments
        faces, lines = [], []
        corner = self.count * (m + 1)

        def grid(g, j):
            return g * (m + 1) + j

        for sample, first in self.rows:
            n = len(sample.points)
            for i in range(n - 1):
                a, b = first + i, first + i + 1
                for j in range(m):
                    faces += [grid(a, j), grid(b, j), grid(b, j + 1), grid(a, j + 1), -1]
                faces += [corner + a, corner + b, grid(b, 0), grid(a, 0), -1]
                faces += [corner + a, grid(a, m), grid(b, m), corner + b, -1]
            if not sample.closed:
                for g in (first, first + n - 1):
                    for j in range(m):
                        faces += [corner + g, grid(g, j), grid(g, j + 1), -1]
            lines += [grid(first + i, 0) for i in range(n)] + [-1]
            lines += [grid(first + i, m) for i in range(n)] + [-1]
            sections = sorted(set([0, n - 1] + list(range(0, n, SECTION_EVERY))))
            for i in sections:
                lines += [grid(first + i, j) for j in range(m + 1)] + [-1]
        _set_ints(self.faces.coordIndex, faces)
        _set_ints(self.lines.coordIndex, lines)

    def update(self, radii, segments=ARC_SEGMENTS, chamfer=False):
        np = _np()
        if not self.rows:
            _set_points(self.coords.point, np.zeros((0, 3)))
            self.points = None
            return False, False
        points = np.concatenate([s.points for s, _f in self.rows])
        n1 = np.concatenate([s.n1 for s, _f in self.rows])
        n2 = np.concatenate([s.n2 for s, _f in self.rows])
        convex = np.concatenate([np.full(len(s.points), s.convex) for s, _f in self.rows])
        radius = np.concatenate([np.full(len(s.points), float(radii[s.index])) for s, _f in self.rows])
        grid, ok = (solve_chamfer if chamfer else solve)(points, n1, n2, convex, radius, segments)
        self.points = grid
        _set_points(self.coords.point, np.concatenate([grid.reshape(-1, 3), points]))
        wide = False
        for sample, first in self.rows:
            n = len(sample.points)
            back1 = np.linalg.norm(grid[first:first + n, 0, :] - sample.points, axis=1).max()
            back2 = np.linalg.norm(grid[first:first + n, segments, :] - sample.points, axis=1).max()
            if back1 >= sample.widths[0] - 1e-7 or back2 >= sample.widths[1] - 1e-7:
                wide = True
        return wide, not bool(ok.all())


def _set_points(field, array):
    np = _np()
    data = np.ascontiguousarray(array, dtype=np.float32)
    count = int(data.shape[0])
    if count:
        try:
            field.setValues(0, count, data)
        except Exception:
            field.setValues(0, count, data.tolist())
    field.setNum(count)


def _set_ints(field, values):
    if values:
        field.setValues(0, len(values), values)
    field.setNum(len(values))


class QuickGhost(object):
    def __init__(self, chamfer=False):
        self.chamfer = bool(chamfer)
        self.root = None
        self.scene = None
        self.sampler = None
        self.groups = {}
        self.layout = None
        self.state = None
        self.why = ""
        self.wide = False
        self.pending = 0
        self.sample_ms = 0.0
        self.solve_ms = 0.0
        self.total_ms = 0.0

    def _build(self):
        from pivy import coin
        root = coin.SoSeparator()
        root.setName(NAME)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        root.addChild(pick)
        hints = coin.SoShapeHints()
        hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
        hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
        hints.creaseAngle.setValue(0.6)
        root.addChild(hints)
        self.frame = coin.SoTransform()
        root.addChild(self.frame)
        self.world = coin.SoTransform()
        root.addChild(self.world)
        self.switch = coin.SoSwitch()
        self.switch.whichChild = -1
        content = coin.SoSeparator()
        self.switch.addChild(content)
        root.addChild(self.switch)
        for op in ("cut", "join"):
            group = _Group(op)
            content.addChild(group.root)
            self.groups[op] = group
        self.root = root

    @staticmethod
    def _place(node, placement):
        import FreeCAD as App
        plc = App.Placement(placement) if placement is not None else App.Placement()
        q = plc.Rotation.Q
        node.translation.setValue(plc.Base.x, plc.Base.y, plc.Base.z)
        node.rotation.setValue(q[0], q[1], q[2], q[3])

    def _attach(self, view):
        scene = view.getSceneGraph()
        if self.scene is not None and self.scene is not scene:
            self._detach()
        if scene.findChild(self.root) < 0:
            scene.addChild(self.root)
        self.scene = scene

    def _detach(self):
        if self.scene is not None and self.root is not None:
            try:
                index = self.scene.findChild(self.root)
                if index >= 0:
                    self.scene.removeChild(index)
            except Exception:
                pass
        self.scene = None

    def show(self, view, frame, world, shape, edges, refused=False, through=False, deadline=None):
        started = time.perf_counter()
        if self.root is None:
            self._build()
        if self.sampler is None or not self.sampler.same(shape):
            self.sampler = Sampler(shape)
            self.layout = None
        read_before = self.sampler.ms
        rows, unreadable, left = [], False, 0
        for index, _radius in edges:
            if index not in self.sampler.samples and deadline is not None and time.perf_counter() > deadline:
                left += 1
                continue
            sample = self.sampler.sample(index)
            if sample.ok:
                rows.append(sample)
            else:
                unreadable = True
        self.pending = left
        layout = tuple((s.index, len(s.points), s.convex, s.closed) for s in rows)
        if layout != self.layout:
            for op, group in self.groups.items():
                group.structure([s for s in rows if s.convex == (op == "cut")])
            self.layout = layout
        solving = time.perf_counter()
        radii = dict(edges)
        wide = knife = False
        for group in self.groups.values():
            w, k = group.update(radii, chamfer=self.chamfer)
            wide, knife = wide or w, knife or k
        self.wide = wide
        if through:
            wide = False
        self.why = ("refused" if refused else "wide" if wide else "knife" if knife
                    else "unreadable" if unreadable else "")
        state = DIM if self.why else LIVE
        if state != self.state:
            for group in self.groups.values():
                group.paint(state)
        self.state = state
        self._place(self.frame, frame)
        self._place(self.world, world)
        self._attach(view)
        if self.switch.whichChild.getValue() != 0:
            self.switch.whichChild = 0
        self.sample_ms = self.sampler.ms - read_before
        self.solve_ms = (time.perf_counter() - solving) * 1000.0
        self.total_ms = (time.perf_counter() - started) * 1000.0
        return left == 0

    def hide(self):
        if self.root is not None and self.switch.whichChild.getValue() != -1:
            self.switch.whichChild = -1
        self.state = None

    def close(self):
        self.hide()
        self._detach()
        self.sampler = None
        self.layout = None

    def shown(self):
        return (self.root is not None and self.scene is not None and self.scene.findChild(self.root) >= 0
                and self.switch.whichChild.getValue() == 0)

    def surface_points(self, op=None):
        np = _np()
        found = [g.points.reshape(-1, 3) for name, g in self.groups.items()
                 if g.points is not None and (op is None or name == op)]
        return np.concatenate(found) if found else np.zeros((0, 3))

    def drawn_points(self):
        return {op: int(g.coords.point.getNum()) for op, g in self.groups.items()}

    def rgb(self, op):
        try:
            return tuple(round(float(c), 6) for c in self.groups[op].material.diffuseColor[0].getValue())
        except Exception:
            return None
