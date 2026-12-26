# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The finished sheet of a round part against its solid."""
import math
import re

from ..standards import say
from . import plan, turned

NEAR = 2e-4
ON = 2e-3
NUM = r"\d+(?:,\d+)?"


def _value(text):
    return float(text.replace(",", "."))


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
                return {"kind": "wall", "way": (nz, ny), "far": ny * y + nz * z}
            about = {}
            for c, _a, r in f["circles"]:
                _x, y, z = self.local(c)
                about.setdefault((round(y, 3) + 0.0, round(z, 3) + 0.0), []).append(r)
            x = self.local(f["o"])[0]
            return {"kind": "plane", "x": [x, x], "about": about}
        if f["surf"] not in ("Cylinder", "Cone", "Toroid", "Sphere"):
            return {"kind": "other"}
        x, y, z = self.local(f["c"])
        way = 1.0
        if f["surf"] != "Sphere":
            way = sum(a * b for a, b in zip(f["axis"], self.frame[0]))
            if abs(way) < 1e-6 and f["surf"] in ("Cylinder", "Cone"):
                return self._across(f, x, y, z)
            if abs(abs(way) - 1) > 1e-6:
                return {"kind": "other"}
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
               "x": sorted(e[0] for e in ends), "r": f["r"]}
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
                "way": (dy, dz), "off": off, "ends": ends}

    def around(self, x):
        out = []
        for i, row in enumerate(self.rows):
            if row["kind"] in ("cyl", "cone") and self.central(i):
                (x0, r0), (x1, r1) = row["ends"]
                if x0 - ON < x < x1 + ON and x1 > x0:
                    out.append(r0 + (r1 - r0) * (x - x0) / (x1 - x0))
        return out

    def crossing(self, x, angle):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        segs, own = [], []
        for i, row in enumerate(self.rows):
            if row["kind"] == "wall" and abs(abs(row["way"][0] * c + row["way"][1] * s) - 1) < 1e-6:
                own.append((i, None))
            if row["kind"] != "round" or abs(row["at"] - x) > 2e-3 or row["off"] > 2e-3:
                continue
            along = row["way"][0] * s + row["way"][1] * c
            if abs(abs(along) - 1) > 1e-6:
                continue
            p, q = sorted((e[0] * along, e[1]) for e in row["ends"])
            own.append((i, (p[0], q[0])))
            segs.append({"kind": row["surf"], "p": list(p), "q": list(q)})
        return segs, own

    def bottom(self, angle, *ends):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        for row in self.rows:
            if row["kind"] == "wall":
                along = row["way"][0] * c + row["way"][1] * s
                if abs(abs(along) - 1) < 1e-6 and any(abs(row["far"] * along - e) < ON for e in ends):
                    return True
        return False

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

    def hole(self, y, z):
        segs, own = [], []
        for i, row in enumerate(self.rows):
            if row["kind"] == "plane":
                if any(math.hypot(a - y, b - z) < 2e-3 for a, b in row["about"]) and len(row["about"]) == 1:
                    own.append(i)
            elif "line" in row and math.hypot(row["line"][0] - y, row["line"][1] - z) < 2e-3:
                own.append(i)
                if row["kind"] != "arc":
                    segs.append({"kind": row["kind"], "p": list(row["ends"][0]), "q": list(row["ends"][1])})
        joined = []
        for s in sorted(segs, key=lambda s: (round(s["p"][0], 3), round(s["q"][0], 3))):
            if joined and joined[-1]["kind"] == s["kind"] and abs(joined[-1]["p"][0] - s["p"][0]) < 1e-3 \
                    and abs(joined[-1]["q"][0] - s["q"][0]) < 1e-3:
                continue
            joined.append(s)
        return joined, own


