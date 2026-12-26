# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a milled part is made of: flat faces square to three directions, holes along them, roundings, chamfers; and its views."""
import itertools
import math

import FreeCAD as App
import numpy as np
import Part

from .. import progress, solid
from ..eskd import fc_export
from . import groups, patterns, turned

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
        self.cut, self.lines, self.turned = cut, lines, {}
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

    def end(self, u, v):
        return any((a, b) in self.ends for a in {round(u - 0.004, 2), round(u + 0.004, 2)} for b in {round(v - 0.004, 2), round(v + 0.004, 2)})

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
            out.append(dict({"axis": k, "c": c, "segs": own, "open": ways, "ways": turned.made_from(own, ways, thread.get("thread")), "faces": [],
                             "twin": None}, **thread))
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
        wide = max((s[e][1] for s in h["segs"] for e in "pq" if s["p"][0] - 5 < at < s["q"][0] + 5), default=0.0) + NEAR
        if not lo - NEAR < at < hi + NEAR or _axis(f.normalAt(0, 0)) != k or \
                not all(isinstance(e.Curve, Part.Circle) and about(e.Curve.Center) and e.Curve.Radius < wide for e in f.OuterWire.Edges):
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
        row.update(ends=borders, mid=mid, smooth=len(borders) == 2 and all(smooth))
        row["kind"] = "boss" if row["sweep"] > 359.9 else "arc" if not row["smooth"] else \
            "end" if abs(row["sweep"] - 180) < 0.01 else "fillet" if row["sweep"] < 180 else "arc"
        if row["kind"] == "fillet" and any(m in rows and rows[m]["axis"] == k and rows[m]["r"] < row["r"] - NEAR for m in beside):
            row["kind"] = "arc"
        out.append(row)
    return out, rest


def _bevel(legs):
    angle = math.degrees(math.atan2(min(legs), max(legs)))
    if abs(angle - 45) > 1e-3 and (max(legs) > 5 or abs(angle * 2 - round(angle * 2)) > 1e-3):
        return None
    return [round(max(legs) if abs(angle - 45) > 1e-3 else legs[0], 4), round(angle, 3)]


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
        square = True
        for e in f.Edges:
            j = near.across(i, e)
            if isinstance(e.Curve, (Part.Line, Part.LineSegment)) and j is not None:
                d = e.Vertexes[-1].Point - e.Vertexes[0].Point
                if abs(d[k]) > 0.999 * d.Length and _axis(near.faces[j].normalAt(0, 0) if isinstance(near.faces[j].Surface, Part.Plane) else d) is None:
                    square = False
        chamfer = _bevel([abs(p[a] - q[a]) for a in range(3) if a != k]) if square else None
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


def _collars(near, left, rounds, slants):
    cones, rest = {}, set(left)
    for i in left:
        f, su = near.faces[i], near.faces[i].Surface
        k = _axis(su.Axis) if isinstance(su, Part.Cone) else None
        ends = sorted({(round(e.Curve.Center[k], 4) + 0.0, round(e.Curve.Radius, 4)) for e in f.Edges if isinstance(e.Curve, Part.Circle)}) \
            if k is not None else ()
        boss = next((r for r in rounds if r["axis"] == k and r["kind"] == "boss" and not r["inner"] and all(
            n == k or abs(v - su.Apex[n]) < NEAR for n, v in enumerate(r["c"])) and any(
                abs(x - at) < NEAR and abs(e - r["r"]) < NEAR for x in r["span"] for at, e in ends)), None) if len(ends) == 2 else None
        if boss:
            cones.setdefault((k, tuple(ends), *(round(v, 2) for v in boss["c"] if v is not None)), []).append(
                (i, boss, math.degrees(f.ParameterRange[1] - f.ParameterRange[0])))
    loop = max((o["loop"] for o in slants if o["chamfer"]), default=-1)
    for (k, ends, *_c), own in cones.items():
        (a, r), (b, s) = ends
        chamfer, boss = _bevel([b - a, abs(r - s)]), own[0][1]
        if not chamfer or sum(sweep for _i, _boss, sweep in own) < 359.9:
            continue
        loop, c = loop + 1, boss["c"]
        boss.setdefault("rims", []).append(s if abs(r - boss["r"]) < NEAR else r)
        faces = sorted(i for i, _boss, _sweep in own)
        rest -= set(faces)
        for t, j, side in ((t, 3 - t - k, side) for t in range(3) if t != k for side in (-1, 1)):
            n = [0.0] * 3
            n[k], n[j] = (r - s) / math.hypot(b - a, r - s), side * (b - a) / math.hypot(b - a, r - s)
            run = V(*[1.0 if e == t else 0.0 for e in range(3)]).cross(V(*n))
            p, q = ([None if e == t else at if e == k else round(c[j] + side * v, 5) for e in range(3)] for at, v in ends)
            if sum((e - d) * run[m] for m, (d, e) in enumerate(zip(p, q)) if m != t) < 0:
                p, q = q, p
            slants.append({"axis": t, "p": p, "q": q, "n": [round(v, 9) + 0.0 for v in n], "chamfer": chamfer, "span": [c[t], c[t]], "faces": faces,
                           "loop": loop, "round": k})
    return [i for i in left if i in rest]


