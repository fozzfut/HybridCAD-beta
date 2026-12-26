# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a milled part is made of: flat faces square to three directions, holes along them, roundings, chamfers; and its views."""
import itertools
import math

import FreeCAD as App
import numpy as np
import Part

from .. import progress, solid
from ..eskd import fc_export
from . import patterns, turned

V = App.Vector
NEAR = 1e-3

VIEWS = {"front": ((0, 1), (1, 1), (2, 1)), "left": ((2, 1), (1, 1), (0, -1)), "right": ((2, -1), (1, 1), (0, 1)),
         "top": ((0, 1), (2, -1), (1, 1)), "bottom": ((0, 1), (2, 1), (1, -1)), "back": ((0, -1), (1, 1), (2, -1)),
         "cutx": ((2, 1), (1, 1), (0, -1)), "cuty": ((0, 1), (2, -1), (1, 1))}
COST = {"front": 0.0, "left": 1.0, "top": 1.0, "right": 1.2, "bottom": 1.25, "back": 1.6, "cutx": 1.15, "cuty": 1.15}

ISO = ((0.7071067812, 0, -0.7071067812), (-0.4082482905, 0.8164965809, -0.4082482905), (0.5773502692, 0.5773502692, 0.5773502692))
SHEET = 6.0


def uv(view, p, size):
    return [None if p[a] is None else round(s * p[a] + (0 if s > 0 else size[a]), 6) for a, s in VIEWS[view][:2]]


def level(view, axis):
    return next((n for n in (0, 1) if VIEWS[view][n][0] == axis), None)


class Lines:
    def __init__(self, lines, cut=None):
        self.cut = cut
        self.straight = ({}, {})
        self.arcs, self.ends = [], set()
        for line in lines:
            if line[0] == "L":
                x1, y1, x2, y2 = line[1:]
                self.ends |= {(round(x1, 2), round(y1, 2)), (round(x2, 2), round(y2, 2))}
                for n, (a, b, c, d) in enumerate(((x1, x2, y1, y2), (y1, y2, x1, x2))):
                    if abs(a - b) < NEAR:
                        self.straight[n].setdefault(round(a, 2), []).append((a, *sorted((c, d))))
            elif line[0] == "A":
                self.arcs.append(line[1:])

    def at(self, n, c, lo, hi):
        out = []
        for key in {round(c - 0.004, 2), round(c, 2), round(c + 0.004, 2)}:
            for a, p, q in self.straight[n].get(key, ()):
                p, q = max(p, lo), min(q, hi)
                if abs(a - c) < 2 * NEAR and q - p > 0.02:
                    out.append([p, q])
        return sorted(out)

    def circle(self, u, v, r=None, least=60):
        found = {}
        for cx, cy, rr, _a, sweep in self.arcs:
            if abs(cx - u) < 0.01 and abs(cy - v) < 0.01 and (r is None or abs(rr - r) < 0.01):
                found[round(rr, 3)] = found.get(round(rr, 3), 0) + abs(sweep)
        return max((rr for rr, sweep in found.items() if sweep > least), default=None)


def _spot(p):
    return [round(p.x, 5) + 0.0, round(p.y, 5) + 0.0, round(p.z, 5) + 0.0]


def _axis(v):
    return next((a for a in range(3) if abs(abs(v[a]) - 1) < 1e-7), None)


def _holes(stacks, frame, start):
    rows = []
    for st in stacks:
        a, foot = V(*st["a"]), V(*st["foot"])
        along = [a.dot(f) for f in frame]
        k = _axis(along)
        if k is None:
            continue
        way = 1 if along[k] > 0 else -1
        at = lambda t, k=k, way=way, foot=foot: round(foot.dot(frame[k]) + way * t - start[k], 4)
        c = [round(foot.dot(f) - s, 5) + 0.0 for f, s in zip(frame, start)]
        c[k] = None
        segs = turned._pieces(st, at)
        rows.append((k, c, segs, [st["open0"], st["open1"]][::way], turned._thread(st, at)))

    def crossed(k, c, lo, hi):
        for m, d, segs, _open, _thread in rows:
            if m != k:
                r = max(s[e][1] for s in segs for e in "pq")
                n = 3 - k - m
                if abs(c[n] - d[n]) < r and abs((lo + hi) / 2 - d[k]) < r and hi - lo < 2 * r + NEAR and \
                        segs[0]["p"][0] < c[m] < segs[-1]["q"][0]:
                    return True
        return False
    out = []
    for k, c, segs, ends, thread in rows:
        parts = [[]]
        for s in segs:
            last = parts[-1][-1] if parts[-1] else None
            if last and s["p"][0] > last["q"][0] + NEAR:
                if s["kind"] == last["kind"] == "cyl" and abs(s["p"][1] - last["q"][1]) < NEAR and crossed(k, c, last["q"][0], s["p"][0]):
                    last["q"] = s["q"]
                    continue
                parts.append([])
            parts[-1].append(s)
        for own in parts:
            ways = [bool(ends[0]) if own is parts[0] else True, bool(ends[1]) if own is parts[-1] else True]
            wide = [max(own[0][e][1] for e in "pq"), max(own[-1][e][1] for e in "pq")]
            sides = [w for w, is_open in zip((-1, 1), ways) if is_open]
            if len(sides) == 2 and abs(wide[0] - wide[1]) > NEAR:
                sides = [-1 if wide[0] > wide[1] else 1]
            out.append(dict({"axis": k, "c": c, "segs": own, "open": ways, "ways": sides, "faces": [], "twin": None}, **thread))
    return out


