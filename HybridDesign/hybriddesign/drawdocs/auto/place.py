# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Where everything stands: a view at a scale with its dimensions and leaders, then the scale and the format of the sheet."""
import math

from .. import progress
from ..eskd.eskd_pdf import FORMATS, boxes_overlap, seg_hits_box
from ..standards import current as standard
from ..standards.eskd import Standard as ESKD
from . import ink, marks, plan, turned

FIRST, NEXT = 10.0, 8.0
OUT = 3.0
CLEAR = 0.7
APART = 2.5
ONE_LINE, SHARED = 1.0, 1.5
MARGIN = 5.0
FORMAT_COST = {"A4": 0.0, "A3": 1.5, "A2": 4.0, "A1": 7.0, "A0": 11.0}
READ = 3.0
EMPTY, FULL = 2.0, 0.55
FIRST_ONE = 1.5


def scaled(line, k):
    if line[0] == "L":
        return ["L"] + [v * k for v in line[1:]]
    if line[0] == "A":
        return ["A", line[1] * k, line[2] * k, line[3] * k, line[4], line[5]]
    return ["P", [[x * k, y * k] for x, y in line[1]]]


def chords(line):
    if line[0] == "L":
        return [((line[1], line[2]), (line[3], line[4]))]
    if line[0] == "A":
        cx, cy, r, a, sweep = line[1:]
        n = max(2, math.ceil(abs(sweep) / 10))
        pts = [(cx + r * math.cos(math.radians(a + sweep * i / n)), cy + r * math.sin(math.radians(a + sweep * i / n)))
               for i in range(n + 1)]
    else:
        pts = [tuple(p) for p in line[1]]
    return list(zip(pts, pts[1:]))


def _cross(a, b):
    (x1, y1, x2, y2), (x3, y3, x4, y4) = a, b
    side = lambda ax, ay, bx, by, px, py: (bx - ax) * (py - ay) - (by - ay) * (px - ax)
    d1, d2 = side(x1, y1, x2, y2, x3, y3), side(x1, y1, x2, y2, x4, y4)
    d3, d4 = side(x3, y3, x4, y4, x1, y1), side(x3, y3, x4, y4, x2, y2)
    e = 1e-3
    return (d1 > e and d2 < -e or d1 < -e and d2 > e) and (d3 > e and d4 < -e or d3 < -e and d4 > e)


def _gap(a, b):
    if _cross(a, b):
        return 0.0

    def off(px, py, x1, y1, x2, y2):
        dx, dy = x2 - x1, y2 - y1
        size = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / size)) if size > 1e-12 else 0.0
        return math.hypot(px - x1 - t * dx, py - y1 - t * dy)
    return min(off(*a[:2], *b), off(*a[2:], *b), off(*b[:2], *a), off(*b[2:], *a))


def _along(a, b):
    u, v = (a[2] - a[0], a[3] - a[1]), (b[2] - b[0], b[3] - b[1])
    size = math.hypot(*u) * math.hypot(*v)
    return size > 1e-9 and abs(u[0] * v[1] - u[1] * v[0]) < 0.17 * size and _gap(a, b) < 1.5


def beside(a, b, near):
    (x1, y1, x2, y2), (x3, y3, x4, y4) = a, b
    size, other = math.hypot(x2 - x1, y2 - y1), math.hypot(x4 - x3, y4 - y3)
    if size < 1e-9 or other < 1e-9:
        return 0.0
    c, s = (x2 - x1) / size, (y2 - y1) / size
    p, q = ((x - x1) * c + (y - y1) * s for x, y in ((x3, y3), (x4, y4)))
    off = [(y - y1) * c - (x - x1) * s for x, y in ((x3, y3), (x4, y4))]
    if abs(off[1] - off[0]) > 0.17 * other or min(abs(v) for v in off) > near:
        return 0.0
    return max(0.0, min(size, max(p, q)) - max(0.0, min(p, q)))


def _over(mark):
    return "tip" in mark and any(seg_hits_box(mark["lines"][0][:2], mark["lines"][0][2:], _grown(b, -0.2)) for b in mark["boxes"])


def _grown(b, pad):
    return b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad


def runs(mark):
    out = []
    for x1, y1, x2, y2 in mark["lines"][mark["ext"]:] if "tip" not in mark else ():
        if abs(y2 - y1) < 0.01:
            out.append((True, y1, *sorted((x1, x2))))
        elif abs(x2 - x1) < 0.01:
            out.append((False, x1, *sorted((y1, y2))))
    return out


def clash(a, c):
    for m, o in ((a, c), (c, a)):
        for box in m["boxes"]:
            wide = _grown(box, 0.25)
            if any(boxes_overlap(wide, q) for q in o["boxes"]) or any(seg_hits_box(s[:2], s[2:], wide) for s in marks.every(o)):
                return True
    return any(p[0] == q[0] and abs(p[1] - q[1]) < ONE_LINE and min(p[3], q[3]) - max(p[2], q[2]) > SHARED for p in runs(a) for q in runs(c))


def tidy(lines, k, least=0.8):
    rings, turns = {}, {}
    ring = lambda line: (round(line[1], 2), round(line[2], 2), round(line[3], 3))
    for line in lines:
        if line[0] == "A":
            turns[ring(line)] = turns.get(ring(line), 0.0) + abs(line[5])
    for n, line in enumerate(lines):
        if line[0] == "A" and turns[ring(line)] > 359:
            rings.setdefault((round(line[1], 2), round(line[2], 2)), []).append((line[3], n))
    edge = max((line[3] for line in lines if line[0] == "A" and math.hypot(line[1], line[2]) < 0.01), default=0.0)
    gone = set()
    for (x, y), rows in rings.items():
        rows.sort(reverse=math.hypot(x, y) < 0.01)
        kept = []
        for r, n in rows:
            if any(1e-6 < abs(r - o) * k < least for o in kept):
                gone.add(n)
            else:
                kept.append(r)
    return [line for n, line in enumerate(lines) if n not in gone or line[3] == edge]


