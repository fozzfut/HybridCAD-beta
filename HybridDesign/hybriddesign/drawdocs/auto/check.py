# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The finished sheet of a round part against its solid."""
import math
import re

from . import gauge, turned
from .gauge import NUM, ON

AXES = (0.0, 90.0, 180.0, 270.0)


class _Faces:
    def __init__(self, part):
        self.frame, self.origin = part["frame"], part["origin"]
        self.rows = [self._row(f) for f in part["faces"]]

    def local(self, p):
        q = [a - b for a, b in zip(p, self.origin)]
        return tuple(sum(a * b for a, b in zip(q, v)) for v in self.frame)

    def _row(self, f):
        if f["surf"] == "Plane":
            n, ny, nz = (sum(a * b for a, b in zip(f["n"], v)) for v in self.frame)
            if abs(abs(n) - 1) > 1e-6:
                if abs(n) > 1e-6:
                    return {"kind": "other"}
                _x, y, z = self.local(f["o"])
                return {"kind": "wall", "way": (nz, ny), "far": ny * y + nz * z, "rings": [(self.local(c), r) for c, _a, r in f["circles"]]}
            about = {}
            for c, _a, r in f["circles"]:
                _x, y, z = self.local(c)
                about.setdefault((round(y, 3) + 0.0, round(z, 3) + 0.0), []).append(r)
            x = self.local(f["o"])[0]
            return {"kind": "plane", "x": [x, x], "about": about, "way": 1 if n > 0 else -1}
        if f["surf"] not in ("Cylinder", "Cone", "Toroid", "Sphere"):
            return {"kind": "other"}
        x, y, z = self.local(f["c"])
        way = sum(a * b for a, b in zip(f["axis"], self.frame[0]))
        if abs(way) < 1e-6 and f["surf"] in ("Cylinder", "Cone"):
            return self._across(f, x, y, z)
        if abs(abs(way) - 1) > 1e-6:
            if f["surf"] != "Sphere":
                return {"kind": "other"}
            way = 1.0
        v0, v1 = f["vrange"]
        if f["surf"] == "Cylinder":
            ends = [(x + way * v, f["r"]) for v in (v0, v1)]
        elif f["surf"] == "Cone":
            a = math.radians(f["semi"])
            ends = [(x + way * v * math.cos(a), f["r"] + v * math.sin(a)) for v in (v0, v1)]
        else:
            ring = f.get("R", 0.0)
            ends = [(x + way * f["r"] * math.sin(v), ring + f["r"] * math.cos(v)) for v in (v0, v1)]
        out = {"kind": {"Cylinder": "cyl", "Cone": "cone"}.get(f["surf"], "arc"), "line": (y, z), "ends": sorted(ends),
               "x": sorted(e[0] for e in ends), "r": f["r"], "inner": f["inner"], "sweep": math.degrees(f["urange"][1] - f["urange"][0])}
        if out["kind"] == "arc":
            out["centre"] = (x, f.get("R", 0.0))
        return out

    def _across(self, f, x, y, z):
        dy, dz = (sum(a * b for a, b in zip(f["axis"], v)) for v in self.frame[1:])
        start, off = y * dy + z * dz, abs(y * dz - z * dy)
        if f["surf"] == "Cylinder":
            ends = [(start + v, f["r"]) for v in f["vrange"]]
        else:
            a = math.radians(f["semi"])
            ends = [(start + v * math.cos(a), f["r"] + v * math.sin(a)) for v in f["vrange"]]
        r = max(e[1] for e in ends)
        return {"kind": "round", "surf": "cyl" if f["surf"] == "Cylinder" else "cone", "x": [x - r, x + r], "at": x, "r": f["r"],
                "way": (dy, dz), "off": off, "ends": ends, "inner": f["inner"], "sweep": math.degrees(f["urange"][1] - f["urange"][0])}

    def around(self, x, inner=False):
        out = []
        for i, row in enumerate(self.rows):
            if row["kind"] in ("cyl", "cone") and self.central(i) and (row["inner"] or not inner):
                (x0, r0), (x1, r1) = row["ends"]
                if x0 - ON < x < x1 + ON and x1 > x0:
                    out.append(r0 + (r1 - r0) * (x - x0) / (x1 - x0))
        return out

    def across(self, x, angle, at):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        walls, flats = [], []
        for i, row in enumerate(self.rows):
            if row["kind"] == "wall":
                to = -(row["way"][0] * c + row["way"][1] * s)
                rings = [r for (u, y, z), r in row["rings"] if math.dist((u, y * c - z * s), (x, 0.0)) < ON]
                if abs(abs(to) - 1) < 1e-6 and rings:
                    flats.append({"t": row["far"] * to, "to": round(to), "rings": rings, "n": i})
            elif row["kind"] == "round" and row["inner"] and abs(row["at"] - x) < ON and row["off"] < ON:
                along = row["way"][0] * s + row["way"][1] * c
                if abs(abs(along) - 1) < 1e-6:
                    a, b = sorted((-e[0] * along, e[1]) for e in row["ends"])
                    walls.append({"kind": row["surf"], "a": a, "b": b, "sweep": row["sweep"], "n": i})

        def level(t, r, _way):
            return next((math.copysign(v, t) for v in self.around(x) if math.sqrt(max(0.0, v * v - r * r)) - 0.02 < abs(t) < v + 0.02), t)
        return gauge.Bore(walls, flats, sorted(-e for e in at), [0.0] if self.around(x, True) else (), level)

    def reach(self, i):
        row = self.rows[i]
        out = list(row["ends"])
        if row["kind"] == "cone":
            (x0, r0), (x1, r1) = row["ends"]
            for n, small in enumerate(self.rows):
                if n == i or small["kind"] not in ("cone", "arc") or not self.central(n):
                    continue
                for e, far in (small["ends"], small["ends"][::-1]):
                    if any(math.dist(e, own) < ON for own in row["ends"]) and any(
                            self.central(m, "plane") and abs(self.rows[m]["x"][0] - far[0]) < ON for m in range(len(self.rows))):
                        out.append((far[0], r0 + (r1 - r0) * (far[0] - x0) / (x1 - x0)))
        return out

    def central(self, i, kind=None):
        row = self.rows[i]
        if kind and row["kind"] != kind:
            return False
        if row["kind"] == "plane":
            return (0.0, 0.0) in row["about"]
        return "line" in row and math.hypot(*row["line"]) < 1e-3

    def hole(self, y, z, way, at):
        walls, flats = [], []
        for i, row in enumerate(self.rows):
            if row["kind"] == "plane":
                rings = [r for (u, v), own in row["about"].items() if math.hypot(u - y, v - z) < ON for r in own]
                if rings:
                    flats.append({"t": way * row["x"][0], "to": way * row["way"], "rings": rings, "n": i})
            elif row.get("inner") and "line" in row and math.hypot(row["line"][0] - y, row["line"][1] - z) < ON:
                a, b = sorted((way * e[0], e[1]) for e in row["ends"])
                walls.append({"kind": row["kind"], "a": a, "b": b, "sweep": row["sweep"], "n": i})
        return gauge.Bore(walls, flats, sorted(way * e for e in at))