def _tori(near, left):
    rows, rest = {}, []
    for i in left:
        f, su = near.faces[i], near.faces[i].Surface
        k = _axis(su.Axis) if isinstance(su, Part.Toroid) else None
        if k is None:
            rest.append(i)
            continue
        u0, u1, v0, v1 = f.ParameterRange
        u, v, c = (u0 + u1) / 2, (v0 + v1) / 2, _spot(su.Center)
        m, n = patterns.plane(k)
        out = f.valueAt(u, v) - su.Center
        middle = math.degrees(math.atan2(out[n], out[m]))
        out[k] = 0.0
        tube = su.Center + out.normalize() * su.MajorRadius * (1 if su.MajorRadius + su.MinorRadius * math.cos(v) > 0 else -1)
        way = 1 if V(su.Axis)[k] > 0 else -1
        arc = sorted(round(math.degrees(way * t), 3) + 0.0 for t in (v0, v1))
        inner = f.normalAt(u, v).dot(f.valueAt(u, v) - tube) < 0
        half = math.degrees(u1 - u0) / 2
        row = rows.setdefault((k, *(round(x, 2) for x in c), round(su.MajorRadius, 3), round(su.MinorRadius, 3), *(round(t % 360, 1) for t in arc), inner), {
            "axis": k, "c": c, "ring": round(su.MajorRadius, 5), "r": round(su.MinorRadius, 5), "a": arc, "inner": inner, "turns": [], "faces": []})
        row["turns"].append([round(middle - half, 3), round(middle + half, 3)])
        row["faces"].append(i)
    return list(rows.values()), rest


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


def _meet(a, n, b, m):
    det = n[0] * m[1] - n[1] * m[0]
    if abs(det) < 1e-3:
        return None
    p, q = a[0] * n[0] + a[1] * n[1], b[0] * m[0] + b[1] * m[1]
    return [(p * m[1] - q * n[1]) / det, (n[0] * q - m[0] * p) / det]


def _crossed(c, r, b, m, near):
    d = (b[0] - c[0]) * m[0] + (b[1] - c[1]) * m[1]
    if abs(d) >= r:
        return None
    h = math.sqrt(r * r - d * d)
    return min(([c[0] + d * m[0] - s * h * m[1], c[1] + d * m[1] + s * h * m[0]] for s in (1, -1)), key=lambda p: math.dist(p, near))