class Block:
    def __init__(self, view, k, lines):
        self.view, self.k = view, k
        self.lines = [scaled(x, k) for x in lines]
        self.thin, self.axes, self.rings, self.hatch = [], [], [], []
        self.axis_ink, self.bounds = None, None
        self.marks = []
        self.options = {}
        self.grid = ink.Ink((p, q) for line in self.lines for p, q in chords(line))
        self.inside = lambda x, y: False
        self.crowd = 14

    def image(self):
        if hasattr(self, "wide"):
            return 0.0, 0.0, self.wide, self.high
        pts = [p for line in self.lines for piece in chords(line) for p in piece]
        return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)

    def axis(self, x1, y1, x2, y2):
        self.axes.append((x1, y1, x2, y2))

    def middles(self):
        if self.axis_ink is None or len(self.axis_ink.segs) != len(self.axes):
            self.axis_ink = ink.Ink((a[:2], a[2:]) for a in self.axes)
        return self.axis_ink

    def reach(self, x, y, deg, r):
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        ends = []
        for x1, y1, x2, y2 in self.axes:
            if max(abs((u - x) * s - (v - y) * c) for u, v in ((x1, y1), (x2, y2))) > 0.05:
                continue
            lo, hi = sorted((u - x) * c + (v - y) * s for u, v in ((x1, y1), (x2, y2)))
            if hi > 0:
                ends += [r] if lo <= r <= hi else [max(lo, 0.0), hi]
        return min(ends, key=lambda e: abs(e - r), default=None)

    def angle(self, r, a, b, words, x=0.0, y=0.0, share=0.5, under=None):
        return marks.moved(marks.angular(r, a, b, words, ends=[self.reach(x, y, t, r) for t in (a, b)], share=share, under=under), x, y)

    def ringed(self, box):
        n = 0
        for r, angles, *more in self.rings:
            x, y, part = more or (0.0, 0.0, False)
            near = math.hypot(max(box[0] - x, 0.0, x - box[2]), max(box[1] - y, 0.0, y - box[3]))
            if near < r < max(math.hypot(u - x, v - y) for u in (box[0], box[2]) for v in (box[1], box[3])):
                turn = math.degrees(math.atan2((box[1] + box[3]) / 2 - y, (box[0] + box[2]) / 2 - x)) - angles[0]
                n += not part or -10 < (turn + 10) % 360 - 10 < angles[-1] - angles[0] + 10
        return n

    def cost(self, mark, but=None):
        c = 0.0
        others = [m for i, m in self.marks if m is not but]
        for box in mark["boxes"]:
            wide = _grown(box, CLEAR)
            c += 30 * (self.grid.hits(wide) + self.ringed(wide)) + 5 * sum(seg_hits_box(a[:2], a[2:], wide) for a in self.axes)
            for m in others:
                c += 100 * sum(boxes_overlap(wide, o) for o in m["boxes"])
                c += 2 * sum(boxes_overlap(_grown(box, APART), o) for o in m["boxes"])
                c += 30 * sum(seg_hits_box(s[:2], s[2:], wide) for s in marks.every(m))
            if self.inside((box[0] + box[2]) / 2, (box[1] + box[3]) / 2):
                c += self.crowd
        led = "tip" in mark
        c += 100 * _over(mark)
        for s in marks.every(mark):
            for m in others:
                c += 60 * sum(seg_hits_box(s[:2], s[2:], _grown(o, 0.4)) for o in m["boxes"])
                if led:
                    c += sum((3 if n < m["ext"] else 8) * (_gap(s, o) < 1.2) for n, o in enumerate(marks.every(m)))
                    c += 8 * sum(_along(s, o) for o in marks.every(m))
                else:
                    c += 6 * sum(_cross(s, o) for o in marks.every(m))
            c += 8 * sum(_along(s, a) for a in self.axes) if led else 0
            if led:
                c += 8 * any(_along(s, (*p, *q)) for p, q in self.grid.along(s[:2], s[2:], ink.PAD))
            c += 0.4 * sum(_cross(s, (*p, *q)) for p, q in self.grid.along(s[:2], s[2:]))
        return c

    def add(self, item, mark):
        self.marks.append((item, mark))

    def pick(self, options):
        return min(options, key=lambda o: o[1] + self.cost(o[0]))[0]

    def best(self, item, options):
        self.options[id(item)] = options
        mark = self.pick(options)
        self.add(item, mark)
        return mark

    def settle(self):
        for _round in range(2):
            moved = False
            for n, (item, mark) in enumerate(self.marks):
                if id(item) in self.options and self._reads(n) is not None:
                    self.marks.pop(n)
                    new = self.pick(self.options[id(item)])
                    moved |= new is not mark
                    self.marks.insert(n, (item, new))
            if not moved:
                break

    def _reads(self, n):
        mark = self.marks[n][1]
        for box in mark["boxes"]:
            wide = _grown(box, 0.25)
            others = [m for _i, m in self.marks if m is not mark]
            if self.grid.hits(wide) or any(seg_hits_box(s[:2], s[2:], wide) for m in others for s in marks.every(m)) or _over(mark):
                return "линии"
            if any(boxes_overlap(wide, o) for m in others for o in m["boxes"]):
                return "другой надписи"
        return None

    def faults(self):
        found = [(item, self._reads(n)) for n, (item, _m) in enumerate(self.marks)]
        out = ["«%s» стоит на %s" % (item["words"], what) for item, what in found if what]
        rows = {}
        for item, m in self.marks:
            for level, at, lo, hi in runs(m):
                rows.setdefault(level, []).append((at, lo, hi, item))
        for own in rows.values():
            own.sort(key=lambda r: r[:3])
            for n, (at, lo, hi, item) in enumerate(own):
                for at2, lo2, hi2, other in own[n + 1:]:
                    if at2 - at > ONE_LINE:
                        break
                    if other is not item and min(hi, hi2) - max(lo, lo2) > SHARED:
                        out.append("размерные линии «%s» и «%s» лежат одна на другой" % (item["words"], other["words"]))
        return out

    def box(self):
        now = len(self.lines), len(self.thin)
        if self.bounds is None or self.bounds[0] != now:
            pts = [p for line in self.lines + self.thin for piece in chords(line) for p in piece]
            self.bounds = now, [f(p[n] for p in pts) for n in (0, 1) for f in (min, max)] if pts else []
        xs, ys = self.bounds[1][:2], self.bounds[1][2:]
        for a in self.axes:
            xs += [a[0], a[2]]
            ys += [a[1], a[3]]
        for _i, m in self.marks:
            b = marks.extent(m)
            xs += [b[0], b[2]]
            ys += [b[1], b[3]]
        return min(xs), min(ys), max(xs), max(ys)


def _outer(profile, x):
    r = turned.radii(profile, x)
    return r[-1] if r else 0.0