class _Check:
    def __init__(self, part, said, shown, page):
        self.part, self.said, self.shown, self.page = part, said, shown, page
        self.faces = _Faces(part)
        self.findings, self.sized, self.checked = [], set(), 0
        self.stops, self.rings = [], []

    def wrong(self, words, why):
        self.findings.append("«%s»: %s" % (words, why))

    def run(self):
        texts = {(round(m["at"][0], 2), round(m["at"][1], 2)): m["s"] for m in self.page["marks"] if m["k"] == "text"}
        for item, mark, origin, k in self.shown:
            self.checked += 1
            for x, y, words, _size, _angle in mark["texts"]:
                if not any(texts.get((round(x + dx, 2), round(y + dy, 2))) == say(words) for dx in (0, -0.01, 0.01)
                           for dy in (0, -0.01, 0.01)):
                    self.wrong(words, "на листе напечатано не то")
            at = lambda p: ((p[0] - origin[0]) / k, (p[1] - origin[1]) / k)
            getattr(self, item["kind"])(item, mark, at)
        self.requirements()
        for kind, item in [(i["kind"], i) for i in self.said["items"]]:
            if not any(item is s[0] for s in self.shown):
                self.wrong(item["words"], "нет на листе")
        for i, row in enumerate(self.faces.rows):
            if i not in self.sized and row["kind"] == "plane" and any(
                    self.faces.rows[j]["kind"] == "plane" and abs(self.faces.rows[j]["x"][0] - row["x"][0]) < 1e-3 for j in self.sized):
                self.sized.add(i)
        left = [self.part["faces"][i]["name"] for i in range(len(self.faces.rows)) if i not in self.sized]
        return {"checked": self.checked, "findings": self.findings, "left": left}

    def number(self, item, rx, true):
        m = re.search(rx, item["words"])
        if not m or m.group(1) not in {plan.number(true + d) for d in (0.0, NEAR, -NEAR)}:
            self.wrong(item["words"], "на модели %s" % plan.number(true))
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
            if item["words"] != plan.thread_words(thread):
                self.wrong(item["words"], "в модели резьба %s" % plan.thread_words(thread))
                return
        elif not self.number(item, r"^Ø(%s)$" % NUM, 2 * hit[0][1]):
            return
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
        for f in self.part["cuts"]:
            for i in f["faces"]:
                row = self.faces.rows[i]
                for e in row["x"] if row["kind"] in ("round", "plane") else ():
                    if abs(e - x) < ON and min(abs(e - v) for v in f["x"]) < ON:
                        return e, [i]
        return None, []

    def len(self, item, mark, at):
        ends = [at(p) for p in mark["ends"]]
        (a, own), (b, more) = (self._stop(p[0], abs(p[1])) for p in ends)
        if a is None or b is None:
            self.wrong(item["words"], "размер стоит не на торце и не на кромке")
            return
        if self.number(item, r"^(%s)$" % NUM, abs(a - b)):
            self.sized |= {i for i in own + more if self.faces.rows[i]["kind"] in ("plane", "round")}
            self.stops += [a, b]

    def _cone(self, i):
        p, q = self.faces.rows[i]["ends"]
        return plan.chamfer_words(plan.legs({"p": p, "q": q}))

    def chamfer(self, item, mark, at):
        m = re.match(r"^(?:(\d+) \D+ )?(%s×\S+)$" % NUM, item["words"])
        cones = [i for i in item["faces"] if self.faces.central(i, "cone")]
        ends = {tuple(round(v, 2) for e in self.faces.rows[i]["ends"] for v in e) for i in cones}
        if not m or len(cones) < len(item["faces"]) or int(m.group(1) or 1) != len(ends):
            self.wrong(item["words"], "таких фасок на модели %d" % len(ends))
            return
        for i in cones:
            if self._cone(i) != m.group(2):
                self.wrong(item["words"], "на модели %s" % self._cone(i))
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

    def holes(self, item, mark, at):
        group = self.part["holes"][item["group"]]
        for p in item["at"]:
            segs, own = self.faces.hole(*self._spot(item["view"], p))
            if not segs:
                self.wrong(item["words"], "на модели здесь нет отверстия")
                return
            known = dict(group, segs=segs)
            words, _notes = plan.hole_words(known, self.said["common"])
            if not item["words"].endswith(words) or item["words"][:-len(words)] not in ("", "%d отв. " % len(item["at"])):
                self.wrong(item["words"], "на модели %s" % words)
                return
            self.sized |= set(own)
        count = self._alike(group)
        if count != len(item["at"]):
            self.wrong(item["words"], "таких отверстий на этой окружности %d" % count)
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
        like = lambda segs: [(s["kind"],) + tuple(round(v, 2) for v in s["p"] + s["q"]) for s in segs]
        own = like(group["segs"])
        n = 0
        for line in self._lines():
            segs, _own = self.faces.hole(*line)
            n += abs(math.hypot(*line) - group["r"]) < 2e-3 and len(segs) == len(own) and all(
                a[0] == b[0] and all(abs(u - v) < 0.011 for u, v in zip(a[1:], b[1:])) for a, b in zip(like(segs), own))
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
        held = [any(near(a, e) for a in axes) or any(near(a, e) for a in plan.AXES) for e in ends]
        if not all(held):
            self.wrong(item["words"], "угол стоит не между осью вида и осью отверстия")
            return
        if item["words"] != plan.degrees(abs(mark["to"] - mark["from"])):
            self.wrong(item["words"], "на модели %s" % plan.degrees(abs(mark["to"] - mark["from"])))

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
            for a in group["angles"]:
                segs, own = self.faces.crossing(x, a)
                lo, hi = group["segs"][0]["p"][0], group["segs"][-1]["q"][0]
                joined = []
                for s in sorted((s for s in segs if s["q"][0] > lo - ON and s["p"][0] < hi + ON), key=lambda s: (
                        round(s["p"][0], 1), round(s["q"][0], 1))):
                    if joined and joined[-1]["kind"] == s["kind"] and abs(joined[-1]["p"][1] - s["p"][1]) < 1e-3 and (
                            s["p"][0] < joined[-1]["q"][0] or not self.faces.bottom(a, joined[-1]["q"][0], s["p"][0])):
                        joined[-1]["q"] = max(joined[-1]["q"], s["q"])
                        joined[-1]["p"] = min(joined[-1]["p"], s["p"])
                    else:
                        joined.append(dict(s))
                if not joined:
                    self.wrong(item["words"], "на модели здесь нет отверстия")
                    return
                for s, e, is_open in ((joined[0], "p", group["open"][0]), (joined[-1], "q", group["open"][1])):
                    if is_open:
                        far, r = s[e]
                        level = next((v for v in self.faces.around(x) if math.sqrt(max(0.0, v * v - r * r)) - 0.02 < abs(far) < v + 0.02), far)
                        s[e] = [math.copysign(level, far), r]
                words, _notes = plan.hole_words(dict(group, segs=joined), self.said["common"])
                if len(joined) != len(group["segs"]) or not item["words"].endswith(words) or item["words"][:-len(words)] not in (
                        "", "%d отв. " % item["times"]):
                    self.wrong(item["words"], "на модели %s" % words)
                    return
                self.sized |= {i for i, span in own if span and span[1] > lo - ON and span[0] < hi + ON}
                self.sized |= {i for i in group["faces"] if self.faces.rows[i]["kind"] == "wall"}
        times = sum(len(g["xs"]) * len(g["angles"]) for g in groups)
        if item["times"] != times:
            self.wrong(item["words"], "таких отверстий на модели %d" % times)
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
                    if row["kind"] == "arc" and plan.number(row["r"]) == m.group(1):
                        self.sized.add(i)
            m = re.match(r"^Неуказанные фаски (\S+)\.$", text)
            if m:
                self.checked += 1
                self.sized |= {i for i, row in enumerate(self.faces.rows) if row["kind"] == "cone" and self._cone(i) == m.group(1)}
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
