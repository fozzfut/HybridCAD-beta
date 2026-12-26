# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What is printed on a sheet, read back, and a hole of the solid, measured."""
import math
import re

from .. import fits, font
from ..standards import say

NEAR = 2e-4
ON = 2e-3
FINE = 0.005
NUM = r"\d+(?:,\d+)?"
TURN = r"\d+°(?:\d\d′)?"
ROUND = 269.0

COARSE = {1: 0.25, 1.1: 0.25, 1.2: 0.25, 1.4: 0.3, 1.6: 0.35, 1.8: 0.35, 2: 0.4, 2.2: 0.45, 2.5: 0.45, 3: 0.5, 3.5: 0.6, 4: 0.7, 4.5: 0.75, 5: 0.8,
          6: 1, 7: 1, 8: 1.25, 9: 1.25, 10: 1.5, 11: 1.5, 12: 1.75, 14: 2, 16: 2, 18: 2.5, 20: 2.5, 22: 2.5, 24: 3, 27: 3, 30: 3.5, 33: 3.5, 36: 4,
          39: 4, 42: 4.5, 45: 4.5, 48: 5, 52: 5, 56: 5.5, 60: 5.5, 64: 6, 68: 6}


def value(text):
    return float(text.replace(",", "."))


def degrees(text):
    whole, minutes = re.match(r"^(\d+)°(?:(\d\d)′)?$", text).groups()
    return int(whole) + int(minutes or 0) / 60


def shown(v):
    return ("%.3f" % v).rstrip("0").rstrip(".").replace(".", ",")


def common(lines):
    said = [re.match(r"^Неуказанные фаски (.+)\.$", line["text"]) for line in lines]
    return next((bevel(m.group(1)) for m in said if m), None)


class Page:
    def __init__(self, page):
        self.texts = {}
        for m in page["marks"]:
            if m["k"] == "text":
                self.texts.setdefault((round(m["at"][0], 2), round(m["at"][1], 2)), []).append(m["s"])

    def has(self, x, y, words, size, angle):
        c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        return all(any(piece in self.texts.get((round(x + u * c - v * s + dx, 2), round(y + u * s + v * c + dy, 2)), ())
                       for dx in (0, -0.01, 0.01) for dy in (0, -0.01, 0.01)) for u, v, piece, _h in font.runs(say(words), size)[0])

    def wrong(self, item, mark):
        out = [t[2] for t in mark["texts"] if not self.has(*t)]
        return out + [item["words"] for t in mark["texts"][:1] if item["words"] not in fits.bare(t[2])]


class Fits:
    def __init__(self):
        self.inner, self.hints = {}, []

    def at(self, item, mark, hole, kind=""):
        self.inner[item["id"]] = {kind: bool(hole)}
        for text in mark["texts"][:1]:
            for number, kept in fits.given(text[2]):
                m = fits.CLASS.match(kept.rstrip("()"))
                if m and number["kind"] == kind and m.group(1).isupper() != hole:
                    of, what = ("вала", "внутренний") if hole else ("отверстия", "наружный")
                    self.hints.append("«%s»: поле допуска %s, а размер %s, для него %s" % (text[2], of, what, m.group().swapcase()))

    def join(self, other):
        self.inner.update(other.inner)
        self.hints += other.hints


class Tally:
    def __init__(self, told=()):
        self.told, self.silent = " ".join(told), {}

    def _rounded(self, text, true, unit=""):
        if not re.search(r"→ %s(?![\d°′]|,\d)" % re.escape(text), self.told):
            self.silent[text] = shown(true) + unit

    def size(self, text, true):
        off = abs(value(text) - true)
        if NEAR < off <= FINE + NEAR:
            self._rounded(text, true)
        return off <= FINE + NEAR

    def turn(self, text, true, slope=False):
        off = abs(degrees(text) - true)
        if slope and 0.02 < off <= 0.51:
            self._rounded(text, true, "°")
            return True
        return off <= (0.02 if slope else 1 / 120 + 1e-4)


