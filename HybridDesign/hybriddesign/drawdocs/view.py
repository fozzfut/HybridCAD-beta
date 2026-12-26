# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The lines of a view of a solid: its edges and the outlines of its curved faces, seen or hidden, each with the edge or the face it belongs to."""
import math

import FreeCAD as App
import numpy as np
import Part

from . import solid as solids

V = App.Vector
SAG = 0.01
SKIN = solids.SAG
BESIDE = 0.02
TILT = 0.05
FACING = 2e-6
SMOOTH = 0.01
CELLS = 48


def _unit(v):
    n = v.Length
    return V(v.x / n, v.y / n, v.z / n) if n > 1e-12 else V(v)


def _across(a):
    x = _unit(a.cross(V(0, 0, 1) if abs(a.z) < 0.9 else V(1, 0, 0)))
    return x, a.cross(x)


class _Line:
    straight = circle = spots = None

    def __init__(self, of, ts, points, value):
        self.of, self.ts, self.points, self.value = of, np.asarray(ts, dtype=float), points, value


class _Edge(_Line):
    def __init__(self, n, e):
        cu, a, b = e.Curve, e.FirstParameter, e.LastParameter
        self.e, self.faces, self.ways, self.rooms, self.traces = e, [], [], {}, {}
        if isinstance(cu, (Part.Line, Part.LineSegment)):
            ts = (a, b)
            self.straight = True
        elif isinstance(cu, (Part.Circle, Part.Ellipse)):
            big, small = (cu.Radius,) * 2 if isinstance(cu, Part.Circle) else (cu.MajorRadius, cu.MinorRadius)
            step = 2 * math.acos(max(1 - SAG / big, 0.9))
            ts = np.linspace(a, b, max(int(math.ceil((b - a) / step)), 2) + 1)
            c, x, y = (np.array(tuple(v)) for v in (cu.Center, cu.XAxis, cu.YAxis))
            if isinstance(cu, Part.Circle):
                self.circle = (V(cu.Center), _unit(V(cu.Axis)), cu.Radius)
            self.bend = (cu.XAxis * big, cu.YAxis * small)
            super().__init__("E%d" % (n + 1), ts, c + np.outer(np.cos(ts) * big, x) + np.outer(np.sin(ts) * small, y), e.valueAt)
            return
        else:
            ts = np.linspace(a, b, max(2 * len(e.discretize(Deflection=SAG)), 9))
        super().__init__("E%d" % (n + 1), ts, solids.rows([e.valueAt(t) for t in ts]), e.valueAt)

    def room(self, face, way):
        if face.n not in self.rooms:
            at = float(self.ts[0] + self.ts[-1]) / 2
            p, spot = self.value(at), self.spot(face, at)
            into = face.normal(p, spot).cross(_unit(self.e.tangentAt(at))) * way
            has = lambda far: (lambda q, _n, found: face.has(q, found))(*face.beside(p + into * far, spot))
            self.rooms[face.n] = next((far for far in (TILT * face.r, TILT * face.r / 3, TILT * face.r / 10) if far > BESIDE and has(far)), BESIDE)
        return self.rooms[face.n]

    def spot(self, face, t):
        if face.kind != "other":
            return None
        if face.n not in self.traces:
            found = face.f.curveOnSurface(self.e)
            trace, at = found and found[0], float(self.ts[0] + self.ts[-1]) / 2
            if trace and any(face.su.value(trace.value(k).x, trace.value(k).y).distanceToPoint(self.value(k)) > 1e-3
                             for k in (float(self.ts[0]), at, float(self.ts[-1]))):
                trace = None
            self.traces[face.n] = trace
        trace = self.traces[face.n]
        return trace and (trace.value(t).x, trace.value(t).y)


