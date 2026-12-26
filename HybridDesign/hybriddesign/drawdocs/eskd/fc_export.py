# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The model side of a drawing: what the generator needs to know about a part, read from its solid."""
import math, time, re, traceback
import FreeCAD as App, Part
from .. import threads, view
from ..solid import skin
V = App.Vector


def derived(main):
    r, u, t = main
    tl = -r
    tr_ = V(r)
    return {"main": main,
            "below": (V(r), -t, V(u)),
            "left": (u.cross(tl), V(u), tl),
            "right": (u.cross(tr_), V(u), tr_),
            "above": (V(r), V(t), -u)}


def to_view(shape, rut):
    r, u, t = rut
    m = App.Matrix(r.x, r.y, r.z, 0, u.x, u.y, u.z, 0, t.x, t.y, t.z, 0, 0, 0, 0, 1)
    s = shape.copy()
    s.transformShape(m, True)
    return s


def tight_bb(s):
    if all(isinstance(f.Surface, Part.Plane) for f in s.Faces) and all(isinstance(e.Curve, Part.Line) for e in s.Edges):
        return s.BoundBox
    try:
        return s.optimalBoundingBox(True, False)
    except Exception:
        return s.BoundBox


def _chords(line, defl):
    if line[0] == "L":
        points = [line[1:3], line[3:5]]
    elif line[0] == "P":
        points = line[1]
    else:
        cx, cy, r, start, sweep = line[1:]
        step = math.degrees(2 * math.acos(max(1 - defl / r, 0.9)))
        lo, hi = sorted((start, start + sweep))
        ends = [lo] + [90.0 * k for k in range(math.floor(lo / 90) + 1, math.ceil(hi / 90)) if lo + 1e-6 < 90.0 * k < hi - 1e-6] + [hi]
        at = [a + (b - a) * k / n for a, b in zip(ends, ends[1:]) for n in [max(int(math.ceil((b - a) / step)), 1)] for k in range(n)] + [hi]
        points = [(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in (at if sweep > 0 else at[::-1])]
    return [[round(x, 3), round(y, 3)] for x, y in points]


def project(shape, rut, defl=0.02, hidden=True):
    d = {k: [] for k in (("vh", "vs", "vo", "hh", "ho") if hidden else ("vh", "vs", "vo"))}
    for row in view.solid(shape).view(rut, hidden=hidden, smooth=True):
        key = ("v" if row["seen"] else "h") + {"edge": "h", "smooth": "s", "outline": "o"}[row["kind"]]
        if key in d:
            d[key].append(_chords(row["line"], defl))
    bb = to_view(shape, rut).BoundBox
    d["bb"] = [bb.XMin, bb.YMin, bb.XMax, bb.YMax]
    return d


def _round_all_over(items):
    out, left, few = [], [], []
    for ax, c, f, su, sweep in items:
        if sweep >= math.pi * 1.5:
            out.append((ax, c, [f], su))
        else:
            left.append((ax, c, f, su, sweep))
    while left:
        ax, c, f, su, sweep = left[0]
        along = [v.Point.dot(ax) for v in f.Vertexes]

        def same(o):
            ax2, c2, f2, su2, _s = o
            if type(su2) is not type(su) or abs(abs(ax2.dot(ax)) - 1) > 1e-7 or ((c2 - c) - ax * (c2 - c).dot(ax)).Length > 1e-4:
                return False
            if isinstance(su, Part.Cylinder):
                if abs(su2.Radius - su.Radius) > 1e-5:
                    return False
            elif (c2 - c).Length > 1e-4:
                return False
            ts = [v.Point.dot(ax) for v in f2.Vertexes]
            return min(ts) < max(along) - 1e-4 and max(ts) > min(along) + 1e-4
        own = [o for o in left if o is left[0] or same(o)]
        left = [o for o in left if not any(o is x for x in own)]
        (out if sum(o[4] for o in own) >= math.pi * 1.5 else few).append((ax, c, [o[2] for o in own], su))
    walls = [(ax, _rims(faces, ax)) for ax, _c, faces, su in out if isinstance(su, Part.Cylinder)] if few else []
    for ax, c, faces, su in few:
        if isinstance(su, Part.Cone):
            rims = _rims(faces, ax)
            if len({r for _p, r in rims}) > 1 and any(abs(abs(a.dot(ax)) - 1) < 1e-7 and any(
                    abs(r - s) < 1e-4 and (p - q).Length < 1e-4 for p, r in rims for q, s in own) for a, own in walls):
                out.append((ax, c, faces, su))
    return out


def _rims(faces, axis):
    out = {}
    for f in faces:
        for e in f.Edges:
            cu = e.Curve
            if isinstance(cu, Part.Circle) and abs(abs(cu.Axis.dot(axis)) - 1) < 1e-7:
                out[tuple(round(v, 4) for v in (*cu.Center, cu.Radius))] = (V(cu.Center), cu.Radius)
    return list(out.values())


def hole_stacks(shape):
    items = []
    for f in shape.Faces:
        su = f.Surface
        if not isinstance(su, (Part.Cylinder, Part.Cone)):
            continue
        u0, u1, v0, v1 = f.ParameterRange
        p = f.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
        n = f.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        ax = V(su.Axis); ax.normalize()
        c = V(su.Center) if isinstance(su, Part.Cylinder) else V(su.Apex)
        radial = (p - c) - ax * ((p - c).dot(ax))
        if radial.Length < 1e-9 or n.dot(radial) >= 0:
            continue
        items.append((ax, c, f, su, u1 - u0))
    stacks = []
    for ax, c, faces, su in _round_all_over(items):
        a = V(ax)
        if a.dot(V(1e-6, 1e-3, 1)) < 0:
            a = -a
        foot = c - a * c.dot(a)
        es = [v.Point.dot(a) for f in faces for v in f.Vertexes]
        circ = sorted({(round(e.Curve.Center.dot(a), 4), round(2 * e.Curve.Radius, 4)) for f in faces for e in f.Edges
                       if isinstance(e.Curve, Part.Circle)})
        if circ:
            es += [x[0] for x in circ]
        if not es:
            bb = faces[0].BoundBox
            es = [V(x, y, z).dot(a) for x in (bb.XMin, bb.XMax) for y in (bb.YMin, bb.YMax) for z in (bb.ZMin, bb.ZMax)]
        if isinstance(su, Part.Cylinder):
            seg = {"kind": "cyl", "d": round(2 * su.Radius, 4)}
        else:
            seg = {"kind": "cone", "ang": round(2 * math.degrees(su.SemiAngle), 2),
                   "ends": [list(x) for x in (circ if len(circ) < 3 else (circ[0], circ[-1]))]}
        seg["t0"] = round(min(es), 4)
        seg["t1"] = round(max(es), 4)
        hit = None
        for s in stacks:
            if abs(abs(s["a"].dot(a)) - 1) < 1e-7 and (s["foot"] - foot).Length < 0.01:
                hit = s
                break
        if hit is None:
            stacks.append({"a": a, "foot": foot, "segs": [seg]})
        else:
            hit["segs"].append(seg)
    for f in shape.Faces if stacks else ():
        su = f.Surface
        for s in stacks if isinstance(su, Part.Toroid) else ():
            a, c = s["a"], V(su.Center)
            way = V(su.Axis).normalize().dot(a)
            if abs(abs(way) - 1) > 1e-7 or (c - a * c.dot(a) - s["foot"]).Length > 0.01:
                continue
            rows = [(c.dot(a) + way * su.MinorRadius * math.sin(v), su.MajorRadius + su.MinorRadius * math.cos(v)) for v in f.ParameterRange[2:]]
            for (t, r), (to, other) in (rows, rows[::-1]):
                for x in s["segs"] if (su.MajorRadius - r) * (other - r) > 1e-6 else ():
                    end = "t1" if to > t else "t0"
                    if x["kind"] == "cyl" and abs(x["d"] / 2 - r) < 1e-3 and abs(x[end] - t) < 1e-3:
                        x[end] = round(to, 4)
    own = skin(shape) if stacks else None

    def outside(s, t, r=0.0):
        order = sorted(range(3), key=lambda k: abs(s["a"][k]))
        e1 = s["a"].cross(V(*(1.0 if k == order[0] else 0.0 for k in range(3)))).normalize()
        e2 = s["a"].cross(e1)
        beside = [e1 * (c * r) + e2 * (d * r) for c, d in ((0.8, 0.6), (-0.6, 0.8), (-0.8, -0.6), (0.6, -0.8))] if r else []
        return not any(own.inside(s["foot"] + s["a"] * t + w, order) for w in [V(), *beside])

    def ends(s, segs, t, step):
        r = max((x["d"] / 2 if x["kind"] == "cyl" else next(d for at, d in x["ends"] if abs(at - t) < 1e-3) / 2
                 for x in segs if abs(x["t0" if step < 0 else "t1"] - t) < 1e-3 and (x["kind"] == "cyl" or any(abs(at - t) < 1e-3 for at, _d in x["ends"]))), default=0.0)
        return outside(s, t + step, 0.7 * r)

    apart = []
    for s in stacks:
        run, end = [], None
        for x in sorted(s["segs"], key=lambda x: (x["t0"], x["t1"])):
            if run and x["t0"] > end + 0.01 and not outside(s, (end + x["t0"]) / 2):
                apart.append(dict(s, segs=run))
                run = []
            end = x["t1"] if not run else max(end, x["t1"])
            run.append(x)
        apart.append(dict(s, segs=run))
    out = []
    for s in apart:
        segs = s["segs"]
        tmin = min(x["t0"] for x in segs)
        tmax = max(x["t1"] for x in segs)
        out.append({"a": [round(x, 7) for x in s["a"]], "foot": [round(x, 4) for x in s["foot"]], "segs": segs,
                    "tmin": round(tmin, 4), "tmax": round(tmax, 4),
                    "open0": ends(s, segs, tmin, -0.02), "open1": ends(s, segs, tmax, 0.02)})
    return out


def planar_levels(shape):
    lv = []
    for f in shape.Faces:
        if isinstance(f.Surface, Part.Plane):
            n = f.normalAt(0, 0)
            c = f.CenterOfMass
            lv.append({"n": [round(x, 6) for x in n], "c": [round(x, 4) for x in c], "area": round(f.Area, 3)})
    return lv


TAP_DRILL = {1.6: "M2", 2.05: "M2.5", 2.5: "M3", 3.3: "M4", 4.2: "M5", 5.0: "M6", 6.8: "M8", 8.5: "M10", 10.2: "M12"}


def _q(x):
    try:
        return float(x.Value)
    except AttributeError:
        return float(x)


def _stack_core(st):
    cyl = [s for s in st["segs"] if s["kind"] == "cyl"]
    if not cyl:
        return None, 0.0
    d = min(s["d"] for s in cyl)
    return d, round(sum(s["t1"] - s["t0"] for s in cyl if abs(s["d"] - d) < 1e-3), 4)


def hole_features(body, unread=None):
    out = []
    for o in getattr(body, "Group", []):
        if o.TypeId != "PartDesign::Hole" or getattr(o, "Suppressed", False):
            continue
        try:
            out.append(_hole_feature(o))
        except Exception:
            App.Console.PrintLog("[HD] drawing: %s was not read\n%s\n" % (o.Label, traceback.format_exc()))
            if unread is not None and getattr(o, "Threaded", False):
                unread.append(o.Label)
    return out


def _hole_feature(o):
    d = _q(o.Diameter)
    lines = {}
    place = o.Placement
    for f in o.AddSubShape.Faces:
        su = f.Surface
        if isinstance(su, Part.Cylinder) and abs(2 * su.Radius - d) < 1e-4:
            a, c = place.Rotation.multVec(V(su.Axis)).normalize(), place.multVec(V(su.Center))
            foot = c - a * c.dot(a)
            row = lines.setdefault(tuple(round(v, 4) + 0.0 for v in (*a, *foot)), [list(a), list(c), math.inf])
            row[2] = min([row[2]] + ([place.multVec(v.Point).dot(a) for v in f.Vertexes] or [c.dot(a)]))
    axes = list(lines.values())
    return {"name": o.Name, "label": o.Label, "d": d, "axes": axes, "threaded": bool(getattr(o, "Threaded", False)),
            "type": str(o.ThreadType), "nominal": _q(o.ThreadDiameter), "tapered": bool(getattr(o, "Tapered", False)),
            "left": str(getattr(o, "ThreadDirection", "Right")) == "Left",
            "size": str(o.ThreadSize), "class": str(o.ThreadClass), "depth": _q(o.ThreadDepth),
            "thread_depth_type": str(o.ThreadDepthType), "depth_type": str(o.DepthType),
            "cosmetic": bool(getattr(o, "CosmeticThread", False)), "model_thread": bool(getattr(o, "ModelThread", False)),
            "drill_point": str(o.DrillPoint), "drill_angle": _q(o.DrillPointAngle)}


def add_threads(stacks, features):
    for st in stacks:
        d, core = _stack_core(st)
        if d is None:
            continue
        a = V(*st["a"]); foot = V(*st["foot"])
        through = bool(st["open0"] and st["open1"])
        hits = []
        for o in features:
            if abs(o["d"] - d) > 2e-3:
                continue
            for ax, c, t_start in o["axes"]:
                ax = V(*ax)
                if abs(abs(ax.dot(a)) - 1) < 1e-6:
                    w = V(*c) - foot
                    if (w - a * w.dot(a)).Length < 0.01:
                        hits.append((o, (ax, t_start)))
                        break
        th = None
        cands = []
        for hit, hit_ax in hits:
            if not hit["threaded"]:
                continue
            named = hit.get("named") or threads.called(hit.get("type"), hit["size"], hit["class"], hit.get("tapered"), hit.get("left"))
            size, tdt = named["size"], hit["thread_depth_type"]
            span = None
            if tdt == "Hole Depth":
                length = core
                length_model = None
            else:
                length_model = round(hit["depth"], 4)
                ax, t_start = hit_ax
                sg = 1 if ax.dot(a) > 0 else -1
                lo, hi = sorted((sg * t_start, sg * (t_start + length_model)))
                length = 0.0
                for x in st["segs"]:
                    if x["kind"] == "cyl" and abs(x["d"] - d) < 1e-3:
                        length += max(0.0, min(hi, x["t1"]) - max(lo, x["t0"]))
                length = round(length, 4)
                span = [round(lo, 4), round(hi, 4)]
            t = {**named, "nominal": hit.get("nominal") or float(size[1:]), "length": length, "drill_depth": core, "through": through,
                 "feature": hit["name"], "label": hit["label"], "turns": hit.get("turns"),
                 "cosmetic": hit["cosmetic"], "model_thread": hit["model_thread"],
                 "depth_type": hit["depth_type"], "thread_depth_type": tdt, "drill_point": hit["drill_point"],
                 "drill_angle": hit["drill_angle"], "inferred": False}
            if span is not None:
                t["span"] = span
            notes = []
            if length_model is not None:
                t["length_model"] = length_model
                if abs(length_model - length) > 1e-3 and length < core - 1e-3:
                    notes.append("thread %.3f from the start of the drill, %.3f of it in the material" % (length_model, length))
            rule = [k for k, v in TAP_DRILL.items() if v == size]
            if rule and abs(rule[0] - d) > 2e-3:
                notes.append("drill %.3f differs from the tap-drill table (%s -> %s)" % (d, size, rule[0]))
            if t["model_thread"]:
                notes.append("modelled thread (rule 2.2)")
            if notes:
                t["note"] = "; ".join(notes)
            cands.append(t)
        if cands:
            th = max(cands, key=lambda t: t["length"])
            if len(hits) > 1:
                th["features"] = [o["name"] for o, _ in hits]
                sizes = sorted(set(t["size"] for t in cands))
                th["note"] = ((th.get("note") + "; ") if th.get("note") else "") +                     "%d Hole features on this axis (%s)%s; the longest thread in the material is given" % (
                        len(hits), ", ".join(th["features"]), "" if len(sizes) == 1 else ", sizes differ: " + "/".join(sizes))
            else:
                th["features"] = [th["feature"]]
        else:
            size = None
            for k, v in TAP_DRILL.items():
                if abs(k - d) < 2e-3:
                    size = v
            if size:
                hit = hits[0][0] if hits else None
                th = {**threads.called(None, size), "nominal": float(size[1:]), "length": None,
                      "drill_depth": core, "through": through, "feature": hit["name"] if hit is not None else None,
                      "features": [o["name"] for o, _ in hits], "label": hit["label"] if hit is not None else None, "inferred": True}
        if th:
            st["thread"] = th

    known = {}
    for st in stacks:
        if st.get("thread") and not st["thread"]["inferred"]:
            for way in (1, -1):
                known.setdefault(_profile(st, way), (st, way))
    for st in stacks:
        th = st.get("thread")
        if th is not None and th["inferred"] and _profile(st, 1) in known:
            src, way = known[_profile(st, 1)]
            st["thread"] = dict(src["thread"])
            if "span" in src["thread"]:
                lo, hi = src["thread"]["span"]
                st["thread"]["span"] = ([round(st["tmin"] + (lo - src["tmin"]), 4), round(st["tmin"] + (hi - src["tmin"]), 4)]
                                        if way > 0 else
                                        [round(st["tmin"] + (src["tmax"] - hi), 4), round(st["tmin"] + (src["tmax"] - lo), 4)])
    return stacks


def _profile(st, way):
    t0, sg = (st["tmin"], 1) if way > 0 else (st["tmax"], -1)
    rows = [(x["kind"], x.get("d") or x.get("ang"), *sorted((round(sg * (x["t0"] - t0), 2) + 0.0, round(sg * (x["t1"] - t0), 2) + 0.0)))
            for x in st["segs"]]
    ends = (st["open0"], st["open1"]) if way > 0 else (st["open1"], st["open0"])
    return tuple(sorted(rows)) + ends


NONANALYTIC = ("BSplineSurface", "BezierSurface", "OffsetSurface", "SurfaceOfExtrusion", "SurfaceOfRevolution",
               "PlateSurface", "RectangularTrimmedSurface")


def _xy(p):
    return [round(p.x, 6), round(p.y, 6)]


def _ang(c, p):
    return math.degrees(math.atan2(p[1] - c[1], p[0] - c[0]))


def _seg_of_edge(e):
    c = e.Curve
    a, b = e.FirstParameter, e.LastParameter
    p0, pm, p1 = e.valueAt(a), e.valueAt((a + b) / 2), e.valueAt(b)
    if isinstance(c, (Part.Line, Part.LineSegment)):
        return {"type": "line", "p": [_xy(p0), _xy(p1)]}
    if isinstance(c, Part.Circle) and abs(abs(c.Axis.z) - 1) < 1e-7:
        cc = _xy(c.Center)
        if (p0 - p1).Length < 1e-7:
            return {"type": "circle", "c": cc, "r": c.Radius}
        s0, s1 = _xy(p0), _xy(p1)
        a0, a1 = _ang(cc, s0), _ang(cc, s1)
        cr = (pm.x - p0.x) * (p1.y - pm.y) - (pm.y - p0.y) * (p1.x - pm.x)
        sweep = (a1 - a0) % 360 if cr > 0 else -((a0 - a1) % 360)
        return {"type": "arc", "p": [s0, s1], "c": cc, "r": c.Radius, "a0": a0, "a1": a1, "sweep": sweep}
    pts = [_xy(q) for q in e.discretize(Deflection=0.005)]
    if len(pts) < 9:
        pts = [_xy(q) for q in e.discretize(Number=9)]
    return {"type": "curve", "curve": type(c).__name__, "p": [_xy(p0), _xy(p1)], "pts": pts}


def _rev(s):
    s = dict(s)
    if s["type"] == "circle":
        return s
    s["p"] = [s["p"][1], s["p"][0]]
    if s["type"] == "arc":
        s["a0"], s["a1"] = s["a1"], s["a0"]
        s["sweep"] = -s["sweep"]
    if s["type"] == "curve":
        s["pts"] = s["pts"][::-1]
    return s


def _d2(p, q):
    return math.hypot(p[0] - q[0], p[1] - q[1])


def chain_loops(polys, tol=1e-3):
    left = [list(p) for p in polys if len(p) > 1]
    loops = []
    while left:
        cur = left.pop(0)
        grown = True
        while grown and (len(cur) < 3 or _d2(cur[0], cur[-1]) > tol):
            grown = False
            for i, q in enumerate(left):
                if _d2(cur[-1], q[0]) <= tol: cur = cur + q[1:]
                elif _d2(cur[-1], q[-1]) <= tol: cur = cur + q[::-1][1:]
                elif _d2(cur[0], q[-1]) <= tol: cur = q[:-1] + cur
                elif _d2(cur[0], q[0]) <= tol: cur = q[::-1][:-1] + cur
                else: continue
                left.pop(i); grown = True
                break
        loops.append(cur)
    return loops


def seg_points(s, step_deg=3.0):
    if s["type"] == "line":
        return [s["p"][0], s["p"][1]]
    if s["type"] == "curve":
        return s["pts"]
    if s["type"] == "circle":
        a0, sw = 0.0, 360.0
    else:
        a0, sw = s["a0"], s["sweep"]
    n = max(2, int(abs(sw) / step_deg) + 1)
    c, r = s["c"], s["r"]
    return [[c[0] + r * math.cos(math.radians(a0 + sw * i / n)), c[1] + r * math.sin(math.radians(a0 + sw * i / n))] for i in range(n + 1)]


def loop_points(segs):
    pts = []
    for s in segs:
        q = seg_points(s)
        pts += q if not pts else q[1:]
    return pts


def poly_area(pts):
    return 0.5 * sum(pts[i - 1][0] * pts[i][1] - pts[i][0] * pts[i - 1][1] for i in range(len(pts)))


def inside_poly(p, pts):
    x, y = p
    c = False
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xi > x:
                c = not c
    return c


def _chain(segs):
    if not segs:
        return []
    rest = segs[1:]
    out = [segs[0]]
    while rest:
        end = out[-1]["p"][1]
        k = None
        for i, s in enumerate(rest):
            if _d2(s["p"][0], end) < 1e-4:
                k = (i, False); break
            if _d2(s["p"][1], end) < 1e-4:
                k = (i, True); break
        if k is None:
            i = min(range(len(rest)), key=lambda j: min(_d2(rest[j]["p"][0], end), _d2(rest[j]["p"][1], end)))
            k = (i, _d2(rest[i]["p"][1], end) < _d2(rest[i]["p"][0], end))
        s = rest.pop(k[0])
        out.append(_rev(s) if k[1] else s)
    return out


def _collinear(a, b):
    (x0, y0), (x1, y1) = a["p"]
    L = math.hypot(x1 - x0, y1 - y0)
    if L < 1e-9:
        return False
    for q in b["p"]:
        if abs((x1 - x0) * (q[1] - y0) - (y1 - y0) * (q[0] - x0)) / L > 1e-5:
            return False
    (u0, v0), (u1, v1) = b["p"]
    return (x1 - x0) * (u1 - u0) + (y1 - y0) * (v1 - v0) > 0


def _cocircular(a, b):
    return (_d2(a["c"], b["c"]) < 1e-5 and abs(a["r"] - b["r"]) < 1e-5 and (a["sweep"] > 0) == (b["sweep"] > 0))


def _join(a, b):
    if a["type"] == "line" and b["type"] == "line" and _collinear(a, b):
        return {"type": "line", "p": [a["p"][0], b["p"][1]], "v": a.get("v", True) and b.get("v", True)}
    if a["type"] == "arc" and b["type"] == "arc" and _cocircular(a, b):
        sw = a["sweep"] + b["sweep"]
        if abs(abs(sw) - 360) < 1e-6:
            return {"type": "circle", "c": a["c"], "r": a["r"], "v": True}
        return {"type": "arc", "p": [a["p"][0], b["p"][1]], "c": a["c"], "r": a["r"], "a0": a["a0"], "a1": b["a1"],
                "sweep": sw, "v": a.get("v", True) and b.get("v", True)}
    return None


def _normalize(segs):
    segs = [s for s in segs]
    changed = True
    while changed and len(segs) > 1:
        changed = False
        for i in range(len(segs)):
            j = (i + 1) % len(segs)
            if i == j:
                break
            m = _join(segs[i], segs[j])
            if m is not None:
                if j == 0:
                    segs = [m] + segs[1:-1]
                else:
                    segs = segs[:i] + [m] + segs[j + 1:]
                changed = True
                break
    return segs


def _bb_of(segs):
    pts = [q for sg in segs for q in seg_points(sg)]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def _bridge_pair(a, b):
    if a["type"] == "line" and b["type"] == "line" and _collinear(a, b):
        return {"type": "line", "p": [a["p"][0], b["p"][1]], "v": True, "bridged": True}
    if a["type"] == "arc" and b["type"] == "arc" and _cocircular(a, b):
        gap = (b["a0"] - a["a1"]) % 360 if a["sweep"] > 0 else -((a["a1"] - b["a0"]) % 360)
        sw = a["sweep"] + gap + b["sweep"]
        return {"type": "arc", "p": [a["p"][0], b["p"][1]], "c": a["c"], "r": a["r"], "a0": a["a0"], "a1": b["a1"],
                "sweep": sw, "v": True, "bridged": True}
    return None


def _bridge(segs, maxwin=12):
    segs = list(segs)
    while True:
        n = len(segs)
        bad = [i for i, sg in enumerate(segs) if not sg.get("v", True)]
        if not bad or n < 3:
            break
        done = False
        for i in bad:
            best = None
            for w in range(1, maxwin + 1):
                for st in range(i - w + 1, i + 1):
                    ia, ib = (st - 1) % n, (st + w) % n
                    if ia == ib or w + 2 > n:
                        continue
                    A, B = segs[ia], segs[ib]
                    if not (A.get("v", True) and B.get("v", True)):
                        continue
                    win = [segs[(st + k) % n] for k in range(w)]
                    arts = [x for x in win if not x.get("v", True)]
                    bx = _bb_of(arts)
                    ok = all(bx[0] - 1e-6 <= q[0] <= bx[2] + 1e-6 and bx[1] - 1e-6 <= q[1] <= bx[3] + 1e-6
                             for x in win if x.get("v", True) for q in seg_points(x))
                    if not ok:
                        continue
                    m = _bridge_pair(A, B)
                    if m is not None:
                        best = (ia, ib, m, st, w)
                        break
                if best:
                    break
            if best:
                ia, ib, m, st, w = best
                keep = [k for k in range(n) if k != ia and k != ib and not any((st + q) % n == k for q in range(w))]

                order = [(ib + 1 + k) % n for k in range(n)]
                segs = [m] + [segs[k] for k in order if k in keep]
                done = True
                break
        if not done:
            break
    approx = any(not sg.get("v", True) for sg in segs)
    for sg in segs:
        if not sg.get("v", True):
            sg["approx"] = True
    return segs, approx


class _Faces:
    def __init__(self, shape):
        self.faces = shape.Faces
        self.bbs = []
        for f in self.faces:
            b = f.BoundBox
            self.bbs.append((b.XMin - 1e-4, b.YMin - 1e-4, b.ZMin - 1e-4, b.XMax + 1e-4, b.YMax + 1e-4, b.ZMax + 1e-4))

    def near(self, p, tol=1e-6):
        out = []
        for i, (f, b) in enumerate(zip(self.faces, self.bbs)):
            if b[0] <= p.x <= b[3] and b[1] <= p.y <= b[4] and b[2] <= p.z <= b[5]:
                try:
                    if f.distToShape(Part.Vertex(p))[0] < tol:
                        out.append(i)
                except Exception:
                    pass
        return out

    def vertical(self, i, p, dz):
        f = self.faces[i]
        su = f.Surface
        if isinstance(su, Part.Plane):
            return abs(V(su.Axis).z) < 1e-7
        if isinstance(su, Part.Cylinder):
            return abs(abs(V(su.Axis).z) - 1) < 1e-7
        if isinstance(su, (Part.Cone, Part.Sphere, Part.Toroid)):
            return False
        try:
            return all(f.distToShape(Part.Vertex(p + V(0, 0, s)))[0] < 1e-5 for s in (dz, -dz))
        except Exception:
            return False


def _slice_loops(s, F, z, dz, hole_axes):
    loops = []
    for w in s.slice(V(0, 0, 1), z):
        segs = []
        for e in w.Edges:
            sg = _seg_of_edge(e)
            a, b = e.FirstParameter, e.LastParameter
            m = e.valueAt((a + b) / 2)
            ids = F.near(m)
            sg["v"] = bool(ids) and any(F.vertical(i, m, dz) for i in ids)
            segs.append(sg)
        if len(segs) == 1 and segs[0]["type"] == "circle":
            pass
        else:
            segs = _chain(segs)
        hole = None
        if len(segs) == 1 and segs[0]["type"] == "circle":
            c = segs[0]["c"]
            for k, (x, y, rs) in enumerate(hole_axes):
                if math.hypot(c[0] - x, c[1] - y) < 0.01:
                    hole = k
                    break
        loops.append({"segs": segs, "hole": hole})
    return loops


def _finish_loops(loops):
    for L in loops:
        if L["hole"] is None:
            segs, approx = _bridge(L["segs"])
            L["segs"] = _normalize(segs)
            L["approx"] = approx
        else:
            L["approx"] = False
        pts = loop_points(L["segs"])
        A = poly_area(pts)
        if A < 0:
            L["segs"] = [_rev(x) for x in L["segs"][::-1]]
            if len(L["segs"]) == 1 and L["segs"][0]["type"] == "circle":
                pass
            pts = pts[::-1]; A = -A
        L["area"] = round(A, 4)
        L["pts"] = pts
        xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
        L["bb"] = [round(min(xs), 4), round(min(ys), 4), round(max(xs), 4), round(max(ys), 4)]
    for L in loops:
        s0 = L["segs"][0]
        sp = seg_points(s0)
        a, b = sp[0], sp[1]
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        dx, dy = b[0] - a[0], b[1] - a[1]
        ln = math.hypot(dx, dy) or 1
        L["inpt"] = [mx - dy / ln * 0.01, my + dx / ln * 0.01]
        L["edgept"] = [mx, my]
        depth = sum(1 for M in loops if M is not L and inside_poly(L["edgept"], M["pts"]))
        L["inner"] = depth % 2 == 1
        if not L["inner"]:
            L["hole"] = None
    return loops


def _key(L):
    out = []
    for s in L["segs"]:
        if s["type"] == "circle":
            out.append(("c", round(s["c"][0], 3), round(s["c"][1], 3), round(s["r"], 3)))
        else:
            out.append((s["type"][0], round(s["p"][0][0], 3), round(s["p"][0][1], 3)))
    out.sort()
    return (tuple(out), round(L["area"], 2))


def contours(shape, rut, stacks):
    s = to_view(shape, rut)
    r, u, t = rut
    F = _Faces(s)
    bb = tight_bb(s)
    zmin, zmax = bb.ZMin, bb.ZMax
    lv = [zmin, zmax]
    unsupported = []
    for i, f in enumerate(s.Faces):
        su = f.Surface
        if isinstance(su, Part.Plane) and abs(abs(V(su.Axis).z) - 1) < 1e-7:
            lv.append(f.Vertexes[0].Point.z if f.Vertexes else f.CenterOfMass.z)
        tn = type(su).__name__
        if tn in NONANALYTIC:
            try:
                fb = f.optimalBoundingBox(True, False)
            except Exception:
                fb = f.BoundBox
            unsupported.append({"kind": "surface", "type": tn, "face": "Face%d" % (i + 1), "area": round(f.Area, 3),
                                "bb_main": [round(fb.XMin, 3), round(fb.YMin, 3), round(fb.XMax, 3), round(fb.YMax, 3)],
                                "z": [round(fb.ZMin, 3), round(fb.ZMax, 3)]})
    lv.sort()
    levels = []
    for z in lv:
        if not levels or z - levels[-1] > 1e-3:
            levels.append(z)
    hole_axes = []
    for st in stacks:
        a = V(*st["a"])
        av = V(a.dot(r), a.dot(u), a.dot(t))
        if abs(abs(av.z) - 1) < 1e-6:
            f = V(*st["foot"])
            hole_axes.append((f.dot(r), f.dot(u), [sg.get("d", 0) for sg in st["segs"]]))
        else:
            hole_axes.append((1e9, 1e9, []))
    slabs = []
    for z0, z1 in zip(levels[:-1], levels[1:]):
        h = z1 - z0
        dz = min(0.01, h / 10)
        best = None
        for fr in (0.5, 0.3, 0.7, 0.15, 0.85, 0.05, 0.95):
            z = z0 + fr * h
            try:
                loops = _slice_loops(s, F, z, dz, hole_axes)
            except Exception:
                continue
            bad = sum(1 for L in loops if L["hole"] is None for sg in L["segs"] if not sg["v"])
            if best is None or bad < best[0]:
                best = (bad, z, loops)
            if bad == 0:
                break
        if best is None:
            continue
        loops = _finish_loops(best[2])
        slabs.append({"z0": round(z0, 4), "z1": round(z1, 4), "z": round(best[1], 4), "loops": loops})

    runs = []
    for si, sl in enumerate(slabs):
        for L in sl["loops"]:
            if L["hole"] is not None:
                continue
            k = _key(L)
            for R in runs:
                if R["key"] == k and R["last"] == si - 1 and R["inner"] == L["inner"]:
                    R["last"] = si; break
            else:
                runs.append({"key": k, "first": si, "last": si, "inner": L["inner"], "loop": L})

    def solid_at(p, z):
        if z < zmin or z > zmax:
            return False
        try:
            return s.isInside(V(p[0], p[1], z), 1e-6, False)
        except Exception:
            return False
    feats = []
    outer = [R for R in runs if not R["inner"]]
    main_out = max(outer, key=lambda R: R["loop"]["area"] * (slabs[R["last"]]["z1"] - slabs[R["first"]]["z0"])) if outer else None
    for R in runs:
        L = R["loop"]
        z0, z1 = slabs[R["first"]]["z0"], slabs[R["last"]]["z1"]
        q = L["inpt"]
        above = solid_at(q, z1 + 0.02)
        below = solid_at(q, z0 - 0.02)
        if R["inner"]:
            if not above and not below: kind, op = "through", "both"
            elif not above: kind, op = "pocket", "front"
            elif not below: kind, op = "pocket", "back"
            else: kind, op = "cavity", None
        else:
            if R is main_out: kind, op = "outline", None
            elif above and not below: kind, op = "boss", "back"
            elif below and not above: kind, op = "boss", "front"
            elif not above and not below: kind, op = "island", None
            else: kind, op = "step", None
        f = {"kind": kind, "open": op, "z0": z0, "z1": z1, "depth": round(z1 - z0, 4),
             "floor": z0 if op == "front" else (z1 if op == "back" else None),
             "segs": [{k: v for k, v in sg.items() if k != "v"} for sg in L["segs"]],
             "area": L["area"], "bb": L["bb"], "approx": L["approx"], "z_slice": [slabs[i]["z"] for i in range(R["first"], R["last"] + 1)]}
        feats.append(f)
        for sg in L["segs"]:
            if sg["type"] == "curve":
                xs = [p[0] for p in sg["pts"]]; ys = [p[1] for p in sg["pts"]]
                unsupported.append({"kind": "contour_curve", "type": sg["curve"], "feature_kind": kind,
                                    "bb_main": [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)], "z": [z0, z1]})
            if sg.get("approx"):
                pts = seg_points(sg)
                xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
                unsupported.append({"kind": "non_prismatic", "type": sg["type"], "feature_kind": kind,
                                    "bb_main": [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)], "z": [z0, z1],
                                    "note": "wall not parallel to the view direction at every slice height"})
    order = {"outline": 0, "boss": 1, "step": 2, "island": 3, "through": 4, "pocket": 5, "cavity": 6}
    feats.sort(key=lambda f: (order[f["kind"]], -f["area"], f["bb"][1], f["bb"][0]))
    for i, f in enumerate(feats, 1):
        f["id"] = i
    for sl in slabs:
        for L in sl["loops"]:
            L.pop("pts", None); L.pop("inpt", None); L.pop("edgept", None)
            L["segs"] = [{k: v for k, v in sg.items() if k != "v"} for sg in L["segs"]]
    n_hole = sum(1 for sl in slabs for L in sl["loops"] if L["hole"] is not None)
    return {"zmin": round(zmin, 4), "zmax": round(zmax, 4), "levels": [round(z, 4) for z in levels], "slabs": slabs,
            "features": feats, "holes_skipped": n_hole, "unsupported": unsupported}


