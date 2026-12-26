# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A round part read for its sheet: the axis, the surfaces about it, the holes along it, its views."""
import math

import FreeCAD as App
import Part

from .. import view
from ..eskd import fc_export
from . import features

V = App.Vector
NEAR = 1e-4
EVEN = 1e-3

ISO = ((0.7071067812, 0, 0.7071067812), (0.4082482905, 0.8164965809, -0.4082482905), (-0.5773502692, 0.5773502692, 0.5773502692))


def axis_line(shape):
    lines, planes, total = [], [], 0.0
    for f in shape.Faces:
        total += f.Area
        su = f.Surface
        if isinstance(su, Part.Plane):
            planes.append(f)
        if not isinstance(su, (Part.Cylinder, Part.Cone, Part.Toroid)):
            continue
        a = V(su.Axis)
        a.normalize()
        if a.dot(V(0.1, 0.3, 1)) < 0:
            a = -a
        c = V(su.Apex) if isinstance(su, Part.Cone) else V(su.Center)
        foot = c - a * c.dot(a)
        for line in lines:
            if line[0].dot(a) > 1 - 1e-9 and (line[1] - foot).Length < 1e-3:
                line[2] += f.Area
                break
        else:
            lines.append([a, foot, f.Area])
    if not lines:
        return None
    axis, foot, area = max(lines, key=lambda x: x[2])
    if area < 0.1 * total:
        return None
    for f in planes:
        if abs(f.normalAt(0, 0).dot(axis)) > 1 - 1e-9:
            about = {}
            for e in f.OuterWire.Edges:
                c = e.Curve
                if isinstance(c, Part.Circle) and (V(c.Center) - axis * V(c.Center).dot(axis) - foot).Length < 1e-3:
                    r = round(c.Radius, 4)
                    about[r] = about.get(r, 0.0) + e.LastParameter - e.FirstParameter
            if about and about[max(about)] > 0.99 * math.pi:
                area += f.Area
    if area < 0.4 * total:
        return None
    across = App.Rotation(axis, V(0, 0, 1))
    s = shape.copy()
    s.Placement = App.Placement(V(), across) * s.Placement
    bb = s.BoundBox
    centre = across.multVec(foot)
    sides = (bb.XMax - centre.x, centre.x - bb.XMin, bb.YMax - centre.y, centre.y - bb.YMin)
    return (axis, foot) if max(sides) - min(sides) < 0.02 * max(sides) else None


class _Place:
    def __init__(self, x, y, foot, start):
        self.x, self.y, self.z = x, y, x.cross(y)
        self.o = foot + x * (start - foot.dot(x))

    def of(self, p):
        q = p - self.o
        return q.dot(self.x), q.dot(self.y), q.dot(self.z)

    def polar(self, p):
        x, y, z = self.of(p)
        return x, math.hypot(y, z)


def _touch(a, b):
    return abs(a[0] - b[0]) < NEAR and abs(a[1] - b[1]) < NEAR


def _circles(f, place, y=0.0, z=0.0):
    found, other = {}, False
    for e in f.Edges:
        cu = e.Curve
        if isinstance(cu, Part.Circle) and abs(abs(V(cu.Axis).dot(place.x)) - 1) < 1e-6:
            _x, cy, cz = place.of(V(cu.Center))
            if math.hypot(cy - y, cz - z) < 1e-3:
                r = round(cu.Radius, 5)
                found[r] = found.get(r, 0.0) + e.LastParameter - e.FirstParameter
                continue
        other = True
    return found, other


def _revolved(f, place):
    su = f.Surface
    if isinstance(su, Part.Sphere):
        c = V(su.Center)
    elif isinstance(su, (Part.Cylinder, Part.Cone, Part.Toroid)):
        a = V(su.Axis)
        a.normalize()
        if abs(abs(a.dot(place.x)) - 1) > 1e-7:
            return None
        c = V(su.Apex) if isinstance(su, Part.Cone) else V(su.Center)
    else:
        return None
    cx, cy, cz = place.of(c)
    if math.hypot(cy, cz) > 1e-3:
        return None
    u0, u1, v0, v1 = f.ParameterRange
    um, vm = (u0 + u1) / 2, (v0 + v1) / 2
    ends = [place.polar(f.valueAt(um, v)) for v in (v0, vm, v1)]
    p = f.valueAt(um, vm)
    _x, y, z = place.of(p)
    out = {"faces": [], "span": u1 - u0}
    n = f.normalAt(um, vm)
    out["inner"] = n.dot(place.y) * y + n.dot(place.z) * z < 0
    if isinstance(su, (Part.Toroid, Part.Sphere)):
        centre = (cx, 0.0 if isinstance(su, Part.Sphere) else su.MajorRadius)
        r = su.Radius if isinstance(su, Part.Sphere) else su.MinorRadius
        a = [math.atan2(e[1] - centre[1], e[0] - centre[0]) for e in ends]
        turn = lambda d: (d + math.pi) % (2 * math.pi) - math.pi
        a1 = a[0] + turn(a[1] - a[0])
        a = sorted((a[0], a1 + turn(a[2] - a1)))
        out.update(kind="arc", c=[round(centre[0], 5), round(centre[1], 5)], r=round(r, 5), a=a)
    else:
        out["kind"] = "cyl" if isinstance(su, Part.Cylinder) else "cone"
        if out["kind"] == "cyl":
            ends = [(e[0], su.Radius) for e in ends]
    p, q = sorted((ends[0], ends[2]), key=lambda e: (round(e[0], 5), e[1]))
    out.update(p=[round(p[0], 5), round(p[1], 5)], q=[round(q[0], 5), round(q[1], 5)])
    return out


