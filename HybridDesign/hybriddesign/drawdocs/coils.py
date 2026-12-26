# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Threads that are modelled as what they are, turn by turn."""
import math
import time

import FreeCAD as App
import numpy as np
import Part

V = App.Vector
PLAIN = (Part.Plane, Part.Cylinder, Part.Cone, Part.Sphere, Part.Toroid)
EVEN = 0.01
NET = 9
LIMIT = 20.0


def _beside(faces):
    at = {}
    for n, f in enumerate(faces):
        for e in f.Edges:
            at.setdefault(e.hashCode(), []).append((e, n))
    out = [[] for _f in faces]
    for n, f in enumerate(faces):
        for e in f.Edges:
            out[n] += [(e, m) for o, m in at[e.hashCode()] if m != n and o.isSame(e)]
    return out


def _groups(faces, beside):
    left, out = {n for n, f in enumerate(faces) if not isinstance(f.Surface, PLAIN)}, []
    while left:
        own, more = set(), [left.pop()]
        while more:
            n = more.pop()
            own.add(n)
            near = {m for _e, m in beside[n]} & left
            left -= near
            more += near
        out.append(own)
    return out


def _axes(faces, numbers):
    out = []
    for n in numbers:
        su = faces[n].Surface
        if isinstance(su, (Part.Cylinder, Part.Cone)):
            a = V(su.Axis).normalize()
            c = V(su.Center if isinstance(su, Part.Cylinder) else su.Apex)
            if not any(abs(a.dot(b)) > 1 - 1e-9 and (c - d).cross(b).Length < 1e-4 for b, d in out):
                out.append((a, c))
    return out


def _about(face, a, c):
    u0, u1, v0, v1 = face.ParameterRange
    p = np.array([[tuple(face.valueAt(u, v)) for v in np.linspace(v0, v1, NET)] for u in np.linspace(u0, u1, NET)]) - np.array(tuple(c))
    axis = np.array(tuple(a))
    x = np.cross(axis, (0.0, 0.0, 1.0) if abs(a.z) < 0.9 else (1.0, 0.0, 0.0))
    x /= np.linalg.norm(x)
    t = p @ axis
    q = p - t[..., None] * axis
    return t, np.linalg.norm(q, axis=2), np.unwrap(np.unwrap(np.arctan2(q @ np.cross(axis, x), q @ x), axis=0), axis=1)


def _screw(face, a, c):
    t, r, turn = _about(face, a, c)
    for one, other in ((0, 1), (1, 0)):
        wide = np.ptp(turn, axis=one)
        if wide.min() < 0.02 or np.ptp(r, axis=one).max() > 0.02 + 1e-3 * r.max():
            continue
        climb = np.ptp(t, axis=one) / wide * np.sign((np.take(t, -1, one) - np.take(t, 0, one)) * (np.take(turn, -1, one) - np.take(turn, 0, one)))
        way = float(np.median(climb))
        flat = t - way * turn
        if abs(way) < 1e-6 or np.ptp(flat, axis=one).max() > 0.02 + EVEN * abs(way):
            continue
        rows = flat.mean(axis=one), r.mean(axis=one)
        return way, [(abs(rows[0][k + 1] - rows[0][k]), abs(rows[1][k + 1] - rows[1][k])) for k in range(NET - 1)], (r.min(), r.max())
    return None