def _twins(holes):
    for n, h in enumerate(holes):
        for m, o in enumerate(holes[:n]):
            if o["axis"] == h["axis"] and o["c"] == h["c"] and o["twin"] is None and sorted(o["ways"] + h["ways"]) == [-1, 1] and \
                    not all(o["open"]) and not all(h["open"]) and _drilled(o) == _drilled(h):
                h["twin"], o["twin"] = m, n


def _drilled(h):
    low = h["ways"][0] < 0
    start = h["segs"][0]["p"][0] if low else h["segs"][-1]["q"][0]
    segs = [[(round(abs(s[e][0] - start), 3), round(s[e][1], 3)) for e in ("pq" if low else "qp")] for s in (h["segs"] if low else h["segs"][::-1])]
    return segs, {k: v for k, v in (h.get("thread") or {}).items() if k != "x"}


def _about(f, su):
    if isinstance(su, (Part.Cylinder, Part.Cone)):
        return su.Apex if isinstance(su, Part.Cone) else su.Center
    cu = f.Edges[0].Curve if isinstance(su, Part.Plane) else None
    return cu.Center if isinstance(cu, Part.Circle) else None


def _of_hole(f, su, at, h):
    k, at = h["axis"], at[h["axis"]]
    lo, hi = h["segs"][0]["p"][0], h["segs"][-1]["q"][0]
    about = lambda p: all(abs(p[a] - h["c"][a]) < NEAR for a in range(3) if a != k)
    if isinstance(su, Part.Plane):
        if not lo - NEAR < at < hi + NEAR or _axis(f.normalAt(0, 0)) != k or \
                not all(isinstance(e.Curve, Part.Circle) and about(e.Curve.Center) for e in f.OuterWire.Edges):
            return False
        return lo + NEAR < at < hi - NEAR or not h["open"][0] and abs(at - lo) < NEAR or not h["open"][1] and abs(at - hi) < NEAR
    if not isinstance(su, (Part.Cylinder, Part.Cone)) or _axis(su.Axis) != k:
        return False
    if isinstance(su, Part.Cylinder) and not any(s["kind"] == "cyl" and abs(s["p"][1] - su.Radius) < NEAR for s in h["segs"]):
        return False
    if isinstance(su, Part.Cone):
        t, r, a = su.Center[k], su.Radius, su.SemiAngle
        v0, v1 = f.ParameterRange[2:]
        ends = [(t + su.Axis[k] * v * math.cos(a), r + v * math.sin(a)) for v in (v0, v1)]
        on = lambda s, t, r: abs(s["p"][1] + (s["q"][1] - s["p"][1]) * (t - s["p"][0]) / (s["q"][0] - s["p"][0]) - r) < NEAR
        if not any(s["kind"] == "cone" and s["q"][0] - s["p"][0] > NEAR and all(on(s, *e) for e in ends) for s in h["segs"]):
            return False
    return about(su.Apex if isinstance(su, Part.Cone) else su.Center) and lo - NEAR < at < hi + NEAR


def _whole(near, planes):
    of = {p["faces"][0]: p for p in planes}
    for i in list(of):
        for e in near.faces[i].Edges:
            p, o = of[i], of.get(near.across(i, e))
            if o is not None and o is not p and (o["axis"], o["way"]) == (p["axis"], p["way"]) and abs(o["at"] - p["at"]) < NEAR:
                p["faces"] = sorted(p["faces"] + o["faces"])
                p["box"] = [[min(a[0], b[0]), max(a[1], b[1])] for a, b in zip(p["box"], o["box"])]
                of.update(dict.fromkeys(o["faces"], p))
    return [p for p in planes if of[p["faces"][0]] is p]


def _bottoms(near, planes):
    faces, skin = near.faces, solid.skin(near.shape)

    def reach(j, a):
        bb = faces[j].BoundBox
        return getattr(bb, "XYZ"[a] + "Min"), getattr(bb, "XYZ"[a] + "Max")

    def upright(j, a):
        su = faces[j].Surface
        return isinstance(su, Part.Plane) and abs(faces[j].normalAt(0, 0)[a]) < 1e-6 or isinstance(su, Part.Cylinder) and _axis(su.Axis) == a

    def top(j, a, way, at):
        ends = reach(j, a)
        end = ends[1 if way > 0 else 0]
        if (end - at) * way < NEAR or abs(ends[0 if way > 0 else 1] - at) > 5:
            return None
        for e in faces[j].Edges:
            if all(abs(v.Point[a] - end) < NEAR for v in e.Vertexes):
                k = near.across(j, e)
                if k is not None and not upright(k, a) and _axis(faces[k].normalAt(0, 0) if isinstance(faces[k].Surface, Part.Plane) else V()) != a:
                    far = reach(k, a)[1 if way > 0 else 0]
                    if 0 < (far - end) * way < 5:
                        return far
        return end
    for p in planes:
        a, way, tops, walls = p["axis"], p["way"], [], set()
        for i in p["faces"]:
            for e in faces[i].OuterWire.Edges:
                j = near.across(i, e)
                if j in p["faces"]:
                    continue
                beside = [j] if j is None or upright(j, a) else [k for k in {near.across(j, o) for o in faces[j].Edges} - {None, i} if upright(k, a)]
                found = [(t, k) for k in beside if k is not None for t in (top(k, a, way, p["at"]),) if t is not None]
                if not found:
                    tops = None
                    break
                tops.append(max((t for t, _k in found), key=lambda t: t * way))
                walls |= {k for _t, k in found}
            if tops is None:
                break
        if tops:
            corners = skin.triangles[np.isin(skin.own, p["faces"])]
            sides = np.linalg.norm(corners - np.roll(corners, 1, axis=1), axis=2)
            double = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1)
            spots = np.round(corners[np.argsort(-double / sides.sum(axis=1), kind="stable")[:6]].mean(axis=1), 3).tolist()
            spots = [q for q in spots if not any((h - p["at"]) * way > NEAR for h in skin.through(a, V(*q)))]
            area = float(double.sum()) / 2
            if spots and area > 1:
                p.update(mouth=round(min(tops, key=lambda t: t * way), 5) + 0.0, spots=spots, area=round(area, 1), walls=sorted(walls))


