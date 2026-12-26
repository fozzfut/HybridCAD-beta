# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Where everything on the sheet of a milled part (milled.py) stands: its views at a scale with what chains.py says on them, then the choice of views, scale and format."""
import collections
import copy
import functools
import itertools
import math

import numpy as np

from .. import progress
from . import details, ink, marks, milled, patterns, place
from .place import CLEAR, FIRST, FORMAT_COST, NEXT, OUT, READ


SIDES = {"left": (0, 0.3, 4, 0), "cutx": (0, 0.3, 4, 0), "back": (0, 0.3, 2, 0), "right": (0, 0.3, 0, 4), "top": (0, 4, 0, 0.3),
         "cuty": (0, 4, 0, 0.3), "bottom": (4, 0, 0, 0.3)}
REACHES = (8, 12, 17, 24, 32, 42, 55, 70, 90)
CROWD = 80
MANY, TIGHT = 8, 5.0


class View(place.Block):
    def __init__(self, *args):
        super().__init__(*args)
        self.index, self.stand, self.cut = None, None, None
        self.own, self.detail = [], None

    def _indexed(self):
        now = [m for _i, m in self.marks]
        if self.index is None or len(self.stand) > len(now) or any(a is not b for a, b in zip(self.stand, now)):
            self.index, self.stand = ink.Marks(), []
        for m in now[len(self.stand):]:
            self.index.add(m, marks.every(m))
        self.stand = now
        return self.index

    def _swap(self, n, new):
        item, old = self.marks[n]
        index = self._indexed()
        index.drop(old, marks.every(old))
        index.add(new, marks.every(new))
        self.marks[n], self.stand[n] = (item, new), new

    def cost(self, mark, but=None, limit=math.inf, index=None):
        c, led, index, own = 0.0, "tip" in mark, index or self._indexed(), id(but)
        for box in mark["boxes"]:
            wide = place._grown(box, CLEAR)
            if self.inside((box[0] + box[2]) / 2, (box[1] + box[3]) / 2):
                c += self.crowd
            c += sum(2 + 100 * place.boxes_overlap(wide, o) for o in index.words(place._grown(box, place.APART), own))
            if c >= limit:
                return c
            hits = self.ringed(wide)
            hits += self.grid.hits(wide, (limit - c) / 30 - hits)
            c += 30 * hits if hits else 1.5 * self.grid.hits(place._grown(box, 2.0), 2)
            if c >= limit:
                return c
            c += 5 * self.middles().hits(wide) + 30 * index.through(wide, own)
            if c >= limit:
                return c
        lines = marks.every(mark)
        if led:
            c += 100 * any(place.seg_hits_box(lines[0][:2], lines[0][2:], place._grown(o, 0.35)) for o in mark["boxes"])
            if self.hatch:
                if self.cut is None:
                    self.cut = ink.Cut(self.hatch)
                c += 0.25 * self.cut.through(lines[0])
        else:
            for s in mark["lines"][mark["ext"]:]:
                c += 20 * any(place._along(s, (*p, *q)) for p, q in self.middles().along(s[:2], s[2:], ink.PAD))
                c += 8 * (sum(place.beside(s, (*p, *q), 1.5) for p, q in self.grid.along(s[:2], s[2:], ink.PAD)) > 3)
        for s in lines:
            c += 60 * index.written(s, own, 0.8)
            if c >= limit:
                return c
        arc = mark.get("chords", ())
        for s in lines:
            for o, ext in index.near(s, own):
                if led:
                    if place._gap(s, o) < 1.2:
                        c += 3 if ext else 8
                    c += 8 * place._along(s, o)
                    if s is lines[0] and not ext and min(math.dist(s[:2], o[:2]), math.dist(s[:2], o[2:])) < 2.5:
                        c += 6
                else:
                    c += (2 if ext else 6) * place._cross(s, o)
                    if s not in arc and place.beside(s, o, 1.5) > 1:
                        c += 8 if ext else 40
                    if s in arc:
                        c += 3 * place._along(s, o)
            if c >= limit:
                return c
            if led:
                c += 8 * sum(place._along(s, (*p, *q)) for p, q in self.middles().along(s[:2], s[2:], ink.PAD))
                c += 8 * any(place._along(s, (*p, *q)) for p, q in self.grid.along(s[:2], s[2:], ink.PAD))
            c += (0.6 if led else 0.4) * sum(place._cross(s, (*p, *q)) for p, q in self.grid.along(s[:2], s[2:]))
        beside = sum(any(place._along(s, (*p, *q)) for p, q in self.grid.along(s[:2], s[2:], ink.PAD)) for s in arc)
        return c + 8 * (beside > 1)

    def copy(self):
        out = copy.copy(self)
        out.marks, out.options, out.index = list(self.marks), dict(self.options), None
        return out

    def best(self, item, options, narrow=None):
        if not options:
            return None
        box = self.box() if narrow is not None else None
        self.options[id(item)] = (sorted(options, key=lambda o: o[1]), box, narrow)
        mark = self.pick(self.options[id(item)])
        self.add(item, mark)
        return mark

    def settle(self):
        for _round in range(2):
            moved = False
            for n, (item, mark) in enumerate(list(self.marks)):
                if id(item) in self.options and self._reads(n) is not None:
                    new = self.pick(self.options[id(item)], mark)
                    if new is not mark:
                        self._swap(n, new)
                        moved = True
            if not moved:
                break

    def _reads(self, n):
        mark, index = self.marks[n][1], self._indexed()
        for box in mark["boxes"]:
            wide = place._grown(box, 0.25)
            if self.grid.hits(wide, 1) or index.through(wide, id(mark)) or place._over(mark):
                return "линии"
            if any(place.boxes_overlap(wide, o) for o in index.words(wide, id(mark))):
                return "другой надписи"
        return None

    def pick(self, options, but=None):
        options, box, narrow = options
        best, index = None, self._indexed()
        for mark, against in options:
            if best is not None and against >= best[0]:
                break
            if callable(mark):
                mark = mark()
            if box:
                e = marks.extent(mark)
                more = max(0.0, box[0] - e[0]) + max(0.0, e[2] - box[2])
                against += (0.8 if narrow else 0.06) * more + 0.06 * (max(0.0, box[1] - e[1]) + max(0.0, e[3] - box[3]))
                if best is not None and against >= best[0]:
                    continue
            cost = against + self.cost(mark, but, best[0] - against if best else math.inf, index)
            if best is None or cost < best[0]:
                best = (cost, mark)
        return best[1]