class _Check:
    def __init__(self, part, said, shown, page):
        self.part, self.said, self.shown, self.page = part, said, shown, page
        self.faces, self.tally, self.common = _Faces(part), gauge.Tally(said["warnings"]), gauge.common(said["tt"])
        self.findings, self.sized, self.checked = [], set(), 0
        self.fits = gauge.Fits()
        self.stops, self.rings = [], []

    def wrong(self, words, why):
        self.findings.append("«%s»: %s" % (words, why))

    def run(self):
        page = gauge.Page(self.page)
        for item, mark, origin, k in self.shown:
            self.checked += 1
            for words in page.wrong(item, mark):
                self.wrong(words, "на листе напечатано не то")
            at = lambda p: ((p[0] - origin[0]) / k, (p[1] - origin[1]) / k)
            getattr(self, item["kind"])(item, mark, at)
        self.requirements()
        for item in self.said["items"]:
            if not any(item is s[0] for s in self.shown):
                self.wrong(item["words"], "нет на листе")
        for words, true in self.tally.silent.items():
            self.wrong(words, "на модели %s, и о том, что размер округлён, не сказано" % true)
        for i, row in enumerate(self.faces.rows):
            if i not in self.sized and row["kind"] == "plane" and any(
                    self.faces.rows[j]["kind"] == "plane" and abs(self.faces.rows[j]["x"][0] - row["x"][0]) < 1e-3 for j in self.sized):
                self.sized.add(i)
        left = [self.part["faces"][i]["name"] for i in range(len(self.faces.rows)) if i not in self.sized]
        absent = ["«%s»: нет размера до конца резьбы" % s["thread"]["size"].replace(".", ",") for t, s in self.threads() if not any(abs(t - x) < ON for x in self.stops)]
        return {"checked": self.checked, "findings": self.findings, "absent": absent, "left": left, "hints": self.fits.hints,
                "inner": self.fits.inner}

    def number(self, item, rx, true):
        m = re.search(rx, item["words"])
        if not m or not self.tally.size(m.group(1), true):
            self.wrong(item["words"], "на модели %s" % gauge.shown(true))
            return False
        return True

    def dia(self, item, mark, at):
        (x, a), (_x, b) = (at(p) for p in mark["ends"])
        size, hit = abs(a - b), []
        for i in item["faces"]:
            ends = self.faces.reach(i) if "ends" in self.faces.rows[i] and self.faces.central(i) else []
            if any(abs(2 * e[1] - size) < ON for e in ends):
                hit.append((i, next(e[1] for e in ends if abs(2 * e[1] - size) < ON), [e[0] for e in ends if abs(2 * e[1] - size) < ON]))
        if len(hit) < len(item["faces"]) or abs(a + b) > ON or not any(min(xs) - ON < x < max(xs) + ON for _i, _r, xs in hit):
            self.wrong(item["words"], "размер стоит не на этой поверхности")
            return
        thread = next((s["thread"] for s in self.part["profile"] if s.get("thread") and set(s["faces"]) & set(item["faces"])
                       and not s["thread"].get("inferred")), None)
        if thread:
            read, rest = gauge.thread(item["words"], thread["size"]) or (None, "")
            wrong = ["резьба " + thread["size"]] if read is None or rest or read["length"] else gauge.named(read, thread)
            if wrong:
                self.wrong(item["words"], "на модели " + ", ".join(wrong))
                return
        elif not self.number(item, r"^Ø(%s)$" % NUM, 2 * hit[0][1]):
            return
        self.fits.at(item, mark, bool(self.faces.rows[hit[0][0]].get("inner")), "Ø")
        self.sized |= {i for i, _r, _xs in hit if self.faces.rows[i]["kind"] == "cyl"}
        self.rings += [(min(xs), max(xs), r) for _i, r, xs in hit]

    def _stop(self, x, r):
        found = [i for i, row in enumerate(self.faces.rows) if row["kind"] == "plane" and abs(row["x"][0] - x) < ON
                 and (0.0, 0.0) in row["about"] and r < max(row["about"][0.0, 0.0]) + ON]
        if found:
            return self.faces.rows[found[0]]["x"][0], found
        for i, row in enumerate(self.faces.rows):
            if "ends" in row and self.faces.central(i):
                for e in row["ends"]:
                    if abs(e[0] - x) < ON and abs(e[1] - r) < ON:
                        return e[0], [i]
        for row in self.faces.rows:
            if row["kind"] == "round" and row["off"] < ON and abs(row["at"] - x) < ON and any(
                    abs(row["at"] - v) < ON for g in self.part["radials"] for v in g["xs"]):
                return row["at"], []
        for t, _s in self.threads():
            if abs(t - x) < ON:
                return t, []
        for f in self.part["cuts"]:
            for i in f["faces"]:
                row = self.faces.rows[i]
                for e in row["x"] if row["kind"] in ("round", "plane") else ():
                    if abs(e - x) < ON and min(abs(e - v) for v in f["x"]) < ON:
                        return e, [i]
        return None, []

    def threads(self):
        return [(t, s) for s in self.part["profile"] for t, _n in turned.borders(s.get("thread"), s["p"][0], s["q"][0])]

    def len(self, item, mark, at):
        ends = [at(p) for p in mark["ends"]]
        (a, own), (b, more) = (self._stop(p[0], abs(p[1])) for p in ends)
        if a is None or b is None:
            self.wrong(item["words"], "размер стоит не на торце и не на кромке")
            return
        if self.number(item, r"^(%s)$" % NUM, abs(a - b)):
            self.sized |= {i for i in own + more if self.faces.rows[i]["kind"] in ("plane", "round")}
            self.stops += [a, b]

    def _bevel(self, i, leg, angle):
        (x0, r0), (x1, r1) = self.faces.rows[i]["ends"]
        return self.tally.size(leg, x1 - x0) and self.tally.turn(angle, math.degrees(math.atan2(abs(r1 - r0), x1 - x0)), True)

    def chamfer(self, item, mark, at):
        said = gauge.bevel(item["words"])
        cones = [i for i in item["faces"] if self.faces.central(i, "cone")]
        ends = {tuple(round(v, 2) for e in self.faces.rows[i]["ends"] for v in e) for i in cones}
        if not said or len(cones) < len(item["faces"]) or said[0] != len(ends):
            self.wrong(item["words"], "таких фасок на модели %d" % len(ends))
            return
        for i in cones:
            if not self._bevel(i, *said[1:]):
                (x0, r0), (x1, r1) = self.faces.rows[i]["ends"]
                self.wrong(item["words"], "на модели фаска %s на %s" % (gauge.shown(x1 - x0), gauge.shown(abs(r1 - r0))))
                return
        tips = [at(p) for p in (mark.get("ends") or [mark["tip"]])]
        if not all(any(self._on_cone(i, x, abs(y)) for i in cones) for x, y in tips):
            self.wrong(item["words"], "запись стоит не на фаске")
            return
        self.sized |= set(cones)

    def _on_cone(self, i, x, r):
        (x0, r0), (x1, r1) = self.faces.rows[i]["ends"]
        return x0 - ON < x < x1 + ON and abs(r0 + (r1 - r0) * (x - x0) / ((x1 - x0) or 1.0) - r) < ON

    def radius(self, item, mark, at):
        x, y = at(mark["tip"])
        for i in item["faces"]:
            row = self.faces.rows[i]
            if row["kind"] != "arc" or not self.faces.central(i) or \
                    abs(math.hypot(x - row["centre"][0], abs(y) - row["centre"][1]) - row["r"]) > ON:
                self.wrong(item["words"], "выноска стоит не на этом скруглении")
                return
            if not self.number(item, r"R(%s)$" % NUM, row["r"]):
                return
        self.sized |= set(item["faces"])

    def _spot(self, view, p):
        return (p[1], p[0]) if view == "left" else (p[1], -p[0])

    def _hole(self, item, bore, thread, span, way):
        size = thread["size"] if thread and not thread.get("inferred") else None
        read = gauge.hole(item["words"], size)
        if read is None:
            self.wrong(item["words"], "это не запись отверстия" + (" с резьбой " + size if size else ""))
            return False
        model = dict(thread, x=span and sorted(way * e for e in span)) if size else None
        found = bore.wrong(read, self.tally, model, self.common)
        if found:
            self.wrong(item["words"], "на модели " + ", ".join(found))
        self.sized |= set(bore.faces)
        return not found

    def holes(self, item, mark, at):
        group, way = self.part["holes"][item["group"]], 1 if item["view"] == "left" else -1
        thread, ends = group.get("thread"), (group["segs"][0]["p"][0], group["segs"][-1]["q"][0])
        for p in item["at"]:
            if not self._hole(item, self.faces.hole(*self._spot(item["view"], p), way, ends), thread, thread and thread.get("x"), way):
                return
        times = int((re.match(r"^(\d+) отв\. ", item["words"]) or [0, 1])[1])
        count = self._alike(group)
        if not count == times == len(item["at"]):
            self.wrong(item["words"], "таких отверстий на этой окружности %d" % count)
        self.fits.at(item, mark, True, "Ø")
        x, y = at(mark["tip"])
        if not any(abs(math.hypot(x - p[0], y - p[1]) - item["r"]) < ON for p in item["at"]):
            self.wrong(item["words"], "выноска стоит не на отверстии")

    def _lines(self):
        out = []
        for row in self.faces.rows:
            if row["kind"] in ("cyl", "cone") and math.hypot(*row["line"]) > 1e-3 and not any(
                    math.dist(row["line"], o) < 2e-3 for o in out):
                out.append(row["line"])
        return out

    def _alike(self, group):
        if len(group["angles"]) == 1:
            return 1
        ends = (group["segs"][0]["p"][0], group["segs"][-1]["q"][0])
        spot = lambda a: (group["r"] * math.sin(math.radians(a)), group["r"] * math.cos(math.radians(a)))
        like = lambda bore: [(kind, *(round(v, 2) for e in ab for v in e)) for kind, *ab in bore.steps]
        own, n = like(self.faces.hole(*spot(group["angles"][0]), 1, ends)), 0
        for line in self._lines():
            if abs(math.hypot(*line) - group["r"]) < ON:
                other = like(self.faces.hole(*line, 1, ends))
                n += len(other) == len(own) and all(a[0] == b[0] and all(abs(u - v) < 0.011 for u, v in zip(a[1:], b[1:])) for a, b in zip(other, own))
        return n

    def circle(self, item, mark, at):
        x, y = at(mark["tip"])
        for n in item["groups"]:
            for a in self.part["holes"][n]["angles"]:
                spot = (item["r"] * math.sin(math.radians(a)), item["r"] * math.cos(math.radians(a)))
                line = min(self._lines(), key=lambda o: math.dist(o, spot), default=(0.0, 0.0))
                if math.dist(line, spot) > 2e-3 or abs(math.hypot(x, y) - math.hypot(*line)) > ON:
                    self.wrong(item["words"], "оси отверстий лежат не на этой окружности")
                    return
                if not self.number(item, r"^Ø(%s)$" % NUM, 2 * math.hypot(*line)):
                    return

    def offset(self, item, mark, at):
        ends = [at(p) for p in mark["ends"]]
        spot = self._spot(item["view"], max(ends, key=lambda p: math.hypot(*p)))
        line = min(self._lines(), key=lambda o: math.dist(o, spot), default=(0.0, 0.0))
        if math.dist(line, spot) > ON or min(math.hypot(*p) for p in ends) > ON:
            self.wrong(item["words"], "размер стоит не от оси детали до оси отверстия")
            return
        self.number(item, r"^(%s)$" % NUM, math.hypot(*line))

    def angle(self, item, mark, at):
        if item["view"][:3] == "cut":
            axes = [math.degrees(math.atan2(w * row["way"][0], w * row["way"][1])) % 360 for row in self.faces.rows
                    if row["kind"] == "round" and row["off"] < ON for w in (1, -1)]
        else:
            axes = [math.degrees(math.atan2(*((y, z) if item["view"] == "left" else (y, -z)))) % 360 for y, z in self._lines()]
        ends = (mark["from"] % 360, mark["to"] % 360)
        near = lambda a, b: abs((a - b + 180) % 360 - 180) < 1e-3
        held = [any(near(a, e) for a in axes) or any(near(a, e) for a in AXES) for e in ends]
        if not all(held):
            self.wrong(item["words"], "угол стоит не между осью вида и осью отверстия")
            return
        if not re.match("^%s$" % gauge.TURN, item["words"]) or not self.tally.turn(item["words"], abs(mark["to"] - mark["from"])):
            self.wrong(item["words"], "на модели %s°" % gauge.shown(abs(mark["to"] - mark["from"])))

    def size(self, item, mark, at):
        i = 0 if item["level"] else 1
        a, b = sorted(at(p)[i] for p in mark["ends"])
        cut = self.part["cuts"][item["cut"]]
        held = []
        for v in (a, b):
            for n in item["faces"]:
                row = self.faces.rows[n]
                if row["kind"] == "wall" and abs(abs(row["way"][i]) - 1) < 1e-6 and abs(row["way"][i] * row["far"] - v) < ON:
                    held.append((row["way"][i] * row["far"], n))
                    break
            else:
                r = next((e[1] for j, row in enumerate(self.faces.rows) if self.faces.central(j, "cyl") and abs(row["r"] - abs(v)) < ON
                          and row["x"][0] - ON < sum(cut["x"]) / 2 < row["x"][1] + ON for e in row["ends"]), None)
                if r is None:
                    self.wrong(item["words"], "размер стоит не на стенке паза")
                    return
                held.append((math.copysign(r, v), None))
        if self.number(item, r"^(%s)$" % NUM, abs(held[0][0] - held[1][0])):
            if None not in (held[0][1], held[1][1]):
                self.fits.at(item, mark, self.faces.rows[held[0][1]]["way"][i] > 0)
            self.sized |= {n for _v, n in held if n is not None}
            for n in item["faces"]:
                row = self.faces.rows[n]
                if row["kind"] == "round" and "b" in cut and abs(2 * row["r"] - abs(held[0][0] - held[1][0])) < ON:
                    self.sized.add(n)

    def section(self, item, mark, at):
        x, view = at((mark["x"], 0.0))[0], self.part["views"][item["cut"]]
        if not all(self.part["cuts"][n]["x"][0] < x < self.part["cuts"][n]["x"][1] for n in view["features"]):
            self.wrong(item["words"], "сечение проходит мимо паза")
        for n in view["radials"]:
            if not any(row["kind"] == "round" and abs(row["at"] - x) < ON and abs(row["at"] - self.part["radials"][n]["xs"][0]) < ON
                       for row in self.faces.rows):
                self.wrong(item["words"], "сечение проходит мимо отверстия")

    def radial(self, item, mark, at):
        groups = [self.part["radials"][n] for n in item["groups"]]
        for group, x in ((g, x) for g in groups for x in g["xs"]):
            thread, ends = group.get("thread"), (group["segs"][0]["p"][0], group["segs"][-1]["q"][0])
            for a in group["angles"]:
                if not self._hole(item, self.faces.across(x, a, ends), thread, thread and thread.get("x"), -1):
                    return
                self.sized |= {i for i in group["faces"] if self.faces.rows[i]["kind"] == "wall"}
        times = sum(len(g["xs"]) * len(g["angles"]) for g in groups)
        if int((re.match(r"^(\d+) отв\. ", item["words"]) or [0, 1])[1]) != times:
            self.wrong(item["words"], "таких отверстий на модели %d" % times)
        self.fits.at(item, mark, True, "Ø")
        x, y = at(mark["tip"])
        hit = False
        for spot in item["spots"]:
            (px, py) = spot["at"]
            if "r" in spot:
                hit |= abs(math.hypot(x - px, y - py) - spot["r"]) < ON
            else:
                hit |= math.hypot(x - px, y - py) < ON or any(
                    abs(math.dist((x, y), w[:2]) + math.dist((x, y), w[2:]) - math.dist(w[:2], w[2:])) < ON for w in spot["walls"])
        if not hit:
            self.wrong(item["words"], "выноска стоит не на отверстии")

    def title(self, item, mark, at):
        pass

    def requirements(self):
        for line in self.said["tt"]:
            text = line["text"]
            m = re.match(r"^Неуказанные радиусы (%s) мм\.$" % NUM, text)
            if m:
                self.checked += 1
                for i, row in enumerate(self.faces.rows):
                    if row["kind"] == "arc" and self.tally.size(m.group(1), row["r"]):
                        self.sized.add(i)
        if self.common:
            self.checked += 1
            self.sized |= {i for i, row in enumerate(self.faces.rows) if row["kind"] == "cone" and self._bevel(i, *self.common[1:])}
        for i, row in enumerate(self.faces.rows):
            if row["kind"] == "cone" and i not in self.sized and self.faces.central(i):
                ends = self.faces.reach(i)
                held = [any(abs(e[0] - x) < ON for x in self.stops) and any(
                    a - ON < e[0] < b + ON and abs(e[1] - r) < ON for a, b, r in self.rings) for e in ends]
                tip = min(e[1] for e in ends) < turned.NEAR
                if sum(held) > 1 or tip and any(abs(e[0] - x) < ON for e in ends for x in self.stops):
                    self.sized.add(i)


def check(part, said, shown, page):
    return _Check(part, said, shown, page).run()