def thin(main, thread, k, inner=True):
    gap = abs((thread["nominal"] / 2 if inner else thread["root"]) - main)
    gap = max(gap, min(0.8 / k, thread["pitch"] or 2 * gap))
    return main + gap if inner else main - gap


def core(segs):
    r = min(s["p"][1] for s in segs if s["kind"] == "cyl")
    return [s for s in segs if s["kind"] == "cyl" and abs(s["p"][1] - r) < 1e-3]


def unbevelled(lines, threads):
    return [line for line in lines if line[0] != "A" or not any(abs(line[1] - x) < 0.01 and abs(line[2] - y) < 0.01 and any(
        abs(line[3] - r) < 0.01 for r in rims) for x, y, rims in threads)]


def rims(segs, thread):
    if not thread or thread.get("inferred"):
        return []
    r = core(segs)[0]["p"][1]
    ends = [(s["kind"], *sorted((s["p"][1], s["q"][1]))) for s in (segs[0], segs[-1])]
    return [hi for kind, lo, hi in ends if kind == "cone" and abs(lo - r) < 1e-3 and hi < thread["nominal"] / 2 + (thread["pitch"] or thread["nominal"] / 2 - r)]


def _threads(part, k):
    out = []
    cut = part["views"]["main"]["cut"]
    for half, way in ((0, 1), (1, -1)) if cut else ():
        for g in part["holes"]:
            th = g.get("thread")
            if not th or th.get("inferred") or not _in_cut(g, cut[half]):
                continue
            for x0, x1, r in _thread_spans(g["segs"], th, k):
                out += [["L", x0 * k, (way * g["r"] + s * r) * k, x1 * k, (way * g["r"] + s * r) * k] for s in (1, -1)]
    for g in part["radials"]:
        for a in g["angles"]:
            side = plan.side(g, a, part["views"]["main"])
            for x in g["xs"] if side else ():
                out += _across_thread(g, x * k, 0.0, 0.0, side, k)
    for s in part["profile"]:
        th = s.get("thread")
        if th and not th.get("inferred") and (cut or not s["inner"]):
            r = thin(s["p"][1], th, k, s["inner"])
            x0, x1 = th["x"] or (s["p"][0], s["q"][0])
            if s["inner"]:
                x0, x1 = max(x0, s["p"][0]), min(x1, s["q"][0])
            out += [["L", x0 * k, y * r * k, x1 * k, y * r * k] for y in (1, -1)]
    return out


def thread_ends(hole, k):
    own, th = core(hole["segs"]), hole.get("thread")
    return [(t, thin(own[0]["p"][1], th, k)) for t, _n in turned.borders(th, own[0]["p"][0], own[-1]["q"][0])]


def _borders(part, name, k):
    out, view = [], part["views"][name]
    if name == "main":
        for half, way in ((0, 1), (1, -1)) if view["cut"] else ():
            for g in part["holes"]:
                if _in_cut(g, view["cut"][half]):
                    out += [["L", x, way * g["r"] - r, x, way * g["r"] + r] for x, r in thread_ends(g, k)]
        for s in part["profile"] if view["cut"] else [s for s in part["profile"] if not s["inner"]]:
            for x, _n in turned.borders(s.get("thread"), s["p"][0], s["q"][0]):
                r = s["p"][1]
                if s["inner"] or not view["cut"]:
                    r = thin(r, s["thread"], k) if s["inner"] else r
                    out.append(["L", x, -r, x, r])
                else:
                    out += [["L", x, way * thin(r, s["thread"], k, False), x, way * r] for way in (1, -1)]
    turns = [(g, x, 0.0, a) for g in part["radials"] for a in g["angles"] for x in g["xs"]] if name == "main" else [
        (part["radials"][n], 0.0, 0.0, a) for n in view["radials"] for a in part["radials"][n]["angles"]]
    for g, x, y, a in turns:
        side = plan.side(g, a, view) if name == "main" else 1
        c, s = (0.0, side) if name == "main" else (math.cos(math.radians(a)), math.sin(math.radians(a)))
        for t, r in thread_ends(g, k) if side else ():
            out.append(["L", x + t * c - r * s, y + t * s + r * c, x + t * c + r * s, y + t * s - r * c])
    return out


def _across_thread(g, x, y, c, s, k):
    th = g.get("thread")
    if not th or th.get("inferred"):
        return []
    turn = lambda far, r: [x + (far * c - r * s) * k, y + (far * s + r * c) * k]
    return [["L", *turn(a, w * r), *turn(b, w * r)] for a, b, r in _thread_spans(g["segs"], th, k) for w in (1, -1)]


def _thread_spans(segs, thread, k):
    for s in core(segs):
        x0, x1 = s["p"][0], s["q"][0]
        if thread["x"]:
            x0, x1 = max(x0, thread["x"][0]), min(x1, thread["x"][1])
        if x1 > x0:
            yield x0, x1, thin(s["p"][1], thread, k)


def _in_cut(group, angle):
    return any(abs((a - angle + 180) % 360 - 180) < 1e-2 for a in group["angles"])