def _joined(rows, near=1.0):
    out = []
    for a, b in sorted(rows):
        if out and a < out[-1][1] + near:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _middles(b, part, name, said, ray, cross):
    k, size = b.k, part["size"]
    for row in said["cells"]:
        if row["view"] != name:
            continue
        g, c = part["groups"][row["group"]], row["c"]
        for a in row["angles"]:
            ray(c, a, row["span"][0] * k - OUT, row["span"][1] * k + OUT)
        own = [i for i in said["items"] if i.get("group") == row["group"] and i["view"] == name and "detail" not in i]
        if any(i.get("mid") for i in own):
            _middle(b, row, k)
        rep = g["part"]
        spots = [(*milled.uv(name, h["c"], size), max(s[e][1] for s in h["segs"] for e in "pq")) for h in rep["holes"]]
        spots += [(*milled.uv(name, o, size), s["r"]) for s in rep["slots"] for o in s["c"]]
        about = math.degrees(math.atan2(row["middle"][1] - c[1], row["middle"][0] - c[0]))
        for u, v, r in spots:
            if r * k < 1.0:
                continue
            for a in row["angles"]:
                x, y = details.turned((u, v), {"c": c, "turn": a - about})
                reach = r * k + OUT
                if abs(patterns.askew(a)) < patterns.EVEN:
                    cross(x * k, y * k, reach, reach)
                    continue
                for dx, dy in ((reach * math.cos(math.radians(a)), reach * math.sin(math.radians(a))),):
                    b.axis(x * k - dx, y * k - dy, x * k + dx, y * k + dy)
                    b.axis(x * k + dy, y * k - dx, x * k - dy, y * k + dx)


def _middle(b, row, k):
    (x0, y0, x1, y1), (u, v) = (w * k for w in row["box"]), (w * k for w in row["middle"])
    if abs(u - row["c"][0] * k) < abs(v - row["c"][1] * k):
        b.axis(x0 - OUT, v, x1 + OUT, v)
    else:
        b.axis(u, y0 - OUT, u, y1 + OUT)


def _corners(b, part, name, own):
    k, size, toward = b.k, part["size"], milled.VIEWS[name][2][0]
    begun = {(i["level"], round(e["c"], 2), round(c, 2)) for i in own if i["kind"] == "size" for e in i["ends"] for lo, hi, _pad in e["at"] for c in (lo, hi)}
    rows = [(s[e], cut) for s in part["slants"] if s["axis"] == toward for e, cut in s.get("cut", {}).items()]
    rows += [(p["at"], p["cut"]) for r in part["rounds"] if r["axis"] == toward for p in r.get("corners", ()) if "cut" in p]
    drawn = set()
    for at, cut in rows:
        u, v = milled.uv(name, at, size)
        if not {(True, round(u, 2), round(v, 2)), (False, round(v, 2), round(u, 2))} & begun:
            continue
        for x, y in (milled.uv(name, p, size) for p in cut):
            d = math.dist((x, y), (u, v))
            if (round(x, 2), round(y, 2)) not in drawn and d * k > 0.3:
                drawn.add((round(x, 2), round(y, 2)))
                far = 1.0 + 1.0 / (d * k)
                line = (x * k, y * k), ((x + (u - x) * far) * k, (y + (v - y) * far) * k)
                b.thin.append(["L", *line[0], *line[1]])
                b.grid.add(*line)


def _axes(b, part, name, said):
    k, size = b.k, part["size"]
    toward, _side = milled.VIEWS[name][2]
    lines = milled.Lines(part["views"][name]["lines"])
    own = [i for i in said["items"] if i["view"] == name and "detail" not in i]
    level, upright, rays = {}, {}, {}

    def cross(u, v, reach_u, reach_v):
        level.setdefault(round(v, 3), []).append((u - reach_u, u + reach_u))
        upright.setdefault(round(u, 3), []).append((v - reach_v, v + reach_v))

    def ray(c, deg, lo, hi):
        rays.setdefault((round(c[0], 2), round(c[1], 2), round(deg % 360, 2) % 360), (c, deg, []))[2].append((lo, hi))
    round_ones = [i for i in own if i["kind"] == "circle"]
    threads = set()
    for h in part["holes"]:
        if h["axis"] != toward:
            continue
        u, v = milled.uv(name, h["c"], size)
        r = lines.circle(u, v)
        if r is None:
            continue
        ring = next(((c, i["r"]) for i in round_ones for c in [i["c"]] + [o["c"] for o in i["also"]] if abs(math.dist((u, v), c) - i["r"]) < 5e-3), None)
        askew = ring and abs((math.degrees(math.atan2(v - ring[0][1], u - ring[0][0])) + 45) % 90 - 45) > 0.01
        if askew:
            reach = r * k + OUT
            ray(ring[0], math.degrees(math.atan2(v - ring[0][1], u - ring[0][0])), ring[1] * k - reach, ring[1] * k + reach)
        else:
            cross(u * k, v * k, r * k + OUT, r * k + OUT)
        th = h.get("thread")
        if th and not th.get("inferred") and (u, v) not in threads:
            threads.add((u, v))
            b.thin.append(["A", u * k, v * k, place.thin(place.core(h["segs"])[0]["p"][1], th, k) * k, 100.0, 270.0])
    for i in round_ones:
        for o in [i, *i["also"]]:
            b.rings.append((i["r"] * k, o["angles"], o["c"][0] * k, o["c"][1] * k, i["part"]))
            if lines.circle(*o["c"]) is None and not i.get("far"):
                cross(o["c"][0] * k, o["c"][1] * k, 5.0, 5.0)
        for a, r in i.get("rays", ()):
            ray(i["c"], a, (i["r"] - r) * k - OUT, (i["r"] + r) * k + OUT)
    for i in own:
        if i["kind"] == "rib":
            for p in i["places"]:
                ray(p["c"], p["a"], p["span"][0] * k - OUT, p["span"][1] * k + OUT)
        if i["kind"] == "holes":
            for x1, y1, x2, y2 in i["links"]:
                if abs(y1 - y2) < 1e-3:
                    level.setdefault(round(y1 * k, 3), []).append(tuple(sorted((x1 * k, x2 * k))))
                else:
                    upright.setdefault(round(x1 * k, 3), []).append(tuple(sorted((y1 * k, y2 * k))))
    _middles(b, part, name, said, ray, cross)
    _corners(b, part, name, own)
    of_fans = {n for f in part["fans"] for n in f["slots"]}
    for f in part["fans"]:
        u, v = milled.uv(name, f["c"], size)
        if f["axis"] == toward and lines.circle(u, v) is None and milled.fan_seen(part, f, name, lines):
            cross(u * k, v * k, 5.0, 5.0)
        for n in f["slots"] if f["axis"] == toward and milled.fan_seen(part, f, name, lines) else ():
            ends = sorted((milled.uv(name, c, size) for c in part["slots"][n]["c"]), key=lambda c: math.dist(c, (u, v)))
            lo, hi = (math.dist(c, (u, v)) for c in ends)
            ray((u, v), math.degrees(math.atan2(ends[1][1] - v, ends[1][0] - u)), (lo - f["half"]) * k - OUT, (hi + f["half"]) * k + OUT)
    for n, s in enumerate(part["slots"]):
        if n not in of_fans and s["axis"] == toward and lines.circle(*milled.uv(name, s["c"][0], size), s["r"]):
            (u1, v1), (u2, v2) = sorted(milled.uv(name, c, size) for c in s["c"])
            reach = s["r"] * k + OUT
            if abs(v1 - v2) < 1e-3 or abs(u1 - u2) < 1e-3:
                for u, v in ((u1, v1), (u2, v2)):
                    cross(u * k, v * k, reach, reach)
                if abs(v1 - v2) < 1e-3:
                    level[round(v1 * k, 3)].append((u1 * k, u2 * k))
                else:
                    upright[round(u1 * k, 3)].append((v1 * k, v2 * k))
            else:
                d = math.dist((u1, v1), (u2, v2))
                c, s_ = (u2 - u1) / d, (v2 - v1) / d
                b.axis(u1 * k - reach * c, v1 * k - reach * s_, u2 * k + reach * c, v2 * k + reach * s_)
                for u, v in ((u1, v1), (u2, v2)):
                    b.axis(u * k + reach * s_, v * k - reach * c, u * k - reach * s_, v * k + reach * c)
    for r in part["rounds"]:
        if r["axis"] == toward and r["kind"] in ("boss", "arc", "end") and r["sweep"] > 170:
            u, v = milled.uv(name, r["c"], size)
            if lines.circle(u, v, r["r"]):
                cross(u * k, v * k, r["r"] * k + OUT, r["r"] * k + OUT)
    for r in part["rounds"]:
        if r.get("far") and "arrow" not in r and r["axis"] == toward and lines.circle(*milled.uv(name, r["c"], size), r["r"], 5):
            u, v = (c * k for c in milled.uv(name, milled.top(r), size))
            rows, at, foot = (level, v, u) if milled.level(name, r["far"][0]) == 0 else (upright, u, v)
            rows.setdefault(round(at, 3), []).append((foot - 5.0, foot + 5.0))
    for i in own:
        for p in i["places"] if i["kind"] == "radius" else ():
            if p.get("centre"):
                cross(p["c"][0] * k, p["c"][1] * k, 5.0, 5.0)
    for c, deg, spans in rays.values():
        x, y, turn = c[0] * k, c[1] * k, round(deg / 90) * 90
        dx, dy = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        for lo, hi in _joined(spans, 8.0):
            if abs(deg - turn) > patterns.EVEN:
                b.axis(x + lo * dx, y + lo * dy, x + hi * dx, y + hi * dy)
            else:
                rows, at, foot, way = (upright, x, y, round(dy)) if turn % 180 else (level, y, x, round(dx))
                rows.setdefault(round(at, 3), []).append(tuple(sorted((foot + way * lo, foot + way * hi))))
    for v, rows in level.items():
        for a, c in _joined(rows):
            b.axis(a, v, c, v)
    for u, rows in upright.items():
        for a, c in _joined(rows):
            b.axis(u, a, u, c)
    for r in part["rounds"]:
        th, (u, v) = r.get("thread"), milled.uv(name, r["c"], size)
        if th and r["axis"] == toward and lines.circle(u, v, r["r"]):
            b.thin.append(["A", u * k, v * k, place.thin(r["r"], th, k, False) * k, 100.0, 270.0])
        elif th and r["axis"] != toward and milled.stud_seen(part, name, lines, r):
            for side in (1, -1):
                p, q = (milled.uv(name, _at(r, t), size) for t in th["x"])
                for end in (p, q):
                    end[1 - milled.level(name, r["axis"])] += side * place.thin(r["r"], th, k, False)
                b.thin.append(["L", *(v * k for v in p + q)])
    if name.startswith("cut"):
        at = part["views"][name]["at"]
        for h in part["holes"]:
            if h["axis"] != toward and abs(h["c"][toward] - at) < milled.NEAR:
                _along(b, part, name, h)


