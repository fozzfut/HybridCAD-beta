# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Model of the constructive elements of a part, recognised from its B-rep dump, and the check that the model reproduces the body."""
import hashlib
import json
import math

from .eskd_geom2 import (Lseg, Aseg, at, tangent, d2, seg_len, is_circle, Region, bool_op, components, chain,
                        loop_area, loop_sig, seg_key, TWO_PI)

DELTA = 0.02
MEMBERSHIP_N = 20000
MEMBERSHIP_MIN_CELLS = 8
PAR = 1e-4
AX = 1e-6
NARROW = 6.0
Z_SAMPLES = 7
SPLINE_FIT = 0.001

REFUSAL_TEXT = {
    "R1": "НЕТ_ПРИЗМЫ: часть тела не раскладывается на призмы вдоль осей детали (тело вращения не реализовано)",
    "R2": "КРИВАЯ: кривая или поверхность не приводится к дуге или отрезку и не определена точками",
    "R3": "НЕ_ВОСПРОИЗВОДИТ: модель элементов не воспроизводит тело",
    "R4": "ГРАНЬ: грань не покрыта ни одним элементом",
    "R5": "НАКЛОН: ось или стенка не параллельна осям детали",
    "R8": "ЛИСТ: профиль листовой детали не полоса постоянной толщины",
    "R9": "СКРУГЛЕНИЕ: переменный радиус",
}


_M64 = (1 << 64) - 1


def _mix(k):
    k = (k + 0x9E3779B97F4A7C15) & _M64
    k = ((k ^ (k >> 30)) * 0xBF58476D1CE4E5B9) & _M64
    k = ((k ^ (k >> 27)) * 0x94D049BB133111EB) & _M64
    k ^= k >> 31
    return k / float(1 << 64)


def membership_grid(bb, n=MEMBERSHIP_N, min_cells=MEMBERSHIP_MIN_CELLS, pad=0.5):
    lo = [bb[i] - pad for i in range(3)]
    L = [bb[i + 3] - bb[i] + 2 * pad for i in range(3)]
    s = (L[0] * L[1] * L[2] / float(n)) ** (1.0 / 3.0)
    cnt = [max(min_cells, int(round(L[i] / s))) for i in range(3)]
    row = max(range(3), key=lambda i: (cnt[i], -i))
    return {"origin": [round(x, 6) for x in lo], "step": [L[i] / cnt[i] for i in range(3)], "n": cnt, "row": row}