def _surf_key(f):
    su = f.Surface

    def ax(v):
        v = V(v); v.normalize()
        if v.dot(V(0.577, 0.5771, 0.5772)) < 0: v = -v
        return (round(v.x, 6), round(v.y, 6), round(v.z, 6)), v
    try:
        if isinstance(su, Part.Plane):
            (k, a) = ax(su.Axis)
            return ("P", k, round(V(su.Position).dot(a), 4))
        if isinstance(su, (Part.Cylinder, Part.Cone)):
            (k, a) = ax(su.Axis)
            c = V(su.Center) if isinstance(su, Part.Cylinder) else V(su.Apex)
            ft = c - a * c.dot(a)
            return (type(su).__name__[:2], k, round(ft.x, 4), round(ft.y, 4), round(ft.z, 4), round(su.Radius, 4))
        if isinstance(su, Part.Toroid):
            (k, a) = ax(su.Axis); c = V(su.Center)
            return ("T", k, round(c.x, 4), round(c.y, 4), round(c.z, 4), round(su.MajorRadius, 4), round(su.MinorRadius, 4))
        if isinstance(su, Part.Sphere):
            c = V(su.Center)
            return ("S", round(c.x, 4), round(c.y, 4), round(c.z, 4), round(su.Radius, 4))
    except Exception:
        pass
    return _fsig(f)