def _lines(part, name, k):
    toward, size, ends = milled.VIEWS[name][2][0], part["size"], []
    out = place.unbevelled(part["views"][name]["lines"], [(*milled.uv(name, o["c"], size), rims) for o, rims in [
        *((h, place.rims(h["segs"], h.get("thread"))) for h in part["holes"]), *((r, r.get("rims", ())) for r in part["rounds"] if r.get("thread"))]
        if o["axis"] == toward])
    if name.startswith("cut"):
        ends += [(h, t, r) for h in part["holes"] if h["axis"] != toward and abs(h["c"][toward] - part["views"][name]["at"]) < milled.NEAR
                 for t, r in place.thread_ends(h, k)]
    studs = [r for r in part["rounds"] if r.get("thread") and r["axis"] != toward]
    lines = milled.Lines(part["views"][name]["lines"]) if studs else None
    ends += [(r, t, r["r"]) for r in studs if milled.stud_seen(part, name, lines, r) for t, _n in milled.turned.borders(r["thread"], *r["span"])]
    for own, t, r in ends:
        u, v = milled.uv(name, _at(own, t), size)
        out.append(["L", u, v - r, u, v + r] if milled.level(name, own["axis"]) == 0 else ["L", u - r, v, u + r, v])
    return out


def _at(own, t):
    return [t if a == own["axis"] else c for a, c in enumerate(own["c"])]


def _along(b, part, name, h):
    k, size = b.k, part["size"]
    ends = []
    for t in (h["segs"][0]["p"][0], h["segs"][-1]["q"][0]):
        c = list(h["c"])
        c[h["axis"]] = t
        ends.append([v * k for v in milled.uv(name, c, size)])
    (x1, y1), (x2, y2) = ends
    d = math.dist(*ends)
    c, s = (x2 - x1) / d, (y2 - y1) / d
    b.axis(x1 - OUT * c, y1 - OUT * s, x2 + OUT * c, y2 + OUT * s)
    th = h.get("thread")
    if th and not th.get("inferred"):
        t0 = h["segs"][0]["p"][0]
        for a, e, r in place._thread_spans(h["segs"], th, k):
            for w in (r, -r):
                b.thin.append(["L", *(p + q for p, q in zip((x1 + (a - t0) * k * c, y1 + (a - t0) * k * s), (-w * k * s, w * k * c))),
                               *(p + q for p, q in zip((x1 + (e - t0) * k * c, y1 + (e - t0) * k * s), (-w * k * s, w * k * c)))])


def _start(end, side, k):
    if side < 0:
        return min(lo * k - (pad * k + OUT if pad else 0) for lo, _hi, pad in end["at"])
    return max(hi * k + (pad * k + OUT if pad else 0) for _lo, hi, pad in end["at"])


def _over(b, level, c, start, edge):
    if abs(start - edge) < 0.5:
        return 0
    line = (c, start, c, edge) if level else (start, c, edge, c)
    return sum(place._cross(line, (*p, *q)) for p, q in b.grid.along(line[:2], line[2:]))


def _wide(it):
    return max(marks.width(it["words"]), marks.width(it["under"]) if it.get("under") else 0.0)


def _inside(b, it):
    if not it["field"]:
        return None
    k, level = b.k, it["level"]
    a, c = (e["c"] * k for e in it["ends"])
    lo, hi = (v * k for v in it["field"])
    under, w = it.get("under"), _wide(it)
    if c - a < w + 2 or hi - lo < marks.SIZE + (8 if under else 3):
        return None
    best = None
    for n in range(1, 24):
        at = lo + (hi - lo) * n / 24
        if at - lo < 5 or hi - at < 3:
            continue
        for share in (0.5, 0.3, 0.7):
            t = a + (c - a) * share
            if not a + marks.ARROW + w / 2 < t < c - marks.ARROW - w / 2 and share != 0.5:
                continue
            m = marks.linear((a, at) if level else (at, a), (c, at) if level else (at, c), at, it["words"], level, t, under=under)
            free = (a + 1, at - 2, c - 1, at + 2) if level else (at - 2, a + 1, at + 2, c - 1)
            cost = b.cost(m) - b.crowd + 6 * b.grid.hits(free) + 0.02 * abs(at - (lo + hi) / 2) + 0.3 * abs(share - 0.5)
            if best is None or cost < best[0]:
                best = (cost, m)
    return best[1] if best and best[0] < 6 else None


