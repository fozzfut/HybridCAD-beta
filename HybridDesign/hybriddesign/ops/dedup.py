# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Solids of an import that are the same design become App::Link copies of ONE body."""
import hashlib
import math
import os
import sys
import time

import FreeCAD as App

from hybriddesign import log
from hybriddesign.ops import context

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "ImportDedup"
TOL = 1e-6
MARK = "HD_DedupCopy"
VENDOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor")


NATIVE_TKBREP = {"e913ec3f2a662ce95b92af3db4fe77cf"}


def default_on():
    return _native_available()


def enabled():
    return App.ParamGet(PARAM).GetBool(KEY, default_on())


def set_enabled(on):
    App.ParamGet(PARAM).SetBool(KEY, bool(on))


def stored():
    grp = App.ParamGet(PARAM)
    return grp.GetBool(KEY, False) if KEY in grp.GetBools() else None


def restore(value):
    grp = App.ParamGet(PARAM)
    if value is None:
        grp.RemBool(KEY)
    else:
        grp.SetBool(KEY, bool(value))


_native = [None, None]


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def native():
    if _native[0] is None:
        _native[0], _native[1] = False, ""
        try:
            folder = os.path.join(VENDOR, "fc263")
            if sys.version_info[:2] != (3, 14):
                _native[1] = "Python %d.%d, the module is built for 3.14" % sys.version_info[:2]
            elif not os.path.isfile(os.path.join(folder, "hd_bgdedup.pyd")):
                _native[1] = "no hd_bgdedup.pyd"
            else:
                dll = os.path.join(App.getHomePath(), "bin", "TKBRep.dll")
                digest = _md5(dll) if os.path.isfile(dll) else ""
                if digest not in NATIVE_TKBREP:
                    _native[1] = "TKBRep.dll %s is not a build the module was compiled for" % (digest[:8] or "missing")
                else:
                    if folder not in sys.path:
                        sys.path.insert(0, folder)
                    import hd_bgdedup
                    _native[0] = hd_bgdedup
        except Exception as exc:
            _native[0], _native[1] = False, "the module did not load: %s" % exc
    return _native[0] or None


def _native_available():
    return native() is not None


def native_why():
    native()
    return _native[1]


def _q(value):
    return int(round(float(value) * 1e6))


def _surface_label(surface):
    name = type(surface).__name__
    out = [name]
    for attr in ("Radius", "SemiAngle", "MajorRadius", "MinorRadius"):
        if hasattr(surface, attr):
            try:
                out.append(_q(getattr(surface, attr)))
            except Exception:
                pass
    if name == "BSplineSurface":
        out += [surface.UDegree, surface.VDegree, surface.NbUPoles, surface.NbVPoles, surface.isURational(),
                surface.isVRational(), surface.isUPeriodic(), surface.isVPeriodic()]
        out += [_q(k) for k in surface.getUKnots()] + list(surface.getUMultiplicities())
        out += [_q(k) for k in surface.getVKnots()] + list(surface.getVMultiplicities())
        if surface.isURational() or surface.isVRational():
            out += [_q(w) for row in surface.getWeights() for w in row]
    return hash(tuple(out))


def _curve_label(edge):
    if edge.Degenerated:
        return hash(("degenerated",))
    curve = edge.Curve
    name = type(curve).__name__
    out = [name, _q(edge.LastParameter - edge.FirstParameter)]
    for attr in ("Radius", "MajorRadius", "MinorRadius"):
        if hasattr(curve, attr):
            try:
                out.append(_q(getattr(curve, attr)))
            except Exception:
                pass
    if name == "BSplineCurve":
        out += [curve.Degree, curve.NbPoles, curve.isRational(), curve.isPeriodic()]
        out += [_q(k) for k in curve.getKnots()] + list(curve.getMultiplicities())
    return hash(tuple(out))