class _Face:
    def __init__(self, n, f):
        self.n, self.f, self.su, self.edges, self.looks = n, f, f.Surface, [], {}
        su = self.su
        u0, u1, v0, v1 = f.ParameterRange
        middle = ((u0 + u1) / 2, (v0 + v1) / 2)
        self.kind, self.sign, self.grid = "other", 1.0, None
        if isinstance(su, Part.Plane):
            self.kind, self.way = "plane", _unit(V(f.normalAt(0, 0)))
            return
        if isinstance(su, Part.Cylinder):
            self.kind, self.c, self.a, self.r = "cylinder", V(su.Center), _unit(V(su.Axis)), su.Radius
        elif isinstance(su, Part.Cone):
            self.kind, self.c, self.a, self.half = "cone", V(su.Apex), _unit(V(su.Axis)), abs(su.SemiAngle)
            if (su.value(*middle) - self.c).dot(self.a) < 0:
                self.a = -self.a
            self.r = max(su.value(u0, v).distanceToPoint(self.c) for v in (v0, v1)) * math.sin(self.half)
        elif isinstance(su, Part.Sphere):
            self.kind, self.c, self.r = "sphere", V(su.Center), su.Radius
        elif isinstance(su, Part.Toroid):
            self.kind, self.c, self.a, self.ring, self.r = "torus", V(su.Center), _unit(V(su.Axis)), su.MajorRadius, su.MinorRadius
        else:
            self.r = max(f.BoundBox.DiagonalLength / 10, 0.1)
            return
        self.sign = 1.0 if self.normal(su.value(*middle)).dot(f.normalAt(*middle)) > 0 else -1.0

    def spot(self, p, at=None):
        if at is not None:
            (u, v), (u0, u1, v0, v1) = at, self.su.bounds()
            for _step in range(8):
                du, dv = self.f.derivative1At(u, v)
                d = p - self.su.value(u, v)
                a, b, c, x, y = du.dot(du), du.dot(dv), dv.dot(dv), d.dot(du), d.dot(dv)
                even = a * c - b * b
                if even <= 1e-10 * a * c:
                    break
                was = u, v
                u, v = min(max(u + (x * c - y * b) / even, u0), u1), min(max(v + (y * a - x * b) / even, v0), v1)
                if (du * (u - was[0]) + dv * (v - was[1])).Length < 1e-7:
                    return u, v
        return self.su.parameter(p)

    def normal(self, p, at=None):
        if self.kind == "plane":
            return self.way
        if self.kind == "other":
            return _unit(V(self.f.normalAt(*(at or self.su.parameter(p)))))
        q = p - self.c
        if self.kind == "sphere":
            return _unit(q) * self.sign
        up = q.dot(self.a)
        e = _unit(q - self.a * up)
        if self.kind == "cylinder":
            return e * self.sign
        if self.kind == "cone":
            return (e * math.cos(self.half) - self.a * math.sin(self.half)) * self.sign
        return _unit(q - e * self.ring) * self.sign

    def look(self, line, t):
        if self.kind == "plane":
            return np.full(len(line.points), self.way.dot(t))
        if self.kind == "other":
            if line.of not in self.looks:
                spots = [line.spot(self, float(k)) for k in line.ts]
                self.looks[line.of] = np.array([tuple(_unit(V(self.f.normalAt(*at))) if at else self.normal(V(*p))) for p, at in zip(line.points, spots)])
            return self.looks[line.of] @ np.array(tuple(t))
        t = np.array(tuple(t))
        q = line.points - np.array(tuple(self.c))
        if self.kind != "sphere":
            a = np.array(tuple(self.a))
            up = q @ a
            e = q - np.outer(up, a)
            e /= np.maximum(np.linalg.norm(e, axis=1), 1e-12)[:, None]
            if self.kind == "cylinder":
                return e @ t * self.sign
            if self.kind == "cone":
                return (e @ t * math.cos(self.half) - a @ t * math.sin(self.half)) * self.sign
            q = q - e * self.ring
        return (q @ t) / np.maximum(np.linalg.norm(q, axis=1), 1e-12) * self.sign

    def beside(self, p, at=None):
        if self.kind != "other":
            q = self.near(p)
            return q, self.normal(q), None
        found = self.spot(p, at)
        return self.su.value(*found), _unit(V(self.f.normalAt(*found))), found

    def near(self, p):
        if self.kind == "plane":
            return p
        if self.kind == "other":
            return self.su.value(*self.su.parameter(p))
        n = self.normal(p) * self.sign
        if self.kind == "sphere":
            return self.c + n * self.r
        q = p - self.c
        up = q.dot(self.a)
        if self.kind == "cylinder":
            return self.c + self.a * up + n * self.r
        if self.kind == "cone":
            return p - n * q.dot(n)
        return self.c + _unit(q - self.a * up) * self.ring + n * self.r

    def has(self, p, at=None):
        return self.f.isPartOfDomain(*(at or self.su.parameter(p)))

    def _paths(self, t):
        if self.kind == "cylinder":
            w = self.a.cross(t)
            if w.Length < 1e-7:
                return
            w = _unit(w)
            for side in (w * self.r, w * -self.r):
                start = self.c + side
                yield (lambda s, start=start: start + self.a * s,
                       lambda p, side=side: (p - self.c).dot(self.a) if (p - self.c).dot(side) > 0 else None, None, None)
        elif self.kind == "cone":
            p = t - self.a * t.dot(self.a)
            if p.Length < 1e-9:
                return
            c = self.a.dot(t) * math.tan(self.half) / p.Length
            if abs(c) >= 1 - 1e-12:
                return
            x = _unit(p)
            y = self.a.cross(x)
            both = [x * c + y * k for k in (math.sqrt(1 - c * c), -math.sqrt(1 - c * c))]
            for e, other in (both, both[::-1]):
                way = self.a * math.cos(self.half) + e * math.sin(self.half)
                yield (lambda s, way=way: self.c + way * s,
                       lambda p, e=e, other=other, way=way: (p - self.c).dot(way) if (p - self.c).dot(e - other) > 0 else None, None, None)
        elif self.kind == "sphere":
            x, y = _across(t)
            yield (lambda s: self.c + (x * math.cos(s) + y * math.sin(s)) * self.r,
                   lambda p: math.atan2((p - self.c).dot(y), (p - self.c).dot(x)), 2 * math.pi, (self.c, t, self.r))
        elif self.kind == "torus":
            x, y = _across(self.a)
            at, ax, ay = self.a.dot(t), x.dot(t), y.dot(t)
            place = lambda p: math.atan2((p - self.c).dot(y), (p - self.c).dot(x))
            if abs(at) > 1 - 1e-12:
                for k in (1, -1):
                    r = self.ring + k * self.r
                    yield (lambda s, r=r: self.c + (x * math.cos(s) + y * math.sin(s)) * r,
                           lambda p, k=k: place(p) if ((p - self.c).Length - self.ring) * k > 0 else None, 2 * math.pi, (self.c, t, r))
            elif abs(at) < 1e-9:
                for k in (1, -1):
                    c = self.c + self.a * (self.r * k)
                    yield (lambda s, c=c: c + (x * math.cos(s) + y * math.sin(s)) * self.ring,
                           lambda p, c=c: place(p) if (p - c).dot(self.a) ** 2 < 1e-8 + 1e-6 * self.r ** 2 else None, 2 * math.pi, None)
                e0 = _unit(self.a.cross(t))
                for e in (e0, -e0):
                    c = self.c + e * self.ring
                    yield (lambda s, c=c, e=e: c + (e * math.cos(s) + self.a * math.sin(s)) * self.r,
                           lambda p, c=c, e=e: math.atan2((p - c).dot(self.a), (p - c).dot(e)) if abs((p - c).dot(t)) < 1e-4 + 1e-3 * self.r
                           and (p - self.c).dot(e) > 0 else None, 2 * math.pi, (c, t, self.r))
            else:
                def value(s, k):
                    e = x * math.cos(s) + y * math.sin(s)
                    turn = math.atan2(-(ax * math.cos(s) + ay * math.sin(s)), at) + k
                    return self.c + e * (self.ring + self.r * math.cos(turn)) + self.a * (self.r * math.sin(turn))
                for k in (0.0, math.pi):
                    yield (lambda s, k=k: value(s, k),
                           lambda p, k=k: place(p) if p.distanceToPoint(value(place(p), k)) < p.distanceToPoint(value(place(p), math.pi - k)) else None,
                           2 * math.pi, None)

    def _ends(self, t, meets):
        at, more = [], []
        for line in self.edges:
            g = self.look(line, t)
            flat = np.abs(g) < 1e-7
            if flat.all():
                if self.kind == "torus" and line.circle:
                    c, _axis, r = line.circle
                    for e in (_unit(self.a.cross(t)) * r, _unit(self.a.cross(t)) * -r, self.a * r, self.a * -r):
                        if np.linalg.norm(line.points - np.array(tuple(c + e)), axis=1).min() < r * 0.2:
                            more.append(c + e)
                            s, (a, b) = line.e.Curve.parameter(c + e), (line.ts[0], line.ts[-1])
                            meets += [(line, float(k)) for k in (s - 2 * math.pi, s, s + 2 * math.pi) if a < k < b]
                continue
            at += [(line, float(line.ts[k])) for k in np.nonzero(flat)[0]]
            for k in np.nonzero(g[:-1] * g[1:] < 0)[0]:
                if flat[k] or flat[k + 1]:
                    continue
                lo, hi, up = line.ts[k], line.ts[k + 1], g[k] > 0
                for _step in range(30):
                    mid = (lo + hi) / 2
                    if (self.normal(line.value(mid), line.spot(self, mid)).dot(t) > 0) == up:
                        lo = mid
                    else:
                        hi = mid
                at.append((line, (lo + hi) / 2))
        meets += at
        return [line.value(s) for line, s in at] + more

    def _within(self, p, t):
        if self.near(p).distanceToPoint(p) > 1e-4 * self.r:
            return False
        for h in (TILT * self.r, TILT * self.r / 10):
            if self.has(self.near(p + t * h)) and self.has(self.near(p - t * h)):
                return True
        return False

    def outlines(self, t, meets):
        if self.kind == "plane":
            return []
        if self.kind == "other":
            return self._traced(t, meets)
        out, ends = [], None
        for value, place, period, ring in self._paths(t):
            if ends is None:
                ends = self._ends(t, meets)
            at = sorted({round(s, 9) for s in (place(p) for p in ends) if s is not None})
            if period:
                if not at:
                    spans = [(0.0, period)] if self._within(value(0.7), t) else []
                else:
                    spans = [(a, b) for a, b in zip(at, at[1:] + [at[0] + period])]
            else:
                spans = list(zip(at, at[1:]))
            for a, b in spans:
                if b - a < 1e-6 or not (period and not at) and not self._within(value((a + b) / 2), t):
                    continue
                if period:
                    ts = np.linspace(a, b, max(int(math.ceil((b - a) / (2 * math.acos(max(1 - SAG / (self.r + getattr(self, "ring", 0.0)), 0.9))))), 4) + 1)
                    line = _Line("F%d" % (self.n + 1), ts, solids.rows([value(s) for s in ts]), value)
                    line.circle = ring
                else:
                    line = _Line("F%d" % (self.n + 1), (a, b), solids.rows([value(a), value(b)]), value)
                    line.straight = True
                line.face = self
                out.append(line)
        return out

    def _traced(self, t, meets):
        f = self.f
        if self.grid is None:
            u0, u1, v0, v1 = f.ParameterRange
            us, vs = np.linspace(u0, u1, 33), np.linspace(v0, v1, 33)
            normals = np.zeros((33, 33, 3))
            for i, u in enumerate(us):
                for j, v in enumerate(vs):
                    try:
                        normals[i, j] = tuple(f.normalAt(u, v))
                    except Exception:
                        pass
            self.grid = us, vs, normals
        us, vs, normals = self.grid
        g = normals @ np.array(tuple(t))
        if (np.abs(g) < 1e-7).all():
            return []
        g = np.where(np.abs(g) < 1e-12, 1e-12, g)

        def cross(p, q, gp):
            for _step in range(20):
                m = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
                if (f.normalAt(*m).dot(t) > 0) == (gp > 0):
                    p = m
                else:
                    q = m
            return (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
        nodes, links = {}, {}
        for i, j in zip(*np.nonzero(g[:-1, :] * g[1:, :] < 0)):
            nodes[(0, i, j)] = cross((us[i], vs[j]), (us[i + 1], vs[j]), g[i, j])
        for i, j in zip(*np.nonzero(g[:, :-1] * g[:, 1:] < 0)):
            nodes[(1, i, j)] = cross((us[i], vs[j]), (us[i], vs[j + 1]), g[i, j])
        for i, j in {(i - d, j - e) for k, i, j in nodes for d, e in ((0, 0), ((0, 1) if k == 0 else (1, 0)))}:
            around = [n for n in ((0, i, j), (1, i + 1, j), (0, i, j + 1), (1, i, j)) if n in nodes]
            for a, b in zip(around[::2], around[1::2]):
                links.setdefault(a, []).append(b)
                links.setdefault(b, []).append(a)
        chains, left = [], set(links)
        while left:
            start = next((n for n in left if len(links[n]) == 1), None) or next(iter(left))
            chain = [start]
            left.discard(start)
            while True:
                step = next((n for n in links[chain[-1]] if n in left), None)
                if step is None:
                    break
                chain.append(step)
                left.discard(step)
            if len(chain) > 2 and start in links[chain[-1]]:
                chain.append(start)
            chains.append(chain)
        out, ends = [], self._ends(t, meets)
        for chain in chains:
            run, spots = [], []
            for n in chain + [None]:
                if n is not None and f.isPartOfDomain(*nodes[n]):
                    run.append(f.valueAt(*nodes[n]))
                    spots.append(nodes[n])
                    continue
                if run:
                    reach = 3 * max([run[k].distanceToPoint(run[k + 1]) for k in range(len(run) - 1)] or [self.r / 10])
                    for at in (0, len(run)):
                        near = min(ends, key=lambda p: p.distanceToPoint(run[0 if at == 0 else -1]), default=None)
                        if near is not None and 1e-6 < near.distanceToPoint(run[0 if at == 0 else -1]) < reach:
                            spots.insert(at, self.spot(near, spots[0 if at == 0 else -1]))
                            run.insert(at, near)
                if len(run) > 1:
                    points = solids.rows(run)
                    ts = np.arange(len(run), dtype=float)

                    def value(s, points=points):
                        k = min(max(int(s), 0), len(points) - 2)
                        return V(*(points[k] + (points[k + 1] - points[k]) * (s - k)))
                    line = _Line("F%d" % (self.n + 1), ts, points, value)
                    line.face, line.spots = self, np.array(spots)
                    out.append(line)
                run, spots = [], []
        return out


class Solid:
    def __init__(self, shape):
        self.shape = shape
        faces, edges = shape.Faces, shape.Edges
        self.faces = [_Face(n, f) for n, f in enumerate(faces)]
        at = {}
        for n, e in enumerate(edges):
            at.setdefault(_key(e), []).append((n, e))
        self.edges = [None] * len(edges)
        owns = [[(e, next((n for n, o in at.get(_key(e), ()) if o.isSame(e)), None)) for e in f.Edges] for f in faces]
        times = np.bincount([n for own in owns for _e, n in own if n is not None], minlength=len(edges))
        for face, f, own in zip(self.faces, faces, owns):
            for e, n in own:
                if n is None or e.Degenerated or times[n] < 2 and e.isSeam(f):
                    continue
                if self.edges[n] is None:
                    self.edges[n] = _Edge(n, edges[n])
                self.edges[n].faces.append(face)

                self.edges[n].ways.append(1.0 if e.Orientation == "Forward" else -1.0)
                face.edges.append(self.edges[n])
        self.lines = [line for line in self.edges if line is not None]

    def view(self, frame, cut=None, hidden=False, smooth=False):
        frame = [_unit(V(*v)) for v in frame]
        axes = np.array([tuple(v) for v in frame])
        behind = self._screens(axes) if not hidden and cut is None else lambda points: False
        lines = [line for line in self.lines if not behind(line.points)]
        number, meets = {id(line): n for n, line in enumerate(lines)}, []
        for face in self.faces:
            if face.kind != "plane" and any(id(line) in number for line in face.edges) or not face.edges:
                lines += face.outlines(frame[2], meets)
        if not lines:
            return []
        flat = [line.points @ axes.T for line in lines]
        cap = [p @ axes.T for p in self._cap(frame[2], cut)] if cut is not None else []
        cuts = _crossings(flat + cap, [line.ts for line in lines] + [np.arange(len(p), dtype=float) for p in cap], cut)
        for line, at in meets:
            if id(line) in number:
                cuts.setdefault(number[id(line)], []).append(at)
        pieces, asks = [], []
        for n, line in enumerate(lines):
            for a, b in _spans(line, flat[n], cuts.get(n, ()), axes, cut):
                pieces.append((n, a, b, self._ask(line, (a + b) / 2, frame, asks)))
        covered = self._covered(asks, axes, cut)
        out, last = [], None
        for n, a, b, (kind, questions) in pieces:
            seen = any(not covered[q] for q in questions)
            if last is not None and last[0] == n and last[3:] == [kind, seen] and abs(last[2] - a) < 1e-12:
                last[2] = b
            else:
                last = [n, a, b, kind, seen]
                out.append(last)
        found = []
        for n, a, b, kind, seen in _tidy(out, lines, flat):
            if (seen or hidden) and (kind != "smooth" or smooth):
                for piece in _drawn(lines[n], a, b, axes):
                    found.append({"line": piece, "of": lines[n].of, "kind": kind, "seen": seen})
        return found

    def _cap(self, toward, cut):
        try:
            edges = [e for w in self.shape.slice(toward, cut) for e in w.Edges]
        except Exception:
            return []
        return [np.array([tuple(p) for p in (e.discretize(2) if isinstance(e.Curve, (Part.Line, Part.LineSegment)) else e.discretize(Deflection=SAG))])
                for e in edges]

    def _screens(self, axes):
        screens = []
        for face in self.faces:
            if face.kind != "plane" or len(face.edges) != 4 or abs(face.way.dot(V(*axes[2])) - 1) > 1e-12 or not all(e.straight for e in face.edges):
                continue
            p = np.concatenate([e.points for e in face.edges]) @ axes.T
            lo, hi = p.min(axis=0), p.max(axis=0)
            if abs(face.f.Area - (hi[0] - lo[0]) * (hi[1] - lo[1])) < 1e-6 * face.f.Area:
                screens.append((lo[0] - 1e-6, lo[1] - 1e-6, hi[0] + 1e-6, hi[1] + 1e-6, lo[2] - 1e-4))

        def behind(points):
            if not screens:
                return False
            p = points @ axes.T
            (x0, y0, _z), (x1, y1, z) = p.min(axis=0), p.max(axis=0)
            return any(a <= x0 and b <= y0 and x1 <= c and y1 <= d and z < front for a, b, c, d, front in screens)
        return behind

    def _ask(self, line, at, frame, asks):
        t = frame[2]
        p = line.value(at)
        if not isinstance(line, _Edge):
            face = line.face
            spot = None if line.spots is None else [float(np.interp(at, line.ts, line.spots[:, k])) for k in (0, 1)]
            for h in (TILT * face.r, TILT * face.r / 10):
                for way in (h, -h):
                    q, n, found = face.beside(p + t * way, spot)
                    look = n.dot(t)
                    if look > FACING and face.has(q, found):
                        asks.append((q, look, face.n, ((face.n, _lift(face, look)),)))
                        return "outline", [len(asks) - 1]
            return "outline", []
        along = _unit(line.e.tangentAt(at))
        sides = []
        for face, way in zip(line.faces, line.ways):
            spot = line.spot(face, at)
            n = face.normal(p, spot)
            into = n.cross(along) * way
            q, look = p + into * BESIDE, n.dot(t)
            if face.kind != "plane":
                q, m, _found = face.beside(q, spot)
                look = m.dot(t)
                if abs(look) < TILT:
                    q, m, _found = face.beside(p + into * line.room(face, way), spot)
                    look = m.dot(t)
            sides.append((face, n, q, look))
        lifts = tuple((face.n, _lift(face, look)) for face, _n, _q, look in sides)
        front = [(face, q, look) for face, _n, q, look in sides if look > FACING]
        questions = []
        for face, q, look in front:
            asks.append((q, look, face.n, lifts))
            questions.append(len(asks) - 1)
        kind = "edge"
        if len(sides) == 2 and sides[0][1].cross(sides[1][1]).Length < SMOOTH and sides[0][1].dot(sides[1][1]) > 0:
            kind = "smooth" if len(front) == 2 else "outline"
        return kind, questions

    def _covered(self, asks, axes, cut):
        if not asks:
            return []
        q = solids.rows([a[0] for a in asks]) @ axes.T
        skin = solids.skin(self.shape)
        tri, own = skin.triangles @ axes.T, skin.own
        x, y, z = tri[:, :, 0], tri[:, :, 1], tri[:, :, 2]
        area = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (x[:, 2] - x[:, 0]) * (y[:, 1] - y[:, 0])
        up = area * self._ways()[own]
        keep = up > 1e-9 if cut is None else np.abs(area) > 1e-9
        x, y, z, area, own, up = x[keep], y[keep], z[keep], area[keep], own[keep], up[keep] > 0
        who, k = solids.Net(x, y, CELLS).pairs(q[:, 0], q[:, 1])
        dx, dy = q[who, 0] - x[k, 0], q[who, 1] - y[k, 0]
        b = (dx * (y[k, 2] - y[k, 0]) - (x[k, 2] - x[k, 0]) * dy) / area[k]
        c = ((x[k, 1] - x[k, 0]) * dy - dx * (y[k, 1] - y[k, 0])) / area[k]
        hit = (b > -1e-9) & (c > -1e-9) & (b + c < 1 + 1e-9)
        who, k, b, c = who[hit], k[hit], b[hit], c[hit]
        height = z[k, 0] + b * (z[k, 1] - z[k, 0]) + c * (z[k, 2] - z[k, 0])
        over = height - q[who, 2]
        block = over > SKIN
        lifts = {}
        for n, (_p, _look, _face, near) in enumerate(asks):
            for face, lift in near:
                lifts[(n, face)] = max(lift, lifts.get((n, face), 0.0))
        for m in np.nonzero(block)[0]:
            lift = lifts.get((int(who[m]), int(own[k[m]])))
            if lift is not None and over[m] <= lift:
                block[m] = False
        covered = np.zeros(len(q), dtype=bool)
        if cut is None:
            covered[who[block]] = True
            return covered
        covered[who[block & (height < cut - 1e-6)]] = True

        above = height > cut + 1e-6
        who, height, up = who[above], height[above], up[k[above]]
        order = np.lexsort((height, who))
        who, up = who[order], up[order]
        first = np.concatenate(([True], who[1:] != who[:-1])) if len(who) else np.zeros(0, dtype=bool)
        covered[who[first & up]] = True
        return covered

    def _ways(self):
        if not hasattr(self, "_turned"):
            self._turned = np.ones(len(self.faces))
            tri, own = solids.skin(self.shape).triangles, solids.skin(self.shape).own
            size = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1)
            for face in self.faces:
                mine = np.nonzero(own == face.n)[0]
                if len(mine):
                    big = mine[np.argmax(size[mine])]
                    a, b, c = (V(*p) for p in tri[big])
                    middle = face.near((a + b + c) / 3.0)
                    self._turned[face.n] = 1.0 if (b - a).cross(c - a).dot(face.normal(middle)) > 0 else -1.0
        return self._turned