class _Contour:
    def __init__(self, part, axis):
        self.part, self.axis, (self.i, self.j) = part, axis, patterns.plane(axis)
        of_fans = {kind: {n for f in part["fans"] for n in f[kind]} for kind in ("slants", "arcs")}
        self.rounds = [(n, r) for n, r in enumerate(part["rounds"]) if r["axis"] == axis and len(r["ends"]) == 2 and n not in of_fans["arcs"]]
        self.slants = [s for n, s in enumerate(part["slants"]) if s["axis"] == axis and not s["chamfer"] and n not in of_fans["slants"]]
        self.real = {id(s): [s["p"], s["q"]] for s in self.slants}
        self.marks = [(p["at"], None) if p["axis"] == self.i else (None, p["at"]) for p in part["planes"] if p["axis"] != axis]
        self.marks += [self.flat(o["c"]) for o in [h for h in part["holes"] if h["axis"] == axis] + [r for _n, r in self.rounds if r["kind"] in ("arc", "end")]]
        self.marks += [self.flat(p) for s in self.slants for p in self.real[id(s)] if self.round_at(s, p)[1] is None]

    @staticmethod
    def even(p, others):
        off = lambda d: abs(2 * d - round(2 * d))
        return all(x is None or any(o[n] is not None and off(x - o[n]) < NEAR for o in others) for n, x in enumerate(p))

    def flat(self, p):
        return p[self.i], p[self.j]

    def spot(self, p):
        out = [None] * 3
        out[self.i], out[self.j] = (round(v, 5) + 0.0 for v in p)
        return out

    def one(self, p, q):
        return math.dist(self.flat(p), self.flat(q)) < 2 * NEAR

    @staticmethod
    def level(a, b):
        return min(a["span"][1], b["span"][1]) - max(a["span"][0], b["span"][0]) > NEAR

    def round_at(self, side, p):
        return next(((n, r) for n, r in self.rounds if r is not side and self.level(r, side) and any(self.one(p, e) for e in r["ends"])), (None, None))

    def straight_at(self, r, p):
        for s in self.slants:
            if self.level(s, r) and any(self.one(p, e) for e in self.real[id(s)]):
                return self.flat(self.real[id(s)][0]), (s["n"][self.i], s["n"][self.j]), s
        (x, y), (u, v) = self.flat(p), self.flat(r["c"])
        for q in self.part["planes"]:
            if q["axis"] not in (self.i, self.j) or min(q["box"][self.axis][1], r["span"][1]) - max(q["box"][self.axis][0], r["span"][0]) < NEAR:
                continue
            at, along, m, n = (x, y, (1.0, 0.0), self.j) if q["axis"] == self.i else (y, x, (0.0, 1.0), self.i)
            if abs(at - q["at"]) < 2 * NEAR and q["box"][n][0] - 2 * NEAR < along < q["box"][n][1] + 2 * NEAR:
                return (q["at"], y) if q["axis"] == self.i else (x, q["at"]), m, None
        return None

    def touches(self, r, p, side):
        (x, y), (u, v) = self.flat(p), self.flat(r["c"])
        return abs((x - u) * side[1][1] - (y - v) * side[1][0]) < 1e-3 * r["r"]

    def beyond(self, r, p):
        end = next((e for e in r["ends"] if not self.one(p, e)), None)
        side = end and self.round_at(r, end)[1] is None and self.straight_at(r, end)
        return (side, end) if side and self.touches(r, end, side) else None

    def kinds(self):
        about, rows = lambda r: any(h["axis"] == self.axis and self.one(h["c"], r["c"]) for h in self.part["holes"]), []
        for _n, r in self.rounds:
            sides = [self.straight_at(r, e) for e in r["ends"] if self.round_at(r, e)[1] is None] if r["kind"] == "fillet" else ()
            if r["kind"] != "fillet" or len(sides) == 2 and all(s and not s[2] for s in sides):
                continue
            if about(r) and not r["inner"]:
                r["kind"] = "arc"
            elif len(sides) == 2 and all(sides):
                rows.append((r, self.flat(r["c"]), _meet(*sides[0][:2], *sides[1][:2])))
        for r, c, at in rows:
            how = lambda p, n, r=r: 2 if self.even(p, self.marks) else int(self.even(p, self.marks + [o[n] for o in rows if o[0] is not r and o[n]]))
            far = max(6 * r["r"], 0.4 * max(self.part["size"][self.i], self.part["size"][self.j]))
            corner, centre = how(at, 2) if at and math.dist(at, c) < far else 0, how(c, 1)
            if not at or centre > corner or centre == corner and r["sweep"] > 140:
                r["kind"] = "arc"
        for _n, r in self.rounds:
            if r["kind"] == "arc" and r["smooth"] and r["sweep"] < 180 - 0.01 and not about(r):
                beside = [self.round_at(r, e)[1] for e in r["ends"]]
                if any(beside) and all(o is None or o["kind"] != "fillet" for o in beside):
                    r["kind"] = "fillet"
        for _n, r in self.rounds:
            if r["kind"] != "fillet" and not r["inner"] and about(r):
                r["about"] = True

    def bows(self):
        for b in self.part["bows"]:
            if b["axis"] == self.axis and all(-NEAR < v < self.part["size"][n] + NEAR for n, v in zip((self.i, self.j), self.flat(b["c"]))) and (
                    self.even(self.flat(b["c"]), self.marks) or not all(self.even(self.flat(p), self.marks) for p in b["ends"])):
                del b["ends"]

    def ends(self):
        for s in self.slants:
            for e, p in zip("pq", self.real[id(s)]):
                line = self.flat(p), (s["n"][self.i], s["n"][self.j])
                n, r = self.round_at(s, p)
                if r is None or not self.touches(r, p, line):
                    continue
                if r["kind"] != "fillet":
                    s.setdefault("touch", {})[e] = n
                    continue
                next_one = self.beyond(r, p)
                at = next_one and _meet(*line, *next_one[0][:2])
                if at:
                    s.setdefault("cut", {})[e] = [p, next_one[1]]
                    s[e] = self.spot(at)

    def far(self, size):
        i, j = self.i, self.j
        for _n, r in self.rounds:
            if r["kind"] != "arc" or r["sweep"] > 170 or r.get("about"):
                continue
            c, plain = self.flat(r["c"]), abs(10 * r["r"] - round(10 * r["r"])) < 10 * NEAR
            marks, beyond = [m for m in self.marks if m != c], max(max(-r["c"][a], r["c"][a] - size[a]) for a in (i, j)) > 0.25 * max(size[i], size[j])
            if not beyond and self.even(c, marks):
                continue
            corners = [self.corner(r, e) for e in r["ends"]]
            ends = [self.flat(p["at"]) for p in corners if "touch" not in p]
            exact = bool(ends) and all(self.even(p, marks + [q for q in ends if q is not p]) for p in ends)
            middle = math.degrees(math.atan2(r["mid"][j] - r["c"][j], r["mid"][i] - r["c"][i]))
            how = {"far": []} if ends and (beyond or exact and plain) else None
            for a, turn, side in ((i, 0.0, 1), (i, 180.0, -1), (j, 90.0, 1), (j, -90.0, -1)):
                if abs((turn - middle + 180) % 360 - 180) < 0.4 * r["sweep"]:
                    crest = self.flat(top(dict(r, far=[a, side])))
                    if exact and not plain and self.even((crest[0], None) if a == i else (None, crest[1]), marks + ends):
                        how = {"far": [a, side], "arrow": True}
                    elif plain and self.even(crest, marks + ends) or beyond and not exact:
                        how = {"far": [a, side]}
            if how:
                r.update(how, corners=corners)

    def corner(self, r, p):
        side = self.straight_at(r, p)
        if side and self.touches(r, p, side):
            return {"at": p, "touch": True}
        _n, o = self.round_at(r, p)
        next_one = o and o["kind"] == "fillet" and self.beyond(o, p)
        at = next_one and _crossed(self.flat(r["c"]), r["r"], *next_one[0][:2], self.flat(p))
        if at:
            return {"at": self.spot(at), "cut": [p, next_one[1]]}
        return {"at": p}


