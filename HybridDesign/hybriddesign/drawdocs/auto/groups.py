# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a milled part (milled.py) has several times round a centre: windows with their ledges and the holes beside them, as those of an indexing plate or of a wheel for filters."""
import math

import numpy as np
import Part

from .patterns import EVEN, NEAR, askew, plane

LEAST = 3
CENTRES, STEPS = 6, 8


def _one(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, Part.Plane):
        return abs(abs(a.Axis.dot(b.Axis)) - 1) < 1e-7 and abs((a.Position - b.Position).dot(a.Axis)) < NEAR
    if isinstance(a, (Part.Cylinder, Part.Cone)):
        p, q = (o.Apex if isinstance(o, Part.Cone) else o.Center for o in (a, b))
        off = p - q if isinstance(a, Part.Cone) else (p - q) - a.Axis * (p - q).dot(a.Axis)
        return abs(abs(a.Axis.dot(b.Axis)) - 1) < 1e-7 and off.Length < NEAR and (isinstance(a, Part.Cone) or abs(a.Radius - b.Radius) < NEAR)
    if isinstance(a, (Part.Toroid, Part.Sphere)):
        return (a.Center - b.Center).Length < NEAR and all(abs(getattr(a, r, 0.0) - getattr(b, r, 0.0)) < NEAR for r in ("Radius", "MajorRadius", "MinorRadius"))
    return False


class _Rows:
    def __init__(self, near, axis, without=()):
        i, j = plane(axis)
        self.classes, self.at, self.way = [], {}, {}
        self.wall = {}
        self.faces, self.of = {}, {}
        self.area, self.box = {}, {}
        rows, faces = {}, near.faces
        for n in range(len(faces)):
            if n not in self.of and n not in without:
                heap, su = [n], faces[n].Surface
                self.of[n], self.faces[n] = n, []
                while heap:
                    m = heap.pop()
                    self.faces[n].append(m)
                    for o in {near.across(m, e) for e in faces[m].Edges} - {None}:
                        if o not in self.of and o not in without and _one(su, faces[o].Surface):
                            self.of[o] = n
                            heap.append(o)
                self.faces[n].sort()
        for n, own in self.faces.items():
            f, area = faces[n], sum(faces[m].Area for m in own)
            su, p = f.Surface, [sum(faces[m].CenterOfMass[k] * faces[m].Area for m in own) / area for k in range(3)]
            boxes = [faces[m].BoundBox for m in own]
            self.area[n] = area
            self.box[n] = [min(getattr(b, "XYZ"[k] + "Min") for b in boxes) for k in (i, j)] + [max(getattr(b, "XYZ"[k] + "Max") for b in boxes) for k in (i, j)]
            d = f.normalAt(0, 0) if isinstance(su, Part.Plane) else getattr(su, "Axis", None)
            flat, r = isinstance(su, Part.Plane), [getattr(su, name, 0.0) for name in ("Radius", "MajorRadius", "MinorRadius")]
            if isinstance(su, Part.Cone):
                r = [su.SemiAngle, 0.0, 0.0]
            d = (0.0, 0.0, 0.0) if d is None else tuple(d)
            what = (*r, p[axis], area, d[axis] if flat else abs(d[axis]))
            same = rows.setdefault(type(su).__name__, [])
            own = next((o for o in same if all(abs(a - b) < (NEAR if m != 4 else NEAR * (1 + b)) for m, (a, b) in enumerate(zip(what, o[0])))), None)
            if own is None:
                own = (what, [])
                same.append(own)
            own[1].append(n)
            self.at[n] = (p[i], p[j])
            if math.hypot(d[i], d[j]) > 1e-6:
                self.way[n] = (math.degrees(math.atan2(d[j], d[i])) % 360, 360 if flat else 180)
            if flat and abs(d[axis]) < 1e-6:
                high = max(getattr(b, "XYZ"[axis] + "Max") for b in boxes) - min(getattr(b, "XYZ"[axis] + "Min") for b in boxes)
                self.wall[n] = area / high if high > NEAR else 0.0
        self.classes = [own for same in rows.values() for _what, own in same if len(own) >= LEAST]

    def centres(self):
        found = []

        def add(c, weight):
            own = next((row for row in found if math.dist(row[0], c) < 2 * NEAR), None)
            if own is None:
                found.append([c, weight])
            else:
                own[1] += weight
        for own in self.classes:
            p = np.array([self.at[n] for n in own])
            middle = p.mean(axis=0)
            if np.ptp(np.hypot(*(p - middle).T)) < 4 * NEAR and np.hypot(*(p[0] - middle)) > NEAR:
                add(tuple(middle), len(own))
                continue
            add(tuple(middle), 0.5 * len(own))
            q = p - middle
            a = np.column_stack([2 * q, np.ones(len(q))])
            if np.linalg.matrix_rank(a, 1e-3) == 3:
                x, y, _d = np.linalg.lstsq(a, (q ** 2).sum(axis=1), rcond=None)[0]
                if np.ptp(np.hypot(*(q - (x, y)).T)) < 4 * NEAR and len(own) > 3:
                    add((middle[0] + x, middle[1] + y), len(own))
        return [row[0] for row in sorted(found, key=lambda row: -row[1])[:CENTRES]]

    def rings(self, c):
        out = []
        for own in self.classes:
            rows = []
            for n in own:
                x, y = self.at[n][0] - c[0], self.at[n][1] - c[1]
                far = math.hypot(x, y)
                if far < NEAR:
                    continue
                turn = math.degrees(math.atan2(y, x)) % 360
                way, whole = self.way.get(n, (turn, 360))
                rel = (way - turn) % whole
                ring = next((r for r in rows if abs(r[0] - far) < 2 * NEAR and abs((r[1] - rel + whole / 2) % whole - whole / 2) * math.radians(1) * far < 0.02 + NEAR), None)
                if ring is None:
                    ring = (far, rel, [])
                    rows.append(ring)
                ring[2].append((turn, n))
            out += [sorted(r[2]) for r in rows if len(r[2]) >= LEAST]
        return out


