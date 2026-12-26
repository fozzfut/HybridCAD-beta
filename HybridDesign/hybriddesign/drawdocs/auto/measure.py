# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The finished sheet of a milled part against its solid."""
import math
import re

from ..standards import say
from . import milled, plan
from .check import NEAR, NUM, ON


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
            return {"kind": "other"} if k is None else {"kind": "slant", "axis": k, "n": n, "o": f["o"]}
        if f["surf"] in ("Toroid", "Sphere"):
            return {"kind": "blend", "r": f["r"]}
        if f["surf"] not in ("Cylinder", "Cone"):
            return {"kind": "other"}
        k = next((a for a in range(3) if abs(abs(f["axis"][a]) - 1) < 1e-6), None)
        if k is None:
            return {"kind": "other"}
        c, way = list(f["c"]), f["axis"][k]
        if f["surf"] == "Cylinder":
            ends = [(c[k] + way * v, f["r"]) for v in f["vrange"]]
        else:
            a = math.radians(f["semi"])
            ends = [(c[k] + way * v * math.cos(a), f["r"] + v * math.sin(a)) for v in f["vrange"]]
        u = f["urange"]
        return {"kind": "round" if f["surf"] == "Cylinder" else "cone", "axis": k, "c": c, "r": f["r"], "ends": sorted(ends),
                "sweep": math.degrees(u[1] - u[0])}

    def about(self, axis, c, kinds=("round", "cone")):
        return [(i, row) for i, row in enumerate(self.rows) if row["kind"] in kinds and row["axis"] == axis
                and all(abs(row["c"][a] - c[a]) < ON for a in range(3) if a != axis)]