def _contours(part):
    for axis in range(3):
        c = _Contour(part, axis)
        c.bows()
        c.kinds()
        c.ends()
        c.far(part["size"])


def _bows(rounds):
    ends, out = [r for r in rounds if r["kind"] == "end" and r["inner"]], []
    at = lambda p, q: all(a is None or abs(a - b) < NEAR for a, b in zip(p, q))

    def goes_on(a, inner):
        return [(r, *(e for e in r["ends"] if not any(at(e, o) for o in a["ends"]))) for r in rounds
                if r is not a and r["axis"] == a["axis"] and r["inner"] == inner and r["kind"] in ("arc", "fillet") and len(r["ends"]) == 2
                and r["span"] == a["span"] and any(at(e, o) for e in r["ends"] for o in a["ends"])]
    while ends:
        a = ends.pop(0)
        k, (i, j) = a["axis"], patterns.plane(a["axis"])
        for (far, *p), (near, *q) in itertools.product(goes_on(a, True), goes_on(a, False)):
            c = far["c"]
            b = next((b for b in ends if len(p) == len(q) == 1 and b["axis"] == k and b["span"] == a["span"] and all(any(at(e, o) for o in b["ends"]) for e in p + q)), None)
            if b is None or not at(c, near["c"]) or abs(far["r"] - near["r"] - 2 * a["r"]) > NEAR or abs(a["r"] - b["r"]) > NEAR:
                continue
            turn = lambda p: math.degrees(math.atan2(p[j] - c[j], p[i] - c[i])) % 360
            first, last = sorted((a["c"], b["c"]), key=lambda p: abs((turn(p) + far["sweep"] / 2 - turn(far["mid"]) + 180) % 360 - 180))
            start = round(turn(first), 4) % 360
            out.append({"axis": k, "c": c, "R": round((far["r"] + near["r"]) / 2, 5), "r": a["r"], "a": [start, start + far["sweep"]], "span": a["span"],
                        "ends": [first, last], "faces": sorted(a["faces"] + b["faces"] + far["faces"] + near["faces"])})
            ends.remove(b)
            for r in (a, b, far, near):
                rounds.remove(r)
            break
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
    for kind, rows in (("group", part["groups"]), ("bow", part["bows"])):
        for n, g in enumerate(rows):
            for a in patterns.plane(g["axis"]):
                for mark, c in [((kind, n), g["c"])] if "ends" not in g else [((kind, n, e), p) for e, p in enumerate(g["ends"])]:
                    add(a, c[a], mark)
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
        for t, e in turned.borders(r.get("thread"), *r["span"]):
            add(r["axis"], t, ("thread", n, e))
        if r["kind"] == "fillet":
            continue
        far = r.get("far")
        for a in range(3):
            if a != r["axis"]:
                if far == [] or "arrow" in r:
                    for e, p in enumerate(r["corners"]):
                        if "touch" not in p:
                            add(a, p["at"][a], ("corner", n, e))
                elif n not in of_fans["arcs"] and not (far and far[0] == a):
                    add(a, r["c"][a], ("round", n))
                for side in (-1, 1):
                    at = r["c"][a] + side * r["r"]
                    if min(abs(at), abs(at - part["size"][a])) < NEAR or far == [a, side]:
                        add(a, round(at, 5) + 0.0, ("tip", n, side))
    for n, s in enumerate(part["slants"]):
        if not s["chamfer"] and n not in of_fans["slants"]:
            for a in range(3):
                if a != s["axis"]:
                    for e in "pq":
                        if e not in s.get("touch", ()):
                            add(a, s[e][a], ("slant", n, e))
    for n, r in enumerate(part["rounds"]):
        for a in range(3) if r["kind"] == "fillet" and n not in of_fans["arcs"] else ():
            for side in (-1, 1) if a != r["axis"] else ():
                at = r["c"][a] + side * r["r"]
                if min(abs(at), abs(at - part["size"][a])) < NEAR and not any(abs(row["at"] - at) < NEAR for row in out[a]) and reaches(r, a, side):
                    add(a, round(at, 5) + 0.0, ("tip", n, side))
    for rows in out:
        rows.sort(key=lambda r: r["at"])
    return out