def _fsig(f):
    c = f.CenterOfMass
    return (type(f.Surface).__name__, round(c.x, 3), round(c.y, 3), round(c.z, 3), round(f.Area, 3))


def blend_features(body):
    out = []
    for o in getattr(body, "Group", []):
        hybrid = o.TypeId == "PartDesign::FeaturePython" and str(getattr(o, "HDKind", "")) in ("HDFillet", "HDChamfer")
        if not (o.TypeId in ("PartDesign::Fillet", "PartDesign::Chamfer") or hybrid) or getattr(o, "Suppressed", False):
            continue
        try:
            out.append(_blend_feature(o, hybrid))
        except Exception:
            App.Console.PrintLog("[HD] drawing: %s was not read\n%s\n" % (o.Label, traceback.format_exc()))
    return out


def _blend_feature(o, hybrid):
    kind = "chamfer" if ("Chamfer" in o.TypeId or str(getattr(o, "HDKind", "")) == "HDChamfer") else "fillet"
    rec = {"feature": o.Name, "label": o.Label, "kind": kind, "hybrid": hybrid}
    if kind == "fillet":
        rec["r"] = _q(o.Radius)
    elif hybrid:
        rec["size"], rec["chamfer_type"] = _q(o.Radius), "Equal distance"
    else:
        rec["size"] = _q(o.Size)
        rec["chamfer_type"] = str(getattr(o, "ChamferType", ""))
        if rec["chamfer_type"] == "Two distances": rec["size2"] = _q(o.Size2)
        if rec["chamfer_type"] == "Distance and Angle": rec["angle"] = _q(o.Angle)
    if hybrid:
        rec["edges"] = [str(x) for x in getattr(o, "EdgeNames", [])]
    else:
        try:
            rec["edges"] = list(o.Base[1])
        except Exception:
            rec["edges"] = []
    rec["n_edges"] = len(rec["edges"])
    base = o.BaseFeature
    before = {f.hashCode(): f for f in base.Shape.Faces} if base is not None else {}
    after = {f.hashCode(): f for f in o.Shape.Faces}
    gone = set(_surf_key(f) for h, f in before.items() if h not in after)
    rec["faces"] = Part.makeCompound([f for h, f in after.items() if h not in before and _surf_key(f) not in gone])
    return rec