class _Neighbours:
    def __init__(self, shape):
        self.shape, self.faces = shape, shape.Faces
        self.at = {}
        for i, f in enumerate(self.faces):
            for e in f.Edges:
                self.at.setdefault(fc_export._ekey(e), []).append((i, e))

    def across(self, i, e):
        return next((j for j, o in self.at[fc_export._ekey(e)] if j != i and o.isSame(e)), None)

    def smooth(self, i, j, e):
        p = e.valueAt((e.FirstParameter + e.LastParameter) / 2)
        ns = [self.faces[n].normalAt(*self.faces[n].Surface.parameter(p)) for n in (i, j)]
        return ns[0].dot(ns[1]) > 1 - 1e-6


def _rounds(near, left):
    rows, rest, faces = {}, [], near.faces
    for i in left:
        f = faces[i]
        su = f.Surface
        k = _axis(su.Axis) if isinstance(su, Part.Cylinder) else None
        if k is None:
            rest.append(i)
            continue
        u0, u1, v0, v1 = f.ParameterRange
        out = f.valueAt((u0 + u1) / 2, (v0 + v1) / 2) - su.Center
        out[k] = 0.0
        inner = f.normalAt((u0 + u1) / 2, (v0 + v1) / 2).dot(out) < 0
        rows[i] = {"axis": k, "c": _spot(su.Center), "r": round(su.Radius, 5), "inner": inner, "faces": [i], "sweep": math.degrees(u1 - u0),
                   "span": sorted((round(f.BoundBox.__getattribute__("XYZ"[k] + "Min"), 4), round(f.BoundBox.__getattribute__("XYZ"[k] + "Max"), 4)))}
    joined = {}
    for i, row in rows.items():
        for e in faces[i].Edges:
            if not isinstance(e.Curve, (Part.Line, Part.LineSegment)):
                continue
            j = near.across(i, e)
            if j in rows and rows[j]["axis"] == row["axis"] and abs(rows[j]["r"] - row["r"]) < NEAR and all(
                    abs(a - b) < NEAR for n, (a, b) in enumerate(zip(row["c"], rows[j]["c"])) if n != row["axis"]):
                joined.setdefault(i, set()).add(j)
    done, out = set(), []
    for i in rows:
        if i in done:
            continue
        group, more = {i}, [i]
        while more:
            for j in joined.get(more.pop(), ()):
                if j not in group:
                    group.add(j)
                    more.append(j)
        done |= group
        row = dict(rows[i], faces=sorted(group), sweep=round(sum(rows[j]["sweep"] for j in group), 4))
        k, borders, smooth, beside = row["axis"], [], [], set()
        for j in group:
            for e in faces[j].Edges:
                m = near.across(j, e)
                if isinstance(e.Curve, (Part.Line, Part.LineSegment)) and m is not None and m not in group:
                    p = _spot(e.Vertexes[0].Point)
                    p[k] = None
                    if p not in borders:
                        borders.append(p)
                        smooth.append(near.smooth(j, m, e))
                        beside.add(m)
        row["c"][k] = None
        f = faces[min(group)]
        mid = _spot(f.valueAt(sum(f.ParameterRange[:2]) / 2, sum(f.ParameterRange[2:]) / 2))
        mid[k] = None
        if len(borders) == 2 and len(group) > 1:
            c, a, b = row["c"], borders[0], borders[1]
            half = [((a[n] + b[n]) / 2 - c[n]) if n != k else 0.0 for n in range(3)]
            size = math.sqrt(sum(v * v for v in half))
            if size > NEAR:
                way = 1 if row["sweep"] < 180 else -1
                mid = [None if n == k else c[n] + way * half[n] * row["r"] / size for n in range(3)]
        row.update(ends=borders, mid=mid)
        row["kind"] = "boss" if row["sweep"] > 359.9 else "arc" if len(borders) != 2 or not all(smooth) else \
            "end" if abs(row["sweep"] - 180) < 0.01 else "fillet" if row["sweep"] < 180 else "arc"
        if row["kind"] == "fillet" and any(m in rows and rows[m]["axis"] == k and rows[m]["r"] < row["r"] - NEAR for m in beside):
            row["kind"] = "arc"
        out.append(row)
    return out, rest