class _Item(object):
    def __init__(self, shape):
        self.ok, self.why = False, ""
        self.world = App.Placement(shape.Placement)
        self.source = shape
        local = self.fresh()
        self.props = None
        faces, edges, verts = local.Faces, local.Edges, local.Vertexes
        self.nf, self.ne, self.nv = len(faces), len(edges), len(verts)
        self.degen = [e.Degenerated for e in edges]
        if not faces:
            self.why = "no faces"
            return
        self.diag = local.BoundBox.DiagonalLength

        def index(shapes):
            table = {}
            for i, s in enumerate(shapes):
                table.setdefault(s.hashCode(), []).append((s, i))
            return table

        def find(table, s):
            for other, i in table.get(s.hashCode(), ()):
                if other.isSame(s):
                    return i
            return -1

        et, vt = index(edges), index(verts)
        self.f_edges = []
        self.e_faces = [[] for _ in edges]
        self.e_verts = []
        self.v_edges = [[] for _ in verts]
        for fi, face in enumerate(faces):
            own = []
            for e in face.Edges:
                j = find(et, e)
                if j < 0:
                    self.why = "an edge of a face is not in the solid"
                    return
                own.append(j)
                self.e_faces[j].append(fi)
            self.f_edges.append(own)
        for j, e in enumerate(edges):
            ends = sorted(set(find(vt, v) for v in e.Vertexes))
            self.e_verts.append(ends)
            for v in ends:
                if v >= 0:
                    self.v_edges[v].append(j)
        f = [hash((_surface_label(face.Surface), len(face.Wires), len(face.Edges))) for face in faces]
        e = [_curve_label(edge) for edge in edges]
        v = [hash(len(self.v_edges[i])) for i in range(len(verts))]
        for _round in range(4):
            f2 = [hash((f[i], tuple(sorted(hash((e[j], tuple(sorted(f[o] for o in self.e_faces[j] if o != i))))
                                           for j in self.f_edges[i])))) for i in range(len(faces))]
            e2 = [hash((e[j], tuple(sorted(f[o] for o in self.e_faces[j])), tuple(sorted(v[o] for o in self.e_verts[j]))))
                  for j in range(len(edges))]
            v2 = [hash((v[i], tuple(sorted(e[o] for o in self.v_edges[i])))) for i in range(len(verts))]
            f, e, v = f2, e2, v2
        self.fcol, self.ecol, self.vcol = f, e, v
        self.pts = [vx.Point for vx in verts]
        self.pcol = [hash((1, c)) for c in v]
        self.mid_edge = []
        for j, edge in enumerate(edges):
            if edge.Degenerated:
                continue
            self.pts.append(edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter)))
            self.pcol.append(hash((2, e[j])))
            self.mid_edge.append(j)
        self.sig = hash((len(local.Solids), len(local.Shells), len(faces), len(local.Wires), len(edges), len(verts),
                         tuple(sorted(f)), tuple(sorted(e)), tuple(sorted(v))))
        self.ok = True

    def fresh(self):
        local = self.source.copy(False)
        local.Placement = App.Placement()
        return local

    def topo(self):
        s = self.fresh()
        return s.Faces, s.Edges, s.Vertexes

    def mass(self):
        if self.props is None:
            s = self.fresh()
            if len(s.Solids) == 1:
                s = s.Solids[0]
            self.props = (s.Volume, s.Area, s.CenterOfMass, s.MatrixOfInertia)
        return self.props


def _jacobi4(a):
    a = [row[:] for row in a]
    v = [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]
    for _sweep in range(60):
        off = sum(a[p][q] * a[p][q] for p in range(4) for q in range(p + 1, 4))
        if off < 1e-30:
            break
        for p in range(4):
            for q in range(p + 1, 4):
                if abs(a[p][q]) < 1e-300:
                    continue
                th = 0.5 * (a[q][q] - a[p][p]) / a[p][q]
                t = (1.0 if th >= 0 else -1.0) / (abs(th) + math.sqrt(th * th + 1.0))
                c = 1.0 / math.sqrt(t * t + 1.0)
                s = t * c
                for k in range(4):
                    akp, akq = a[k][p], a[k][q]
                    a[k][p], a[k][q] = c * akp - s * akq, s * akp + c * akq
                for k in range(4):
                    apk, aqk = a[p][k], a[q][k]
                    a[p][k], a[q][k] = c * apk - s * aqk, s * apk + c * aqk
                for k in range(4):
                    vkp, vkq = v[k][p], v[k][q]
                    v[k][p], v[k][q] = c * vkp - s * vkq, s * vkp + c * vkq
    return [a[i][i] for i in range(4)], v