def _joined(rows):
    out = []
    for row in sorted(rows, key=lambda s: (s["p"][0], s["p"][1])):
        for old in out:
            if old["kind"] != row["kind"] or old["inner"] != row["inner"]:
                continue
            if row["kind"] == "cyl" and abs(old["p"][1] - row["p"][1]) < NEAR and row["p"][0] < old["q"][0] + NEAR:
                old["q"] = max(old["q"], row["q"])
            elif not (_touch(old["p"], row["p"]) and _touch(old["q"], row["q"])):
                continue
            old["faces"] += row["faces"]
            old["span"] += row["span"]
            break
        else:
            out.append(row)
    return out


def radii(profile, x):
    out = []
    for s in profile:
        (x0, r0), (x1, r1) = s["p"], s["q"]
        if s["kind"] == "plane":
            continue
        if s["kind"] == "arc":
            (cx, cr), r = s["c"], s["r"]
            if abs(x - cx) < r:
                a = math.acos((x - cx) / r)
                for t in (a, -a):
                    if any(s["a"][0] < t + turn < s["a"][1] for turn in (-2 * math.pi, 0, 2 * math.pi)):
                        out.append(cr + r * math.sin(t))
        elif min(x0, x1) < x < max(x0, x1):
            out.append(r0 + (r1 - r0) * (x - x0) / (x1 - x0))
    return sorted(r for r in out if r > 0)


def solid(profile, x, r):
    return sum(1 for a in radii(profile, x) if a > r) % 2 == 1


def stops(profile):
    return sorted({round(e[0], 5) for s in profile for e in (s["p"], s["q"])})


def free(profile, x, r, way):
    at = stops(profile)
    spans = [(a, b) for a, b in zip(at, at[1:]) if (b <= x + NEAR if way < 0 else a >= x - NEAR) and b - a > NEAR]
    return not any(solid(profile, a + (b - a) * t, r) for a, b in spans for t in (0.02, 0.5, 0.98))


def _lines_along(shape, place):
    out = []
    for f in shape.Faces:
        su = f.Surface
        if isinstance(su, (Part.Cylinder, Part.Cone)) and abs(abs(V(su.Axis).dot(place.x)) - 1) < 1e-7:
            out.append(place.of(V(su.Apex) if isinstance(su, Part.Cone) else V(su.Center))[1:])
    return out


def _pieces(stack, at):
    segs = []
    for s in stack["segs"]:
        if s["kind"] == "cyl":
            ends = [[at(s["t0"]), s["d"] / 2], [at(s["t1"]), s["d"] / 2]]
        else:
            ends = [[at(t), d / 2] for t, d in sorted({tuple(e) for e in s["ends"]})]
            ends = ends[:1] + ends[1:][-1:]
            if len(ends) == 1:
                far = s["t0"] if abs(s["ends"][0][0] - s["t1"]) < 1e-3 else s["t1"]
                ends.append([at(far), 0.0])
        p, q = sorted(ends)
        segs.append({"kind": s["kind"], "p": p, "q": q})
    return sorted(segs, key=lambda s: (s["p"], s["q"]))


def _thread(stack, at):
    thread = stack.get("thread")
    if not thread:
        return {}
    span = thread.get("span") or None
    return {"thread": dict({k: thread.get(k) for k in ("size", "pitch", "fine", "cls", "nominal", "inferred", "turns")},
                           x=sorted(at(t) for t in span) if span else None)}


def _hole(stack, place, axes):
    a, foot = V(*stack["a"]), V(*stack["foot"])
    if abs(abs(a.dot(place.x)) - 1) > 1e-7:
        return None
    way = 1 if a.dot(place.x) > 0 else -1
    x0, y, z = place.of(foot)
    y, z = min(axes, key=lambda p: math.hypot(p[0] - y, p[1] - z), default=(y, z))
    at = lambda t: round(x0 + way * t, 4)
    return dict({"y": y, "z": z, "segs": _pieces(stack, at), "open": [stack["open0"], stack["open1"]][::way], "faces": []},
                **_thread(stack, at))


def borders(thread, lo, hi):
    if not thread or thread.get("inferred") or not thread.get("x"):
        return []
    return [(t, n) for n, t in enumerate(thread["x"]) if (t - lo > 0.05 if n == 0 else hi - t > 0.05)]