def _thread(faces, beside, own):
    around = {m for n in own for _e, m in beside[n]} - own
    for a, c in _axes(faces, around) or _axes(faces, range(len(faces))):
        if _screw(faces[min(own)], a, c) is None and _screw(faces[max(own)], a, c) is None:
            continue
        rows = [row for row in (_screw(faces[n], a, c) for n in own) if row]
        if len(rows) < 0.7 * len(own):
            continue
        way = float(np.median([row[0] for row in rows]))
        if any(abs(row[0] - way) > EVEN * abs(way) for row in rows):
            continue
        pitch = abs(way) * 2 * math.pi
        low, high = min(row[2][0] for row in rows), max(row[2][1] for row in rows)
        if not 0.05 * pitch < high - low < 2 * pitch:
            continue
        ends = 0.05 * pitch + 0.01
        walls = [m for m in around if isinstance(faces[m].Surface, Part.Cylinder) and _same(faces[m].Surface, a, c)
                 and low - ends < faces[m].Surface.Radius < high + ends]
        out = _out(faces, walls or own, a, c)
        crest, root = (round(float(r), 4) for r in ((high, low) if out else (low, high)))
        core = [m for m in walls if abs(faces[m].Surface.Radius - root) < 0.1 * (high - low)]
        for m in walls:
            crest, root = (crest, faces[m].Surface.Radius) if m in core else (faces[m].Surface.Radius, root)
        flanks = sorted((math.degrees(math.atan2(along, away)), away) for row in rows for along, away in row[1] if away > 1e-6)
        half, flank = sum(away for _deg, away in flanks) / 2, 0.0
        for deg, away in flanks:
            flank, half = deg if half > 0 else flank, half - away

        stops = {m for m in around if not isinstance(faces[m].Surface, (Part.Cylinder, Part.Cone)) and faces[m].Area < 2 * pitch * (high - low) and sum(
            o in own for _e, o in beside[m]) >= 2}
        ts = [v.Point.sub(c).dot(a) for n in own for v in faces[n].Vertexes]
        th = {"a": list(a), "c": list(c), "inner": not out, "pitch": pitch, "left": bool(way < 0), "crest": crest, "root": root,
              "flank": flank, "coil": [min(ts), max(ts)], "faces": own | stops, "stops": [[(v.Point - c).dot(a) for v in faces[m].Vertexes] for m in stops]}
        th["outline"], th["across"] = _outline(faces, beside, around - stops, th)
        if core and len(core) == len(walls):
            of_core = lambda row: abs(row[1] - root) + abs(row[3] - root) < 1e-6
            th["outline"] = sorted([row for row in th["outline"] if not of_core(row)] + [
                (lo, r, hi, r) for row in th["outline"] if of_core(row) for lo, hi, r in (
                    (row[0], min(row[2], min(ts)), root), (max(row[0], min(ts)), min(row[2], max(ts)), crest), (max(row[0], max(ts)), row[2], root)) if hi - lo > 1e-6])
        return th
    return None


def _joined(faces, beside, threads):
    out = []
    for th in sorted(threads, key=lambda th: th["coil"][0]):
        a, c = V(*th["a"]), V(*th["c"])
        for n, o in enumerate(out):
            b, d = V(*o["a"]), V(*o["c"])
            if o["inner"] != th["inner"] or o["left"] != th["left"] or abs(o["pitch"] - th["pitch"]) > EVEN * th["pitch"] or abs(
                    o["crest"] - th["crest"]) > 0.05 * th["pitch"] or abs(a.dot(b)) < 1 - 1e-9 or (c - d).cross(b).Length > 1e-4:
                continue
            lo, hi = sorted((c + a * t - d).dot(b) for t in th["coil"])
            if max(lo, o["coil"][0]) - min(hi, o["coil"][1]) < 2 * th["pitch"]:
                out[n] = _thread(faces, beside, {m for m in o["faces"] | th["faces"] if not isinstance(faces[m].Surface, PLAIN)}) or o
                break
        else:
            out.append(th)
    return out