class _Check:
    def __init__(self, part, said, shown, page):
        self.part, self.said, self.shown, self.page = part, said, shown, page
        self.box, self.faces = part["size"], _Faces(part)
        self.findings, self.sized = [], set()
        self.ties = [[], [], []]
        self.same = [[], [], []]
        self.deep = [[], [], []]
        self.said_of = {}
        self.placed = set()
        self.own = set()
        self.rings = []
        self.turns = []
        self.rays = []
        self.centres = [(i["view"], o["c"]) for i in said["items"] if i["kind"] in ("circle", "angle") for o in [i, *i.get("also", ())]] + [
            (i["view"], p["c"]) for i in said["items"] if i["kind"] == "rib" for p in i["places"]]
        self.flat_on = {}
        self.ribbed = set()
        self.starred = {n for i in said["items"] if i["kind"] == "radius" and i.get("ref") for n in i["rounds"]}

    def wrong(self, words, why):
        self.findings.append("«%s»: %s" % (words, why))

    def run(self):
        texts = {(round(m["at"][0], 2), round(m["at"][1], 2)): m["s"] for m in self.page["marks"] if m["k"] == "text"}
        for item, mark, origin, k in self.shown:
            for x, y, words, _size, _angle in mark["texts"]:
                if not any(texts.get((round(x + dx, 2), round(y + dy, 2))) == say(words) for dx in (0, -0.01, 0.01) for dy in (0, -0.01, 0.01)):
                    self.wrong(words, "на листе напечатано не то")
            at = lambda p: ((p[0] - origin[0]) / k, (p[1] - origin[1]) / k)
            getattr(self, item["kind"])(item, mark, at)
        for item in self.said["items"]:
            if not any(item is s[0] for s in self.shown):
                self.wrong(item["words"], "нет на листе")
        self.requirements()
        self.directions()
        self.whole()
        self.pockets()
        left = [self.part["faces"][i]["name"] for i in range(len(self.faces.rows)) if i not in self.sized | self.own]
        return {"checked": len(self.shown), "findings": self.findings, "left": left}

    def number(self, item, said, true):
        if said not in {plan.number(true + d) for d in (0.0, NEAR, -NEAR)}:
            self.wrong(item["words"], "на модели %s" % plan.number(true))
            return False
        return True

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
        for row in self.faces.rows:
            if row["kind"] == "round" and row["axis"] != a:
                if abs(row["c"][a] - p[a]) < ON:
                    return row["c"][a], []
                for side in (-1, 1):
                    if abs(row["c"][a] + side * row["r"] - p[a]) < ON:
                        return row["c"][a] + side * row["r"], []
            if row["kind"] == "slant" and row["axis"] != a and None not in [p[k] for k in range(3) if k != row["axis"]]:
                if abs(sum(row["n"][k] * (p[k] - row["o"][k]) for k in range(3) if k != row["axis"])) < ON:
                    return p[a], []
        return None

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
        if not self.number(item, m.group(3), q - p) or m.group(4):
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
            if item.get("like"):
                self.alike(item, mark, a, q - p)
        self.sized |= set(own + more)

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
        if [t[2] for t in mark["texts"][1:]] != ["%d %s" % (times, plan._times(times, "место", "места", "мест"))]:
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
        if len(bottoms) > 1 and [t[2] for t in mark["texts"][1:]] != ["%d %s" % (len(bottoms), plan._times(len(bottoms), "место", "места", "мест"))]:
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
        like = [s for s in self.part["slots"] if s["axis"] == axis and abs(s["r"] - item["places"][0]["r"]) < ON]
        if len(like) != item["times"]:
            self.wrong(item["words"], "таких пазов на модели %d" % len(like))

    def segments(self, h):
        lo, hi = h["segs"][0]["p"][0], h["segs"][-1]["q"][0]
        rows, own, about = [], [], self.faces.about(h["axis"], h["c"])
        for i, row in about:
            (x0, r0), (x1, r1) = row["ends"]
            if not lo - ON < (x0 + x1) / 2 < hi + ON or row["kind"] == "round" and not any(
                    s["kind"] == "cyl" and abs(s["p"][1] - r0) < ON for s in h["segs"]):
                continue
            if row["kind"] == "cone" and i not in h["faces"] and sum(
                    o["sweep"] for _j, o in about if o["kind"] == "cone" and all(abs(a - b) < ON for e, f in zip(o["ends"], row["ends"]) for a, b in zip(e, f))) < 270:
                continue
            if row["kind"] == "round":
                x0, x1 = lo if h["open"][0] and x0 < lo else x0, hi if h["open"][1] and x1 > hi else x1
            own.append(i)
            rows.append({"kind": "cyl" if row["kind"] == "round" else "cone", "p": [x0, r0], "q": [x1, r1]})
        out = []
        for s in sorted(rows, key=lambda s: (round(s["p"][0], 2), round(s["q"][0], 2))):
            last = out[-1] if out else None
            if last and last["kind"] == s["kind"] and abs(last["p"][1] - s["p"][1]) < 1e-3 and abs(last["q"][1] - s["q"][1]) < 1e-3 and (
                    s["kind"] == "cyl" or abs(last["p"][0] - s["p"][0]) < 1e-3):
                last["q"] = max(last["q"], s["q"])
            else:
                out.append(s)
        for i, row in enumerate(self.faces.rows):
            if row["kind"] == "flat" and row["axis"] == h["axis"] and i in h["faces"]:
                circles = self.part["faces"][i]["circles"]
                if any(all(abs(c[a] - h["c"][a]) < ON for a in range(3) if a != h["axis"]) for c, _x, _r in circles):
                    own.append(i)
        return out, own

    def holes(self, item, mark, at):
        axis, side = milled.VIEWS[item["view"]][2]
        words = item["words"]
        for n, p in zip(item["holes"], item["at"]):
            h, c = self.part["holes"][n], self.place(item["view"], *p)
            if h["axis"] != axis or any(abs(h["c"][a] - c[a]) > ON for a in range(3) if a != axis):
                self.wrong(words, "на модели здесь нет отверстия")
                return
            for m in [n] + ([h["twin"]] if item["both"] and h["twin"] is not None else []):
                segs, own = self.segments(self.part["holes"][m])
                if not segs:
                    self.wrong(words, "на модели здесь нет отверстия")
                    return
                true, _notes = plan.hole_words(dict(self.part["holes"][m], segs=segs), self.common())
                whole = ("%d отв. " % len(item["at"]) if len(item["at"]) > 1 else "") + true + (" с двух сторон" if item["both"] else "")
                if words != whole:
                    self.wrong(words, "на модели %s" % whole)
                    return
                self.sized |= set(own)
                self.own |= {i for i in own if self.faces.rows[i]["kind"] == "flat"}
                self.said_of[m] = self.said_of.get(m, 0) + 1
        x, y = at(mark["tip"])
        if not any(abs(math.dist((x, y), p) - max(item["edge"], item["thread"] or 0)) < ON for p in item["at"]):
            self.wrong(words, "выноска стоит не на отверстии")

    def common(self):
        for line in self.said["tt"]:
            m = re.match(r"^Неуказанные фаски (%s)×(\d+)°\.$" % NUM, line["text"])
            if m:
                return float(m.group(1).replace(",", ".")), float(m.group(2))
        return None

    def circle(self, item, mark, at):
        axis, rows = milled.VIEWS[item["view"]][2][0], [item, *item["also"]]
        self.rings += [(item["view"], o["c"], item["r"]) for o in rows]
        for o, a in ((o, a) for o in rows for a in o["angles"]):
            p = self.place(item["view"], *(c + item["r"] * f(math.radians(a)) for c, f in zip(o["c"], (math.cos, math.sin))))
            if not self.faces.about(axis, p):
                self.wrong(item["words"], "оси отверстий лежат не на этой окружности")
                return
            self.placed |= {n for n, h in enumerate(self.part["holes"]) if h["axis"] == axis
                            and all(abs(h["c"][k] - p[k]) < ON for k in range(3) if k != axis)}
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
        for row in self.faces.rows:
            if row["kind"] in ("round", "cone") and row["axis"] == axis:
                x, y = (a - b for a, b in zip(milled.uv(view, row["c"], self.box), c))
                if abs(y * u - x * v) < ON and x * u + y * v > ON:
                    return True
        walls = [(d, away) for _n, d, away, _from, _to in self.beside(view, c, deg)]
        return any(abs(d + e) < ON and away == other for d, away in walls for e, other in walls) or any(
            abs(d) - p["r"] < ON for d, _away in walls for i in self.said["items"] if i["kind"] == "rib" for p in i["places"])

    def angle(self, item, mark, at):
        view, c = item["view"], at(mark["arcs"][0][:2])
        a, b, m = mark["from"], mark["to"], re.match(r"^(?:(\d+)×(.+)=)?(.+)$", item["words"])
        n = int(m.group(1) or 1)
        if m.group(3) != plan.degrees(b - a) or n > 1 and m.group(2) != plan.degrees((b - a) / n):
            self.wrong(item["words"], "на модели %s" % (plan.degrees(b - a) if n == 1 else "%d×%s=%s" % (n, plan.degrees((b - a) / n), plan.degrees(b - a))))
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
                           "на модели ничего нет через %s от первого" % plan.degrees((b - a) / n * k))
                return
            self.turns.append((view, tuple(drawn[0]), t))
        for o, _spots in rows:
            own = next((own for own in ([t for t in turns], [180.0 - t for t in turns], [-t for t in turns], [180.0 + t for t in turns])
                        if all(there(o, t) for t in own) and (n > 1 or self.one_like_it(view, drawn[0], o, own))), None) if o is not drawn[0] else ()
            if own is None:
                self.wrong(item["words"], "вокруг другого центра на модели стоит иначе")
                return
            self.turns += [(view, tuple(o), t) for t in own]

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
        words = [t[2] for t in mark["texts"][1:]]
        if len(found) > 1 and (not words or int(words[0].split()[0]) != len(found)):
            self.wrong(item["words"], "таких мест %d" % len(found))
        for s in item["places"]:
            u, v = math.cos(math.radians(s["a"])), math.sin(math.radians(s["a"]))
            off = sorted((y - s["c"][1]) * u - (x - s["c"][0]) * v for x, y in ((x1, y1), (x2, y2)))
            along = [(x - s["c"][0]) * u + (y - s["c"][1]) * v for x, y in ((x1, y1), (x2, y2))]
            if all(abs(o - e) < ON for o, e in zip(off, sorted(side * s["r"] if side in s["sides"] else 0.0 for side in (-1, 1)))) and \
                    s["span"][0] - ON < min(along) and max(along) < s["span"][1] + ON:
                return
        self.wrong(item["words"], "размер стоит не на %s" % ("стенке" if lone else "ребре" if item["of"] == "rib" else "пазу"))

    def directions(self):
        about = {}
        for view, c, deg, words, faces in self.rays:
            about.setdefault((view, round(c[0], 2), round(c[1], 2)), []).append((deg % 360, words, faces))
        for (view, x, y), rows in about.items():
            said = [t % 360 for v, c, t in self.turns if v == view and math.dist(c, (x, y)) < 0.02] + [0.0, 90.0, 180.0, 270.0]
            near = lambda a, b: abs((a - b + 180) % 360 - 180) < 0.01
            known = lambda a: any(near(a, t) for t in said)
            for words in {w for _a, w, _f in rows}:
                own = sorted({round(a, 3) % 360 for a, w, _f in rows if w == words})
                gaps = [(b - a) % 360 for a, b in zip(own, own[1:] + own[:1])]
                if len(own) > 2 and max(gaps) - min(gaps) < 0.02 and any(known(a) for a in own):
                    said += own
            for a, words, faces in rows:
                if known(a):
                    self.sized |= set(faces)
                    self.ribbed |= set(faces)
                else:
                    self.wrong(words, "нет угла, под которым он стоит")

    def radius(self, item, mark, at):
        axis = milled.VIEWS[item["view"]][2][0]
        rx = r"^(?:(\d+) \D+ )?%s(%s)\*?$" % ("Ø" if item["boss"] else "R", NUM)
        m = re.match(rx, item["words"])
        arcs = []
        for s in item["places"]:
            c = self.place(item["view"], *s["c"])
            own = [i for i, row in self.faces.about(axis, c, ("round",)) if abs(row["r"] - s["r"]) < ON]
            if not own:
                self.wrong(item["words"], "на модели здесь нет такого скругления")
                return
            arcs.append(own)
        times = 1 if item.get("ring") else len(arcs)
        if not m or int(m.group(1) or 1) != times or not self.number(item, m.group(2), (2 if item["boss"] else 1) * item["r"]):
            if m and int(m.group(1) or 1) != times:
                self.wrong(item["words"], "таких скруглений %d" % len(arcs))
            return
        x, y = at(mark["tip"])
        if not any(abs(math.dist((x, y), s["c"]) - s["r"]) < ON for s in item["places"]):
            self.wrong(item["words"], "выноска стоит не на скруглении")
        apart = [r["c"] for r in (self.part["rounds"][n] for n in item["rounds"]) if milled.apart(r)] if not item.get("ring") else []
        if apart and not ("root" in mark and any(math.dist(at(mark["root"]), milled.uv(item["view"], c, self.box)) < ON for c in apart)):
            self.wrong(item["words"], "линия радиуса начинается не в его центре")
        self.sized |= {i for own in arcs for i in own}
        self.blends(item["r"])

    def blends(self, r):
        self.sized |= {i for i, row in enumerate(self.faces.rows) if row["kind"] == "blend" and abs(row["r"] - r) < ON}

    def chamfer(self, item, mark, at):
        axis = milled.VIEWS[item["view"]][2][0]
        m = re.match(r"^(?:(\d+) \D+ )?(%s×\S+)$" % NUM, item["words"])
        found = []
        for s in item["places"]:
            p, q = (self.place(item["view"], *e) for e in (s["p"], s["q"]))
            if item.get("strip"):
                own = [o for o in self.part["slants"] if o["chamfer"] and abs(p[o["axis"]] or 0) + abs(q[o["axis"]] or 0) > 0 and all(
                    p[k] is None or abs((o["p"][k] + o["q"][k]) / 2 - p[k]) < ON for k in range(3) if k != o["axis"])]
                own = [o for o in own if m and plan.chamfer_words(o["chamfer"]) == m.group(2)]
                if not own:
                    self.wrong(item["words"], "на модели здесь нет такой фаски")
                    return
                found += [i for o in own for i in o["faces"]]
                continue
            own = [i for i, row in enumerate(self.faces.rows) if row["kind"] == "slant" and row["axis"] == axis and all(
                abs(sum(row["n"][k] * (e[k] - row["o"][k]) for k in range(3) if k != axis)) < ON for e in (p, q))]
            legs = sorted(abs(p[k] - q[k]) for k in range(3) if k != axis)
            angle = math.degrees(math.atan2(*legs))
            true = plan.chamfer_words([legs[1], round(angle, 3)])
            if not own or not m or m.group(2) != true:
                self.wrong(item["words"], "на модели %s" % true if own else "на модели здесь нет фаски")
                return
            found += own
        true = m.group(2)
        found += [i for o in self.part["slants"] if o["chamfer"] and plan.chamfer_words(o["chamfer"]) == true and set(o["faces"]) <= set(item["faces"]) for i in o["faces"]]
        times = len({o["loop"] for o in self.part["slants"] if o["chamfer"] and set(o["faces"]) & set(found)})
        if int(m.group(1) or 1) != times:
            self.wrong(item["words"], "таких фасок %d" % times)
        x, y = at(mark["tip"])
        if not any(abs(math.dist((x, y), s["p"]) + math.dist((x, y), s["q"]) - math.dist(s["p"], s["q"])) < ON for s in item["places"]):
            self.wrong(item["words"], "запись стоит не на фаске")
        self.sized |= set(found)

    def section(self, item, mark, at):
        view = self.part["views"][item["cut"]]
        a = milled.VIEWS[item["cut"]][2][0]
        c = at((mark.get("x", 0.0), mark.get("y", 0.0)))[0 if item["upright"] else 1]
        if abs(c - view["at"]) > ON or not 0 < c < self.box[a]:
            self.wrong(item["words"], "линия разреза стоит не там, где сделан разрез")

    def title(self, item, mark, at):
        pass

    def region(self, item, mark, at):
        x, y, r = mark["arcs"][0][:3]
        corners = [(u, v) for u in (item["box"][0], item["box"][2]) for v in (item["box"][1], item["box"][3])]
        edge = at((x + r, y))[0] - at((x, y))[0]
        if any(math.dist(at((x, y)), c) > edge + ON for c in corners):
            self.wrong(item["words"], "обведено не то место, что показано крупно")
        if not any(d["letter"] == item["words"] and d["view"] == item["view"] and d["box"] == item["box"] for d in self.said.get("details", ())):
            self.wrong(item["words"], "выносного элемента с этой буквой нет")

    def requirements(self):
        for line in self.said["tt"]:
            m = re.match(r"^Неуказанные радиусы (%s) мм\.$" % NUM, line["text"])
            if m:
                self.sized |= {i for i, row in enumerate(self.faces.rows) if row["kind"] == "blend" and plan.number(row["r"]) == m.group(1)}
                self.sized |= {i for r in self.part["rounds"] for i in r["faces"] if self.faces.rows[i]["kind"] == "round"
                               and plan.number(self.faces.rows[i]["r"]) == m.group(1)}
        legs = self.common()
        for s in self.part["slants"]:
            if s["chamfer"] and legs and plan.chamfer_words(s["chamfer"]) == plan.chamfer_words(legs):
                self.sized |= set(s["faces"])
            elif s["chamfer"] and set(s["faces"]) & self.sized:
                self.sized |= {i for i in s["faces"] if self.faces.rows[i]["kind"] in ("cone", "other")}

    def whole(self):
        of_fans = {kind: {n for f in self.part["fans"] for n in f[kind]} for kind in ("slots", "arcs")}
        for n in of_fans["slots"]:
            o = self.part["slots"][n]
            if not all(any(milled.VIEWS[v][2][0] == o["axis"] and abs(math.dist(milled.uv(v, end, self.box), c) - r) < ON for v, c, r in self.rings) for end in o["c"]):
                self.wrong("паз", "нет размера до его конца")
        follows = set()
        for a in range(3):
            spots, looks = [], {}
            flat = [(i, row) for i, row in enumerate(self.faces.rows) if row["kind"] == "flat" and row["axis"] == a and i not in self.own | self.ribbed]
            level = lambda row: next((c for c in looks if abs(c - row["at"]) < ON), row["at"])
            for _i, row in flat if a == 2 else ():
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
            spot(0.0), spot(self.box[a])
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
            slants = [(s, e, spot(s[e][a])) for s in self.part["slants"] if s["axis"] != a and not s["chamfer"] and not set(s["faces"]) & self.ribbed for e in "pq"]
            middles = {spot(c[a]): "центр" for c in (self.place(v, *c) for v, c in self.centres) if c[a] is not None}
            middles.update({spot(r["c"][a]): "центр R" + plan.number(r["r"]) for n, r in enumerate(self.part["rounds"])
                            if r["axis"] != a and r["kind"] != "fillet" and n not in of_fans["arcs"]})
            middles.update({spot(c[a]): "паз" for n, o in enumerate(self.part["slots"]) if o["axis"] != a and n not in of_fans["slots"] for c in o["c"]})
            tree = list(range(len(spots) + 4 * len(self.ties[a]) + 8 * len(self.part["rounds"])))

            def root(n):
                while tree[n] != n:
                    n = tree[n]
                return n

            def arcs(starred):
                for n, r in enumerate(self.part["rounds"]):
                    if r["axis"] != a and r["kind"] != "fillet" and set(r["faces"]) & self.sized and (n in self.starred) == starred:
                        tops = [t for t in (r["c"][a] - r["r"], r["c"][a] + r["r"]) if min(abs(t), abs(t - self.box[a])) < ON or any(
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
            home = root(spot(0.0))
            for i, n in flats.items():
                if root(n) != home:
                    self.sized.discard(i)
                else:
                    self.sized.add(i)
            for n, c in axes.items():
                if root(c) != home:
                    self.wrong(plan.hole_words(self.part["holes"][n], self.common())[0], "нет размера до оси по %s" % "XYZ"[a])
            for n, what in middles.items():
                if root(n) != home:
                    self.wrong(what, "нет размера до него по %s" % "XYZ"[a])
            for s, _e, n in slants:
                if root(n) == home:
                    self.sized |= set(s["faces"])
                else:
                    self.wrong("скос", "нет размера до его конца по %s" % "XYZ"[a])
        for n in sorted(self.starred - follows):
            self.wrong("R%s*" % plan.number(self.part["rounds"][n]["r"]), "радиус дан для справок, но ни из чего не следует")
        for n, h in enumerate(self.part["holes"]):
            times = self.said_of.get(n, 0)
            if times == 1 or times == 0 and h["twin"] is not None and self.said_of.get(h["twin"], 0) == 1:
                continue
            self.wrong(plan.hole_words(h, self.common())[0], "отверстие без записи" if not times else "отверстие записано дважды")

    def pockets(self):
        sections = [(milled.VIEWS[v][2][0], self.part["views"][v]["at"]) for v in self.said["names"] if v.startswith("cut")]
        noted = {i for rows in self.deep for i, _to in rows}
        for (a, at, mouth, _way, _area), own in milled.floors(self.part).items():
            rows = [self.part["planes"][n] for n in own]
            if not any(noted & set(p["faces"]) or any(t != a and milled.goes_through(p, t, c) for t, c in sections) for p in rows):
                self.wrong("карман", "не показано, что он глубиной " + plan.number(abs(mouth - at)))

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


def check(part, said, shown, page):
    return _Check(part, said, shown, page).run()
