# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Local cuts of the assembly drawing: plane geometry of the drawing side and the job of the FreeCAD side."""
import math

CUT_KINDS = ("part", "borrowed")
WAVE_AMP = 0.8
WAVE_LEN = 7.0
WAVE_INSET = 0.4
WAVE_AMPS = (0.8, 1.0, 1.2, 0.65, 0.5)


LINE_GAP = 0.8
CROSS_ANGLE = 20.0


def inside(poly, p):
    x, y = p
    ins = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            ins = not ins
    return ins


def in_tri(t, p):
    (ax, ay), (bx, by), (cx, cy) = t
    x, y = p
    d1 = (x - bx) * (ay - by) - (ax - bx) * (y - by)
    d2 = (x - cx) * (by - cy) - (bx - cx) * (y - cy)
    d3 = (x - ax) * (cy - ay) - (cx - ax) * (y - ay)
    neg = d1 < 0 or d2 < 0 or d3 < 0
    pos = d1 > 0 or d2 > 0 or d3 > 0
    return not (neg and pos)


def poly_area(pl):
    return 0.5 * sum(pl[i][0] * pl[(i + 1) % len(pl)][1] - pl[(i + 1) % len(pl)][0] * pl[i][1] for i in range(len(pl)))


def seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _params(p, q, edges):
    ts = []
    dx, dy = q[0] - p[0], q[1] - p[1]
    for a, b in edges:
        ex, ey = b[0] - a[0], b[1] - a[1]
        den = dx * ey - dy * ex
        if abs(den) < 1e-15:
            continue
        t = ((a[0] - p[0]) * ey - (a[1] - p[1]) * ex) / den
        s = ((a[0] - p[0]) * dy - (a[1] - p[1]) * dx) / den
        if 0.0 < t < 1.0 and -1e-12 <= s <= 1.0 + 1e-12:
            ts.append(t)
    return ts


