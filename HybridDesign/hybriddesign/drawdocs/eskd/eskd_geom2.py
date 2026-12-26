# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Plane geometry of the feature model: pieces of boundary (lines and arcs), even-odd membership, boolean operations of regions bounded by them, loops and components."""
import math

TOL = 2e-6
TWO_PI = 2 * math.pi
SIDE = 1e-4


def Lseg(p, q, f=None):
    return {"t": "L", "p": (p[0], p[1]), "q": (q[0], q[1]), "f": f}


def Aseg(c, r, a0, sw, f=None):
    return {"t": "A", "c": (c[0], c[1]), "r": r, "a0": a0, "sw": sw, "f": f}


def at(s, u):
    if s["t"] == "L":
        p, q = s["p"], s["q"]
        return (p[0] + (q[0] - p[0]) * u, p[1] + (q[1] - p[1]) * u)
    a = s["a0"] + s["sw"] * u
    return (s["c"][0] + s["r"] * math.cos(a), s["c"][1] + s["r"] * math.sin(a))


def tangent(s, u):
    if s["t"] == "L":
        d = (s["q"][0] - s["p"][0], s["q"][1] - s["p"][1])
    else:
        a = s["a0"] + s["sw"] * u
        k = 1.0 if s["sw"] > 0 else -1.0
        d = (-math.sin(a) * k, math.cos(a) * k)
    n = math.hypot(d[0], d[1])
    return (d[0] / n, d[1] / n) if n > 0 else (1.0, 0.0)


def d2(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1])


def seg_len(s):
    return d2(s["p"], s["q"]) if s["t"] == "L" else abs(s["sw"]) * s["r"]


def is_circle(s):
    return s["t"] == "A" and abs(abs(s["sw"]) - TWO_PI) < 1e-9


def arc_u(s, a):
    if is_circle(s):
        return ((a - s["a0"]) * (1 if s["sw"] > 0 else -1)) % TWO_PI / TWO_PI
    if s["sw"] > 0:
        d = (a - s["a0"]) % TWO_PI
        if d > s["sw"] and TWO_PI - d < 1e-9:
            d -= TWO_PI
        return d / s["sw"]
    d = (s["a0"] - a) % TWO_PI
    if d > -s["sw"] and TWO_PI - d < 1e-9:
        d -= TWO_PI
    return d / -s["sw"]


def seg_bb(s):
    if s["t"] == "L":
        return (min(s["p"][0], s["q"][0]), min(s["p"][1], s["q"][1]), max(s["p"][0], s["q"][0]), max(s["p"][1], s["q"][1]))
    pts = [at(s, 0), at(s, 1)]
    for k in range(4):
        a = k * math.pi / 2
        if 0 <= arc_u(s, a) <= 1:
            pts.append((s["c"][0] + s["r"] * math.cos(a), s["c"][1] + s["r"] * math.sin(a)))
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def param_on(s, p, tol=TOL):
    if s["t"] == "L":
        P, Q = s["p"], s["q"]
        dx, dy = Q[0] - P[0], Q[1] - P[1]
        L2 = dx * dx + dy * dy
        if L2 < 1e-24:
            return None
        L = math.sqrt(L2)
        if abs((p[0] - P[0]) * dy - (p[1] - P[1]) * dx) / L > tol:
            return None
        u = ((p[0] - P[0]) * dx + (p[1] - P[1]) * dy) / L2
        el = tol / L
        return u if -el <= u <= 1 + el else None
    if abs(d2(p, s["c"]) - s["r"]) > tol:
        return None
    u = arc_u(s, math.atan2(p[1] - s["c"][1], p[0] - s["c"][0]))
    if is_circle(s):
        return u
    el = tol / (s["r"] * abs(s["sw"]))
    return u if -el <= u <= 1 + el else None


def _bb_touch(a, b, m=1e-5):
    return a[0] <= b[2] + m and b[0] <= a[2] + m and a[1] <= b[3] + m and b[1] <= a[3] + m