def _outline(faces, beside, around, th):
    a, c, rows, across = V(*th["a"]), V(*th["c"]), [], set()
    (t0, t1), edge = th["coil"], 0.05 * th["pitch"]
    rim = th["crest"] + edge * (-1 if th["inner"] else 1)
    along = lambda p: (p - c).dot(a)
    coaxial = lambda m: isinstance(faces[m].Surface, (Part.Cylinder, Part.Cone)) and _same(faces[m].Surface, a, c)
    round_it = {m for m in around if coaxial(m)}
    near = around | {o for m in round_it for _e, o in beside[m]} - th["faces"]
    ends = {m for m in near if isinstance(faces[m].Surface, Part.Plane) and abs(V(faces[m].Surface.Axis).normalize().dot(a)) > 1 - 1e-9 and not (
        t0 + edge < along(faces[m].Surface.Position) < t1 - edge)}
    for m in ends:
        at = along(faces[m].Surface.Position)
        way = 1 if at > (t0 + t1) / 2 else -1
        if faces[m].normalAt(0, 0).dot(a) * way < 0:
            lo, hi = sorted((at, at + way))
            rows.append((lo, rim, hi, rim))
        else:
            near = near | {o for _e, o in beside[m] if coaxial(o)}
    for m in near - ends:
        if coaxial(m):
            if m in round_it or _out(faces, [m], a, c) != th["inner"]:
                _u0, _u1, v0, v1 = faces[m].ParameterRange
                two = [(along(p), (p - c).cross(a).Length) for p in (faces[m].Surface.value(0, v0), faces[m].Surface.value(0, v1))]
                rows.append((*min(two), *max(two)))
        else:
            reach = [along(v.Point) for v in faces[m].Vertexes] or [t0, t1]
            if max(reach) > t0 + 1e-6 and min(reach) < t1 - 1e-6:
                across.add(m)
    out = []
    for t0, r0, t1, r1 in sorted(rows):
        off = lambda o, t, r: abs((o[1] - r) * (t1 - t0) - (r1 - r0) * (o[0] - t)) + abs((o[3] - r) * (t1 - t0) - (r1 - r0) * (o[2] - t))
        o = next((o for o in out if t0 < o[2] + 1e-6 and off(o, t0, r0) < 1e-5), None)
        if o is None:
            out.append([t0, r0, t1, r1])
        elif t1 > o[2]:
            o[2], o[3] = t1, r1
    at, open_ = th["coil"][0], []
    for o in sorted(out) + [[th["coil"][1], 0.0, math.inf, 0.0]]:
        if o[0] - at > 1e-6:
            open_.append([at, th["crest"], o[0], th["crest"]])
        at = max(at, o[2])
    for o in open_:
        near = [n for n in out if abs(n[1] - o[1]) + abs(n[3] - o[1]) < 1e-6 and (abs(n[2] - o[0]) < 1e-6 or abs(n[0] - o[2]) < 1e-6)]
        out = [n for n in out if n not in near] + [[min(n[0] for n in near + [o]), o[1], max(n[2] for n in near + [o]), o[1]]]
    return [tuple(o) for o in sorted(out)], across


def _same(su, a, c):
    return abs(V(su.Axis).normalize().dot(a)) > 1 - 1e-9 and (V(su.Apex if isinstance(su, Part.Cone) else su.Center) - c).cross(a).Length < 1e-4


def _out(faces, numbers, a, c):
    total = 0.0
    for n in numbers:
        f = faces[n]
        u0, u1, v0, v1 = f.ParameterRange
        at = (u0 + u1) / 2, (v0 + v1) / 2
        p = f.valueAt(*at) - c
        total += (p - a * p.dot(a)).normalize().dot(f.normalAt(*at)) * f.Area
    return total > 0


def _span(th):
    ends = [(min(t) + max(t)) / 2 for t in th["stops"] if t]
    own, out = [row for row in th["outline"] if abs(row[1] - th["crest"]) + abs(row[3] - th["crest"]) < 1e-6], []
    for at, way in zip(th["coil"], (-1, 1)):
        beyond = [row[1 + way] for row in own if row[0] - 1e-6 < at + way * 0.1 * th["pitch"] < row[2] + 1e-6]
        if beyond:
            at = min((t for t in ends if 0 <= (at - t) * way < th["pitch"]), key=lambda t: (at - t) * way, default=at - way * 0.4 * th["pitch"])
            at = beyond[0] if abs(beyond[0] - at) < 0.5 * th["pitch"] else at
        out.append(at)
    return out