def membership_points(grid):
    o, st, cnt = grid["origin"], grid["step"], grid["n"]
    ax = grid.get("row", 0)
    b, c = [i for i in range(3) if i != ax]
    out = []
    k = 0
    r = 0
    for ic in range(cnt[c]):
        for ib in range(cnt[b]):
            jb = 0.15 + 0.7 * _mix(2 * r + 1000003)
            jc = 0.15 + 0.7 * _mix(2 * r + 1000004)
            r += 1
            for ia in range(cnt[ax]):
                ja = 0.15 + 0.7 * _mix(k)
                k += 1
                q = [0.0, 0.0, 0.0]
                q[ax] = o[ax] + (ia + ja) * st[ax]
                q[b] = o[b] + (ib + jb) * st[b]
                q[c] = o[c] + (ic + jc) * st[c]
                out.append(tuple(q))
    return out


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def mul(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def vlen(a):
    return math.sqrt(dot(a, a))


def unit(a):
    n = vlen(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-15 else (0.0, 0.0, 0.0)


def exact(x):
    for k in range(5):
        y = round(x, k)
        if abs(y - x) < PAR:
            return y + 0.0
    return round(x, 6) + 0.0


def decimals(x):
    for k in range(7):
        if abs(round(x, k) - x) < PAR:
            return k
    return 7


def _h(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:12]


def bspline_eval(rec, t):
    P = rec["poles"]
    W = rec.get("weights") or [1.0] * len(P)
    p = rec["degree"]
    if rec.get("knots"):
        U = []
        for k, m in zip(rec["knots"], rec["mults"]):
            U += [k] * m
        if rec.get("periodic"):
            return None
    else:
        U = [0.0] * (p + 1) + [1.0] * (p + 1)
    n = len(P) - 1
    t = max(U[p], min(U[n + 1], t))
    k = p
    while k < n and not (U[k] <= t < U[k + 1]):
        k += 1
    d = [(P[j][0] * W[j], P[j][1] * W[j], P[j][2] * W[j], W[j]) for j in range(k - p, k + 1)]
    for r in range(1, p + 1):
        for j in range(p, r - 1, -1):
            i = j + k - p
            den = U[i + p - r + 1] - U[i]
            al = 0.0 if den == 0 else (t - U[i]) / den
            d[j] = tuple((1 - al) * d[j - 1][c] + al * d[j][c] for c in range(4))
    w = d[p][3]
    return (d[p][0] / w, d[p][1] / w, d[p][2] / w)


def _circ_pt(e, t, ra=None, rb=None):
    c, X, Y = e["c"], e["xaxis"], e["yaxis"]
    ra = e["r"] if ra is None else ra
    rb = ra if rb is None else rb
    return (c[0] + ra * math.cos(t) * X[0] + rb * math.sin(t) * Y[0], c[1] + ra * math.cos(t) * X[1] + rb * math.sin(t) * Y[1],
            c[2] + ra * math.cos(t) * X[2] + rb * math.sin(t) * Y[2])


def edge_points(e, n=48):
    cv = e.get("curve")
    if cv in ("Line", "LineSegment") or cv is None:
        return [tuple(e["p0"]), tuple(e["p1"])]
    if cv == "Circle" and e.get("xaxis") and e.get("range"):
        t0, t1 = e["range"]
        return [_circ_pt(e, t0 + (t1 - t0) * k / n) for k in range(n + 1)]
    if cv == "Ellipse" and e.get("xaxis") and e.get("range"):
        t0, t1 = e["range"]
        return [_circ_pt(e, t0 + (t1 - t0) * k / n, e["major"], e["minor"]) for k in range(n + 1)]
    if cv in ("BSplineCurve", "BezierCurve") and e.get("poles") and e.get("range"):
        t0, t1 = e["range"]
        pts = [bspline_eval(e, t0 + (t1 - t0) * k / n) for k in range(n + 1)]
        if all(q is not None for q in pts):
            return pts
    return [tuple(e["p0"]), tuple(e["pm"]), tuple(e["p1"])]


def edge_crossings(e, a, z):
    cv = e.get("curve")
    if cv in ("Line", "LineSegment"):
        z0, z1 = dot(e["p0"], a), dot(e["p1"], a)
        if (z0 - z) * (z1 - z) < 0:
            u = (z - z0) / (z1 - z0)
            return [add(e["p0"], mul(sub(e["p1"], e["p0"]), u))]
        return []
    if cv == "Circle" and e.get("xaxis") and e.get("range"):
        A = e["r"] * dot(e["xaxis"], a)
        B = e["r"] * dot(e["yaxis"], a)
        h = z - dot(e["c"], a)
        R = math.hypot(A, B)
        if R < 1e-12 or abs(h) >= R:
            return []
        ph = math.atan2(B, A)
        dl = math.acos(h / R)
        t0, t1 = e["range"]
        out = []
        for t in (ph + dl, ph - dl):
            tt = t0 + (t - t0) % TWO_PI
            if t0 < tt < t1:
                out.append(_circ_pt(e, tt))
        return out
    pts = edge_points(e, 96)
    out = []
    for p, q in zip(pts, pts[1:]):
        z0, z1 = dot(p, a), dot(q, a)
        if (z0 - z) * (z1 - z) < 0 or (z1 == z and z0 != z):
            u = (z - z0) / (z1 - z0)
            out.append(add(p, mul(sub(q, p), u)))
    return out


class _Part:
    def __init__(self, part):
        self.part = part
        self.b = part["brep"]
        self.F = self.b["faces"]
        self.E = self.b["edges"]
        self.holes = part.get("holes") or []
        self.nb = [[] for _ in self.F]
        for j, e in enumerate(self.E):
            fs = e.get("faces") or []
            if len(fs) == 2 and fs[0] != fs[1] and not e.get("degenerate"):
                self.nb[fs[0]].append((j, fs[1], e.get("conv")))
                self.nb[fs[1]].append((j, fs[0], e.get("conv")))
        self.main = [tuple(v) for v in part["frames"]["main"]]
        self.hole_ok = set(j for j, h in enumerate(self.holes) if any(s.get("kind") == "cyl" for s in h.get("segs", [])))
        self.hole_of = {}
        for i, f in enumerate(self.F):
            if f.get("hole") is not None and f["hole"] in self.hole_ok:
                self.hole_of[i] = f["hole"]
        for i, f in enumerate(self.F):
            if i in self.hole_of or f["surf"] != "Plane":
                continue
            st = set(self.hole_of.get(k) for _, k, _ in self.nb[i])
            if len(st) == 1 and None not in st:
                self.hole_of[i] = st.pop()

    def face_edges(self, i, inner_skip_holes=True):
        out = []
        for w_i, w in enumerate(self.F[i]["wires"]):
            js = [j for j, _ in w if j is not None]
            if w_i > 0 and inner_skip_holes and js and all(self._other(j, i) in self.hole_of for j in js):
                continue
            out += js
        return out

    def _other(self, j, i):
        fs = self.E[j]["faces"]
        return fs[1] if fs[0] == i else fs[0]

    def zext(self, i, a):
        zs = []
        for j in self.face_edges(i, False):
            for q in edge_points(self.E[j], 24):
                zs.append(dot(q, a))
        for s in self.F[i]["samples"]:
            zs.append(dot(s[:3], a))
        return (min(zs), max(zs)) if zs else (0.0, 0.0)


CURVED = ("Cylinder", "Toroid", "Sphere", "BSplineSurface", "BezierSurface", "SurfaceOfRevolution", "SurfaceOfExtrusion",
          "OffsetSurface")


def _plane_d(f):
    return dot(f["n"], f["o"])


def _wall_desc(f):
    s = f["surf"]
    if s == "Plane":
        return ["P", [exact(x) for x in f["n"]], exact(_plane_d(f))]
    if s in ("Cylinder", "Cone") and f.get("axis"):
        w = list(f["axis"])
        k = next(i for i in range(3) if abs(w[i]) > 1e-9)
        if w[k] < 0:
            w = [-x for x in w]
        c = f.get("apex") if s == "Cone" else f["c"]
        foot = sub(c, mul(w, dot(c, w)))
        return [s[0], [exact(x) for x in w], [exact(x) for x in foot], exact(f["r"])] + ([exact(f["semi"])] if s == "Cone" else [])
    if s in ("Toroid", "Sphere"):
        return [s[0], [exact(x) for x in f["c"]], exact(f["r"])] + ([exact(f["R"])] if s == "Toroid" else [])
    bb = f["bb"]
    return [s, exact(f["area"]), [exact((bb[i] + bb[i + 3]) / 2) for i in range(3)]]


def _fit_fillet_planes(P, i, A, B):
    fa, fb = P.F[A], P.F[B]
    na, nb = fa["n"], fb["n"]
    w = cross(na, nb)
    if vlen(w) < 1e-6:
        return None
    w = unit(w)
    da, db = _plane_d(fa), _plane_d(fb)

    conv = [c for j, k, c in P.nb[i] if k in (A, B)]
    sgn = -1.0
    Rs = []
    for s in P.F[i]["samples"]:
        p = s[:3]
        best = None
        for sg in (-1.0, 1.0):
            lo, hi = 1e-4, 100.0
            f = lambda R: _line_dist(p, na, nb, w, da + sg * R, db + sg * R) - R
            flo, fhi = f(lo), f(hi)
            if flo * fhi > 0:
                continue
            for _ in range(80):
                m = (lo + hi) / 2
                if f(lo) * f(m) <= 0:
                    hi = m
                else:
                    lo = m
            if best is None or abs(f(lo)) < abs(best[1]):
                best = (lo, f(lo), sg)
        if best is None:
            return None
        Rs.append(best[0])
        sgn = best[2]
    if not Rs:
        return None
    _ = conv, sgn
    return (sum(Rs) / len(Rs), max(Rs) - min(Rs))


def _line_dist(p, na, nb, w, da, db):
    g = dot(na, nb)
    den = 1 - g * g
    al = (da - g * db) / den
    be = (db - g * da) / den
    q = add(mul(na, al), mul(nb, be))
    v = sub(p, q)
    v = sub(v, mul(w, dot(v, w)))
    return vlen(v)


def _width(P, i):
    longest = max((P.E[j]["len"] for j in P.face_edges(i, False)), default=0.0)
    return (P.F[i]["area"] / longest) if longest > 0 else 1e9, longest


def find_blends(P):
    out = {}
    for i, f in enumerate(P.F):
        if i in P.hole_of:
            continue
        sm = {}
        sh = {}
        for j, k, c in P.nb[i]:
            if k == i:
                continue
            d = sm if c == "smooth" else sh
            d[k] = d.get(k, 0.0) + P.E[j]["len"]
        s = f["surf"]
        if s in CURVED and len(sm) >= 2:
            pair = sorted(sm, key=lambda k: -sm[k])[:2]
            rec = {"kind": "fillet", "pair": pair, "surf": s}
            if s in ("Cylinder", "Sphere"):
                rec["r"] = f["r"]
            elif s == "Toroid":
                rec["r"] = f["r"]
            else:
                hint = (f.get("blend") or {}).get("r")
                pl = [k for k in sm if P.F[k]["surf"] == "Plane"]
                fit = _fit_fillet_planes(P, i, pl[0], pl[1]) if len(pl) >= 2 else None
                if fit and fit[1] < 2e-3:
                    rec["r"] = fit[0]; rec["fit"] = "planes"; rec["pair"] = pl[:2]
                elif fit:
                    rec["r"] = fit[0]; rec["variable"] = fit[1]
                elif hint:
                    rec["r"] = hint; rec["fit"] = "tree"
                else:
                    continue
            out[i] = rec
        elif s in ("Plane", "Cone") and len(sh) >= 2:
            wd, longest = _width(P, i)
            if wd > NARROW or longest < 2 * wd:
                continue
            pair = sorted(sh, key=lambda k: -sh[k])[:2]

            angs = [P.E[j].get("angle") for j, k, c in P.nb[i] if k in pair]
            if not angs or not all(a_ is not None and 3.0 < a_ < 87.0 for a_ in angs):
                continue
            rec = {"kind": "chamfer", "pair": pair, "surf": s}
            rec.update(_chamfer_legs(P, i, pair))
            out[i] = rec

    pairs = set(k for r in out.values() for k in r["pair"])
    changed = True
    while changed:
        changed = False
        for i, f in enumerate(P.F):
            if i in out or i in P.hole_of or f["surf"] not in CURVED + ("Cone",):
                continue
            nbs = set(k for _, k, _ in P.nb[i] if k != i)
            if nbs and all(k in out or k in pairs or k in P.hole_of for k in nbs) and any(k in out for k in nbs):
                rr = [out[k].get("r") or max(out[k].get("legs") or [0]) for k in nbs if k in out]
                out[i] = {"kind": "corner", "pair": sorted(k for k in nbs if k not in out)[:2], "surf": f["surf"],
                          "r": max(rr) if rr else 0.0}
                changed = True
    return out


def _chamfer_legs(P, i, pair):
    A, B = pair
    fA, fB, f = P.F[A], P.F[B], P.F[i]
    eA = [j for j, k, _ in P.nb[i] if k == A]
    eB = [j for j, k, _ in P.nb[i] if k == B]
    if not eA or not eB:
        return {}
    mA = P.E[max(eA, key=lambda j: P.E[j]["len"])]["pm"]
    mB = P.E[max(eB, key=lambda j: P.E[j]["len"])]["pm"]
    out = {}
    if fA["surf"] == "Plane" and fB["surf"] == "Plane":
        w = cross(fA["n"], fB["n"])
        if vlen(w) > 1e-9:
            w = unit(w)
            la = _line_dist(mA, fA["n"], fB["n"], w, _plane_d(fA), _plane_d(fB))
            lb = _line_dist(mB, fA["n"], fB["n"], w, _plane_d(fA), _plane_d(fB))
            out["legs"] = [la, lb]
    elif {fA["surf"], fB["surf"]} == {"Plane", "Cylinder"}:
        pl, cy = (fA, fB) if fA["surf"] == "Plane" else (fB, fA)
        mp, mc = (mA, mB) if fA["surf"] == "Plane" else (mB, mA)
        w = unit(cy["axis"])
        if abs(dot(w, pl["n"])) < AX:
            n = pl["n"]
            c = cy["c"]
            v = cross(w, n)
            h = _plane_d(pl) - dot(c, n)
            if abs(h) < cy["r"]:
                t = math.sqrt(cy["r"] ** 2 - h * h)
                cands = [add(c, add(mul(n, h), mul(v, sg * t))) for sg in (-1, 1)]
                proj = lambda p: sub(p, mul(w, dot(sub(p, c), w)))
                best = min(cands, key=lambda q: vlen(sub(proj(mp), q)) + vlen(sub(proj(mc), q)))
                lp, lc = vlen(sub(proj(mp), best)), vlen(sub(proj(mc), best))
                out["legs"] = [lp, lc] if fA["surf"] == "Plane" else [lc, lp]
                out["virtual_edge"] = "plane-cylinder"
        elif abs(abs(dot(w, pl["n"])) - 1) < AX and f["surf"] == "Cone":
            c = cy["c"]
            rp = vlen(sub(sub(mp, c), mul(w, dot(sub(mp, c), w))))
            zc, zp = dot(mc, w), _plane_d(pl) * dot(pl["n"], w)
            la, lb = abs(rp - cy["r"]), abs(zc - zp)
            out["legs"] = [la, lb] if fA["surf"] == "Plane" else [lb, la]
    if "legs" in out:
        la, lb = out["legs"]
        out["angle"] = math.degrees(math.atan2(lb, la)) if la > 0 else 90.0
    return out


AXES = {"t": (0, 1, 2), "r": (1, 2, 0), "u": (2, 0, 1)}


def classify(P, blends, a):
    cls = {}
    for i, f in enumerate(P.F):
        s = f["surf"]
        if i in P.hole_of:
            cls[i] = ("hole",)
            continue
        if s == "Plane":
            c = abs(dot(f["n"], a))
            if c < AX:
                cls[i] = ("wall",); continue
            if c > 1 - 1e-9:
                cls[i] = ("end",); continue
        elif s == "Cylinder":
            if abs(abs(dot(f["axis"], a)) - 1) < 1e-9:
                cls[i] = ("wall",); continue
        elif s not in ("Cone", "Toroid", "Sphere") and len(f["samples"]) >= 3 and \
                all(abs(dot(q[3:], a)) < AX for q in f["samples"]):
            cls[i] = ("cwall",); continue
        if i in blends:
            cls[i] = ("blend",)
            continue
        if s in ("Cone", "Toroid", "Sphere", "SurfaceOfRevolution"):
            cls[i] = ("x", "R1")
        elif s == "Plane" or s == "Cylinder":
            cls[i] = ("x", "R5")
        else:
            cls[i] = ("x", "R2")
    return cls


def axis_frames(P):
    out = {}
    for lab, (i1, i2, ia) in AXES.items():
        out[lab] = (P.main[i1], P.main[i2], P.main[ia])
    return out


def _heights(ext, zz):
    zl, zh, lo, hi = ext
    out = []
    for z in zz:
        if zl < z < zh:
            out.append(z)
        elif lo - 1e-9 <= z <= zl:
            out.append(zl + min(1e-3, (zh - zl) / 3))
        elif zh <= z <= hi + 1e-9:
            out.append(zh - min(1e-3, (zh - zl) / 3))
    return sorted(set(out))


def _merge(ivs):
    out = []
    for a, b in sorted(ivs):
        if out and a <= out[-1][1] + 1e-9:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _pairs(xs):
    xs = sorted(xs)
    if len(xs) % 2:
        return None
    return [(xs[k], xs[k + 1]) for k in range(0, len(xs), 2) if xs[k + 1] - xs[k] > 1e-9]


class _Tracer:
    def __init__(self, P, fr, blendish=()):
        self.P = P
        self.blendish = set(blendish)
        self.e1, self.e2, self.a = fr
        self.cache = {}

    def p2(self, p):
        return (dot(p, self.e1), dot(p, self.e2))

    def _by_height(self, i, zs, coord, closed=False):
        out = []
        for z in zs:
            xs = []
            for j in self.P.face_edges(i):
                if self.P.E[j].get("seam"):
                    continue
                bl = self.P._other(j, i) in self.blendish
                xs += [(coord(q), bl) for q in edge_crossings(self.P.E[j], self.a, z)]
            xs.sort()
            if closed:
                if not xs:
                    out.append((None, None)); continue
                xs = [(self.u0, False)] + xs + [(self.u0 + TWO_PI, False)]
            if len(xs) % 2:
                continue
            for k in range(0, len(xs), 2):
                (x0, b0), (x1, b1) = xs[k], xs[k + 1]
                if not b0 and not b1 and x1 - x0 > 1e-9:
                    out.append((x0, x1))
        return out

    def plane(self, i, zs):
        f = self.P.F[i]
        n, o = f["n"], f["o"]
        d3 = unit(cross(self.a, n))
        ivs = self._by_height(i, zs, lambda q: dot(sub(q, o), d3))
        o2 = self.p2(o)
        dd = self.p2(d3)
        return [Lseg((o2[0] + dd[0] * s0, o2[1] + dd[1] * s0), (o2[0] + dd[0] * s1, o2[1] + dd[1] * s1), i)
                for s0, s1 in _merge(ivs)]

    def cyl(self, i, zs):
        f = self.P.F[i]
        c, w, r, X, Y = f["c"], f["axis"], f["r"], f["xaxis"], f["yaxis"]
        u0, u1 = f["urange"]
        full = u1 - u0 >= TWO_PI - 1e-9

        def u_of(q):
            v = sub(q, c)
            d = (math.atan2(dot(v, Y), dot(v, X)) - u0) % TWO_PI
            if d > (u1 - u0) + 1e-7 and TWO_PI - d < 1e-7:
                d -= TWO_PI
            return u0 + d
        zl, zh = self.P.zext(i, self.a)
        self.u0 = u0
        ivs = []
        for iv in self._by_height(i, [z for z in zs if zl < z < zh], u_of, closed=full):
            ivs.append((u0, u0 + TWO_PI) if iv[0] is None else iv)
        out = []
        c2 = self.p2(c)
        ax = math.atan2(dot(X, self.e2), dot(X, self.e1))
        X2, Y2 = self.p2(X), self.p2(Y)
        sg = 1.0 if X2[0] * Y2[1] - X2[1] * Y2[0] > 0 else -1.0
        for ua, ub in _merge(ivs):
            out.append(Aseg(c2, r, ax + sg * ua, sg * (ub - ua), i))
        return out

    def curve(self, i, zs, report):
        f = self.P.F[i]
        zl, zh = self.P.zext(i, self.a)
        if not any(zl < z < zh for z in zs):
            return []
        best = None
        for j in self.P.face_edges(i, False):
            e = self.P.E[j]
            pts = edge_points(e, 64)
            zz = [dot(q, self.a) for q in pts]
            if max(zz) - min(zz) < 1e-6 and d2(self.p2(pts[0]), self.p2(pts[-1])) > 1e-6:
                best = [self.p2(q) for q in pts]
                break
        if best is None:
            report[i] = "нет кривой постоянной высоты"
            return []
        fit = fit_arc_or_line(best)
        if fit["t"] == "L":
            return [Lseg(best[0], best[-1], i)]
        if fit["t"] == "A":
            return [Aseg(fit["c"], fit["r"], fit["a0"], fit["sw"], i)]
        report[i] = "отклонение от дуги и отрезка %.4f мм" % fit["dev"]
        return [Lseg(p, q, i) for p, q in zip(best, best[1:])]


def fit_circle(pts):
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    u = [(p[0] - mx, p[1] - my) for p in pts]
    suu = sum(a * a for a, b in u); svv = sum(b * b for a, b in u); suv = sum(a * b for a, b in u)
    suuu = sum(a ** 3 for a, b in u); svvv = sum(b ** 3 for a, b in u)
    suvv = sum(a * b * b for a, b in u); svuu = sum(b * a * a for a, b in u)
    det = suu * svv - suv * suv
    if abs(det) < 1e-18:
        return None
    r1 = 0.5 * (suuu + suvv); r2 = 0.5 * (svvv + svuu)
    uc = (r1 * svv - r2 * suv) / det
    vc = (suu * r2 - suv * r1) / det
    c = (uc + mx, vc + my)
    r = sum(d2(c, p) for p in pts) / n
    return c, r


def fit_arc_or_line(pts, tol=SPLINE_FIT):
    p, q = pts[0], pts[-1]
    L = d2(p, q)
    dev = max(abs((x[0] - p[0]) * (q[1] - p[1]) - (x[1] - p[1]) * (q[0] - p[0])) / L for x in pts) if L > 0 else 1e9
    if dev < tol:
        return {"t": "L"}
    m = pts[len(pts) // 2]
    fc = fit_circle(pts)
    if fc is None:
        return {"t": "curve", "dev": dev}
    (ux, uy), r = fc

    mx, my = (p[0] + q[0]) / 2, (p[1] + q[1]) / 2
    bx, by = -(q[1] - p[1]) / L, (q[0] - p[0]) / L
    k = (ux - mx) * bx + (uy - my) * by
    ux, uy = mx + bx * k, my + by * k
    r = d2((ux, uy), p)
    dv = max(abs(d2((ux, uy), x) - r) for x in pts)
    if dv >= tol:
        return {"t": "curve", "dev": min(dev, dv)}
    a0 = math.atan2(p[1] - uy, p[0] - ux)
    am = math.atan2(m[1] - uy, m[0] - ux)
    a1 = math.atan2(q[1] - uy, q[0] - ux)
    swp = (a1 - a0) % TWO_PI
    if (am - a0) % TWO_PI > swp:
        swp = swp - TWO_PI
    return {"t": "A", "c": (ux, uy), "r": r, "a0": a0, "sw": swp}


class _Hole:
    def __init__(self, h):
        self.a = tuple(h["a"])
        self.foot = tuple(h["foot"])
        self.segs = []
        for s in h["segs"]:
            if s["kind"] == "cyl":
                r = s["d"] / 2
                self.segs.append((s["t0"], s["t1"], r, r))
            else:
                ends = sorted(s.get("ends") or [])
                if len(ends) >= 2:
                    (ta, da), (tb, db) = ends[0], ends[-1]
                    self.segs.append((ta, tb, da / 2, db / 2))
                elif len(ends) == 1:
                    te, de = ends[0]
                    other = s["t0"] if abs(s["t0"] - te) > abs(s["t1"] - te) else s["t1"]
                    lo, hi = sorted((te, other))
                    self.segs.append((lo, hi, de / 2 if lo == te else 0.0, de / 2 if hi == te else 0.0))
        self.t0 = min(s[0] for s in self.segs) if self.segs else 0
        self.t1 = max(s[1] for s in self.segs) if self.segs else 0
        self.rmax = max(max(s[2], s[3]) for s in self.segs) if self.segs else 0

    def contains(self, p):
        t = dot(p, self.a)
        if t <= self.t0 or t >= self.t1:
            return False
        v = sub(sub(p, self.foot), mul(self.a, dot(sub(p, self.foot), self.a)))
        rho = vlen(v)
        if rho >= self.rmax:
            return False
        for t0, t1, r0, r1 in self.segs:
            if t0 < t < t1:
                r = r0 + (r1 - r0) * (t - t0) / (t1 - t0) if t1 > t0 else max(r0, r1)
                if rho < r:
                    return True
        return False


class _Zone:
    def __init__(self, P, i, rec):
        f = P.F[i]
        self.face = i
        self.kind = rec["kind"]
        size = rec.get("r") or max(rec.get("legs") or [0.0]) or 1.0
        self.m = 2.0 * size + 2 * DELTA
        bb = f["bb"]
        self.bb = [bb[k] - self.m for k in range(3)] + [bb[k + 3] + self.m for k in range(3)]
        self.cyl = None
        if f["surf"] == "Cylinder":
            self.cyl = (f["c"], unit(f["axis"]), f["r"] * 2 + 2 * DELTA)

    def contains(self, p):
        b = self.bb
        if not (b[0] <= p[0] <= b[3] and b[1] <= p[1] <= b[4] and b[2] <= p[2] <= b[5]):
            return False
        if self.cyl:
            c, w, R = self.cyl
            v = sub(p, c)
            v = sub(v, mul(w, dot(v, w)))
            return vlen(v) <= R
        return True


def recognize(part, axis=None, technology=None):
    P = _Part(part)
    blends = find_blends(P)
    frs = axis_frames(P)
    scores = []
    for lab in ("t", "r", "u"):
        cls = classify(P, blends, frs[lab][2])
        unexpl = [i for i, c in cls.items() if c[0] == "x"]
        ends = sorted(set(round(dot(P.F[i]["n"], P.F[i]["o"]) * (1 if dot(P.F[i]["n"], frs[lab][2]) > 0 else -1), 6)
                          for i, c in cls.items() if c[0] == "end"))
        scores.append(((len(unexpl), len(ends), "tru".index(lab)), lab, cls))
    scores.sort()
    cands = [s for s in scores if s[1] == axis] if axis else scores
    best = None
    for sc in cands:
        m = _recognize_axis(part, P, blends, frs, sc[1], sc[2], scores, bool(axis), technology)
        v = verify(m, part)
        m["_verify"] = v
        rank = (0 if v["ok"] else 1, len(m["uncovered"]), v["samples"]["failed"] + v["membership"]["failed"])
        if best is None or rank < best[0]:
            best = (rank, m)
        if rank[:2] == (0, 0):
            break
    return best[1]


def _recognize_axis(part, P, blends, frs, lab, cls, scores, forced, technology):
    model = {"axis": lab, "forced": forced, "frame": [list(v) for v in frs[lab]], "elements": [], "refusals": [],
             "warnings": [], "slab_errors": [], "curve": {}, "candidates": [{"axis": s[1], "unexplained": s[0][0],
                                                                              "levels": s[0][1]} for s in scores]}
    e1, e2, a = frs[lab]
    tr = _Tracer(P, frs[lab], [i for i, c in cls.items() if c[0] == "blend"])

    lv = []
    for i, c in cls.items():
        if c[0] == "end":
            lv.append((dot(P.F[i]["o"], a), i))
    zs = sorted(set(round(z, 6) for z, _ in lv))
    levels = []
    for z in zs:
        if not levels or z - levels[-1] > 1e-5:
            levels.append(z)
    model["levels"] = [exact(z) for z in levels]
    holes = {j: _Hole(P.holes[j]) for j in P.hole_ok}
    walls = [i for i, c in cls.items() if c[0] in ("wall", "cwall")]

    wext = {}
    for i in walls:
        zl_, zh_ = P.zext(i, a)
        lo, hi = zl_, zh_
        for b_, rec in blends.items():
            if cls.get(b_, ("",))[0] != "blend" or i not in rec["pair"]:
                continue
            for o_ in rec["pair"]:
                if o_ != i and cls.get(o_, ("",))[0] == "end":
                    ze = dot(P.F[o_]["o"], a)
                    lo, hi = min(lo, ze), max(hi, ze)
        wext[i] = (zl_, zh_, lo, hi)
    slabs = []
    for k in range(len(levels) - 1):
        zl, zh = levels[k], levels[k + 1]
        zz = [zl + (zh - zl) * (j + 0.5 + 0.0173) / (Z_SAMPLES + 0.05) for j in range(Z_SAMPLES)]
        segs = []
        for i in walls:
            f = P.F[i]
            hz = _heights(wext[i], zz)
            if not hz:
                continue
            if cls[i][0] == "cwall":
                segs += tr.curve(i, hz, model["curve"])
            elif f["surf"] == "Plane":
                segs += tr.plane(i, hz)
            else:
                segs += tr.cyl(i, hz)
        raw = list(segs)
        segs, err = _close(segs, holes, (zl + zh) / 2, e1, e2, a)
        if err:
            model["slab_errors"].append({"slab": [exact(zl), exact(zh)], "open_ends": err})
        slabs.append({"z": (zl, zh), "segs": segs, "raw": raw})
    model["_slabs"] = slabs

    if slabs:
        Pseg = slabs[0]["segs"] if len(slabs) == 1 else bool_op([s["segs"] for s in slabs], lambda *x: any(x))
    else:
        Pseg = []
    body_comps, opened = components(Pseg)
    model["_P"] = Pseg
    owner = {}

    def own(fs, key):
        for f in fs:
            if f is not None:
                owner.setdefault(f, []).append(key)
    zmin, zmax = (levels[0], levels[-1]) if levels else (0.0, 0.0)
    body = {"kind": "prism", "axis": lab, "z": [exact(zmin), exact(zmax)], "length": exact(zmax - zmin), "faces": []}
    bwalls = sorted(set(s["f"] for s in Pseg if s.get("f") is not None))
    ends = [i for z, i in lv if abs(z - zmin) < 1e-5 or abs(z - zmax) < 1e-5]
    body["faces"] = sorted(set(bwalls + ends))
    body["profile"] = _profile_rec(body_comps, P)
    body["key"] = "prism-" + _h(["prism", lab, sorted(_wall_desc(P.F[i]) for i in bwalls)])
    body["sig"] = "prism|%s|%s|w%d" % (lab, _topo(body_comps[0]["outer"]) if body_comps else "-",
                                       sum(len(c["holes"]) for c in body_comps))
    body["_csg"] = {"P": Pseg, "z": (zmin, zmax)}
    model["elements"].append(body)

    for c in body_comps:
        for h in c["holes"]:
            fs = sorted(set(s["f"] for s in h if s.get("f") is not None))
            el = {"kind": "window", "axis": lab, "faces": fs, "profile": _loop_rec(h, P), "parent": body["key"]}
            el["key"] = "window-" + _h(["window", lab, sorted(_wall_desc(P.F[i]) for i in fs)])
            el["sig"] = "window|%s|%s" % (lab, _topo(h))
            model["elements"].append(el)

    for c in body_comps:
        for s in c["outer"]:
            if s["t"] == "A" and not is_circle(s) and s.get("f") is not None:
                conv = (s["sw"] > 0) == (loop_area(c["outer"]) > 0)
                el = {"kind": "profile_arc", "axis": lab, "faces": [s["f"]], "r": exact(s["r"]),
                      "c": [exact(s["c"][0]), exact(s["c"][1])], "convex": conv,
                      "angle": exact(math.degrees(abs(s["sw"]))), "parent": body["key"]}
                if not conv:
                    el["apex"] = _apex(c["outer"], s, P)
                el["key"] = "arc-" + _h(["arc", lab, _wall_desc(P.F[s["f"]])])
                el["sig"] = "profile_arc|%s|%s" % (lab, "convex" if conv else "concave")
                model["elements"].append(el)

    for c in body_comps:
        model["elements"] += _profile_chamfers([x for x in c["outer"]], P, lab, body["key"], set(model["curve"]))
    sheet_like = _sheet(body_comps, P) is not None
    if not sheet_like:
        for c in body_comps:
            model["elements"] += _profile_notches(c["outer"], P, lab, body["key"], model["elements"])

    feats = []
    for k, sl in enumerate(slabs):
        if len(slabs) == 1:
            break
        V = bool_op([Pseg, sl["segs"]], lambda p, r: p and not r)
        comps, _op = components(V)
        Rk = Region(sl["segs"])
        sl["voids"] = []
        for cmp in comps:
            sig = (loop_sig(cmp["outer"]), tuple(sorted(loop_sig(h) for h in cmp["holes"])))
            sl["voids"].append({"sig": sig, "c": cmp, "Rk": Rk})
    feats = _group_voids(slabs)
    pieces = _decompose(feats, slabs)
    Pr = Region(Pseg) if Pseg else None
    void_elements = []
    for F in pieces:
        el = _void_element(F, slabs, levels, P, lab, a, e1, e2, Pr, lv, model)
        if el:
            void_elements.append(el)

    for el in void_elements:
        ref = el.pop("_parent_ref", None)
        el["_par"] = None
        if ref:
            k = ref[1]
            pt = el["_F"]["c"]["pt"]
            cands = [e2 for e2 in void_elements if e2 is not el and e2["_F"]["k0e"] <= k <= e2["_F"]["k1e"] and
                     Region(e2["_csg"]["segs"]).contains(pt)]
            if cands:
                el["_par"] = cands[0]
    done, busy = set(), set()

    def key_of(el):
        if id(el) in done:
            return el["key"]
        busy.add(id(el))
        par = el.get("_par")
        if par is not None and id(par) in busy:
            el["_par"] = par = None
            el["cavity"] = True
        pk = key_of(par) if par is not None else body["key"]
        el["parent"] = pk
        base = [el["kind"], lab, sorted(_wall_desc(P.F[i]) for i in el["walls"]), el.get("open"), pk]
        if el["kind"] == "relief":
            base.append(exact(el["z"][0]))
        el["key"] = el["kind"] + "-" + _h(base)
        if el.get("floor"):
            el["floor"]["key"] = "floor-" + _h(["floor", el["key"], exact(el["floor"]["z"])])
        done.add(id(el))
        return el["key"]
    for el in void_elements:
        key_of(el)
    for el in void_elements:
        el.pop("_par", None)
        el.pop("_F", None)
        if el["kind"] == "relief":
            body["faces"] = sorted(set(body["faces"]) | set(el["floor"]["faces"] if el.get("floor") else []))
            body.setdefault("reliefs", []).append({"z": el["z"], "_csg": el["_csg"], "key": el["key"]})
            for b_ in el.pop("_bosses", []):
                b_["parent"] = body["key"]
                b_["key"] = "boss-" + _h(["boss", lab, sorted(_wall_desc(P.F[i]) for i in b_["walls"]), body["key"]])
                b_["sig"] = "boss|%s|%s" % (lab, b_.pop("_topo"))
                model["elements"].append(b_)
            continue
        bos = el.pop("_bosses", [])
        model["elements"].append(el)
        for b_ in bos:
            b_["parent"] = el["key"]
            b_["key"] = "boss-" + _h(["boss", lab, sorted(_wall_desc(P.F[i]) for i in b_["walls"]), el["key"]])
            b_["sig"] = "boss|%s|%s" % (lab, b_.pop("_topo"))
            model["elements"].append(b_)

    model["elements"] += _hole_elements(P, lab, frs)

    for i, rec in sorted(blends.items()):
        if cls.get(i, ("",))[0] != "blend":
            continue
        el = {"kind": rec["kind"], "faces": [i], "surf": rec["surf"], "pair": rec["pair"]}
        if rec.get("r") is not None:
            el["r"] = exact(rec["r"])
        if rec.get("legs"):
            el["legs"] = [exact(x) for x in rec["legs"]]
            el["angle"] = exact(rec.get("angle", 45.0))
        if rec.get("variable") is not None:
            el["variable"] = round(rec["variable"], 4)
        if P.F[i].get("blend"):
            el["tree"] = {k: v for k, v in P.F[i]["blend"].items() if k in ("feature", "kind", "r", "size", "size2", "angle")}
        f = P.F[i]
        edge_dir = None
        if f["surf"] in ("Cylinder", "Cone", "Toroid") and f.get("axis"):
            edge_dir = _dir_label(f["axis"], P.main)
        el["edge"] = edge_dir
        el["key"] = rec["kind"] + "-" + _h([rec["kind"], _wall_desc(f), sorted(_wall_desc(P.F[k]) for k in rec["pair"])])
        el["sig"] = "%s|%s|%s" % (rec["kind"], f["surf"], edge_dir or "-")
        el["_zone"] = rec
        model["elements"].append(el)

    sheet = _sheet(body_comps, P)
    if sheet:
        body["kind"] = "sheet"
        body["sheet"] = sheet
        body["sig"] = body["sig"].replace("prism", "sheet", 1)
    elif technology in ("sheet", "T"):
        model["refusals"].append(_ref("R8", "технология «лист», профиль не полоса постоянной толщины", None, []))

    for i, c in sorted(cls.items()):
        if c[0] == "x":
            model["refusals"].append(_ref(c[1], "%s %s (%s)" % (P.F[i].get("name"), P.F[i]["surf"],
                                                               {"R1": "поверхность вращения не скругление",
                                                                "R2": "кривая поверхность",
                                                                "R5": "наклонная к осям детали"}[c[1]]),
                                          _zone_of(P, [i]), [P.F[i].get("name")]))
    for i, why in sorted(model["curve"].items()):
        model["refusals"].append(_ref("R2", "%s: %s" % (P.F[i].get("name"), why), _zone_of(P, [i]), [P.F[i].get("name")]))
    for el in model["elements"]:
        if el["kind"] == "hole" and el.get("oblique"):
            model["refusals"].append(_ref("R5", "отверстие с осью %s не параллельно осям детали" % el["axis_vec"],
                                          _zone_of(P, el["faces"]), [P.F[i].get("name") for i in el["faces"]]))
        if el["kind"] in ("fillet", "corner") and el.get("variable") is not None:
            model["refusals"].append(_ref("R9", "%s: радиус меняется на %.4f мм" % (P.F[el["faces"][0]].get("name"),
                                                                                el["variable"]),
                                          _zone_of(P, el["faces"]), [P.F[el["faces"][0]].get("name")]))
    finish(model, part)
    return model


def finish(model, part):
    P = _Part(part)
    covered = set()
    for el in model["elements"]:
        covered |= set(el.get("faces") or [])
        covered |= set(el.get("walls") or [])
        covered |= set((el.get("floor") or {}).get("faces") or [])
        covered |= set((el.get("ends") or {}).get("faces") or [])
    model["uncovered"] = [P.F[i].get("name") for i in range(len(P.F)) if i not in covered]
    model["refusals"] = [r for r in model["refusals"] if r["code"] != "R4"]
    if model["uncovered"]:
        idx = [i for i in range(len(P.F)) if i not in covered]
        model["refusals"].append(_ref("R4", "грани без элемента: %s" % ", ".join(model["uncovered"][:12]) +
                                      (" …" if len(model["uncovered"]) > 12 else ""), _zone_of(P, idx), model["uncovered"]))
    warn = []
    for el in model["elements"]:
        for k in (("r", "depth") if el["kind"] == "hole" else ("r", "depth", "length", "width", "height")):
            v = el.get(k)
            if isinstance(v, (int, float)) and decimals(v) >= 3:
                warn.append("%s %s = %s: не кругло — проверить замысел" % (el["kind"], k, v))
    model["warnings"] = warn


def _ref(code, text, zone, faces):
    return {"code": code, "text": REFUSAL_TEXT[code] + " — " + text, "zone": zone, "faces": faces}


def _zone_of(P, idx):
    bbs = [P.F[i]["bb"] for i in idx]
    if not bbs:
        return None
    return [round(min(b[k] for b in bbs), 4) for k in range(3)] + [round(max(b[k + 3] for b in bbs), 4) for k in range(3)]


def _dir_label(v, main):
    for lab, k in (("r", 0), ("u", 1), ("t", 2)):
        c = dot(v, main[k])
        if abs(abs(c) - 1) < 1e-6:
            return lab
    return None


def _topo(loop):
    nl = sum(1 for s in loop if s["t"] == "L")
    na = sum(1 for s in loop if s["t"] == "A")
    return "L%dA%d" % (nl, na)


def _loop_rec(loop, P):
    out = []
    for s in loop:
        if s["t"] == "L":
            out.append({"t": "line", "p": [exact(s["p"][0]), exact(s["p"][1])], "q": [exact(s["q"][0]), exact(s["q"][1])],
                        "face": P.F[s["f"]].get("name") if s.get("f") is not None else None})
        else:
            p, q = at(s, 0), at(s, 1)
            out.append({"t": "circle" if is_circle(s) else "arc", "c": [exact(s["c"][0]), exact(s["c"][1])], "r": exact(s["r"]),
                        "p": [exact(p[0]), exact(p[1])], "q": [exact(q[0]), exact(q[1])],
                        "sweep": exact(math.degrees(s["sw"])),
                        "face": P.F[s["f"]].get("name") if s.get("f") is not None else None})
    return out


def _profile_rec(comps, P):
    out = []
    from .eskd_geom2 import seg_bb
    for c in comps:
        bbs = [seg_bb(s) for s in c["outer"]]
        bb = [min(b[0] for b in bbs), min(b[1] for b in bbs), max(b[2] for b in bbs), max(b[3] for b in bbs)] if bbs             else [0, 0, 0, 0]
        out.append({"outer": _loop_rec(c["outer"], P), "bb": [exact(x) for x in bb],
                    "size": [exact(bb[2] - bb[0]), exact(bb[3] - bb[1])], "windows": len(c["holes"])})
    return out


def _close(segs, holes, zmid, e1, e2, a):
    loops, opened = chain(segs)
    if not opened:
        return segs, None
    ends = []
    for ch in opened:
        ends.append(at(ch[0], 0))
        ends.append(at(ch[-1], 1))

    def to3(q):
        return add(add(mul(e1, q[0]), mul(e2, q[1])), mul(a, zmid))

    def chord_in_hole(p, q):
        for h in holes.values():
            if all(h.contains(to3((p[0] + (q[0] - p[0]) * u, p[1] + (q[1] - p[1]) * u))) for u in (0.2, 0.4, 0.5, 0.6, 0.8)):
                return True
        return False
    used = set()
    pairs = []
    for i in range(len(ends)):
        for j in range(i + 1, len(ends)):
            pairs.append((d2(ends[i], ends[j]), i, j))
    pairs.sort()
    out = list(segs)
    for dd, i, j in pairs:
        if i in used or j in used or dd < 1e-9:
            continue
        if chord_in_hole(ends[i], ends[j]):
            out.append(Lseg(ends[i], ends[j], None))
            used.add(i); used.add(j)
    left = [ends[k] for k in range(len(ends)) if k not in used]
    loops, opened = chain(out)
    if opened:
        return [s for lp in loops for s in lp], [[round(x, 4) for x in q] for q in left][:12]
    return out, None


def _group_voids(slabs):
    feats = []
    openf = {}
    for k, sl in enumerate(slabs):
        nxt = {}
        for v in sl.get("voids", []):
            f = openf.get(v["sig"])
            if f is not None and f["k1"] == k - 1:
                f["k1"] = k
                f["Rks"].append(v["Rk"])
            else:
                f = {"k0": k, "k1": k, "c": v["c"], "sig": v["sig"], "Rks": [v["Rk"]]}
                feats.append(f)
            nxt[v["sig"]] = f
        openf = nxt
    return feats


def _on_outline(p, loop, tol=1e-6):
    from .eskd_geom2 import param_on
    return any(param_on(s, p, tol) is not None for s in loop)


def _decompose(feats, slabs):
    n = len(slabs)
    for F in feats:
        F["R"] = Region(F["c"]["segs"])
        F["k0e"], F["k1e"] = F["k0"], F["k1"]

    def at_slab(k):
        return [G for G in feats if G["k0"] <= k <= G["k1"]]
    edge = {}
    for F in feats:
        pt = F["c"]["pt"]
        for G, d in ((next((G for G in at_slab(F["k1"] + 1) if G["R"].contains(pt)), None), "+"),
                     (next((G for G in at_slab(F["k0"] - 1) if G["R"].contains(pt)), None), "-")):
            if G is None:
                continue
            if bool_op([F["c"]["segs"], G["c"]["segs"]], lambda f, g: f and not g):
                continue
            if any(_on_outline(at(s, 0.5), G["c"]["outer"]) for s in F["c"]["outer"]):
                edge.setdefault(id(G), []).append(F)
                F.setdefault("edge_of", []).append((G, d))
    for _ in range(n + 1):
        for F in feats:
            for G, d in F.get("edge_of", []):
                if d == "+":
                    F["k1e"] = max(F["k1e"], G["k1e"])
                else:
                    F["k0e"] = min(F["k0e"], G["k0e"])
    out = []
    for F in feats:
        ch = edge.get(id(F))
        if not ch:
            out.append(F)
            continue
        rest = bool_op([F["c"]["segs"]] + [c["c"]["segs"] for c in ch], lambda f, *cs: f and not any(cs))
        comps, _o = components(rest)
        for cmp in comps:
            out.append({"k0": F["k0"], "k1": F["k1"], "k0e": F["k0e"], "k1e": F["k1e"], "c": cmp, "Rks": F["Rks"],
                        "rest_of": True})
    return out


def _void_element(F, slabs, levels, P, lab, a, e1, e2, Pr, lv, model):
    c = F["c"]
    z0, z1 = levels[F["k0e"]], levels[F["k1e"] + 1]
    pt = c["pt"]
    R = Region(c["segs"])
    Rk = F["Rks"][0]

    flags = []
    for s in c["outer"]:
        m = at(s, 0.5)
        t = tangent(s, 0.5)
        l, r = (m[0] - t[1] * 1e-4, m[1] + t[0] * 1e-4), (m[0] + t[1] * 1e-4, m[1] - t[0] * 1e-4)
        flags.append(Rk.contains(l) != Rk.contains(r))

    walls = set()
    for k in range(F["k0e"], F["k1e"] + 1):
        for s in slabs[k]["segs"]:
            if s.get("f") is not None and _on_outline(at(s, 0.5), c["outer"]):
                walls.add(s["f"])
    walls = sorted(walls)
    runs = 0
    for k in range(len(flags)):
        if not flags[k] and flags[k - 1]:
            runs += 1
    if not any(flags):
        runs = -1

    up = any(F2 for F2 in _feats_at(slabs, F["k1e"] + 1) if Region(F2["c"]["segs"]).contains(pt))
    down = any(F2 for F2 in _feats_at(slabs, F["k0e"] - 1) if Region(F2["c"]["segs"]).contains(pt))
    top = F["k1e"] == len(slabs) - 1
    bot = F["k0e"] == 0
    opn = "+" if (top or up) and not (bot or down) else "-" if (bot or down) and not (top or up) else \
        "both" if (top or up) and (bot or down) else None
    el = {"axis": lab, "z": [exact(z0), exact(z1)], "open": opn, "walls": walls, "faces": list(walls),
          "_csg": {"segs": c["segs"], "z": (z0, z1)}}

    parent = None
    if opn in ("+", "both") and not top:
        parent = ("up", F["k1e"] + 1)
    elif opn == "-" and not bot:
        parent = ("down", F["k0e"] - 1)
    el["_parent_ref"] = parent
    def ends_at(zf, nsg):
        return [i for z, i in lv if abs(z - zf) < 1e-5 and dot(P.F[i]["n"], a) * nsg > 0 and
                any(R.contains((dot(q[:3], e1), dot(q[:3], e2))) for q in P.F[i]["samples"][:5])]

    zo0, zo1 = levels[F["k0"]], levels[F["k1"] + 1]
    lo_z = zo0 if ends_at(zo0, 1.0) else z0
    hi_z = zo1 if ends_at(zo1, -1.0) else z1
    f0, f1 = ends_at(lo_z, 1.0), ends_at(hi_z, -1.0)
    if opn == "-":
        f0, f1, zf, zo = f1, f0, hi_z, lo_z
    else:
        zf, zo = lo_z, hi_z
    el["floor"] = {"z": exact(zf), "faces": f0} if f0 else None
    el["ends"] = {"z": exact(zo), "faces": f1} if f1 else None
    if opn == "+":
        el["depth"] = exact(levels[-1] - z0)
    elif opn == "-":
        el["depth"] = exact(z1 - levels[0])
    el["height"] = exact(z1 - z0)

    bos = []
    for h in c["holes"]:
        ip = _inner(h, c)
        if Pr is not None and not Pr.contains(ip):
            continue
        fs = sorted(set(s["f"] for s in h if s.get("f") is not None))
        top_f = [i for z, i in lv if abs(z - z1) < 1e-5 and dot(P.F[i]["n"], a) > 0 and
                 any(Region(h).contains((dot(q[:3], e1), dot(q[:3], e2))) for q in P.F[i]["samples"][:5])]
        bos.append({"kind": "boss", "axis": lab, "walls": fs, "faces": fs + top_f, "z": [exact(z0), exact(z1)],
                    "height": exact(z1 - z0), "profile": _loop_rec(h, P), "_topo": _topo(h)})
    el["_bosses"] = bos
    if runs == -1:
        el["kind"] = "relief"
    elif runs == 0:
        el["kind"] = "slot" if _stadium(c["outer"]) else "pocket"
    elif runs == 1:
        el["kind"] = "step"
    else:
        el["kind"] = "slot"
    el["profile"] = _loop_rec(c["outer"], P)
    xs = [x for s in c["outer"] for x in (at(s, 0)[0], at(s, 1)[0], at(s, 0.5)[0])]
    ys = [x for s in c["outer"] for x in (at(s, 0)[1], at(s, 1)[1], at(s, 0.5)[1])]
    el["bb"] = [exact(min(xs)), exact(min(ys)), exact(max(xs)), exact(max(ys))]
    el["length"], el["width"] = exact(max(xs) - min(xs)), exact(max(ys) - min(ys))
    cr = sorted(set(exact(s["r"]) for s, w in zip(c["outer"], flags) if w and s["t"] == "A" and not is_circle(s)))
    el["corner_r"] = cr
    el["sig"] = "%s|%s|open=%s|%s|islands=%d" % (el["kind"], lab, opn, _topo(c["outer"]), len(c["holes"]))
    el["_F"] = F
    _ = model
    return el


def _apex(loop, s, P):
    k = next(i for i, x in enumerate(loop) if x is s)
    out = []
    for o in (loop[k - 1], loop[(k + 1) % len(loop)]):
        if o["t"] != "L" or o.get("f") is None:
            continue
        p, q = o["p"], o["q"]
        L = d2(p, q)
        n = (-(q[1] - p[1]) / L, (q[0] - p[0]) / L)
        dist = lambda x: (x[0] - p[0]) * n[0] + (x[1] - p[1]) * n[1]
        m = at(s, 0.5)
        sg = 1.0 if dist(m) > 0 else -1.0
        dc = sg * dist(s["c"])

        ang = math.atan2(sg * n[1], sg * n[0])
        from .eskd_geom2 import arc_u
        u = arc_u(s, ang)
        far = dc + s["r"] if 0 <= u <= 1 else max(sg * dist(at(s, 0)), sg * dist(at(s, 1)))
        out.append({"from": P.F[o["f"]].get("name"), "depth": exact(far), "centre_off": exact(-dc)})
    return out


def _carrier_meet(s, t, near):
    from .eskd_geom2 import _circle_line
    pts = []
    if s["t"] == "L" and t["t"] == "L":
        p, r = s["p"], (s["q"][0] - s["p"][0], s["q"][1] - s["p"][1])
        q, w = t["p"], (t["q"][0] - t["p"][0], t["q"][1] - t["p"][1])
        den = r[0] * w[1] - r[1] * w[0]
        if abs(den) > 1e-12:
            u = ((q[0] - p[0]) * w[1] - (q[1] - p[1]) * w[0]) / den
            pts.append((p[0] + r[0] * u, p[1] + r[1] * u))
    elif s["t"] != t["t"]:
        ln, ar = (s, t) if s["t"] == "L" else (t, s)
        L = d2(ln["p"], ln["q"])
        d = ((ln["q"][0] - ln["p"][0]) / L, (ln["q"][1] - ln["p"][1]) / L)
        for tt in _circle_line(ar["c"], ar["r"], ln["p"], d):
            pts.append((ln["p"][0] + d[0] * tt, ln["p"][1] + d[1] * tt))
    return min(pts, key=lambda x: d2(x, near)) if pts else None


def _profile_chamfers(loop, P, lab, parent, skip=()):
    out = []
    n = len(loop)
    for k, s in enumerate(loop):
        if s["t"] != "L" or s.get("f") is None or n < 3 or s["f"] in skip:
            continue
        pv, nx = loop[k - 1], loop[(k + 1) % n]
        L = seg_len(s)
        if L > NARROW * 1.5:
            continue
        ts = tangent(s, 0)
        ok = True
        for o, u in ((pv, 1.0), (nx, 0.0)):
            to = tangent(o, u)
            ang = math.degrees(math.acos(max(-1.0, min(1.0, ts[0] * to[0] + ts[1] * to[1]))))
            if not (3.0 < ang < 87.0):
                ok = False
        if not ok:
            continue
        X = _carrier_meet(pv, nx, at(s, 0.5))
        if X is None:
            continue
        la, lb = d2(at(s, 0), X), d2(at(s, 1), X)
        f = P.F[s["f"]]
        el = {"kind": "chamfer", "axis": lab, "edge": lab, "faces": [s["f"]], "surf": "Plane", "profile": True,
              "legs": [exact(la), exact(lb)], "angle": exact(math.degrees(math.atan2(lb, la))), "parent": parent,
              "on": ["line" if pv["t"] == "L" else "arc", "line" if nx["t"] == "L" else "arc"],
              "vertex": [exact(X[0]), exact(X[1])]}
        if f.get("blend"):
            el["tree"] = {k_: v for k_, v in f["blend"].items() if k_ in ("feature", "kind", "r", "size", "size2", "angle")}
        el["key"] = "chamfer-" + _h(["chamfer", "profile", lab, _wall_desc(f)])
        el["sig"] = "chamfer|profile|%s|%s-%s" % (lab, el["on"][0], el["on"][1])
        out.append(el)
    return out


def _profile_notches(loop, P, lab, parent, elements):
    from .eskd_geom2 import seg_bb
    bbs = [seg_bb(s) for s in loop]
    x0, y0 = min(b[0] for b in bbs), min(b[1] for b in bbs)
    x1, y1 = max(b[2] for b in bbs), max(b[3] for b in bbs)
    rect = [Lseg((x0, y0), (x1, y0)), Lseg((x1, y0), (x1, y1)), Lseg((x1, y1), (x0, y1)), Lseg((x0, y1), (x0, y0))]
    N = bool_op([rect, loop], lambda r, p: r and not p)
    comps, _o = components(N)
    corner_faces = set()
    for el in elements:
        if (el["kind"] == "profile_arc" and el.get("convex")) or (el["kind"] == "chamfer" and el.get("profile")):
            corner_faces |= set(el["faces"])
    out = []
    for c in comps:
        walls = sorted(set(s["f"] for s in c["outer"] if s.get("f") is not None))
        if not walls or set(walls) <= corner_faces:
            continue
        sides = set()
        for s in c["outer"]:
            if s.get("f") is None:
                m = at(s, 0.5)
                for nm, v, ref in (("x0", m[0], x0), ("x1", m[0], x1), ("y0", m[1], y0), ("y1", m[1], y1)):
                    if abs(v - ref) < 1e-6:
                        sides.add(nm)
        xs = [x for s in c["outer"] for x in (at(s, 0)[0], at(s, 1)[0], at(s, 0.5)[0])]
        ys = [x for s in c["outer"] for x in (at(s, 0)[1], at(s, 1)[1], at(s, 0.5)[1])]
        bb = [min(xs), min(ys), max(xs), max(ys)]
        adjacent = len(sides) == 2 and not ({"x0", "x1"} <= sides or {"y0", "y1"} <= sides)
        kind = "step" if adjacent else ("slot" if len(sides) == 1 else "notch")
        if kind == "slot" and all(s["t"] == "A" for s in c["outer"] if s.get("f") is not None):
            kind = "groove"
        side = sorted(sides)[0] if len(sides) == 1 else None
        if side in ("y0", "y1"):
            width, depth = bb[2] - bb[0], bb[3] - bb[1]
        elif side in ("x0", "x1"):
            width, depth = bb[3] - bb[1], bb[2] - bb[0]
        else:
            width, depth = bb[2] - bb[0], bb[3] - bb[1]
        el = {"kind": kind, "axis": lab, "profile_element": True, "faces": walls, "walls": walls, "open_sides": sorted(sides),
              "bb": [exact(x) for x in bb], "width": exact(width), "depth": exact(depth),
              "radii": sorted(set(exact(s["r"]) for s in c["outer"] if s["t"] == "A" and s.get("f") is not None)),
              "profile": _loop_rec(c["outer"], P), "parent": parent, "through": True}
        el["key"] = kind + "-" + _h([kind, "profile", lab, sorted(_wall_desc(P.F[i]) for i in walls)])
        el["sig"] = "%s|profile|%s|%s|open=%s" % (kind, lab, _topo([s for s in c["outer"] if s.get("f") is not None]),
                                                 ",".join(sorted(sides)))
        out.append(el)
    return out


def _feats_at(slabs, k):
    if k < 0 or k >= len(slabs):
        return []
    return [{"c": v["c"]} for v in slabs[k].get("voids", [])]


def _inner(h, c):
    from .eskd_geom2 import inner_point
    return inner_point(h, h)


def _stadium(loop):
    ls = [s for s in loop if s["t"] == "L"]
    ar = [s for s in loop if s["t"] == "A"]
    if len(ls) != 2 or len(ar) != 2 or len(loop) != 4:
        return False
    return all(abs(abs(s["sw"]) - math.pi) < 1e-6 for s in ar) and abs(ar[0]["r"] - ar[1]["r"]) < PAR


def _hole_elements(P, lab, frs):
    out = []
    groups = {}
    for j in sorted(P.hole_ok):
        h = json.loads(json.dumps(P.holes[j]))
        faces = sorted(i for i, k in P.hole_of.items() if k == j)

        a_ = tuple(h["a"])
        for sg in h["segs"]:
            ts = []
            for i in faces:
                f = P.F[i]
                if sg["kind"] == "cyl" and f["surf"] == "Cylinder" and abs(2 * f["r"] - sg["d"]) < 1e-3:
                    ts += [dot(q, a_) for jj in P.face_edges(i, False) for q in edge_points(P.E[jj], 48)]
            if ts:
                sg["t0"], sg["t1"] = min(ts), max(ts)
        h["tmin"] = min(x["t0"] for x in h["segs"])
        h["tmax"] = max(x["t1"] for x in h["segs"])
        a = tuple(h["a"])
        dl = _dir_label(a, P.main)
        th = (h.get("thread") or {})
        cyl = [s for s in h["segs"] if s["kind"] == "cyl"]
        el = {"kind": "hole", "faces": faces, "axis": dl, "axis_vec": [exact(x) for x in a], "oblique": dl is None,
              "foot": [exact(x) for x in h["foot"]],
              "through": bool(h.get("open0") and h.get("open1")),
              "d": sorted(set(exact(s["d"]) for s in cyl)),
              "segs": [{k: (exact(v) if isinstance(v, float) else v) for k, v in s.items() if k != "ends"} for s in h["segs"]],
              "length": exact(h["tmax"] - h["tmin"]), "thread": th.get("size"),
              "depth": exact(sum(x["t1"] - x["t0"] for x in cyl if abs(x["d"] - min(y["d"] for y in cyl)) < 1e-6))
              if cyl else None,
              "_csg": h}
        if dl:
            fr = frs[dl]
            el["at"] = [exact(dot(h["foot"], fr[0])), exact(dot(h["foot"], fr[1]))]
        canon = [round(x, 6) for x in a]
        k = next(i for i in range(3) if abs(canon[i]) > 1e-9)
        if canon[k] < 0:
            canon = [-x for x in canon]
        el["key"] = "hole-" + _h(["hole", canon, [exact(x) for x in h["foot"]]])
        kinds = ",".join("%s%s" % (s["kind"], exact(s.get("d", 0)) if s["kind"] == "cyl" else "") for s in h["segs"])
        el["sig"] = "hole|%s|%s|%s|%s" % (dl or "oblique", ",".join(s["kind"] for s in h["segs"]),
                                         "through" if el["through"] else "blind", "thread" if el["thread"] else "plain")
        g = (el["sig"], kinds, el["length"], el["thread"])
        groups.setdefault(g, []).append(el)
        out.append(el)
    for g, els in groups.items():
        for el in els:
            el["same"] = len(els)
    return out


def _sheet(comps, P):
    if len(comps) != 1 or comps[0]["holes"]:
        return None
    lp = comps[0]["outer"]
    arcs = [s for s in lp if s["t"] == "A"]
    lines = [s for s in lp if s["t"] == "L"]
    if not arcs:
        return None
    ths = set()
    bends = []
    used = set()
    for i, s in enumerate(arcs):
        for j, t in enumerate(arcs):
            if j <= i or i in used or j in used:
                continue
            if d2(s["c"], t["c"]) < PAR and abs(abs(s["sw"]) - abs(t["sw"])) < 1e-6 and abs(s["r"] - t["r"]) > PAR:
                ri, ro = sorted((s["r"], t["r"]))
                ths.add(round(ro - ri, 4))
                bends.append({"r_in": exact(ri), "r_out": exact(ro), "angle": exact(math.degrees(abs(s["sw"]))),
                              "c": [exact(s["c"][0]), exact(s["c"][1])],
                              "faces": [P.F[x["f"]].get("name") for x in (s, t) if x.get("f") is not None]})
                used |= {i, j}
    if len(used) != len(arcs) or len(ths) != 1:
        return None
    th = ths.pop()
    flanges = []
    caps = []
    lu = set()
    for i, s in enumerate(lines):
        if i in lu:
            continue
        L = seg_len(s)
        if abs(L - th) < PAR:
            caps.append(i)
            continue
        dx = tangent(s, 0)
        for j, t in enumerate(lines):
            if j == i or j in lu:
                continue
            dt = tangent(t, 0)
            if abs(abs(dx[0] * dt[0] + dx[1] * dt[1]) - 1) > 1e-9:
                continue
            q = at(t, 0)
            dist = abs((q[0] - s["p"][0]) * dx[1] - (q[1] - s["p"][1]) * dx[0])
            if abs(dist - th) < PAR:
                flanges.append({"lengths": sorted([exact(L), exact(seg_len(t))]),
                                "faces": [P.F[x["f"]].get("name") for x in (s, t) if x.get("f") is not None]})
                lu |= {i, j}
                break
    if len(lu) + len(caps) != len(lines) or not flanges:
        return None
    return {"s": exact(th), "flanges": flanges, "bends": bends, "caps": len(caps)}


def model_classifier(model, part):
    P = _Part(part)
    e1, e2, a = [tuple(v) for v in model["frame"]]
    body = [el for el in model["elements"] if el["kind"] in ("prism", "sheet")]
    if not body or not body[0]["_csg"]["P"]:
        return None, None
    Pr = Region(body[0]["_csg"]["P"])
    zmin, zmax = body[0]["_csg"]["z"]
    voids = []
    for el in model["elements"]:
        if el.get("_csg") and el["kind"] in ("pocket", "slot", "step", "relief"):
            voids.append((el["_csg"]["z"][0], el["_csg"]["z"][1], Region(el["_csg"]["segs"])))
    for rl in body[0].get("reliefs", []):
        voids.append((rl["_csg"]["z"][0], rl["_csg"]["z"][1], Region(rl["_csg"]["segs"])))
    holes = [_Hole(el["_csg"]) for el in model["elements"] if el["kind"] == "hole"]
    zones = [_Zone(P, el["faces"][0], el["_zone"]) for el in model["elements"] if el.get("_zone")]

    def inside(p):
        z = dot(p, a)
        if z <= zmin or z >= zmax:
            return False
        q = (dot(p, e1), dot(p, e2))
        if not Pr.contains(q):
            return False
        for z0, z1, R in voids:
            if z0 < z < z1 and R.contains(q):
                return False
        for h in holes:
            if h.contains(p):
                return False
        return True

    def in_zone(p):
        for zn in zones:
            if zn.contains(p):
                return zn
        return None
    return inside, in_zone


def verify(model, part, max_zones=20):
    P = _Part(part)
    res = {"ok": False, "samples": {"checked": 0, "skipped": 0, "failed": 0},
           "membership": {"checked": 0, "skipped": 0, "failed": 0}, "zones": []}
    if model.get("slab_errors"):
        res["zones"] = [{"why": "сечение слоя не замкнуто", "slab": e["slab"], "points": e["open_ends"]}
                        for e in model["slab_errors"]][:max_zones]
    inside, in_zone = model_classifier(model, part)
    if inside is None:
        res["zones"].append({"why": "нет тела модели"})
        return res
    skip_faces = set()
    for el in model["elements"]:
        if el.get("_zone"):
            skip_faces |= set(el["faces"])
    fails = []
    for i, f in enumerate(P.F):
        if i in skip_faces:
            continue
        for s in f["samples"]:
            p, n = s[:3], s[3:]
            po, pi = add(p, mul(n, DELTA)), sub(p, mul(n, DELTA))
            if in_zone(po) or in_zone(pi):
                res["samples"]["skipped"] += 1
                continue
            res["samples"]["checked"] += 1
            bad = []
            if inside(po):
                bad.append("p+δn — материал")
            if not inside(pi):
                bad.append("p−δn — пустота")
            if bad:
                res["samples"]["failed"] += 1
                fails.append({"face": f.get("name"), "p": [round(x, 4) for x in p], "why": "; ".join(bad)})
    m = P.b.get("membership") or {}
    pts = membership_points(m["grid"]) if m.get("grid") else []
    bits = m.get("inside") or ""
    for q, b in zip(pts, bits):
        if in_zone(q):
            res["membership"]["skipped"] += 1
            continue
        res["membership"]["checked"] += 1
        if inside(q) != (b == "1"):
            res["membership"]["failed"] += 1
            fails.append({"p": [round(x, 4) for x in q], "why": "сетка: тело %s, модель %s" % (
                "материал" if b == "1" else "пустота", "материал" if b != "1" else "пустота")})
    res["zones"] += _cluster(fails, max_zones)
    res["ok"] = not fails and not model.get("slab_errors")
    return res


def _cluster(fails, n):
    cells = {}
    for f in fails:
        k = tuple(int(math.floor(x / 2.0)) for x in f["p"])
        cells.setdefault(k, []).append(f)
    groups = []
    seen = set()
    for k in sorted(cells, key=lambda k: -len(cells[k])):
        if k in seen:
            continue
        stack, members = [k], []
        while stack:
            c = stack.pop()
            if c in seen or c not in cells:
                continue
            seen.add(c)
            members += cells[c]
            for d in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
                stack.append((c[0] + d[0], c[1] + d[1], c[2] + d[2]))
        ps = [m["p"] for m in members]
        groups.append({"bb": [min(p[i] for p in ps) for i in range(3)] + [max(p[i] for p in ps) for i in range(3)],
                       "count": len(members), "faces": sorted(set(m["face"] for m in members if m.get("face"))),
                       "why": sorted(set(m["why"] for m in members))})
    groups.sort(key=lambda g: -g["count"])
    return groups[:n]


def analyse(part, axis=None, technology=None):
    m = recognize(part, axis=axis, technology=technology)
    v = m.pop("_verify", None) or verify(m, part)
    if not v["ok"]:
        m["refusals"].append(_ref("R3", "%d точек samples и %d точек сетки не совпали%s" % (
            v["samples"]["failed"], v["membership"]["failed"],
            "; сечение слоя не замкнуто" if m.get("slab_errors") else ""), v["zones"][:1] and v["zones"][0].get("bb"),
            []))
    m["verify"] = v
    return m


def recheck(model, part):
    finish(model, part)
    model["refusals"] = [r for r in model["refusals"] if r["code"] != "R3"]
    v = verify(model, part)
    if not v["ok"]:
        model["refusals"].append(_ref("R3", "%d точек samples и %d точек сетки не совпали" % (
            v["samples"]["failed"], v["membership"]["failed"]), v["zones"][:1] and v["zones"][0].get("bb"), []))
    model["verify"] = v
    return model


def find(model, key):
    return next((el for el in model["elements"] if el.get("key") == key), None)


def summary(model):
    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if not k.startswith("_")}
        if isinstance(x, list):
            return [clean(v) for v in x]
        return x
    return clean(model)


VOID_KINDS = ("pocket", "slot", "step", "groove", "window", "relief")
_CACHE = []
_CACHE_N = 16


def analyse_cached(part, technology=None):
    for p_, t_, m_ in _CACHE:
        if p_ is part and t_ == technology:
            return m_
    m = analyse(part, technology=technology)
    _CACHE.append((part, technology, m))
    del _CACHE[:-_CACHE_N]
    return m


def _own_param(model, el):
    if not el.get("profile_element"):
        return True
    other = set()
    for o in model["elements"]:
        if o is not el and o["kind"] in ("profile_arc", "chamfer", "fillet"):
            other |= set(o.get("faces") or [])
    return any(w not in other for w in (el.get("walls") or []))


def drawing_source(model, free=False):
    if model is None:
        return False, "нет модели элементов: экспорт без B-rep детали"
    if model.get("error"):
        return False, "модель элементов не построена: %s" % model["error"]
    if not (model.get("verify") or {}).get("ok"):
        return False, "модель элементов не воспроизводит тело (verify.ok = False, отказ R3)"
    if model.get("refusals"):
        return False, "отказы модели элементов: %s" % ", ".join(sorted(set(r["code"] for r in model["refusals"])))
    if free:
        return False, ("деталь изображена в свободном состоянии (ГОСТ Р 2.109-2023, п. 6.8): модель элементов описывает "
                       "форму в изделии")
    for el in model["elements"]:
        if el["kind"] in VOID_KINDS and el["kind"] != "window" and not el.get("profile_element") \
                and el.get("depth") is None:
            return False, ("элемент %s %s (уровни %s) без открытого торца и без глубины: разложение тела — разность слоёв, "
                           "а не элементы замысла" % (el["kind"], el.get("key"), "…".join(
                               "%g" % z for z in (el.get("z") or []))))
    for el in model["elements"]:
        if not _own_param(model, el):
            continue
        for k in (("r", "depth") if el["kind"] == "hole" else ("r", "depth", "length", "width", "height")):
            v = el.get(k)
            if isinstance(v, (int, float)) and decimals(v) >= 3:
                return False, "параметр %s %s = %s элемента %s не кругло и идёт на лист" % (el["kind"], k, v, el.get("key"))
    return True, "модель элементов: verify.ok, отказов нет, параметры на листе круглые"


def _main_axis(v, main):
    for j in range(3):
        c = dot(v, main[j])
        if abs(abs(c) - 1.0) < AX:
            return j, (1.0 if c > 0 else -1.0)
    return None


def parameters(model, part):
    P = _Part(part)
    main = P.main
    out = []

    def plane(i):
        f = P.F[i]
        if f["surf"] != "Plane":
            return None
        ax = _main_axis(f["n"], main)
        return None if ax is None else (ax[0], dot(f["o"], main[ax[0]]))

    for el in model["elements"]:
        key, kind = el.get("key"), el["kind"]
        floor = set((el.get("floor") or {}).get("faces") or [])
        ends = set((el.get("ends") or {}).get("faces") or [])
        faces = list(dict.fromkeys(list(el.get("faces") or []) + list(el.get("walls") or []) + sorted(floor) + sorted(ends)))
        if kind == "chamfer":
            out.append({"key": key, "kind": kind, "param": "фаска", "axis": "chamfer", "face": None,
                        "v": {"feature": (el.get("tree") or {}).get("feature"), "legs": el.get("legs"),
                              "on": el.get("on"), "profile": bool(el.get("profile")),
                              "faces": [P.F[i].get("name") for i in el.get("faces") or []]}})
            continue
        if kind == "fillet":
            out.append({"key": key, "kind": kind, "param": "R", "axis": "fillet", "v": el.get("r"), "face": None})
            continue
        if kind == "hole":
            a = _main_axis(el.get("axis_vec") or [0, 0, 0], main)
            if a is not None:
                for j in range(3):
                    if j != a[0]:
                        out.append({"key": key, "kind": kind, "param": "ось", "axis": j,
                                    "v": dot(el["foot"], main[j]), "face": None})
            for i in faces:
                pl = plane(i)
                if pl is not None:
                    out.append({"key": key, "kind": kind, "param": "дно / ступень", "axis": pl[0], "v": pl[1],
                                "face": P.F[i].get("name")})
            continue
        for i in faces:
            f = P.F[i]
            pl = plane(i)
            if pl is not None:
                out.append({"key": key, "kind": kind, "axis": pl[0], "v": pl[1], "face": f.get("name"),
                            "param": "дно" if i in floor else "торец" if i in ends else "стенка"})
            elif f["surf"] == "Cylinder" and f.get("axis") and f.get("c") is not None:
                a = _main_axis(f["axis"], main)
                if a is None:
                    continue
                cc = [dot(f["c"], main[j]) for j in range(3)]
                for j in range(3):
                    if j != a[0]:
                        out.append({"key": key, "kind": kind, "param": "центр R%s" % exact(f["r"]), "axis": j,
                                    "v": cc[j], "face": f.get("name"), "r": f["r"]})
                if a[0] == 2:
                    out.append({"key": key, "kind": kind, "param": "R", "axis": "r", "v": (cc[0], cc[1], f["r"]),
                                "face": f.get("name")})
                if kind == "profile_arc":
                    for ap in el.get("apex") or []:
                        fi = next((j_ for j_, g in enumerate(P.F) if g.get("name") == ap.get("from")), None)
                        pl_ = plane(fi) if fi is not None else None
                        if pl_ is None or pl_[0] == a[0]:
                            continue
                        j, w = pl_
                        c_j = cc[j]
                        vv = min((c_j - f["r"], c_j + f["r"]), key=lambda x: abs(abs(x - w) - ap["depth"]))
                        out.append({"key": key, "kind": kind, "param": "вершина дуги R%s от %s" % (exact(f["r"]), ap["from"]),
                                    "axis": "apex", "face": ap["from"],
                                    "v": {"axis": j, "v": vv, "from": ap["from"], "w": w, "depth": ap["depth"],
                                          "centre_off": ap["centre_off"], "R": f["r"], "c": c_j}})
    return out


def tangent_centres(part):
    P = _Part(part)
    main = P.main
    t = main[2]
    nb = {}
    for e in P.E:
        fs = e.get("faces") or []
        if e.get("conv") == "smooth" and len(fs) == 2 and fs[0] != fs[1]:
            nb.setdefault(fs[0], set()).add(fs[1]); nb.setdefault(fs[1], set()).add(fs[0])
    along = lambda v: abs(abs(dot(v, t)) - 1.0) < AX
    out = {}
    for i, f in enumerate(P.F):
        if f["surf"] != "Cylinder" or not f.get("axis") or not along(f["axis"]):
            continue
        ur = f.get("urange") or [0.0, 0.0]
        if ur[1] - ur[0] >= 2 * math.pi - 1e-6:
            continue
        c = (dot(f["c"], main[0]), dot(f["c"], main[1]))
        tg, dirs = [], []
        for j in nb.get(i, ()):
            g = P.F[j]
            if g["surf"] == "Plane" and abs(dot(g["n"], t)) < AX:
                tg.append(g.get("name")); dirs.append((dot(g["n"], main[0]), dot(g["n"], main[1])))
            elif g["surf"] == "Cylinder" and g.get("axis") and along(g["axis"]):
                cg = (dot(g["c"], main[0]), dot(g["c"], main[1]))
                L = math.hypot(cg[0] - c[0], cg[1] - c[1])
                if L > 1e-3:
                    tg.append(g.get("name")); dirs.append(((cg[0] - c[0]) / L, (cg[1] - c[1]) / L))

        if any(abs(a[0] * b[1] - a[1] * b[0]) > 1e-6 for n_, a in enumerate(dirs) for b in dirs[n_ + 1:]):
            out.setdefault((round(c[0], 3), round(c[1], 3)), []).append("%s R%s (касание %s)" % (
                f.get("name"), _fmtn(f["r"]), ", ".join(sorted(tg))))
    return out


def _fmtn(x):
    return ("%.4f" % exact(x)).rstrip("0").rstrip(".").replace(".", ",")


def corner_walls(model, part):
    P = _Part(part)
    main = P.main
    out = {}
    for el in model["elements"]:
        rs = set(exact(r) for r in (el.get("corner_r") or []) + (el.get("radii") or []))
        if not rs:
            continue
        walls = []
        for i in list(el.get("walls") or []) + list(el.get("faces") or []):
            f = P.F[i]
            if f["surf"] == "Plane":
                ax = _main_axis(f["n"], main)
                if ax is not None and ax[0] in (0, 1):
                    walls.append((ax[0], dot(f["o"], main[ax[0]]), f.get("name")))
        for i in el.get("faces") or []:
            f = P.F[i]
            if f["surf"] != "Cylinder" or exact(f.get("r") or 0) not in rs or not f.get("axis"):
                continue
            a = _main_axis(f["axis"], main)
            if a is None or a[0] != 2:
                continue
            c = (dot(f["c"], main[0]), dot(f["c"], main[1]))
            k = (round(c[0], 3), round(c[1], 3), round(f["r"], 3))
            for ax, w, nm in walls:
                if abs(abs(w - c[ax]) - f["r"]) < 1e-3:
                    out.setdefault(k, {})[ax] = (w, nm)
    return out