def _circle_line(c, r, p, d):
    fx, fy = p[0] - c[0], p[1] - c[1]
    b = fx * d[0] + fy * d[1]
    cc = fx * fx + fy * fy - r * r
    disc = b * b - cc
    if disc < -1e-12:
        return []
    sq = math.sqrt(max(0.0, disc))
    return [-b - sq, -b + sq] if sq > 0 else [-b]


def cut_points(s, t):
    pts = []
    for e in (at(t, 0), at(t, 1)):
        if param_on(s, e) is not None:
            pts.append(e)
    for e in (at(s, 0), at(s, 1)):
        if param_on(t, e) is not None:
            pts.append(e)
    if s["t"] == "L" and t["t"] == "L":
        p, r = s["p"], (s["q"][0] - s["p"][0], s["q"][1] - s["p"][1])
        q, w = t["p"], (t["q"][0] - t["p"][0], t["q"][1] - t["p"][1])
        den = r[0] * w[1] - r[1] * w[0]
        if abs(den) > 1e-12 * max(1.0, math.hypot(*r) * math.hypot(*w)):
            u = ((q[0] - p[0]) * w[1] - (q[1] - p[1]) * w[0]) / den
            v = ((q[0] - p[0]) * r[1] - (q[1] - p[1]) * r[0]) / den
            if -1e-12 <= u <= 1 + 1e-12 and -1e-12 <= v <= 1 + 1e-12:
                pts.append((p[0] + r[0] * u, p[1] + r[1] * u))
    elif s["t"] == "A" and t["t"] == "A":
        c1, r1, c2, r2 = s["c"], s["r"], t["c"], t["r"]
        dd = d2(c1, c2)
        if dd > 1e-12 and abs(r1 - r2) - 1e-12 <= dd <= r1 + r2 + 1e-12:
            a = (r1 * r1 - r2 * r2 + dd * dd) / (2 * dd)
            h = math.sqrt(max(0.0, r1 * r1 - a * a))
            m = (c1[0] + (c2[0] - c1[0]) * a / dd, c1[1] + (c2[1] - c1[1]) * a / dd)
            for k in (-1, 1):
                x = (m[0] + k * h * (c2[1] - c1[1]) / dd, m[1] - k * h * (c2[0] - c1[0]) / dd)
                if param_on(s, x, 1e-7) is not None and param_on(t, x, 1e-7) is not None:
                    pts.append(x)
    else:
        ln, ar = (s, t) if s["t"] == "L" else (t, s)
        p = ln["p"]
        L = d2(ln["p"], ln["q"])
        if L > 0:
            d = ((ln["q"][0] - p[0]) / L, (ln["q"][1] - p[1]) / L)
            for tt in _circle_line(ar["c"], ar["r"], p, d):
                if -1e-9 <= tt <= L + 1e-9:
                    x = (p[0] + d[0] * tt, p[1] + d[1] * tt)
                    if param_on(ar, x, 1e-7) is not None:
                        pts.append(x)
    return pts


def sub_seg(s, u0, u1):
    if s["t"] == "L":
        return dict(s, p=at(s, u0), q=at(s, u1))
    return dict(s, a0=s["a0"] + s["sw"] * u0, sw=s["sw"] * (u1 - u0))


def split_at(s, pts):
    L = seg_len(s)
    us = []
    for p in pts:
        u = param_on(s, p, 1e-6)
        if u is not None:
            us.append(u)
    if is_circle(s):
        us = sorted(set(round(u % 1.0, 12) for u in us))
        if not us:
            return [s]
        s = dict(s, a0=s["a0"] + s["sw"] * us[0])
        us = [u - us[0] for u in us[1:]]
    us = sorted(set(round(u, 12) for u in us if u * L > TOL and (1 - u) * L > TOL))
    out = []
    prev = 0.0
    for u in us + [1.0]:
        if (u - prev) * L <= TOL:
            continue
        out.append(sub_seg(s, prev, u))
        prev = u
    return out


def seg_key(s, nd=5):
    a, b = at(s, 0), at(s, 1)
    ends = tuple(sorted([(round(a[0], nd), round(a[1], nd)), (round(b[0], nd), round(b[1], nd))]))
    if s["t"] == "L":
        return ("L",) + ends
    m = at(s, 0.5)
    return ("A", round(s["c"][0], nd), round(s["c"][1], nd), round(s["r"], nd), round(m[0], 4), round(m[1], 4)) + ends