def edges_blends(features, shape, rut):
    r, u, t = rut
    final = {}
    fin = []
    for i, f in enumerate(shape.Faces):
        final.setdefault(_fsig(f), "Face%d" % (i + 1))
        fin.append(("Face%d" % (i + 1), _surf_key(f), type(f.Surface).__name__, f.BoundBox))

    def pieces(f):
        k = _surf_key(f); ty = type(f.Surface).__name__; b = f.BoundBox
        analytic = isinstance(f.Surface, (Part.Plane, Part.Cylinder, Part.Cone, Part.Toroid, Part.Sphere))
        out_ = []
        for nm, k2, ty2, b2 in fin:
            if ty2 != ty or (analytic and k2 != k): continue
            if (b.XMin - 0.05 <= b2.XMin and b2.XMax <= b.XMax + 0.05 and b.YMin - 0.05 <= b2.YMin
                    and b2.YMax <= b.YMax + 0.05 and b.ZMin - 0.05 <= b2.ZMin and b2.ZMax <= b.ZMax + 0.05):
                out_.append(nm)
        return out_
    out = []
    for feature in features:
        rec = {k: v for k, v in feature.items() if k != "faces"}
        faces = []
        for f in feature["faces"].Faces:
            su = f.Surface
            rr = None
            if isinstance(su, Part.Cylinder): rr = su.Radius
            elif isinstance(su, Part.Toroid): rr = su.MinorRadius
            elif isinstance(su, Part.Sphere): rr = su.Radius
            orient = "edge"
            if isinstance(su, Part.Plane) and abs(V(su.Axis).dot(t)) < 1e-7: orient = "vertical"
            if isinstance(su, Part.Cylinder) and abs(abs(V(su.Axis).dot(t)) - 1) < 1e-7: orient = "vertical"
            fb = tight_bb(to_view(f, rut))
            faces.append({"surf": type(su).__name__, "r": rr, "orient": orient, "area": round(f.Area, 3),
                          "bb_main": [round(fb.XMin, 3), round(fb.YMin, 3), round(fb.XMax, 3), round(fb.YMax, 3)],
                          "z": [round(fb.ZMin, 3), round(fb.ZMax, 3)], "final": final.get(_fsig(f)), "finals": pieces(f)})
        rec["faces"] = faces
        out.append(rec)
    return out