def _main(part, items, k, narrow):
    profile, view = part["profile"], part["views"]["main"]
    b = Block("main", k, view["lines"] + _borders(part, "main", k))
    length, radius = part["length"] * k, part["radius"] * k
    b.hatch = [[(x * k, y * k) for x, y in loop] for loop in view["hatch"]]
    b.inside = lambda x, y: 0 < x < length and abs(y) < _outer(profile, x / k) * k
    b.thin = _threads(part, k)
    b.axis(-OUT, 0, length + OUT, 0)
    for half, way in ((0, 1), (1, -1)) if view["cut"] else ():
        for g in part["holes"]:
            if _in_cut(g, view["cut"][half]):
                y = way * g["r"] * k
                b.axis(g["segs"][0]["p"][0] * k - OUT, y, max(s["q"][0] for s in g["segs"]) * k + OUT, y)
    for g in part["radials"]:
        lo, hi = g["segs"][0]["p"][0] * k - OUT, g["segs"][-1]["q"][0] * k + OUT
        for side in {plan.side(g, a, view) for a in g["angles"]}:
            for x in g["xs"]:
                if side:
                    b.axis(x * k, side * lo, x * k, side * hi)
                elif side == 0:
                    r = max(s[e][1] for s in g["segs"] for e in "pq") * k + OUT
                    b.axis(x * k, -r, x * k, r)
                    th = g.get("thread")
                    if th and not th.get("inferred"):
                        b.thin.append(["A", x * k, 0.0, thin(core(g["segs"])[0]["p"][1], th, k) * k, 100.0, 270.0])
                else:
                    b.axis(x * k, -hi, x * k, hi)
    kind = lambda name: [i for i in items if i["view"] == "main" and i["kind"] == name]
    cuts = [(i, max(_outer(profile, x) for x in i["x"]) * k) for i in kind("section")]

    def stand(sides):
        b.marks = []
        reach = radius
        risers = [e[0] * k for i in kind("len") for e in (i["p"], i["q"])]
        for it, r in cuts:
            x0, x1 = it["x"]
            m = b.best(it, [(marks.cutting((x0 + (x1 - x0) * n / 12) * k, far, it["words"], tail),
                             0.05 * abs(n - 6) + (0 if far == r else 1.5) + 0.1 * abs(tail - 9) + 4 * _beside_risers(
                                 (x0 + (x1 - x0) * n / 12) * k - tail - 1, marks.width(it["words"], 5.0), risers))
                            for n in range(13 if x1 > x0 else 1) for far in dict.fromkeys((r, radius)) for tail in (9.0, 7.5, 6.5, 11.0, 13.0)])
            reach = max(reach, marks.extent(m)[3] + 2 - FIRST)
        _diameters(b, kind("dia"), sides, length, profile)
        _lengths(b, kind("len"), kind("chamfer"), length, reach)
        count = [sum(v == side for v in sides.values()) for side in ("left", "right")]
        return sum(b.cost(m, m) for _i, m in b.marks) + 0.6 * max(count) + 0.2 * min(count)
    sides = _sides(kind("dia"), length, k)
    known = stand(sides)
    for it in sorted((i for i in kind("dia") if len(i["ways"]) == 2), key=lambda i: -i["r"])[:6]:
        other = dict(sides, **{it["id"]: "right" if sides[it["id"]] == "left" else "left"})
        cost = stand(other)
        if cost < known - 0.5:
            sides, known = other, cost
    stand(sides)
    for it in kind("chamfer"):
        if it["leg"] * k <= 1.2:
            _lead_chamfer(b, it, profile, narrow)
    for it in kind("radius"):
        _lead_radius(b, it, narrow)
    for it in kind("radial"):
        _lead_radial(b, it, narrow)
    b.settle()
    return b


def _beside_risers(right, w, risers):
    return sum(right - w - 0.5 < x < right + 0.5 for x in risers)


def _sides(items, length, k):
    sides, count = {}, {"left": 0, "right": 0}
    away = lambda i, s: i["ways"][s] * k if s == "left" else length - i["ways"][s] * k
    for it in sorted((i for i in items if i["ways"]), key=lambda i: (len(i["ways"]), -i["r"])):
        sides[it["id"]] = min(it["ways"], key=lambda s: count[s] + 0.05 * away(it, s))
        count[sides[it["id"]]] += 1
    return sides


def _diameters(b, items, sides, length, profile):
    k = b.k
    for side in ("left", "right"):
        rows = sorted((i for i in items if sides.get(i["id"]) == side), key=lambda i: -i["r"])
        for n, it in enumerate(rows):
            lane = len(rows) - 1 - n
            at = -FIRST - NEXT * lane if side == "left" else length + FIRST + NEXT * lane
            x, r = it["ways"][side] * k, it["r"] * k
            w = marks.width(it["words"])
            options = []
            if 2 * r >= w + 1:
                step = w / 2 + 1.5
                spots = [0.0] if len(rows) < 2 or 2 * r < 2 * w + 2 * marks.ARROW + 5 else [step if lane % 2 else -step]
                options += [(t, 0) for t in spots]
            else:
                for far in range(0, 40, 2):
                    options += [(s * (r + marks.ARROW + 1 + far + w / 2), 0.2 * far + (0 if s > 0 else 0.1)) for s in (1, -1)]
            b.best(it, [(marks.linear((x, -r), (x, r), at, it["words"], False, t), against) for t, against in options])
    for it in items:
        if it["ways"]:
            continue
        (x0, x1), r = it["x"], it["r"] * k
        w = marks.width(it["words"])
        options = []
        for share in (0.5, 0.3, 0.7):
            x = (x0 + (x1 - x0) * share) * k
            spots = [r * s for s in (0.0, 0.3, -0.3, 0.55, -0.55, 0.75, -0.75) if abs(r * s) + w / 2 < r - 0.3]

            past = max(r, _outer(profile, x / k) * k)
            spots += [s * (past + marks.ARROW + 1 + far + w / 2) for far in range(0, 45, 3) for s in (1, -1)]
            options += [(marks.linear((x, -r), (x, r), x, it["words"], False, t), abs(share - 0.5) + 0.01 * abs(t) + (2 if abs(t) > r else 0))
                        for t in spots]
        b.best(it, options)


def _number(a, c, w, stops, later):
    room, whole, options = c - a, (min(stops) + max(stops)) / 2, []
    run = lambda t, lines: sum(t - w / 2 - 0.9 < s < t + w / 2 + 0.9 for s in lines)
    if room >= w + 1:
        inward = room >= w + 2 * marks.ARROW + 0.8
        spare = (room - w) / 2 - (marks.ARROW + 0.4 if inward else 0.5)
        lo, hi = (a, c) if inward else (a - marks.ARROW - 2, c + marks.ARROW + 2)
        shifts = [n * 0.5 * way for n in range(int(max(0.0, spare) / 0.5) + 1) for way in (1, -1)]
        options = [(10 * run((a + c) / 2 + d, later) + 0.02 * abs(d), (a + c) / 2 + d, lo, hi) for d in shifts]
    for way in (1, -1):
        t = c + marks.ARROW + 1 + w / 2 if way > 0 else a - marks.ARROW - 1 - w / 2
        span = (a - marks.ARROW - 2, t + w / 2 + 1) if way > 0 else (t - w / 2 - 1, c + marks.ARROW + 2)
        options.append((10 * run(t, stops) + 3 - 0.001 * abs(t - whole), t, *span))
    return min(options, key=lambda o: o[0])[1:]