def bevel(words):
    m = re.match(r"^(?:(\d+) фас\w+ )?(%s)×(%s)$" % (NUM, TURN), words)
    return m and (int(m.group(1) or 1), m.group(2), m.group(3))


def thread(words, size):
    size = size.replace(".", ",")
    name = r"^(?:×(%s))?-([^\s/×,]+)" % NUM if size[0] == "M" else r"^()(?:-([^\s/×,]+))?"
    m = re.match(name + r"(?:×(%s)(?:-(%s))?)?(?=[/,]|$)" % (NUM, NUM), words[len(size):]) if words.startswith(size) else None
    return m and (dict(zip(("pitch", "cls", "length", "depth"), m.groups())), words[len(size) + m.end():])


def named(own, model):
    out = []
    if (own["cls"] or "") != model["cls"]:
        out.append("поле допуска резьбы " + model["cls"] if model["cls"] else "у этой резьбы нет поля допуска")
    m = re.match(r"^M([\d.]+)(×Ph[\d.]+P[\d.]+)?$", model["size"])
    if m:
        d, pitch = float(m.group(1)), value(own["pitch"]) if own["pitch"] else None
        if abs(d - model["nominal"]) > NEAR:
            out.append("диаметр резьбы %s" % shown(model["nominal"]))
        if model["pitch"] and abs((pitch or COARSE.get(d, 0)) - model["pitch"]) > NEAR:
            out.append("шаг резьбы %s" % shown(model["pitch"]))
    said = _turns(model["size"], own["pitch"]) if model.get("turns") else None
    if said:
        climb, starts = model["turns"]
        if any(abs(a - b) > 0.012 * b for a, b in zip(said, (climb, climb / starts))):
            out.append("витки резьбы через %s" % shown(climb / starts) + (", заходов %d" % starts if starts > 1 else ""))
    return out


def _turns(size, pitch):
    several = re.match(r"^M[\d.]+×Ph([\d.]+)P([\d.]+)$", size)
    if several:
        return tuple(float(v) for v in several.groups())
    one = re.match(r"^(?:M([\d.]+)|Tr[\d.]+×([\d.]+))$", size)
    inch = re.match(r"^[^-]+-(\d+(?:,\d+)?) [UN]", size)
    p = float(one.group(2)) if one and one.group(2) else (value(pitch) if pitch else COARSE.get(float(one.group(1)), 0.0)) if one else \
        25.4 / value(inch.group(1)) if inch else None
    return p and (p, p)


def _step(text):
    for kind, rx in (("sink", r"^Ø(%s)×(%s)$" % (NUM, TURN)), ("bore", r"^Ø(%s)×(%s)$" % (NUM, NUM)), ("bevel", r"^(%s)×(%s)$" % (NUM, TURN))):
        m = re.match(rx, text)
        if m:
            return (kind, *m.groups(), text)
    return None


def hole(words, size=None):
    times, body, both = re.match(r"^(?:(\d+) отв\. )?(.*?)( с двух сторон)?$", words).groups()
    out = {"times": int(times or 1), "both": bool(both), "thread": None, "d": None, "depth": None}
    if size:
        found = thread(body, size)
        if not found:
            return None
        out["thread"], rest = found
    else:
        m = re.match(r"^Ø(%s)(?:×(%s))?(?=[/,]|$)" % (NUM, NUM), body)
        if not m:
            return None
        (out["d"], out["depth"]), rest = m.groups(), body[m.end():]
    near, _comma, far = rest.partition(", с обратной стороны ")
    out["near"], out["far"] = ([_step(t) for t in part.split("/")] if part else [] for part in (near[1:], far))
    if None in out["near"] + out["far"] or near and near[0] != "/":
        return None
    return out


def _alike(a, b):
    if a["kind"] != b["kind"]:
        return False
    if a["kind"] == "cyl":
        return abs(a["a"][1] - b["a"][1]) < ON
    slope = (a["b"][1] - a["a"][1]) / ((a["b"][0] - a["a"][0]) or 1e-9)
    return all(abs(a["a"][1] + slope * (t - a["a"][0]) - r) < ON for t, r in (b["a"], b["b"]))


