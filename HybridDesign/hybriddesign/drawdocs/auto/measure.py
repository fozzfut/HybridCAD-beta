# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The finished sheet of a milled part against its solid."""
import math
import re

from . import gauge, milled, patterns
from .gauge import NUM, ON


class _Faces:
    def __init__(self, part):
        self.rows = [self._row(f) for f in part["faces"]]

    @staticmethod
    def _row(f):
        if f["surf"] == "Plane":
            n = f["n"]
            k = next((a for a in range(3) if abs(abs(n[a]) - 1) < 1e-6), None)
            if k is not None:
                return {"kind": "flat", "axis": k, "at": f["o"][k], "n": n, "o": f["o"]}
            k = next((a for a in range(3) if abs(n[a]) < 1e-6), None)
            return {"kind": "other"} if k is None else {"kind": "slant", "axis": k, "n": n, "o": f["o"], "corners": f["corners"]}
        if f["surf"] not in ("Cylinder", "Cone", "Toroid", "Sphere"):
            return {"kind": "other"}
        kind, ring, hollow = {"Cylinder": "round", "Cone": "cone"}.get(f["surf"], "blend"), f.get("R", 0.0), f["inner"]
        if f["surf"] == "Toroid":
            out = math.cos(sum(f["vrange"]) / 2)
            hollow = None if abs(out) < 1e-6 else f["inner"] == (out > 0)
        k = next((a for a in range(3) if abs(abs(f["axis"][a]) - 1) < 1e-6), None)
        if k is None:
            return {"kind": kind, "axis": None, "r": f["r"], "hollow": hollow} if kind == "blend" else {"kind": "other"}
        c, way, ends = list(f["c"]), f["axis"][k], []
        for v in f["vrange"]:
            if kind == "round":
                ends.append((c[k] + way * v, f["r"]))
            elif kind == "cone":
                a = math.radians(f["semi"])
                ends.append((c[k] + way * v * math.cos(a), f["r"] + v * math.sin(a)))
            else:
                ends.append((c[k] + way * f["r"] * math.sin(v), ring + f["r"] * math.cos(v)))
        u = f["urange"]
        return {"kind": kind, "axis": k, "c": c, "r": f["r"], "ends": sorted(ends), "sweep": math.degrees(u[1] - u[0]), "inner": f["inner"],
                "corners": f.get("corners"), "ring": ring, "hollow": hollow}

    def about(self, axis, c, kinds=("round", "cone")):
        return [(i, row) for i, row in enumerate(self.rows) if row["kind"] in kinds and row["axis"] == axis
                and all(abs(row["c"][a] - c[a]) < ON for a in range(3) if a != axis)]


def _spun(f, axis, c, deg):
    if not deg:
        return f
    (i, j), co, si = patterns.plane(axis), math.cos(math.radians(deg)), math.sin(math.radians(deg))

    def spin(p, about=(0.0, 0.0)):
        out, x, y = list(p), p[i] - about[0], p[j] - about[1]
        out[i], out[j] = about[0] + x * co - y * si, about[1] + x * si + y * co
        return out
    here, out = (c[i], c[j]), dict(f)
    out.update({k: spin(f[k]) for k in ("n", "axis", "xaxis", "yaxis") if f.get(k)}, **{k: spin(f[k], here) for k in ("o", "c", "apex") if f.get(k)})
    out.update(corners=[spin(p, here) for p in f.get("corners") or ()], circles=[[spin(o, here), spin(d), r] for o, d, r in f.get("circles") or ()])
    return out


def _turns(faces):
    out = []
    for f in faces:
        a, u, v, (u0, u1) = [abs(x) for x in f["axis"]], f["xaxis"], f["yaxis"], f["urange"]
        i, j = patterns.plane(a.index(max(a)))
        at = lambda t: math.degrees(math.atan2(u[j] * math.cos(t) + v[j] * math.sin(t), u[i] * math.cos(t) + v[i] * math.sin(t))) % 360
        sweep = math.degrees(u1 - u0)
        begin = u0 if abs((at(u0 + 1e-3) - at(u0) + 180) % 360 - 180) < 1 and (at(u0 + 1e-3) - at(u0) + 180) % 360 > 180 else u1
        out.append([at(begin), sweep])
    more = True
    while more and len(out) > 1:
        more = False
        for a in out:
            b = next((b for b in out if b is not a and abs((a[0] + a[1] - b[0] + 180) % 360 - 180) < 0.05), None)
            if b is not None:
                a[1] += b[1]
                out.remove(b)
                more = True
                break
    return [[0.0, 360.0]] if sum(sweep for _a, sweep in out) > 359.9 else sorted(out)


def _like(own, others):
    rows = [[_Faces._row(f) for f in faces] for faces in (own, others)]
    (a, f), (b, g) = ((row[0], faces[0]) for row, faces in zip(rows, (own, others)))
    if f["surf"] != g["surf"] or a["kind"] != b["kind"]:
        return False
    near = lambda own, others: all(any(math.dist(p, q) < 2 * ON for q in others) for p in own) and all(any(math.dist(p, q) < 2 * ON for q in own) for p in others)
    if "ends" in a:
        far = 0.05 + math.degrees(2 * ON / max(r for _t, r in a["ends"]))
        turns = [_turns(faces) for faces in (own, others)]
        ends = [[f(e[n] for row in one for e in row["ends"]) for n in (0, 1) for f in (min, max)] for one in rows]
        return a["inner"] == b["inner"] and all(abs(p - q) < 2 * ON for p, q in zip(*ends)) and all(
            abs(p - q) < 2 * ON for n, (p, q) in enumerate(zip(a["c"], b["c"])) if n != a["axis"]) and len(turns[0]) == len(turns[1]) and all(
                any(abs((p - q + 180) % 360 - 180) < far and abs(s - t) < 2 * far for q, t in turns[1]) for p, s in turns[0])
    rings = [[(*c, r) for f in faces for c, _d, r in f.get("circles") or ()] for faces in (own, others)]
    if f["surf"] != "Plane":
        return near(*rings)
    n = f["n"]
    if math.dist(n, g["n"]) > 1e-5 or abs(sum(k * (p - q) for k, p, q in zip(n, f["o"], g["o"]))) > ON or not near(*rings):
        return False
    k = min(range(3), key=lambda k: abs(n[k]))
    u = [(m == k) - n[k] * n[m] for m in range(3)]
    ways = u, [n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0]]
    points = [[c for f in faces for c in f["corners"] if not any(abs(math.dist(c, ring[:3]) - ring[3]) < ON for ring in about)]
              for faces, about in zip((own, others), rings)]
    reach = [[end(sum(a * b for a, b in zip(way, c)) for c in rows) for way in ways for end in (min, max)] for rows in points if rows]
    return len(reach) != 1 and (not reach or all(abs(p - q) < 3 * ON for p, q in zip(*reach)))