def _slants(near, left):
    out, rest = [], []
    for i in left:
        f = near.faces[i]
        n = f.normalAt(0, 0) if isinstance(f.Surface, Part.Plane) else None
        k = next((a for a in range(3) if abs(n[a]) < 1e-7), None) if n is not None else None
        if k is None:
            rest.append(i)
            continue
        run = V(*[1.0 if a == k else 0.0 for a in range(3)]).cross(n)
        pts = sorted((v.Point for v in f.Vertexes), key=lambda p: p.dot(run))
        p, q = _spot(pts[0]), _spot(pts[-1])
        ks = [v.Point[k] for v in f.Vertexes]
        p[k] = q[k] = None
        legs = [abs(p[a] - q[a]) for a in range(3) if a != k]
        angle = math.degrees(math.atan2(min(legs), max(legs)))
        square = True
        for e in f.Edges:
            j = near.across(i, e)
            if isinstance(e.Curve, (Part.Line, Part.LineSegment)) and j is not None:
                d = e.Vertexes[-1].Point - e.Vertexes[0].Point
                if abs(d[k]) > 0.999 * d.Length and _axis(near.faces[j].normalAt(0, 0) if isinstance(near.faces[j].Surface, Part.Plane) else d) is None:
                    square = False
        chamfer = None
        if square and (abs(angle - 45) < 1e-3 or max(legs) <= 5 and abs(angle * 2 - round(angle * 2)) < 1e-3):
            chamfer = [round(max(legs) if abs(angle - 45) > 1e-3 else legs[0], 4), round(angle, 3)]
        out.append({"axis": k, "p": p, "q": q, "n": [round(v, 9) + 0.0 for v in n], "chamfer": chamfer, "span": [round(min(ks), 4), round(max(ks), 4)],
                    "faces": [i]})
    return out, rest


def _blends(near, left, rounds, slants):
    rest = []
    for i in left:
        su = near.faces[i].Surface
        r = su.MinorRadius if isinstance(su, Part.Toroid) else su.Radius if isinstance(su, Part.Sphere) else None
        beside = {near.across(i, e) for e in near.faces[i].Edges} - {None}
        row = None
        if r is not None:
            row = next((o for o in rounds if abs(o["r"] - r) < NEAR and beside & set(o["faces"])), None) or next(
                (o for o in rounds if abs(o["r"] - r) < NEAR), None)
        elif isinstance(su, Part.Cone) and abs(abs(math.degrees(su.SemiAngle)) - 45) < 1e-3:
            row = next((o for o in slants if o["chamfer"] and beside & set(o["faces"])), None)
        elif isinstance(su, Part.Plane) and beside and all(any(j in o["faces"] for o in slants if o["chamfer"]) for j in beside):
            row = next(o for o in slants if o["chamfer"] and beside & set(o["faces"]))
        if row is None:
            rest.append(i)
        else:
            row["faces"] = sorted(row["faces"] + [i])
    return rest


def _loops(near, slants):
    rows = [o for o in slants if o["chamfer"]]
    for n, o in enumerate(rows):
        o["loop"] = n
    of = {i: o for o in rows for i in o["faces"]}
    for i, o in of.items():
        for e in near.faces[i].Edges:
            other = of.get(near.across(i, e))
            if other and other["loop"] != o["loop"] and other["chamfer"] == o["chamfer"]:
                old = other["loop"]
                for q in rows:
                    q["loop"] = o["loop"] if q["loop"] == old else q["loop"]


def _outlines(near, planes, holes):
    levels, discs = {}, []
    for p in planes:
        levels.setdefault((p["axis"], round(p["at"], 2)), []).append(p)
    for h in holes:
        ends = [(s["kind"], *s[e]) for s in h["segs"] for e in "pq"]
        steps = [(a[1], max(a[2], b[2])) for a, b in zip(ends[1::2], ends[2::2]) if abs(a[1] - b[1]) < NEAR and abs(a[2] - b[2]) > NEAR]
        steps += [(kind[1], kind[2]) for kind, is_open in zip((ends[0], ends[-1]), h["open"]) if not is_open and kind[0] == "cyl"]
        for at, r in steps if h["axis"] == 2 else ():
            if (2, round(at, 2)) in levels:
                x, y = h["c"][:2]
                circle = [[round(x + r * math.cos(t * math.pi / 36), 3), round(y + r * math.sin(t * math.pi / 36), 3)] for t in range(73)]
                discs.append({"axis": 2, "at": at, "outline": [circle], "box": [[x - r, x + r], [y - r, y + r], [at, at]]})
    for (a, _at), own in levels.items():
        if any("mouth" in p for p in own) or a == 2 and (len(own) > 1 or any(abs(d["at"] - own[0]["at"]) < NEAR for d in discs)):
            i, j = (n for n in range(3) if n != a)
            for p in own:
                p["outline"] = [[[round(q[i], 3), round(q[j], 3)] for q in w.discretize(Deflection=0.02)] for n in p["faces"] for w in near.faces[n].Wires]
                p.setdefault("area", round(sum(near.faces[n].Area for n in p["faces"]), 1))
    return discs


def _slots(rounds, planes, slants):
    ends = [r for r in rounds if r["kind"] == "end" and r["inner"]]
    out = []

    def walls(row, a, b):
        k, r = row["axis"], row["r"]
        i, j = [n for n in range(3) if n != k]
        size = math.dist((a[i], a[j]), (b[i], b[j]))
        u = ((b[i] - a[i]) / size, (b[j] - a[j]) / size)
        found = []
        for p in planes:
            n = p["axis"]
            if n == k or abs(u[(i, j).index(n)]) > 1e-6 or abs(abs(p["at"] - a[n]) - r) > NEAR:
                continue
            m = j if n == i else i
            lo, hi = sorted((a[m], b[m]))
            if p["box"][m][0] > lo - NEAR and p["box"][m][1] < hi + NEAR and p["box"][k][0] < row["span"][1] - NEAR and p["box"][k][1] > row["span"][0] + NEAR:
                found.append(p)
        for s in slants:
            if s["axis"] == k and all(abs(abs((e[i] - a[i]) * u[1] - (e[j] - a[j]) * u[0]) - r) < NEAR and
                                      -NEAR < (e[i] - a[i]) * u[0] + (e[j] - a[j]) * u[1] < size + NEAR for e in (s["p"], s["q"])):
                found.append(s)
        return found
    left = list(ends)
    while left:
        a = left.pop(0)
        i, j = [n for n in range(3) if n != a["axis"]]
        look = [a["mid"][n] - a["c"][n] for n in (i, j)]
        best = None
        for b in left:
            d = [b["c"][n] - a["c"][n] for n in (i, j)]
            size = math.hypot(*d)
            if b["axis"] != a["axis"] or abs(b["r"] - a["r"]) > NEAR or size < NEAR or b["span"] != a["span"]:
                continue
            if abs(d[0] * look[1] - d[1] * look[0]) < NEAR * size and d[0] * look[0] + d[1] * look[1] < 0 and (best is None or size < best[0]) and \
                    len(walls(a, a["c"], b["c"])) >= 2:
                best = (size, b)
        if best:
            b = best[1]
            left.remove(b)
            own = walls(a, a["c"], b["c"])
            row = {"axis": a["axis"], "c": sorted((a["c"], b["c"]), key=lambda c: [v or 0 for v in c]), "r": a["r"], "span": a["span"], "open": None,
                   "faces": sorted(a["faces"] + b["faces"] + [n for w in own for n in w["faces"]])}
            for w in own:
                (planes if w in planes else slants).remove(w)
            rounds.remove(a)
            rounds.remove(b)
            out.append(row)
    return out