class Region:
    def __init__(self, poly):
        self.poly = [tuple(q) for q in poly]
        n = len(self.poly)
        self.edges = [(self.poly[i], self.poly[(i + 1) % n]) for i in range(n)]
        xs = [q[0] for q in self.poly]
        ys = [q[1] for q in self.poly]
        self.bb = (min(xs), min(ys), max(xs), max(ys))

    def contains(self, p):
        b = self.bb
        return b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3] and inside(self.poly, p)

    def split(self, p, q):
        b = self.bb
        if max(p[0], q[0]) < b[0] or min(p[0], q[0]) > b[2] or max(p[1], q[1]) < b[1] or min(p[1], q[1]) > b[3]:
            return [(p, q, False)]
        ts = sorted(set([0.0, 1.0] + _params(p, q, self.edges)))
        out = []
        for t0, t1 in zip(ts, ts[1:]):
            if t1 - t0 < 1e-9:
                continue
            a = (p[0] + (q[0] - p[0]) * t0, p[1] + (q[1] - p[1]) * t0)
            c = (p[0] + (q[0] - p[0]) * t1, p[1] + (q[1] - p[1]) * t1)
            m = ((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
            out.append((a, c, inside(self.poly, m)))
        return out


def clip_polyline(pl, regions, keep_inside):
    out, cur = [], []
    for p, q in zip(pl, pl[1:]):
        pieces = [(tuple(p), tuple(q), False)]
        for R in regions:
            nxt = []
            for a, b, ins in pieces:
                if ins:
                    nxt.append((a, b, True))
                else:
                    nxt += R.split(a, b)
            pieces = nxt
        for a, b, ins in pieces:
            if ins == keep_inside:
                if cur and abs(cur[-1][0] - a[0]) < 1e-9 and abs(cur[-1][1] - a[1]) < 1e-9:
                    cur.append(b)
                else:
                    if len(cur) > 1: out.append(cur)
                    cur = [a, b]
            else:
                if len(cur) > 1: out.append(cur)
                cur = []
    if len(cur) > 1:
        out.append(cur)
    return out


def wavy_polygon(rect, k, amp=WAVE_AMP, wave=WAVE_LEN, inset=WAVE_INSET):
    x0, y0, x1, y1 = rect
    a, ins = amp / k, (amp + inset) / k
    X0, Y0, X1, Y1 = x0 + ins, y0 + ins, x1 - ins, y1 - ins
    w, h = X1 - X0, Y1 - Y0
    if w <= a or h <= a:
        return []
    rc = max(min(3.0 / k, w / 3, h / 3), 0.0)

    segs = []
    corners = [((X1 - rc, Y0 + rc), -90), ((X1 - rc, Y1 - rc), 0), ((X0 + rc, Y1 - rc), 90), ((X0 + rc, Y0 + rc), 180)]
    starts = [(X0 + rc, Y0), (X1, Y0 + rc), (X1 - rc, Y1), (X0, Y1 - rc)]
    for (c, a0), s in zip(corners, starts):
        e = (c[0] + rc * math.cos(math.radians(a0)), c[1] + rc * math.sin(math.radians(a0)))
        segs.append(("l", s, e))
        segs.append(("a", c, a0))
    lens = [math.hypot(e[0] - s[0], e[1] - s[1]) if kind == "l" else math.pi * rc / 2 for kind, s, e in segs]
    P = sum(lens)
    n_w = max(4, int(round(P * k / wave)))
    lam = P / n_w
    step = lam / 12
    pts = []
    acc = 0.0
    for (kind, s, e), L in zip(segs, lens):
        n = max(1, int(math.ceil(L / step)))
        for i in range(n):
            t = i / n
            if kind == "l":
                x, y = s[0] + (e[0] - s[0]) * t, s[1] + (e[1] - s[1]) * t
                dx, dy = (e[0] - s[0]) / max(L, 1e-12), (e[1] - s[1]) / max(L, 1e-12)
                nx, ny = dy, -dx
            else:
                ang = math.radians(e + 90 * t)
                x, y = s[0] + rc * math.cos(ang), s[1] + rc * math.sin(ang)
                nx, ny = math.cos(ang), math.sin(ang)
            off = a * math.sin(2 * math.pi * (acc + L * t) / lam)
            pts.append((x + nx * off, y + ny * off))
        acc += L
    return pts


def wave_conflicts(W, ver, hor, k, gap=LINE_GAP, angle=CROSS_ANGLE, zone=None):
    import numpy as np
    P = np.asarray(W, dtype=float)
    if len(P) < 3:
        return []
    Q = np.roll(P, -1, axis=0)
    sub = 4
    t = (np.arange(sub) / sub)[None, :, None]
    P = (P[:, None, :] + (Q - P)[:, None, :] * t).reshape(-1, 2)
    d = gap / k
    if zone is not None:
        zx0, zy0, zx1, zy1 = zone
    out = []
    n = len(P)
    T = np.roll(P, -1, axis=0) - np.roll(P, 1, axis=0)
    for axis, lines in ((1, hor), (0, ver)):
        f_all = P[:, axis]
        s_all = P[:, 1 - axis]
        shallow = np.abs(T[:, axis]) < np.abs(T[:, 1 - axis])
        for c, a, b in lines:
            if zone is not None:
                if axis == 1 and not (zy0 - d <= c <= zy1 + d and a <= zx1 and b >= zx0): continue
                if axis == 0 and not (zx0 - d <= c <= zx1 + d and a <= zy1 and b >= zy0): continue
            f = f_all - c
            near = (np.abs(f) < d) & (s_all >= a) & (s_all <= b) & shallow
            if zone is not None:
                near &= (P[:, 0] >= zx0) & (P[:, 0] <= zx1) & (P[:, 1] >= zy0) & (P[:, 1] <= zy1)
            if not near.any():
                continue
            idx = np.nonzero(near)[0]

            if near.all():
                runs = [list(range(n))]
            else:
                start = int(np.nonzero(~near)[0][0])
                runs, cur = [], []
                for j in range(start, start + n):
                    jj = j % n
                    if near[jj]:
                        cur.append(jj)
                    elif cur:
                        runs.append(cur); cur = []
                if cur:
                    runs.append(cur)
            for run in runs:
                ok = False
                bad_cross = False
                for jj in run:
                    j2 = (jj + 1) % n
                    if f[jj] == 0.0 or (f[jj] < 0) != (f[j2] < 0):
                        ds = abs(s_all[j2] - s_all[jj]); df = abs(f[j2] - f[jj])
                        if math.degrees(math.atan2(df, ds)) >= angle:
                            ok = True
                        else:
                            bad_cross = True
                if not ok or bad_cross:
                    m = run[len(run) // 2]
                    out.append((axis, round(float(c), 3), (round(float(P[m, 0]), 3), round(float(P[m, 1]), 3))))
    return out


def hatch_segments(polys, step, angle):
    from .eskd_pdf import hatch_lines
    a = math.radians(angle)
    ca, sa = math.cos(a), math.sin(a)
    rot = [[(x * ca + y * sa, -x * sa + y * ca) for x, y in pl] for pl in polys if len(pl) >= 3]
    if not rot:
        return []
    vs = [q[1] for pl in rot for q in pl]
    hatch_lines(min(vs), max(vs), step, "местного разреза")
    v = math.floor(min(vs) / step) * step + step / 2
    out = []
    while v < max(vs):
        xs = []
        for pl in rot:
            for i in range(len(pl)):
                (u1, v1), (u2, v2) = pl[i], pl[(i + 1) % len(pl)]
                if (v1 <= v < v2) or (v2 <= v < v1):
                    xs.append(u1 + (v - v1) * (u2 - u1) / (v2 - v1))
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            ua, ub = xs[i], xs[i + 1]
            if ub - ua < 0.05:
                continue
            out.append(((ua * ca - v * sa, ua * sa + v * ca), (ub * ca - v * sa, ub * sa + v * ca)))
        v += step
    return out


class TriSet:
    def __init__(self, tris, cell=5.0):
        self.tris, self.cell, self.g = [tuple(tuple(q) for q in t) for t in tris], cell, {}
        for i, t in enumerate(self.tris):
            xs = [q[0] for q in t]
            ys = [q[1] for q in t]
            for gx in range(int(math.floor(min(xs) / cell)), int(math.floor(max(xs) / cell)) + 1):
                for gy in range(int(math.floor(min(ys) / cell)), int(math.floor(max(ys) / cell)) + 1):
                    self.g.setdefault((gx, gy), []).append(i)

    def __len__(self):
        return len(self.tris)

    def covers(self, p):
        c = self.cell
        for i in self.g.get((int(math.floor(p[0] / c)), int(math.floor(p[1] / c))), ()):
            if in_tri(self.tris[i], p):
                return True
        return False


def keep_segments(segs, region, covers, res=0.25, avoid=None):
    out = []
    for p, q in segs:
        for a, b, ins in region.split(p, q):
            if not ins:
                continue
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            n = max(1, int(math.ceil(L / res)))
            run = None
            for i in range(n):
                t0, t1 = i / n, (i + 1) / n
                m = (a[0] + (b[0] - a[0]) * (t0 + t1) / 2, a[1] + (b[1] - a[1]) * (t0 + t1) / 2)
                free = not (covers and covers.covers(m)) and not (avoid and avoid(m))
                if free and run is None:
                    run = t0
                elif not free and run is not None:
                    out.append(((a[0] + (b[0] - a[0]) * run, a[1] + (b[1] - a[1]) * run),
                                (a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0)))
                    run = None
            if run is not None:
                out.append(((a[0] + (b[0] - a[0]) * run, a[1] + (b[1] - a[1]) * run), b))
    return [s for s in out if math.hypot(s[1][0] - s[0][0], s[1][1] - s[0][1]) > 0.1]


def _cross_pt(p1, p2, q1, q2):
    d1x, d1y = p2[0] - p1[0], p2[1] - p1[1]
    d2x, d2y = q2[0] - q1[0], q2[1] - q1[1]
    den = d1x * d2y - d1y * d2x
    if abs(den) < 1e-15:
        return None
    t = ((q1[0] - p1[0]) * d2y - (q1[1] - p1[1]) * d2x) / den
    s = ((q1[0] - p1[0]) * d1y - (q1[1] - p1[1]) * d1x) / den
    if 1e-9 < t < 1 - 1e-9 and 1e-9 < s < 1 - 1e-9:
        return (p1[0] + d1x * t, p1[1] + d1y * t)
    return None


class LineIndex:
    def __init__(self, segs=(), cell=None):
        self._pend = [tuple(map(tuple, s_)) for s_ in segs]
        self._arr = None

    def add(self, p, q):
        self._pend.append((tuple(p), tuple(q)))
        self._arr = None

    def _a(self):
        if self._arr is None:
            import numpy as np
            a = np.array([[p[0], p[1], q[0], q[1]] for p, q in self._pend], dtype=float).reshape(-1, 4)
            self._arr = (a, np.minimum(a[:, 0], a[:, 2]), np.maximum(a[:, 0], a[:, 2]),
                         np.minimum(a[:, 1], a[:, 3]), np.maximum(a[:, 1], a[:, 3]))
        return self._arr

    def crossings(self, p, q):
        import numpy as np
        a, xmin, xmax, ymin, ymax = self._a()
        if not len(a):
            return []
        m = (xmax >= min(p[0], q[0])) & (xmin <= max(p[0], q[0])) & (ymax >= min(p[1], q[1])) & (ymin <= max(p[1], q[1]))
        c = a[m]
        if not len(c):
            return []
        d1x, d1y = q[0] - p[0], q[1] - p[1]
        d2x, d2y = c[:, 2] - c[:, 0], c[:, 3] - c[:, 1]
        den = d1x * d2y - d1y * d2x
        ok = np.abs(den) > 1e-15
        den = np.where(ok, den, 1.0)
        t = ((c[:, 0] - p[0]) * d2y - (c[:, 1] - p[1]) * d2x) / den
        s = ((c[:, 0] - p[0]) * d1y - (c[:, 1] - p[1]) * d1x) / den
        hit = ok & (t > 1e-9) & (t < 1 - 1e-9) & (s > 1e-9) & (s < 1 - 1e-9)
        t = t[hit]
        return list(zip((p[0] + d1x * t).tolist(), (p[1] + d1y * t).tolist()))


def seg_seg_dist(a, b, c, d):
    if _cross_pt(a, b, c, d) is not None:
        return 0.0
    return min(seg_dist(a, c, d), seg_dist(b, c, d), seg_dist(c, a, b), seg_dist(d, a, b))


def cut_key(view, targets, plane, region):
    return "%s|%s|%.2f|%s" % (view, ",".join(str(t) for t in sorted(targets)), plane,
                              ",".join("%.2f" % v for v in region))


IN_SECTION = ("auto", "cut", "uncut")


def whole_flags(product, assembly):
    kind = {}
    for it in product.get("items", []):
        if it.get("leaf"):
            kind[it["leaf"]] = it.get("kind")
    return [kind.get(it["leaf"]) not in CUT_KINDS for it in assembly["items"]]


def section_rules(product, assembly):
    rule = {it["leaf"]: it.get("in_section") or "auto" for it in product.get("items", []) if it.get("leaf")}
    return [rule.get(it["leaf"], "auto") for it in assembly["items"]]


def sha256_of(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inputs_sig(product, assembly, step_sha):
    import hashlib
    import json
    rec = {"step": step_sha or "", "items": [[it["leaf"], w, r] for it, w, r in
                                             zip(assembly["items"], whole_flags(product, assembly),
                                                 section_rules(product, assembly))]}
    return hashlib.sha256(json.dumps(rec, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def result_key(key, sig):
    return "%s|%s" % (key, (sig or "")[:12])


def job(product, assembly, step, out, cands, probe=None, k_plan=None, sig=None):
    whole = whole_flags(product, assembly)
    rules = section_rules(product, assembly)
    items = [{"leaf": it["leaf"], "bb": it["bb"], "vol": it["vol"], "whole": w, "in_section": r,
              "same": "%s|%s|%s" % (it["leaf"], w, r)} for it, w, r in zip(assembly["items"], whole, rules)]
    cs = []
    for c in cands:
        c = dict(c)
        c["frame"] = assembly["frames"][c["view"]]
        c["key"] = result_key(c["key"], sig)
        cs.append(c)
    return {"step": step.replace(chr(92), "/"), "out": out.replace(chr(92), "/"), "items": items, "cuts": cs,
            "frames": assembly["frames"], "probe": probe or {}, "k_plan": k_plan, "inputs": sig,
            "bb_tol": 0.1, "vol_tol": 1e-3, "defl": 0.05, "ray_defl": 0.15, "probe_defl": 0.2, "grid": 24}