def _starts(faces, th):
    a, c, r = V(*th["a"]), V(*th["c"]), (th["crest"] + th["root"]) / 2
    x = a.cross(V(0, 0, 1) if abs(a.z) < 0.9 else V(1, 0, 0)).normalize()
    y, coils, (t0, t1), best = a.cross(x), Part.makeCompound([faces[n] for n in th["faces"]]), th["coil"], []
    for turn in (0.3, 1.9, 3.5, 5.1):
        foot = c + (x * math.cos(turn) + y * math.sin(turn)) * r
        ts = sorted((v.Point - foot).dot(a) for v in coils.section(Part.makeLine(foot + a * (t0 - 1), foot + a * (t1 + 1))).Vertexes)
        best = max(best, [q - p for p, q in zip(ts, ts[2:])], key=len)
        if len(best) > 3 and len(best) > 1.5 * (t1 - t0) / th["pitch"]:
            break
    if len(best) < 2:
        return 0
    step = float(np.median(best))
    n = round(th["pitch"] / step)
    return n if n and abs(th["pitch"] - n * step) < 2 * EVEN * th["pitch"] else None


def _cut(a, c, points):
    x = a.cross(V(0, 0, 1) if abs(a.z) < 0.9 else V(1, 0, 0)).normalize()
    return Part.Face(Part.makePolygon([c + a * t + x * r for t, r in points + points[:1]])).revolve(c, a, 360)


def _bodies(faces, beside, th, cones):
    a, c, off, out, rows = V(*th["a"]), V(*th["c"]), 0.05 * th["pitch"], -1 if th["inner"] else 1, th["outline"]
    own = [row for row in rows if abs(row[1] - row[3]) > 1e-6 and row[0] < th["coil"][1] and row[2] > th["coil"][0]] if cones else []
    lo, hi = min([th["coil"][0]] + [row[0] for row in own]) - off, max([th["coil"][1]] + [row[2] for row in own]) + off
    deep = (max if th["inner"] else min)([r for row in own for r in (row[1], row[3])] + [th["root"]]) - out * off
    tube = _cut(a, c, [(lo, deep), (hi, deep), (hi, th["crest"] + out * off), (lo, th["crest"] + out * off)])
    chains = []
    for a0, r0, a1, r1 in rows:
        ends = [(t, r0 + (r1 - r0) * (t - a0) / ((a1 - a0) or 1.0)) for t in (max(a0, lo), min(a1, hi))]
        beyond = [(r - deep) * out < 1e-6 for _t, r in ends]
        if ends[1][0] - ends[0][0] < 1e-6 or all(beyond):
            continue
        if any(beyond):
            ends[beyond.index(True)] = (a0 + (deep - r0) * (a1 - a0) / (r1 - r0), deep)
        if chains and abs(chains[-1][-1][0] - ends[0][0]) < 1e-6:
            chains[-1] += ends[abs(chains[-1][-1][1] - ends[0][1]) < 1e-6:]
        else:
            chains.append(ends)
    back, void = [], []
    for chain in chains:
        ring = _cut(a, c, [q for q in [(chain[0][0], deep)] * (abs(chain[0][1] - deep) > 1e-6) + chain + [(chain[-1][0], deep)] * (abs(chain[-1][1] - deep) > 1e-6)])
        whole, none = _pieces(faces, beside, th, ring) if th["across"] else ([ring], [])
        back += whole
        void += none
    return tube, back, void