def made_from(segs, ends, thread=None):
    sides = [w for w, is_open in zip((-1, 1), ends) if is_open]
    if len(sides) < 2:
        return sides
    r = min(s["p"][1] for s in segs if s["kind"] == "cyl")
    core = [s for s in segs if s["kind"] == "cyl" and abs(s["p"][1] - r) < 1e-3]
    if thread and not thread.get("inferred") and thread.get("x"):
        inside = [thread["x"][0] > core[0]["p"][0] + 1e-3, thread["x"][1] < core[-1]["q"][0] - 1e-3]
        if inside[0] != inside[1]:
            return [1 if inside[0] else -1]
    wide = [max(s["p"][1], s["q"][1]) for s in (segs[0], segs[-1])]
    return sides if abs(wide[0] - wide[1]) < 1e-3 else [-1 if wide[0] > wide[1] else 1]


def _radials(stacks, place, shape):
    exact = [place.of(V(f.Surface.Center))[0] for f in shape.Faces
             if isinstance(f.Surface, Part.Cylinder) and abs(V(f.Surface.Axis).dot(place.x)) < 1e-7]
    out = []
    for st in stacks:
        a = V(*st["a"])
        x, y, z = place.of(V(*st["foot"]))
        dy, dz = a.dot(place.y), a.dot(place.z)
        if abs(a.dot(place.x)) > 1e-7 or abs(y * dz - z * dy) > 1e-3:
            continue
        x = min(exact, key=lambda e: abs(e - x), default=x)
        segs = _pieces(st, lambda t: y * dy + z * dz + t)
        parts = [[]]
        for s in segs:
            last = parts[-1][-1] if parts[-1] else None
            if last and s["p"][0] > last["q"][0] + 1e-3:
                if last["q"][0] < 0 < s["p"][0] or s["kind"] != "cyl" or last["kind"] != "cyl" or abs(s["p"][1] - last["q"][1]) > 1e-4:
                    parts.append([])
                else:
                    last["q"] = s["q"]
                    continue
            parts[-1].append(s)
        for own in parts:
            lo, hi = own[0]["p"][0], own[-1]["q"][0]
            ends = [st["open0"] if own is parts[0] else True, st["open1"] if own is parts[-1] else True]
            way = -1 if -lo > hi + 1e-3 else 1
            whole = all(ends) and abs(lo + hi) < 1e-3
            if way < 0:
                own = [{"kind": s["kind"], "p": [-s["q"][0], s["q"][1]], "q": [-s["p"][0], s["p"][1]]} for s in own[::-1]]
            angle = round(math.degrees(math.atan2(way * dy, way * dz)), 5) % (180 if whole else 360)
            for s in own:
                s["p"], s["q"] = [round(s["p"][0], 4), s["p"][1]], [round(s["q"][0], 4), s["q"][1]]
            out.append(dict({"x": round(x, 5), "angle": angle, "segs": own, "open": ends[::way], "whole": whole, "faces": []},
                            **_thread(st, lambda t: round(way * (y * dy + z * dz + t), 4))))
    return out


def _across(f, place, h):
    c, s = math.cos(math.radians(h["angle"])), math.sin(math.radians(h["angle"]))
    way = place.z * c + place.y * s
    base = place.o + place.x * h["x"]
    su = f.Surface
    far = (f.CenterOfMass - base).dot(way)
    if not h["segs"][0]["p"][0] - 1e-3 < far < h["segs"][-1]["q"][0] + 1e-3:
        return False

    def about(p):
        q = p - base
        return (q - way * q.dot(way)).Length < 1e-3
    if isinstance(su, Part.Plane):
        rings = [e for e in f.Edges if isinstance(e.Curve, Part.Circle) and about(V(e.Curve.Center))]
        return abs(abs(f.normalAt(0, 0).dot(way)) - 1) < 1e-7 and len(rings) == len(f.Edges)
    return isinstance(su, (Part.Cylinder, Part.Cone)) and abs(abs(V(su.Axis).dot(way)) - 1) < 1e-7 and about(
        V(su.Apex) if isinstance(su, Part.Cone) else V(su.Center))


def _rings(radials):
    shape = lambda h: repr([(s["kind"], [round(v, 3) for v in s["p"] + s["q"]]) for s in h["segs"]] + [h["open"], h["whole"], h.get("thread")])
    alike = {}
    for h in radials:
        alike.setdefault((shape(h), round(h["x"], 3)), []).append(h)
    rows = {}
    for (key, x), own in alike.items():
        own.sort(key=lambda h: h["angle"])
        turn = 180.0 if own[0]["whole"] else 360.0
        steps = [(b["angle"] - a["angle"]) % turn or turn for a, b in zip(own, own[1:] + own[:1])]
        whole = all(abs(s - turn / len(own)) < EVEN for s in steps)
        for part in ([own] if whole else [[h] for h in own]):
            rows.setdefault((key, tuple(round(h["angle"], 3) for h in part)), []).append((x, part))
    out = []
    for own in rows.values():
        own.sort(key=lambda row: row[0])
        first = own[0][1]
        g = {k: v for k, v in first[0].items() if k not in ("x", "angle")}
        g.update(xs=[part[0]["x"] for _x, part in own], angles=[h["angle"] for h in first],
                 faces=sorted({i for _x, part in own for h in part for i in h["faces"]}))
        out.append(g)
    return sorted(out, key=lambda g: (g["xs"], g["angles"]))