_kept = []


def solid(shape):
    for shape_, made in _kept:
        if shape_.isSame(shape):
            return made
    made = Solid(shape)
    _kept[:] = [(shape, made)] + _kept[:1]
    return made


def _key(e):
    c = e.valueAt((e.FirstParameter + e.LastParameter) / 2) if not e.Degenerated else V()
    return round(c.x, 4), round(c.y, 4), round(c.z, 4)


def _lift(face, look):
    if face.kind == "plane":
        return SKIN
    return SKIN + 3 * SKIN * min(1 / max(abs(look), 1e-3), 40.0)


def _crossings(flat, ts, cut):
    out = {}
    if cut is not None:
        for n, p in enumerate(flat):
            z = p[:, 2] - cut
            for k in np.nonzero(z[:-1] * z[1:] < 0)[0]:
                out.setdefault(n, []).append(ts[n][k] + (ts[n][k + 1] - ts[n][k]) * z[k] / (z[k] - z[k + 1]))
    a = np.concatenate([p[:-1] for p in flat])
    b = np.concatenate([p[1:] for p in flat])
    line = np.concatenate([np.full(len(p) - 1, n) for n, p in enumerate(flat)])
    t0 = np.concatenate([t[:-1] for t in ts])
    t1 = np.concatenate([t[1:] for t in ts])
    d = b - a
    size = np.hypot(d[:, 0], d[:, 1])
    real = size > 1e-7
    a, b, d, line, t0, t1, size = a[real], b[real], d[real], line[real], t0[real], t1[real], size[real]
    if not len(a):
        return out
    lo = np.minimum(a, b).min(axis=0)[:2] - 1e-6
    step = max((np.maximum(a, b).max(axis=0)[:2] - lo).max() / 64, 1e-6)
    parts = np.maximum(np.ceil(size / step).astype(int), 1)
    seg = np.repeat(np.arange(len(a)), parts)
    k = np.arange(len(seg)) - np.repeat(np.cumsum(parts) - parts, parts)
    p = a[seg, :2] + d[seg, :2] * (k / parts[seg])[:, None]
    q = a[seg, :2] + d[seg, :2] * ((k + 1) / parts[seg])[:, None]
    c0 = np.floor((np.minimum(p, q) - 1e-6 - lo) / step).astype(int)
    c1 = np.floor((np.maximum(p, q) + 1e-6 - lo) / step).astype(int)
    cells, own = [], []
    for i in (0, 1):
        for j in (0, 1):
            use = (c0[:, 0] + i <= c1[:, 0]) & (c0[:, 1] + j <= c1[:, 1])
            cells.append((c0[use, 0] + i) * 100003 + c0[use, 1] + j)
            own.append(seg[use])
    pair = np.sort(np.concatenate(cells) * len(a) + np.concatenate(own))
    pair = pair[np.concatenate(([True], pair[1:] != pair[:-1]))]
    cells, own = pair // len(a), pair % len(a)
    found, count = [], len(a)
    for far in range(1, len(cells)):
        same = cells[far:] == cells[:-far]
        if not same.any():
            break
        i, j = own[:-far][same], own[far:][same]
        found.append(np.minimum(i, j) * count + np.maximum(i, j))
    if not found:
        return out
    found = np.sort(np.concatenate(found))
    found = found[np.concatenate(([True], found[1:] != found[:-1]))]
    i, j = found // count, found % count
    use = (line[i] != line[j]) | (np.abs(i - j) > 1)
    i, j = i[use], j[use]
    den = d[i, 0] * d[j, 1] - d[i, 1] * d[j, 0]
    use = np.abs(den) > 1e-6 * size[i] * size[j]
    i, j, den = i[use], j[use], den[use]
    ox, oy = a[j, 0] - a[i, 0], a[j, 1] - a[i, 1]
    s = (ox * d[j, 1] - oy * d[j, 0]) / den
    u = (ox * d[i, 1] - oy * d[i, 0]) / den
    es, eu = 1e-5 / size[i], 1e-5 / size[j]
    use = (s > -es) & (s < 1 + es) & (u > -eu) & (u < 1 + eu)
    i, j, s, u = i[use], j[use], np.clip(s[use], 0, 1), np.clip(u[use], 0, 1)
    zi, zj = a[i, 2] + d[i, 2] * s, a[j, 2] + d[j, 2] * u
    for own, k, z, zz in ((i, s, zi, zj), (j, u, zj, zi)):
        use = zz > z - 1e-4
        for n, t in zip(line[own[use]].tolist(), (t0[own[use]] + (t1[own[use]] - t0[own[use]]) * k[use]).tolist()):
            out.setdefault(n, []).append(t)
    return out