def _horn(a, b):
    n = float(len(a))
    ca = App.Vector(sum(p.x for p in a) / n, sum(p.y for p in a) / n, sum(p.z for p in a) / n)
    cb = App.Vector(sum(p.x for p in b) / n, sum(p.y for p in b) / n, sum(p.z for p in b) / n)
    S = [[0.0] * 3 for _ in range(3)]
    for p, q in zip(a, b):
        x, y = p - ca, q - cb
        xa, yb = (x.x, x.y, x.z), (y.x, y.y, y.z)
        for r in range(3):
            for c in range(3):
                S[r][c] += xa[r] * yb[c]
    N = [[S[0][0] + S[1][1] + S[2][2], S[1][2] - S[2][1], S[2][0] - S[0][2], S[0][1] - S[1][0]],
         [S[1][2] - S[2][1], S[0][0] - S[1][1] - S[2][2], S[0][1] + S[1][0], S[2][0] + S[0][2]],
         [S[2][0] - S[0][2], S[0][1] + S[1][0], -S[0][0] + S[1][1] - S[2][2], S[1][2] + S[2][1]],
         [S[0][1] - S[1][0], S[2][0] + S[0][2], S[1][2] + S[2][1], -S[0][0] - S[1][1] + S[2][2]]]
    w, V = _jacobi4(N)
    k = max(range(4), key=lambda i: w[i])
    q0, q1, q2, q3 = V[0][k], V[1][k], V[2][k], V[3][k]
    norm = math.sqrt(q0 * q0 + q1 * q1 + q2 * q2 + q3 * q3)
    q0, q1, q2, q3 = q0 / norm, q1 / norm, q2 / norm, q3 / norm
    R = [[q0 * q0 + q1 * q1 - q2 * q2 - q3 * q3, 2 * (q1 * q2 - q0 * q3), 2 * (q1 * q3 + q0 * q2)],
         [2 * (q2 * q1 + q0 * q3), q0 * q0 - q1 * q1 + q2 * q2 - q3 * q3, 2 * (q2 * q3 - q0 * q1)],
         [2 * (q3 * q1 - q0 * q2), 2 * (q3 * q2 + q0 * q1), q0 * q0 - q1 * q1 - q2 * q2 + q3 * q3]]
    c = (ca.x, ca.y, ca.z)
    t = [(cb.x, cb.y, cb.z)[r] - sum(R[r][j] * c[j] for j in range(3)) for r in range(3)]
    return App.Matrix(R[0][0], R[0][1], R[0][2], t[0], R[1][0], R[1][1], R[1][2], t[1],
                      R[2][0], R[2][1], R[2][2], t[2], 0, 0, 0, 1)


def _grid(points, cell):
    table = {}
    for i, p in enumerate(points):
        table.setdefault((round(p.x / cell), round(p.y / cell), round(p.z / cell)), []).append(i)
    return table


def _near(table, cell, p):
    x, y, z = round(p.x / cell), round(p.y / cell), round(p.z / cell)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for i in table.get((x + dx, y + dy, z + dz), ()):
                    yield i


def _match_all(P, M, grid, cell, T, eps):
    used = [False] * len(M.pts)
    to = []
    for i, p in enumerate(P.pts):
        q = T.multiply(p)
        hit, best = -1, eps
        for j in _near(grid, cell, q):
            if used[j] or M.pcol[j] != P.pcol[i]:
                continue
            d = (q - M.pts[j]).Length
            if d <= best:
                hit, best = j, d
        if hit < 0:
            return None
        used[hit] = True
        to.append(hit)
    return to


def _transforms(P, M, eps, limit=4):
    out = []
    if len(P.pts) != len(M.pts) or len(P.pts) < 3:
        return out
    classes = {}
    for j, c in enumerate(M.pcol):
        classes.setdefault(c, []).append(j)
    size = [len(classes.get(c, ())) for c in P.pcol]
    if 0 in size:
        return out
    order = sorted(range(len(P.pts)), key=lambda i: size[i])
    a0 = order[0]
    big = max(P.diag * 0.05, 10 * eps)
    a1, best = -1, 0.0
    for i in order[1:4096]:
        d = (P.pts[i] - P.pts[a0]).Length
        if d > big and d / math.sqrt(size[i]) > best:
            a1, best = i, d / math.sqrt(size[i])
    if a1 < 0:
        return out
    u = P.pts[a1] - P.pts[a0]
    a2, best = -1, 0.0
    for i in order[1:4096]:
        if i == a1:
            continue
        area = u.cross(P.pts[i] - P.pts[a0]).Length / u.Length
        if area > max(100 * eps, 1e-4 * P.diag) and area / math.sqrt(size[i]) > best:
            a2, best = i, area / math.sqrt(size[i])
    if a2 < 0:
        return out
    d01, d02 = (P.pts[a1] - P.pts[a0]).Length, (P.pts[a2] - P.pts[a0]).Length
    d12 = (P.pts[a2] - P.pts[a1]).Length
    cell = max(eps * 8, 1e-9)
    grid = _grid(M.pts, cell)
    tol = max(eps * 4, 1e-9)
    tried = 0
    for b0 in classes[P.pcol[a0]]:
        for b1 in classes[P.pcol[a1]]:
            if b1 == b0 or abs((M.pts[b1] - M.pts[b0]).Length - d01) > tol:
                continue
            for b2 in classes[P.pcol[a2]]:
                if b2 in (b0, b1) or abs((M.pts[b2] - M.pts[b0]).Length - d02) > tol \
                        or abs((M.pts[b2] - M.pts[b1]).Length - d12) > tol:
                    continue
                tried += 1
                if tried > 20000:
                    return out
                T = _horn([P.pts[a0], P.pts[a1], P.pts[a2]], [M.pts[b0], M.pts[b1], M.pts[b2]])
                to = _match_all(P, M, grid, cell, T, eps * 8)
                if to is None:
                    continue
                T = _horn(P.pts, [M.pts[j] for j in to])
                to = _match_all(P, M, grid, cell, T, eps)
                if to is None:
                    continue
                out.append((T, to))
                if len(out) >= limit:
                    return out
    return out