def _again(b, it):
    n = next(n for n, (o, _m) in enumerate(b.marks) if o is it)
    old = b.marks.pop(n)
    b.index = None
    mark = _inside(b, it)
    b.marks.insert(n, (it, mark) if mark else old)
    b.index = None
    return mark is not None


def _reach(chain, k):
    return min(it["ends"][0]["c"] for it in chain) * k, max(it["ends"][1]["c"] for it in chain) * k


def _order(chains, k):
    return sorted(chains, key=lambda c: (c[0]["whole"], _reach(c, k)[1] - _reach(c, k)[0], len(c)))


class _Stack:
    def __init__(self, chains, k):
        order = _order(chains, k)
        self.rank = [next(n for n, o in enumerate(order) if o is c) for c in chains]
        stops, spans, whose_stop, whose = [], [], [], []
        for n, chain in enumerate(order):
            start = _reach(chain, k)[0]
            own = {e["c"] * k for it in chain for e in it["ends"]}
            stops += own
            whose_stop += [n] * len(own)
            for it in chain:
                a, c = (e["c"] * k for e in it["ends"])
                w = _wide(it)
                spans.append((a, c) if c - a > w + 1 else (a - w - 6, c) if a <= start else (a, c + w + 6))
                whose.append(n)
        lo, hi = np.array(spans).T
        first, stops = np.unique(whose, return_index=True)[1], np.array(stops)
        own = np.unique(whose_stop, return_index=True)[1]
        meet = (lo[:, None] < hi - 1e-6) & (hi[:, None] > lo + 1e-6)
        self.meets = np.logical_or.reduceat(np.logical_or.reduceat(meet, first, axis=0), first, axis=1)
        over = ((lo + 0.5 < stops[:, None]) & (stops[:, None] < hi - 0.5)).astype(float)
        self.over = 3.0 * np.tril(np.add.reduceat(np.add.reduceat(over, own, axis=0), first, axis=1), -1)

    def cost(self, picked):
        on = np.zeros(len(self.rank), dtype=bool)
        on[[r for r, p in zip(self.rank, picked) if p]] = True
        rows = np.flatnonzero(on)
        lanes = np.zeros(len(on), dtype=int)
        for n in rows:
            near = lanes[:n][self.meets[n, :n]]
            lanes[n] = 1 + (near.max() if len(near) else 0)
        return lanes.max(initial=0) + self.over[np.ix_(rows, rows)].sum()


def _sided(b, chains, level, edge, bias):
    if not chains:
        return [[], []]
    k, image = b.k, []
    through = 0.05 if b.hatch else 0.012
    for chain in chains:
        row = []
        for side, e in ((-1, 0.0), (1, edge)):
            ends = {round(x["c"] * k, 3): _start(x, side, k) for it in chain for x in it["ends"]}
            row.append(sum(0.5 * _over(b, level, c, s, e) + through * abs(s - e) for c, s in ends.items()) + bias[side > 0])
        image.append(row)

    stack = _Stack(chains, k)

    def cost(picked):
        return sum(row[s] for row, s in zip(image, picked)) + sum(stack.cost([s == side for s in picked]) for side in (0, 1)) + 0.001 * sum(picked)
    if len(chains) <= 7:
        best = min(itertools.product((0, 1), repeat=len(chains)), key=cost)
    else:
        best = [int(row[1] < row[0]) for row in image]
        known = cost(best)
        for _round in range(3):
            better = False
            for n in range(len(chains)):
                other = best[:n] + [1 - best[n]] + best[n + 1:]
                c = cost(other)
                if c < known - 1e-9:
                    best, known, better = other, c, True
            if not better:
                break
    return [[c for c, s in zip(chains, best) if s == side] for side in (0, 1)]


def _line(chain, k, stops, later):
    rows = []
    for it in sorted(chain, key=lambda it: it["ends"][0]["c"]):
        a, c = (e["c"] * k for e in it["ends"])
        w = _wide(it)
        rows.append([it, a, c, w, c - a >= w + 2 * marks.ARROW + 0.8, None, None])
    for r, o in zip(rows, rows[1:]):
        if abs(r[2] - o[1]) < 1e-6 and not (r[4] and o[4]):
            if r[4] or o[4]:
                small, n = (o, 5) if r[4] else (r, 6)
                small[n] = "arrow"
            else:
                r[6] = o[5] = "dot"
    out = []
    for it, a, c, w, _big, left, right in rows:
        t, lo, hi = place._number(a, c, w, stops, later)
        if left and lo < a - 1e-6 and t > a:
            lo = a
        if right and hi > c + 1e-6 and t < c:
            hi = c
        if left and t < a or right and t > c:
            left = right = None
            t, lo, hi = place._number(a, c, w, stops, later)
        out.append((it, a, c, t, lo, hi, (left, right)))
    return out


def _many(chains, k):
    single = [c for c in chains if len(c) == 1 and not c[0]["whole"] and not c[0].get("under")]
    single = [c for c in single if (c[0]["ends"][1]["c"] - c[0]["ends"][0]["c"]) * k > 1.2 * TIGHT]
    count = collections.Counter(round(e["c"], 3) for (it,) in single for e in it["ends"])
    base, n = max(count.items(), key=lambda row: (row[1], -row[0]), default=(None, 0))
    if n < MANY:
        return chains, None, []
    own = [c for c in single if any(round(e["c"], 3) == base for e in c[0]["ends"])]
    return [c for c in chains if not any(c is o for o in own)], base, [c[0] for c in own]


def _shared(b, base, sizes, sides, level, edge, bias):
    k, rows, last, turn = b.k, [[], []], [[], []], 1 if level else -1
    spans = [[_reach(c, k) for c in own if not c[0]["whole"]] for own in sides]
    split = []
    for it in sizes:
        zero, end = it["ends"] if round(it["ends"][0]["c"], 3) == base else it["ends"][::-1]
        split.append((end["c"] * k, it, zero, end))
    for c, it, zero, end in sorted(split, key=lambda row: turn * row[0]):
        best = None
        for side, e in ((0, 0.0), (1, edge)):
            start = _start(end, (-1, 1)[side], k)
            m = next((m for m, far in enumerate(last[side]) if abs(c - far) >= TIGHT), len(rows[side]))
            cost = bias[side] + 0.5 * _over(b, level, c, start, e) + 0.012 * abs(start - e) + 3 * sum(lo < c < hi for lo, hi in spans[side])
            cost += 5 * m + 2 * (m == len(rows[side]))
            if best is None or cost < best[0]:
                best = (cost, side, m)
        _cost, side, m = best
        if m == len(rows[side]):
            rows[side].append([])
            last[side].append(c)
        rows[side][m].append((it, zero, end))
        last[side][:m + 1] = [c] * (m + 1)
    for side, own in enumerate(rows):
        sides[side] += [[row[0]] for few in own if len(few) < 3 for row in few]
        own[:] = [row for row in own if len(row) > 2]
    return rows