def _pieces(faces, beside, th, ring):
    size, middle, sheets = ring.BoundBox.DiagonalLength, ring.BoundBox.Center, []
    for f in (faces[m] for m in th["across"]):
        su = f.Surface
        n = V(su.Axis).normalize() if isinstance(su, (Part.Plane, Part.Cylinder)) else None
        if isinstance(su, Part.Plane):
            foot, u = middle - n * (middle - su.Position).dot(n), n.cross(V(0, 0, 1) if abs(n.z) < 0.9 else V(1, 0, 0)).normalize()
            v = n.cross(u)
            sheets.append(Part.Face(Part.makePolygon([foot + (u * i + v * j) * size for i, j in ((1, 1), (-1, 1), (-1, -1), (1, -1), (1, 1))])))
        elif isinstance(su, Part.Cylinder):
            foot = V(su.Center) + n * (middle - V(su.Center)).dot(n)
            sheets.append(max(Part.makeCylinder(su.Radius, 2 * size, foot - n * size, n).Faces, key=lambda g: isinstance(g.Surface, Part.Cylinder)))
        else:
            sheets.append(f)
    edges = {e.hashCode(): e for n in th["faces"] for e, m in beside[n] if m not in th["across"]}.values()
    points = [e.valueAt(u) for e in edges for u in np.linspace(*e.ParameterRange, 26)[1:-1]]
    np.random.default_rng(1).shuffle(points)
    out = [], []
    for piece in ring.generalFuse(sheets)[0].Solids:
        box = piece.BoundBox
        out[not any(box.isInside(p) and piece.isInside(p, 1e-4, False) for p in points)].append(piece)
    return out


def _filled(made, th, void):
    a, c = V(*th["a"]), V(*th["c"])
    x = a.cross(V(0, 0, 1) if abs(a.z) < 0.9 else V(1, 0, 0)).normalize()
    y, off, way = a.cross(x), 0.02 * th["pitch"], -1 if th["inner"] else 1
    for t0, r0, t1, r1 in th["outline"]:
        lo, hi = max(t0, th["coil"][0]), min(t1, th["coil"][1])
        for t in (lo + (hi - lo) * k / 4 for k in (1, 2, 3)) if hi - lo > 4 * off else ():
            r = r0 + (r1 - r0) * (t - t0) / (t1 - t0)
            for turn in range(5):
                ray = x * math.cos(turn * 1.1) + y * math.sin(turn * 1.1)
                beyond, own = (c + a * t + ray * (r + side * way * off) for side in (1, -1))
                if made.isInside(beyond, 1e-6, False) or not made.isInside(own, 1e-6, False) and not any(p.isInside(own, 1e-6, True) for p in void):
                    return False
    return True


def _without(shape, faces, beside, threads):
    for cones in (True, False) if any(row[1] != row[3] for th in threads for row in th["outline"]) else (False,):
        try:
            tubes, back, void = zip(*(_bodies(faces, beside, th, cones) for th in threads))
            core = shape.cut(list(tubes))
            rings = [b for own in back for b in own]
            made = core.fuse(rings).removeSplitter()
            made = made.Solids[0] if made.ShapeType == "Compound" and len(made.Solids) == 1 else made
            size = sum(b.Volume for b in rings)
            if len(made.Solids) == len(shape.Solids) and abs(made.Volume - core.Volume - size) < 1e-3 * size and made.isValid() and all(
                    _filled(made, th, own) for th, own in zip(threads, void)):
                return made
        except Exception:
            continue
    return None


def smooth(shape):
    faces, until = shape.Faces, time.monotonic() + LIMIT
    if all(isinstance(f.Surface, PLAIN) for f in faces):
        return shape, []
    beside = _beside(faces)
    found = _joined(faces, beside, [th for th in (_thread(faces, beside, own) for own in _groups(faces, beside)) if th])
    made, done = _without(shape, faces, beside, found) if found else None, found
    if made is None:
        made, done = shape, []
        for th in found if len(found) > 1 else ():
            less = _without(made, faces, beside, [th]) if time.monotonic() < until else None
            if less:
                made, done = less, done + [th]
    out, known = [], {}
    for th in done:
        like = tuple(round(v, 3) for v in (th["pitch"], th["crest"], th["root"], th["coil"][1] - th["coil"][0]))
        starts = known[like] = known[like] if like in known else _starts(faces, th)
        out.append(dict({k: th[k] for k in ("a", "c", "inner", "pitch", "left", "crest", "root", "flank")}, span=_span(th), starts=starts or 1, sure=starts is not None))
    return made, out