def _vec(v, nd=7):
    return [round(v.x, nd), round(v.y, nd), round(v.z, nd)]


def faces_list(shape, rut, holes, blends):
    bl = {}
    if isinstance(blends, list):
        for i, e in enumerate(blends):
            for f in e.get("faces", []):
                for nm_ in ([f["final"]] if f.get("final") else []) + list(f.get("finals") or []):
                    bl.setdefault(nm_, [i, e.get("kind")])
    out = []
    for i, f in enumerate(shape.Faces):
        nm = "Face%d" % (i + 1)
        su = f.Surface
        fb = tight_bb(to_view(f, rut))
        rec = {"name": nm, "surf": type(su).__name__, "area": round(f.Area, 4), "c": _vec(f.CenterOfMass, 4),
               "bb_main": [round(fb.XMin, 4), round(fb.YMin, 4), round(fb.XMax, 4), round(fb.YMax, 4)],
               "z": [round(fb.ZMin, 4), round(fb.ZMax, 4)], "inner": None, "hole": None, "blend": bl.get(nm)}
        try:
            u0, u1, v0, v1 = f.ParameterRange
            pm = f.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
            nm_ = f.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            if isinstance(su, Part.Plane):
                rec["normal"] = _vec(nm_)
            elif isinstance(su, (Part.Cylinder, Part.Cone)):
                ax = V(su.Axis); ax.normalize()
                c = V(su.Center) if isinstance(su, Part.Cylinder) else V(su.Apex)
                radial = (pm - c) - ax * ((pm - c).dot(ax))
                rec["inner"] = bool(radial.Length > 1e-9 and nm_.dot(radial) < 0)
                rec["axis"] = _vec(ax)
                rec["u_span"] = round(math.degrees(u1 - u0), 3)
                if isinstance(su, Part.Cylinder):
                    rec["center"] = _vec(c, 5); rec["r"] = round(su.Radius, 5)
                else:
                    rec["apex"] = _vec(c, 5); rec["r"] = round(su.Radius, 5)
                    rec["semi_angle"] = round(math.degrees(su.SemiAngle), 4)
                if rec["inner"] and (isinstance(su, Part.Cone) or (u1 - u0) >= math.pi * 1.5):
                    for j, h in enumerate(holes or []):
                        a = V(*h["a"]); ft = V(*h["foot"])
                        if abs(abs(a.dot(ax)) - 1) > 1e-6: continue
                        dd = c - ft
                        if (dd - a * dd.dot(a)).Length < 0.01:
                            rec["hole"] = j
                            break
            elif isinstance(su, Part.Toroid):
                ax = V(su.Axis); ax.normalize()
                rec["axis"] = _vec(ax); rec["center"] = _vec(V(su.Center), 5)
                rec["R"] = round(su.MajorRadius, 5); rec["r"] = round(su.MinorRadius, 5)
            elif isinstance(su, Part.Sphere):
                rec["center"] = _vec(V(su.Center), 5); rec["r"] = round(su.Radius, 5)
        except Exception:
            rec["error"] = traceback.format_exc().splitlines()[-1]
        out.append(rec)
    return out