def stud_seen(part, view, lines, r):
    along = level(view, r["axis"])
    at = lambda t: uv(view, [t if a == r["axis"] else c for a, c in enumerate(r["c"])], part["size"])
    ends, c = sorted(at(t)[along] for t in r["span"]), at(0.0)[1 - along]
    return all(sum(q - p for p, q in lines.at(1 - along, c + side * r["r"], *ends)) > 0.5 * (ends[1] - ends[0]) for side in (1, -1))


def arcs_of(t, view, size):
    toward, k = VIEWS[view][2][0], t["axis"]
    if toward == k:
        return []
    out, j = [], 3 - k - toward
    for side in (1, -1):
        turn = (0 if j == patterns.plane(k)[0] else 90) + (0 if side > 0 else 180)
        if not any((turn - a + 0.01) % 360 < b - a + 0.02 for a, b in t["turns"]):
            continue
        c = [None if n == toward else x + side * t["ring"] if n == j else x for n, x in enumerate(t["c"])]

        def at(deg, c=c, side=side):
            p = list(c)
            p[j] += side * math.cos(math.radians(deg))
            p[k] += math.sin(math.radians(deg))
            return uv(view, p, size)
        (x, y), (p, q) = uv(view, c, size), at(sum(t["a"]) / 2)
        middle, half = math.degrees(math.atan2(q - y, p - x)), (t["a"][1] - t["a"][0]) / 2
        out.append({"c": [x, y], "r": t["r"], "a": [middle - half, middle + half], "inner": t["inner"]})
    return out


def apart(r):
    return r["kind"] == "arc" and r["sweep"] <= 170 and "far" not in r and "about" not in r


def reaches(r, a, side):
    b = 3 - a - r["axis"]
    turn = lambda p: math.degrees(math.atan2(p[b] - r["c"][b], (p[a] - r["c"][a]) * side))
    return abs(turn(r["mid"])) < r["sweep"] / 2 - 0.01


def loose(part, mark):
    return mark[0] == "tip" and (part["rounds"][mark[1]]["kind"] == "fillet" or part["rounds"][mark[1]].get("far") == [])


def top(r):
    a, side = r["far"]
    return [v + side * r["r"] if n == a else v for n, v in enumerate(r["c"])]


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
    if kind == "thread":
        r = part["rounds"][m]
        c = uv(view, [None if a == axis else v for a, v in enumerate(r["c"])], size)[1 - n] if r["axis"] == axis else 0.0
        return [[c - r["r"], c + r["r"]]] if stud_seen(part, view, lines, r) else []
    if kind == "slant":
        s = part["slants"][m]
        if s["axis"] != toward:
            return []
        c, real = (uv(view, p, size) for p in (s[mark[2]], s.get("cut", {}).get(mark[2], [s[mark[2]]])[0]))
        return [[c[1 - n]] * 2] if lines.end(*real) else []
    if kind == "fan":
        f = part["fans"][m]
        c = uv(view, f["c"], size)
        return [[c[1 - n]] * 2] if f["axis"] == toward and fan_seen(part, f, view, lines) else []
    if kind == "group":
        g = part["groups"][m]
        return [[uv(view, g["c"], size)[1 - n]] * 2] if g["axis"] == toward and group_seen(g, view, turned_lines(g, view, lines, size)) else []
    if kind == "bow":
        b = part["bows"][m]
        c = b["ends"][mark[2]] if len(mark) > 2 else b["c"]
        return [[uv(view, c, size)[1 - n]] * 2] if b["axis"] == toward and bow_seen(b, view, lines, size) else []
    row = part["slots" if kind == "slot" else "rounds"][m]
    if row["axis"] != toward:
        if kind != "tip":
            return []
        b, s = VIEWS[view][1 - n]
        lo, hi = row["span"] if s > 0 else [size[b] - v for v in row["span"][::-1]]
        return lines.at(n, uv(view, [at if a == axis else None for a in range(3)], size)[n], lo, hi)
    c = uv(view, row["c"][mark[2]] if kind == "slot" else row["c"], size)
    if not lines.circle(*c, row["r"], 5 if kind == "tip" or kind != "slot" and row["kind"] == "arc" else 60):
        return []
    if kind == "corner":
        return [[uv(view, row["corners"][mark[2]]["at"], size)[1 - n]] * 2]
    if kind == "round" and row.get("far"):
        return [[uv(view, top(row), size)[1 - n]] * 2]
    return [[c[1 - n]] * 2]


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
    return sum(lines.end(*uv(view, e, size)) for e in ends) > len(ends) / 2


def bow_seen(b, view, lines, size):
    return all(lines.circle(*uv(view, b["c"], size), b["R"] + side * b["r"], 5) is not None for side in (1, -1))


def turned_lines(g, view, lines, size):
    if not g["turn"]:
        return lines
    known = lines.turned.get((g["turn"], *g["c"]))
    if known is None:
        known = lines.turned[(g["turn"], *g["c"])] = Lines([about(line, uv(view, g["c"], size), back(g, view)) for line in lines.lines], lines.cut)
    return known