def _rows(b, rows, side, level, edge, far):
    k = b.k
    for row in rows:
        at = (edge if side > 0 else 0.0) + side * far
        done = {}
        for it, zero, end in sorted(row, key=lambda own: abs(own[2]["c"] - own[1]["c"])):
            way = end["c"] > zero["c"]
            p, q = ((e["c"] * k, _start(e, side, k)) for e in (zero, end))
            if not level:
                p, q = p[::-1], q[::-1]
            b.add(it, marks.running(p, q, at, it["words"], level, side, done.get(way), not done))
            done[way] = end["c"] * k
        far += max(marks.width(it["words"]) for it, _z, _e in row) + 2 + 5
    return far


def _put(b, chains, side, level, edge, first, shared=()):
    k, lanes, under, put = b.k, [], set(), []
    toward = (side > 0) == level
    chains = _order(chains, k)
    many = [e["c"] * k for row in shared for _it, *both in row for e in both]
    ends = lambda own: [e["c"] * k for chain in own for it in chain for e in it["ends"]] + many
    meets = lambda row, lo, hi: any(lo < d - 1e-6 and hi > c + 1e-6 for c, d in row)
    for n, chain in enumerate(chains):
        later = ends(chains[n + 1:])
        rows = _line(chain, k, ends([chain]) + later, later)
        low = 0
        for m, row in enumerate(lanes):
            if any(meets(row, r[4], r[5]) for r in rows):
                low = m + 1
        for it, a, c, t, lo, hi, joins in sorted(rows, key=lambda r: (r[4] < r[1] - 1e-6 or r[5] > r[2] + 1e-6, r[1])):
            m = low
            while m < len(lanes) and meets(lanes[m], lo, hi):
                m += 1
            while len(lanes) <= m:
                lanes.append([])
            lanes[m].append((lo, hi))
            if it.get("under"):
                under.add(m if toward else m + 1)
            put.append((it, a, c, t, m, joins if m == low else (None, None)))
    beyond = 0.0
    if shared:
        inner = max((m + 1 for it, *_r, m, _j in put if not it["whole"]), default=0)
        near = first + NEXT * inner + 5.0 * sum(n < inner for n in under)
        beyond = _rows(b, shared, side, level, edge, near) - near
    for it, a, c, t, m, joins in put:
        p, q = ((x, _start(e, side, k)) for x, e in ((a, it["ends"][0]), (c, it["ends"][1])))
        at = (edge if side > 0 else 0.0) + side * (first + NEXT * m + 5.0 * sum(n <= m for n in under) + beyond * it["whole"])
        if not level:
            p, q = p[::-1], q[::-1]
        make = lambda t: marks.linear(p, q, at, it["words"], level, t, joins=joins, under=it.get("under"))
        mark, w = make(t), _wide(it)
        b.add(it, mark)
        if a + w / 2 + marks.ARROW < t < c - w / 2 - marks.ARROW:
            other = [a + (c - a) * share for share in (0.35, 0.65, 0.2, 0.8)]
            b.options[id(it)] = ([(mark, 0.0)] + [(make(o), 0.5 + 0.02 * n) for n, o in enumerate(other) if a + w / 2 + marks.ARROW < o < c - w / 2 - marks.ARROW], None, None)


def _leads(tips, words, reaches=REACHES, dot=False, more=()):
    one = lambda x, y, c, s, reach, way, root: marks.leader((x, y), (x + reach * c, y + reach * s), words, way, more=more, dot=dot, root=root)
    out = []
    for x, y, ways, against, *root in tips:
        for turn in ways:
            c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
            for reach in reaches:
                for way in (1, -1) if abs(c) < 0.2 else (1 if c > 0 else -1,):
                    out.append((functools.partial(one, x, y, c, s, reach, way, *(root or [None])), against + 0.12 * reach))
    return out


ASKEW = tuple(a for a in range(15, 360, 15) if a % 90)


def _lead_holes(b, it, narrow):
    k = b.k
    x0, y0, x1, y1 = 0.0, 0.0, b.wide, b.high
    near = lambda p: min(p[0] * k - x0, x1 - p[0] * k, p[1] * k - y0, y1 - p[1] * k)
    tips = []
    r = (it["thread"] or it["edge"]) * k
    for n, (u, v) in enumerate(sorted(it["at"], key=near)[:10]):
        for a in ASKEW:
            c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
            tips.append((u * k + r * c, v * k + r * s, (a,), 0.02 * n + (0.0 if 30 <= a % 90 <= 60 else 0.3)))
    b.best(it, _leads(tips, it["words"]), narrow)


def _lead_arcs(b, it, narrow, places=None):
    k, tips = b.k, []
    places = places or it["places"]
    apart = [r for r in places if r.get("centre")]
    for n, r in enumerate((apart or places)[:12]):
        a0, a1 = r["a"]
        long = math.radians(a1 - a0) * r["r"] * k > 40
        for share in (0.5, 0.3, 0.7, 0.4, 0.6, 0.15, 0.85, 0.08, 0.92) if long else (0.5, 0.3, 0.7):
            a = a0 + (a1 - a0) * share
            c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
            x, y = (r["c"][0] + r["r"] * c) * k, (r["c"][1] + r["r"] * s) * k
            ways = [a + side + t for side in (0, 180) for t in ((0,) if apart else (0, 15, -15, 30, -30))]
            tips.append((x, y, ways, 0.02 * n + abs(share - 0.5), *([[v * k for v in r["c"]]] if apart else [])))
    b.best(it, _leads(tips, it["words"]), narrow)


def _lead_chamfers(b, it, narrow):
    k, tips = b.k, []
    for n, s in enumerate(it["places"][:12]):
        (x1, y1), (x2, y2) = s["p"], s["q"]
        d = math.degrees(math.atan2(y2 - y1, x2 - x1))
        tips.append(((x1 + x2) / 2 * k, (y1 + y2) / 2 * k, [d + side + t for side in (90, -90) for t in (0, 15, -15, 30, -30, 45, -45)], 0.02 * n))
    b.best(it, _leads(tips, it["words"]), narrow)


def _widths(b, it):
    k, options = b.k, []
    w = max(marks.width(it["words"]), marks.width(it["under"]) if it["under"] else 0.0)
    for n, s in enumerate(it["places"][:6]):
        (x1, y1), (x2, y2) = ([v * k for v in c] for c in s["c"])
        r = s["r"] * k
        if abs(y1 - y2) > 1e-3 and abs(x1 - x2) > 1e-3:
            continue
        level = abs(x1 - x2) < 1e-3
        lo, hi = sorted((y1, y2) if level else (x1, x2))
        mid = x1 if level else y1
        for at in [lo + (hi - lo) * f for f in (0.5, 0.25, 0.75, 0.0, 1.0)] + [lo - r - 6, hi + r + 6, lo - r - 12, hi + r + 12]:
            root = min(max(at, lo), hi)
            p, q = (mid - r, root), (mid + r, root)
            for side in (1, -1):
                for far in range(0, 40, 4):
                    t = mid + side * (r + marks.ARROW + 1 + far + w / 2)
                    m = marks.linear(p if level else p[::-1], q if level else q[::-1], at, it["words"], level, t, under=it["under"])
                    options.append((m, 0.05 * n + 0.15 * far + (0 if lo <= at <= hi else 0.6)))
            if 2 * r > w + 1:
                options.append((marks.linear(p if level else p[::-1], q if level else q[::-1], at, it["words"], level, mid, under=it["under"]), 0.0))
    if not options:
        s = it["places"][0]
        words = "%s %s" % (it["under"] or "паз", it["words"])
        options = list(_leads([(s["c"][0][0] * k + s["r"] * k * math.cos(math.radians(a)), s["c"][0][1] * k + s["r"] * k * math.sin(math.radians(a)), (a,), 0)
                               for a in ASKEW], words))
    b.best(it, options)