class _Check:
    times = 1
    middle = None
    along = (0, 1, 2)

    def __init__(self, part, said, shown, page):
        self.part, self.said, self.shown, self.page = part, said, shown, page
        self.box, self.faces = part["size"], _Faces(part)
        self.tally, self.common = gauge.Tally(said["warnings"]), gauge.common(said["tt"])
        self.findings, self.absent, self.sized = [], [], set()
        self.fits = gauge.Fits()
        self.ties = [[], [], []]
        self.same = [[], [], []]
        self.deep = [[], [], []]
        self.said_of = {}
        self.placed = set()
        self.own = set()
        self.rings = []
        self.turns = []
        self.rays = []
        self.swept = []
        self.sets = []
        self.items = [i for i in said["items"] if self.mine(i)]
        self.hung = []
        self.centres = [(i["view"], o["c"]) for i in self.items if i["kind"] in ("circle", "angle") and not i.get("far") for o in [i, *i.get("also", ())]] + [
            (i["view"], p["c"]) for i in self.items if i["kind"] == "rib" for p in i["places"]]
        self.stood = []
        self.counted = set()
        self.grouped = set()
        self.flat_on = {}
        self.ribbed = set()
        self._strips = self._collars = None
        self.starred = {n for i in self.items if i["kind"] == "radius" and i.get("ref") for n in i["rounds"]}

    def wrong(self, words, why):
        self.findings.append("«%s»: %s" % (words, why))

    def missing(self, words, why):
        self.absent.append("«%s»: %s" % (words, why))

    def mine(self, item):
        return "group" not in item or bool(item.get("all"))

    def where(self, item, origin, k):
        x, y, *turn = origin
        back = (lambda p: milled.about(["L", *p, *p], turn[1:], -turn[0])[1:3]) if turn else lambda p: p
        return lambda p: back(((p[0] - x) / k, (p[1] - y) / k))

    def each(self):
        page = gauge.Page(self.page)
        for item, mark, origin, k in self.shown:
            if not self.mine(item):
                continue
            for words in page.wrong(item, mark):
                self.wrong(words, "на листе напечатано не то")
            getattr(self, item["kind"])(item, mark, self.where(item, origin, k))
        for item in self.items:
            if not any(item is s[0] for s in self.shown):
                self.wrong(item["words"], "нет на листе")

    def run(self):
        for n in range(len(self.part["groups"])):
            self.one(n)
        self.each()
        for n in set(range(len(self.part["groups"]))) - self.counted:
            self.missing("группа вокруг центра", "не сказано, что таких мест %d" % len(self.part["groups"][n]["faces"]))
        self.requirements()
        self.directions()
        self.whole()
        self.pockets()
        for words, true in self.tally.silent.items():
            self.wrong(words, "на модели %s, и о том, что размер округлён, не сказано" % true)
        left = [self.part["faces"][i]["name"] for i in range(len(self.faces.rows)) if i not in self.sized | self.own]
        return {"checked": len(self.shown), "findings": self.findings, "absent": self.absent, "left": left, "hints": self.fits.hints,
                "inner": self.fits.inner}

    def one(self, n):
        g, faces = self.part["groups"][n], self.part["faces"]
        rep, k, c = g["faces"][g["rep"]], g["axis"], g["c"]
        self.grouped |= {i for m in range(len(g["faces"])) for i in milled.of_one(g, m) if self.faces.rows[i]["kind"] != "flat" or self.faces.rows[i]["axis"] != k}
        circle = next((i for i in self.items if i["kind"] == "circle" and i.get("group") == n and any(i is s[0] for s in self.shown)), None)
        if circle is None:
            self.missing("группа вокруг центра", "нет окружности, на которой стоят её середины")
            return
        one = _One(self, n, circle)
        one.run()
        lost = []
        for turn, own in zip(g["turns"], g["faces"]):
            by = turn - g["turns"][g["rep"]]
            if len(own) != len(rep) or not all(_like([_spun(faces[i], k, c, by) for i in p], [faces[i] for i in q]) for p, q in zip(rep, own)):
                lost.append(turn)
                continue
            self.sized |= {i for p, q in zip(rep, own) if set(p) & (one.sized | one.own) for i in q}
            i, j = patterns.plane(k)
            p = [c[i] + math.cos(math.radians(turn)) if a == i else c[j] + math.sin(math.radians(turn)) if a == j else None for a in range(3)]
            (x, y), (u, v) = (milled.uv(circle["view"], e, self.box) for e in (c, p))
            self.stood.append((circle["view"], (x, y), math.degrees(math.atan2(v - y, u - x)) % 360))
        self.findings += ["одно из %d мест вокруг центра: %s" % (len(g["faces"]), f) for f in dict.fromkeys(one.findings)]
        self.absent += ["одно из %d мест вокруг центра: %s" % (len(g["faces"]), f) for f in one.absent]
        self.fits.join(one.fits)
        if lost:
            self.wrong(circle["words"], "на модели %d из %d мест не такие, как остальные" % (len(lost), len(g["faces"])))
        if one.counted:
            self.counted.add(n)

    def number(self, item, said, true, ref=False):
        if not re.match("^%s$" % NUM, said) or not (gauge.Tally() if ref else self.tally).size(said, true):
            self.wrong(item["words"], "на модели %s" % gauge.shown(true))
            return False
        return True

    @staticmethod
    def many(mark):
        under = [re.match(r"^(\d+) \D+$", t[2]) for t in mark["texts"][1:]]
        return int(under[0].group(1)) if len(under) == 1 and under[0] else 0 if under else 1

    def place(self, view, u, v):
        out = [None] * 3
        for c, (a, s) in zip((u, v), milled.VIEWS[view][:2]):
            out[a] = c if s > 0 else self.box[a] - c
        return out

    def ends_on(self, a, p):
        flat = [i for i, row in enumerate(self.faces.rows) if row["kind"] == "flat" and row["axis"] == a and abs(row["at"] - p[a]) < ON]
        if flat:
            return self.faces.rows[flat[0]]["at"], flat
        for view, c in self.centres:
            c = self.place(view, *c)
            if c[a] is not None and abs(c[a] - p[a]) < ON:
                return c[a], []
        for t in self.threads(a):
            if abs(t - p[a]) < ON:
                return t, []
        for row in self.faces.rows:
            if row["kind"] == "round" and row["axis"] != a:
                if abs(row["c"][a] - p[a]) < ON:
                    return row["c"][a], []
                for side in (-1, 1):
                    if abs(row["c"][a] + side * row["r"] - p[a]) < ON:
                        return row["c"][a] + side * row["r"], []
        x = self.corner(a, p) if p.count(None) == 1 else None
        return None if x is None else (x, [])

    def corner(self, a, p):
        k = p.index(None)
        i, j = patterns.plane(k)
        through, ends = [], []
        for row in self.faces.rows:
            if row["kind"] == "flat" and row["axis"] != k:
                n = (1.0, 0.0) if row["axis"] == i else (0.0, 1.0)
                through.append(lambda x, y, row=row, n=n: ((x if row["axis"] == i else y) - row["at"], n))
            elif row["kind"] == "slant" and row["axis"] == k:
                n = row["n"][i], row["n"][j]
                through.append(lambda x, y, row=row, n=n: (n[0] * (x - row["o"][i]) + n[1] * (y - row["o"][j]), n))
                ends += [c for c in row["corners"] if math.dist((c[i], c[j]), (p[i], p[j])) < ON]
            elif row["kind"] == "round" and row["axis"] == k:
                def ring(x, y, row=row):
                    d = math.hypot(x - row["c"][i], y - row["c"][j]) or 1.0
                    return d - row["r"], ((x - row["c"][i]) / d, (y - row["c"][j]) / d)
                through.append(ring)
        x, y = p[i], p[j]
        own = [f for f in through if abs(f(x, y)[0]) < ON]
        turn = lambda f, g: abs(f(x, y)[1][0] * g(x, y)[1][1] - f(x, y)[1][1] * g(x, y)[1][0])
        f, g = max(((f, g) for n, f in enumerate(own) for g in own[n + 1:]), key=lambda two: turn(*two), default=(None, None))
        if f is None or turn(f, g) < 2e-3:
            return ends[0][a] if ends else None
        for _n in range(3):
            (d, (nx, ny)), (e, (mx, my)) = f(x, y), g(x, y)
            det = nx * my - ny * mx
            x, y = x - (d * my - e * ny) / det, y - (nx * e - mx * d) / det
        return x if a == i else y

    def threads(self, a):
        return [t for r in self.part["rounds"] if r["axis"] == a for t, _n in milled.turned.borders(r.get("thread"), *r["span"])]

    def size(self, item, mark, at):
        a = item["axis"]
        points = [self.place(item["view"], *at(p)) for p in mark["ends"]]
        ends = [self.ends_on(a, p) for p in points]
        if None in ends:
            self.wrong(item["words"], "размер стоит не на грани и не на оси")
            return
        (p, own, way), (q, more, other) = sorted(((*e, self.ways(a, c, set(e[1]) & set(item["faces"]))) for e, c in zip(ends, points)), key=lambda e: e[0])
        m = re.match(r"^(?:(\d+)×(%s)=)?(%s)(\*?)$" % (NUM, NUM), item["words"])
        if not m:
            self.wrong(item["words"], "это не размер")
            return
        if not self.number(item, m.group(3), q - p, bool(m.group(4))) or m.group(4):
            return
        if m.group(1):
            n = int(m.group(1))
            if not self.number(item, m.group(2), (q - p) / n):
                return
            stands = [p + (q - p) * i / n for i in range(n + 1)]
            axis = milled.VIEWS[item["view"]][2][0]
            there = [[row["kind"] == "round" and row["axis"] == axis and abs(row["c"][a] - c) < ON for c in stands] for row in self.faces.rows]
            walls = [[row["kind"] == "flat" and row["axis"] == a and row["n"][a] * way > 0 and abs(row["at"] - c) < ON for c in stands]
                     for way in (1, -1) for row in self.faces.rows]
            half = len(there)
            if not any(all(any(own) for own in zip(*rows)) for rows in (there, walls[:half], walls[half:])):
                self.wrong(item["words"], "на модели нет %d одинаковых мест с таким шагом" % (n + 1))
                return
            self.ties[a] += [((c, way), (d, other), item["words"]) for c, d in zip(stands, stands[1:])]
        else:
            self.ties[a].append(((p, way), (q, other), item["words"]))
            ends = [{self.faces.rows[n]["n"][a] > 0 for n in rows} for rows in (own, more)]
            if ends in ([{True}, {False}], [{False}, {True}]):
                self.fits.at(item, mark, ends[0] == {True})
            if item.get("like"):
                self.alike(item, mark, a, q - p)
        self.sized |= set(own + more)
        if item.get("under") and not item.get("like"):
            self.places(item, mark)

    def places(self, item, mark):
        if self.many(mark) == self.times:
            self.counted.add(item["group"])
        else:
            self.wrong(item["words"], "таких мест %d" % self.times)

    def ways(self, a, p, meant):
        reach = lambda box: all(p[k] is None or lo - ON < p[k] < hi + ON for k, (lo, hi) in enumerate(box) if k != a)
        there = {o["way"] for o in self.part["planes"] if o["axis"] == a and meant & set(o["faces"]) and reach(o["box"])}
        return tuple(sorted(there)) or (-1, 1)

    def alike(self, item, mark, a, size):
        times = 0
        for p, q in item["like"]:
            lower, upper = ([r["box"] for r in self.part["planes"] if r["axis"] == a and r["way"] == way and abs(r["at"] - at) < ON] for way, at in ((1, p), (-1, q)))
            times += sum(any(all(min(b[k][1], c[k][1]) - max(b[k][0], c[k][0]) > ON for k in range(3) if k != a) for c in upper) for b in lower)
            if abs(q - p - size) > ON:
                self.wrong(item["words"], "на модели они разной ширины")
                return
            self.same[a].append((p, q))
        if self.many(mark) != times:
            self.wrong(item["words"], "таких мест %d" % times)

    def depth(self, item, mark, at):
        a, way = milled.VIEWS[item["view"]][2]
        x, y = at(mark["tip"])
        if not any(math.dist((x, y), s) < ON for spots in item["at"] for s in spots):
            self.wrong(item["words"], "выноска стоит не на дне")
            return
        bottoms = []
        for spots in item["at"]:
            c = self.place(item["view"], *spots[0])
            over = [p for p in self.part["planes"] if p["axis"] == a and p["way"] == way and all(
                lo - ON < c[k] < hi + ON for k, (lo, hi) in enumerate(p["box"]) if k != a)]
            own = [p for p in over if set(p["faces"]) & set(item["faces"])]
            if not own:
                self.wrong(item["words"], "на модели здесь нет дна кармана")
                return
            bottoms.append(min(own, key=lambda p: min(math.dist([v for v in c if v is not None], [v for v, k in zip(s, c) if k is not None]) for s in p["spots"])))
        level = {round(p["at"], 3) for p in bottoms}
        if len(level) > 1 or not self.number(item, item["words"][6:], abs(item["to"] - bottoms[0]["at"])) or not any(
                row["kind"] == "flat" and row["axis"] == a and row["n"][a] * way > 0 and abs(row["at"] - item["to"]) < ON for row in self.faces.rows):
            self.wrong(item["words"], "на модели глубина другая")
            return
        if self.many(mark) != len(bottoms):
            self.wrong(item["words"], "таких мест %d" % len(bottoms))
        self.deep[a] += [(i, item["to"]) for p in bottoms for i in p["faces"]]

    def thick(self, item, mark, at):
        found = [[i for i, row in enumerate(self.faces.rows) if row["kind"] == "flat" and row["axis"] == 2 and abs(row["at"] - z) < ON]
                 for z in (0.0, self.box[2])]
        if all(found) and self.number(item, item["words"][1:], self.box[2]):
            self.ties[2].append(((0.0, (-1, 1)), (self.box[2], (-1, 1)), item["words"]))
            self.sized |= {i for own in found for i in own}

    def width(self, item, mark, at):
        axis = milled.VIEWS[item["view"]][2][0]
        for s in item["places"]:
            ends = [self.place(item["view"], *c) for c in s["c"]]
            found = [[(i, row["r"]) for i, row in self.faces.about(axis, c, ("round",)) if abs(row["r"] - s["r"]) < ON] for c in ends]
            if not all(found):
                self.wrong(item["words"], "на модели здесь нет паза такой ширины")
                return
            if not self.number(item, item["words"], 2 * found[0][0][1]):
                return
            self.sized |= {i for own in found for i, _r in own}
            i, j = [n for n in range(3) if n != axis]
            (x1, y1), (x2, y2) = ((c[i], c[j]) for c in ends)
            d = math.dist((x1, y1), (x2, y2))
            for n, row in enumerate(self.faces.rows):
                if row["kind"] == "flat" and row["axis"] in (i, j):
                    other = x1 if row["axis"] == i else y1
                    if abs(abs(row["at"] - other) - s["r"]) < ON and abs((x2 - x1) if row["axis"] == i else (y2 - y1)) < ON and n in {
                            f for o in self.part["slots"] for f in o["faces"]}:
                        self.own.add(n)
                elif row["kind"] == "slant" and row["axis"] == axis and abs(abs(
                        row["n"][i] * (x1 - row["o"][i]) + row["n"][j] * (y1 - row["o"][j])) - s["r"]) < ON and abs(
                        row["n"][i] * (x2 - x1) + row["n"][j] * (y2 - y1)) < ON * max(d, 1):
                    self.sized.add(n)
        self.fits.at(item, mark, True)
        like = self.times * sum(s["axis"] == axis and abs(s["r"] - item["places"][0]["r"]) < ON for s in self.part["slots"])
        if self.many(mark) != like:
            self.wrong(item["words"], "таких пазов на модели %d" % like)

    def bore(self, axis, side, c, at):
        walls, flats, about = [], [], lambda p: all(abs(p[a] - c[a]) < ON for a in range(3) if a != axis)
        for i, row in enumerate(self.faces.rows):
            if row["kind"] in ("round", "cone", "blend") and row["axis"] == axis and row["inner"] and about(row["c"]):
                a, b = sorted((-side * e[0], e[1]) for e in row["ends"])
                walls.append({"kind": {"round": "cyl", "blend": "arc"}.get(row["kind"], "cone"), "a": a, "b": b, "sweep": row["sweep"], "n": i})
            elif row["kind"] == "flat" and row["axis"] == axis:
                rings = [r for o, _x, r in self.part["faces"][i]["circles"] if about(o)]
                if rings:
                    flats.append({"t": -side * row["at"], "to": -1 if row["n"][axis] * side > 0 else 1, "rings": rings, "n": i})
        return gauge.Bore(walls, flats, sorted(-side * e for e in at), level=lambda t, r, way: self.comes_out(axis, side, c, t, r, way))

    def comes_out(self, axis, side, c, t, r, way):
        i, j = (k for k in range(3) if k != axis)
        spots = []
        for row in self.faces.rows:
            if row["kind"] == "slant" and abs(row["n"][axis]) > 1e-6:
                spots.append(row["o"][axis] - sum(row["n"][k] * (c[k] - row["o"][k]) for k in (i, j)) / row["n"][axis])
            elif row["kind"] == "round" and row["axis"] != axis and not row["inner"]:
                k = i if row["axis"] == j else j
                rest = row["r"] ** 2 - (c[k] - row["c"][k]) ** 2
                spots += [row["c"][axis] + s * math.sqrt(rest) for s in (-1, 1)] if rest > 0 else []
        deep = [(-side * x - t) * way for x in spots]
        return t + way * min((d for d in deep if -ON < d < 4 * r), default=0.0)

    def holes(self, item, mark, at):
        axis, side = milled.VIEWS[item["view"]][2]
        words, rims = item["words"], set()
        for n, p in zip(item["holes"], item["at"]):
            h, c = self.part["holes"][n], self.place(item["view"], *p)
            if h["axis"] != axis or any(abs(h["c"][a] - c[a]) > ON for a in range(3) if a != axis):
                self.wrong(words, "на модели здесь нет отверстия")
                return
            for m, way in [(n, side)] + ([(h["twin"], -side)] if item["both"] and h["twin"] is not None else []):
                o = self.part["holes"][m]
                thread = o.get("thread")
                size = thread["size"] if thread and not thread.get("inferred") else None
                read = gauge.hole(words, size)
                if read is None:
                    self.wrong(words, "это не запись отверстия" + (" с резьбой " + size if size else ""))
                    return
                bore = self.bore(axis, way, c, (o["segs"][0]["p"][0], o["segs"][-1]["q"][0]))
                span = thread.get("x") if size else None
                wrong = bore.wrong(read, self.tally, dict(thread, x=span and sorted(-way * e for e in span)) if size else None, self.common)
                if read["times"] != len(item["at"]) * self.times:
                    wrong.append("таких отверстий здесь %d" % (len(item["at"]) * self.times))
                if read["both"] and bore.blind and m == n and h["twin"] is None:
                    wrong.append("с обратной стороны такого же отверстия нет")
                if wrong:
                    self.wrong(words, "на модели " + ", ".join(wrong))
                    return
                self.sized |= {i for i in bore.faces if not self.faces.rows[i].get("ring")}
                self.own |= {i for i in bore.faces if self.faces.rows[i]["kind"] == "flat"}
                self.said_of[m] = self.said_of.get(m, 0) + 1
                rims |= {r for _kind, *ends in bore.steps for _t, r in ends} | ({thread["nominal"] / 2} if size else set())
        self.fits.at(item, mark, True, "Ø")
        x, y = at(mark["tip"])
        if not any(abs(math.dist((x, y), p) - r) < ON for p in item["at"] for r in rims):
            self.wrong(words, "выноска стоит не на отверстии")

    def circle(self, item, mark, at):
        axis, rows = milled.VIEWS[item["view"]][2][0], [item, *item["also"]]
        self.rings += [(item["view"], o["c"], item["r"]) for o in rows]
        if item.get("all"):
            there = [a for v, c, a in self.stood if v == item["view"] and math.dist(c, item["c"]) < ON]
            if len(there) != len(item["angles"]) or not all(any(abs((a - b + 180) % 360 - 180) < 0.01 for b in there) for a in item["angles"]):
                self.wrong(item["words"], "на модели группы стоят не так")
                return
            self.rays += [(item["view"], tuple(item["c"]), a, item["words"], ()) for a in item["angles"]]
        for o, a in ((o, a) for o in rows for a in o["angles"]) if not item.get("all") else ():
            p = self.place(item["view"], *(c + item["r"] * f(math.radians(a)) for c, f in zip(o["c"], (math.cos, math.sin))))
            if not self.faces.about(axis, p):
                self.wrong(item["words"], "оси отверстий лежат не на этой окружности")
                return
            self.placed |= {n for n, h in enumerate(self.part["holes"]) if h["axis"] == axis
                            and all(abs(h["c"][k] - p[k]) < ON for k in range(3) if k != axis)}
            if not any(abs((a - e + 180) % 360 - 180) < 0.01 for e in item.get("bows", ())):
                self.rays.append((item["view"], tuple(o["c"]), a, item["words"], ()))
        x, y = at(mark["tip"])
        if not any(abs(math.dist((x, y), o["c"]) - item["r"]) < ON for o in rows):
            self.wrong(item["words"], "размер стоит не на окружности")
        self.number(item, item["words"][1:], item["r"] if item["words"][0] == "R" else 2 * item["r"])

    def beside(self, view, c, deg):
        if view not in self.flat_on:
            (i, s), (j, t), (axis, _side) = milled.VIEWS[view]
            ends = {n: [[lo for lo, _hi in p["box"]], [hi for _lo, hi in p["box"]]] for p in self.part["planes"] for n in p["faces"]}
            ends.update({n: [w["p"], w["q"]] for w in self.part["slants"] if w["axis"] == axis for n in w["faces"]})
            self.flat_on[view] = [(n, [milled.uv(view, e, self.box) for e in (row["o"], *ends[n])], (s * row["n"][i], t * row["n"][j]))
                                  for n, row in enumerate(self.faces.rows) if n in ends and (
                                      row["kind"] == "flat" and row["axis"] != axis or row["kind"] == "slant" and row["axis"] == axis)]
        u, v, out = math.cos(math.radians(deg)), math.sin(math.radians(deg)), []
        for n, ((x, y), *ends), (nx, ny) in self.flat_on[view]:
            x, y = x - c[0], y - c[1]
            if abs(nx * u + ny * v) < 1e-4 and x * u + y * v > ON:
                left = y * u - x * v
                out.append((n, left, (ny * u - nx * v) * left > 0, *sorted((p - c[0]) * u + (q - c[1]) * v for p, q in ends)))
        return out

    def stands(self, view, c, deg):
        axis, u, v = milled.VIEWS[view][2][0], math.cos(math.radians(deg)), math.sin(math.radians(deg))
        middles = [(i["view"], i["c"], (a + e) / 2) for i in self.items if i["kind"] == "bow" for a, e in i["spans"]]
        if any(w == view and math.dist(o, c) < ON and abs((a - deg + 180) % 360 - 180) < 0.01 for w, o, a in self.stood + middles):
            return True
        if self.halfway(view, c, deg):
            return True
        for row in self.faces.rows:
            if row["kind"] in ("round", "cone") and row["axis"] == axis:
                x, y = (a - b for a, b in zip(milled.uv(view, row["c"], self.box), c))
                if abs(y * u - x * v) < ON and x * u + y * v > ON:
                    return True
        walls = [(d, away) for _n, d, away, _from, _to in self.beside(view, c, deg)]
        return any(abs(d + e) < ON and away == other for d, away in walls for e, other in walls) or any(
            abs(d) - p["r"] < ON for d, _away in walls for i in self.said["items"] if i["kind"] == "rib" for p in i["places"])

    def halfway(self, view, c, deg):
        axis = milled.VIEWS[view][2][0]
        for i in self.items:
            if i["kind"] == "circle" and i["view"] == view and math.dist(i["c"], c) < ON and any(abs((a - deg + 180) % 360 - 180) < 0.01 for a in i.get("middles", ())):
                sides = {}
                for row in self.faces.rows:
                    x, y = (a - b for a, b in zip(milled.uv(view, row["c"], self.box), c)) if row["kind"] == "round" and row["axis"] == axis else (0.0, 0.0)
                    if row.get("inner") and abs(math.hypot(x, y) - i["r"]) < ON:
                        off = (math.degrees(math.atan2(y, x)) - deg + 180) % 360 - 180
                        sides.setdefault(off > 0, []).append((abs(off), row["r"]))
                if len(sides) == 2 and all(abs(a - b) < 0.01 for a, b in zip(*map(min, sides.values()))):
                    return True
        return False

    def angle(self, item, mark, at):
        view, c = item["view"], at(mark["arcs"][0][:2])
        a, b, m = mark["from"], mark["to"], re.match(r"^(?:(\d+)×(.+)=)?(.+)$", item["words"])
        n = int(m.group(1) or 1)
        if not all(re.match("^%s$" % gauge.TURN, t) and self.tally.turn(t, true) for t, true in ((m.group(3), b - a), (m.group(2), (b - a) / n)) if t):
            self.wrong(item["words"], "на модели %s%s°" % ("%d×%s°=" % (n, gauge.shown((b - a) / n)) if n > 1 else "", gauge.shown(b - a)))
            return
        rows = [(item["c"], item["spots"])] + [(o["c"], o["spots"]) for o in item.get("also", ())]
        drawn = next((row for row in rows if math.dist(row[0], c) < ON), None)
        if drawn is None:
            self.wrong(item["words"], "угол стоит не вокруг того центра")
            return
        turns = [a + (b - a) * k / n for k in range(n + 1)]
        there = lambda o, t: abs((t + 45) % 90 - 45) < 1e-3 or self.stands(view, o, t)
        for k, t in enumerate(turns):
            if not there(drawn[0], t):
                self.wrong(item["words"], "угол стоит не между осью вида и осью отверстия" if n == 1 else
                           "на модели ничего нет через %s° от первого" % gauge.shown((b - a) / n * k))
                return
        if item.get("under"):
            for p, q in item["spots"]:
                if abs(q - p - b + a) > 0.01 or not all(there(drawn[0], p + (q - p) * k / n) for k in range(n + 1)):
                    self.wrong(item["words"], "на модели не везде такой угол")
                    return
                self.turns.append((view, tuple(drawn[0]), [p + (q - p) * k / n for k in range(n + 1)], item["words"]))
            if self.many(mark) != len(item["spots"]):
                self.wrong(item["words"], "таких мест %d" % len(item["spots"]))
                return
            self.sets.append((view, drawn[0], [p for p, _q in item["spots"]]))
            return
        self.turns.append((view, tuple(drawn[0]), turns, item["words"]))
        for o, _spots in rows:
            own = next((own for own in ([t for t in turns], [180.0 - t for t in turns], [-t for t in turns], [180.0 + t for t in turns])
                        if all(there(o, t) for t in own) and (n > 1 or self.one_like_it(view, drawn[0], o, own))), None) if o is not drawn[0] else ()
            if own is None:
                self.wrong(item["words"], "вокруг другого центра на модели стоит иначе")
                return
            if own:
                self.turns.append((view, tuple(o), own, item["words"]))

    def one_like_it(self, view, c, o, own):
        need = lambda c: [a for v, p, a, _w, _f in self.rays if v == view and math.dist(p, c) < ON]
        return not need(o) or any(abs((a - t + 180) % 360 - 180) < 0.01 for a in need(o) for t in own)

    def rib(self, item, mark, at):
        view, found, lone = item["view"], [], len(item["places"][0]["sides"]) == 1
        for s in item["places"]:
            lo, hi = s["span"]
            walls = [(n, d) for n, d, away, a, b in self.beside(view, s["c"], s["a"]) if abs(abs(d) - s["r"]) < ON and away == (item["of"] == "rib")
                     and lo - ON < a and b < hi + ON]
            if {1 if d > 0 else -1 for _n, d in walls} != set(s["sides"]):
                self.wrong(item["words"], "на модели здесь нет %s такой ширины" % ("ребра" if item["of"] == "rib" else "паза"))
                return
            found.append([n for n, _d in walls])
            self.rays.append((view, tuple(s["c"]), s["a"], item["words"], [n for n, _d in walls]))
        (x1, y1), (x2, y2) = (at(p) for p in mark["ends"])
        if not self.number(item, item["words"], math.dist((x1, y1), (x2, y2))):
            return
        if self.many(mark) != len(found):
            self.wrong(item["words"], "таких мест %d" % len(found))
        if not lone:
            self.fits.at(item, mark, item["of"] != "rib")
        for s in item["places"]:
            u, v = math.cos(math.radians(s["a"])), math.sin(math.radians(s["a"]))
            off = sorted((y - s["c"][1]) * u - (x - s["c"][0]) * v for x, y in ((x1, y1), (x2, y2)))
            along = [(x - s["c"][0]) * u + (y - s["c"][1]) * v for x, y in ((x1, y1), (x2, y2))]
            if all(abs(o - e) < ON for o, e in zip(off, sorted(side * s["r"] if side in s["sides"] else 0.0 for side in (-1, 1)))) and \
                    s["span"][0] - ON < min(along) and max(along) < s["span"][1] + ON:
                return
        self.wrong(item["words"], "размер стоит не на %s" % ("стенке" if lone else "ребре" if item["of"] == "rib" else "пазу"))

    def bow(self, item, mark, at):
        view, c, R, r = item["view"], item["c"], item["R"], item["r"]
        axis, centre, found = milled.VIEWS[view][2][0], self.place(view, *c), []
        i, j = patterns.plane(axis)
        about, faces = self.faces.about(axis, centre, ("round",)), self.part["faces"]
        for a, e in item["spans"]:
            three = [self.place(view, *(o + R * f(math.radians(t)) for o, f in zip(c, (math.cos, math.sin)))) for t in (a, (a + e) / 2, e)]
            ends = [[n for n, row in self.faces.about(axis, p, ("round",)) if row["inner"] and abs(row["r"] - r) < ON] for p in three[::2]]
            turns = [math.degrees(math.atan2(p[j] - centre[j], p[i] - centre[i])) for p in three]
            within = lambda arc: all((t - arc[0] + 0.01) % 360 < arc[1] + 0.02 for t in turns)
            walls = [[n for n, row in about if row["inner"] == (way > 0) and abs(row["r"] - R - way * r) < ON] for way in (-1, 1)]
            if not all(ends) or not all(own and any(map(within, _turns([faces[n] for n in own]))) for own in walls):
                self.wrong(item["words"], "на модели здесь нет дугового паза такой ширины")
                return
            if not self.number(item, item["words"], self.faces.rows[walls[1][0]]["r"] - self.faces.rows[walls[0][0]]["r"]):
                return
            along = lambda n: min(abs((t - (arc[0] + arc[1] / 2) + 180) % 360 - 180) for arc in _turns([faces[n]]) for t in turns[1:2]) < (e - a) / 2
            found.append(([a, (a + e) / 2, e], [n for own in ends for n in own] + [n for own in walls for n in own if along(n)]))
        self.fits.at(item, mark, True)
        like = sum(b["axis"] == axis and all(abs(b["c"][k] - centre[k]) < ON for k in (i, j)) and abs(b["R"] - R) < ON and abs(b["r"] - r) < ON
                   for b in self.part["bows"])
        if self.many(mark) != like or len(found) != like:
            self.wrong(item["words"], "таких пазов на модели %d" % like)
        near, far = sorted((at(p) for p in mark["ends"]), key=lambda p: math.dist(p, c))
        t, o = (math.degrees(math.atan2(p[1] - c[1], p[0] - c[0])) for p in (near, far))
        if abs(math.dist(near, c) - R + r) > ON or abs(math.dist(far, c) - R - r) > ON or abs((t - o + 180) % 360 - 180) > 0.1 or not any(
                (t - a) % 360 < e - a for a, e in item["spans"]):
            self.wrong(item["words"], "размер стоит не поперёк паза")
        if item.get("far"):
            for (a, _middle, e), own in found:
                self.hung.append((view, c, R, [self.place(view, *(o + R * f(math.radians(t)) for o, f in zip(c, (math.cos, math.sin)))) for t in (a, e)], own,
                                  item["words"]))
        else:
            self.swept.append((view, tuple(c), R, found, item["words"]))

    def directions(self):
        rows, near = {}, lambda a, b: abs((a - b + 180) % 360 - 180) < 0.01
        about = lambda view, c: rows.setdefault((view, round(c[0], 2), round(c[1], 2)), ([], []))
        for view, c, *ray in self.rays:
            about(view, c)[0].append(ray)
        for view, c, *slots in self.swept:
            about(view, c)[1].append(slots)
        for (view, x, y), (rays, swept) in rows.items():
            here = lambda v, c: v == view and math.dist(c, (x, y)) < 0.02
            ties, axes = [(own, words) for v, c, own, words in self.turns if here(v, c)], [0.0, 90.0, 180.0, 270.0]
            free = []
            sets = [(words, [a for a, w, _f in rays if w == words]) for words in dict.fromkeys(w for _a, w, _f in rays)]
            for R, slots, words in swept:
                if not any(here(v, c) and abs(r - R) < ON for v, c, r in self.rings):
                    self.missing(words, "нет радиуса, по которому идёт этот паз")
                sets.append((words, [three[1] for three, _faces in slots]))
                said = [three for three, _faces in slots if any(all(any(near(t, a) for a in own) for t in three[::2]) for own, _w in ties)]
                equal = max(b - a for (a, _m, b), _f in slots) - min(b - a for (a, _m, b), _f in slots) < 0.01
                free += [three for three, _faces in slots] if said and equal else said
            sets += [(None, own) for v, c, own in self.sets if here(v, c)]
            free += [[a, (a + b) / 2, b] for v, c, (a, *_others, b), _w in self.turns if here(v, c) and self.halfway(view, c, (a + b) / 2)]
            for _words, own in sets:
                own = sorted({round(a, 3) % 360 for a in own})
                gaps = [(b - a) % 360 for a, b in zip(own, own[1:] + own[:1])]
                if len(own) > 1 and max(gaps) - min(gaps) < 0.02:
                    free.append(own)

            def reached(ties):
                said, left = list(axes), list(ties)
                while True:
                    more = [own for own in left if any(near(a, t) for a in own for t in said)]
                    if not more:
                        return said
                    left = [own for own in left if own not in more]
                    said += sum(more, [])
            said = reached([own for own, _w in ties] + free)
            known = lambda a: any(near(a, t) for t in said)
            for a, words, faces in rays:
                if known(a):
                    self.sized |= set(faces)
                    self.ribbed |= set(faces)
                else:
                    self.missing(words, "нет угла, под которым он стоит")
            for _R, slots, words in swept:
                for three, faces in slots:
                    if known(three[0]) and known(three[2]):
                        self.sized |= set(faces)
                    else:
                        self.missing(words, "нет угла, под которым стоит этот паз" if three in free else "нет угла между концами этого паза")

    def radius(self, item, mark, at):
        axis = milled.VIEWS[item["view"]][2][0]
        times, one = re.match(r"^(?:(\d+) \D+? )?(.+)$", item["words"]).groups()
        thread = item.get("thread") and self.part["rounds"][item["rounds"][0]]["thread"]
        m = None if thread else re.match(r"^%s(%s)\*?$" % ("Ø" if item["boss"] else "R", NUM), one)
        arcs, tori = [], set()
        for s in item["places"]:
            c = self.place(item["view"], *s["c"])
            own = [i for i, row in self.faces.about(axis, c, ("round",)) if abs(row["r"] - s["r"]) < ON]
            if own:
                arcs.append(own)
                continue
            own = self.torus(axis, c, s["r"])
            if not own:
                self.wrong(item["words"], "на модели здесь нет такого скругления")
                return
            tori.add(own)
        rows = {tuple(round(v, 2) for v in (*self.faces.rows[i]["c"], self.faces.rows[i]["ring"])) for own in tori for i in own}
        there = len(arcs) + len(rows)
        if int(times or 1) != (1 if item.get("ring") else there * self.times):
            self.wrong(item["words"], "таких скруглений %d" % (there * self.times))
            return
        if thread:
            read, rest = gauge.thread(one, thread["size"]) or (None, "")
            wrong = ["резьба " + thread["size"]] if read is None or rest or read["length"] else gauge.named(read, thread)
            if wrong:
                self.wrong(item["words"], "на модели " + ", ".join(wrong))
                return
        elif not m or not self.number(item, m.group(1), (2 if item["boss"] else 1) * item["r"], bool(item.get("ref"))):
            return
        x, y = at(mark["tip"])
        if not any(abs(math.dist((x, y), s["c"]) - s["r"]) < ON for s in item["places"]):
            self.wrong(item["words"], "выноска стоит не на скруглении")
        apart = [r["c"] for r in (self.part["rounds"][n] for n in item["rounds"]) if milled.apart(r)] if not item.get("ring") else []
        if apart and not ("root" in mark and any(math.dist(at(mark["root"]), milled.uv(item["view"], c, self.box)) < ON for c in apart)):
            self.wrong(item["words"], "линия радиуса начинается не в его центре")
        self.sized |= {i for own in (*arcs, *tori) for i in own}
        self.blends(item["r"])

    def torus(self, axis, c, r):
        out = []
        for i, row in enumerate(self.faces.rows):
            k = row["axis"] if row["kind"] == "blend" else None
            if k is not None and k != axis and abs(row["r"] - r) < ON and abs(row["c"][k] - c[k]) < ON and abs(abs(c[3 - k - axis] - row["c"][3 - k - axis]) - row["ring"]) < ON:
                out.append(i)
        return tuple(out)

    def blends(self, r):
        self.sized |= {i for i, row in enumerate(self.faces.rows) if row["kind"] == "blend" and abs(row["r"] - r) < ON}

    def strips(self):
        if self._strips is None:
            self._strips = {}
            for i, row in enumerate(self.faces.rows):
                if row["kind"] == "slant":
                    self._strips[i] = tuple((k, min(c[k] for c in row["corners"]), max(c[k] for c in row["corners"])) for k in range(3) if k != row["axis"])
        return self._strips

    def collars(self):
        if self._collars is None:
            rows = [(i, row) for i, row in enumerate(self.faces.rows) if row["kind"] == "cone" and not row["inner"]]
            like = lambda p, q: p["axis"] == q["axis"] and all(math.dist(a, b) < ON for a, b in zip(p["ends"], q["ends"])) and all(
                k == p["axis"] or abs(a - b) < ON for k, (a, b) in enumerate(zip(p["c"], q["c"])))
            self._collars = {i: (row["axis"], row["c"], *row["ends"]) for i, row in rows if sum(o["sweep"] for _n, o in rows if like(o, row)) > 359.9}
        return self._collars

    def legs(self, i):
        if i in self.strips():
            return sorted(hi - lo for _k, lo, hi in self.strips()[i])
        return sorted(abs(a - b) for a, b in zip(*self.collars()[i][2:])) if i in self.collars() else None

    def outline(self, axis, p, q):
        out = []
        for i, (k, c, *ends) in self.collars().items():
            if k != axis:
                j = 3 - k - axis
                for side in (-1, 1):
                    if all(math.dist((o[k], (o[j] - c[j]) * side), e) < ON for o, e in zip(sorted((p, q), key=lambda o: o[k]), ends)):
                        out.append(i)
        return out

    def bevel(self, i, leg, angle):
        short, long = self.legs(i)
        return self.tally.size(leg, long) and self.tally.turn(angle, math.degrees(math.atan2(short, long)), True)

    def edges(self, faces):
        rows, left, n = self.faces.rows, set(faces), 0
        cones = [i for i, row in enumerate(rows) if row["kind"] == "cone" and i not in left]
        meet = lambda i, j: sum(math.dist(p, q) < ON for p in rows[i]["corners"] for q in rows[j]["corners"]) > 1
        while left:
            more, n = [left.pop()], n + 1
            while more:
                i = more.pop()
                own = [j for j in [*left, *cones] if meet(i, j)]
                left -= set(own)
                cones = [j for j in cones if j not in own]
                more += own
        return n

    def chamfer(self, item, mark, at):
        said, axis = gauge.bevel(item["words"]), milled.VIEWS[item["view"]][2][0]
        if not said:
            self.wrong(item["words"], "это не запись фаски")
            return
        found = set()
        for s in item["places"]:
            p, q = (self.place(item["view"], *e) for e in (s["p"], s["q"]))
            if item.get("strip"):
                own = [i for i, legs in self.strips().items() if p[self.faces.rows[i]["axis"]] is not None and all(
                    p[k] is None or abs((lo + hi) / 2 - p[k]) < ON for k, lo, hi in legs)]
            else:
                own = [i for i, legs in self.strips().items() if self.faces.rows[i]["axis"] == axis and all(
                    abs(min(p[k], q[k]) - lo) < ON and abs(max(p[k], q[k]) - hi) < ON for k, lo, hi in legs) and abs(sum(
                        self.faces.rows[i]["n"][k] * (q[k] - p[k]) for k, _lo, _hi in legs)) < ON] or self.outline(axis, p, q)
            if not own:
                self.wrong(item["words"], "на модели здесь нет фаски")
                return
            right = {i for i in own if self.bevel(i, *said[1:])}
            if not right:
                short, long = self.legs(own[0])
                self.wrong(item["words"], "на модели фаска %s на %s" % (gauge.shown(long), gauge.shown(short)))
                return
            found |= right
        found |= {i for i in item["faces"] if self.legs(i) and self.bevel(i, *said[1:])}
        times = self.edges(found) * self.times
        if said[0] != times:
            self.wrong(item["words"], "таких фасок %d" % times)
        x, y = at(mark["tip"])
        if not any(abs(math.dist((x, y), s["p"]) + math.dist((x, y), s["q"]) - math.dist(s["p"], s["q"])) < ON for s in item["places"]):
            self.wrong(item["words"], "запись стоит не на фаске")
        self.sized |= found

    def section(self, item, mark, at):
        view = self.part["views"][item["cut"]]
        a = milled.VIEWS[item["cut"]][2][0]
        c = at((mark.get("x", 0.0), mark.get("y", 0.0)))[0 if item["upright"] else 1]
        if abs(c - view["at"]) > ON or not 0 < c < self.box[a]:
            self.wrong(item["words"], "линия разреза стоит не там, где сделан разрез")

    def title(self, item, mark, at):
        d = self.said["details"][item["detail"]] if "detail" in item else {}
        if bool(d.get("turn")) != bool(mark["arcs"]):
            self.wrong(item["words"], "нет знака «повёрнуто»" if d.get("turn") else "знак «повёрнуто» лишний")

    def region(self, item, mark, at):
        d = next((d for d in self.said.get("details", ()) if d["letter"] == item["words"] and d["view"] == item["view"]), None)
        if d is None:
            self.wrong(item["words"], "выносного элемента с этой буквой нет")
            return
        x, y, r = mark["arcs"][0][:3]
        corners = [[u, v] for u in (d["box"][0], d["box"][2]) for v in (d["box"][1], d["box"][3])]
        if d.get("turn"):
            corners = [milled.about(["L", *c, *c], d["c"], -d["turn"])[1:3] for c in corners]
        edge = at((x + r, y))[0] - at((x, y))[0]
        if any(math.dist(at((x, y)), c) > edge + ON for c in corners):
            self.wrong(item["words"], "обведено не то место, что показано крупно")
        if "group" in d:
            times = len(self.part["groups"][d["group"]]["faces"])
            if self.many(mark) == times:
                self.counted.add(d["group"])
            else:
                self.wrong(item["words"], "таких мест %d" % times)

    def requirements(self):
        rounded = {i for r in self.part["rounds"] for i in r["faces"] if self.faces.rows[i]["kind"] == "round"}
        for line in self.said["tt"]:
            m = re.match(r"^Неуказанные радиусы(?: (%s)|: наружные (%s) мм, внутренние (%s)) мм\.$" % (NUM, NUM, NUM), line["text"])
            for words, hollow in zip(m.groups(), (None, False, True)) if m else ():
                for i, row in enumerate(self.faces.rows) if words else ():
                    if (row["kind"] == "blend" or i in rounded) and (hollow is None or row["hollow"] in (None, hollow)) and self.tally.size(words, row["r"]):
                        self.sized.add(i)
        if self.common:
            self.sized |= {i for i in [*self.strips(), *self.collars()] if self.bevel(i, *self.common[1:])}
        for s in self.part["slants"]:
            if s["chamfer"] and set(s["faces"]) & self.sized:
                self.sized |= {i for i in s["faces"] if self.faces.rows[i]["kind"] in ("cone", "other")}

    def whole(self):
        of_fans = {kind: {n for f in self.part["fans"] for n in f[kind]} for kind in ("slots", "arcs")}
        for n in of_fans["slots"]:
            o = self.part["slots"][n]
            if not all(any(milled.VIEWS[v][2][0] == o["axis"] and abs(math.dist(milled.uv(v, end, self.box), c) - r) < ON for v, c, r in self.rings) for end in o["c"]):
                self.missing("паз", "нет размера до его конца")
        follows, known = set(), {}
        slopes = [s for s in self.part["slants"] if not s["chamfer"] and not set(s["faces"]) & self.ribbed]
        arcs_of = {n: r for n, r in enumerate(self.part["rounds"]) if r["kind"] != "fillet" and n not in of_fans["arcs"]}
        for a in self.along:
            spots, looks = [], {}
            flat = [(i, row) for i, row in enumerate(self.faces.rows) if row["kind"] == "flat" and row["axis"] == a
                    and i not in self.own | self.ribbed | self.grouped]
            level = lambda row: next((c for c in looks if abs(c - row["at"]) < ON), row["at"])
            for _i, row in flat if a == 2 and self.times == 1 else ():
                looks.setdefault(level(row), set()).add(1 if row["n"][a] > 0 else -1)
            two = [c for c, own in looks.items() if len(own) > 1 and ON < c < self.box[a] - ON]

            def spot(c, way=1):
                if way < 0 and any(abs(c - o) < ON for o in two):
                    c += 1e6
                n = next((n for n, o in enumerate(spots) if abs(o - c) < ON), None)
                if n is None:
                    spots.append(c)
                    return len(spots) - 1
                return n
            homes = self.homes(a)
            for c in homes:
                spot(c)
            flats = {i: spot(row["at"], row["n"][a]) for i, row in flat}
            noted = []
            for i, to in self.deep[a]:
                spots.append(math.nan)
                flats[i] = len(spots) - 1
                noted.append((len(spots) - 1, spot(to, self.faces.rows[i]["n"][a])))
            axes = {}
            for n, h in enumerate(self.part["holes"]):
                if h["axis"] != a and n not in self.placed:
                    axes[n] = spot(h["c"][a])
            for r in arcs_of.values():
                if r["axis"] != a:
                    spot(r["c"][a])
                    if r.get("far") and r["far"][0] == a:
                        spot(r["c"][a] + r["far"][1] * r["r"])
            corners = {spot(s[e][a]) for s in slopes if s["axis"] != a for e in "pq" if e not in s.get("touch", ())} | {
                spot(p["at"][a]) for r in arcs_of.values() if r["axis"] != a and (r.get("far") == [] or "arrow" in r) for p in r["corners"] if "touch" not in p}
            middles = {spot(c[a]): "центр" for c in (self.place(v, *c) for v, c in self.centres) if c[a] is not None}
            middles.update({spot(c[a]): "паз" for n, o in enumerate(self.part["slots"]) if o["axis"] != a and n not in of_fans["slots"] for c in o["c"]})
            middles.update({spot(p[a]): "конец дугового паза" for _view, _c, _r, ends, _own, _w in self.hung for p in ends if p[a] is not None})
            middles.update({spot(t): "конец резьбы" for t in self.threads(a)})
            tree = list(range(len(spots) + 4 * len(self.ties[a]) + 8 * len(self.part["rounds"])))

            def root(n):
                while tree[n] != n:
                    n = tree[n]
                return n

            def arcs(starred):
                for n, r in enumerate(self.part["rounds"]):
                    if r["axis"] != a and r["kind"] != "fillet" and set(r["faces"]) & self.sized and (n in self.starred) == starred:
                        tops = [r["c"][a] + side * r["r"] for side in (-1, 1)]
                        tops = [t for side, t in zip((-1, 1), tops) if min(abs(t), abs(t - self.box[a])) < ON or r.get("far") == [a, side] or any(
                            abs(e[a] - t) < ON for e in r["ends"])]
                        own = [spot(c) for c in [r["c"][a], *tops] if any(abs(c - o) < ON for o in spots)]
                        if len({root(m) for m in own}) < len(own):
                            follows.add(n)
                        for m in own[1:]:
                            tree[root(m)] = root(own[0])
            arcs(False)
            for (p, way), (q, other), words in self.ties[a]:
                m, n = root(spot(p, way[-1])), root(spot(q, other[-1]))
                if m == n:
                    self.wrong(words, "размер лишний: он уже следует из других")
                tree[m] = n
                for c, w in ((p, way[0]), (q, other[0])):
                    tree[root(spot(c, w))] = root(n)
            for p, q in self.same[a]:
                tree[root(spot(p))] = root(spot(q))
            for m, n in noted:
                tree[root(m)] = root(n)
            arcs(True)
            same = self.like_slots(a, spot, root)
            for m, n in same:
                tree[root(m)] = root(n)
            here = spot(homes[0])
            needed = {n for i, n in flats.items() if i not in {i for i, _to in self.deep[a]}} | set(axes.values()) | set(middles) | corners | {
                spot(r["c"][a]) for r in arcs_of.values() if r["axis"] != a and "far" not in r}
            home = root(here if self.middle or here in needed or not needed else min(needed, key=lambda n: abs(spots[n] - homes[0])))
            for i, n in flats.items():
                if root(n) != home:
                    self.sized.discard(i)
                else:
                    self.sized.add(i)
            for n, c in axes.items():
                if root(c) != home:
                    self.missing(self.name(n), "нет размера до оси по %s" % "XYZ"[a])
            for n, what in middles.items():
                if root(n) != home:
                    self.missing(what, "нет размера до него по %s" % "XYZ"[a])
            known[a] = [c for n, c in enumerate(spots) if root(n) == home]
        follows |= self.contour(slopes, arcs_of, known)
        for view, c, r, ends, own, words in self.hung:
            if not any(v == view and math.dist(o, c) < 0.02 and abs(r - s) < ON for v, o, s in self.rings):
                self.missing(words, "нет радиуса, по которому идёт этот паз")
            elif all(any(abs(p[a] - o) < ON for o in known[a]) for p in ends for a in self.along if p[a] is not None):
                self.sized |= set(own)
        for n in sorted(self.starred - follows):
            self.missing("R%s*" % gauge.shown(self.part["rounds"][n]["r"]), "радиус дан для справок, но ни из чего не следует")
        for n, h in enumerate(self.part["holes"]):
            times = self.said_of.get(n, 0)
            if times == 1 or times == 0 and h["twin"] is not None and self.said_of.get(h["twin"], 0) == 1:
                continue
            if times:
                self.wrong(self.name(n), "отверстие записано дважды")
            else:
                self.missing(self.name(n), "отверстие без записи")

    def contour(self, slopes, arcs, known):
        rows, along = self.faces.rows, lambda axis: [a for a in self.along if a != axis]
        lost = lambda p, axis: [a for a in along(axis) if not any(abs(p[a] - c) < ON for c in known[a])]
        sized = lambda r: bool(set(r["faces"]) & self.sized)
        done, straight, follows = {n for n, r in arcs.items() if not lost(r["c"], r["axis"])}, [], set()

        def touching(r, face):
            o, own = rows[face], rows[r["faces"][0]]
            n = o["n"]
            return abs(abs(sum(n[a] * (own["c"][a] - o["o"][a]) for a in range(3) if a != own["axis"])) - own["r"]) < ON

        def held(s, e):
            n = s.get("touch", {}).get(e)
            if n is None:
                return not lost(s[e], s["axis"])
            return n in done and sized(self.part["rounds"][n]) and touching(self.part["rounds"][n], s["faces"][0])

        def ends_held(r):
            for p in r.get("corners", ()):
                walls = [s["faces"][0] for s in straight if s["axis"] == r["axis"]] + [
                    i for i, row in enumerate(rows) if row["kind"] == "flat" and row["axis"] in along(r["axis"]) and any(abs(row["at"] - c) < ON for c in known[row["axis"]])]
                on = lambda i: abs(sum(rows[i]["n"][a] * (p["at"][a] - rows[i]["o"][a]) for a in along(r["axis"]))) < ON
                if lost(p["at"], r["axis"]) and not ("touch" in p and any(on(i) and touching(r, i) for i in walls)):
                    return False
            return "corners" in r

        def topped(r):
            if not r.get("far"):
                return False
            a, side = r["far"]
            return any(abs(r["c"][a] + side * r["r"] - c) < ON for c in known[a])
        more = True
        while more:
            fresh = [s for s in slopes if not any(s is o for o in straight) and held(s, "p") and held(s, "q")]
            bent = {n for n, r in arcs.items() if n not in done and ends_held(r) and (topped(r) if n in self.starred else sized(r))}
            follows |= bent & self.starred
            straight += fresh
            done |= bent
            more = bool(fresh or bent)
            for n in bent - self.starred:
                for a in along(arcs[n]["axis"]):
                    tops = [arcs[n]["c"][a] + side * arcs[n]["r"] for side in (-1, 1)]
                    tops = [t for t in tops if not any(row["kind"] == "flat" and row["axis"] == a and abs(row["at"] - t) < ON for row in rows)]
                    for (p, _way), (q, _other), words in self.ties[a]:
                        if any(abs(c - t) < ON for c in (p, q) for t in tops):
                            self.wrong(words, "размер лишний: он уже следует из других")
        for s in slopes:
            if any(s is o for o in straight):
                self.sized |= set(s["faces"])
                continue
            for e in "pq":
                if not held(s, e):
                    where = lost(s[e], s["axis"]) if e not in s.get("touch", ()) else ()
                    for a in where:
                        self.missing("скос", "нет размера до его конца по %s" % "XYZ"[a])
                    if not where:
                        self.missing("скос", "не сказано, где дуга, которой он касается")
        for n, r in arcs.items():
            if n not in done:
                ends = [a for p in r["corners"] if "touch" not in p for a in lost(p["at"], r["axis"])] if r.get("far") == [] or "arrow" in r else []
                for a in ends or lost(r["c"], r["axis"]):
                    self.missing(("дуга R%s" if ends else "центр R%s") % gauge.shown(r["r"]), "нет размера до %s по %s" % ("её конца" if ends else "него", "XYZ"[a]))
        return follows

    def homes(self, a):
        return 0.0, self.box[a]

    def name(self, n):
        said = next((i["hole"] for i in self.items if i["kind"] == "holes" and n in i["holes"]), None)
        return said or "Ø" + gauge.shown(2 * min(s["p"][1] for s in self.part["holes"][n]["segs"] if s["kind"] == "cyl"))

    def pockets(self):
        sections = [(milled.VIEWS[v][2][0], self.part["views"][v]["at"]) for v in self.said["names"] if v.startswith("cut")]
        noted = {i for rows in self.deep for i, _to in rows}
        for (a, at, mouth, _way, _area), own in milled.floors(self.part).items():
            rows = [self.part["planes"][n] for n in own]
            if not any(noted & set(p["faces"]) or any(t != a and milled.goes_through(p, t, c) for t, c in sections) for p in rows):
                self.missing("карман", "не показано, что он глубиной " + gauge.shown(abs(mouth - at)))

    def like_slots(self, a, spot, root):
        rows, out, of_fans = {}, [], {n for f in self.part["fans"] for n in f["slots"]}
        for n, s in enumerate(self.part["slots"]):
            if s["axis"] != a and n not in of_fans:
                key = (s["axis"], round(s["r"], 3), *(round(q - p, 3) for p, q in zip(*s["c"]) if p is not None))
                rows.setdefault(key, []).append([spot(c[a]) for c in s["c"]])
        for own in rows.values():
            if any(root(p) == root(q) for p, q in own):
                out += [(p, q) for p, q in own]
        return out