def back(g, view):
    i, j = patterns.plane(g["axis"])
    (a, s), (_b, t), _toward = VIEWS[view]
    return -g["turn"] * s * t * (1 if a == i else -1)


def about(line, c, deg):
    if not deg:
        return line
    co, si = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    spin = lambda x, y: (c[0] + (x - c[0]) * co - (y - c[1]) * si, c[1] + (x - c[0]) * si + (y - c[1]) * co)
    if line[0] == "L":
        return ["L", *spin(*line[1:3]), *spin(*line[3:5])]
    if line[0] == "A":
        return ["A", *spin(*line[1:3]), line[3], line[4] + deg, *line[5:]]
    return ["P", [list(spin(*p)) for p in line[1]]]


def group_seen(g, view, lines):
    marks = [(a, row["at"], m) for a, rows in enumerate(places(g["part"])) for row in rows for m in row["marks"]]
    return 2 * sum(bool(seen(g["part"], view, lines, *m)) for m in marks) > len(marks)


def bevel_seen(part, s, view, lines):
    size, (toward, side) = part["size"], VIEWS[view][2]
    if s["axis"] == toward:
        return lines.end(*uv(view, s["p"], size))
    if lines.cut is not None or "round" in s or s["n"][toward] * side < NEAR:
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
            out.setdefault((*legs, 0 if s["axis"] == 2 or s.get("round", 2) != 2 else 1 if s["n"][2] > 0 else -1), []).append(s)
    return out


def _steps(part):
    out = {}
    for n, p in enumerate(part["planes"]):
        if p["axis"] == 2 and "outline" in p and "mouth" not in p and NEAR < p["at"] < part["size"][2] - NEAR:
            out.setdefault((2, p["at"], p["way"], p["area"]), []).append(n)
    return out


def _lands(part):
    out = {}
    for n, p in enumerate(part["planes"]):
        if p["axis"] == 2 and "outline" in p and "mouth" not in p and min(p["at"], part["size"][2] - p["at"]) < NEAR:
            out.setdefault((2, p["at"], p["way"], p["area"]), []).append(n)
    return {key: own for key, own in out.items() if key[3] < max(o[3] for o in out if o[:3] == key[:3])}


def _shown(part, spots, view, lines):
    out = {("place", a, row["at"]) for a in range(3) for row in spots[a] if any(seen(part, view, lines, a, row["at"], m) for m in row["marks"])}
    for kind, rows in (("floor", floors(part)), ("step", _steps(part)), ("land", _lands(part))):
        out |= {(kind, *key) for key, own in rows.items() if any(seen(part, view, lines, *key[:2], ("plane", n)) for n in own)}
    for n, h in enumerate(part["holes"]):
        a = next(k for k in range(3) if k != h["axis"])
        if any(m is not None and seen(part, view, lines, a, h["c"][a], ("hole", m)) for m in (n, h["twin"])):
            out.add(("hole", n))
    for n, r in enumerate(part["rounds"]):
        if r["axis"] == VIEWS[view][2][0] and lines.circle(*uv(view, r["c"], part["size"]), r["r"], 2):
            out.add(("arc", n))
    out |= {("torus", n) for n, t in enumerate(part["tori"]) if any(lines.circle(*a["c"], a["r"], 2) for a in arcs_of(t, view, part["size"]))}
    out |= {("bow", n) for n, b in enumerate(part["bows"]) if b["axis"] == VIEWS[view][2][0] and bow_seen(b, view, lines, part["size"])}
    for n, g in enumerate(part["groups"]):
        if g["axis"] == VIEWS[view][2][0]:
            out |= {("group", n, *u) for u in _shown(g["part"], places(g["part"]), view, turned_lines(g, view, lines, part["size"]))}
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