def _gaps(it, ends, cost):
    return [(functools.partial(marks.gap, p, q, far, it["words"], way, it["under"]), cost + 0.1 * far)
            for p, q in (ends, ends[::-1]) for far in (6, 12, 18, 24, 30, 36, 42, 50, 58, 66, 75, 85)
            for way in ((1, -1) if abs(q[0] - p[0]) < 0.2 * math.dist(p, q) else (1 if q[0] > p[0] else -1,))]


def _ribs(b, it):
    k, options = b.k, []
    for n, s in enumerate(it["places"][:16]):
        (x, y), a = (v * k for v in s["c"]), math.radians(s["a"])
        c, sn, (lo, hi) = math.cos(a), math.sin(a), s["span"]
        for share in (0.5, 0.3, 0.7, 0.15, 0.85):
            t = (lo + (hi - lo) * share) * k
            ends = [(x + t * c - w * sn, y + t * sn + w * c) for w in (side * s["r"] * k if side in s["sides"] else 0.0 for side in (1, -1))]
            options += _gaps(it, ends, 0.02 * n + abs(share - 0.5))
    b.best(it, options)


def _bows(b, it):
    k, options, (x, y) = b.k, [], (v * b.k for v in it["c"])
    for n, (a, e) in enumerate(it["spans"][:16]):
        for share in (0.3, 0.7, 0.2, 0.8, 0.4, 0.6, 0.5):
            t = math.radians(a + (e - a) * share)
            ends = [(x + r * k * math.cos(t), y + r * k * math.sin(t)) for r in (it["R"] - it["r"], it["R"] + it["r"])]
            options += _gaps(it, ends, 0.02 * n + abs(share - 0.3 if share < 0.5 else share - 0.7) + 0.3 * (share == 0.5))
    b.best(it, options)


def _circle(b, it, narrow):
    k, options = b.k, []
    rows = [it, *it["also"]]
    if it["part"]:
        _lead_arcs(b, it, narrow, [{"c": o["c"], "r": it["r"], "a": [a, c]} for o in rows for a, c in zip(o["angles"], o["angles"][1:])])
        return
    for o in rows:
        x, y = o["c"][0] * k, o["c"][1] * k
        far = max(math.hypot(px - x, py - y) for px in (0.0, b.wide) for py in (0.0, b.high))
        off = lambda a: min(min(a % 90, 90 - a % 90), min(abs((a - t + 90) % 180 - 90) for t in o["angles"]))
        room = min(12.0, 0.9 * max(off(a) for a in range(0, 360, 5)))
        for a in range(0, 360, 5):
            if off(a) < room:
                continue
            c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
            edge = min((((b.wide if c > 0 else 0.0) - x) / c) if abs(c) > 1e-6 else far, (((b.high if s > 0 else 0.0) - y) / s) if abs(s) > 1e-6 else far)
            for reach in (it["r"] * k + 8, it["r"] * k + 16, edge + 5, edge + 12, edge + 20, edge + 30):
                if reach < it["r"] * k + 5:
                    continue
                m = marks.moved(marks.across(it["r"] * k, a, reach, it["words"], 1 if c > 0 else -1), x, y)
                options.append((m, 0.05 * (reach - it["r"] * k)))
    b.best(it, options, narrow)


def _rim(b, x, y, a, e):
    far = 0.0
    for p, _q in b.grid.segs:
        d = math.dist(p, (x, y))
        if d > far and (math.degrees(math.atan2(p[1] - y, p[0] - x)) - a) % 360 <= e - a:
            far = d
    return far


def _angle(b, it, beside=()):
    k, options, outer, inner = b.k, [], it["r"] * b.k, it.get("r0", it["r"]) * b.k
    within = [(outer + far, far) for far in (8, 12, 16, 20, 26, 32, 40)]
    if inner < outer:
        within += [(inner - far, far) for far in (6, 9, 13, 18, 24, 30)]
    else:
        within += [(outer * (1 - share), outer * share) for share in (0.2, 0.3, 0.4, 0.5, 0.6)]
    n, rows = 0, [(o["c"], o["spots"]) for o in (it, *it.get("also", ()))]
    for c, spots in [row for row in rows if any(math.dist(row[0], o) < 0.01 for o in beside)] or rows:
        for a, e in spots:
            rim = _rim(b, c[0] * k, c[1] * k, a, e)

            for r, far in within + [(rim + more, 2.0 * (rim - outer) + more) for more in (8, 12, 16, 24, 32) if rim > outer + 1]:
                for share in (0.5, 1.5, -0.5, 0.3, 0.7, 0.4, 0.6, 0.2, 0.8, 0.12, 0.88)[:11 if e - a > 100 else 5 if e - a > 60 else 3]:
                    if r > 10 and not rim - 2 < r < rim + 6:
                        options.append((functools.partial(b.angle, r, a, e, it["words"], c[0] * k, c[1] * k, share, it.get("under")),
                                        0.05 * far + 0.1 * (n > 1) + 0.4 * (share != 0.5)))
            n += 1
    b.best(it, options, False)


def _thick(b, it, narrow):
    tips = []
    for nx in range(1, 12):
        for ny in range(1, 6):
            x, y = b.wide * nx / 12, b.high * ny / 6
            if not b.grid.hits((x - 1.5, y - 1.5, x + 1.5, y + 1.5)) and b.solid(x / b.k, y / b.k):
                tips.append((x, y, ASKEW, 0.0))
    b.best(it, _leads(tips, it["words"], dot=True), narrow)


def _region(b, it):
    x0, y0, x1, y1 = (v * b.k for v in it["box"])
    x, y = (v * b.k for v in details.turned(((it["box"][0] + it["box"][2]) / 2, (it["box"][1] + it["box"][3]) / 2), it, True))
    r = max(math.hypot(x1 - x0, y1 - y0) / 2 + 0.8, 3.0)
    b.best(it, [(functools.partial(marks.region, x, y, r, a, reach, it["words"], under=it.get("under")), 0.12 * reach + (0.0 if 30 <= a % 90 <= 60 else 0.3))
                for a in ASKEW for reach in (5, 8, 12, 17, 24, 32)])


def _depth(b, it, narrow):
    tips = []
    for n, spots in enumerate(it["at"][:8]):
        for u, v in spots:
            x, y = u * b.k, v * b.k
            tips.append((x, y, ASKEW, 0.05 * n + 2.0 * b.grid.hits((x - 1.0, y - 1.0, x + 1.0, y + 1.0))))
    b.best(it, _leads(tips, it["words"], dot=True, more=[it["under"]] if it["under"] else ()), narrow)