class _One(_Check):
    def __init__(self, whole, n, circle):
        g = whole.part["groups"][n]
        self.n, self.whole_part, self.along, self.times = n, whole, patterns.plane(g["axis"]), len(g["faces"])
        own = set(milled.of_one(g))
        level = {i for i, row in enumerate(whole.faces.rows) if row["kind"] == "flat" and row["axis"] == g["axis"]}
        faces = [_spun(f, g["axis"], g["c"], -g["turn"]) if i in own | level else {"surf": None, "name": f["name"]} for i, f in enumerate(whole.part["faces"])]
        super().__init__(dict(g["part"], faces=faces), whole.said, whole.shown, whole.page)
        self.tally = whole.tally
        way = round(g["turns"][g["rep"]] / 90) % 4
        self.middle = dict(enumerate(g["c"]))
        self.middle[self.along[way % 2]] += circle["r"] * (1 if way < 2 else -1)
        self.centres.append((circle["view"], milled.uv(circle["view"], [self.middle[a] for a in range(3)], self.box)))

    def mine(self, item):
        return item.get("group") == self.n and not item.get("all")

    def where(self, item, origin, k):
        return super().where(item, origin[:2], k)

    def homes(self, a):
        return (self.middle[a],)

    def run(self):
        self.each()
        self.requirements()
        for a in self.along:
            c = (self.middle[a], (-1, 1))
            self.ties[a] = [t for p, q, words in self.ties[a] for t in (
                ((p, c, words), (c, q, words)) if abs(p[0] + q[0] - 2 * c[0]) < ON else ((p, q, words),))]
        self.directions()
        self.whole()


def check(part, said, shown, page):
    return _Check(part, said, shown, page).run()