def section_frame(n, main):
    mr, mu, mt = main
    n = V(n); n.normalize()
    if abs(n.dot(mu)) > 0.9:
        up = mt * (-1 if n.dot(mu) > 0 else 1)
    else:
        up = mu - n * mu.dot(n)
    up = up - n * up.dot(n); up.normalize()
    rr = up.cross(n); rr.normalize()
    return rr, up, n


def auto_section(stacks, feats, main, shape):
    mr, mu, mt = main
    cands = []
    for st in stacks:
        a = V(*st["a"])
        if abs(abs(a.dot(mt)) - 1) < 1e-6:
            cands.append(V(*st["foot"]).dot(mu))
    for f in feats or []:
        if f["kind"] in ("pocket", "through", "boss"):
            cands.append((f["bb"][1] + f["bb"][3]) / 2)
    if not cands:
        bb = to_view(shape, main).BoundBox
        cands = [(bb.YMin + bb.YMax) / 2]
    bb = to_view(shape, main).BoundBox
    best = None
    for y in cands:
        nh = sum(1 for st in stacks if abs(abs(V(*st["a"]).dot(mt)) - 1) < 1e-6 and abs(V(*st["foot"]).dot(mu) - y) < 0.01)
        npk = sum(1 for f in feats or [] if f["kind"] in ("pocket", "through", "boss") and f["bb"][1] + 0.5 < y < f["bb"][3] - 0.5)
        sc = (npk + nh, -abs(y - (bb.YMin + bb.YMax) / 2))
        if best is None or sc > best[0]:
            best = (sc, y)
    y = best[1]
    p = mu * y + mr * ((bb.XMin + bb.XMax) / 2) + mt * ((bb.ZMin + bb.ZMax) / 2)
    return [{"name": "А", "point": [p.x, p.y, p.z], "normal": [mu.x, mu.y, mu.z], "auto": True}]


def section(shape, sec, main, defl=0.02):
    p = V(*sec["point"]); n = V(*sec["normal"]); n.normalize()
    rr, up, tn = section_frame(n, main)
    bb = shape.BoundBox
    L = bb.DiagonalLength * 4 + 10
    o = p - rr * (L / 2) - up * (L / 2)
    m = App.Matrix(rr.x, up.x, tn.x, o.x, rr.y, up.y, tn.y, o.y, rr.z, up.z, tn.z, o.z, 0, 0, 0, 1)
    box = Part.makeBox(L, L, L)
    box.transformShape(m)
    rest = shape.cut(box)
    pr = project(rest, (rr, up, tn), defl, False)
    hatch = []
    for w in shape.slice(n, p.dot(n)):
        es = [[[round(x.dot(rr), 4), round(x.dot(up), 4)] for x in e.discretize(Deflection=defl)] for e in w.Edges]
        hatch += [pl for pl in chain_loops(es) if len(pl) > 2]
    mr, mu, mt = main
    d = n.cross(mt)
    trace = None
    if d.Length > 1e-6:
        d.normalize()
        vb = to_view(shape, main).BoundBox
        c = [p.dot(mr), p.dot(mu)]
        dd = [d.dot(mr), d.dot(mu)]
        ta, tb = -1e9, 1e9
        for k, (lo, hi) in enumerate(((vb.XMin, vb.XMax), (vb.YMin, vb.YMax))):
            if abs(dd[k]) > 1e-9:
                t0_, t1_ = sorted(((lo - c[k]) / dd[k], (hi - c[k]) / dd[k]))
                ta, tb = max(ta, t0_), min(tb, t1_)
        trace = {"main": [[c[0] + dd[0] * ta, c[1] + dd[1] * ta], [c[0] + dd[0] * tb, c[1] + dd[1] * tb]]}
    return {"plane": [[p.x, p.y, p.z], [n.x, n.y, n.z]], "frame": [[v.x, v.y, v.z] for v in (rr, up, tn)],
            "vh": pr["vh"] + pr["vo"], "vs": pr.get("vs", []), "hatch": hatch, "trace": trace, "bb": pr["bb"],
            "auto": bool(sec.get("auto"))}


def rear_frame(main):
    r, u, t = main
    return (-V(r), V(u), -V(t))


def _uv_axes(su, ax):
    out = []
    c = V(su.Center) if not isinstance(su, Part.Cone) else V(su.Apex)
    for u in (0.0, math.pi / 2):
        for v in (0.0, 1.0, -1.0, 10.0):
            w = su.value(u, v) - c
            w = w - ax * w.dot(ax)
            if w.Length > 1e-9:
                break
        w.normalize()
        out.append(_vec(w))
    return out[0], out[1]


def _curve_axes(c):
    out = []
    for t in (0.0, math.pi / 2):
        w = c.value(t) - V(c.Center)
        if w.Length < 1e-12:
            return None, None
        w.normalize()
        out.append(_vec(w))
    return out[0], out[1]


