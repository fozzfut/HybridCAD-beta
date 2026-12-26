# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What an engineer puts on a sheet himself: notes and signs of roughness."""
import math
import re

import numpy as np

from ..standards import Typed, current
from . import details, ink, layout, marks, place, walls

NEAR = 0.05
SHELVED = ("leader", "across", "gap")
SLIDE = 4.0
BEYOND = 40.0
REACHES = (7, 10, 14, 19, 26, 36, 50, 70)
TURNS = (0, 15, -15, 30, -30, 45, -45, 60, -60, 75, -75, 105, -105, 135, -135, 165, -165)
LED = 10.0
UNREAD = 60.0
ALIKE = 0.12
VALUE = re.compile(r"^(Ra|Rz|Rmax|Rq|RSm|Sm|S)\s*(\d+(?:[.,]\d+)?)$")
ROW = (1.0, 1.25, 1.6, 2.0, 2.5, 3.2, 4.0, 5.0, 6.3, 8.0)


def rough_value(text):
    text = " ".join(text.split())
    found = re.match(r"^(ra|rz|rmax|rq|rsm|sm|s)?\s*(\d+(?:[.,]\d+)?)$", text, re.I)
    if not found:
        return text
    names = {n.lower(): n for n in ("Ra", "Rz", "Rmax", "Rq", "RSm", "Sm", "S")}
    return "%s %s" % (names[(found.group(1) or "Ra").lower()], found.group(2).replace(".", ","))


def words(thing):
    return thing["text"][0] if thing["kind"] == "note" else thing.get("value") or thing.get("more") or "√"


def order(things):
    return sorted(things, key=lambda ident: int(ident.rpartition(":")[2]))


def _detail(b):
    return getattr(b, "detail", None)


def _turn(b):
    return (_detail(b) or {}).get("turn") or 0.0


def on_view(b, q):
    x, y, d = q[0] / b.k, q[1] / b.k, _detail(b)
    return details.turned((x + d["box"][0], y + d["box"][1]), d, True) if d else (x, y)


def on_paper(b, p):
    d = _detail(b)
    x, y = details.turned(p, d) if d else p
    return ((x - d["box"][0]) * b.k, (y - d["box"][1]) * b.k) if d else (x * b.k, y * b.k)


def _shown(b, p):
    x, y = details.turned(p, _detail(b))
    x0, y0, x1, y1 = _detail(b)["box"]
    return x0 - 1e-6 < x < x1 + 1e-6 and y0 - 1e-6 < y < y1 + 1e-6


def _nearest(line, q):
    if line[0] == "A":
        cx, cy, r, a, sweep = line[1:]
        a, sweep = (a, sweep) if sweep >= 0 else (a + sweep, -sweep)
        turn = (math.degrees(math.atan2(q[1] - cy, q[0] - cx)) - a) % 360
        if turn > sweep:
            turn = 0.0 if 360 - turn < turn - sweep else sweep
        t = math.radians(a + turn)
        p = cx + r * math.cos(t), cy + r * math.sin(t)
        return math.dist(p, q), p, a + turn + 90
    best = None
    for (x1, y1), (x2, y2) in place.chords(line):
        dx, dy = x2 - x1, y2 - y1
        size = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((q[0] - x1) * dx + (q[1] - y1) * dy) / size)) if size > 1e-12 else 0.0
        p = x1 + t * dx, y1 + t * dy
        far = math.dist(p, q)
        if best is None or far < best[0]:
            best = far, p, math.degrees(math.atan2(dy, dx))
    return best