def _inner(face):
    c = face.CenterOfMass
    rows = [c] + [c + (e.valueAt((e.FirstParameter + e.LastParameter) / 2) - c) * t for t in (0.5, 0.85) for e in face.OuterWire.Edges[:6]]
    return [p for p in rows if face.isInside(p, 1e-5, False)]


def _gaps(shape, faces, planes):
    skin, inner = solid.skin(shape), [None] * len(planes)

    def points(n):
        if inner[n] is None:
            inner[n] = [p for i in planes[n]["faces"] for p in _inner(faces[i])]
        return inner[n]
    pairs = set()
    for m, p in enumerate(planes):
        a = p["axis"]
        i, j = [k for k in range(3) if k != a]
        others = [n for n, q in enumerate(planes) if q["axis"] == a and q["way"] != p["way"]]
        for c in points(m):
            for up in (True, False):
                at = next((h for h in (skin.through(a, c) if up else skin.through(a, c)[::-1]) if (h > p["at"] + NEAR if up else h < p["at"] - NEAR)), None)
                if at is not None:
                    n = next((n for n in others if abs(planes[n]["at"] - at) < NEAR and all(
                        planes[n]["box"][k][0] - NEAR < c[k] < planes[n]["box"][k][1] + NEAR for k in (i, j))), None)
                    if n is not None:
                        pairs.add((m, n) if up else (n, m))
    out = []
    for m, n in sorted(pairs, key=lambda x: (planes[x[0]]["axis"], planes[x[0]]["at"], planes[x[1]]["at"], x)):
        p, q = planes[m], planes[n]
        a, lo, hi, void = p["axis"], p["at"], q["at"], p["way"] > 0
        i, j = [k for k in range(3) if k != a]
        both = [[max(p["box"][k][0], q["box"][k][0]), min(p["box"][k][1], q["box"][k][1])] for k in (i, j)]
        wide = [e - s for s, e in both]
        if min(wide) < 0.05:
            continue

        spots = [c for own in (points(m), points(n)) for c in [c for c in own if all(
            lo_ < c[k] < hi_ for k, (lo_, hi_) in zip((i, j), both))][:4]]
        count = 0
        for c, f in zip(spots, itertools.cycle((0.5, 0.3, 0.7, 0.45, 0.55))):
            at = V(c)
            at[a] = lo + (hi - lo) * f
            count += skin.inside(at, (a,)) != void
        if spots and count >= 0.75 * len(spots):
            out.append({"axis": a, "planes": [m, n], "void": void, "wide": [round(w, 4) for w in wide]})
    return out


def places(part):
    out = [[], [], []]
    fans = part["fans"]
    of_fans = {kind: {n for f in fans for n in f[kind]} for kind in ("planes", "slants", "slots", "arcs")}

    def add(a, at, mark):
        row = next((r for r in out[a] if abs(r["at"] - at) < NEAR), None)
        if row is None:
            row = {"at": at, "marks": []}
            out[a].append(row)
        row["marks"].append(mark)
    for n, p in enumerate(part["planes"]):
        if n not in of_fans["planes"]:
            add(p["axis"], p["at"], ("plane", n))
    for n, f in enumerate(fans):
        for a in patterns.plane(f["axis"]):
            add(a, f["c"][a], ("fan", n))
    for n, h in enumerate(part["holes"]):
        for a in range(3):
            if a != h["axis"]:
                add(a, h["c"][a], ("hole", n))
    for n, s in enumerate(part["slots"]):
        for e, c in enumerate(s["c"] if n not in of_fans["slots"] else ()):
            for a in range(3):
                if a != s["axis"]:
                    add(a, c[a], ("slot", n, e))
    for n, r in enumerate(part["rounds"]):
        if r["kind"] == "fillet":
            continue
        for a in range(3):
            if a != r["axis"]:
                if n not in of_fans["arcs"]:
                    add(a, r["c"][a], ("round", n))
                for side in (-1, 1):
                    at = r["c"][a] + side * r["r"]
                    if min(abs(at), abs(at - part["size"][a])) < NEAR:
                        add(a, round(at, 5) + 0.0, ("tip", n, side))
    for n, s in enumerate(part["slants"]):
        if not s["chamfer"] and n not in of_fans["slants"]:
            for a in range(3):
                if a != s["axis"]:
                    for e in "pq":
                        add(a, s[e][a], ("slant", n, e))
    for rows in out:
        rows.sort(key=lambda r: r["at"])
    return out