def _spans(line, flat, cuts, axes, cut):
    ts = line.ts
    at = [float(ts[0]), float(ts[-1])] + list(cuts)
    if not line.straight:
        at += _turns(line, flat, axes)
    at.sort()

    way = np.interp(at, ts, np.concatenate(([0.0], np.cumsum(np.linalg.norm(np.diff(flat, axis=0), axis=1)))))
    near = min(0.01, way[-1] / 10)
    keep = [0]
    for n in range(1, len(at) - 1):
        if way[n] - way[keep[-1]] > near and way[-1] - way[n] > near:
            keep.append(n)
    at = [at[n] for n in keep] + [at[-1]]
    return [(a, b) for a, b in zip(at, at[1:])
            if cut is None or float(np.interp((a + b) / 2, ts, flat[:, 2])) <= cut + 1e-6]


def _turns(line, flat, axes):
    bend = getattr(line, "bend", None)
    a, b = float(line.ts[0]), float(line.ts[-1])
    if bend is None:
        run = flat[-1, :2] - flat[0, :2]
        far = np.ptp(flat[:, 0]) + np.ptp(flat[:, 1])
        if far < 1e-9:
            return []
        if np.hypot(*run) < 1e-6 * far:
            run = flat[np.argmax(np.hypot(*(flat[:, :2] - flat[0, :2]).T)), :2] - flat[0, :2]
        off = np.abs((flat[:, 0] - flat[0, 0]) * run[1] - (flat[:, 1] - flat[0, 1]) * run[0]) / np.hypot(*run)
        if off.max() > 1e-4 * far:
            return []
        step = np.diff(flat[:, :2] @ run)
        return [float(line.ts[k + 1]) for k in np.nonzero(step[:-1] * step[1:] < 0)[0]]
    x, y = (axes @ np.array(tuple(v)) for v in bend)
    if abs(x[0] * y[1] - x[1] * y[0]) > 1e-7 * (np.hypot(x[0], x[1]) + np.hypot(y[0], y[1])) ** 2:
        return []
    n = 0 if np.hypot(x[0], y[0]) > np.hypot(x[1], y[1]) else 1
    first = math.atan2(y[n], x[n])
    return [first + k * math.pi for k in range(-5, 6) if a < first + k * math.pi < b]


