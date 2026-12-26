# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What is cut into a round part beside its axis: keyways, flats, keyways of a bore."""
import math

import FreeCAD as App
import Part

V = App.Vector


def _joined(all_faces, faces):
    from ..eskd import fc_export
    at = {}
    for i in faces:
        for e in all_faces[i].Edges:
            at.setdefault(fc_export._ekey(e), []).append((i, e))
    beside = {i: set() for i in faces}
    for own in at.values():
        for n, (i, e) in enumerate(own):
            for j, o in own[:n]:
                if i != j and e.isSame(o):
                    beside[i].add(j)
                    beside[j].add(i)
    left, out = list(faces), []
    while left:
        group = [left.pop(0)]
        for i in group:
            more = [j for j in left if j in beside[i]]
            group += more
            left = [j for j in left if j not in more]
        out.append(group)
    return out


def _reach(all_faces, faces, place):
    from ..eskd import fc_export
    bb = fc_export.tight_bb(fc_export.to_view(Part.makeCompound([all_faces[i] for i in faces]), (place.x, place.y, place.z)))
    start = place.o.dot(place.x)
    return [round(bb.XMin - start, 5), round(bb.XMax - start, 5)]


def _walls(all_faces, faces, place):
    rows, rest = [], []
    for i in faces:
        f = all_faces[i]
        if isinstance(f.Surface, Part.Plane):
            n = f.normalAt(0, 0)
            if abs(n.dot(place.x)) < 1e-7:
                _x, y, z = place.of(f.CenterOfMass)
                ny, nz = n.dot(place.y), n.dot(place.z)
                rows.append((round(math.degrees(math.atan2(ny, nz)), 6) % 360, ny * y + nz * z, i))
                continue
        rest.append(i)
    return rows, rest


def _apart(a, b):
    return abs((a - b + 180) % 360 - 180)


def _surface(profile, x, h, inner):
    middle = (x[0] + x[1]) / 2
    rows = [s["p"][1] for s in profile if s["kind"] == "cyl" and s["inner"] == inner and s["p"][0] - 1e-3 <= middle <= s["q"][0] + 1e-3]
    rows = [r for r in rows if (r < h if inner else r > h)]
    return (max if inner else min)(rows) if rows else None


def _end(all_faces, faces, place, x, b):
    kind = "open"
    for i in faces:
        f = all_faces[i]
        su = f.Surface
        if isinstance(su, Part.Cylinder) and abs(V(su.Axis).dot(place.x)) < 1e-7:
            cx = place.of(V(su.Center))[0]
            if abs(abs(cx - x) - su.Radius) < 1e-3:
                kind = "round" if b and abs(2 * su.Radius - b) < 1e-3 else None
        elif isinstance(su, Part.Plane) and abs(abs(f.normalAt(0, 0).dot(place.x)) - 1) < 1e-7:
            if abs(place.of(f.CenterOfMass)[0] - x) < 1e-3:
                kind = "flat"
    return kind


def _feature(all_faces, faces, place, profile):
    walls, rest = _walls(all_faces, faces, place)
    if len(walls) not in (1, 3):
        return None
    x = _reach(all_faces, faces, place)
    if len(walls) == 1 and all(isinstance(all_faces[i].Surface, Part.Plane) for i in rest):
        angle, h, _i = walls[0]
        r = _surface(profile, x, h, False)
        if h > 0 and r:
            return {"kind": "flat", "angle": angle, "x": x, "h": round(h, 5), "r": r, "faces": sorted(faces),
                    "ends": [_end(all_faces, rest, place, e, None) for e in x]}
        return None
    if len(walls) == 1:
        return None
    for angle, h, i in walls:
        sides = [w for w in walls if w[2] != i]
        if not all(abs(_apart(w[0], angle) - 90) < 1e-3 and w[1] < 0 for w in sides) or abs(sides[0][1] - sides[1][1]) > 1e-3:
            continue
        b = round(-2 * sides[0][1], 5)
        kind = "key" if h > 0 else "slot"
        r = _surface(profile, x, abs(h), kind == "slot")
        ends = [_end(all_faces, rest, place, e, b) for e in x]
        explained = [j for j in rest if isinstance(all_faces[j].Surface, (Part.Plane, Part.Cylinder))]
        if r is None or None in ends or len(explained) != len(rest) or len(rest) != sum(e != "open" for e in ends) or \
                kind == "slot" and ends != ["open", "open"]:
            return None
        return {"kind": kind, "angle": angle if h > 0 else (angle + 180) % 360, "x": x, "b": b, "h": round(abs(h), 5), "r": r,
                "ends": ends, "faces": sorted(faces)}
    return None


def find(shape, faces, place, profile):
    all_faces = shape.Faces
    out, rest = [], []
    for group in _joined(all_faces, faces):
        row = _feature(all_faces, group, place, profile)
        if row is None:
            rest += group
        else:
            out.append(row)
    return sorted(out, key=lambda f: f["x"]), rest