def apart(r):
    return r["kind"] == "arc" and r["sweep"] <= 170


def seen(part, view, lines, axis, at, mark):
    size, n = part["size"], level(view, axis)
    if n is None:
        return []
    kind, m = mark[:2]
    toward, side = VIEWS[view][2]
    if kind == "plane":
        p = part["planes"][m]
        b, s = VIEWS[view][1 - n]
        lo, hi = p["box"][b] if s > 0 else [size[b] - v for v in p["box"][b][::-1]]
        c = uv(view, [at if a == axis else None for a in range(3)], size)[n]
        out = lines.at(n, c, lo, hi)
        return _own(part, view, lines.cut, m, out) if "outline" in p and out else out
    if kind == "hole":
        h = part["holes"][m]
        if h["axis"] != toward or side not in h["ways"]:
            return []
        c = uv(view, h["c"], size)
        return [[c[1 - n]] * 2] if lines.circle(*c, max(s[e][1] for s in (h["segs"][0 if side < 0 else -1],) for e in "pq")) else []
    if kind == "slant":
        s = part["slants"][m]
        if s["axis"] != toward:
            return []
        c = uv(view, s[mark[2]], size)
        return [[c[1 - n]] * 2] if (round(c[0], 2), round(c[1], 2)) in lines.ends else []
    if kind == "fan":
        f = part["fans"][m]
        c = uv(view, f["c"], size)
        return [[c[1 - n]] * 2] if f["axis"] == toward and fan_seen(part, f, view, lines) else []
    row = part["slots" if kind == "slot" else "rounds"][m]
    if row["axis"] != toward:
        return []
    c = uv(view, row["c"][mark[2]] if kind == "slot" else row["c"], size)
    return [[c[1 - n]] * 2] if lines.circle(*c, row["r"]) else []


def _across(outline, b, x):
    ends = []
    for loop in outline:
        for p, q in zip(loop, loop[1:]):
            if (p[b] < x) != (q[b] < x):
                ends.append(p[1 - b] + (q[1 - b] - p[1 - b]) * (x - p[b]) / (q[b] - p[b]))
    ends.sort()
    return list(zip(ends[::2], ends[1::2]))


def goes_through(plane, t, c):
    return bool(_across(plane["outline"], int(t > min(k for k in range(3) if k != plane["axis"])), c))


def _own(part, view, cut, m, pieces):
    planes, (t, side) = part["planes"], VIEWS[view][2]
    plane, size = planes[m], part["size"]
    a = plane["axis"]
    b = 3 - a - t
    across, along = (int(n > min(b, t)) for n in (b, t))
    s = VIEWS[view][next(n for n in (0, 1) if VIEWS[view][n][0] == b)][1]
    same = [o for o in planes + part["discs"] if "outline" in o and o["axis"] == a and abs(o["at"] - plane["at"]) < NEAR]
    stops = {v for o in same for v in o["box"][b]}
    if cut is not None:
        stops |= {v for o in same for own in _across(o["outline"], along, cut) for v in own}
    stops = sorted(v if s > 0 else size[b] - v for v in stops)

    def far(o, x):
        ends = [(lo, hi) if side > 0 else (-hi, -lo) for lo, hi in _across(o["outline"], across, x)]
        if cut is None:
            return min((-hi for _lo, hi in ends), default=math.inf) if "mouth" not in o else math.inf
        behind = min((max(0.0, side * cut - hi) for lo, hi in ends if lo < side * cut + NEAR), default=math.inf)
        return behind if behind < NEAR or "mouth" not in o else math.inf
    out = []
    for lo, hi in pieces:
        marks = [lo, *(v for v in stops if lo + NEAR < v < hi - NEAR), hi]
        for p, q in zip(marks, marks[1:]):
            x = (p + q) / 2 if s > 0 else size[b] - (p + q) / 2
            own = far(plane, x)
            if own < math.inf and all(own <= far(o, x) + NEAR for o in same):
                if out and abs(out[-1][1] - p) < NEAR:
                    out[-1][1] = q
                else:
                    out.append([p, q])
    return [row for row in out if row[1] - row[0] > 0.1]


def floors(part):
    of_fans, out = {i for f in part["fans"] for i in f["faces"]}, {}
    for n, p in enumerate(part["planes"]):
        if "mouth" in p:
            out.setdefault((p["axis"], p["at"], p["mouth"], p["way"], 0.0 if of_fans & set(p["walls"]) else p["area"]), []).append(n)
    return out


def fan_seen(part, f, view, lines):
    size = part["size"]
    if f["slots"]:
        return lines.circle(*uv(view, part["slots"][f["slots"][0]]["c"][0], size), f["half"], 10) is not None
    ends = [part["slants"][n][e] for n in f["slants"] for e in "pq"]
    return sum((round(u, 2), round(v, 2)) in lines.ends for u, v in (uv(view, e, size) for e in ends)) > len(ends) / 2


def bevel_seen(part, s, view, lines):
    size, (toward, side) = part["size"], VIEWS[view][2]
    if s["axis"] == toward:
        return tuple(round(c, 2) for c in uv(view, s["p"], size)) in lines.ends
    if lines.cut is not None or s["n"][toward] * side < NEAR:
        return False
    n = level(view, 3 - toward - s["axis"])
    lo, hi = sorted(uv(view, [v if k == s["axis"] else None for k in range(3)], size)[1 - n] for v in s["span"])
    return all(lines.at(n, uv(view, s[e], size)[n], lo, hi) for e in "pq")


