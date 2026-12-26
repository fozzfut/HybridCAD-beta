# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What has to be said about a milled part (milled.py) on a choice of its views, every size once."""
import math

from . import milled, patterns, turned
from .plan import LETTERS, _hole_chamfers, _often, _times, chamfer_words, degrees, exact, figure, hole_words, number, rounded, rounding, thread_words

NEAR = milled.NEAR
EVEN = turned.EVEN
MANY = 8


def _rough(d):
    return 0.2 * max(0, len((figure(d) + ",").split(",")[1]) - 1) + (0 if exact(d) else 0.3)


def _same(p, q):
    return all(abs(a - b) < NEAR for a, b in zip(p, q))


def _apart(a, b):
    return abs((a - b + 180) % 360 - 180)


_IMAGES = (lambda a: a, lambda a: 180.0 - a, lambda a: -a, lambda a: a + 180.0)


def _alike(angles, others):
    return len(angles) == len(others) and any(all(any(_apart(image(a), b) < EVEN for b in others) for a in angles) for image in _IMAGES)


class _Plan:
    def __init__(self, part, names):
        self.part, self.names, self.size = part, names, part["size"]
        self.lines = {v: milled.Lines(part["views"][v]["lines"], part["views"][v].get("at")) for v in names}
        self.items, self.tt, self.faults, self.notes = [], [], [], []
        self.chain, self.derived, self.depths = 0, set(), []
        self.times, self.common = 1, ()
        self.cells = [_Cell(self, n) for n in range(len(part["groups"]))]

    def seen(self, view, axis, at, mark):
        return milled.seen(self.part, view, self.lines[view], axis, at, mark)

    def spot(self, view, c):
        return milled.uv(view, c, self.size)

    def entry(self, h):
        return max(h["segs"][0 if h["ways"][0] < 0 else -1][e][1] for e in "pq")

    def holes(self):
        holes, views = self.part["holes"], {}
        for n, h in enumerate(holes):
            a = next(k for k in range(3) if k != h["axis"])
            views[n] = next((v for v in self.names if self.seen(v, a, h["c"][a], ("hole", n))), None)
        rows, self.twins = {}, set()
        for n, h in enumerate(holes):
            m = h.get("twin")
            words, more = hole_words(h, self.common)
            self.notes += more
            if m is not None and (views[n] is None or views[m] is not None and self.names.index(views[m]) < self.names.index(views[n])):
                if views[m] is not None:
                    self.twins.add(n)
                    continue
            if views[n] is None:
                self.faults.append("отверстие %s не видно ни на одном виде" % words)
                continue
            rows.setdefault((views[n], words, m is not None), []).append(n)
        self.groups = [{"view": v, "holes": own, "words": words, "both": both} for (v, words, both), own in rows.items()]
        for g in self.groups:
            g["at"] = [self.spot(g["view"], holes[n]["c"]) for n in g["holes"]]
            h = holes[g["holes"][0]]
            g["edge"], g["r"] = self.entry(h), min(s["p"][1] for s in h["segs"] if s["kind"] == "cyl")
            th = h.get("thread")
            g["thread"] = th["nominal"] / 2 if th and not th.get("inferred") else None

    def usual(self):
        unseen = next((legs for o in (self, *self.cells) for view, *legs, _side in o.chamfers if view is None), None)
        holes = [(h, o.times) for o in (self, *self.cells) for h in o.part["holes"]]
        return tuple(unseen) if unseen else _often([(k, n) for h, n in holes for _s, k in _hole_chamfers(h)], 4)

    def turned(self, view, f, deg):
        i, j = patterns.plane(f["axis"])
        p = list(f["c"])
        p[i] += math.cos(math.radians(deg))
        p[j] += math.sin(math.radians(deg))
        (x, y), (u, v) = self.spot(view, f["c"]), self.spot(view, p)
        return math.degrees(math.atan2(v - y, u - x)) % 360

    def fans(self):
        self.turns = []
        for n, f in enumerate(self.part["fans"]):
            view = next((v for v in self.names if milled.VIEWS[v][2][0] == f["axis"] and milled.fan_seen(self.part, f, v, self.lines[v])), None)
            if view is None:
                self.faults.append("ребра и пазы вокруг одного центра не видны ни на одном виде")
                continue
            rays = [[self.turned(view, f, r[0]), *r[1:]] for r in f["rays"]]
            if (rays[1][0] - rays[0][0]) % 360 > 180:
                rays = [[*r[:3], [-side for side in r[3]]] for r in rays[::-1]]
            for k, r in enumerate(rays):
                r[0] = rays[0][0] + k * f["step"]
            row = {"n": n, "fan": f, "view": view, "c": self.spot(view, f["c"]), "rays": rays, "twin": None, "first": True,
                   "radii": sorted({round(self.part["rounds"][m]["r"], 4) for m in f["arcs"]})}
            for o in self.turns:
                if o["first"] and o["twin"] is None and not _same(o["c"], row["c"]) and self.same_fan(o, row):
                    o["twin"], row["first"] = row, False
                    break
            self.turns.append(row)

    @staticmethod
    def same_fan(t, o):
        f, g = t["fan"], o["fan"]
        spans = lambda t: sorted((round(r[1], 1), round(r[2], 1)) for r in t["rays"])
        return t["view"] == o["view"] and f["kind"] == g["kind"] and f["even"] == g["even"] and t["radii"] == o["radii"] and \
            abs(f["half"] - g["half"]) < NEAR and abs(f["step"] - g["step"]) < EVEN and spans(t) == spans(o) and \
            _alike([r[0] for r in t["rays"]], [r[0] for r in o["rays"]])

    def bows(self):
        self.bowed = []
        for n, b in enumerate(self.part["bows"]):
            a = patterns.plane(b["axis"])[0]
            view = next((v for v in self.names if self.seen(v, a, b["c"][a], ("bow", n))), None)
            if view is None:
                self.faults.append("дуговой паз шириной %s не виден ни на одном виде" % number(2 * b["r"]))
                continue
            c, sweep, (lo, hi) = self.spot(view, b["c"]), b["a"][1] - b["a"][0], (self.turned(view, b, t) for t in b["a"])
            start = lo if _apart(lo + sweep, hi) < EVEN else hi
            own = next((o for o in self.bowed if o["view"] == view and _same(o["c"], c) and abs(o["R"] - b["R"]) < NEAR and abs(o["r"] - b["r"]) < NEAR), None)
            if own is None:
                own = {"view": view, "c": c, "R": b["R"], "r": b["r"], "spans": [], "faces": [], "far": "ends" in b}
                self.bowed.append(own)
            own["spans"].append([start, start + sweep])
            own["faces"] += b["faces"]
        for o in self.bowed:
            o["spans"].sort()

    def slots_along_arcs(self):
        lines = {}
        for o in self.bowed:
            key = next((k for k in lines if k[0] == o["view"] and _same(k[1], o["c"]) and abs(k[2] - o["R"]) < NEAR), (o["view"], tuple(o["c"]), o["R"]))
            lines.setdefault(key, []).append(o)
        for (view, c, R), own in lines.items():
            spans, rays = sorted((s for o in own for s in o["spans"]), key=lambda s: s[0]), []
            gaps = [(q[0] - p[1]) % 360 for p, q in zip(spans, spans[1:] + spans[:1])]
            whole, far = len(spans) > 1 and (max(gaps) < 90 or max(gaps) - min(gaps) < EVEN), own[0]["far"]
            for o in own:
                rays += self.slots_of_one(o)
            ends, name = [a for s in spans for a in s], min(n for o in own for n in o["faces"])
            self.items.append({"id": "circle:bow:%d" % name, "kind": "circle", "view": view, "c": c, "r": R, "angles": ends if whole else spans[0],
                               "part": not whole, "also": [] if whole else [{"c": c, "angles": s} for s in spans[1:]], "size": R * (1 + whole), "faces": [],
                               "bows": ends, "rays": rays, "far": far, "words": ("Ø" + number(2 * R)) if whole else "R" + number(R)})

    def slots_of_one(self, o):
        view, c, r, spans, n, name = o["view"], o["c"], o["r"], o["spans"], len(o["spans"]), "bow:%d" % min(o["faces"])
        angle = {"kind": "angle", "view": view, "c": c, "r": o["R"] + r, "r0": o["R"] - r, "steps": 1, "faces": []}
        self.items.append({"id": name, "kind": "bow", "view": view, "words": number(2 * r), "size": 2 * r, "c": c, "R": o["R"], "r": r, "spans": spans,
                           "times": n, "under": "%d %s" % (n, _times(n, "паз", "паза", "пазов")) if n > 1 else None, "faces": o["faces"],
                           "far": o["far"]})
        if o["far"]:
            return [(a, r) for s in spans for a in s]
        equal = max(b - a for a, b in spans) - min(b - a for a, b in spans) < EVEN
        for m, (a, b) in enumerate(spans[:1] if equal else spans):
            self.items.append(dict(angle, id="sweep:%s:%d" % (name, m), spots=[tuple(s) for s in spans] if equal else [(a, b)], words=degrees(b - a)))
        ways = [lambda s: (s[0] + s[1]) / 2 % 360, lambda s: s[0] % 360, lambda s: s[1] % 360]
        aside = lambda t: abs(patterns.askew(t))
        steps = [(q[0] - p[0]) % 360 for p, q in zip(spans, spans[1:] + spans[:1])] if n > 1 else []
        even = n > 1 and max(steps) - min(steps) < EVEN
        if equal and (even or n > 2 and max(steps[:-1]) - min(steps[:-1]) < EVEN):
            way = min(ways, key=lambda w: min(patterns.rough(w(s)) for s in spans))
            own = [way(s) for s in spans]
            if not all(self.known(view, c, a) for a in own):
                self.stepped(name, view, [(c, own)], steps[0], even, angle["r"], angle["r0"], any(aside(a) < EVEN for a in own))
        else:
            own = [min((w(s) for w in ways), key=lambda a: (not self.known(view, c, a), patterns.rough(a))) for s in spans]
            for a in own:
                if aside(a) > EVEN and not self.known(view, c, a):
                    self.items.append(dict(angle, id="angle:%s:%s" % (name, figure(a)), spots=[tuple(sorted((a - patterns.askew(a), a)))], words=degrees(aside(a))))
        return [(a, r) for a in dict.fromkeys(round(a % 360, 4) for a in [t for s in spans for t in s] + own)]

    def known(self, view, c, deg):
        return any(t["view"] == view and _same(t["c"], c) and any(_apart(r[0], deg) < EVEN for r in t["rays"]) for t in self.turns) or any(
            _same(row["c"], c) and any(_apart(a, deg) < EVEN for a in row["angles"]) for o in self.cells for row in o.stands if row["view"] == view)

    def said_once(self):
        for t in self.turns:
            f, both = t["fan"], [o for o in (t, t["twin"]) if o]
            if not t["first"]:
                continue
            outer, inner = max(r[2] for r in t["rays"]), min(r[1] for r in t["rays"])
            if t["radii"]:
                outer, inner = max(outer, t["radii"][-1]), min(inner, t["radii"][0])
            if f["kind"] == "oval":
                outer, inner = outer + f["half"], inner - f["half"]
            on_axis = lambda o: any(abs(patterns.askew(r[0])) < EVEN for r in o["rays"])
            before = next((o for o in self.turns[:self.turns.index(t)] if o["view"] == t["view"] and _same(o["c"], t["c"])), None)
            if not (before and all(any(_apart(a[0], b[0]) < EVEN for b in before["rays"]) for a in t["rays"])):
                self.stepped("fan:%d" % t["n"], t["view"], [(o["c"], [r[0] for r in o["rays"]]) for o in both], f["step"], f["even"], outer, inner, on_axis(t))
            if f["kind"] == "oval":
                self.ends_of_slots(t, both)
            else:
                self.ribs(t, both)
            for size in t["radii"]:
                own = [n for o in both for n in o["fan"]["arcs"] if abs(self.part["rounds"][n]["r"] - size) < NEAR]
                faces = [i for n in own for i in self.part["rounds"][n]["faces"]]
                self.items.append({"id": "radius:%d" % min(faces), "kind": "radius", "view": t["view"], "words": "R" + number(size),
                                   "places": [self.arc(t["view"], self.part["rounds"][n]) for n in own], "times": 1, "ring": True, "r": size,
                                   "boss": False, "faces": faces, "rounds": own})

    def stepped(self, name, view, rows, step, even, r, r0, on_axis):
        c, angles = rows[0]
        also = lambda spots: [{"c": o, "spots": spots(own)} for o, own in rows[1:]]
        if not on_axis:
            by = min(abs(patterns.askew(a)) for a in angles)
            if by > EVEN:
                near = lambda own: [a for a in own if abs(abs(patterns.askew(a)) - by) < EVEN]
                spots = lambda own: [tuple(sorted((a - patterns.askew(a), a))) for a in near(own)] + (
                    [tuple(sorted((a + patterns.askew(a), a))) for a in near(own)] if abs(by - 45) < EVEN else [])
                self.items.append({"id": "angle:%s:%s" % (name, figure(by)), "kind": "angle", "view": view, "c": c, "r": r, "r0": r0, "spots": spots(angles),
                                   "also": also(spots), "steps": 1, "words": degrees(by), "faces": []})
        if not even and any(abs(patterns.askew(a)) > EVEN for a in angles):
            spots = lambda own: [(own[0], own[-1])]
            n = len(angles) - 1
            words = "%d×%s=%s" % (n, degrees(step), degrees(n * step)) if n > 1 else degrees(step)
            self.items.append({"id": "angles:%s" % name, "kind": "angle", "view": view, "c": c, "r": r, "r0": r0, "spots": spots(angles), "also": also(spots),
                               "steps": n, "words": words, "faces": []})

    def ribs(self, t, both):
        f = t["fan"]
        names = ("ребро", "ребра", "ребер") if f["kind"] == "rib" else ("паз", "паза", "пазов")
        whole, single = [], []
        for o in both:
            for a, lo, hi, sides in o["rays"]:
                (whole if len(sides) == 2 else single).append({"c": o["c"], "a": a, "span": [lo, hi], "r": f["half"], "sides": sides})
        n, faces = len(whole), [i for o in both for i in o["fan"]["faces"]]
        for places, size, under in ((whole, 2 * f["half"], "%d %s" % (n, _times(n, *names)) if n > 1 else None),
                                    (single, f["half"], "%d %s" % (len(single), _times(len(single), "место", "места", "мест")) if len(single) > 1 else None)):
            if places:
                self.items.append({"id": "rib:%d:%s" % (min(faces), figure(size)), "kind": "rib", "view": t["view"], "words": number(size), "size": size,
                                   "under": under, "places": places, "faces": faces, "of": f["kind"]})

    def ends_of_slots(self, t, both):
        f, (_a, lo, hi, _sides) = t["fan"], t["rays"][0]
        rows = [{"c": o["c"], "angles": [r[0] for r in o["rays"]]} for o in both]
        for r in (lo, hi):
            if r > NEAR:
                self.items.append({"id": "circle:slots:%d:%s" % (t["n"], figure(r)), "kind": "circle", "view": t["view"], **rows[0], "also": rows[1:], "r": r,
                                   "part": not f["even"], "words": ("Ø" + number(2 * r)) if f["even"] else "R" + number(r), "size": r, "faces": []})

    def linked(self, g):
        view, at, out = g["view"], g["at"], []
        others = [(p, o["edge"]) for o in self.groups if o["view"] == view for p in o["at"]]
        straight = self.lines[view].straight
        for n in (0, 1):
            rows = {}
            for i, p in enumerate(at):
                rows.setdefault(round(p[1 - n], 3), []).append((p[n], i))
            for c, row in rows.items():
                row.sort()
                for (a, i), (b, j) in zip(row, row[1:]):
                    if any(abs(p[1 - n] - c) < r + 0.3 and a + NEAR < p[n] < b - NEAR for p, r in others):
                        continue
                    if any(a < x < b and lo < c < hi for rows in straight[n].values() for x, lo, hi in rows):
                        continue
                    out.append((i, j))
        return out

    def records(self):
        holes = self.part["holes"]
        for g in self.groups:
            links = self.linked(g)
            looks = lambda o: (o["view"], round(o["edge"], 2), round(o["r"], 2), round(o["thread"] or 0, 2))
            parts = [list(range(len(g["at"])))]
            if sum(looks(o) == looks(g) for o in self.groups) > 1 and len(g["circle"]) < len(g["at"]):
                parts = []
                for i in range(len(g["at"])):
                    own = [p for p in parts if any((i, j) in links or (j, i) in links for j in p)]
                    parts = [p for p in parts if p not in own] + [sorted(sum(own, [i]))]
            for own in parts:
                faces = [f for i in own for n in (g["holes"][i], holes[g["holes"][i]].get("twin")) if n is not None
                         and (n == g["holes"][i] or g["both"]) for f in holes[n]["faces"]]
                times = len(own) * self.times
                self.items.append({"id": "holes:%d" % g["holes"][own[0]], "kind": "holes", "view": g["view"], "times": times, "r": g["r"],
                                   "edge": g["edge"], "thread": g["thread"], "at": [g["at"][i] for i in own], "faces": faces,
                                   "holes": [g["holes"][i] for i in own], "both": g["both"], "hole": g["words"],
                                   "links": [[*g["at"][i], *g["at"][j]] for i, j in links if i in own and not {g["holes"][i], g["holes"][j]} & g["circle"]],
                                   "words": ("%d отв. " % times if times > 1 else "") + g["words"] + (" с двух сторон" if g["both"] else "")})

    def circles(self):
        part = self.part
        for n, g in enumerate(self.groups):
            g["circle"], view = set(), g["view"]
            axis = milled.VIEWS[view][2][0]
            centres = [p for o in self.groups if o["view"] == view and o is not g and o["edge"] > g["edge"] for p in o["at"]]
            centres += [self.spot(view, f["c"]) for f in part["fans"] + part["groups"] + part["bows"] if f["axis"] == axis and "ends" not in f]
            centres += [self.spot(view, c) for o in part["slots"] if o["axis"] == axis for c in o["c"]]
            centres += [self.spot(view, r["c"]) for r in part["rounds"] if r["axis"] == axis and r["kind"] != "fillet"]
            found = []
            for k, c in enumerate(centres):
                if any(_same(c, o) for o in centres[:k]):
                    continue
                rings = {}
                for m, p in zip(g["holes"], g["at"]):
                    rings.setdefault(round(math.dist(p, c) / (2 * NEAR)), []).append((m, p))
                found += [(len(own), -k, c, own) for own in rings.values() if len(own) > 2]
            rings = []
            for _many, _k, c, own in sorted(found, key=lambda f: f[:2], reverse=True):
                own = [(m, p) for m, p in own if m not in g["circle"]]
                for ring in self.rings(g, c, own) if len(own) > 2 else ():
                    g["circle"] |= set(ring["holes"])
                    rings.append(ring)
            while rings:
                ring = rings.pop(0)
                twin = next((o for o in rings if ring["twin"] and o["twin"] and o["partial"] == ring["partial"] and abs(o["size"] - ring["size"]) < NEAR
                             and not _same(o["c"], ring["c"]) and _alike(ring["angles"], o["angles"])), None)
                if twin:
                    rings.remove(twin)
                self.circle(g, [r for r in (ring, twin) if r])

    def rings(self, g, c, own):
        turn = lambda p: math.degrees(math.atan2(p[1] - c[1], p[0] - c[0])) % 360
        size = 2 * sum(math.dist(p, c) for _m, p in own) / len(own)
        size = round(size, 2) if abs(size - round(size, 2)) < NEAR else size
        if size < NEAR:
            return []
        own, out = sorted(own, key=lambda o: turn(o[1])), []
        angles = [turn(p) for _m, p in own]
        sets = patterns.runs(angles)
        if len(sets) != 1 or len(sets[0][0]) < len(angles):
            if len(own) == len(g["at"]) or patterns.clusters(angles) or all(self.known(g["view"], c, a) for a in angles):
                sets = [(angles, None, False)]
            else:
                sets = [row for row in sets if self.simple(row[1]) or self.simple(row[1] * (len(row[0]) - 1))]
        elif not sets[0][2] and len(own) < len(g["at"]) and not (self.simple(sets[0][1]) or self.simple(sets[0][1] * (len(angles) - 1))):
            sets = []
        for turns, step, whole in sets:
            holes = [(m, p) for m, p in own if any(_apart(turn(p), a) < EVEN for a in turns)]
            at = [p for _m, p in holes]
            steps = [b - a for n in (0, 1) for row in (sorted({round(p[n], 4) for p in at}),) for a, b in zip(row, row[1:])]
            if max(map(_rough, steps)) <= _rough(size) and self.gridded(at):
                continue
            round_it = whole or (patterns.clusters(turns) or (None, None, False))[2] or max(b - a for a, b in zip(turns, turns[1:] + [turns[0] + 360])) <= 90
            out.append({"c": c, "size": size, "holes": [m for m, _p in holes], "angles": turns, "step": step, "whole": whole, "twin": step is not None,
                        "partial": not round_it})
        return out

    def circle(self, g, rings):
        ring, view = rings[0], g["view"]
        c, size, first, turns = ring["c"], ring["size"], min(ring["holes"]), ring["angles"]
        slots = next((i for i in self.items if i["kind"] == "circle" and "bows" in i and not i["part"] and i["view"] == view and _same(i["c"], c)
                      and abs(2 * i["r"] - size) < NEAR), None) if len(rings) == 1 else None
        if slots:
            slots["angles"] = slots["angles"] + turns
        else:
            self.items.append({"id": "circle:%d" % first, "kind": "circle", "view": view, "c": c, "r": size / 2, "angles": turns, "part": ring["partial"],
                               "also": [{"c": o["c"], "angles": o["angles"]} for o in rings[1:]], "size": size / 2 if ring["partial"] else size, "faces": [],
                               "words": ("R" + number(size / 2)) if ring["partial"] else "Ø" + number(size)})
        if all(self.known(view, o["c"], a) for o in rings for a in o["angles"]):
            return
        if ring["step"]:
            self.stepped("holes:%d" % first, view, [(o["c"], o["angles"]) for o in rings], ring["step"], ring["whole"], size / 2, size / 2,
                         any(abs(patterns.askew(a)) < EVEN for a in turns))
            return
        sets = patterns.clusters(turns)
        if sets:
            self.clustered(g, ring, *sets)
            return
        for a in turns:
            if abs(patterns.askew(a)) > EVEN:
                self.items.append({"id": "angle:%d:%s" % (first, figure(a % 360)), "kind": "angle", "view": view, "c": c, "r": size / 2, "steps": 1,
                                   "spots": [tuple(sorted((a - patterns.askew(a), a)))], "words": degrees(abs(patterns.askew(a))), "faces": []})

    def clustered(self, g, ring, sets, step, whole):
        view, c, r, name, n = g["view"], ring["c"], ring["size"] / 2, "holes:%d" % min(ring["holes"]), len(sets)
        sets = sorted(sets, key=lambda own: round(abs(patterns.askew((own[0] + own[-1]) / 2)), 2))
        angle = {"kind": "angle", "view": view, "c": c, "r": r, "faces": [], "under": "%d %s" % (n, _times(n, "место", "места", "мест"))}
        gaps = [b - a for a, b in zip(sets[0], sets[0][1:])]
        if len(gaps) > 1 and max(gaps) - min(gaps) < EVEN:
            self.items.append(dict(angle, id="sets:" + name, spots=[(own[0], own[-1]) for own in sets], steps=len(gaps),
                                   words="%d×%s=%s" % (len(gaps), degrees(gaps[0]), degrees(sum(gaps)))))
        else:
            for k, gap in enumerate(gaps):
                self.items.append(dict(angle, id="sets:%s:%d" % (name, k), spots=[tuple(own[k:k + 2]) for own in sets], steps=1, words=degrees(gap)))
        aside = lambda t: abs(patterns.askew(t))
        ways = [lambda own: sum(own) / 2] if len(gaps) == 1 else []
        ways += [lambda own, k=k: own[k] for k in range(len(sets[0]))]
        way = min(ways, key=lambda w: min(patterns.rough(w(own)) for own in sets))
        turns = sorted((way(own) for own in sets)) if whole else [way(own) for own in sorted(sets)]
        if way is ways[0] and len(gaps) == 1:
            circle = next(i for i in self.items if i["kind"] == "circle" and i["view"] == view and _same(i["c"], c) and abs(i["r"] - r) < NEAR)
            circle.update(middles=turns, rays=[*circle.get("rays", ()), *((a, g["edge"]) for a in turns)])
        self.stepped(name, view, [(c, turns)], step, whole, r, r, any(aside(a) < EVEN for a in turns))

    @staticmethod
    def simple(deg):
        return abs(deg * 2 - round(deg * 2)) < 2 * EVEN

    @staticmethod
    def gridded(at):
        ends = [(min(p[n] for p in at), max(p[n] for p in at)) for n in (0, 1)]

        def spans(p, n):
            row = [o[n] for o in at if abs(o[1 - n] - p[1 - n]) < NEAR]
            return abs(min(row) - ends[n][0]) < NEAR and abs(max(row) - ends[n][1]) < NEAR and ends[n][1] - ends[n][0] > NEAR
        return all(spans(p, 0) or spans(p, 1) for p in at)

    def floor(self, n):
        planes = self.part["planes"]
        p = planes[n]
        a = p["axis"]
        for g in self.part["gaps"]:
            if g["void"] and g["axis"] != a:
                lo, hi = (planes[m] for m in g["planes"])
                b = g["axis"]
                if abs(p["box"][b][0] - lo["at"]) < NEAR and abs(p["box"][b][1] - hi["at"]) < NEAR:
                    ends = [w["box"][a][1 if p["way"] > 0 else 0] for w in (lo, hi)]
                    starts = [w["box"][a][0 if p["way"] > 0 else 1] for w in (lo, hi)]
                    if max(abs(s - p["at"]) for s in starts) < NEAR and abs(ends[0] - ends[1]) < NEAR:
                        return ends[0]
        return None

    def arcs_along(self, a, rows):
        near = lambda at: next((k for k, row in enumerate(rows) if abs(row["at"] - at) < NEAR), None)
        out = []
        for n, r in enumerate(self.part["rounds"]):
            if r["axis"] != a and r["kind"] != "fillet" and r.get("far") != []:
                tops = []
                for side in (-1, 1):
                    at = r["c"][a] + side * r["r"]
                    k = near(at)
                    if k is not None and (("tip", n, side) in rows[k]["marks"] or any(abs(e[a] - at) < NEAR for e in r["ends"])):
                        tops.append(k)
                if tops:
                    out.append((n, near(r["c"][a]), tops))
        return out

    def deep(self, a, rows, shown):
        out, place = [], lambda at: next((k for k, row in enumerate(rows) if abs(row["at"] - at) < NEAR), None)
        for (axis, at, mouth, way, _area), own in milled.floors(self.part).items():
            k, to = place(at), place(mouth)
            if axis != a or k is None or to is None or any(m[0] == "plane" and m[1] in own for row in shown.values() for m, _s in row[k]):
                continue
            view = next((v for v in self.names if milled.VIEWS[v][2] == (a, way) and not v.startswith("cut")), None)
            if view:
                out.append({"row": k, "to": to, "mouth": mouth, "way": way, "planes": [self.part["planes"][n] for n in own], "view": view})
        return out

    def corner(self, view, n):
        planes = self.part["planes"]
        p = planes[n]
        a, toward = p["axis"], milled.VIEWS[view][2][0]
        if min(p["at"], self.size[a] - p["at"]) < NEAR:
            return True
        reach = NEAR + max((r["r"] for r in self.part["rounds"] if r["axis"] == toward and r["kind"] == "fillet"), default=0.0)
        return any(o["axis"] == 3 - a - toward and min(abs(o["box"][a][0] - p["at"]), abs(o["box"][a][1] - p["at"])) < reach
                   and o["box"][toward][0] < p["box"][toward][1] - NEAR and o["box"][toward][1] > p["box"][toward][0] + NEAR for o in planes)

    def weigh(self, a, view, i, j, rows, shown, ends, base):
        part, length = self.part, self.size[a]
        p, q = rows[i], rows[j]
        d = q["at"] - p["at"]
        far = 0.1 * d / length
        if i == 0 and j == len(rows) - 1:
            flat = all(any(m[0] in ("plane", "slant") for m, _s in shown[n]) for n in (i, j))
            return -1.0 if flat else 0.9, [m for m, _s in shown[i]], [m for m, _s in shown[j]]
        best = (1.6 + far, [m for m, _s in shown[i]], [m for m, _s in shown[j]])
        for mark, _s in shown[i]:
            for other, _t in shown[j]:
                kinds = (mark[0], other[0])
                w, own = 1.4 + far, ([mark], [other])
                if kinds == ("hole", "hole"):
                    w, own = self.step(a, view, mark[1], other[1])
                    w += far
                elif kinds == ("slot", "slot"):
                    w = self.beside(a, mark, other) + far
                elif kinds == ("bow", "bow") and mark[1] == other[1]:
                    w = 0.2 + far
                elif kinds == ("plane", "plane"):
                    gap = next((g for g in part["gaps"] if g["planes"] == [mark[1], other[1]]), None)
                    inner = i not in ends and j not in ends
                    if gap and gap["void"]:
                        w = 0.2 + far
                    elif gap and (d < (0.6 if a == 2 else 0.3) * length and d < 0.6 * max(gap["wide"]) or inner):
                        w = 0.3 + far + 0.06 * inner
                    elif base in (i, j):
                        w = 0.45 + far
                    elif i in ends or j in ends:
                        w = 0.55 + far
                    for n, at in ((mark[1], q["at"]), (other[1], p["at"])):
                        end = part["planes"][n].get("mouth", self.floor(n))
                        if end is not None and abs(end - at) < NEAR:
                            w = min(w, 0.15 + far)
                    if not (self.corner(view, mark[1]) and self.corner(view, other[1])):
                        w += 0.15
                elif "thread" in kinds:
                    w = (0.1 if self.start(mark, rows) == j or self.start(other, rows) == i else 2.5) + far
                elif "tip" in kinds:
                    w = 0.7 + far if base in (i, j) else 1.2 + far
                    for m, at in ((mark, q["at"]), (other, p["at"])):
                        end = self.floor(m[1]) if m[0] == "plane" else None
                        if end is not None and abs(end - at) < NEAR:
                            w = min(w, 0.15 + far)
                elif i in ends or j in ends:
                    w = (0.5 if base in (i, j) else 0.65) + far
                    if "slot" in kinds or "round" in kinds:
                        w += 0.02
                if w < best[0]:
                    best = (w, *own)
        return best

    def start(self, mark, rows):
        if mark[0] != "thread":
            return None
        r, way = self.part["rounds"][mark[1]], -1 if mark[2] else 1
        other = ("thread", mark[1], 1 - mark[2])
        own = [(abs(row["at"] - r["thread"]["x"][1 - mark[2]]), k) for k, row in enumerate(rows) if other in row["marks"] or any(
            m[0] == "plane" for m in row["marks"]) and (row["at"] - r["span"][1 - mark[2]]) * way > -NEAR]
        return min(own, default=(0, None))[1]

    def step(self, a, view, m, n):
        group = next((g for g in self.groups if m in g["holes"] and n in g["holes"]), None)
        if group is None or group["view"] != view:
            return 1.1, ([("hole", m)], [("hole", n)])
        holes = self.part["holes"]
        b = next(k for k in range(3) if k not in (a, holes[m]["axis"]))
        lo, hi = holes[m]["c"][a], holes[n]["c"][a]
        between = lambda own: any(lo + NEAR < holes[o]["c"][a] < hi - NEAR for o in own)
        if abs(holes[m]["c"][b] - holes[n]["c"][b]) < NEAR:
            row = [o for o in group["holes"] if abs(holes[o]["c"][b] - holes[m]["c"][b]) < NEAR]
            even = any(abs(holes[o]["c"][a] - at) < NEAR for o in row for at in (2 * lo - hi, 2 * hi - lo))
            w = 0.8 if between(row) else 0.2 if even or self.gridded(group["at"]) else 0.56
        else:
            w = 0.9 if between(group["holes"]) else 0.35 if self.gridded(group["at"]) else 0.7
        column = lambda at: [("hole", o) for o in group["holes"] if abs(holes[o]["c"][a] - at) < NEAR]
        return w, (column(lo), column(hi))

    def beside(self, a, mark, other):
        s, o = (self.part["slots"][m[1]] for m in (mark, other))
        if s is o:
            return 0.2
        b = next(k for k in range(3) if k not in (a, s["axis"]))
        alike = s["axis"] == o["axis"] and abs(s["r"] - o["r"]) < NEAR and all(
            abs((s["c"][1][k] - s["c"][0][k]) - (o["c"][1][k] - o["c"][0][k])) < NEAR for k in (a, b))
        return 0.3 if alike and mark[2] == other[2] and abs(s["c"][0][b] - o["c"][0][b]) < NEAR else 1.2

    def repeated(self, a, rows):
        place = {m[1]: n for n, row in enumerate(rows) for m in row["marks"] if m[0] == "plane"}
        widths, out = {}, []
        for g in self.part["gaps"]:
            if g["axis"] == a and g["void"] and all(n in place for n in g["planes"]):
                i, j = (place[n] for n in g["planes"])
                own = widths.setdefault(round(rows[j]["at"] - rows[i]["at"], 3), {})
                own[i, j] = own.get((i, j), 0) + 1
        for own in widths.values():
            order, k = sorted(own), 0
            step = lambda n: rows[order[n + 1][0]]["at"] - rows[order[n][0]]["at"]
            while k < len(order) - 2:
                m = k
                while m + 2 < len(order) and abs(step(m + 1) - step(k)) < NEAR:
                    m += 1
                if m > k and rows[order[k][1]]["at"] < rows[order[k + 1][0]]["at"] - NEAR:
                    out.append({"gaps": order[k:m + 2], "times": sum(own[p] for p in order[k:m + 2])})
                    k = m + 2
                else:
                    k += 1
        return out

    def along(self, a, rows):
        shown = {}
        for view in self.names:
            if milled.level(view, a) is not None:
                shown[view] = [[(m, s) for m in row["marks"] for s in (self.seen(view, a, row["at"], m),) if s] for row in rows]
        deep = self.deep(a, rows, shown)
        self.depths += deep
        for n, row in enumerate(rows):
            if not any(own[n] for own in shown.values()) and not any(g["row"] == n for g in deep):
                self.faults.append("размер до %s по оси %s не с чего поставить: этого места не видно ни на одном виде" % (number(row["at"]), "XYZ"[a]))
        last, arcs = len(rows) - 1, self.arcs_along(a, rows)
        loose = {k for k, row in enumerate(rows) if all(milled.loose(self.part, m) for m in row["marks"])}
        ends = []
        for e in (min(set(range(len(rows))) - loose, default=0), max(set(range(len(rows))) - loose, default=last)):
            flat = any(m[0] in ("plane", "slant") for m in rows[e]["marks"])
            ends.append(e if flat else next((c for _n, c, tops in arcs if e in tops and c is not None), e))
        rough = [sum(_rough(abs(row["at"] - rows[e]["at"])) for row in rows[1:-1]) for e in ends]
        base = ends[0] if rough[0] <= rough[1] + 0.1 else ends[1]
        tops = {k for _n, centre, own in arcs if centre is not None and centre != base for k in own if k not in (0, last)}
        pairs = []
        for view, own in shown.items():
            more = 0.0 if view == "front" else 0.02 if view.startswith("cut") else 0.04
            for i in range(len(rows)):
                for j in range(i + 1, len(rows)):
                    if own[i] and own[j] and rows[j]["at"] - rows[i]["at"] > NEAR and not loose & {i, j}:
                        w, m, n = self.weigh(a, view, i, j, rows, own, ends, base)
                        w += 0.12 * ((i in tops) != (j in tops))
                        pairs.append((w + more + _rough(rows[j]["at"] - rows[i]["at"]), abs(i - base), i, j, view, m, n))
        self.rows_of_gaps = self.repeated(a, rows)
        for r in self.rows_of_gaps:
            side = 0 if base == ends[0] else 1
            r["first"] = r["gaps"][0 if base == ends[0] else -1]
            steps = [(p[side], q[side]) for p, q in zip(r["gaps"], r["gaps"][1:])]
            walls = lambda own, n: [m for m, _s in own[n] if m[0] == "plane" and self.part["planes"][m[1]]["way"] == (1 if n in {p for p, _q in r["gaps"]} else -1)]
            for view, own in shown.items():
                more = 0.0 if view == "front" else 0.02
                if all(walls(own, n) for p in steps for n in p):
                    pairs += [(0.05 + more, 0, i, j, view, walls(own, i), walls(own, j)) for i, j in steps]
                if all(walls(own, n) for n in r["first"]):
                    pairs.append((0.06 + more, 0, *r["first"], view, *(walls(own, n) for n in r["first"])))
            r["steps"] = steps
        pairs.sort(key=lambda p: p[:4])
        tree = list(range(len(rows)))

        def root(n):
            while tree[n] != n:
                n = tree[n]
            return n
        taken = []
        if pairs and pairs[0][2:4] == (0, last) and pairs[0][0] < 0:
            taken.append((*pairs[0][2:5], *pairs[0][5:]))
            tree[0] = last
        for k in loose:
            tree[root(k)] = root(ends[0])
        for n, centre, tops in arcs:
            spots = [k for k in (centre, *tops) if k is not None]
            if len({root(k) for k in spots}) < len(spots):
                self.derived.add(n)
            for k in spots[1:]:
                tree[root(k)] = root(spots[0])
        for g in deep:
            if not any(own[g["row"]] for own in shown.values()):
                tree[root(g["row"])] = root(g["to"])
        like, of_fans = {}, {n for f in self.part["fans"] for n in f["slots"]}
        for n, o in enumerate(self.part["slots"]):
            if o["axis"] != a and n not in of_fans:
                key = (o["axis"], round(o["r"], 3), *(round(q - p, 3) for p, q in zip(*o["c"]) if p is not None))
                spots = [next(k for k, row in enumerate(rows) if ("slot", n, e) in row["marks"]) for e in (0, 1)]
                if key in like and spots != like[key] and root(spots[0]) != root(spots[1]):
                    tree[root(spots[1])] = root(spots[0])
                like.setdefault(key, spots)
        for r in self.rows_of_gaps:
            for i, j in r["gaps"]:
                if (i, j) != r["first"]:
                    tree[root(j)] = root(i)
        for _w, _b, i, j, view, m, n in pairs:
            if root(i) != root(j):
                tree[root(i)] = root(j)
                taken.append((i, j, view, m, n))
        return taken, shown

    def both_ways(self, rows):
        out, way = [], lambda m: self.part["planes"][m[1]]["way"] if m[0] == "plane" else 0
        for n, row in enumerate(rows):
            up = [m for m in row["marks"] if way(m) > 0]
            down = [m for m in row["marks"] if way(m) < 0]
            if 0 < n < len(rows) - 1 and up and down:
                out += [{"at": row["at"], "marks": down}, {"at": row["at"], "marks": [m for m in row["marks"] if m not in down]}]
            else:
                out.append(row)
        return out

    def sizes(self):
        spots = milled.places(self.part)
        round_ones = {n for g in self.groups for n in g["circle"]}
        for a in range(3):
            rows = []
            for row in spots[a]:
                marks = [m for m in row["marks"] if not (m[0] == "hole" and m[1] in self.twins)]
                if any(not (m[0] == "hole" and m[1] in round_ones) for m in marks):
                    rows.append({"at": row["at"], "marks": marks})
            if a == 2:
                rows = self.both_ways(rows)
            if a == 2 and self.names == ["front"]:
                planes = [i for p in self.part["planes"] if p["axis"] == 2 for i in p["faces"]]
                self.items.append({"id": "thick", "kind": "thick", "view": "front", "words": "s" + number(self.size[2]), "size": self.size[2],
                                   "faces": planes})
                continue
            taken, shown = self.along(a, rows)
            self.said(a, rows, taken, shown)
            both = [next((k for k, row in enumerate(rows) if abs(row["at"] - end) < NEAR), None) for end in (0.0, self.size[a])]
            view = next((v for v, own in shown.items() if None not in both and own[both[0]] and own[both[1]]), None)
            beyond = rows[-1]["at"] - rows[0]["at"] - self.size[a] if any(t[:2] == (0, len(rows) - 1) for t in taken) else math.inf
            if view and both[0] != both[1] and not any(list(t[:2]) == both for t in taken) and beyond > max(1.0, 0.03 * self.size[a]):
                self.chain += 1
                run = [(*both, view, *([m for m, _s in shown[view][e]] for e in both))]
                with rounding():
                    item = self.one(a, view, rows, shown[view], run, True)
                self.items.append(dict(item, words=item["words"] + "*", ref=True, faces=[]))

    def said(self, a, rows, taken, shown):
        for view in self.names:
            own = sorted((t for t in taken if t[2] == view), key=lambda t: (t[0], t[1]))
            done, links = set(), []
            for n, t in enumerate(own):
                if n in done:
                    continue
                run = [t]
                if self.equal(t) is not None:
                    for m in range(n + 1, len(own)):
                        o = own[m]
                        d = lambda t: rows[t[1]]["at"] - rows[t[0]]["at"]
                        if m not in done and o[0] == run[-1][1] and self.equal(o) == self.equal(t) and abs(d(o) - d(t)) < NEAR:
                            run.append(o)
                            done.add(m)
                links.append(run)
            chains = []
            whole = lambda run: run[0][0] == 0 and run[-1][1] == len(rows) - 1
            for run in links:
                c = next((c for c in chains if c[-1][-1][1] == run[0][0] and not whole(c[-1]) and not whole(run)
                          and self.near(c[-1][-1], run[0])), None)
                if c is None:
                    chains.append([run])
                else:
                    c.append(run)
            for c in chains:
                self.chain += 1
                for run in c:
                    self.items.append(self.one(a, view, rows, shown[view], run, whole(run)))

    def bottoms(self):
        for g in self.depths:
            planes = g["planes"]
            faces, n, size = [i for p in planes for i in p["faces"]], len(planes), abs(g["mouth"] - planes[0]["at"])
            self.items.append({"id": "depth:%d" % min(faces), "kind": "depth", "view": g["view"], "words": "глуб. " + number(size), "size": size,
                               "under": "%d %s" % (n, _times(n, "место", "места", "мест")) if n > 1 else None, "times": n, "to": g["mouth"],
                               "at": [[self.spot(g["view"], s) for s in p["spots"]] for p in planes], "faces": faces})

    def near(self, t, o):
        return bool({m for m in t[4]} & {m for m in o[3]}) or not any(m[0] == "hole" for m in t[4] + o[3])

    def equal(self, t):
        row = next((n for n, r in enumerate(self.rows_of_gaps) if t[:2] in r["steps"]), None)
        if row is not None:
            return "gaps", row
        own = {m[1] for m in t[3] + t[4]}
        if all(m[0] == "slot" for m in t[3] + t[4]):
            slots = [self.part["slots"][n] for n in sorted(own)]
            shape = lambda s: (s["axis"], round(s["r"], 3), *(round(q - p, 3) for p, q in zip(*s["c"]) if p is not None))
            ends = {m[2] for m in t[3] + t[4]}
            return ("slots", *shape(slots[0])) if len(slots) > 1 and len({shape(s) for s in slots}) == 1 and (len(ends) == 1 or shape(slots[0])[2:].count(0.0)) else None
        if any(m[0] != "hole" for m in t[3] + t[4]):
            return None
        return next((min(g["holes"]) for g in self.groups if own <= set(g["holes"])), None)

    def end(self, a, view, row, own, marks):
        at, planes = [], self.part["planes"]
        ways = {planes[m[1]]["way"] for m in marks if m[0] == "plane"} if a == 2 else ()
        for mark, spans in own:
            if mark not in marks and not (mark[0] == "plane" and planes[mark[1]]["way"] in ways):
                continue
            pad = 0.0
            if mark[0] == "hole":
                pad = self.entry(self.part["holes"][mark[1]])
            elif mark[0] == "slot":
                pad = self.part["slots"][mark[1]]["r"]
            elif mark[0] == "bow" and len(mark) > 2:
                pad = self.part["bows"][mark[1]]["r"]
            elif mark[0] == "middle":
                pad = 1e-6
            at += [[lo, hi, pad] for lo, hi in spans]
        c = milled.uv(view, [row["at"] if k == a else None for k in range(3)], self.size)[milled.level(view, a)]
        return {"c": c, "at": at}

    def one(self, a, view, rows, shown, run, whole):
        i, j = run[0][0], run[-1][1]
        d = rows[j]["at"] - rows[i]["at"]
        words = number(d) if len(run) == 1 else "%d×%s=%s" % (len(run), number(d / len(run)), number(d))
        ends = [self.end(a, view, rows[i], shown[i], run[0][3]), self.end(a, view, rows[j], shown[j], run[-1][4])]
        ends.sort(key=lambda e: e["c"])
        planes, field = self.part["planes"], None
        marks = run[0][3] + run[-1][4]
        faces = []
        for m in [m for n in (i, j) for m in rows[n]["marks"]]:
            if m[0] == "plane":
                faces += planes[m[1]]["faces"]
        if len(run) == 1 and all(m[0] == "plane" for m in marks):
            gap = next((g for g in self.part["gaps"] if g["void"] and ("plane", g["planes"][0]) in run[0][3] and ("plane", g["planes"][1]) in run[0][4]), None)
            both = [[max(x[0], y[0]), min(x[1], y[1])] for x in ends[0]["at"] for y in ends[1]["at"]] if gap else []
            both = [b for b in both if b[1] - b[0] > 0.5]
            field = max(both, key=lambda b: b[1] - b[0]) if both else None
        same = next((r for r in self.rows_of_gaps if len(run) == 1 and (i, j) == r["first"]), None)
        out = {"id": "size:%s:%s:%s" % ("xyz"[a], figure(rows[i]["at"]), figure(rows[j]["at"])), "kind": "size", "view": view, "axis": a,
               "level": milled.level(view, a) == 0, "words": words, "size": d, "ends": ends, "chain": self.chain, "whole": whole, "steps": len(run),
               "field": field, "faces": sorted(set(faces))}
        if same:
            out.update(under="%d %s" % (same["times"], _times(same["times"], "место", "места", "мест")),
                       like=[(rows[p]["at"], rows[q]["at"]) for p, q in same["gaps"]])
        return out

    def arc(self, view, r):
        c, m = self.spot(view, r["c"]), self.spot(view, r["mid"])
        mid = math.degrees(math.atan2(m[1] - c[1], m[0] - c[0]))
        return {"c": c, "r": r["r"], "a": [mid - r["sweep"] / 2, mid + r["sweep"] / 2], "inner": r["inner"]}

    def arcs(self):
        rows, of_fans = {}, {n for f in self.part["fans"] for n in f["arcs"]}
        add = lambda view, r, boss, more: rows.setdefault((view, round(r["r"], 4), boss), []).append(dict(r, **more))
        self.derived |= {n for n, r in enumerate(self.part["rounds"]) if "arrow" in r}
        for n, r in enumerate(self.part["rounds"]):
            if n not in of_fans and not self.told(r["faces"]):
                th = r.get("thread")
                add(self.where(r["axis"], r["c"], r["r"]), r, thread_words(th) if th else r["kind"] == "boss", {"n": n})
        for r in self.part.get("tori", ()):
            if not self.told(r["faces"]):
                add(next((v for v in self.names if self.beside_it(v, r)), None), r, False, {"kind": "fillet", "round": True})
        for o in self.cells:
            for r in o.part["rounds"]:
                if not r.get("thread"):
                    add(o.where(r["axis"], r["c"], r["r"]), r, r["kind"] == "boss", {"cell": o})
            for r in o.part.get("tori", ()):
                add(None, r, False, {"cell": o, "kind": "fillet"})
        for words, (size, boss), own in self.unshown(rows):
            faces = [i for r in own for i in (r["cell"].every(r["faces"]) if "cell" in r else r["faces"])]
            if words not in self.tt and any(t.startswith("Неуказанные радиусы") for t in self.tt) or words is None:
                self.faults.append("бобышка Ø%s не видна ни на одном виде" % number(2 * size) if boss else "скругление R%s не видно ни на одном виде" % number(size))
                continue
            self.tt.append(words)
            self.items.append({"id": "tt:r%s" % number(size), "kind": "said", "view": None, "words": words, "faces": faces, "r": size})
        for (view, size, boss), own in rows.items():
            own = [r for r in own if "cell" not in r]
            if not own:
                continue
            arcs = [dict(self.arc(view, r), centre=milled.apart(r)) for r in own if "round" not in r]
            places = [p for k, p in enumerate(arcs) if p not in arcs[:k]]
            n = (len(places) + sum("round" in r for r in own)) * self.times
            places += [dict(p, centre=False) for r in own if "round" in r for p in self.beside_it(view, r)]
            said = figure if all(r.get("n") in self.derived for r in own) else number
            one = boss if isinstance(boss, str) else ("Ø" + said(2 * size)) if boss else "R" + said(size)
            kinds = ("бобышка", "бобышки", "бобышек") if boss else ("радиус", "радиуса", "радиусов")
            words, faces = one if n == 1 else "%d %s %s" % (n, _times(n, *kinds), one), [i for r in own for i in r["faces"]]
            self.items.append({"id": "radius:%d" % min(faces), "kind": "radius", "view": view, "words": words, "places": places, "times": n, "r": size,
                               "boss": bool(boss), "thread": isinstance(boss, str), "faces": faces, "rounds": [r["n"] for r in own if "n" in r]})

    def beside_it(self, view, r):
        return [a for a in milled.arcs_of(r, view, self.size) if self.lines[view].circle(*a["c"], a["r"], 2)]

    def unshown(self, rows):
        many = lambda own: sum(r["cell"].times if "cell" in r else 1 for r in own)
        lost, said, out = {key[1:]: own for key, own in rows.items() if key[0] is None}, {}, []
        if not lost:
            most = max(rows, key=lambda key: many(rows[key]), default=None)
            if most and many(rows[most]) >= MANY and all(r["kind"] == "fillet" for r in rows[most]):
                lost[most[1:]] = rows[most]
        plain = [key for key in lost if not key[1]]
        sides = [max((key for key in plain if all(r["inner"] == inner for r in lost[key])), key=lambda key: many(lost[key]), default=None)
                 for inner in (False, True)]
        if all(sides):
            words = "Неуказанные радиусы: наружные %s мм, внутренние %s мм." % tuple(number(key[0]) for key in sides)
            said = {key: (words, (inner,)) for inner, key in zip((False, True), sides)}
        elif plain:
            key = max(plain, key=lambda key: many(lost[key]))
            said = {key: ("Неуказанные радиусы %s мм." % number(key[0]), (False, True))}
        for key in lost:
            words, ways = said.get(key, (None, ()))
            own = rows.pop((None, *key), [])
            for place in [k for k in rows if k[1:] == key]:
                own += [r for r in rows[place] if r["inner"] in ways]
                rows[place] = [r for r in rows[place] if r["inner"] not in ways]
            out.append((words, key, own))
        return out

    def told(self, faces):
        return any(set(faces) <= set(i["faces"]) for i in self.items if i["kind"] == "said")

    def where(self, axis, c, r=None):
        for v in self.names:
            if milled.VIEWS[v][2][0] == axis and self.lines[v].circle(*self.spot(v, c), r, 2):
                return v
        return None

    def bevels(self):
        rows, times = {}, lambda own: len({s["loop"] for s in own})
        side = lambda s: s["axis"] != 2 and (1 if s["n"][2] > 0 else -1)
        own = [(s, next((v for v in self.names if milled.VIEWS[v][2][0] == s["axis"] and self.edge(v, s)), None)) for s in self.part["slants"] if s["chamfer"]]
        round_it = {}
        for s, view in sorted(((s, v) for s, v in own if v and "round" in s), key=lambda o: self.names.index(o[1])):
            round_it.setdefault(s["loop"], view)
        for s, view in own:
            if "round" not in s or view == round_it.get(s["loop"]):
                rows.setdefault(tuple(s["chamfer"]), {}).setdefault(view, []).append(s)
        lost = [legs for legs, views in rows.items() if None in views]
        common = max(lost, key=lambda legs: times(sum(rows[legs].values(), [])), default=None)
        out = {(None, *common, 0): sum(rows.pop(common).values(), [])} if common else {}
        for legs, views in rows.items():
            unseen, alone = {}, []
            for s in views.pop(None, ()):
                unseen.setdefault(side(s), []).append(s)
            for way, own in unseen.items():
                seen = [v for v in views if any(side(s) == way for s in views[v])]
                if seen:
                    views[max(seen, key=lambda v: times(views[v]))] += own
                else:
                    alone.append(own)
            for view, sides in [(v, self.two_sides(own) if v != "front" else [own]) for v, own in views.items()] + [(None, alone)]:
                out.update({(view, *legs, n): own for n, own in enumerate(sides)})
        return out

    def edge(self, view, s):
        return self.lines[view].end(*self.spot(view, s["p"]))

    @staticmethod
    def two_sides(own):
        rows = {}
        for s in own:
            rows.setdefault(s["n"][2] > 0, []).append(s)
        if s["axis"] == 2 or len(rows) < 2:
            return [own]
        outline = lambda side: {(k, round(max(s["p"][k], s["q"][k]) if s["n"][k] > 0 else min(s["p"][k], s["q"][k]), 2))
                                for s in rows[side] for k in (0, 1) if k != s["axis"]}
        return [own] if outline(True) == outline(False) else [rows[True], rows[False]]

    def strip(self, s):
        for v in self.names:
            if milled.VIEWS[v][2][0] != s["axis"] and milled.bevel_seen(self.part, s, v, self.lines[v]):
                ends = [[at if k == s["axis"] else (s["p"][k] + s["q"][k]) / 2 for k in range(3)] for at in s["span"]] if s["span"] else []
                return v, *(self.spot(v, e) for e in ends)
        return None

    def slants(self):
        for (view, *legs, _side), own in self.chamfers.items():
            faces = [i for s in own for i in s["faces"]]
            words, n = chamfer_words(legs), len({s["loop"] for s in own}) * self.times
            if view is None:
                line = "Неуказанные фаски %s." % words
                if line not in self.tt and any(t.startswith("Неуказанные фаски") for t in self.tt):
                    strips = [s for s in map(self.strip, own) if s]
                    if not strips:
                        self.faults.append("фаску %s не видно ни на одном виде" % words)
                        continue
                    view = strips[0][0]
                    self.items.append({"id": "chamfer:%d" % min(faces), "kind": "chamfer", "view": view, "legs": legs, "times": n, "faces": faces, "strip": True,
                                       "words": "%d %s %s" % (n, _times(n, "фаска", "фаски", "фасок"), words) if n > 1 else words,
                                       "places": [{"p": p, "q": q} for v, p, q in strips if v == view]})
                    continue
                self.tt.append(line)
                self.items.append({"id": "tt:c%s" % words, "kind": "said", "view": None, "words": line, "faces": faces, "legs": legs})
                continue
            if n > 1:
                words = "%d %s %s" % (n, _times(n, "фаска", "фаски", "фасок"), words)
            places = [{"p": self.spot(view, s["p"]), "q": self.spot(view, s["q"])} for s in own if milled.VIEWS[view][2][0] == s["axis"]
                      and self.edge(view, s)]
            self.items.append({"id": "chamfer:%d" % min(faces), "kind": "chamfer", "view": view, "words": words, "legs": legs, "places": places,
                               "times": n, "faces": faces})
        if self.common and not any(t.startswith("Неуказанные фаски") for t in self.tt):
            self.tt.append("Неуказанные фаски %s." % chamfer_words(self.common))

    def slots(self):
        rows = {}
        for s in self.part["slots"]:
            rows.setdefault((self.where(s["axis"], s["c"][0], s["r"]), round(s["r"], 4)), []).append(s)
        for (view, r), own in rows.items():
            faces = [i for s in own for i in s["faces"]]
            if view is None:
                self.faults.append("паз шириной %s не видно ни на одном виде" % number(2 * r))
                continue
            n = len(own) * self.times
            self.items.append({"id": "width:%d" % min(faces), "kind": "width", "view": view, "words": number(2 * r), "size": 2 * r, "times": n,
                               "under": "%d %s" % (n, _times(n, "паз", "паза", "пазов")) if n > 1 else None,
                               "places": [{"c": sorted(self.spot(view, c) for c in s["c"]), "r": r} for s in own], "faces": faces})

    def sections(self):
        for name, letter in zip([v for v in self.names if v.startswith("cut")], LETTERS):
            a = milled.VIEWS[name][2][0]
            upright = milled.level("front", a) == 0
            self.items.append({"id": "section:" + name, "kind": "section", "view": "front", "words": letter, "at": self.part["views"][name]["at"],
                               "upright": upright, "cut": name, "faces": []})
            self.items.append({"id": "title:" + name, "kind": "title", "view": name, "words": "%s–%s" % (letter, letter), "faces": []})

    def run(self):
        for o in (self, *self.cells):
            o.chamfers = o.bevels()
        self.common = self.usual()
        self.holes()
        self.fans()
        self.bows()
        for o in self.cells:
            o.stand()
        self.slots_along_arcs()
        self.circles()
        self.said_once()
        self.sizes()
        self.bottoms()
        self.records()
        self.slots()
        self.arcs()
        self.slants()
        self.sections()
        for o in self.cells:
            self.items += o.run()
            self.notes += o.notes
            self.faults += o.faults
        for i in self.items:
            if i["kind"] == "radius" and "group" not in i and i["rounds"] and set(i["rounds"]) <= self.derived:
                i.update(words=i["words"] + "*", ref=True)
        if any(i.get("ref") for i in self.items):
            self.tt.append("* Размеры для справок.")
        ids = {}
        for i in self.items:
            ids[i["id"]] = ids.get(i["id"], 0) + 1
            if ids[i["id"]] > 1:
                i["id"] += "#%d" % ids[i["id"]]
        covered = {f for i in self.items for f in (self.cells[i["group"]].every(i["faces"]) if "group" in i else i["faces"])}
        return {"items": [i for i in self.items if i["kind"] != "said"], "tt": [{"text": t, "group": "dims"} for t in dict.fromkeys(self.tt)],
                "covered": sorted(covered), "notes": list(dict.fromkeys(self.notes)), "faults": self.faults,
                "names": list(self.names), "cells": [row for o in self.cells for row in o.stands]}