def _level(b, rows, below, radius):
    if not rows:
        return
    k = b.k
    way = -1 if below else 1
    stops = [e[0] * k for row in rows for e in row[1:3]]
    lanes, placed = [], []
    rows = sorted(rows, key=lambda row: abs(row[2][0] - row[1][0]))
    for m, (it, p, q, words, out) in enumerate(rows):
        later = [e[0] * k for row in rows[m + 1:] for e in row[1:3]]
        a, c = sorted((p[0] * k, q[0] * k))
        w = marks.width(words)
        if out:
            t = c + marks.ARROW + 1 + w / 2 if out > 0 else a - marks.ARROW - 1 - w / 2
            lo, hi = (a - marks.ARROW - 2, t + w / 2 + 1) if out > 0 else (t - w / 2 - 1, c + marks.ARROW + 2)
        else:
            t, lo, hi = _number(a, c, w, stops, later)
        n = 0
        for m, row in enumerate(lanes):
            if any(lo < h - 1e-6 and hi > l + 1e-6 for l, h in row):
                n = m + 1
        if n == len(lanes):
            lanes.append([])
        lanes[n].append((lo, hi))
        placed.append((it, p, q, words, t, n))
    for it, p, q, words, t, n in sorted(placed, key=lambda row: -row[5]):
        ends = [(e[0] * k, way * e[1] * k) for e in (p, q)]
        b.add(it, marks.linear(*ends, way * (radius + FIRST + NEXT * n), words, True, t))


def _lengths(b, items, chamfers, length, radius):
    k = b.k
    every = [(i, i["p"], i["q"], i["words"], None, i["zone"], i.get("side")) for i in items]
    for it in chamfers:
        if it["leg"] * k > 1.2:
            s = min(it["places"], key=lambda s: (s["inner"], min(s["p"][0], length / k - s["q"][0]), -s["p"][0]))
            middle = (s["p"][0] + s["q"][0]) / 2 * k
            every.append((it, s["p"], s["q"], it["words"], 1 if middle > length / 2 else -1, "inner" if s["inner"] else "outer", 0))
    kept, best = list(b.marks), None
    for under in ("outer", "inner"):
        for more in (0.0, 4.0) if any(i["kind"] == "section" for i, _m in kept) else (0.0,):
            b.marks = list(kept)
            for below in (True, False):
                _level(b, [row[:5] for row in every if (row[6] < 0 if row[6] else row[5] == under) == below], below, radius + more * below)
            new = b.marks[len(kept):]
            cost = sum(b.cost(m, m) for _i, m in new) + (0 if under == "outer" else 0.5) + 0.2 * more
            if best is None or cost < best[0]:
                best = (cost, b.marks)
    b.marks = best[1]


def _spots(tip, normal, turns, reaches, words):
    for turn in turns:
        a = math.radians(normal + turn)
        for reach in reaches:
            knee = (tip[0] + reach * math.cos(a), tip[1] + reach * math.sin(a))
            ways = (1, -1) if abs(math.cos(a)) < 0.2 else (1 if math.cos(a) > 0 else -1,)
            for way in ways:
                yield marks.leader(tip, knee, words, way), 0.12 * reach + 0.012 * abs(turn)


TURNS = (0, 15, -15, 30, -30, 45, -45, 60, -60)


def _within(b, options, narrow):
    if not narrow:
        return options
    x0, _y0, x1, _y1 = b.box()
    return [(m, c + 2 * (max(0.0, x0 - e[0]) + max(0.0, e[2] - x1))) for m, c in options for e in (marks.extent(m),)]


def _lead_chamfer(b, it, profile, narrow):
    options = []
    for s in it["places"]:
        (x0, r0), (x1, r1) = s["p"], s["q"]
        mid, d = ((x0 + x1) / 2, (r0 + r1) / 2), math.degrees(math.atan2(r1 - r0, x1 - x0))
        for normal in (d + 90, d - 90):
            c, n = math.cos(math.radians(normal)) * 0.02, math.sin(math.radians(normal)) * 0.02
            if turned.solid(profile, mid[0] + c, mid[1] + n):
                continue
            for way in (1, -1):
                tip = (mid[0] * b.k, way * mid[1] * b.k)
                options += [(m, c + (8 if s["inner"] else 0)) for m, c in _spots(tip, way * normal, TURNS, (8, 12, 17, 24, 32), it["words"])]
    b.best(it, _within(b, options, narrow))


def _lead_radius(b, it, narrow):
    options = []
    a0, a1 = it["a"]
    for share in (0.5, 0.3, 0.7):
        a = a0 + (a1 - a0) * share
        for way in (1, -1):
            tip = ((it["c"][0] + it["r"] * math.cos(a)) * b.k, way * (it["c"][1] + it["r"] * math.sin(a)) * b.k)
            normal = way * math.degrees(a)
            for n in (normal, normal + 180):
                options += [(m, c + abs(share - 0.5)) for m, c in _spots(tip, n, TURNS, (8, 12, 17, 24, 32), it["words"])]
    b.best(it, _within(b, options, narrow))


def _lead_radial(b, it, narrow):
    options, k, reaches = [], b.k, (8, 12, 17, 24, 32, 42)
    for spot in it["spots"]:
        x, y = spot["at"][0] * k, spot["at"][1] * k
        if "r" in spot:
            for a in range(30, 360, 30):
                if a % 90:
                    tip = (x + spot["r"] * k * math.cos(math.radians(a)), y + spot["r"] * k * math.sin(math.radians(a)))
                    options += list(_spots(tip, a, TURNS, reaches, it["words"]))
            continue
        normal = math.degrees(math.atan2(spot["way"][1], spot["way"][0]))
        options += list(_spots((x, y), normal, TURNS[1:], reaches, it["words"]))
        for x1, y1, x2, y2 in spot["walls"]:
            side = 90 if (x1 - spot["at"][0]) * -spot["way"][1] + (y1 - spot["at"][1]) * spot["way"][0] > 0 else -90
            for t in (0.5, 0.75):
                tip = ((x1 + (x2 - x1) * t) * k, (y1 + (y2 - y1) * t) * k)
                options += [(m, c + 1) for m, c in _spots(tip, normal + side, TURNS, reaches, it["words"])]
    b.best(it, _within(b, options, narrow))