def _choices(part, shape, begun=None):
    size, spots = part["size"], places(part)
    views = {}

    def show(name):
        progress.tell("Drawing the views of the part: %d..." % (len(views) + 1))
        views[name] = {"lines": _look(shape, name, size)}
        return _shown(part, spots, name, Lines(views[name]["lines"]))
    wanted = {("place", a, row["at"]) for a in range(3) for row in spots[a]} | {("hole", n) for n in range(len(part["holes"]))}
    if len({r["axis"] for r in part["rounds"]}) < 3:
        wanted |= {("arc", n) for n in range(len(part["rounds"]))} | {("torus", n) for n in range(len(part["tori"]))}
    wanted |= {("bow", n) for n in range(len(part["bows"]))} | {("bevel", *key) for key in _named(part)} | {("floor", *key) for key in floors(part)} | {("step", *key) for key in _steps(part)}
    for n, g in enumerate(part["groups"]):
        wanted |= {("group", n, "place", a, row["at"]) for a, rows in enumerate(places(g["part"])) for row in rows} | {
            ("group", n, "hole", m) for m in range(len(g["part"]["holes"]))}
    got = {"front": show("front")}
    if begun:
        bare = {k: [] for k in ("discs", "gaps", "holes", "tori", "slots", "bows", "fans", "groups", "rest", "unseen", "faces")}
        begun(dict(part, **bare, begun=True, planes=[p for p in part["planes"] if min(p["at"], size[p["axis"]] - p["at"]) < NEAR],
                   views={"front": {"lines": turned._rounded(views["front"]["lines"])}}, sets=[["front"]]))
    if wanted - got["front"]:
        for name in ("left", "top"):
            got[name] = show(name)
        if all(wanted - got["front"] - got[name] for name in ("left", "top")):
            for name in ("right", "bottom", "back"):
                got[name] = show(name)
        unseen = wanted - set().union(*got.values())
        if unseen:
            sides = set().union(*(got[n] for n in got if n != "back"))
            apart = {("land", *key) for key in _lands(part)} - sides
            got.update(_sections(part, shape, unseen | apart | {u for u in wanted - sides if u[0] == "bevel"}, views, spots))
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
    size, bevels, got = part["size"], _named(part), {}
    planes = {"place": {}, "floor": floors(part), "step": _steps(part), "land": _lands(part)}
    progress.tell("Cutting the part...")

    def scored(a, unseen):
        reach = []
        for u in unseen:
            if u[0] in planes and u[1] != a:
                own = planes[u[0]].get(u[1:]) or [m[1] for m in next(r for r in spots[u[1]] if r["at"] == u[2])["marks"] if m[0] == "plane"]
                reach += [(*part["planes"][n]["box"][a], u) for n in own]
            elif u[0] == "bevel":
                reach += [(*s["span"], u) for s in bevels[u[1:]] if s["axis"] == a]
            elif u[0] == "torus" and part["tori"][u[1]]["axis"] != a:
                reach.append((*[part["tori"][u[1]]["c"][a]] * 2, u))
        out = {}
        for c in {round((lo + hi) / 2, 4) for lo, hi, _u in reach} | {h["c"][a] for h in part["holes"] if h["axis"] != a}:
            own = {u for lo, hi, u in reach if abs(c - (lo + hi) / 2) < 1e-4 or min(3.0, 0.15 * (hi - lo)) < min(c - lo, hi - c)}
            if any(u[0] != "land" for u in own):
                out[c] = own
        return out

    def best(a, unseen):
        rows = []
        for c, own in scored(a, unseen).items():
            axes = sum(h["axis"] != a and abs(h["c"][a] - c) < NEAR for h in part["holes"])
            beside = sum(h["axis"] != a and NEAR < abs(h["c"][a] - c) < max(s[e][1] for s in h["segs"] for e in "pq") for h in part["holes"])
            rows.append((sum({"place": 3, "land": 1}.get(u[0], 2) for u in own) + min(axes, 3) - 2 * beside - abs(c - size[a] / 2) / size[a], -c))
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


def _flat(near, holes, indexes):
    planes, left = [], []
    for i in indexes:
        f = near.faces[i]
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
    return _whole(near, planes), left


def of_one(g, n=None):
    return [i for own in g["faces"][g["rep"] if n is None else n] for i in own]


def _one_of(g, near, holes, size):
    k, (i, j) = g["axis"], patterns.plane(g["axis"])
    order = [90, 0, 270, 180]
    g["rep"] = min(range(len(g["turns"])), key=lambda n: (round(abs(patterns.askew(g["turns"][n])), 2), order.index(round(g["turns"][n] / 90) % 4 * 90)))
    turn = patterns.askew(g["turns"][g["rep"]])
    g["turn"], own = 0.0 if abs(turn) < patterns.EVEN else turn, set(of_one(g))
    spin = App.Rotation(V(*[1.0 if n == k else 0.0 for n in range(3)]), -g["turn"] if (i, j, k) != (0, 2, 1) else g["turn"])
    c = V(*[v or 0.0 for v in g["c"]])
    if g["turn"]:
        s = near.shape.copy()
        s.rotate(c, spin.Axis, math.degrees(spin.Angle))
        near = _Neighbours(s)
    number, rows = {}, []
    for n, h in enumerate(holes):
        if set(h["faces"]) & own:
            at = _spot(c + spin.multVec(V(*[v or 0.0 for v in h["c"]]) - c))
            number[n] = len(rows)
            rows.append(dict(h, c=[None if n == k else v for n, v in enumerate(at)], faces=[]))
    for h in rows:
        h["twin"] = number.get(h["twin"])
    planes, left = _flat(near, rows, sorted(own))
    rounds, left = _rounds(near, left)
    slants, left = _slants(near, left)
    left = _blends(near, left, rounds, slants)
    _loops(near, slants)
    slots = _slots(rounds, planes, slants)
    tori, left = _tori(near, _collars(near, left, rounds, slants))
    planes = [p for p in planes if p["axis"] != k]
    gaps = []
    for m, p in enumerate(planes):
        both = lambda q: [round(min(p["box"][n][1], q["box"][n][1]) - max(p["box"][n][0], q["box"][n][0]), 4) for n in range(3) if n != p["axis"]]
        beyond = [(q["at"], n) for n, q in enumerate(planes) if q["axis"] == p["axis"] and p["way"] > 0 > q["way"] and q["at"] > p["at"] + NEAR and min(both(q)) > 0.05]
        if beyond:
            n = min(beyond)[1]
            gaps.append({"axis": p["axis"], "planes": [m, n], "void": True, "wide": both(planes[n])})
    g["part"] = {"kind": "milled", "size": size, "planes": planes, "discs": [], "gaps": gaps, "holes": rows, "rounds": rounds, "tori": tori, "slots": slots, "slants": slants,
                 "bows": [], "fans": [], "groups": [], "rest": left}
    return g