def _named(part):
    rows, out = {}, {}
    for s in part["slants"]:
        if s["chamfer"]:
            rows.setdefault(tuple(s["chamfer"]), []).append(s)
    most = max(rows, key=lambda legs: len({s["loop"] for s in rows[legs]}), default=None)
    for legs, own in rows.items():
        for s in own if legs != most else ():
            out.setdefault((*legs, 0 if s["axis"] == 2 else 1 if s["n"][2] > 0 else -1), []).append(s)
    return out


def _steps(part):
    out = {}
    for n, p in enumerate(part["planes"]):
        if p["axis"] == 2 and "outline" in p and "mouth" not in p and NEAR < p["at"] < part["size"][2] - NEAR:
            out.setdefault((2, p["at"], p["way"], p["area"]), []).append(n)
    return out


def _shown(part, spots, view, lines):
    out = {("place", a, row["at"]) for a in range(3) for row in spots[a] if any(seen(part, view, lines, a, row["at"], m) for m in row["marks"])}
    for kind, rows in (("floor", floors(part)), ("step", _steps(part))):
        out |= {(kind, *key) for key, own in rows.items() if any(seen(part, view, lines, *key[:2], ("plane", n)) for n in own)}
    for n, h in enumerate(part["holes"]):
        a = next(k for k in range(3) if k != h["axis"])
        if any(m is not None and seen(part, view, lines, a, h["c"][a], ("hole", m)) for m in (n, h["twin"])):
            out.add(("hole", n))
    for n, r in enumerate(part["rounds"]):
        if r["axis"] == VIEWS[view][2][0] and lines.circle(*uv(view, r["c"], part["size"]), r["r"], 10):
            out.add(("arc", n))
    return out | {("bevel", *key) for key, own in _named(part).items() if any(bevel_seen(part, s, view, lines) for s in own)}


def _frame(view):
    out = []
    for a, s in VIEWS[view]:
        v = [0.0, 0.0, 0.0]
        v[a] = float(s)
        out.append(V(*v))
    return tuple(out)


def _look(shape, view, size, cut=None):
    dx, dy = (0.0 if s > 0 else -size[a] for a, s in VIEWS[view][:2])
    return [turned._moved(line, dx, dy) for line in turned._seen(shape, _frame(view), cut)]


def _cut(shape, view, at, size):
    _a, side = VIEWS[view][2]
    dx, dy = (0.0 if s > 0 else -size[n] for n, s in VIEWS[view][:2])
    wires, loops = fc_export.to_view(shape, _frame(view)).slice(V(0, 0, 1), at * side), []
    lines = turned.joined(_look(shape, view, size, at * side)
                          + [turned._moved(x, dx, dy) for x in turned._lines([e for w in wires for e in w.Edges])])
    for w in wires:
        edges = [[[p.x - dx, p.y - dy] for p in e.discretize(Deflection=0.01)] for e in w.Edges]
        loops += [loop for loop in fc_export.chain_loops(edges) if len(loop) > 2]
    return lines, loops


def _choices(part, shape):
    size, spots = part["size"], places(part)
    views = {}

    def show(name):
        progress.tell("Drawing the views of the part: %d..." % (len(views) + 1))
        views[name] = {"lines": _look(shape, name, size)}
        return _shown(part, spots, name, Lines(views[name]["lines"]))
    wanted = {("place", a, row["at"]) for a in range(3) for row in spots[a]} | {("hole", n) for n in range(len(part["holes"]))}
    if len({r["axis"] for r in part["rounds"]}) < 3:
        wanted |= {("arc", n) for n in range(len(part["rounds"]))}
    wanted |= {("bevel", *key) for key in _named(part)} | {("floor", *key) for key in floors(part)} | {("step", *key) for key in _steps(part)}
    got = {"front": show("front")}
    if wanted - got["front"]:
        for name in ("left", "top"):
            got[name] = show(name)
        if all(wanted - got["front"] - got[name] for name in ("left", "top")):
            for name in ("right", "bottom", "back"):
                got[name] = show(name)
        unseen = wanted - set().union(*got.values())
        if unseen:
            sides = set().union(*(got[n] for n in got if n != "back"))
            got.update(_sections(part, shape, unseen | {u for u in wanted - sides if u[0] == "bevel"}, views, spots))
    out, cheapest = [], None
    others = sorted((n for n in got if n != "front"), key=lambda n: COST[n])
    most = got["front"].union(*(got[n] for n in others)) & wanted
    if {"cutx", "cuty"} <= set(got):
        worded = {u for u in most if _worded(part, spots, u)}
        most -= worded - max((got["cutx"], got["cuty"]), key=lambda own: len(own & worded)).union(*(got[n] for n in others if not n.startswith("cut")))
    for count in range(len(others) + 1):
        for more in itertools.combinations(others, count):
            cost = sum(COST[n] for n in more)
            if cheapest is not None and cost > cheapest + 0.05:
                continue
            if most <= got["front"].union(*(got[n] for n in more)):
                if cheapest is None or cost < cheapest - 0.05:
                    out, cheapest = [], cost
                out.append(["front", *more])
        if out and count >= 1:
            break
    if not out:
        out = [["front", *others]]
    thin = size[2] <= SHEET and all(row["at"] in (0.0, size[2]) or abs(row["at"] - size[2]) < NEAR for row in spots[2])
    if thin and wanted - got["front"] <= {("place", 2, row["at"]) for row in spots[2]}:
        out = [["front"]]
    return {name: views[name] for name in dict.fromkeys(n for names in out for n in names)}, out, sorted(wanted - most)