def _end(part, items, view, k, narrow):
    end, way = (0, -1) if view == "left" else (1, 1)
    threads = [(x, y, rims(g["segs"], g.get("thread"))) for i in items if i["view"] == view and i["kind"] == "holes" for g in [part["holes"][i["group"]]] for x, y in i["at"]]
    for s in [s for s in part["profile"] if s.get("thread") and not s["thread"].get("inferred")]:
        bevel = next((o for o in part["profile"] if o["kind"] == "cone" and turned._touch(o["pq"[1 - end]], s["pq"[end]])), None)
        if bevel and abs(bevel["pq"[end]][1] - s["p"][1]) < 1.5 * (s["thread"]["pitch"] or 0.0):
            threads.append((0.0, 0.0, [bevel["pq"[end]][1]]))
    b = Block(view, k, tidy(unbevelled(part["views"][view]["lines"], threads), k))
    radius = part["views"][view].get("radius", part["radius"]) * k
    b.inside = lambda x, y: math.hypot(x, y) < radius
    b.axis(-radius - OUT, 0, radius + OUT, 0)
    b.axis(0, -radius - OUT, 0, radius + OUT)
    own = [i for i in items if i["view"] == view]
    of = lambda name: [i for i in own if i["kind"] == name]
    drawn = set()
    for it in of("holes"):
        g = part["holes"][it["group"]]
        r = g["r"] * k
        if (round(r, 3)) not in drawn and not any(o["kind"] == "offset" and o["at"] == it["at"][0] for o in own):
            drawn.add(round(r, 3))
            b.rings.append((r, sorted({round(math.degrees(math.atan2(y, x)) % 360, 4) for o in of("holes")
                                       if abs(part["holes"][o["group"]]["r"] - g["r"]) < 1e-3 for x, y in o["at"]})))
        for x, y in it["at"]:
            a = math.degrees(math.atan2(y, x))
            reach = it["edge"] * k + OUT
            if abs((a + 45) % 90 - 45) > turned.EVEN:
                c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
                b.axis(x * k - reach * c, y * k - reach * s, x * k + reach * c, y * k + reach * s)
            if round(r, 3) not in drawn:
                c, s = -math.sin(math.radians(a)), math.cos(math.radians(a))
                b.axis(x * k - reach * c, y * k - reach * s, x * k + reach * c, y * k + reach * s)
            th = g.get("thread")
            if th and not th.get("inferred"):
                b.thin.append(["A", x * k, y * k, thin(it["r"], th, k) * k, 100.0, 270.0])
    for s in part["profile"]:
        th = s.get("thread")
        if th and not th.get("inferred"):
            r, x = s["p"][1], th["x"][end] if th["x"] else s["pq"[end]][0]
            if (x - s["pq"[end]][0]) * way > -0.05 and turned.free(part["profile"], x, r + (0.01 if not s["inner"] else -0.01), way):
                b.thin.append(["A", 0.0, 0.0, thin(r, th, k, s["inner"]) * k, 100.0, 270.0])
    slots = [f["h"] for f in part["cuts"] if f["kind"] == "slot"] if of("size") else []
    if slots:
        _sizes(b, of("size"), max(slots) * k, max(radius, max(slots) * k))
    for it in of("offset"):
        x, y = it["at"][0] * k, it["at"][1] * k
        options = []
        for way in (1, -1):
            at = way * (radius + FIRST)
            p, q = ((0, 0), (x, y))
            options.append((marks.linear(p, q, at, it["words"], abs(x) > abs(y)), 0 if way < 0 else 0.5))
        b.best(it, options)
    for it in of("angle"):
        options = []
        for r in (radius + 8, radius + 14, radius + 20, (it["r"] * k + radius) / 2, it["r"] * k * 0.6):
            if r > 8:
                options.append((b.angle(r, it["from"], it["to"], it["words"]), 0.05 * abs(r - radius)))
        b.best(it, options)
    for it in of("holes"):
        options = []
        for x, y in it["at"]:
            out = math.degrees(math.atan2(y, x))
            for turn in (0, 20, -20, 40, -40, 60, -60, 80, -80):
                a = out + turn
                c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
                tip = (x * k + it["r"] * k * c, y * k + it["r"] * k * s)
                options += [(m, c0 + 0.012 * abs(turn)) for m, c0 in _outside(tip, c, s, it["words"], radius, narrow)]
        b.best(it, options)
    lines = []
    for it in of("circle"):
        options = []
        for a in range(0, 360, 5):
            if min(a % 90, 90 - a % 90) < 12 or any(abs((a - o + 90) % 180 - 90) < 25 for o in lines):
                continue
            c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
            for reach in (radius + 5, radius + 10, radius + 16, radius + 24):
                for way in (1, -1) if narrow else (1 if c > 0 else -1,):
                    m = marks.across(it["r"] * k, a, reach, it["words"], way)
                    options.append((dict(m, turn=a), 0.1 * (reach - radius) + 2 * _beyond(m, radius, narrow) + (0 if c > 0 else 1.5)))
        lines.append(b.best(it, options)["turn"])
    b.settle()
    return b


def _beyond(mark, radius, narrow):
    x0, _y0, x1, _y1 = marks.extent(mark)
    return max(0.0, x1 - radius - OUT) + max(0.0, -radius - OUT - x0) if narrow else 0.0


def _outside(tip, c, s, words, radius, narrow):
    to = -(tip[0] * c + tip[1] * s) + math.sqrt(max(0.0, (tip[0] * c + tip[1] * s) ** 2 - tip[0] ** 2 - tip[1] ** 2 + (radius + 4) ** 2))
    for more in (0, 5, 10, 16, 24):
        knee = (tip[0] + (to + more) * c, tip[1] + (to + more) * s)
        for way in (1, -1) if narrow or abs(c) < 0.2 else (1 if c > 0 else -1,):
            m = marks.leader(tip, knee, words, way)
            side = 0 if knee[0] > 0 or narrow else 1.5
            yield m, 0.05 * (to + more) + side + 2 * _beyond(m, radius, narrow)


def _sizes(b, items, near, far):
    lanes = [near + FIRST + NEXT * n for n in range(int(max(0.0, far - near - FIRST - 3) / NEXT) + 1) if near + FIRST + NEXT * n < far - 3]
    lanes += [far + FIRST + NEXT * n for n in range(3)]
    taken = set()
    for it in sorted(items, key=lambda i: math.dist(i["p"], i["q"])):
        p, q = ([v * b.k for v in e] for e in (it["p"], it["q"]))
        i = 0 if it["level"] else 1
        w = marks.width(it["words"])
        a, c = sorted((p[i], q[i]))
        fits = c - a >= w + 1
        spots = [(a + c) / 2] if fits else [c + marks.ARROW + 1 + w / 2, a - marks.ARROW - 1 - w / 2]
        out = it.get("out")
        options = []
        for way in (1, -1) if out is None else (1 if out in (0.0, 90.0) else -1,):
            for n, lane in enumerate(lanes):
                against = 0.12 * (lane - lanes[0]) + (0 if way == (-1 if it["level"] else 1) else 0.3)
                against += 12 * ((it["level"], way, n) in taken)
                options += [(marks.linear(p, q, way * lane, it["words"], it["level"], t), against) for t in spots]
        at = b.best(it, options)["at"]
        taken.add((it["level"], 1 if at > 0 else -1, min(range(len(lanes)), key=lambda n: abs(lanes[n] - abs(at)))))