def _on_line(f, place, y, z, x0, x1):
    su = f.Surface
    if isinstance(su, Part.Plane):
        rs, other = _circles(f, place, y, z)
        return bool(rs) and not other and x0 - NEAR < place.of(f.CenterOfMass)[0] < x1 + NEAR
    if not isinstance(su, (Part.Cylinder, Part.Cone, Part.Toroid, Part.Sphere)):
        return False
    if not isinstance(su, Part.Sphere) and abs(abs(V(su.Axis).dot(place.x)) - 1) > 1e-7:
        return False
    _x, cy, cz = place.of(V(su.Apex) if isinstance(su, Part.Cone) else V(su.Center))
    return math.hypot(cy - y, cz - z) < 1e-3 and x0 - NEAR < place.of(f.valueAt(*_middle(f)))[0] < x1 + NEAR


def _middle(f):
    u0, u1, v0, v1 = f.ParameterRange
    return (u0 + u1) / 2, (v0 + v1) / 2


def _groups(holes, profile):
    alike = {}
    for h in holes:
        r = math.hypot(h["y"], h["z"])
        key = (round(r, 3), tuple((s["kind"],) + tuple(round(v, 3) for v in s["p"] + s["q"]) for s in h["segs"]),
               tuple(h["open"]), repr(h.get("thread")))
        alike.setdefault(key, []).append(dict(h, r=r, angle=math.degrees(math.atan2(h["y"], h["z"])) % 360))
    out = []
    for rows in alike.values():
        rows.sort(key=lambda h: h["angle"])
        n = len(rows)
        steps = [(b["angle"] - a["angle"]) % 360 or 360.0 for a, b in zip(rows, rows[1:] + rows[:1])]
        whole = all(abs(s - 360 / n) < EVEN for s in steps)
        for part in ([rows] if whole else [[h] for h in rows]):
            g = {k: v for k, v in part[0].items() if k not in ("y", "z", "angle")}
            g.update(r=round(g["r"], 5), angles=[round(h["angle"], 5) for h in part],
                     faces=sorted(i for h in part for i in h["faces"]))
            x0, x1 = min(s["p"][0] for s in g["segs"]), max(s["q"][0] for s in g["segs"])
            half = max(s[k][1] for s in g["segs"] for k in "pq")
            clear = [all(free(profile, x, r, way) for r in (g["r"] - 0.9 * half, g["r"], g["r"] + 0.9 * half))
                     for x, way in ((x0, -1), (x1, 1))]
            g["seen"] = [bool(o and c) for o, c in zip(g["open"], clear)]
            own = [bool(s and w in made_from(g["segs"], g["open"], g.get("thread"))) for s, w in zip(g["seen"], (-1, 1))]
            g["seen"] = own if any(own) else g["seen"]
            out.append(g)
    return sorted(out, key=lambda g: (-g["r"], -len(g["angles"])))


def _explain(shape, stacks, place, studs=()):
    rows, holes, rest = [], [], []
    radials = _radials(stacks, place, shape)
    axes = _lines_along(shape, place)
    for st in stacks:
        h = _hole(st, place, axes)
        if h is not None:
            h["central"] = math.hypot(h["y"], h["z"]) < 1e-3
            holes.append(h)
    aside = [h for h in holes if not h["central"]]
    for i, f in enumerate(shape.Faces):
        row = _revolved(f, place)
        if row is None and isinstance(f.Surface, Part.Plane):
            n = f.normalAt(0, 0)
            about, other = _circles(f, place)
            rs = sorted(about)
            if rs and about[rs[-1]] > 0.99 * math.pi and abs(abs(n.dot(place.x)) - 1) < 1e-7:
                x = round(place.of(f.CenterOfMass)[0], 5)
                inner = rs[0] if len(rs) > 1 else 0.0
                if len(rs) == 1 and f.distToShape(Part.Vertex(place.o + place.x * x))[0] > NEAR:
                    inner = rs[0]
                row = {"kind": "plane", "p": [x, inner], "q": [x, rs[-1]], "way": 1 if n.dot(place.x) > 0 else -1,
                       "inner": False, "faces": [], "span": 0.0}
        if row is not None:
            row["faces"] = [i]
            rows.append(row)
            continue
        own = next((h for h in aside if _on_line(f, place, h["y"], h["z"], h["segs"][0]["p"][0], max(s["q"][0] for s in h["segs"]))), None) \
            or next((h for h in radials if _across(f, place, h)), None)
        (own["faces"] if own else rest).append(i)
    profile = _joined(rows)
    for h in radials:
        for s, e, k, is_open in ((h["segs"][0], "p", 0, h["open"][0]), (h["segs"][-1], "q", 1, h["open"][1])):
            far, r = s[e]
            for level in radii(profile, h["x"] + 1e-4) if is_open else ():
                if math.sqrt(max(0.0, level * level - r * r)) - 1e-3 < abs(far) < level + 1e-3:
                    s[e] = [math.copysign(round(level, 4), far), r]
    for h in holes:
        if h["central"] and h.get("thread"):
            r = min(s["p"][1] for s in h["segs"] if s["kind"] == "cyl")
            for s in profile:
                if s["kind"] == "cyl" and s["inner"] and abs(s["p"][1] - r) < 1e-3 and any(
                        abs(s["p"][0] - k["p"][0]) < 1e-3 or abs(s["q"][0] - k["q"][0]) < 1e-3 for k in h["segs"]):
                    s["thread"] = h["thread"]
                    break
    for th in studs:
        a, c = V(*th["a"]), V(*th["c"])
        _x, y, z = place.of(c)
        if abs(abs(a.dot(place.x)) - 1) > 1e-7 or math.hypot(y, z) > 1e-3:
            continue
        lo, hi = sorted(round(place.of(c + a * t)[0], 4) for t in th["span"])
        for s in profile:
            if s["kind"] == "cyl" and not s["inner"] and abs(s["p"][1] - th["r"]) < 1e-3 and s["p"][0] < hi - 1e-3 and s["q"][0] > lo + 1e-3:
                s["thread"] = dict({k: th[k] for k in ("size", "pitch", "fine", "cls", "nominal", "inferred", "turns", "root")}, x=[lo, hi])
    for s in profile:
        s.pop("span", None)
    cuts, rest = features.find(shape, rest, place, profile) if rest else ([], [])
    return profile, aside, [h for h in radials if h["faces"]], cuts, rest