def _step(turns):
    n = len(turns)
    gaps = [(b - a) % 360 for a, b in zip(turns, turns[1:] + turns[:1])]
    for s in range(1, n // LEAST + 1):
        if n % s == 0:
            steps = [(turns[(k + s) % n] - turns[k]) % 360 for k in range(n)]
            if max(steps) - min(steps) < EVEN:
                return 360.0 * s / n, True, s, 0
    first = (max(range(n), key=lambda k: gaps[k]) + 1) % n
    own = [turns[(first + k) % n] + (360 if first + k >= n else 0) for k in range(n)]
    for s in range(1, n // LEAST + 1):
        if n % s == 0:
            steps = [own[k + s] - own[k] for k in range(n - s)]
            if max(steps) - min(steps) < EVEN:
                return sum(steps) / len(steps), False, s, first
    return None


def _pieces(near, rows, own):
    left, out = set(own), []
    while left:
        row, heap = [], [left.pop()]
        while heap:
            i = heap.pop()
            row.append(i)
            beside = {rows.of.get(near.across(m, e)) for m in rows.faces[i] for e in near.faces[m].Edges} & left
            left -= beside
            heap += beside
        out.append(sorted(row))
    return sorted(out)


class _Pattern:
    def __init__(self, near, rows, c, step, even, rings):
        self.near, self.rows, self.c, self.step, self.even = near, rows, c, step, even
        self.times = round(360 / step) if even else round(len(rings[0][0]) / rings[0][1][2])
        self.next = {}
        for ring, (own, _even, s, first) in rings:
            n = len(ring)
            s = s if not even else round(s * step / own)
            for k in range(n if even else n - s):
                self.next[ring[(first + k) % n][1]] = ring[(first + k + s) % n][1]
        self.faces = {n for ring, _own in rings for _t, n in ring}

    def turn(self, p):
        return math.degrees(math.atan2(p[1] - self.c[1], p[0] - self.c[0])) % 360

    def middle(self, own):
        weight = [self.rows.area[n] for n in own]
        return tuple(sum(w * self.rows.at[n][k] for w, n in zip(weight, own)) / sum(weight) for k in (0, 1))

    def circled(self, n):
        out = [n]
        while len(out) < self.times and out[-1] in self.next:
            out.append(self.next[out[-1]])
        return out if len(out) == self.times else None

    def rounds(self):
        pieces = _pieces(self.near, self.rows, self.faces)
        of, out, done = {n: k for k, own in enumerate(pieces) for n in own}, [], set()
        for k, own in sorted(enumerate(pieces), key=lambda row: (-sum(self.rows.wall.get(n, 0.0) for n in row[1]), row[0])):
            if k in done:
                continue
            turned = [self.circled(n) for n in own]
            if None in turned:
                own = pieces[k]
                first = [n for n in own]
                while all(n in self._before for n in first):
                    first = [self._before[n] for n in first]
                turned = [self.circled(n) for n in first]
                if None in turned:
                    continue
            row = [[t[m] for t in turned] for m in range(self.times)]
            numbers = [{of[n] for n in part} for part in row]
            done |= set().union(*numbers)
            if all(len(o) == 1 for o in numbers) and len(set().union(*numbers)) == self.times and all(
                    len(pieces[next(iter(o))]) == len(part) for o, part in zip(numbers, row)):
                out.append(row)
        return out

    @property
    def _before(self):
        return {b: a for a, b in self.next.items()}


def _box(rows, own):
    boxes = [rows.box[n] for n in own]
    return [min(b[k] for b in boxes) for k in (0, 1)] + [max(b[k] for b in boxes) for k in (2, 3)]


def _gap(a, b):
    return math.hypot(max(0.0, a[0] - b[2], b[0] - a[2]), max(0.0, a[1] - b[3], b[1] - a[3]))


def _odd(v):
    return 0 if abs(2 * v - round(2 * v)) < 4 * NEAR else 1 if abs(10 * v - round(10 * v)) < 10 * NEAR else 2


def _belongs(pattern, rounds, row, m, off, about):
    if abs(off) < EVEN:
        return True
    p = pattern.middle(row[m])
    far, (u, v) = math.dist(p, pattern.c), (about[k] - pattern.c[k] for k in (0, 1))
    r = math.hypot(u, v)
    for other in rounds:
        q = pattern.middle(other[0])
        if other is not row and abs(math.dist(q, pattern.c) - far) < 2 * NEAR and len(other[0]) == len(row[m]) and any(
                abs((pattern.turn(pattern.middle(part)) - pattern.turn(p) + 2 * off + 180) % 360 - 180) < EVEN for part in other):
            return True
    x, y = p[0] - pattern.c[0], p[1] - pattern.c[1]
    along, across = (x * u + y * v) / r - r, (y * u - x * v) / r
    return _odd(abs(across)) + _odd(along) < _odd(2 * far) + _odd(askew(pattern.turn(p)))


def _together(pattern, rounds):
    left, out = list(rounds), []
    size = lambda b: max(b[2] - b[0], b[3] - b[1])
    while left:
        own = [list(part) for part in left.pop(0)]
        about = pattern.middle(own[0])
        turns = [pattern.turn(pattern.middle(part)) for part in own]
        box = _box(pattern.rows, own[0])
        more = True
        while more:
            more = False
            for row in list(left):
                off = [(pattern.turn(pattern.middle(part)) - turns[0] + 180) % 360 - 180 for part in row]
                m = min(range(len(row)), key=lambda k: (round(abs(off[k]), 3), -off[k]))
                if not pattern.even and m:
                    continue
                one = _box(pattern.rows, row[m])
                if _gap(box, one) < 0.5 * size(box) + 2.0 and _belongs(pattern, rounds, row, m, off[m], about):
                    for k, part in enumerate(own):
                        part += row[(m + k) % len(row)]
                    box = [min(box[0], one[0]), min(box[1], one[1]), max(box[2], one[2]), max(box[3], one[3])]
                    left.remove(row)
                    more = True
        out.append((own, turns))
    return out


def _straight(pattern, own, turn):
    count = {}
    for n in own:
        if pattern.rows.wall.get(n, 0.0) > NEAR:
            off = askew(pattern.rows.way[n][0] - turn)
            key = next((k for k in count if abs(askew(k - off)) < EVEN), off)
            count[key] = count.get(key, 0.0) + pattern.rows.wall[n]
    return turn + (max(count, key=lambda k: (round(count[k], 3), -abs(k))) if count else 0.0)


def find(near, axis, known, without=()):
    rows, out, taken = _Rows(near, axis, without), [], set()
    i, j = plane(axis)
    for c in rows.centres():
        rings = [(ring, step) for ring in rows.rings(c) if not {n for _t, n in ring} & taken for step in (_step([t for t, _n in ring]),) if step]
        steps = {}
        for ring, (step, even, s, _first) in rings:
            key = next((k for k in steps if abs(k[0] - step) < EVEN and k[1:] == (even, 0 if even else len(ring) // s)), (step, even, 0 if even else len(ring) // s))
            steps[key] = steps.get(key, 0) + len(ring)
        for step, even, times in sorted(steps, key=lambda k: (-steps[k], k[0]))[:STEPS]:
            if even:
                own = [r for r in rings if r[1][1] and abs(step / r[1][0] - round(step / r[1][0])) < 1e-3]
            else:
                own = [r for r in rings if not r[1][1] and abs(r[1][0] - step) < EVEN and len(r[0]) // r[1][2] == times]
            own = [r for r in own if not {n for _t, n in r[0]} & taken]
            if not own:
                continue
            pattern = _Pattern(near, rows, c, step, even, own)
            rounds = pattern.rounds()
            for groups, turns in _together(pattern, rounds):
                if known([i for n in groups[0] for i in rows.faces[n]]):
                    continue
                first = _straight(pattern, groups[0], turns[0])
                at = {i: round(float(c[0]), 5) + 0.0, j: round(float(c[1]), 5) + 0.0}
                row = {"axis": axis, "c": [at.get(k) for k in range(3)], "step": float(step), "even": even,
                       "turns": [(first + step * k) % 360 for k in range(pattern.times)], "faces": [[rows.faces[n] for n in own] for own in groups]}
                out.append(row)
                taken |= {n for part in groups for n in part}
    return out