def _surface_rec(f, u, v):
    su = f.Surface
    rec = {"surf": type(su).__name__}
    if isinstance(su, Part.Plane):
        rec["n"] = _vec(f.normalAt(u, v)); rec["o"] = _vec(f.valueAt(u, v), 6)
    elif isinstance(su, (Part.Cylinder, Part.Cone)):
        ax = V(su.Axis); ax.normalize()
        rec["axis"] = _vec(ax)
        rec["xaxis"], rec["yaxis"] = _uv_axes(su, ax)
        if isinstance(su, Part.Cylinder):
            rec["c"] = _vec(V(su.Center), 6); rec["r"] = round(su.Radius, 7)
        else:
            rec["apex"] = _vec(V(su.Apex), 6); rec["c"] = _vec(V(su.Center), 6); rec["r"] = round(su.Radius, 7)
            rec["semi"] = round(math.degrees(su.SemiAngle), 6)
    elif isinstance(su, Part.Toroid):
        ax = V(su.Axis); ax.normalize()
        rec["axis"] = _vec(ax); rec["c"] = _vec(V(su.Center), 6); rec["xaxis"], rec["yaxis"] = _uv_axes(su, ax)
        rec["R"] = round(su.MajorRadius, 7); rec["r"] = round(su.MinorRadius, 7)
    elif isinstance(su, Part.Sphere):
        rec["c"] = _vec(V(su.Center), 6); rec["r"] = round(su.Radius, 7)
    elif isinstance(su, (Part.BSplineSurface, Part.BezierSurface)):
        try:
            rec["degree"] = [su.UDegree, su.VDegree]
            rec["poles"] = [[_vec(p, 6) for p in row] for row in su.getPoles()]
            if isinstance(su, Part.BSplineSurface):
                rec["uknots"] = [round(x, 9) for x in su.getUKnots()]; rec["vknots"] = [round(x, 9) for x in su.getVKnots()]
                rec["umults"] = list(su.getUMultiplicities()); rec["vmults"] = list(su.getVMultiplicities())
                rec["rational"] = bool(su.isURational() or su.isVRational())
        except Exception:
            rec["error"] = traceback.format_exc().splitlines()[-1]
    return rec


def _curve_rec(e):
    try:
        c = e.Curve
    except Exception:
        return {"curve": None}
    rec = {"curve": type(c).__name__}
    if isinstance(c, Part.Circle):
        ax = V(c.Axis); ax.normalize()
        rec["c"] = _vec(V(c.Center), 6); rec["axis"] = _vec(ax); rec["r"] = round(c.Radius, 7)
        rec["xaxis"], rec["yaxis"] = _curve_axes(c)
        rec["range"] = [round(e.FirstParameter, 9), round(e.LastParameter, 9)]
    elif isinstance(c, Part.Ellipse):
        ax = V(c.Axis); ax.normalize()
        rec["c"] = _vec(V(c.Center), 6); rec["axis"] = _vec(ax)
        rec["major"] = round(c.MajorRadius, 7); rec["minor"] = round(c.MinorRadius, 7)
        rec["xaxis"], rec["yaxis"] = _curve_axes(c)
        rec["range"] = [round(e.FirstParameter, 9), round(e.LastParameter, 9)]
    elif isinstance(c, (Part.Line, Part.LineSegment)):
        d = e.valueAt(e.LastParameter) - e.valueAt(e.FirstParameter)
        if d.Length > 1e-12: d.normalize()
        rec["dir"] = _vec(d)
    elif isinstance(c, (Part.BSplineCurve, Part.BezierCurve)):
        try:
            rec["degree"] = c.Degree
            rec["poles"] = [_vec(p, 6) for p in c.getPoles()]
            rec["weights"] = [round(w, 9) for w in c.getWeights()]
            if isinstance(c, Part.BSplineCurve):
                rec["knots"] = [round(x, 9) for x in c.getKnots()]; rec["mults"] = list(c.getMultiplicities())
                rec["periodic"] = bool(c.isPeriodic())
            rec["rational"] = bool(c.isRational())
            rec["range"] = [round(e.FirstParameter, 9), round(e.LastParameter, 9)]
        except Exception:
            rec["error"] = traceback.format_exc().splitlines()[-1]
    return rec


def _on_face(f, q, tol=1e-6):
    try:
        u, v = f.Surface.parameter(q)
        return bool(f.isPartOfDomain(u, v))
    except Exception:
        return False


def _normal_at(f, p):
    u, v = f.Surface.parameter(p)
    n = f.normalAt(u, v)
    n.normalize()
    return n


SMOOTH_COS = math.cos(math.radians(0.5))


def edge_convexity(fa, fb, e):
    a, b = e.FirstParameter, e.LastParameter
    tm = (a + b) / 2
    p = e.valueAt(tm)
    t = e.tangentAt(tm)
    t.normalize()
    na, nb = _normal_at(fa, p), _normal_at(fb, p)
    ang = math.degrees(math.acos(max(-1.0, min(1.0, na.dot(nb)))))
    if na.dot(nb) > SMOOTH_COS:
        return "smooth", round(ang, 4)
    d = nb.cross(t)
    if d.Length < 1e-12:
        return "smooth", round(ang, 4)
    d.normalize()
    eps = max(1e-4, min(5e-3, e.Length / 20))
    if not _on_face(fb, p + d * eps):
        if _on_face(fb, p - d * eps):
            d = -d
        else:
            w = fb.CenterOfMass - p
            w = w - t * w.dot(t)
            if w.dot(d) < 0:
                d = -d
    return ("convex" if d.dot(na) < 0 else "concave"), round(ang, 4)


MARGIN = 3.0
SAMPLES = 16
TRUTH_EVERY = 8


def _deep_in_face(f, u, v, dist, u0, u1, v0, v1):
    try:
        if not f.isPartOfDomain(u, v):
            return False
        hu = (u1 - u0) * 1e-3 or 1e-6; hv = (v1 - v0) * 1e-3 or 1e-6
        su = (f.valueAt(min(u + hu, u1), v) - f.valueAt(max(u - hu, u0), v)).Length / (min(u + hu, u1) - max(u - hu, u0))
        sv = (f.valueAt(u, min(v + hv, v1)) - f.valueAt(u, max(v - hv, v0))).Length / (min(v + hv, v1) - max(v - hv, v0))
        du = dist / su if su > 1e-12 else 0.0
        dv = dist / sv if sv > 1e-12 else 0.0
        for a in (-1, 0, 1):
            for b in (-1, 0, 1):
                if a == 0 and b == 0:
                    continue
                uu, vv = u + a * du, v + b * dv
                if not (u0 <= uu <= u1 and v0 <= vv <= v1) or not f.isPartOfDomain(uu, vv):
                    return False
        return True
    except Exception:
        return False


def _deep_points(f, want, dist, u0, u1, v0, v1):
    m = int(math.ceil(math.sqrt(want))) * 2
    best = []
    while m <= 128:
        cells = []
        for ia in range(m):
            for ib in range(m):
                q = (u0 + (u1 - u0) * (ia + 0.5) / m, v0 + (v1 - v0) * (ib + 0.5) / m)
                if f.isPartOfDomain(*q):
                    cells.append(q)
        n = len(cells)
        first = list(dict.fromkeys(int(k * n / want) for k in range(want))) if n else []
        order = first + [k for k in range(n) if k not in set(first)]
        good, asked = [], 0
        for k in order:
            asked += 1
            if _deep_in_face(f, cells[k][0], cells[k][1], dist, u0, u1, v0, v1):
                good.append(k)
                if len(good) == want:
                    break
            elif asked >= 6 * want and len(good) < asked / 8:
                break
        if len(good) > len(best):
            best = [cells[k] for k in sorted(good)]
        if len(best) >= want:
            break
        m *= 2
    return best


def _ekey(e):
    return (round(e.Length, 4), tuple(round(x, 3) for x in e.valueAt((e.FirstParameter + e.LastParameter) / 2)))


def surfaces(shape):
    out = []
    for i, f in enumerate(shape.Faces):
        u0, u1, v0, v1 = f.ParameterRange
        u, v = (u0 + u1) / 2, (v0 + v1) / 2
        rec = dict({"name": "Face%d" % (i + 1)}, **_surface_rec(f, u, v))
        rec["urange"], rec["vrange"] = [round(u0, 9), round(u1, 9)], [round(v0, 9), round(v1, 9)]
        rec["circles"] = [[_vec(V(e.Curve.Center), 6), _vec(V(e.Curve.Axis)), round(e.Curve.Radius, 7)]
                          for e in f.Edges if not e.Degenerated and isinstance(e.Curve, Part.Circle)]
        if "r" in rec:
            out_of = f.valueAt(u, v) - V(*rec["c"])
            if rec["surf"] == "Sphere":
                rec["axis"] = _vec(V(f.Surface.Axis))
            else:
                out_of -= V(*rec["axis"]) * out_of.dot(V(*rec["axis"]))
            rec["inner"] = f.normalAt(u, v).dot(out_of) < 0
        if rec["surf"] in ("Plane", "Cone"):
            rec["corners"] = [_vec(v.Point, 5) for v in f.Vertexes]
        out.append(rec)
    return out