def _lie(profile, groups, length, radius):
    only = [sum(len(g["angles"]) for g in groups if g["seen"][k] and not g["seen"][1 - k]) for k in (0, 1)]
    if only[0] != only[1]:
        return only[1] > only[0]
    if length > 2 * radius:
        return False
    wide = [max((r for x in (length * a, length * b) for r in radii(profile, x)), default=0.0)
            for a, b in ((0.02, 0.1), (0.9, 0.98))]
    return wide[1] > wide[0] + NEAR


def _roll(groups, cuts, radials, hollow):
    looks = [f["angle"] for f in cuts if f["kind"] != "slot"] + [g["angles"][0] for g in radials]
    looks += [f["angle"] for f in cuts if f["kind"] == "slot"]

    even = [a for a in looks if all(abs((f["angle"] - a + 45) % 90 - 45) < EVEN for f in cuts)]
    if looks or not groups:
        return ((even or looks)[0] + (0 if hollow else 90)) % 360 if looks else 90.0
    best = None
    for g in groups:
        for a in g["angles"]:
            score = 0
            for h in groups:
                off = [abs((b - a + 45) % 90 - 45) for b in h["angles"]]
                up = [abs((b - a + 90) % 180 - 90) for b in h["angles"]]
                score += 2 if min(up) < EVEN else 1 if min(off) < EVEN else 0

            key = (score, g is groups[0], -round(abs((a - 90 + 180) % 360 - 180), 3))
            if best is None or key > best[0]:
                best = (key, a)
    return best[1]


def _halves(groups, cuts, radials):
    apart = lambda a, b: abs((a - b + 180) % 360 - 180)
    rows = []
    for n, g in enumerate(groups):
        wide = max(s[k][1] for s in g["segs"] for k in "pq")
        rows.append(("hole %d" % n, 3.0 if n == 0 else 2.0, g["angles"], math.degrees(math.asin(min(1.0, wide / g["r"])))))
    for n, f in enumerate(cuts):
        wide = f["b"] / 2 if "b" in f else math.sqrt(f["r"] ** 2 - f["h"] ** 2)
        rows.append(("cut %d" % n, 2.5 if f["kind"] == "slot" else 12.0, [f["angle"]], math.degrees(math.asin(min(1.0, wide / f["r"])))))
    for n, g in enumerate(radials):
        wide, far = max(s[k][1] for s in g["segs"] for k in "pq"), g["segs"][-1]["q"][0]
        rows.append(("radial %d" % n, 4.0, g["angles"] + [a + 180 for a in g["angles"] if g["whole"]],
                     math.degrees(math.asin(min(1.0, wide / far)))))

    def seen(a):
        good, bad = {}, 0
        for name, worth, angles, half in rows:
            off = min(apart(a, b) for b in angles)
            if off < EVEN:
                good[name] = worth
            elif off < half + 0.5:
                bad += 1
        return good, bad
    options = {round(a, 5) for _n, _w, angles, _h in rows for a in angles} | {90.0, 270.0, 60.0, 300.0, 0.0, 180.0}
    options |= {round((a + b) / 2, 5) for _n, _w, angles, _h in rows for a, b in zip(angles, angles[1:])}
    looks = {a: seen(a) for a in options}

    def worth(u, w):
        (a, bad), (b, worse) = looks[u], looks[w]
        level = apart(u, w) > 180 - EVEN
        askew = not level and all(any(name[0] != "h" for name in k) for k in (a, b))
        return (sum({**a, **b}.values()) + 0.4 * level - 10 * (bad + worse + askew)
                - 0.002 * apart(u, 90.0) - 0.001 * apart(w, 270.0))
    return max(((u, w) for u in sorted(options) for w in sorted(options)), key=lambda p: worth(*p))