def _middle(line):
    if line[0] == "A":
        cx, cy, r, a, sweep = line[1:]
        t = math.radians(a + 0.47 * sweep)
        return (cx + r * math.cos(t), cy + r * math.sin(t)), a + 0.47 * sweep + 90
    pieces = place.chords(line)
    (x1, y1), (x2, y2) = pieces[len(pieces) // 2]
    return (x1 + 0.47 * (x2 - x1), y1 + 0.47 * (y2 - y1)), math.degrees(math.atan2(y2 - y1, x2 - x1))


def _square(deg, along):
    return abs(math.cos(math.radians(deg - along))) < NEAR


def _off(a, b):
    return abs((a - b + 180) % 360 - 180)


def upright(deg):
    return -0.5 < (deg % 360) - 30 < 150.5


def _in(loops, x, y):
    return sum((y1 <= y) != (y2 <= y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1) for loop in loops
               for (x1, y1), (x2, y2) in zip(loop, loop[1:] + loop[:1])) % 2 == 1


def _surface(part, n):
    f, frame, start = part["faces"][n], part["frame"], part["origin"]
    if part.get("kind") == "milled":
        way = lambda v: [sum(v[k] * frame[k][a] for k in range(3)) for a in range(3)]
        point = lambda p: way([p[k] + start[k] for k in range(3)])
    else:
        way = point = list
    if f["surf"] == "Plane":
        out = way(f["n"])
        return ["Plane", *out, sum(a * b for a, b in zip(out, point(f["o"])))]
    if f["surf"] not in ("Cylinder", "Cone", "Toroid", "Sphere"):
        return [f["surf"]]
    axis, c = way(f["axis"]), point(f["c"])
    if max(axis, key=abs) < 0:
        axis = [-v for v in axis]
    if f["surf"] in ("Cylinder", "Cone"):
        along = sum(a * b for a, b in zip(axis, c))
        c = [v - along * a for v, a in zip(c, axis)]
    more = [f["r"]] if f["surf"] in ("Cylinder", "Sphere") else [f["r"], f.get("R", 0.0)] if f["surf"] == "Toroid" else [f["semi"]]
    return [f["surf"], bool(f["inner"]), *([] if f["surf"] == "Sphere" else axis), *c, *more]


def _one(a, b):
    return len(a) == len(b) and len(a) > 1 and all(x == y if isinstance(x, (str, bool)) else abs(x - y) < 1e-3 for x, y in zip(a, b))


def _ends(line):
    if line[0] == "L":
        return sorted([(line[1], line[2]), (line[3], line[4])]), []
    if line[0] == "A":
        return [(line[1], line[2])], [line[3]]
    pts = [tuple(p) for p in line[1]]
    return [pts[0], pts[-1]], []


def _apart(line, image, other, now):
    if line[0] != other[0]:
        return None
    (pts, sizes), (new, others) = _ends(line), _ends(other)
    if line[0] == "L" and not _off(*(2 * math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) for p, q in (pts, new))) < 6:
        return None
    wide = max(now[2] - now[0], now[3] - now[1], 1e-6)
    off = [abs(a - b) for a, b in zip(sizes, others)]
    for p, q in zip(pts, new):
        for n in (0, 1):
            lo, hi, low, high = image[n], image[n + 2], now[n], now[n + 2]
            share = (p[n] - lo) / ((hi - lo) or 1.0) - (q[n] - low) / ((high - low) or 1.0)
            off.append(min(abs(p[n] - lo - q[n] + low), abs(hi - p[n] - high + q[n]), abs(share) * (high - low)))
    return None if sizes and off[0] > 0.05 and max(off[1:]) > 0.5 else sum(off) / len(off) / wide


def _again(on, line):
    if line[0] == "A" and on["line"][0] == "A":
        a, sweep, b, wide = *on["line"][4:], *line[4:]
        t = math.degrees(math.atan2(on["p"][1] - on["line"][2], on["p"][0] - on["line"][1]))
        if abs(wide) < 359.9:
            share = min(max((t - a) % 360 / sweep if sweep > 0 else (a - t) % 360 / -sweep, 0.0), 1.0)
            t = b + (share if (sweep > 0) == (wide > 0) else 1 - share) * wide
        return [line[1] + line[3] * math.cos(math.radians(t)), line[2] + line[3] * math.sin(math.radians(t))]
    old, new = (_ends(o)[0] if o[0] == "L" else [p for piece in place.chords(o)[:1] for p in piece[:1]] + [q for _p, q in place.chords(o)] for o in (on["line"], line))
    if math.dist(old[0], new[0]) + math.dist(old[-1], new[-1]) > math.dist(old[0], new[-1]) + math.dist(old[-1], new[0]):
        new = new[::-1]
    way, share, near = 0.0, 0.5, None
    for p, q in zip(old, old[1:]):
        off, at, _deg = _nearest(["L", *p, *q], on["p"])
        if near is None or off < near:
            near, share = off, way + math.dist(p, at)
        way += math.dist(p, q)
    rest = share / (way or 1.0) * sum(map(math.dist, new, new[1:]))
    for p, q in zip(new, new[1:]):
        size = math.dist(p, q)
        if rest <= size + 1e-9:
            return [u + rest / (size or 1.0) * (v - u) for u, v in zip(p, q)]
        rest -= size
    return list(new[-1])


