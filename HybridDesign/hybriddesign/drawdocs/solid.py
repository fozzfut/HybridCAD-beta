# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Questions about a solid the kernel takes long to answer, some thousands of which a drawing asks: is a point inside it, how far does a flat face reach."""
import math

import numpy as np
import Part

NEAR = 1e-3
SAG = 0.02
_kept = []


def skin(shape):
    for own, made in _kept:
        if own.isSame(shape):
            return made
    made = Skin(shape)
    _kept[:] = [(shape, made)] + _kept[:1]
    return made


def moved(shape, made, axes, shift):
    found = Skin.__new__(Skin)
    found.solid, found.own, found.nets, found.found = made, skin(shape).own, [None] * 3, {}
    turn = np.array([tuple(v) for v in axes])
    found.triangles = skin(shape).triangles @ turn.T + np.array(tuple(shift))
    if np.linalg.det(turn) < 0:
        found.triangles = found.triangles[:, ::-1]
    _kept[:] = [(made, found)] + _kept[:1]


def rows(points):
    return np.array([(p.x, p.y, p.z) for p in points], dtype=float).reshape(-1, 3)


class Net:
    def __init__(self, x, y, cells):
        self.lo = np.array([x.min(), y.min()])
        self.size = np.maximum(np.array([x.max(), y.max()]) - self.lo, 1e-9) / cells
        self.cells = cells
        i0, i1 = self.at(x.min(axis=1) - 1e-6, 0), self.at(x.max(axis=1) + 1e-6, 0)
        j0, j1 = self.at(y.min(axis=1) - 1e-6, 1), self.at(y.max(axis=1) + 1e-6, 1)
        wide, high = i1 - i0 + 1, j1 - j0 + 1
        own = np.repeat(np.arange(len(x)), wide * high)
        step = np.arange(len(own)) - np.repeat(np.cumsum(wide * high) - wide * high, wide * high)
        square = (i0[own] + step % wide[own]) * cells + j0[own] + step // wide[own]
        order = np.argsort(square, kind="stable")
        self.rows = own[order]
        self.start = np.searchsorted(square[order], np.arange(cells * cells + 1))

    def at(self, v, n):
        return np.clip(((v - self.lo[n]) / self.size[n]).astype(int), 0, self.cells - 1)

    def pairs(self, u, v):
        mine = self.at(u, 0) * self.cells + self.at(v, 1)
        count = self.start[mine + 1] - self.start[mine]
        who = np.repeat(np.arange(len(u)), count)
        return who, self.rows[np.repeat(self.start[mine], count) + np.arange(len(who)) - np.repeat(np.cumsum(count) - count, count)]


class Skin:
    def __init__(self, shape):
        self.solid = shape.copy()
        self.solid.tessellate(SAG)
        found, own = [], []
        for n, face in enumerate(self.solid.Faces):
            points, facets = face.tessellate(SAG)
            if facets:
                found.append(rows(points)[np.array(facets, dtype=int)])
                own.append(np.full(len(facets), n))
        self.triangles = np.concatenate(found) if found else np.zeros((0, 3, 3))
        self.own = np.concatenate(own) if own else np.zeros(0, dtype=int)
        self.nets, self.found = [None] * 3, {}

    def _net(self, a):
        if self.nets[a] is None:
            i, j = [n for n in range(3) if n != a]
            q = self.triangles
            area = (q[:, 1, i] - q[:, 0, i]) * (q[:, 2, j] - q[:, 0, j]) - (q[:, 2, i] - q[:, 0, i]) * (q[:, 1, j] - q[:, 0, j])
            keep = np.abs(area) > 1e-9
            q = q[keep]
            self.nets[a] = Net(q[:, :, i], q[:, :, j], 64), q[:, :, i], q[:, :, j], q[:, :, a], area[keep]
        return self.nets[a]

    def through(self, a, p):
        return [h for h, _out in self._hits(a, p)]

    def _hits(self, a, p):
        i, j = [n for n in range(3) if n != a]
        u, v = p[i], p[j]
        key = (a, round(u, 4), round(v, 4))
        if key not in self.found:
            net, x, y, z, area = self._net(a)
            _who, k = net.pairs(np.array([u]), np.array([v]))
            x, y, z, area = x[k], y[k], z[k], area[k]
            b = ((u - x[:, 0]) * (y[:, 2] - y[:, 0]) - (x[:, 2] - x[:, 0]) * (v - y[:, 0])) / area
            c = ((x[:, 1] - x[:, 0]) * (v - y[:, 0]) - (u - x[:, 0]) * (y[:, 1] - y[:, 0])) / area
            hit = (b > -1e-9) & (c > -1e-9) & (b + c < 1 + 1e-9)
            at = (z[:, 0] + b * (z[:, 1] - z[:, 0]) + c * (z[:, 2] - z[:, 0]))[hit]
            outward = (area[hit] > 0) == (a != 1)
            places = []
            for n in np.argsort(at):
                if not places or at[n] - places[-1][1] > NEAR:
                    places.append([at[n], at[n], set()])
                places[-1][1] = at[n]
                places[-1][2].add(bool(outward[n]))
            self.found[key] = [(float(h), ways.pop()) for h, _last, ways in places if len(ways) == 1]
        return self.found[key]

    def inside(self, p, axes=(2, 1, 0)):
        for a in axes:
            found = self._hits(a, p)
            if len(found) % 2 == 0 and all(out == bool(n % 2) for n, (_h, out) in enumerate(found)):
                return sum(h < p[a] for h, _out in found) % 2 == 1
        return self.solid.isInside(p, 1e-6, False)


def flat_box(face):
    rows = []
    for e in face.OuterWire.Edges:
        rows += [v.Point for v in e.Vertexes]
        cu = e.Curve
        if isinstance(cu, (Part.Line, Part.LineSegment)):
            continue
        if not isinstance(cu, (Part.Circle, Part.Ellipse)):
            return None
        big, small = (cu.Radius, cu.Radius) if isinstance(cu, Part.Circle) else (cu.MajorRadius, cu.MinorRadius)
        a, b = e.FirstParameter, e.LastParameter
        for n in range(3):
            t = math.atan2(small * cu.YAxis[n], big * cu.XAxis[n])
            rows += [e.valueAt(t + k * math.pi) for k in range(-4, 5) if a < t + k * math.pi < b]
    return [[min(p[n] for p in rows), max(p[n] for p in rows)] for n in range(3)]