_ANALYTIC_SURFACES = ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")
_ANALYTIC_CURVES = ("Line", "LineSegment", "Circle", "ArcOfCircle", "Ellipse", "ArcOfEllipse", "Hyperbola",
                    "ArcOfHyperbola", "Parabola", "ArcOfParabola")


def _moved(geom, T):
    out = geom.copy()
    out.transform(T)
    return out


def _same_numbers(a, b, tol):
    a, b = list(a), list(b)
    return len(a) == len(b) and all(abs(float(x) - float(y)) <= tol for x, y in zip(a, b))


def _same_points(a, b, tol):
    a, b = list(a), list(b)
    return len(a) == len(b) and all((x - y).Length <= tol for x, y in zip(a, b))


def _knot_tol(knots):
    knots = list(knots)
    return 1e-9 * max(1.0, max(abs(k) for k in knots)) if knots else 1e-9


def _same_curve_data(c, other, T, tol):
    name = type(c).__name__
    if name != type(other).__name__:
        return False
    if name in _ANALYTIC_CURVES:
        return True
    try:
        if name == "BSplineCurve":
            m = _moved(c, T)
            return (m.Degree == other.Degree and m.isPeriodic() == other.isPeriodic()
                    and m.isRational() == other.isRational()
                    and list(m.getMultiplicities()) == list(other.getMultiplicities())
                    and _same_numbers(m.getKnots(), other.getKnots(), _knot_tol(other.getKnots()))
                    and _same_points(m.getPoles(), other.getPoles(), tol)
                    and (not m.isRational() or _same_numbers(m.getWeights(), other.getWeights(), 1e-9)))
        if name == "BezierCurve":
            m = _moved(c, T)
            return (m.Degree == other.Degree and _same_points(m.getPoles(), other.getPoles(), tol)
                    and _same_numbers(m.getWeights(), other.getWeights(), 1e-9))
        if name == "OffsetCurve":
            rotation = App.Matrix(T)
            rotation.move(App.Vector(0, 0, 0) - App.Vector(T.A14, T.A24, T.A34))
            return (abs(c.OffsetValue - other.OffsetValue) <= tol
                    and (rotation.multiply(c.OffsetDirection) - other.OffsetDirection).Length <= 1e-9
                    and _same_curve_data(c.BasisCurve, other.BasisCurve, T, tol)
                    and _same_samples(c.BasisCurve, other.BasisCurve, T, tol))
    except Exception:
        return False
    return False


def _same_samples(c, other, T, tol, n=8):
    try:
        a, b = c.FirstParameter, c.LastParameter
        if not (math.isfinite(a) and math.isfinite(b)):
            a, b = -100.0, 100.0
        return all((T.multiply(c.value(a + (b - a) * k / float(n))) - other.value(a + (b - a) * k / float(n))).Length
                   <= tol for k in range(n + 1))
    except Exception:
        return False


def _same_surface_data(s, other, T, tol):
    name = type(s).__name__
    if name != type(other).__name__:
        return False
    if name in _ANALYTIC_SURFACES:
        return True
    try:
        if name == "BSplineSurface":
            m = _moved(s, T)
            return (m.UDegree == other.UDegree and m.VDegree == other.VDegree
                    and m.isUPeriodic() == other.isUPeriodic() and m.isVPeriodic() == other.isVPeriodic()
                    and m.isURational() == other.isURational() and m.isVRational() == other.isVRational()
                    and list(m.getUMultiplicities()) == list(other.getUMultiplicities())
                    and list(m.getVMultiplicities()) == list(other.getVMultiplicities())
                    and _same_numbers(m.getUKnots(), other.getUKnots(), _knot_tol(other.getUKnots()))
                    and _same_numbers(m.getVKnots(), other.getVKnots(), _knot_tol(other.getVKnots()))
                    and _same_points([p for row in m.getPoles() for p in row],
                                     [p for row in other.getPoles() for p in row], tol)
                    and ((not m.isURational() and not m.isVRational())
                         or _same_numbers([w for row in m.getWeights() for w in row],
                                          [w for row in other.getWeights() for w in row], 1e-9)))
        if name == "BezierSurface":
            m = _moved(s, T)
            return (m.UDegree == other.UDegree and m.VDegree == other.VDegree
                    and _same_points([p for row in m.getPoles() for p in row],
                                     [p for row in other.getPoles() for p in row], tol)
                    and _same_numbers([w for row in m.getWeights() for w in row],
                                      [w for row in other.getWeights() for w in row], 1e-9))
        rotation = App.Matrix(T)
        rotation.move(App.Vector(0, 0, 0) - App.Vector(T.A14, T.A24, T.A34))
        if name == "SurfaceOfExtrusion":
            return ((rotation.multiply(s.Direction) - other.Direction).Length <= 1e-9
                    and _same_curve_data(s.BasisCurve, other.BasisCurve, T, tol)
                    and _same_samples(s.BasisCurve, other.BasisCurve, T, tol))
        if name == "SurfaceOfRevolution":
            return ((rotation.multiply(s.Direction) - other.Direction).Length <= 1e-9
                    and (T.multiply(s.Location) - other.Location).Length <= tol
                    and _same_curve_data(s.BasisCurve, other.BasisCurve, T, tol)
                    and _same_samples(s.BasisCurve, other.BasisCurve, T, tol))
        if name == "OffsetSurface":
            return (abs(s.OffsetValue - other.OffsetValue) <= tol
                    and _same_surface_data(s.BasisSurface, other.BasisSurface, T, tol))
    except Exception:
        return False
    return False


