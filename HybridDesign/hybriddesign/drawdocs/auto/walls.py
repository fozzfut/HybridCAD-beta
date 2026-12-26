# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The faces of a part its views show as lines."""
import math

from . import milled

ON = 0.006
SQUARE = 1e-5


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _far(p, way, k):
    return p[0] + k * way[0], p[1] + k * way[1], p[2] + k * way[2]


def _cross(a, b):
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def _reach(f, way):
    rows = [(_dot(c, way), 0.0) for c in f["corners"]]
    rows += [(_dot(c, way), r * math.sqrt(max(0.0, 1 - _dot(axis, way) ** 2))) for c, axis, r in f["circles"]]
    return min((v - r for v, r in rows), default=0.0), max((v + r for v, r in rows), default=0.0)


def _flat(f, p, toward, cut):
    n = f["n"]
    if abs(_dot(n, p) - _dot(n, f["o"])) > ON or not cut and abs(_dot(n, toward)) > SQUARE:
        return None
    along = _cross(n, toward)
    size = math.sqrt(_dot(along, along))
    if size < 1e-3:
        return None
    along = tuple(v / size for v in along)
    for way in (along, _cross(n, along)) if cut else (along,):
        lo, hi = _reach(f, way)
        if not lo - ON < _dot(p, way) < hi + ON:
            return None
    return (n, *_reach(f, toward))


def _within(turn, span, more):
    return (turn - span[0] + more) % (2 * math.pi) <= span[1] - span[0] + 2 * more


def _round(f, p, toward, cut):
    kind, c, axis, r = f["surf"], f["c"], f["axis"], f["r"]
    lean, ends_on = abs(_dot(axis, toward)), False
    if not cut:
        if kind != "Sphere" and SQUARE < lean:
            if lean < 1 - 1e-9 or kind == "Cone":
                return None
            ends_on = True
        p = _far(p, toward, _dot(c, toward) - _dot(p, toward))
    q = p[0] - c[0], p[1] - c[1], p[2] - c[2]
    h = _dot(q, axis)
    e = _far(q, axis, -h)
    d = math.sqrt(_dot(e, e))
    way = tuple(v / d for v in e) if d > 1e-9 else (0.0, 0.0, 0.0)
    out = -1 if f["inner"] else 1
    if kind == "Cylinder":
        off, v, n = d - r, h, way
    elif kind == "Cone":
        a = math.radians(f["semi"])
        v = h / math.cos(a)
        off, n = (d - r - v * math.sin(a)) * math.cos(a), _far(tuple(x * math.cos(a) for x in way), axis, -math.sin(a))
    else:
        ring = f.get("R", 0.0)
        v = math.atan2(h, d - ring)
        off, n = math.hypot(h, d - ring) - r, _far(tuple(x * math.cos(v) for x in way), axis, math.sin(v))
        middle = math.cos((f["vrange"][0] + f["vrange"][1]) / 2)
        if kind == "Toroid" and abs(middle) > 1e-6:
            out = 1 if (middle > 0) != f["inner"] else -1
    if abs(off) > ON:
        return None
    pad = ON / r
    if kind in ("Toroid", "Sphere"):
        if not _within(v, f["vrange"], pad):
            return None
    elif not ends_on and not f["vrange"][0] - ON < v < f["vrange"][1] + ON:
        return None
    if "xaxis" in f and d > ON and not _within(math.atan2(_dot(e, f["yaxis"]), _dot(e, f["xaxis"])), f["urange"], ON / d):
        return None
    deep = sorted(_dot(c, toward) + _dot(axis, toward) * v for v in f["vrange"]) if ends_on else [_dot(c, toward)] * 2
    return (tuple(out * x for x in n), *deep)


class Walls:
    def __init__(self, part):
        self.part, self._at = part, {}

    def _sight(self, view, v):
        part, shown = self.part, self.part["views"][view]
        if part.get("kind") == "milled":
            ways, base = milled.VIEWS[view], [0.0, 0.0, 0.0]
            for a, s in ways[:2]:
                base[a] = 0.0 if s > 0 else part["size"][a]
            if shown.get("at") is not None:
                base[ways[2][0]] = shown["at"]
            return (tuple(base), *(tuple(float(s * (n == a)) for n in range(3)) for a, s in ways), shown.get("at") is not None)
        (x, y, z), base = part["frame"], part["origin"]
        less = lambda way: tuple(-c for c in way)
        if view == "main":
            if not shown.get("cut"):
                return base, x, y, z, False
            a = math.radians(shown["cut"][int(v < 0)])
            up = tuple((1 if v >= 0 else -1) * (math.sin(a) * p + math.cos(a) * q) for p, q in zip(y, z))
            return base, x, up, _cross(x, up), True
        if view == "right":
            return base, less(z), y, x, False
        return _far(base, x, shown.get("x", 0.0)), z, y, less(x), view.startswith("cut")

    def at(self, view, u, v, among=None):
        base, right, up, toward, cut = self._sight(view, v)
        p, out = _far(_far(base, right, u), up, v), []
        for n in range(len(self.part["faces"])) if among is None else among:
            f = self.part["faces"][n]
            seen = _flat if f["surf"] == "Plane" else _round if f["surf"] in ("Cylinder", "Cone", "Toroid", "Sphere") else None
            found = None
            if seen and cut:
                found = seen(f, p, toward, True)
                found = found and (found[0], math.inf, math.inf)
            if seen and not found:
                found = seen(f, p, toward, False)
                if found and cut and found[1] > _dot(p, toward) - ON:
                    found = None
            if found:
                x, y = _dot(found[0], right), _dot(found[0], up)
                if math.hypot(x, y) > 1e-3:
                    out.append((-found[2], n, round(math.degrees(math.atan2(y, x)), 3) % 360))
        return [(n, deg) for _near, n, deg in sorted(out)]

    def _held(self, view, level):
        if (view, level) not in self._at:
            base, right, up, _toward, _cut = self._sight(view, 0.0)
            along, out = right if level else up, []
            zero = _dot(base, along)
            for f in self.part["faces"]:
                name = f.get("from")
                if name and f["surf"] == "Plane" and abs(abs(_dot(f["n"], along)) - 1) < SQUARE:
                    out.append((_dot(f["o"], along) - zero, name))
                elif name and f["surf"] in ("Cylinder", "Cone") and abs(_dot(f["axis"], along)) < SQUARE:
                    c = _dot(f["c"], along) - zero
                    out += [(c, name + ":0"), (c - f["r"], name + ":-"), (c + f["r"], name + ":+")]
            self._at[view, level] = out
        return self._at[view, level]

    def names(self, item):
        faces, view = self.part["faces"], item["view"]
        if "ends" in item:
            out = [sorted({name for c, name in self._held(view, item["level"]) if abs(c - e["c"]) < ON}) for e in item["ends"]]
        else:
            own = list(item.get("faces") or ()) + [n for h in item.get("holes") or () for n in self.part["holes"][h]["faces"]]
            out = [[n] for n in own] if item["kind"] == "len" and len(own) == 2 else [own]
            out = [sorted({faces[n].get("from") or "" for n in row} - {""}) for row in out]
        return out if out and all(out) else None