def _tidy(pieces, lines, flat):
    out = []
    for n, a, b, kind, seen in pieces:
        if out and out[-1][0] == n and abs(out[-1][2] - a) < 1e-12:
            size = np.hypot(*(_at(lines[n], flat[n], b) - _at(lines[n], flat[n], a))[:2])
            if size < 0.02 and np.hypot(*(flat[n][-1] - flat[n][0])[:2]) > 0.1 or out[-1][3:] == [kind, seen]:
                out[-1][2] = b
                continue
        out.append([n, a, b, kind, seen])
    return out


def _at(line, flat, t):
    return np.array([np.interp(t, line.ts, flat[:, k]) for k in range(3)])


def _drawn(line, a, b, axes):
    p, q = (axes[:2] @ np.array(tuple(line.value(t))) for t in (a, b))
    if line.straight:
        return [["L", *p.tolist(), *q.tolist()]] if np.hypot(*(q - p)) > 1e-6 else []
    if line.circle is not None and abs(abs(line.circle[1].dot(V(*axes[2]))) - 1) < 1e-9:
        c = axes[:2] @ np.array(tuple(line.circle[0]))
        m = axes[:2] @ np.array(tuple(line.value(a + (b - a) * 1e-3)))
        start = math.degrees(math.atan2(p[1] - c[1], p[0] - c[0]))
        way = 1 if (p[0] - c[0]) * (m[1] - c[1]) - (p[1] - c[1]) * (m[0] - c[0]) > 0 else -1
        return [["A", float(c[0]), float(c[1]), line.circle[2], start, way * math.degrees(b - a)]]
    within = line.ts[(line.ts > a + 1e-9) & (line.ts < b - 1e-9)]
    points = np.concatenate([p[None, :], line.points[(line.ts > a + 1e-9) & (line.ts < b - 1e-9)] @ axes[:2].T, q[None, :]]) if len(within) else np.array([p, q])
    size = np.hypot(*(q - p))
    if size > 1e-9:
        off = np.abs((points[:, 0] - p[0]) * (q[1] - p[1]) - (points[:, 1] - p[1]) * (q[0] - p[0])) / size
        if off.max() < 1e-4:
            return [["L", *p.tolist(), *q.tolist()]]
    elif np.ptp(points[:, 0]) + np.ptp(points[:, 1]) < 1e-6:
        return []
    return [["P", points.tolist()]]