def _straight(pts):
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    size = math.hypot(x1 - x0, y1 - y0)
    return size > 1e-9 and all(abs((x - x0) * (y1 - y0) - (y - y0) * (x1 - x0)) < 1e-4 * size for x, y in pts)


def _lines(edges):
    out = []
    for e in edges:
        cu = e.Curve
        a, b = e.FirstParameter, e.LastParameter
        if isinstance(cu, Part.Circle) and abs(abs(V(cu.Axis).z) - 1) < 1e-9:
            sweep = math.degrees(b - a) * (1 if V(cu.Axis).z > 0 else -1)
            p = e.valueAt(a) - V(cu.Center)
            out.append(["A", cu.Center.x, cu.Center.y, cu.Radius, math.degrees(math.atan2(p.y, p.x)), sweep])
            continue
        pts = [(p.x, p.y) for p in ((e.valueAt(a), e.valueAt(b)) if isinstance(cu, (Part.Line, Part.LineSegment)) else
                                    e.discretize(Deflection=0.01))]
        if len(pts) == 2 or _straight(pts):
            out.append(["L", *pts[0], *pts[-1]])
        else:
            out.append(["P", [list(p) for p in pts]])
    return out


def _above(line):
    if line[0] == "L":
        x1, y1, x2, y2 = line[1:]
        if y1 < 0 and y2 < 0 or max(y1, y2) < 1e-6 and min(y1, y2) < -1e-6:
            return []
        if min(y1, y2) >= 0:
            return [line]
        x = x1 + (x2 - x1) * y1 / (y1 - y2)
        return [["L", x, 0.0, x2, y2] if y2 > 0 else ["L", x1, y1, x, 0.0]]
    if line[0] == "A":
        cx, cy, r, a, sweep = line[1:]
        cuts = [0.0, 1.0]
        if abs(cy) < r:
            for t in (math.degrees(math.asin(-cy / r)), 180 - math.degrees(math.asin(-cy / r))):
                cuts += [k for k in ((t - a + 360 * n) / sweep for n in range(-3, 4)) if 1e-9 < k < 1 - 1e-9]
        cuts.sort()
        return [["A", cx, cy, r, a + sweep * s, sweep * (e - s)] for s, e in zip(cuts, cuts[1:])
                if cy + r * math.sin(math.radians(a + sweep * (s + e) / 2)) >= 0]
    pts, out, run = line[1], [], []
    for p, q in zip(pts, pts[1:]):
        for piece in _above(["L", *p, *q]):
            if run and math.dist(run[-1], piece[1:3]) > 1e-9:
                out.append(["P", run])
                run = []
            run = (run or [list(piece[1:3])]) + [list(piece[3:5])]
    return out + ([["P", run]] if run else [])


def _mirrored(line):
    if line[0] == "L":
        return ["L", line[1], -line[2], line[3], -line[4]]
    if line[0] == "A":
        return ["A", line[1], -line[2], line[3], -line[4], -line[5]]
    return ["P", [[x, -y] for x, y in line[1]]]


def joined(lines):
    rows, out = {}, []
    for line in lines:
        if line[0] != "L":
            key = (line[0],) + tuple(round(v, 3) for v in (line[1:] if line[0] == "A" else line[1][0] + line[1][-1]))
            if key not in rows:
                rows[key] = None
                out.append(line)
            continue
        x1, y1, x2, y2 = line[1:]
        size = math.hypot(x2 - x1, y2 - y1)
        if size < 1e-6:
            continue
        ux, uy = (x2 - x1) / size, (y2 - y1) / size
        if ux < -1e-9 or abs(ux) <= 1e-9 and uy < 0:
            ux, uy = -ux, -uy
        off = -uy * x1 + ux * y1
        rows.setdefault(("L", round(ux, 5) + 0.0, round(uy, 5) + 0.0, round(off, 3) + 0.0), []).append(
            (*sorted((ux * x1 + uy * y1, ux * x2 + uy * y2)), ux, uy, off))
    for spans in rows.values():
        if not spans:
            continue
        spans.sort()
        ux, uy, off = spans[0][2:]
        run = list(spans[0][:2])
        for a, b, *_rest in spans[1:] + [(math.inf, math.inf)]:
            if a <= run[1] + 1e-4:
                run[1] = max(run[1], b)
                continue
            out.append(["L", run[0] * ux - off * uy, run[0] * uy + off * ux, run[1] * ux - off * uy, run[1] * uy + off * ux])
            run = [a, b]
    return out


def _rounded(lines):
    def r(v):
        return [r(x) for x in v] if isinstance(v, list) else round(v, 4) + 0.0 if isinstance(v, float) else v
    return [r(line) for line in lines]


def _seen(shape, frame, cut=None):
    return joined([row["line"] for row in view.solid(shape).view(frame, cut)])


def _moved(line, dx, dy):
    if line[0] == "L":
        return ["L", line[1] - dx, line[2] - dy, line[3] - dx, line[4] - dy]
    if line[0] == "A":
        return ["A", line[1] - dx, line[2] - dy, *line[3:]]
    return ["P", [[x - dx, y - dy] for x, y in line[1]]]