def _solid(part, name):
    lines = [c for line in part["views"][name]["lines"] for c in place.chords(line)]

    def inside(x, y):
        return sum((y1 <= y) != (y2 <= y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1) for (x1, y1), (x2, y2) in lines) % 2 == 1
    return inside


def _around(b, items):
    taken, beside = [0.0] * 4, []
    for it in items:
        _angle(b, it, beside)
        mark = b.marks[-1][1]
        x, y, r = mark["arcs"][0][:3]
        if r < _rim(b, x, y, mark["from"], mark["to"]):
            b.marks.pop()
            continue
        beside.append((x / b.k, y / b.k))
        x0, y0, x1, y1 = marks.extent(mark)
        taken = [max(a, f) for a, f in zip(taken, (-y0, y1 - b.high, -x0, x1 - b.wide))]
    return taken


def _whole(part, said, name, k):
    b = View(name, k, place.tidy(_lines(part, name, k), k))
    b.wide, b.high = (part["size"][a] * k for a, _s in milled.VIEWS[name][:2])
    b.hatch = [[(x * k, y * k) for x, y in loop] for loop in part["views"][name].get("hatch") or ()]
    b.solid = _solid(part, name)
    b.own = [i for i in said["items"] if i["view"] == name and "detail" not in i]
    _axes(b, part, name, said)
    return b


def _part_of(part, said, m, k):
    d = said["details"][m]
    name, box, own = d["view"], d["box"], [i for i in said["items"] if i.get("detail") == m]
    if "group" in d:
        lines = details.unbroken([milled.about(line, d["c"], d["turn"]) for line in part["views"][name]["lines"]], box)
        part = dict(part["groups"][d["group"]]["part"], views={name: {"lines": lines}})
        said = {"items": [{n: v for n, v in i.items() if n != "detail"} for i in own if "group" in i], "cells": []}
    whole, frame = _whole(part, said, name, k), [v * k for v in box]
    if "group" in d:
        (x0, y0, x1, y1), (u, v) = box, d["middle"]
        whole.axis(u * k, y0 * k, u * k, y1 * k)
        whole.axis(x0 * k, v * k, x1 * k, v * k)
    b = View(name, k, details.piece(place.tidy(_lines(part, name, k), k), box))
    b.detail, b.wide, b.high = d, frame[2] - frame[0], frame[3] - frame[1]
    b.hatch, b.thin = details.loops(whole.hatch, frame), details.piece(whole.thin, frame)
    b.thin += [["P", details.wave(p, q)] for p, q in details.edges(whole.grid.segs, frame)]
    for a in details.piece([["L", *axis] for axis in whole.axes], [frame[0] - OUT, frame[1] - OUT, frame[2] + OUT, frame[3] + OUT]):
        b.axis(*(v - OUT for v in a[1:]))
    b.own = [details.moved(i, d) for i in own]
    return b


def view(part, said, name, k, m=None):
    b = _whole(part, said, name, k) if m is None else _part_of(part, said, m, k)
    of = lambda kind: [i for i in b.own if i["kind"] == kind]
    b.inside = lambda x, y: -0.5 < x < b.wide + 0.5 and -0.5 < y < b.high + 0.5
    b.crowd = 5
    first = [FIRST] * 4
    for it in of("section"):
        at = it["at"] * k
        lo, hi = (0.0, b.high) if it["upright"] else (0.0, b.wide)
        b.best(it, [(functools.partial(marks.cut_line, at, lo, hi, it["words"], it["upright"], tails), 0.1 * sum(abs(t - 9) for t in tails))
                    for tails in itertools.product((9.0, 7.5, 11.0, 13.0, 15.0, 17.5, 20.0), repeat=2)])
        first[0 if it["upright"] else 2:2 if it["upright"] else 4] = [FIRST + 5] * 2
    bias = SIDES.get(name) if m is None else (0, 0.3, 0, 0.3)
    if bias is None:
        names = said["names"]
        bias = [2.0 if {"top", "cuty"} & set(names) else 0.0, 2.0 if "bottom" in names else 0.3,
                2.0 if "right" in names else 0.0, 2.0 if {"left", "cutx"} & set(names) else 0.3]
    else:
        bias = list(bias)
    around = _around(b, of("angle"))
    first = [max(f, a + NEXT - 1 if a > 0 else 0) for f, a in zip(first, around)]
    bias = [c + 0.2 * a for c, a in zip(bias, around)]
    stand, outside = list(b.marks), set()
    while True:
        chains, inner = {}, []
        for it in of("size"):
            mark = _inside(b, it) if it["id"] not in outside else None
            if mark:
                b.add(it, mark)
                inner.append(it)
            else:
                chains.setdefault((it["level"], it["chain"]), []).append(it)
        for level in (True, False):
            others, base, sizes = _many([c for (lv, _n), c in chains.items() if lv == level], k)
            edge, against = (b.high, bias[:2]) if level else (b.wide, bias[2:])
            sides = _sided(b, others, level, edge, against)
            rows = _shared(b, base, sizes, sides, level, edge, against) if sizes else ((), ())
            for n, side in enumerate((-1, 1)):
                _put(b, sides[n], side, level, edge, first[(0 if level else 2) + n], rows[n])
        lost = {it["id"] for it in inner if not _again(b, it)}
        if not lost:
            return b
        outside |= lost
        b.marks, b.index = list(stand), None


def finish(b, said, narrow=False):
    of = lambda kind: [i for i in b.own if i["kind"] == kind]
    for it in of("region"):
        _region(b, it)
    for it in of("width"):
        _widths(b, it)
    for it in of("rib"):
        _ribs(b, it)
    for it in of("bow"):
        _bows(b, it)
    there = {id(it) for it, _m in b.marks}
    for it in of("angle"):
        if id(it) not in there:
            _angle(b, it)
    for it in of("circle"):
        _circle(b, it, narrow)
    for it in sorted(of("holes"), key=lambda i: (len(i["at"]), -i["r"])):
        _lead_holes(b, it, narrow)
    for it in of("chamfer"):
        _lead_chamfers(b, it, narrow)
    for it in of("radius"):
        _lead_arcs(b, it, narrow)
    for it in of("thick"):
        _thick(b, it, narrow)
    for it in of("depth"):
        _depth(b, it, narrow)
    b.settle()
    for it in of("title"):
        b.add(it, marks.title(it["words"], b.wide / 2, b.box()[3] + 4, turned=bool(it.get("turned"))))
    return b


def arranged(row, gap):
    box = {b.view: b.box() for b in row}
    at, front = {"front": (0.0, 0.0)}, box["front"]
    x0, y0, x1, y1 = front
    for v in ("left", "cutx", "back"):
        if v in box:
            at[v] = (x1 + gap - box[v][0], 0.0)
            x1 = at[v][0] + box[v][2]
    if "right" in box:
        at["right"] = (x0 - gap - box["right"][2], 0.0)
    for v in ("top", "cuty"):
        if v in box:
            at[v] = (0.0, y0 - gap - box[v][3])
            y0 = at[v][1] + box[v][1]
    if "bottom" in box:
        at["bottom"] = (0.0, y1 + gap - box["bottom"][1])
    return [[(b, *at[b.view]) for b in row]]