class Bore:
    def __init__(self, walls, flats, at, breaks=(), level=None):
        self.steps, self.faces, self.flats = [], [], flats
        runs = self._runs(self._whole(walls), breaks)
        lap = lambda run: min(at[1], run[-1]["b"][0]) - max(at[0], run[0]["a"][0])
        run = max(runs, key=lap, default=None)
        if run is None or lap(run) < -ON:
            return
        self.steps = [(w["kind"], w["a"], w["b"]) for w in run]
        (first, r0), (last, r1) = run[0]["a"], run[-1]["b"]
        self.blind = r1 < 0.01 or bool(self._ring(last, r1, -1))
        self.shut = r0 < 0.01 or bool(self._ring(first, r0, 1))
        self.mouth = first if level is None or self._ring(first, r0, -1) else level(first, r0, 1)
        self.back = last if level is None or self.blind or self._ring(last, r1, 1) else level(last, r1, -1)
        self.faces = [n for w in run for n in w["n"]]
        rims = [w[e] for w in run for e in "ab"]
        self.faces += [f["n"] for f in flats if (first + ON < f["t"] < last - ON or f["t"] >= last - ON and self.blind) and any(
            abs(f["t"] - t) < ON and abs(o - r) < ON for t, r in rims for o in f["rings"])]

    def _ring(self, t, r, to):
        return [f for f in self.flats if f["to"] == to and abs(f["t"] - t) < ON and any(abs(o - r) < ON for o in f["rings"])]

    @staticmethod
    def _whole(walls):
        out, left = [], sorted(walls, key=lambda w: w["a"][0])
        while left:
            own, more = [], [left[0]]
            while more:
                own += more
                left = [w for w in left if not any(w is o for o in more)]
                more = [w for w in left if any(_alike(w, o) and w["a"][0] < o["b"][0] - NEAR and w["b"][0] > o["a"][0] + NEAR for o in own)]
            out.append({"kind": own[0]["kind"], "a": min(w["a"] for w in own), "b": max((w["b"] for w in own)), "n": [w["n"] for w in own],
                        "round": sum(w["sweep"] for w in own) >= ROUND})
        rims = [w[e] for w in out if w["kind"] == "cyl" and w["round"] for e in "ab"]
        out = [w for w in out if w["round"] or w["kind"] == "cone" and any(math.dist(w[e], rim) < ON for e in "ab" for rim in rims)]
        return sorted(out, key=lambda w: (w["a"][0], w["b"][0]))

    def _runs(self, rows, breaks):
        runs = []
        for row in rows:
            last = runs[-1][-1] if runs else None
            if last:
                (t0, r0), (t1, r1) = last["b"], row["a"]
                open_air = any(self._ring(t, r, to) for t, r in (last["b"], row["a"]) for to in (1, -1)) or any(t0 < t < t1 for t in breaks)
                if t1 - t0 <= ON or not open_air and abs(r0 - r1) < ON:
                    if last["kind"] == row["kind"] == "cyl" and abs(r0 - r1) < ON:
                        last.update(b=max(last["b"], row["b"]), n=last["n"] + row["n"])
                    else:
                        runs[-1].append(row)
                    continue
            runs.append([row])
        return runs

    def _ends(self, n, way):
        kind, a, b = self.steps[n]
        a, b = (a, b)[::way]
        m = n + way
        while kind == "cyl" and 0 <= m < len(self.steps) and self.steps[m][0] == "arc" and self.steps[m][2 if way > 0 else 1][1] > 0.01:
            b = (self.steps[m][2 if way > 0 else 1][0], b[1])
            m += way
        return a, b

    def _claim(self, claims, n, way, mouth, tally, common):
        kind, (t0, r0), (t1, r1) = self.steps[n][0], *self._ends(n, way)
        deep, long = abs(t1 - mouth), abs(t1 - t0)
        if kind == "cyl":
            fits = lambda c, tally: c[0] == "bore" and tally.size(c[1], 2 * r0) and tally.size(c[2], deep)
            words = "Ø%s×%s" % (shown(2 * r0), shown(deep))
        else:
            slope = math.degrees(math.atan2(abs(r1 - r0), long))
            if r1 > r0:
                return "Ø%s шире на глубине, чем снаружи" % shown(2 * r1)
            if common and tally.size(common[1], long) and tally.turn(common[2], slope, True):
                return None
            fits = lambda c, tally: c[0] == "sink" and tally.size(c[1], 2 * r0) and tally.turn(c[2], 2 * slope, True) or \
                c[0] == "bevel" and tally.size(c[1], long) and tally.turn(c[2], slope, True)
            words = "%s×%s°" % (shown(long), shown(slope)) if long < 0.3 * r0 and r0 - r1 < 0.3 * r0 else "Ø%s×%s°" % (shown(2 * r0), shown(2 * slope))
        hit = next((c for c in claims if fits(c, Tally())), None)
        if hit is None:
            return words
        fits(hit, tally)
        claims.remove(hit)
        return None

    def wrong(self, said, tally, model=None, common=None):
        if not self.steps:
            return ["здесь нет отверстия"]
        if self.shut:
            return ["с этой стороны отверстие не выходит"]
        bores = [n for n, s in enumerate(self.steps) if s[0] == "cyl"]
        if not bores:
            return ["здесь нет цилиндрического отверстия"]
        r = min(self.steps[n][1][1] for n in bores)
        core = [n for n in bores if abs(self.steps[n][1][1] - r) < ON]
        first, last, out = core[0], core[-1], []
        depth = self._ends(last, 1)[1][0] - self.mouth
        whole = self.back - self.mouth
        if model:
            out += self._thread(said, tally, model, depth, whole)
        else:
            if not tally.size(said["d"], 2 * r):
                out.append("Ø" + shown(2 * r))
            if self.blind and not (said["depth"] and tally.size(said["depth"], depth)):
                out.append("глубина %s" % shown(depth))
            elif not self.blind and said["depth"]:
                out.append("отверстие сквозное")
        claims, far = list(said["near"]), list(said["far"])
        if said["both"] and not self.blind:
            far = list(claims)
        silent = [w for n in range(first) if self.steps[n][0] != "arc" for w in (self._claim(claims, n, 1, self.mouth, tally, common),) if w]
        tail = [n for n in range(last + 1, len(self.steps)) if self.steps[n][0] != "arc"]
        if self.blind:
            tail = [n for n in tail if self.steps[n][1][1] > r + ON or self.steps[n][2][1] > r + ON]
            silent += ["%s на дне" % shown(2 * max(self.steps[n][e][1] for e in (1, 2))) for n in tail]
        else:
            silent += ["с обратной стороны %s" % w for n in tail[::-1] for w in (self._claim(far, n, -1, self.back, tally, common),) if w]
        inside = [n for n in range(first + 1, last) if n not in core and self.steps[n][0] == "cyl"]
        silent += ["внутри расширение Ø%s" % shown(2 * self.steps[n][1][1]) for n in inside]
        out += ["%s: в записи этого нет" % w for w in silent] + ["нет «%s»" % c[3] for c in claims]
        return out + ["с обратной стороны нет «%s»" % c[3] for c in far]

    def _thread(self, said, tally, model, depth, whole):
        own, reach = said["thread"], depth
        out = named(own, model)
        if model.get("x"):
            a, b = model["x"]
            if a > self.mouth + ON and b > self.mouth + depth - ON and not self.blind and a > self.mouth + 0.5 * whole:
                out.append("резьба нарезана с обратной стороны")
            reach = min(depth, b - self.mouth)
        if reach < depth - ON:
            if not (own["length"] and own["depth"] and tally.size(own["length"], reach)):
                out.append("длина резьбы %s" % shown(reach))
            if not (own["depth"] and (tally.size(own["depth"], depth) or not self.blind and tally.size(own["depth"], whole))):
                out.append("глубина %s" % shown(depth))
        elif self.blind:
            if own["depth"] or not (own["length"] and tally.size(own["length"], depth)):
                out.append("резьба на всю глубину %s" % shown(depth))
        elif own["length"]:
            out.append("резьба сквозная")
        return out