def _samples(edge, n=8):
    a, b = edge.FirstParameter, edge.LastParameter
    return [edge.valueAt(a + (b - a) * k / float(n)) for k in range(n + 1)]


def _prove(P, M, T, to, tol):
    ev = {"ok": False, "why": "", "max_dev": 0.0}
    nv = P.nv
    if P.nf != M.nf or P.ne != M.ne or nv != M.nv:
        ev["why"] = "counts differ"
        return ev
    vm = to[:nv]
    if any(j >= nv for j in vm):
        ev["why"] = "vertex map"
        return ev
    p_faces, p_edges, _pv = P.topo()
    m_faces, m_edges, _mv = M.topo()
    em = [-1] * P.ne
    for k, j in enumerate(P.mid_edge):
        m = to[nv + k] - nv
        if m < 0 or m >= len(M.mid_edge):
            ev["why"] = "edge map"
            return ev
        em[j] = M.mid_edge[m]
    worst = 0.0
    for j, edge in enumerate(p_edges):
        if edge.Degenerated:
            continue
        k = em[j]
        if k < 0:
            ev["why"] = "an edge has no partner"
            return ev
        if sorted(vm[v] for v in P.e_verts[j] if v >= 0) != sorted(v for v in M.e_verts[k] if v >= 0):
            ev["why"] = "an edge joins other vertices"
            return ev
        other = m_edges[k]
        if type(edge.Curve).__name__ != type(other.Curve).__name__ \
                or not _same_curve_data(edge.Curve, other.Curve, T, tol):
            ev["why"] = "an edge curve differs"
            return ev
        a = [T.multiply(p) for p in _samples(edge)]
        b = _samples(other)
        forward = max((x - y).Length for x, y in zip(a, b))
        backward = max((x - y).Length for x, y in zip(a, reversed(b)))
        d = min(forward, backward)
        if d > tol:
            ev["why"] = "an edge curve differs"
            return ev
        worst = max(worst, d)
    by_key = {}
    for i in range(M.nf):
        key = tuple(sorted(j for j in M.f_edges[i] if not M.degen[j]))
        by_key.setdefault(key, []).append(i)
    rotation = App.Matrix(T)
    rotation.move(App.Vector(0, 0, 0) - App.Vector(T.A14, T.A24, T.A34))
    used = set()
    for i, face in enumerate(p_faces):
        key = tuple(sorted(em[j] for j in P.f_edges[i] if not P.degen[j]))
        hit = -1
        u0, u1, v0, v1 = face.ParameterRange
        grid = [face.valueAt(u0 + (u1 - u0) * (a + 0.5) / 3.0, v0 + (v1 - v0) * (b + 0.5) / 3.0)
                for a in range(3) for b in range(3)]
        grid = [T.multiply(p) for p in grid]
        boundary = [j for j in P.f_edges[i] if not P.degen[j]]
        for k in by_key.get(key, ()):
            if k in used:
                continue
            other = m_faces[k]
            if type(other.Surface).__name__ != type(face.Surface).__name__ \
                    or not _same_surface_data(face.Surface, other.Surface, T, tol):
                continue
            ok = True
            for p in grid:
                try:
                    uv = other.Surface.parameter(p)
                    d = (other.Surface.value(uv[0], uv[1]) - p).Length
                except Exception:
                    d = float("inf")
                if not d <= tol:
                    ok = False
                    break
                worst = max(worst, d)
            if not ok:
                continue
            if boundary:
                e = p_edges[boundary[0]]
                p = e.valueAt(0.5 * (e.FirstParameter + e.LastParameter))
                try:
                    n1 = rotation.multiply(face.normalAt(*face.Surface.parameter(p)))
                    q = T.multiply(p)
                    n2 = other.normalAt(*other.Surface.parameter(q))
                except Exception:
                    continue
                if n1.Length < 1e-12 or n2.Length < 1e-12 or n1.normalize().dot(n2.normalize()) < 1.0 - 1e-9:
                    continue
            elif face.Orientation != other.Orientation:
                continue
            hit = k
            break
        if hit < 0:
            ev["why"] = "a face differs"
            return ev
        used.add(hit)
    vp, ap, cp, ip = P.mass()
    vq, aq, cq, iq = M.mass()
    ev["dvol_rel"] = abs(vp - vq) / max(abs(vq), 1e-12)
    ev["darea_rel"] = abs(ap - aq) / max(abs(aq), 1e-12)
    ev["dcom"] = (T.multiply(cp) - cq).Length
    rt = App.Matrix(rotation)
    rt.transpose()
    moved = rotation.multiply(ip).multiply(rt)
    norm = max(abs(iq.A[k]) for k in range(16)) or 1e-12
    ev["dinertia_rel"] = max(abs(moved.A[r * 4 + c] - iq.A[r * 4 + c]) for r in range(3) for c in range(3)) / norm
    ev["max_dev"] = worst
    if ev["dvol_rel"] > 1e-7 or ev["darea_rel"] > 1e-7 or ev["dcom"] > max(tol * 10, 1e-7 * M.diag) \
            or ev["dinertia_rel"] > 1e-6:
        ev["why"] = "mass properties differ"
        return ev
    ev["ok"] = True
    return ev