def smallest(part):
    sizes, out = [2 * min(s["p"][1] for s in h["segs"] if s["kind"] == "cyl") for h in part["holes"]] + [2 * b["r"] for b in part["bows"]], []
    least = lambda sizes: max(min((v for v in sizes if v > 0.05), default=READ), 0.5)
    for rows in milled.places(part):
        out.append(least(sizes))
        flat = [r["at"] for r in rows if any(m[0] == "plane" for m in r["marks"])]
        sizes += [b - a for a, b in zip(flat, flat[1:])]
    return least(sizes), out[2], [smallest(g["part"])[0] for g in part["groups"]]


def _least(small, said):
    larger = said.get("details", ())
    own = {d["group"] for d in larger if "group" in d}
    return min([small[any("group" not in d for d in larger)], *(v for n, v in enumerate(small[2]) if n not in own)])


def _beside(taken, more, fmt, notes, near):
    (x0, y0, x1, y1), busy = place.field(fmt, notes)
    taken, out = busy + taken, {}
    for b in sorted(more, key=lambda b: -(b.box()[2] - b.box()[0]) * (b.box()[3] - b.box()[1])):
        q, best = b.box(), None
        w, h = q[2] - q[0], q[3] - q[1]
        if w > x1 - x0 - 2 * place.MARGIN or h > y1 - y0 - 2 * place.MARGIN:
            return None
        for ny in range(31):
            for nx in range(31):
                x, y = x0 + place.MARGIN + (x1 - x0 - w - 2 * place.MARGIN) * nx / 30, y0 + place.MARGIN + (y1 - y0 - h - 2 * place.MARGIN) * ny / 30
                if any(place.boxes_overlap((x, y, x + w, y + h), o, 6.0) for o in taken):
                    continue
                far = math.dist((x + w / 2, y + h / 2), near(b))
                if best is None or far < best[0]:
                    best = (far, x, y)
        if best is None:
            return None
        out[id(b)] = [best[1] - q[0], best[2] - q[1]]
        taken.append((best[1], best[2], best[1] + w, best[2] + h))
    return [out[id(b)] for b in more]


def stand(row, more, fmt, notes, iso, k):
    if not more:
        return place.stand(row, fmt, notes, arranged, iso, k)
    best, size = (None, None), lambda spare: spare["scale"][0] / spare["scale"][1] if spare else 0.0
    for lean in (None, (-1, 1), (-1, -1), (1, 1)):
        at = place.fit(row, fmt, notes, arranged, lean)
        if at is None:
            break
        own = {b.view: (b, x, y) for b, (x, y) in zip(row, at)}

        def near(b):
            parent, x, y = own[b.view]
            box = b.detail["box"]
            u, v = details.turned(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), b.detail, True)
            return x + u * parent.k, y + v * parent.k
        spots = _beside([(x + q[0], y + q[1], x + q[2], y + q[3]) for b, (x, y) in zip(row, at) for q in (b.box(),)], more, fmt, notes, near)
        if spots is None:
            continue
        spare = place._spare(row + more, at + spots, fmt, notes, iso, k) if iso else None
        if best[0] is None or size(spare) > size(best[1]) + 1e-9:
            best = (at + spots, spare)
        if size(best[1]) > k - 1e-9 or not iso:
            break
    return best


def span(part, said, k):
    (x, y, z), names = part["size"], said["names"]
    return ((x + sum(z for v in ("left", "right", "cutx") if v in names) + (x if "back" in names else 0)) * k,
            (y + sum(z for v in ("top", "bottom", "cuty") if v in names)) * k)


def _larger(part, said, narrow):
    return [finish(view(part, said, d["view"], d["scale"][0] / d["scale"][1], m), said, narrow) for m, d in enumerate(said.get("details", ()))]


def one(part, said, notes, fmt, sc, iso):
    k = sc[0] / sc[1]
    for own in details.ways(part, said, k)[::-1]:
        row = [view(part, own, name, k) for name in own["names"]]
        if place.fit(row, fmt, notes, arranged) is None:
            continue
        row = [finish(b, own, True) for b in row]
        more = _larger(part, own, True)
        at, spare = stand(row, more, fmt, notes, iso and part["views"]["iso"]["lines"], k)
        if at:
            return {"format": fmt, "scale": sc, "blocks": row + more, "at": at, "narrow": (0, True, 0), "iso": spare, "said": own}
    return None


def choose(part, plans, notes, formats, scale=None, iso=False, skip=()):
    small, size = smallest(part), max(part["size"][:2])
    tries, apart = [], {}
    for fmt in formats:
        (x0, y0, x1, y1), _busy = place.field(fmt, notes)
        for sc in place.scales(scale):
            k = sc[0] / sc[1]
            cost = FORMAT_COST[fmt] + 1.5 * max(0.0, 1 - size * k / 60)
            cost += 0.8 * max(0.0, -math.log2(k)) + 0.5 * max(0.0, math.log2(k))
            for n, said in enumerate(plans):
                wide, high = span(part, said, k)
                if wide + 15 * len(said["names"]) > x1 - x0 or high + 20 > y1 - y0:
                    continue
                if (sc, n) not in apart:
                    apart[sc, n] = details.ways(part, said, k)
                for large, row in enumerate(apart[sc, n]):
                    more = 0.4 * len(row["details"]) if "details" in row else 3.0 * (len(apart[sc, n]) - 1)
                    more += place.unread(_least(small, row) * k)
                    tries += [(cost + 0.3 * narrow + more, len(tries), fmt, sc, n, narrow, large) for narrow in (False, True)]
    bare, known, best = {}, {}, None

    def views(sc, n, large):
        if (sc, n, large) not in bare:
            bare[sc, n, large] = [view(part, apart[sc, n][large], name, sc[0] / sc[1]) for name in plans[n]["names"]]
        return bare[sc, n, large]
    if tries and len(plans[0]["items"]) > CROWD:
        fmt = max((t[2] for t in tries), key=FORMAT_COST.get)
        own = sorted({t[3] for t in tries if t[2] == fmt and t[4] == 0}, key=lambda sc: sc[0] / sc[1])
        if own and not any(place.fit(views(sc, 0, 0), fmt, notes, arranged) for sc in {own[len(own) // 2], own[0]}):
            return None
    for cost, _n, fmt, sc, n, narrow, large in sorted(tries):
        if best and cost >= best["cost"] or progress.late(1 if best else place.FIRST_ONE):
            break
        if (fmt, sc, (n, narrow, large)) in skip:
            continue
        key, k, said = (sc, n, narrow, large), sc[0] / sc[1], apart[sc, n][large]
        if key not in known:
            if place.fit(views(sc, n, large), fmt, notes, arranged) is None:
                continue
            known[key] = [finish(b.copy(), said, narrow) for b in views(sc, n, large)] + _larger(part, said, narrow)
        main = known[key][:len(said["names"])]
        at, spare = stand(main, known[key][len(main):], fmt, notes, iso and part["views"]["iso"]["lines"], k)
        if at is None:
            continue
        cost += 3 * sum(len(b.faults()) for b in known[key]) + place.empty(known[key], fmt, notes, spare)
        if best is None or cost < best["cost"]:
            best = {"format": fmt, "scale": sc, "blocks": known[key], "at": at, "cost": cost, "narrow": (n, narrow, large), "iso": spare, "said": said}
    return best