class Own:
    def __init__(self, chosen, part=None):
        self.chosen, self.blocks, self.part = chosen, chosen["blocks"], part
        self.room = place.field(chosen["format"], 0)[0]
        self.walls = walls.Walls(part) if part else None
        self._about, self._pieces, self._thin, self._views = {}, {}, {}, {}

    def _whole(self, view):
        return next((n for n, b in enumerate(self.blocks) if b.view == view and not _detail(b)), None)

    def callout(self, ident):
        return next(((n, m) for n, b in enumerate(self.blocks) for item, m in b.marks if item["id"] == ident), None)

    def at(self, thing):
        on, n = thing["on"], None
        if thing.get("detail"):
            n = next((n for n, b in enumerate(self.blocks) if b.view == thing["view"] and _detail(b) and _shown(b, on["p"])), None)
        n = self._whole(thing["view"]) if n is None else n
        if n is None:
            return None
        tip = on_paper(self.blocks[n], on["p"])
        if not on.get("past"):
            return n, tip, None
        rest = on_paper(self.blocks[n], max(((x, y) for (x, y) in _ends(on["line"])[0]), key=lambda e: math.dist(e, on["p"])))
        far = math.dist(rest, tip) or 1.0
        return n, tuple(t + (t - r) / far * on["past"] for t, r in zip(tip, rest)), tip

    def put(self, ident, thing):
        found = None if thing.get("waits") else self.mark(thing)
        if found is None:
            return False
        b = self.blocks[found[0]]
        b.marks.append(({"id": ident, "kind": "own", "view": b.view, "words": words(thing)}, found[1]))
        self._about, self._thin = {}, {}
        return True

    def way(self, thing, n):
        way = thing["on"].get("way")
        return None if way is None else (way + _turn(self.blocks[n])) % 360

    def mark(self, thing, instead=None):
        rough, stands = thing["kind"] == "rough", thing.get("stands")
        signed = dict(value=Typed(thing.get("value") or ""), how=thing.get("how") or "", more=Typed(thing.get("more") or ""))
        if "mark" in thing["on"]:
            found, ident = self.callout(thing["on"]["mark"]), thing["on"]["mark"]
            if not found or found[1]["make"][0] not in SHELVED:
                return None
            line, shelf = (instead or {}).get(ident, found[1])["lines"][:2]
            way = 1 if abs(shelf[2] - line[2]) > abs(shelf[0] - line[2]) else -1
            return found[0], marks.rough(None, knee=(shelf[2 if way > 0 else 0], shelf[1]), way=way, **signed)
        found = self.at(thing)
        if found is None:
            return None
        n, tip, foot = found
        way, knee = self.way(thing, n), stands and (tip[0] + stands[0], tip[1] + stands[1])
        if rough:
            turn = 0.0 if way is None else round((way - 90 + 180) % 360 - 180, 3)
            return n, marks.rough(tip, turn=turn, foot=foot, knee=knee, way=stands and stands[2], dot=way is None, **signed)
        rows = [Typed(t) for t in thing["text"]]
        if not stands:
            return n, marks.text(*tip, rows)
        return n, marks.leader(tip, knee, rows[0], stands[2], way is not None, more=rows[1:], dot=way is None)

    def about(self, n):
        if n not in self._about:
            self._about[n] = place.about(self.chosen, n)
        return self._about[n]

    def thin(self, n):
        if n not in self._thin:
            rows = [piece for line in self.blocks[n].thin for piece in place.chords(line)]
            for b, (x, y) in ((b, at) for m, (b, at) in enumerate(zip(self.blocks, self.chosen["at"])) if m != n):
                x, y = x - self.chosen["at"][n][0], y - self.chosen["at"][n][1]
                rows += [((s[0] + x, s[1] + y), (s[2] + x, s[3] + y)) for _i, m in b.marks for s in marks.every(m)]
            self._thin[n] = ink.Ink(rows)
        return self._thin[n]

    def clear(self, thing, but=None):
        found = self.mark(thing)
        if not found:
            return False
        n, mark = found
        b, way = self.blocks[n], self.way(thing, n) if "mark" not in thing["on"] else None
        if thing["kind"] == "rough" and not thing.get("stands") and way is not None and not upright(way):
            return False
        return (place.inside(marks.moved(mark, *self.chosen["at"][n]), self.room)
                and not any(place.boxes_overlap(q, o, 0.5) for q in mark["boxes"] for o in self.about(n))
                and not any(place.seg_hits_box(s[:2], s[2:], o) for s in marks.every(mark) for o in self.about(n))
                and not any(lines.hits(place._grown(q, 0.25)) for q in mark["boxes"] for lines in (b.grid, self.thin(n)))
                and not any(place.clash(mark, o) for _i, o in b.marks if o is not but))

    def _covers(self, n, x, y):
        if n not in self._pieces:
            self._pieces[n] = np.array([(*p, *q) for line in self.blocks[n].lines for p, q in place.chords(line)]).reshape(-1, 4)
        rows = self._pieces[n]
        for a, u, v in ((0, x, y), (1, y, x)):
            own = rows[(rows[:, 1 - a] <= v) != (rows[:, 3 - a] <= v)]
            at = own[:, a] + (v - own[:, 1 - a]) * (own[:, 2 + a] - own[:, a]) / (own[:, 3 - a] - own[:, 1 - a])
            if not (at < u).any() or not (at > u).any():
                return False
        return True

    def _view(self, n):
        b = self.blocks[n]
        if isinstance(b, layout.View):
            return b
        if n not in self._views:
            self._views[n] = layout.View(b.view, 1.0, ())
            vars(self._views[n]).update({k: getattr(b, k) for k in ("k", "lines", "thin", "axes", "rings", "hatch", "grid", "marks")})
        return self._views[n]

    def _cost(self, n, mark, but, limit=math.inf):
        if not place.inside(marks.moved(mark, *self.chosen["at"][n]), self.room):
            return None
        b, rows = self.blocks[n], mark["boxes"]
        c = 100 * sum(place.boxes_overlap(q, o, 0.5) for q in rows for o in self.about(n)) + 30 * sum(self.thin(n).hits(place._grown(q, place.CLEAR)) for q in rows)
        c += 60 * sum(place.seg_hits_box(s[:2], s[2:], o) for s in marks.every(mark) for o in self.about(n))
        if rows:
            x, y = (rows[0][0] + rows[-1][2]) / 2, (rows[0][1] + rows[-1][3]) / 2
            c += b.crowd * self._covers(n, x, y) + 6 * bool(b.hatch and _in(b.hatch, x, y))
        return c if c >= limit else c + self._view(n).cost(mark, but, limit - c)

    def _leaders(self, thing, n):
        b, tip, way = self.blocks[n], self.at(thing)[1], self.way(thing, n)
        if way is None:
            x0, y0, x1, y1 = b.image()
            way = math.degrees(math.atan2(tip[1] - (y0 + y1) / 2, tip[0] - (x0 + x1) / 2))
        out = []
        for turn in TURNS:
            deg = way + turn
            if abs(math.sin(math.radians(deg))) < 0.2 and thing["on"].get("way") is None:
                continue
            c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
            for reach in REACHES:
                for side in (1, -1) if abs(c) < 0.5 else (1 if c > 0 else -1,):
                    out.append(([reach * c, reach * s, side], 0.12 * reach + abs(turn) / 25 + 0.5 * (side < 0)))
        return out

    def _along(self, thing, n):
        yield thing["on"], 0.0
        on, k = thing["on"], self.blocks[n].k
        if not on.get("line") or on["line"][0] == "P" or on.get("past"):
            return
        for far in (5, -5, 10, -10, 16, -16, 24, -24, 34, -34):
            if on["line"][0] == "L":
                (x1, y1), (x2, y2) = _ends(on["line"])[0]
                size = math.dist((x1, y1), (x2, y2)) or 1.0
                p = [on["p"][0] + far / k * (x2 - x1) / size, on["p"][1] + far / k * (y2 - y1) / size]
            else:
                cx, cy, r = on["line"][1:4]
                t = math.atan2(on["p"][1] - cy, on["p"][0] - cx) + far / k / r
                p = [cx + r * math.cos(t), cy + r * math.sin(t)]
            if _nearest(on["line"], p)[0] < 1e-6:
                yield self._turned(on, p), 0.06 * abs(far)

    @staticmethod
    def _turned(on, p):
        way = on["way"]
        if on["line"][0] == "A":
            way += math.degrees(math.atan2(p[1] - on["line"][2], p[0] - on["line"][1]) - math.atan2(on["p"][1] - on["line"][2], on["p"][0] - on["line"][1]))
        return dict({k: v for k, v in on.items() if k != "past"}, p=[round(v, 6) for v in p], way=round(way % 360, 3))

    def best(self, thing, slide=True, but=None):
        if "mark" in thing["on"]:
            return thing if self.clear(thing, but) else self._beside_callout(thing, but)
        found = self.at(thing)
        if found is None:
            return None
        n, best, rows = found[0], None, []
        way, rough, line = self.way(thing, n), thing["kind"] == "rough", thing["on"].get("line")
        if rough and line and upright(way):
            rows = [(dict(thing, on=on, stands=None), against) for on, against in (self._along(thing, n) if slide else [(thing["on"], 0.0)])]
        if thing["on"].get("free") and not rough:
            rows = [(dict(thing, on=self._moved(thing["on"], n, u, v)), 0.1 * math.hypot(u, v)) for u in (0, -8, 8, -20, 20) for v in (0, -6, 6, -14, 14, -26, 26)]
        else:
            rows += [(dict(thing, stands=stands), against + LED * bool(rows)) for stands, against in self._leaders(thing, n)]
        for new, against in sorted(rows, key=lambda row: row[1]):
            if best and against >= best[0]:
                break
            cost = self._cost(n, self.mark(new)[1], but, best[0] - against if best else math.inf)
            if cost is None or best and against + cost >= best[0]:
                continue
            cost += against + (0.0 if self.clear(new, but) else UNREAD)
            if best is None or cost < best[0]:
                best = cost, new
        return best and best[1]

    def _beside_callout(self, thing, but):
        n, callout = self.callout(thing["on"]["mark"]) or (None, {})
        found = "tip" in callout and self.touch(n, callout["tip"], 0.1, "note")
        return self.best(dict(thing, **found), but=but) if found and found["on"].get("line") else None

    def _moved(self, on, n, dx, dy):
        b = self.blocks[n]
        x, y = on_paper(b, on["p"])
        return dict(on, p=list(on_view(b, (x + dx, y + dy))))

    def touch(self, n, q, near, kind):
        b = self.blocks[n]
        out = {"view": b.view, "detail": bool(_detail(b))}
        if kind == "rough":
            own = self._shelf(b, q, near)
            if own:
                return dict(out, on={"mark": own})
        best = min(((*_nearest(line, q), line) for line in b.lines), key=lambda row: row[0], default=None)
        if best and best[0] <= near:
            return dict(out, on=self._on_line(n, best, q))
        past = self._past(b, q, near) if kind == "rough" else None
        if past:
            line, end, far = past
            return dict(out, on=dict(self._on_line(n, (0.0, end, 0.0, line), q), past=round(far, 3)))
        x0, y0, x1, y1 = b.image()
        free = not (x0 < q[0] < x1 and y0 < q[1] < y1)
        if kind == "rough" and free:
            return None
        return dict(out, on=self._frame(n, dict({"p": list(on_view(b, q)), "line": None}, **{"free": True} if free else {})))

    def _frame(self, n, on):
        whole = self._whole(self.blocks[n].view)
        b = self.blocks[n if whole is None else whole]
        return dict(on, p=[round(v, 6) for v in on["p"]], image=[round(v / b.k, 6) for v in b.image()], k=self.blocks[n].k)

    def _on_line(self, n, best, q):
        b = self.blocks[n]
        _off_it, p, along, line = best
        whole, p, along = self._whole(b.view), on_view(b, p), along - _turn(b)
        if _detail(b):
            base = self.blocks[whole] if whole is not None else None
            rows = [(*_nearest(o, (p[0] * base.k, p[1] * base.k)), o) for o in base.lines] if base else []
            own = min(rows, key=lambda row: row[0], default=None)
            if own and own[0] < 0.05 * base.k + 0.02:
                p, along, line, k = (own[1][0] / base.k, own[1][1] / base.k), own[2], own[3], base.k
            else:
                line, k = ["P", [list(on_view(b, e)) for piece in place.chords(line) for e in piece]], 1.0
        else:
            k = b.k
        line = _scaled(line, 1 / k)
        side = on_view(b, q)
        side = side[0] - p[0], side[1] - p[1]
        found = [(m, deg) for m, deg in self.walls.at(b.view, *p) if _square(deg, along)] if self.walls else []
        loops = self.blocks[whole].hatch if whole is not None else None

        def air(deg):
            c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
            base = self.blocks[whole].k if whole is not None else 1.0
            hatched = bool(loops) and _in(loops, p[0] * base + 0.05 * c, p[1] * base + 0.05 * s)
            return hatched, side[0] * c + side[1] * s < -1e-9
        rows = [(*air(deg), m, deg, face) for m, (face, deg) in enumerate(found)] or [(*air(along + a), a, (along + a) % 360, None) for a in (90, -90)]
        *_against, way, face = min(rows, key=lambda row: row[:3])
        on = {"p": list(p), "line": line, "way": round(way, 3)}
        if face is not None:
            on["face"] = {"from": self.part["faces"][face].get("from") or "", "is": [round(v, 6) if isinstance(v, float) else v for v in _surface(self.part, face)]}
        return self._frame(n, on)

    def _shelf(self, b, q, near):
        for item, m in b.marks:
            if item["kind"] != "own" and m["make"][0] in SHELVED:
                x0, y0, x1, _y = m["lines"][1]
                if any(o[0] - 0.4 < q[0] < o[2] + 0.4 and o[1] - 0.4 < q[1] < o[3] + 0.4 for o in m["boxes"]) or (
                        x0 - near < q[0] < x1 + near and abs(q[1] - y0) < near):
                    return item["id"]
        return None

    def _past(self, b, q, near):
        best = None
        for item, m in b.marks:
            for x1, y1, x2, y2 in m["lines"][:m["ext"]] if item["kind"] != "own" else ():
                off, _p, deg = _nearest(["L", x1, y1, x2, y2], q)
                if off > near or best and off >= best[0]:
                    continue
                c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
                for line in b.lines:
                    if line[0] != "L" or any(abs((x - x1) * s - (y - y1) * c) > 0.05 for x, y in (line[1:3], line[3:5])):
                        continue
                    ends = sorted((((q[0] - x) * c + (q[1] - y) * s), (x, y)) for x, y in (line[1:3], line[3:5]))
                    far = ends[0][0] if ends[0][0] > 0 else -ends[1][0] if ends[1][0] < 0 else 0.0
                    if 0.3 < far < BEYOND and (best is None or (off, far) < (best[0], best[3])):
                        best = off, line, ends[0][1] if ends[0][0] > 0 else ends[1][1], far
        return best and best[1:]

    def pulled(self, thing, mark, part, start, now, free):
        if "mark" in thing["on"]:
            return thing
        n, tip, _foot = self.at(thing)
        b, dx, dy = self.blocks[n], now[0] - start[0], now[1] - start[1]
        rough, way, stands = thing["kind"] == "rough", self.way(thing, n), thing.get("stands")
        if stands and part != "tip":
            x, y = tip[0] + stands[0] + dx, tip[1] + stands[1] + dy
            if not free:
                level = min((m["knee"][1] for _i, m in b.marks if m is not mark and "knee" in m), key=lambda v: abs(v - y), default=y)
                y = level if abs(level - y) < 1.2 else y
            if rough and way is not None and upright(way) and math.hypot(x - tip[0], y - tip[1]) < SLIDE:
                return dict(thing, stands=None)
            side = stands[2] if abs(x - tip[0]) < 1.0 else 1 if x > tip[0] else -1
            return dict(thing, stands=[round(x - tip[0], 3), round(y - tip[1], 3), side])
        if stands:
            on = self.touch(n, now, 0.0 if free else 3.0, "note")["on"]
            new = dict(thing, on=on)
            _n, at, _foot = self.at(new)
            return dict(new, stands=[round(tip[0] + stands[0] - at[0], 3), round(tip[1] + stands[1] - at[1], 3), stands[2]])
        if not rough or way is None:
            return dict(thing, on=self._frame(n, self._moved(thing["on"], n, dx, dy)))
        q = tip[0] + dx, tip[1] + dy
        slid = self._slid(n, thing["on"], q)
        if slid:
            return dict(thing, on=slid)
        found = self.touch(n, q, 2.5, "rough")
        if found and found["on"].get("line"):
            new = dict(thing, on=found["on"])
            if upright(self.way(new, n)):
                return new
        low, _high = (v * marks.SIZE for v in current().rough)
        side = 1 if dx >= 0 else -1
        return dict(thing, stands=[round(dx - side * (1 + low / math.sqrt(3)), 3), round(dy, 3), side])

    def _slid(self, n, on, q):
        b, line = self.blocks[n], on["line"]
        x, y = on_view(b, q)
        off, p, _way = _nearest(line, (x, y))
        if line[0] != "L":
            return self._turned(on, p) if line[0] == "A" and off * b.k < SLIDE else None
        (x1, y1), (x2, y2) = _ends(line)[0]
        size = math.dist((x1, y1), (x2, y2)) or 1.0
        c, s = (x2 - x1) / size, (y2 - y1) / size
        far, t = abs((x - x1) * s - (y - y1) * c) * b.k, (x - x1) * c + (y - y1) * s
        past = max(-t, t - size, 0.0) * b.k
        if far > SLIDE or past > BEYOND:
            return None
        t = min(max(t, 0.0), size)
        out = {k: v for k, v in on.items() if k != "past"}
        return dict(out, p=[round(x1 + t * c, 6), round(y1 + t * s, 6)], **({"past": round(past, 3)} if past > 2.0 else {}))

    def found(self, thing, matched=None):
        on, gone = thing["on"], dict(thing, waits=True)
        kept = {k: v for k, v in thing.items() if k != "waits"}
        if "mark" in on:
            return dict(kept, on=dict(on, mark=matched)) if matched else gone
        n = self._whole(thing["view"])
        if not on.get("line"):
            return dict(kept, on=self._beside(n, on)) if n is not None else gone
        best = None
        for view, rows in self._lines_of(on):
            m = self._whole(view)
            now = [v / self.blocks[m].k for v in self.blocks[m].image()]
            for line, face in rows:
                off = _apart(on["line"], on["image"], line, now)
                if face is None and (off is None or off > ALIKE or _off(self._way(view, line, _again(on, line), None, on["way"]), on["way"]) > 8):
                    continue
                rank = view != thing["view"], off is None, round(off or 0.0, 6), _nearest(line, on["p"])[0]
                if best is None or rank < best[0]:
                    best = rank, m, line, face
        if best is None:
            return gone
        _rank, m, line, face = best
        p = _again(on, line)
        new = {"p": p, "line": line, "way": round(self._way(self.blocks[m].view, line, p, face, on["way"]), 3)}
        if on.get("past"):
            a, b = _ends(line)[0]
            first = math.dist(on["p"], _ends(on["line"])[0][0]) < math.dist(on["p"], _ends(on["line"])[0][1])
            new.update(p=list(a if first else b), past=on["past"])
        if face is not None:
            new["face"] = {"from": self.part["faces"][face].get("from") or on["face"].get("from") or "", "is": _surface(self.part, face)}
        kept.update(view=self.blocks[m].view, on=self._frame(m, new), detail=bool(thing.get("detail")) and self.blocks[m].view == thing["view"])
        return kept

    def _way(self, view, line, p, face, old):
        along = _nearest(line, p)[2]
        rows = [deg for _n, deg in self.walls.at(view, *p, among=None if face is None else (face,)) if _square(deg, along)]
        return min(rows or [(along + a) % 360 for a in (90, -90)], key=lambda deg: _off(deg, old))

    def _beside(self, n, on):
        b, p = self.blocks[n], []
        now = [v / b.k for v in b.image()]
        for m in (0, 1):
            v, lo, hi, low, high = on["p"][m], on["image"][m], on["image"][m + 2], now[m], now[m + 2]
            if v < lo or v > hi:
                p.append(low - (lo - v) * on["k"] / b.k if v < lo else high + (v - hi) * on["k"] / b.k)
            else:
                p.append(low + (v - lo) if v - lo < hi - v else high - (hi - v))
                p[-1] = min(max(p[-1], low), high)
        return self._frame(n, dict(on, p=p))

    def _lines_of(self, on):
        face, faces = on.get("face") or {}, self.part["faces"]
        own = {n for n, f in enumerate(faces) if face.get("from") and f.get("from") == face["from"]}
        own = own or {n for n in range(len(faces)) if face.get("is") and _one(face["is"], _surface(self.part, n))}
        if not own and face and any(f.get("from") for f in faces) and face.get("from"):
            return []
        out = []
        for b in self.blocks:
            if _detail(b):
                continue
            rows = []
            for line in b.lines:
                (x, y), along = _middle(line)
                seen = [n for n, deg in self.walls.at(b.view, x / b.k, y / b.k, among=own) if _square(deg, along)] if own else [None]
                rows += [(_scaled(line, 1 / b.k), n) for n in seen[:1]]
            if rows:
                out.append((b.view, rows))
        return out

    def check(self, things, general=""):
        out, faces = [], {}
        for thing in things:
            if thing["kind"] != "rough":
                if len(thing["text"]) > 2 and thing.get("stands"):
                    out.append("у надписи «%s» больше двух строк на полке (ГОСТ 2.316)" % thing["text"][0])
                continue
            value = thing.get("value") or ""
            if not value and thing.get("how") != "kept":
                out.append("знак шероховатости без значения")
            if value and value == general:
                out.append("знак «%s» лишний: столько же стоит в углу листа для всех поверхностей" % value)
            said = VALUE.match(value)
            if said and said.group(1) in ("Ra", "Rz", "Rmax") and not _standard(float(said.group(2).replace(",", "."))):
                out.append("такого значения, как в «%s», нет в ряду ГОСТ 2789" % value)
            on = thing["on"]
            if self.walls and on.get("line"):
                for n, deg in self.walls.at(thing["view"], *on["p"]):
                    if _off(deg, on["way"]) < 3:
                        faces.setdefault(n, []).append(value or "√")
        for rows in faces.values():
            words = "на одной поверхности два знака шероховатости: %s" % ", ".join("«%s»" % v for v in rows)
            if len(rows) > 1 and words not in out:
                out.append(words)
        return out


def _standard(v):
    if v <= 0:
        return False
    v /= 10 ** math.floor(math.log10(v) + 1e-9)
    return any(abs(v - o) < 0.006 for o in ROW) or abs(v - 1.2) < 1e-6


def _scaled(line, k):
    if line[0] == "P":
        return ["P", [[round(x * k, 6), round(y * k, 6)] for x, y in line[1]]]
    if line[0] == "A":
        return ["A", *(round(v * k, 6) for v in line[1:4]), *line[4:]]
    return ["L", *(round(v * k, 6) for v in line[1:])]