def rev(s):
    if s["t"] == "L":
        return dict(s, p=s["q"], q=s["p"])
    return dict(s, a0=s["a0"] + s["sw"], sw=-s["sw"])


class Region:
    def __init__(self, segs):
        self.segs = list(segs)
        self.pieces = []
        for s in self.segs:
            ms = [s]
            if s["t"] == "A":
                us = []
                for a in (math.pi / 2, 3 * math.pi / 2):
                    u = arc_u(s, a)
                    if 1e-12 < u < 1 - 1e-12:
                        us.append(u)
                ms, prev = [], 0.0
                for u in sorted(us) + [1.0]:
                    if u - prev > 1e-12:
                        ms.append(sub_seg(s, prev, u))
                    prev = u
            for m in ms:
                a, b = at(m, 0), at(m, 1)
                lo, hi = min(a[1], b[1]), max(a[1], b[1])
                if hi - lo < 1e-15:
                    continue
                if m["t"] == "L":
                    self.pieces.append((lo, hi, 0, a, b, max(a[0], b[0])))
                else:
                    mid = at(m, 0.5)
                    sg = 1.0 if mid[0] >= m["c"][0] else -1.0
                    self.pieces.append((lo, hi, 1, m["c"], m["r"], sg))
        if self.pieces:
            self.y0 = min(p[0] for p in self.pieces)
            self.y1 = max(p[1] for p in self.pieces)
        else:
            self.y0 = self.y1 = 0.0
        self.nb = max(1, min(512, len(self.pieces)))
        self.h = (self.y1 - self.y0) / self.nb or 1.0
        self.buckets = [[] for _ in range(self.nb)]
        for p in self.pieces:
            i0 = max(0, min(self.nb - 1, int((p[0] - self.y0) / self.h)))
            i1 = max(0, min(self.nb - 1, int((p[1] - self.y0) / self.h)))
            for i in range(i0, i1 + 1):
                self.buckets[i].append(p)

    def contains(self, q):
        x, y = q
        if not self.pieces or y < self.y0 or y >= self.y1:
            return False
        i = max(0, min(self.nb - 1, int((y - self.y0) / self.h)))
        inside = False
        for p in self.buckets[i]:
            if not (p[0] <= y < p[1]):
                continue
            if p[2] == 0:
                a, b = p[3], p[4]
                xi = a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            else:
                c, r, sg = p[3], p[4], p[5]
                xi = c[0] + sg * math.sqrt(max(0.0, r * r - (y - c[1]) ** 2))
            if xi > x:
                inside = not inside
        return inside


def split_all(groups):
    allp = [(g, s, seg_bb(s)) for g, segs in enumerate(groups) for s in segs]
    order = sorted(range(len(allp)), key=lambda i: allp[i][2][0])
    pts = [[] for _ in allp]
    for a in range(len(order)):
        i = order[a]
        bi = allp[i][2]
        for b in range(a + 1, len(order)):
            j = order[b]
            bj = allp[j][2]
            if bj[0] > bi[2] + 1e-5:
                break
            if _bb_touch(bi, bj):
                pts[i] += cut_points(allp[i][1], allp[j][1])
                pts[j] += cut_points(allp[j][1], allp[i][1])
    out = []
    for i, (g, s, b) in enumerate(allp):
        for piece in split_at(s, pts[i]):
            out.append((g, piece))
    return out


def bool_op(regions, op):
    R = [Region(r) for r in regions]
    seen = {}
    for g, s in split_all(regions):
        k = seg_key(s)
        if k in seen:
            if seen[k].get("f") is None and s.get("f") is not None:
                seen[k] = s
            continue
        seen[k] = s
    out = []
    for s in seen.values():
        m = at(s, 0.5)
        t = tangent(s, 0.5)
        L = (m[0] - t[1] * SIDE, m[1] + t[0] * SIDE)
        Rt = (m[0] + t[1] * SIDE, m[1] - t[0] * SIDE)
        if op(*[r.contains(L) for r in R]) != op(*[r.contains(Rt) for r in R]):
            out.append(s)
    return out