def _half(shape, place, angle, cuts, way=1):
    a = math.radians(angle)
    up = (place.y * math.sin(a) + place.z * math.cos(a)) * way
    toward = place.x.cross(up)
    s = fc_export.to_view(shape, (place.x, up, toward))
    dx, dy, dz = place.o.dot(place.x), place.o.dot(up), place.o.dot(toward)
    wires, loops = s.slice(V(0, 0, 1), dz), []
    lines = [_moved(x, dx, dy) for x in _seen(shape, (place.x, up, toward), dz) + _lines([e for w in wires for e in w.Edges])]
    for w in wires:
        edges = [[[p.x - dx, p.y - dy] for p in e.discretize(Deflection=0.01)] for e in w.Edges]
        loops += [loop for loop in fc_export.chain_loops(edges) if len(loop) > 2]
    if way < 0:
        lines, loops = [_mirrored(x) for x in lines], [[[x, -y] for x, y in loop] for loop in loops]
    for f in cuts:
        if "b" in f and abs((f["angle"] - angle + 180) % 360 - 180) < EVEN:
            lines = [_lip(line, f) for line in lines]
    return joined([k for x in lines for k in _above(x)]), [k for k in (_loop_above(x) for x in loops) if len(k) > 2]


def _lip(line, f):
    y = math.sqrt(f["r"] ** 2 - f["b"] ** 2 / 4)
    if line[0] == "L" and abs(line[2] - y) < 1e-3 and abs(line[4] - y) < 1e-3:
        return ["L", line[1], f["r"], line[3], f["r"]]
    return line


def _loop_above(loop):
    out = []
    for (x0, y0), (x1, y1) in zip(loop, loop[1:] + loop[:1]):
        if (y0 >= 0) != (y1 >= 0):
            out.append([x0 + (x1 - x0) * y0 / (y0 - y1), 0.0])
        if y1 >= 0:
            out.append([x1, y1])
    return out


def _crossed(shape, place, x):
    s = fc_export.to_view(shape, (place.z, place.y, -place.x))
    dx, dy = place.o.dot(place.z), place.o.dot(place.y)
    wires = s.slice(V(0, 0, 1), -place.o.dot(place.x) - x)
    loops = []
    for w in wires:
        edges = [[[p.x - dx, p.y - dy] for p in e.discretize(Deflection=0.01)] for e in w.Edges]
        loops += [loop for loop in fc_export.chain_loops(edges) if len(loop) > 2]
    lines = _lines([e for w in wires for e in w.Edges])
    return joined([_moved(line, dx, dy) for line in lines]), loops


def _mouth(slots):
    r = max(f["r"] for f in slots)
    out, gaps = [], []
    for f in sorted(slots, key=lambda f: f["angle"]):
        half = math.degrees(math.asin(f["b"] / 2 / r))
        gaps.append((f["angle"] - half, f["angle"] + half))
        c, s = math.cos(math.radians(f["angle"])), math.sin(math.radians(f["angle"]))
        near, far, b = math.sqrt(r * r - f["b"] ** 2 / 4), f["h"], f["b"] / 2
        p = [(near, -b), (far, -b), (far, b), (near, b)]
        p = [(a * c - w * s, a * s + w * c) for a, w in p]
        out += [["L", *a, *b] for a, b in zip(p, p[1:])]
    for (_a, start), (end, _b) in zip(gaps, gaps[1:] + [(gaps[0][0] + 360, 0.0)]):
        out.append(["A", 0.0, 0.0, r, start, end - start])
    return out


def _hollow(profile):
    return any(s["inner"] for s in profile)