def _crossed(part, items, name, k):
    view = part["views"][name]
    b = Block(name, k, view["lines"] + _borders(part, name, k))
    b.hatch = [[(x * k, y * k) for x, y in loop] for loop in view["hatch"]]
    radius = max(math.hypot(x, y) for loop in view["hatch"] for x, y in loop) * k
    b.inside = lambda x, y: math.hypot(x, y) < radius
    b.axis(-radius - OUT, 0, radius + OUT, 0)
    b.axis(0, -radius - OUT, 0, radius + OUT)
    for g in (part["radials"][n] for n in view["radials"]):
        for a in g["angles"]:
            c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
            b.thin += _across_thread(g, 0.0, 0.0, c, s, k)
            if abs((a + 45) % 90 - 45) > turned.EVEN:
                lo, hi = g["segs"][0]["p"][0] * k - OUT, g["segs"][-1]["q"][0] * k + OUT
                b.axis(lo * c, lo * s, hi * c, hi * s)
    own = [i for i in items if i["view"] == name]
    slots = [part["cuts"][n]["h"] * k for n in view["features"] if part["cuts"][n]["kind"] == "slot"]
    _sizes(b, [i for i in own if i["kind"] == "size"], max(slots) if slots else radius, radius)
    for it in own:
        if it["kind"] == "angle":
            b.best(it, [(b.angle(radius + far, it["from"], it["to"], it["words"]), 0.05 * far) for far in (8, 14, 20, 26, 32)])
    for it in own:
        if it["kind"] == "radial":
            _lead_radial(b, it, False)
    b.settle()
    for it in own:
        if it["kind"] == "title":
            b.add(it, marks.title(it["words"], 0.0, b.box()[3] + 4))
    return b


def blocks(part, items, k, narrow=False):
    out = [_main(part, items, k, narrow)]
    if "left" in part["views"]:
        out.append(_end(part, items, "left", k, narrow))
    if "right" in part["views"]:
        out.insert(0, _end(part, items, "right", k, narrow))
    return out + [_crossed(part, items, name, k) for name in part["views"] if name.startswith("cut")]


def smallest(part):
    profile = plan.sharp(part["profile"])
    sizes = [s["q"][1] - s["p"][1] for s in profile if s["kind"] == "plane"]
    sizes += [s["q"][0] - s["p"][0] for s in profile if s["kind"] == "cyl"]
    sizes += [2 * min(s["p"][1] for s in g["segs"] if s["kind"] == "cyl") for g in part["holes"] + part["radials"]]
    return max(min((v for v in sizes if v > 0.05), default=READ), 0.5)


def field(fmt, notes):
    std = standard()
    w, h = FORMATS[fmt]
    x0, y0, x1, y1 = std.frame(w, h)
    bw, bh = std.block("drawing")
    busy = [(x1 - bw, y0, x1, y0 + bh + (notes + 8 if notes else 0))]
    if std.head:
        busy += [(x0, y1 - std.head, x0 + 70, y1), (x1 - 42, y1 - 20, x1, y1)]
    return (x0, y0, x1, y1), busy


def inside(mark, room):
    q = marks.extent(mark)
    return q[0] > room[0] - 0.5 and q[1] > room[1] - 0.5 and q[2] < room[2] + 0.5 and q[3] < room[3] + 0.5


def about(chosen, own):
    (x, y), iso = chosen["at"][own], chosen["iso"]
    boxes = field(chosen["format"], chosen.get("notes") or 0)[1]
    if iso:
        boxes += [(*iso["box"][:3], iso["box"][3] + (0 if tuple(iso["scale"]) == tuple(chosen["scale"]) else 9))]
    for n, (b, at) in enumerate(zip(chosen["blocks"], chosen["at"])):
        if n != own:
            boxes += [tuple(v + at[k % 2] for k, v in enumerate(q)) for q in [b.image()] + [q for _i, m in b.marks for q in m["boxes"]]]
    return [(q[0] - x, q[1] - y, q[2] - x, q[3] - y) for q in boxes]


def _arranged(row, gap):
    views, cuts = [b for b in row if not b.view.startswith("cut")], [b for b in row if b.view.startswith("cut")]

    def line(blocks, x=0.0):
        out = []
        for b in blocks:
            box = b.box()
            out.append((b, x - box[0], 0.0))
            x += box[2] - box[0] + gap
        return out, x - gap
    if not cuts:
        return [line(views)[0]]
    out, wide = line(views)
    main = next(o for o in out if o[0].view == "main")
    under, size = line(cuts)
    x = main[1] + (main[0].box()[0] + main[0].box()[2]) / 2 - size / 2
    if len(cuts) == 1:
        x = main[1] + next(m["x"] for i, m in main[0].marks if i["kind"] == "section") + cuts[0].box()[0]
    low = min(b.box()[1] for b in views) - gap - max(b.box()[3] for b in cuts)
    n = next(i for i, b in enumerate(views) if b.view == "main") + 1
    return [out + [(b, bx + x, low) for b, bx, _y in under], line(views[:n] + cuts + views[n:])[0]]