def _python_find(shapes, tol=TOL, max_protos=8):
    t0 = time.perf_counter()
    items = []
    for s in shapes:
        try:
            items.append(_Item(s))
        except Exception as exc:
            it = _Item.__new__(_Item)
            it.ok, it.why = False, "could not be read: %s" % exc
            items.append(it)
    buckets = {}
    for i, it in enumerate(items):
        if it.ok:
            buckets.setdefault(it.sig, []).append(i)
    pairs = {}
    for members in buckets.values():
        if len(members) < 2:
            continue
        protos = []
        for m in members:
            placed = False
            for p in protos[:max_protos]:
                P, M = items[p], items[m]
                eps = max(tol, 1e-9 * max(P.diag, M.diag))
                for T, to in _transforms(P, M, eps):
                    ev = _prove(P, M, T, to, eps)
                    if ev["ok"]:
                        world = M.world.toMatrix().multiply(T).multiply(P.world.toMatrix().inverse())
                        pairs.setdefault(p, []).append((m, world, ev))
                        placed = True
                        break
                if placed:
                    break
            if not placed:
                protos.append(m)
    groups = [(p, pairs[p]) for p in sorted(pairs)]
    return {"groups": groups, "shapes": [{"ok": it.ok, "why": it.why} for it in items],
            "timing": {"total": time.perf_counter() - t0}, "engine": "python"}


ALIKE = {"ok": True, "why": "", "max_dev": 0.0, "alike": True}


def _own_frame(shape):
    import Part
    frame = App.Placement(shape.Placement)
    own = Part.Shape(shape)
    own.Placement = App.Placement()
    return own.exportBrepToString(), frame


def find(shapes, tol=TOL):
    t0 = time.perf_counter()
    kinds, first, frames = {}, [], []
    for i, shape in enumerate(shapes):
        text, frame = _own_frame(shape)
        first.append(kinds.setdefault(text, i))
        frames.append(frame)
    ones, texts = list(kinds.values()), list(kinds)
    if len(ones) > 1:
        result = _engine_find([shapes[i] for i in ones], texts, [frames[i] for i in ones], tol)
    else:
        result = {"groups": [], "shapes": [{"ok": True, "why": ""} for _i in ones], "timing": {}, "engine": "text"}
    groups, start = {}, {}
    for p, members in result["groups"]:
        groups[ones[p]] = [(ones[m], mat, ev) for m, mat, ev in members]
        for m, mat, ev in members:
            start[ones[m]] = (ones[p], mat, ev)
    for i, k in enumerate(first):
        if i != k:
            motion = frames[i].multiply(frames[k].inverse()).toMatrix()
            p, mat, ev = start.get(k, (k, App.Matrix(), ALIKE))
            groups.setdefault(p, []).append((i, motion.multiply(mat), ev))
    info = dict(zip(ones, result["shapes"]))
    timing = dict(result["timing"])
    timing["total"] = time.perf_counter() - t0
    return {"groups": sorted((p, sorted(ms, key=lambda t: t[0])) for p, ms in groups.items()),
            "shapes": [info[k] for k in first], "timing": timing, "engine": result["engine"]}