class _Cell(_Plan):
    def __init__(self, whole, n):
        g = self.group = whole.part["groups"][n]
        self.n, self.whole, self.part, self.size, self.cells = n, whole, g["part"], g["part"]["size"], []
        self.names = [v for v in whole.names if milled.VIEWS[v][2][0] == g["axis"]]
        self.lines = {v: milled.turned_lines(g, v, whole.lines[v], self.size) for v in self.names}
        self.items, self.tt, self.faults, self.notes = [], whole.tt, [], []
        self.chain, self.derived, self.depths, self.turns, self.rows_of_gaps = 0, set(), [], [], []
        self.times, self.common, self.stands = len(g["faces"]), (), []
        way = round(g["turns"][g["rep"]] / 90) % 4
        self.out, self.side = patterns.plane(g["axis"])[way % 2], 1 if way < 2 else -1

    def every(self, faces):
        own = [n for n, same in enumerate(self.group["faces"][self.group["rep"]]) if set(same) & set(faces)]
        return [i for row in self.group["faces"] for n in own for i in row[n]]

    def told(self, faces):
        return self.whole.told(faces)

    def stand(self):
        g, a = self.group, self.out
        self.at = self.middle(a, milled.places(self.part)[a])
        for v in self.names:
            if not milled.group_seen(g, v, self.lines[v]):
                continue
            spots = [self.spot(v, [x if k == a else y if k == b else None for k in range(3)]) for a, b in (patterns.plane(g["axis"]),)
                     for x, y in self.corners(a, b)]
            box = [min(p[0] for p in spots), min(p[1] for p in spots), max(p[0] for p in spots), max(p[1] for p in spots)]
            c = self.spot(v, g["c"])
            n = milled.level(v, self.out)
            self.stands.append({"group": self.n, "view": v, "c": c, "turn": milled.back(g, v), "box": box, "times": self.times,
                                "middle": self.spot(v, [self.at if k == self.out else x for k, x in enumerate(g["c"])]),
                                "angles": sorted(self.turned(v, g, a) for a in g["turns"]), "span": sorted(abs(e - c[n]) for e in (box[n], box[n + 2]))})

    def corners(self, a, b):
        out = [(p["box"][a][m], p["box"][b][n]) for p in self.part["planes"] for m in (0, 1) for n in (0, 1)]
        out += [(s[e][a], s[e][b]) for s in self.part["slants"] for e in "pq" if None not in (s[e][a], s[e][b])]
        rows = [(h["c"], self.entry(h)) for h in self.part["holes"]] + [(c, s["r"]) for s in self.part["slots"] for c in s["c"]]
        rows += [(r["c"], r["r"]) for r in self.part["rounds"] if r["kind"] != "fillet"]
        return out + [(c[a] + m * r, c[b] + n * r) for c, r in rows for m in (-1, 1) for n in (-1, 1)]

    def mirrored(self, a, p, q):
        planes, holes = self.part["planes"], self.part["holes"]
        b = next(k for k in patterns.plane(self.group["axis"]) if k != a)
        walls = lambda row, way: sorted(tuple(planes[m[1]]["box"][b]) for m in row["marks"] if m[0] == "plane" and planes[m[1]]["way"] == way)
        drilled = lambda row: sorted((round(holes[m[1]]["c"][b], 2), round(self.entry(holes[m[1]]), 2)) for m in row["marks"] if m[0] == "hole")
        ends = lambda row: sorted((m[0], round((self.part["slots"][m[1]] if m[0] == "slot" else self.part["rounds"][m[1]])["r"], 2)) for m in row["marks"] if m[0] in ("slot", "round"))
        return walls(p, 1) == walls(q, -1) and walls(p, -1) == walls(q, 1) and drilled(p) == drilled(q) and ends(p) == ends(q)

    def middle(self, a, rows):
        c, best = self.group["c"][a], []
        for n, p in enumerate(rows):
            for q in rows[n + 1:]:
                if self.mirrored(a, p, q):
                    best.append((p["at"] + q["at"]) / 2)
        count = lambda m: sum(abs(m - o) < NEAR for o in best)
        if best:
            return max(best, key=lambda m: (count(m), -_rough(2 * abs(m - c)), -abs(m - c)))
        kinds = {"hole": 0, "slot": 0, "round": 1}
        return min(rows, key=lambda r: (min(kinds.get(m[0], 2) for m in r["marks"]), _rough(2 * abs(r["at"] - c)), abs(r["at"] - c)))["at"]

    def sizes(self):
        spots, placed = milled.places(self.part), {n for g in self.groups for n in g["circle"]}
        for a in patterns.plane(self.group["axis"]):
            rows = [{"at": r["at"], "marks": own} for r in spots[a] for own in (
                [m for m in r["marks"] if not (m[0] == "hole" and (m[1] in self.twins or m[1] in placed))],) if own]
            if a == self.out:
                self.circle_of_all(abs(self.at - self.group["c"][a]))
            self.centred(a, rows, self.at if a == self.out else self.group["c"][a])

    def circle_of_all(self, r):
        g = self.group
        for row in self.stands[:1]:
            self.items.append({"id": "circle", "kind": "circle", "view": row["view"], "c": row["c"], "r": r, "angles": row["angles"], "part": not g["even"], "also": [],
                               "words": ("Ø" + number(2 * r)) if g["even"] else "R" + number(r), "size": 2 * r if g["even"] else r, "faces": [], "all": True})
            before = len(self.items)
            self.stepped("group", row["view"], [(row["c"], row["angles"])], g["step"], g["even"], row["span"][1], row["span"][0],
                         any(abs(patterns.askew(a)) < EVEN for a in row["angles"]))
            for i in self.items[before:]:
                i["all"] = True

    def centred(self, a, rows, at):
        b = next(k for k in patterns.plane(self.group["axis"]) if k != a)
        reach = [min(p[1] for p in self.corners(a, b)), max(p[1] for p in self.corners(a, b))]
        if not any(abs(r["at"] - at) < NEAR for r in rows):
            rows = sorted(rows + [{"at": at, "marks": []}], key=lambda r: r["at"])
        middle = next(n for n, r in enumerate(rows) if abs(r["at"] - at) < NEAR)
        rows[middle] = dict(rows[middle], marks=rows[middle]["marks"] + [("middle", a)])
        shown = {}
        for v in self.names:
            ends = sorted(self.spot(v, [e if k == b else None for k in range(3)])[1 - milled.level(v, a)] for e in reach)
            shown[v] = [[(m, s) for m in row["marks"] for s in ([ends] if m[0] == "middle" else self.seen(v, a, row["at"], m),) if s] for row in rows]
        for n, row in enumerate(rows):
            d = row["at"] - at
            if n == middle:
                continue
            m = next((m for m, o in enumerate(rows) if m != middle and abs(o["at"] - at + d) < NEAR), None)
            if m is not None and m < n:
                continue
            i, j = sorted((n, middle if m is None else m))
            view = next((v for v in self.names if shown[v][i] and shown[v][j]), None)
            if view is None:
                self.faults.append("размер %s не с чего поставить: этого места не видно ни на одном виде" % number(rows[j]["at"] - rows[i]["at"]))
                continue
            own = [[k for k, _s in shown[view][e]] for e in (i, j)]
            both = [{k[0] for k in e} for e in own]
            alike = both[0] & both[1] - {"middle"} if m is not None else set()
            own = [[k for k in e if k[0] in alike] or e for e in own]
            self.chain += 1
            self.items.append(dict(self.one(a, view, rows, shown[view], [(i, j, view, *own)], False), mid=any(k[0] == "middle" for e in own for k in e)))

    def run(self):
        self.common = self.whole.common
        self.holes()
        self.circles()
        self.sizes()
        self.records()
        self.slots()
        self.arcs()
        self.slants()
        return [dict(i, group=self.n, id="group:%d:%s" % (self.n, i["id"])) for i in self.items]


def plan(part, names):
    with rounding() as lost:
        said = _Plan(part, names).run()
    said["warnings"] = rounded(lost, [i["words"] for i in said["items"]] + [t["text"] for t in said["tt"]])
    return said