def _worded(part, spots, what):
    if what[0] == "floor":
        return what[1] == 2 and what[4] > 0
    front = lambda m: m[0] == "plane" and "mouth" in part["planes"][m[1]] and part["planes"][m[1]]["way"] > 0
    return what[:2] == ("place", 2) and all(front(m) for m in next(r for r in spots[2] if r["at"] == what[2])["marks"])


def _sections(part, shape, unseen, views, spots):
    size, bevels, planes, got = part["size"], _named(part), {"place": {}, "floor": floors(part), "step": _steps(part)}, {}
    progress.tell("Cutting the part...")

    def scored(a, unseen):
        reach = []
        for u in unseen:
            if u[0] in planes and u[1] != a:
                own = planes[u[0]].get(u[1:]) or [m[1] for m in next(r for r in spots[u[1]] if r["at"] == u[2])["marks"] if m[0] == "plane"]
                reach += [(*part["planes"][n]["box"][a], u) for n in own]
            elif u[0] == "bevel":
                reach += [(*s["span"], u) for s in bevels[u[1:]] if s["axis"] == a]
        out = {}
        for c in {round((lo + hi) / 2, 4) for lo, hi, _u in reach} | {h["c"][a] for h in part["holes"] if h["axis"] != a}:
            own = {u for lo, hi, u in reach if abs(c - (lo + hi) / 2) < 1e-4 or min(3.0, 0.15 * (hi - lo)) < min(c - lo, hi - c)}
            if own:
                out[c] = own
        return out

    def best(a, unseen):
        rows = []
        for c, own in scored(a, unseen).items():
            axes = sum(h["axis"] != a and abs(h["c"][a] - c) < NEAR for h in part["holes"])
            beside = sum(h["axis"] != a and NEAR < abs(h["c"][a] - c) < max(s[e][1] for s in h["segs"] for e in "pq") for h in part["holes"])
            rows.append((sum(3 if u[0] == "place" else 2 for u in own) + min(axes, 3) - 2 * beside - abs(c - size[a] / 2) / size[a], -c))
        return max(rows, default=None)
    names = {name: VIEWS[name][2][0] for name in ("cutx", "cuty")}
    while names:
        rows = {name: best(a, unseen) or best(a, unseen | set().union(*got.values())) for name, a in names.items()}
        name = max((n for n in names if rows[n]), key=lambda n: rows[n][0], default=None)
        if name is None:
            break
        names.pop(name)
        at = -rows[name][1]
        lines, loops = _cut(shape, name, at, size)
        views[name] = {"lines": lines, "hatch": loops, "at": at}
        got[name] = _shown(part, spots, name, Lines(lines, at))
        unseen = {u for u in unseen - got[name] if not _worded(part, spots, u)}
    return got


def read(shape, stacks, frame, whole=True):
    frame = [V(*v) for v in frame]
    s = fc_export.to_view(shape, frame)
    bb = fc_export.tight_bb(s)
    start = [bb.XMin, bb.YMin, bb.ZMin]
    s.translate(V(-bb.XMin, -bb.YMin, -bb.ZMin))
    solid.moved(shape, s, frame, [-c for c in start])
    size = [round(v, 5) for v in (bb.XLength, bb.YLength, bb.ZLength)]
    holes = _holes(stacks, frame, start)
    planes, left = [], []
    near = _Neighbours(s)
    for i, f in enumerate(near.faces):
        su, middle = f.Surface, f.CenterOfMass
        about = _about(f, su)
        own = next((h for h in holes if about is not None and all(c is None or abs(about[k] - c) < NEAR for k, c in enumerate(h["c"]))
                    and _of_hole(f, su, middle, h)), None)
        a = _axis(f.normalAt(0, 0)) if own is None and isinstance(su, Part.Plane) else None
        if own is not None:
            own["faces"].append(i)
        elif a is not None:
            box = solid.flat_box(f)
            if box is None:
                bb = fc_export.tight_bb(f)
                box = [[bb.XMin, bb.XMax], [bb.YMin, bb.YMax], [bb.ZMin, bb.ZMax]]
            planes.append({"axis": a, "at": round(middle[a], 5) + 0.0, "way": 1 if f.normalAt(0, 0)[a] > 0 else -1, "faces": [i],
                           "box": [[round(lo, 4) + 0.0, round(hi, 4) + 0.0] for lo, hi in box]})
        else:
            left.append(i)
    holes = [h for h in holes if h["faces"]]
    planes = _whole(near, planes)
    _twins(holes)
    rounds, left = _rounds(near, left)
    slants, left = _slants(near, left)
    left = _blends(near, left, rounds, slants)
    _loops(near, slants)
    if left and not whole:
        return {"rest": left}
    slots = _slots(rounds, planes, slants)
    _bottoms(near, planes)
    discs = _outlines(near, planes, holes)
    vec = lambda v: [round(c, 9) + 0.0 for c in v]
    part = {"kind": "milled", "frame": [vec(v) for v in frame], "origin": [round(c, 6) for c in start], "size": size, "planes": planes,
            "discs": discs, "gaps": _gaps(s, near.faces, planes), "holes": holes, "rounds": rounds, "slots": slots, "slants": slants,
            "fans": patterns.fans(planes, slants, rounds, slots, holes), "rest": left}
    part["views"], part["sets"], part["unseen"] = _choices(part, s)
    part["views"]["iso"] = {"lines": turned._seen(s, tuple(V(*v) for v in ISO))}
    for v in part["views"].values():
        v["lines"] = turned._rounded(v["lines"])
        if v.get("hatch"):
            v["hatch"] = turned._rounded(v["hatch"])
    part["faces"] = fc_export.surfaces(s)
    return part