def _engine_find(shapes, texts, frames, tol):
    mod = native()
    if mod is None:
        log("dedup: Python engine (%s)" % _native[1])
        return _python_find(shapes, tol)
    t0 = time.perf_counter()
    result = mod.find(texts, tol=tol)
    shape_info, engine = list(result["shapes"]), "native"
    native_groups = {}
    for proto, members in result["groups"]:
        back = frames[proto].inverse().toMatrix()
        native_groups[proto] = [(m, frames[m].toMatrix().multiply(App.Matrix(*(list(mat[:12]) + [0, 0, 0, 1])))
                                 .multiply(back), ev) for m, mat, ev in members]
    shared = [i for i, s in enumerate(result["shapes"]) if not s["ok"] and "two places" in s["why"]]
    if shared:
        counts = set()
        for i in shared:
            local = shapes[i].copy(False)
            counts.add((len(local.Faces), len(local.Edges), len(local.Vertexes)))
        members = set(m for ms in native_groups.values() for m, _mat, _ev in ms)
        subset = sorted(set(shared) | set(
            j for j, info in enumerate(result["shapes"])
            if info["ok"] and j not in members and (info["faces"], info["edges"], info["vertices"]) in counts))
        log("dedup: %d solid(s) share a sub-shape between two places: Python engine for them and %d possible copies"
            % (len(shared), len(subset) - len(shared)))
        sub = _python_find([shapes[i] for i in subset], tol)
        for k, info in enumerate(sub["shapes"]):
            if subset[k] in shared:
                shape_info[subset[k]] = info
        for p, ms in sub["groups"]:
            x = subset[p]
            target = native_groups.setdefault(x, [])
            for m, mat, ev in ms:
                y = subset[m]
                target.append((y, mat, ev))
                for n, nmat, nev in native_groups.pop(y, []):
                    target.append((n, nmat.multiply(mat), nev))
        engine = "native+python"
    groups = sorted((p, sorted(ms, key=lambda t: t[0])) for p, ms in native_groups.items() if ms)
    timing = dict(result["timing"])
    timing["total"] = time.perf_counter() - t0
    return {"groups": groups, "shapes": shape_info, "timing": timing, "engine": engine}


def world_of(obj):
    import Part

    shape = Part.Shape(obj.Shape)
    shape.Placement = obj.getGlobalPlacement()
    return shape


def single_solid(shape):
    try:
        if shape.isNull():
            return False
        kind = shape.ShapeType
        if kind == "Solid":
            return True
        if kind in ("Compound", "CompSolid"):
            kids = shape.childShapes()
            return len(kids) == 1 and single_solid(kids[0])
    except Exception:
        pass
    return False


def plan(features, report=None):
    if not enabled() or len(features) < 2:
        return {}, {}, {}
    candidates = [f for f in features if single_solid(f.Shape)]
    if len(candidates) < 2:
        return {}, {}, {}
    try:
        shapes = [world_of(f) for f in candidates]
        result = find(shapes)
    except Exception as exc:
        log("repeated solids were not looked for: %s" % exc)
        return {}, {}, {}
    twins_of, proto_of, solids = {}, {}, {}
    for p, members in result["groups"]:
        proto = candidates[p]
        twins_of[proto.Name] = [(candidates[m], mat, bool(ev.get("alike"))) for m, mat, ev in members]
        solids[proto.Name] = shapes[p]
        for m, _mat, _ev in members:
            proto_of[candidates[m].Name] = proto
    log("repeated solids (%s engine, %.3f s): %d of %d solids repeat %d design(s)"
        % (result.get("engine"), result["timing"].get("total", 0.0), len(proto_of), len(candidates), len(twins_of)))
    if report is not None:
        report.dedup_engine = result.get("engine")
        report.dedup_seconds = result["timing"].get("total", 0.0)
    return twins_of, proto_of, solids


def exact_box(shape):
    try:
        return shape.optimalBoundingBox(False, False)
    except Exception:
        return shape.BoundBox


def _corners(shape):
    return [v.Point for v in shape.copy(False).Vertexes]


def _same_corners(a, b):
    if len(a) != len(b) or len(b) < 4:
        return False
    box = App.BoundBox()
    for p in b:
        box.add(p)
    slack = max(1e-6, 1e-6 * box.DiagonalLength)
    cell = 4.0 * slack
    grid, free = _grid(b, cell), [True] * len(b)
    for p in a:
        hit = next((i for i in _near(grid, cell, p) if free[i] and (p - b[i]).Length <= slack), None)
        if hit is None:
            return False
        free[hit] = False
    return True


def _same_motion(a, b):
    a, b = a.toMatrix().A, b.toMatrix().A
    return all(abs(a[i] - b[i]) <= (1e-6 if i in (3, 7, 11) else 1e-9) for i in range(16))


def _body_local(body):
    shape = body.Shape.copy(False)
    shape.Placement = App.Placement()
    return shape


def _container_frame(container):
    if container is None:
        return App.Placement()
    try:
        return container.getGlobalPlacement()
    except Exception:
        return App.Placement(container.Placement)