def _round_centres(near, planes, slants, rounds, slots, holes, fans, bows, size):
    faces = lambda rows: {i for r in rows for i in r["faces"]}
    walls, out, gone = faces(planes) | faces(slots) | faces(s for s in slants if not s["chamfer"]), [], set()
    for axis in range(3):
        level = faces(p for p in planes if p["axis"] == axis)
        open_ones = walls - level - faces(fans)
        for g in groups.find(near, axis, lambda own: not open_ones & set(own), faces(bows)):
            out.append(_one_of(g, near, holes, size))
            gone |= {i for n in range(len(g["faces"])) for i in of_one(g, n)} - level
    keep = lambda rows: [r for r in rows if not set(r["faces"]) & gone]
    rest = keep(holes)
    number = {id(h): n for n, h in enumerate(rest)}
    for h in rest:
        h["twin"] = None if h["twin"] is None else number.get(id(holes[h["twin"]]))
    return out, keep(planes), keep(slants), keep(rounds), keep(slots), rest


def read(shape, stacks, frame, whole=True, studs=(), begun=None):
    frame = [V(*v) for v in frame]
    s = fc_export.to_view(shape, frame)
    bb = fc_export.tight_bb(s)
    start = [bb.XMin, bb.YMin, bb.ZMin]
    s.translate(V(-bb.XMin, -bb.YMin, -bb.ZMin))
    solid.moved(shape, s, frame, [-c for c in start])
    size = [round(v, 5) for v in (bb.XLength, bb.YLength, bb.ZLength)]
    holes = _holes(stacks, frame, start)
    near = _Neighbours(s)
    planes, left = _flat(near, holes, range(len(near.faces)))
    holes = [h for h in holes if h["faces"]]
    _twins(holes)
    rounds, left = _rounds(near, left)
    for th in studs:
        way, c = V(*th["a"]), V(*th["c"])
        k = _axis([way.dot(f) for f in frame])
        ends = [[(c + way * t).dot(f) - s for f, s in zip(frame, start)] for t in th["span"]]
        for r in rounds:
            if r["axis"] == k and r["kind"] == "boss" and not r["inner"] and abs(r["r"] - th["r"]) < NEAR and all(
                    n == k or abs(a - b) < NEAR for n, (a, b) in enumerate(zip(ends[0], r["c"]))):
                r["thread"] = dict({n: th[n] for n in ("size", "pitch", "fine", "cls", "nominal", "inferred", "turns", "root")}, x=sorted(round(e[k], 4) for e in ends))
    slants, left = _slants(near, left)
    left = _blends(near, left, rounds, slants)
    _loops(near, slants)
    if left and not whole:
        return {"rest": left}
    slots = _slots(rounds, planes, slants)
    bows = _bows(rounds)
    fans = patterns.fans(planes, slants, rounds, slots, holes)
    around, planes, slants, rounds, slots, holes = _round_centres(near, planes, slants, rounds, slots, holes, fans, bows, size)
    if around:
        fans = patterns.fans(planes, slants, rounds, slots, holes)
        gone = {i for g in around for n in range(len(g["faces"])) for i in of_one(g, n)}
        left = [i for i in left if i not in gone]
        for g in around:
            of_it = {n for n, own in enumerate(g["faces"][g["rep"]]) if set(own) & set(g["part"]["rest"])}
            left += [i for own in g["faces"] for n in of_it for i in own[n]]
    tori, left = _tori(near, _collars(near, left, rounds, slants))
    _bottoms(near, planes)
    discs = _outlines(near, planes, holes)
    vec = lambda v: [round(c, 9) + 0.0 for c in v]
    part = {"kind": "milled", "frame": [vec(v) for v in frame], "origin": [round(c, 6) for c in start], "size": size, "planes": planes,
            "discs": discs, "gaps": _gaps(s, near.faces, planes), "holes": holes, "rounds": rounds, "tori": tori, "slots": slots, "bows": bows,
            "slants": slants, "fans": fans, "groups": around, "rest": left}
    for p in (part, *(g["part"] for g in around)):
        _contours(p)
    part["views"], part["sets"], part["unseen"] = _choices(part, s, begun)
    part["views"]["iso"] = {"lines": turned._seen(s, tuple(V(*v) for v in ISO))}
    for v in part["views"].values():
        v["lines"] = turned._rounded(v["lines"])
        if v.get("hatch"):
            v["hatch"] = turned._rounded(v["hatch"])
    part["faces"] = fc_export.surfaces(s)
    return part