def _views(shape, place, profile, groups, radials, cuts):
    out = {}
    hollow = _hollow(profile) or bool(groups)
    apart = lambda a, b: abs((a - b + 180) % 360 - 180)
    if hollow:
        cut = _halves(groups, cuts, radials)
        upper, lower = _half(shape, place, cut[0], cuts), _half(shape, place, cut[1], cuts, -1)
        lines = joined(upper[0] + [_mirrored(x) for x in lower[0]])
        out["main"] = {"cut": [round(a, 5) for a in cut], "lines": lines,
                       "hatch": upper[1] + [[[x, -y] for x, y in loop] for loop in lower[1]]}
    else:
        dx, dy = place.o.dot(place.x), place.o.dot(place.y)
        out["main"] = {"cut": None, "hatch": [],
                       "lines": [_moved(x, dx, dy) for x in _seen(shape, (place.x, place.y, place.z))]}

    spots, slotted = [], any(f["kind"] == "slot" for f in cuts)
    for n, g in enumerate(radials):
        shown = [min(apart(a, b) for b in out["main"]["cut"] or (0.0,)) < EVEN for a in g["angles"]]
        if not all(shown) or slotted:
            spot = next((s for s in spots if abs(s[0] - g["xs"][0]) < 1e-3), None)
            if spot is None:
                spot = [g["xs"][0], [], []]
                spots.append(spot)
            spot[2].append(n)
    for n, f in enumerate(cuts):
        if f["kind"] != "slot":
            spot = next((s for s in spots if f["x"][0] < s[0] < f["x"][1]), None)
            if spot is None:
                spot = [round((f["x"][0] + f["x"][1]) / 2, 4), [], []]
                spots.append(spot)
            spot[1].append(n)
        elif spots and f["x"][0] < spots[0][0] < f["x"][1]:
            spots[0][1].append(n)
    slots = [f for n, f in enumerate(cuts) if f["kind"] == "slot" and not any(n in s[1] for s in spots)]
    if any(g["seen"][0] or not g["seen"][1] for g in groups):
        frame = (place.z, place.y, -place.x)
        out["left"] = {"lines": [_moved(x, place.o.dot(place.z), place.o.dot(place.y)) for x in _seen(shape, frame)]}
    elif slots:
        out["left"] = {"lines": _mouth(slots), "radius": max(f["r"] for f in slots)}
    if any(g["seen"][1] and not g["seen"][0] for g in groups):
        frame = (-place.z, place.y, place.x)
        out["right"] = {"lines": [_moved(x, -place.o.dot(place.z), place.o.dot(place.y)) for x in _seen(shape, frame)]}
    for n, (x, own, holes) in enumerate(sorted(spots)):
        lines, loops = _crossed(shape, place, x)
        lines += [line for i in holes for a in radials[i]["angles"] for line in _outline(radials[i], a)]
        out["cut%d" % n] = {"lines": lines, "hatch": loops, "x": x, "features": own, "radials": holes}
    r, u, t = (V(*v) for v in ISO)
    turn = lambda v: place.x * v.x + place.y * v.y + place.z * v.z
    out["iso"] = {"lines": _seen(shape, (turn(r), turn(u), turn(t)))}
    for v in out.values():
        v["lines"] = _rounded(v["lines"])
        if v.get("hatch"):
            v["hatch"] = _rounded(v["hatch"])
    return out


def _outline(g, angle):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    out, segs = [], g["segs"]
    for far, r, is_open in ((*segs[0]["p"], g["open"][0]), (*segs[-1]["q"], g["open"][1])):
        if is_open and abs(far) > r > NEAR:
            half = math.degrees(math.asin(r / abs(far)))
            out.append(["A", 0.0, 0.0, abs(far), angle + (180 if far < 0 else 0) - half, 2 * half])
    for a, b in zip(segs, segs[1:]):
        r = max(a["q"][1], b["p"][1])
        far = b["p"][0]
        out.append(["L", far * c - r * s, far * s + r * c, far * c + r * s, far * s - r * c])
    return out


def read(shape, stacks, side="auto", turn=0, whole=True, studs=()):
    line = axis_line(shape)
    if line is None:
        return None
    axis, foot = line
    own = [V(0, 0, 1), V(0, 1, 0), V(1, 0, 0)]
    if axis.x + axis.y + axis.z < -1e-9:
        axis = -axis
    up = next(a for a in own if abs(a.dot(axis)) < 0.9)
    up = up - axis * up.dot(axis)
    up.normalize()

    def explain(x, y):
        bb = fc_export.tight_bb(fc_export.to_view(shape, (x, y, x.cross(y))))
        place = _Place(x, y, foot, bb.XMin)
        return place, bb, _explain(shape, stacks, place, studs)
    place, bb, (profile, holes, radials, cuts, rest) = explain(axis, up)
    if rest and not whole:
        return {"rest": rest}
    length = bb.XLength
    radius = max(r for s in profile for r in (s["p"][1], s["q"][1]))
    if side == "auto":
        x = -axis if _lie(profile, _groups(holes, profile), length, radius) else axis
        if x is not axis:
            place, bb, (profile, holes, radials, cuts, rest) = explain(x, up)
        a = math.radians(_roll(_groups(holes, profile), cuts, _rings(radials), _hollow(profile)))
        y = place.y * math.sin(a) + place.z * math.cos(a)
    else:
        r, u, t = (V(*v) for v in side)
        for _k in range(int(turn) % 4):
            r, u = u, -r
        x, y = (r, u) if abs(r.dot(axis)) > 0.9 else (u, -r) if abs(u.dot(axis)) > 0.9 else (t, u)
        x = axis if x.dot(axis) > 0 else -axis
        y = y - x * y.dot(x)
        y.normalize()
    place, bb, (profile, holes, radials, cuts, rest) = explain(x, y)
    askew = [f for f in cuts if abs((f["angle"] + 45) % 90 - 45) > EVEN]
    cuts, rest = [f for f in cuts if f not in askew], sorted(rest + [i for f in askew for i in f["faces"]])
    if rest and not whole:
        return {"rest": rest}
    groups, radials = _groups(holes, profile), _rings(radials)
    vec = lambda v: [round(c, 9) + 0.0 for c in v]
    return {"frame": [vec(place.x), vec(place.y), vec(place.z)], "origin": [round(c, 6) for c in place.o],
            "length": round(bb.XLength, 5), "radius": round(radius, 5), "profile": profile, "holes": groups, "cuts": cuts,
            "radials": radials, "rest": rest, "views": _views(shape, place, profile, groups, radials, cuts),
            "faces": fc_export.surfaces(shape)}