class _PIdx:
    def __init__(self):
        self.d = {}
        self.pts = []

    def key(self, p):
        cx, cy = int(math.floor(p[0] / 1e-5)), int(math.floor(p[1] / 1e-5))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for k in self.d.get((cx + dx, cy + dy), []):
                    if d2(self.pts[k], p) <= 5 * TOL:
                        return k
        k = len(self.pts)
        self.pts.append(p)
        self.d.setdefault((cx, cy), []).append(k)
        return k


def chain(segs):
    loops, opened = [], []
    rest = []
    for s in segs:
        (loops.append([s]) if is_circle(s) else rest.append(s))
    ix = _PIdx()
    ends, adj = [], {}
    for i, s in enumerate(rest):
        a, b = ix.key(at(s, 0)), ix.key(at(s, 1))
        ends.append((a, b))
        adj.setdefault(a, []).append(i)
        adj.setdefault(b, []).append(i)
    used = [False] * len(rest)
    for i0 in range(len(rest)):
        if used[i0]:
            continue
        used[i0] = True
        loop = [rest[i0]]
        start, cur = ends[i0]
        while cur != start:
            nxt = [j for j in adj.get(cur, []) if not used[j]]
            if not nxt:
                break
            j = nxt[0]
            used[j] = True
            if ends[j][0] == cur:
                loop.append(rest[j]); cur = ends[j][1]
            else:
                loop.append(rev(rest[j])); cur = ends[j][0]
        if cur != start:
            head = start
            while True:
                nxt = [j for j in adj.get(head, []) if not used[j]]
                if not nxt:
                    break
                j = nxt[0]
                used[j] = True
                if ends[j][1] == head:
                    loop.insert(0, rest[j]); head = ends[j][0]
                else:
                    loop.insert(0, rev(rest[j])); head = ends[j][1]
                if head == cur:
                    break
            start = head
        (loops if cur == start else opened).append(loop)
    return loops, opened


def loop_area(loop):
    a = 0.0
    for s in loop:
        p, q = at(s, 0), at(s, 1)
        a += 0.5 * (p[0] * q[1] - q[0] * p[1])
        if s["t"] == "A":
            a += 0.5 * s["r"] * s["r"] * (s["sw"] - math.sin(s["sw"]))
    return a


def ccw(loop):
    return loop if loop_area(loop) > 0 else [rev(s) for s in reversed(loop)]


def inner_point(segs, loop):
    R = Region(segs)
    lp = ccw(loop)
    for s in sorted(lp, key=lambda z: -seg_len(z)):
        m = at(s, 0.5)
        t = tangent(s, 0.5)
        for k in (1e-3, 1e-2, 1e-1, 0.5):
            for sg in (1, -1):
                q = (m[0] - sg * t[1] * k, m[1] + sg * t[0] * k)
                if R.contains(q):
                    return q
    return at(lp[0], 0.5)


def components(segs):
    loops, opened = chain(segs)
    info = []
    for lp in loops:
        info.append({"loop": lp, "area": abs(loop_area(lp)), "R": Region(lp)})
    for x in info:
        x["pt"] = inner_point(x["loop"], x["loop"])
    for x in info:
        x["depth"] = sum(1 for y in info if y is not x and y["area"] > x["area"] and y["R"].contains(x["pt"]))
    comps = []
    for x in sorted(info, key=lambda z: -z["area"]):
        if x["depth"] % 2 == 0:
            comps.append({"outer": x["loop"], "holes": [], "R": x["R"], "area": x["area"], "depth": x["depth"]})
    for x in info:
        if x["depth"] % 2 == 1:
            par = [c for c in comps if c["depth"] == x["depth"] - 1 and c["area"] > x["area"] and c["R"].contains(x["pt"])]
            if par:
                min(par, key=lambda c: c["area"])["holes"].append(x["loop"])
    for c in comps:
        c.pop("R")
        c["segs"] = list(c["outer"]) + [s for h in c["holes"] for s in h]
        c["pt"] = inner_point(c["segs"], c["outer"])
    return comps, opened


def loop_sig(loop, nd=4):
    return tuple(sorted(seg_key(s, nd) for s in loop))