def _check_stands(seen, there, who):
    if _same_corners(_corners(seen), _corners(there)):
        return

    want, got = exact_box(there), exact_box(seen)
    slack = max(1e-6, 1e-6 * want.DiagonalLength)
    for a, b in ((got.XMin, want.XMin), (got.XMax, want.XMax), (got.YMin, want.YMin), (got.YMax, want.YMax),
                 (got.ZMin, want.ZMin), (got.ZMax, want.ZMax)):
        if abs(a - b) > slack:
            raise RuntimeError("the link would not stand where %s stands (%.3g mm off)" % (who, abs(a - b)))


def stands_as(body, solid):
    try:
        _check_stands(world_of(body), solid, body.Label)
        return True
    except Exception:
        return False


def link_twin(doc, twin, matrix, body, container, alike=False):
    world = App.Placement(matrix).multiply(body.getGlobalPlacement())
    link = doc.addObject("App::Link", "Link")
    try:
        link.LinkedObject = body
        try:
            link.LinkTransform = False
        except Exception:
            pass
        link.Placement = _container_frame(container).inverse().multiply(world)
        link.addProperty("App::PropertyBool", MARK, "HybridDesign",
                         "This link repeats a body: its import held the same design here (ops.dedup)")
        setattr(link, MARK, True)
        link.setEditorMode(MARK, 2)
        stands = _container_frame(container).multiply(link.Placement)
        if alike:
            if not _same_motion(stands, world):
                raise RuntimeError("the link did not take the place of %s" % twin.Label)
        else:
            seen = _body_local(body)
            seen.Placement = stands
            _check_stands(seen, world_of(twin), twin.Label)
    except Exception:
        try:
            doc.removeObject(link.Name)
        except Exception:
            pass
        raise
    return link


def links_to(body):
    return [o for o in getattr(body, "InList", [])
            if o.TypeId == "App::Link" and getattr(o, MARK, False) and getattr(o, "LinkedObject", None) is body]


def label_usage(body):
    links = links_to(body)
    try:
        if links:
            body.Label2 = "used %d times" % (len(links) + 1)
        elif body.Label2.startswith(("used ", "\u0438\u0441\u043f\u043e\u043b\u044c\u0437\u0443\u0435\u0442\u0441\u044f ")):
            body.Label2 = ""
        for link in links:
            link.Label2 = "copy of %s" % body.Label
    except Exception as exc:
        log("usage label of %s: %s" % (getattr(body, "Label", "?"), exc))


def parted(link, body):
    if is_dedup_link(link):
        setattr(link, MARK, False)
        link.Label2 = ""
        label_usage(body)


def is_dedup_link(obj):
    return obj is not None and obj.TypeId == "App::Link" and bool(getattr(obj, MARK, False))


def make_independent(link):
    from hybriddesign.ops import external
    from hybriddesign import HDError
    body = getattr(link, "LinkedObject", None)
    if link is None or link.TypeId != "App::Link" or body is None or not context.is_body(body):
        raise HDError("Select a linked copy of a body", "Make Independent works on a link made at import")
    doc = link.Document
    container = context.parent_container(link)
    index = None
    if container is not None:
        try:
            index = list(container.Group).index(link)
        except ValueError:
            index = None
    label, visible = link.Label, bool(link.Visibility)
    shape = _body_local(body)
    feature = doc.addObject("Part::Feature", "Part__Feature")
    before = set(o.Name for o in doc.Objects)
    try:
        shape.Placement = App.Placement(link.Placement)
        feature.Shape = shape
        feature.Label = label
        if container is not None:
            container.addObject(feature)
        colours = None
        if App.GuiUp:
            try:
                colours = body.ViewObject.ShapeAppearance
            except Exception:
                colours = None
        new_body = external.to_body(feature, doc, separate=False)
        if colours is not None:
            for obj in [new_body, feature] + [o for o in new_body.Group if o.TypeId == "PartDesign::FeatureBase"]:
                try:
                    obj.ViewObject.ShapeAppearance = colours
                except Exception:
                    pass
        new_body.Visibility = visible
        doc.removeObject(link.Name)
        new_body.Label = label
        if container is not None and index is not None:
            group = [o for o in container.Group if o is not new_body]
            group.insert(min(index, len(group)), new_body)
            try:
                container.Group = group
            except Exception as exc:
                log("the tree order of %s was not kept: %s" % (label, exc))
    except Exception:
        for name in reversed([o.Name for o in doc.Objects if o.Name not in before] + [feature.Name]):
            try:
                if doc.getObject(name) is not None:
                    doc.removeObject(name)
            except Exception:
                pass
        raise
    label_usage(body)
    doc.recompute()
    log("%s made independent of %s" % (label, body.Label))
    return new_body