def brep_dump(shape, delta=0.02, membership_n=None):
    from . import eskd_features
    t0 = time.time()
    faces = shape.Faces
    edges = shape.Edges
    index = {}
    for j, e in enumerate(edges):
        index.setdefault(_ekey(e), []).append(j)

    def find(e):
        for j in index.get(_ekey(e), []):
            if edges[j].isSame(e):
                return j
        for j, e2 in enumerate(edges):
            if e2.isSame(e):
                return j
        return None
    adj = [[] for _ in edges]
    frecs = []
    truth = {"checked": 0, "wrong": []}
    for i, f in enumerate(faces):
        u0, u1, v0, v1 = f.ParameterRange
        rec = dict({"name": "Face%d" % (i + 1)}, **_surface_rec(f, (u0 + u1) / 2, (v0 + v1) / 2))
        if rec["surf"] == "Plane" and not _on_face(f, f.valueAt((u0 + u1) / 2, (v0 + v1) / 2)):
            rec["n"] = _vec(f.normalAt(u0, v0))
        bb = f.BoundBox
        rec["area"] = round(f.Area, 6)
        rec["urange"] = [round(u0, 9), round(u1, 9)]; rec["vrange"] = [round(v0, 9), round(v1, 9)]
        rec["bb"] = [round(x, 6) for x in (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)]
        wires = []
        ws = list(f.Wires)
        try:
            ow = f.OuterWire
            ws.sort(key=lambda w: 0 if w.isSame(ow) else 1)
        except Exception:
            pass
        for w in ws:
            wl = []
            for e in w.Edges:
                j = find(e)
                wl.append([j, "F" if e.Orientation == "Forward" else "R"])
                if j is not None:
                    adj[j].append(i)
            wires.append(wl)
        rec["wires"] = wires

        want = max(5, min(SAMPLES, int(round(5 + f.Area / 20.0))))
        cand = _deep_points(f, want, MARGIN * delta, u0, u1, v0, v1)
        smp, dropped = [], 0
        for uu, vv in cand:
            p = f.valueAt(uu, vv)
            n = f.normalAt(uu, vv)
            if n.Length < 1e-12:
                dropped += 1; continue
            n.normalize()
            smp.append([round(p.x, 6), round(p.y, 6), round(p.z, 6), round(n.x, 7), round(n.y, 7), round(n.z, 7)])
        for k in range(0, len(smp), TRUTH_EVERY):
            q = smp[k]
            p = V(q[0], q[1], q[2]); n = V(q[3], q[4], q[5])
            truth["checked"] += 1
            if shape.isInside(p + n * delta, 1e-7, True) or not shape.isInside(p - n * delta, 1e-7, True):
                truth["wrong"].append([i, k])
        rec["samples"] = smp
        rec["dropped"] = dropped
        rec["short"] = len(smp) < want
        frecs.append(rec)
    erecs = []
    for j, e in enumerate(edges):
        rec = _curve_rec(e)
        if rec["curve"] is None:
            p = e.Vertexes[0].Point if e.Vertexes else V()
            rec.update(p0=_vec(p, 6), p1=_vec(p, 6), pm=_vec(p, 6), len=0.0, faces=(adj[j] * 2)[:2], seam=False,
                       degenerate=True, conv=None)
            erecs.append(rec)
            continue
        a, b = e.FirstParameter, e.LastParameter
        rec["p0"] = _vec(e.valueAt(a), 6); rec["p1"] = _vec(e.valueAt(b), 6)
        rec["pm"] = _vec(e.valueAt((a + b) / 2), 6)
        rec["len"] = round(e.Length, 7)
        fs = adj[j]
        if len(fs) == 1:
            fs = [fs[0], fs[0]]
        rec["faces"] = fs[:2] if len(fs) >= 2 else fs
        rec["seam"] = len(fs) >= 2 and fs[0] == fs[1]
        try:
            rec["degenerate"] = bool(e.isDegenerated()) if hasattr(e, "isDegenerated") else False
        except Exception:
            rec["degenerate"] = False
        if len(fs) == 2 and not rec["seam"] and not rec["degenerate"]:
            try:
                rec["conv"], rec["angle"] = edge_convexity(faces[fs[0]], faces[fs[1]], e)
            except Exception:
                rec["conv"] = None; rec["error"] = traceback.format_exc().splitlines()[-1]
        else:
            rec["conv"] = "smooth" if rec["seam"] else None
        erecs.append(rec)
    bb = tight_bb(shape)
    grid = eskd_features.membership_grid([bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax],
                                         **({"n": membership_n} if membership_n else {}))
    bits = membership_bits(shape, grid)
    return {"faces": frecs, "edges": erecs, "membership": {"grid": grid, "inside": bits}, "delta": delta,
            "truth": truth, "seconds": round(time.time() - t0, 1)}


def membership_bits(shape, grid):
    from . import eskd_features
    pts = eskd_features.membership_points(grid)
    ax = grid["row"]
    n_row = grid["n"][ax]
    lo, hi = grid["origin"][ax] - 1.0, grid["origin"][ax] + grid["step"][ax] * n_row + 1.0
    across = [i for i in range(3) if i != ax]

    def key(q):
        return tuple(round(q[i], 6) for i in across)
    lines, spans = [], {}
    for r0 in range(0, len(pts), n_row):
        c0 = list(pts[r0]); c1 = list(pts[r0]); c0[ax] = lo; c1[ax] = hi
        lines.append(Part.LineSegment(V(*c0), V(*c1)).toShape())
        spans[key(pts[r0])] = []
    try:
        for e in Part.makeCompound(lines).common(shape).Edges:
            q0, q1 = e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)
            spans[key(q0)].append((min(q0[ax], q1[ax]), max(q0[ax], q1[ax])))
    except Exception:
        return "".join("1" if shape.isInside(V(*q), 1e-7, True) else "0" for q in pts)
    return "".join("1" if any(x0 <= q[ax] <= x1 for x0, x1 in spans[key(q)]) else "0" for q in pts)


def brep_part(sh, main, membership_n=None):
    try:
        b = brep_dump(sh, membership_n=membership_n)
        rf = rear_frame(main)
        b["views"] = {"rear": project(sh, rf, 0.02, True)}
        b["frames"] = {"rear": [[v.x, v.y, v.z] for v in rf]}
        b["schema"] = 2
        return b
    except Exception:
        return {"error": traceback.format_exc()}


def part_source(body):
    from hybriddesign.ops import edge_id
    shape = body.Shape.copy()
    shape.Placement = App.Placement()
    unread = []
    try:
        names = {n: came for came, own in edge_id.origins(body.Shape, "Face", loose=True).items() for n in own}
    except Exception:
        App.Console.PrintLog("[HD] drawing: where the faces of %s come from was not read\n%s\n" % (body.Label, traceback.format_exc()))
        names = {}
    return {"label": body.Label, "shape": shape, "holes": hole_features(body, unread), "blends": blend_features(body),
            "origins": [names.get(n + 1, "") for n in range(len(shape.Faces))], "unread": unread}


def part_record(source, main=None, views=("main", "below", "left"), sections="auto"):
    t0 = time.time()
    sh = source["shape"]
    vs = derived(tuple(V(*x) for x in main or ((1, 0, 0), (0, 1, 0), (0, 0, 1))))
    bb = tight_bb(sh)
    r = {"label": source["label"], "volume": sh.Volume, "area": sh.Area,
         "bb": [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax],
         "frames": {k: [[v.x, v.y, v.z] for v in rut] for k, rut in vs.items()}, "views": {}}
    for vn in views:
        r["views"][vn] = project(sh, vs[vn], 0.02, True)
    iso = (V(0.7071068, 0.7071068, 0), V(-0.4082483, 0.4082483, 0.8164966), V(0.5773503, -0.5773503, 0.5773503))
    r["views"]["iso"] = project(sh, iso, 0.05, False)
    r["holes"] = hole_stacks(sh)
    try:
        add_threads(r["holes"], source["holes"])
    except Exception:
        r["thread_error"] = traceback.format_exc()
    r["levels"] = planar_levels(sh)
    for key, make in (("contours", lambda: contours(sh, vs["main"], r["holes"])),
                      ("edges_blends", lambda: edges_blends(source["blends"], sh, vs["main"])),
                      ("faces", lambda: faces_list(sh, vs["main"], r["holes"], r.get("edges_blends")))):
        try:
            r[key] = make()
        except Exception:
            r[key] = {"error": traceback.format_exc()}
    r["brep"] = brep_part(sh, vs["main"])
    if sections == "auto":
        sections = auto_section(r["holes"], (r.get("contours") or {}).get("features"), vs["main"], sh)
    if sections:
        r["sections"] = {}
        for sc in sections:
            try:
                r["sections"][sc["name"]] = section(sh, sc, vs["main"])
            except Exception:
                r["sections"][sc["name"]] = {"error": traceback.format_exc()}
    r["seconds"] = round(time.time() - t0, 2)
    return r