def fit(row, fmt, notes, arranged=_arranged, lean=None):
    (x0, y0, x1, y1), busy = field(fmt, notes)
    best = None
    for gap in (20.0, 12.0) if lean else (40.0, 32.0, 24.0, 16.0, 10.0):
        for blocks in arranged(row, gap):
            boxes = [(x + q[0], y + q[1], x + q[2], y + q[3]) for b, x, y in blocks for q in (b.box(),)]
            left, down = min(b[0] for b in boxes), min(b[1] for b in boxes)
            wide, high = max(b[2] for b in boxes) - left, max(b[3] for b in boxes) - down
            if wide > x1 - x0 - 2 * MARGIN or high > y1 - y0 - 2 * MARGIN:
                continue
            for ky in range(21):
                dy = y0 + MARGIN - down + (y1 - y0 - 2 * MARGIN - high) * ky / 20
                for kx in range(21):
                    dx = x0 + MARGIN - left + (x1 - x0 - 2 * MARGIN - wide) * kx / 20
                    spots = [(b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy) for b in boxes]
                    if any(boxes_overlap(s, o, MARGIN) for s in spots for o in busy):
                        continue

                    across = [s[0] - x0 for s in spots] + [x1 - s[2] for s in spots]
                    room = [s[1] - y0 for s in spots] + [y1 - s[3] for s in spots]
                    room += [s[1] - o[3] for s in spots for o in busy if s[1] >= o[3] and s[0] < o[2] and o[0] < s[2]]
                    room += [o[1] - s[3] for s in spots for o in busy if o[1] >= s[3] and s[0] < o[2] and o[0] < s[2]]
                    key = (round(min(gap, *across, *room), 1), min(across) + min(room), gap)
                    if lean:
                        key = (min(8.0, *across, *room), lean[0] * dx + lean[1] * dy)
                    if best is None or key > best[0]:
                        at = {id(b): [x + dx, y + dy] for b, x, y in blocks}
                        best = (key, [at[id(b)] for b in row])
        if best and (lean or best[0][0] >= gap):
            break
    return best and best[1]


def stand(row, fmt, notes, arranged, iso, k):
    at = fit(row, fmt, notes, arranged)
    if at is None or not iso:
        return at, None
    best = (at, _spare(row, at, fmt, notes, iso, k))
    size = lambda spare: spare["scale"][0] / spare["scale"][1] if spare else 0.0
    for lean in ((-1, 1), (1, 1), (-1, -1)):
        if size(best[1]) > k - 1e-9:
            break
        at = fit(row, fmt, notes, arranged, lean)
        spare = at and _spare(row, at, fmt, notes, iso, k)
        if size(spare) > size(best[1]) + 1e-9:
            best = (at, spare)
    return best


def empty(chosen, fmt, notes, spare):
    (x0, y0, x1, y1), busy = field(fmt, notes)
    area = lambda b: (b[2] - b[0]) * (b[3] - b[1])
    taken = sum(area(b.box()) for b in chosen) + (area(spare["box"]) if spare else 0.0)
    return EMPTY * max(0.0, FULL - taken / (area((x0, y0, x1, y1)) - sum(map(area, busy))))


def _spare(chosen, at, fmt, notes, lines, k):
    (x0, y0, x1, y1), busy = field(fmt, notes)
    taken = busy + [(x + b.box()[0], y + b.box()[1], x + b.box()[2], y + b.box()[3]) for b, (x, y) in zip(chosen, at)]
    pts = [p for line in lines for piece in chords(line) for p in piece]
    left, down = min(p[0] for p in pts), min(p[1] for p in pts)
    wide, high = max(p[0] for p in pts) - left, max(p[1] for p in pts) - down
    for sc in standard().scales:
        size = sc[0] / sc[1]
        if size > k + 1e-9 or max(wide, high) * size < 25:
            continue
        w, h = wide * size, high * size + (0 if abs(size - k) < 1e-9 else 9)
        best = None
        for ny in range(25):
            for nx in range(25):
                x, y = x0 + MARGIN + (x1 - x0 - w - 2 * MARGIN) * nx / 24, y0 + MARGIN + (y1 - y0 - h - 2 * MARGIN) * ny / 24
                if x < x0 + MARGIN - 1e-6 or y < y0 + MARGIN - 1e-6 or any(boxes_overlap((x, y, x + w, y + h), o, 8.0) for o in taken):
                    continue
                room = min([x - x0, x1 - x - w, y - y0, y1 - y - h] + [max(o[0] - x - w, x - o[2], o[1] - y - h, y - o[3]) for o in taken])
                if best is None or room > best[0]:
                    best = (room, x, y)
        if best:
            return {"lines": [scaled(line, size) for line in lines], "scale": sc, "at": [best[1] - left * size, best[2] - down * size],
                    "box": [best[1], best[2], best[1] + w, best[2] + high * size]}
    return None


def scales(asked=None):
    if not asked:
        return standard().scales
    return [next((sc for sc in ESKD.scales if abs(sc[0] / sc[1] - asked) < 1e-9), (asked, 1) if asked > 1 else (1, 1 / asked))]


def unread(mm):
    return 1.25 * max(0.0, math.log2(READ / mm))


def span(part, said, k):
    ends = [2 * part["views"][v].get("radius", part["radius"]) * k + 10 for v in ("left", "right") if v in part["views"]]
    return part["length"] * k + sum(ends), 2 * part["radius"] * k


def one(part, said, notes, fmt, sc, iso):
    row = blocks(part, said["items"], sc[0] / sc[1], True)
    at, spare = stand(row, fmt, notes, _arranged, iso and part["views"]["iso"]["lines"], sc[0] / sc[1])
    return at and {"format": fmt, "scale": sc, "blocks": row, "at": at, "narrow": True, "iso": spare, "said": said}


def choose(part, items, notes, formats, scale=None, iso=False, skip=()):
    small, size = smallest(part), max(part["length"], 2 * part["radius"])
    tries = []
    for fmt in formats:
        (x0, y0, x1, y1), _busy = field(fmt, notes)
        for sc in scales(scale):
            k = sc[0] / sc[1]
            wide, high = span(part, None, k)
            if wide > x1 - x0 or high > y1 - y0:
                continue
            cost = FORMAT_COST[fmt] + unread(small * k) + 1.5 * max(0.0, 1 - size * k / 50)
            cost += 0.8 * max(0.0, -math.log2(k)) + 0.5 * max(0.0, math.log2(k))
            tries += [(cost + 0.3 * narrow, len(tries), fmt, sc, narrow) for narrow in (False, True)]
    known, best = {}, None
    for cost, _n, fmt, sc, narrow in sorted(tries):
        if best and cost >= best["cost"] or progress.late(1 if best else FIRST_ONE):
            break
        if (fmt, sc, narrow) in skip:
            continue
        key = (sc, narrow)
        if key not in known:
            known[key] = blocks(part, items, sc[0] / sc[1], narrow)
        at, spare = stand(known[key], fmt, notes, _arranged, iso and part["views"]["iso"]["lines"], sc[0] / sc[1])
        if at is None:
            continue
        cost += 3 * sum(len(b.faults()) for b in known[key]) + empty(known[key], fmt, notes, spare)
        if best is None or cost < best["cost"]:
            best = {"format": fmt, "scale": sc, "blocks": known[key], "at": at, "cost": cost, "narrow": narrow, "iso": spare}
    return best
