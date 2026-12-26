# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What has to be said about a round part (turned.py), every size once."""
import math
import re
from contextlib import contextmanager
from contextvars import ContextVar

from ..eskd.eskd_pdf import num
from . import turned

NEAR = turned.NEAR
AXES = (0.0, 90.0, 180.0, 270.0)


def figure(v):
    n = next((n for n in range(2) if abs(round(v, n) - v) < 1e-4), 2)
    return num(round(v, n), n)


def exact(v):
    return abs(round(v, 2) - v) < 1e-4


_lost = ContextVar("what is written -> what the model has", default=None)


def number(v):
    words = figure(v)
    if not exact(v):
        _instead(words, num(round(v, 4), 4))
    return words


def _instead(words, true):
    lost = _lost.get()
    if lost is not None:
        lost[words] = true


@contextmanager
def rounding():
    token = _lost.set({})
    try:
        yield _lost.get()
    finally:
        _lost.reset(token)


def rounded(lost, said):
    text = " ".join(said)
    rows = ["%s → %s" % (true, words) for words, true in lost.items() if re.search(r"(?<![\d,])%s(?![\d,])" % re.escape(words), text)]
    return ["Размеры модели не круглые, на листе они округлены: %s." % ", ".join(rows)] if rows else []


def degrees(v):
    whole = round(v * 60)
    return "%d°" % (whole // 60) + ("%02d′" % (whole % 60) if whole % 60 else "")


def _same(a, b):
    return abs(a[0] - b[0]) < NEAR and abs(a[1] - b[1]) < NEAR


def _beside(profile, s, end):
    return [o for o in profile if o is not s and (_same(o["p"], end) or _same(o["q"], end))]


def _way(s):
    dx, dr = s["q"][0] - s["p"][0], s["q"][1] - s["p"][1]
    size = math.hypot(dx, dr) or 1.0
    return dx / size, dr / size


def _is_chamfer(profile, s):
    if s["kind"] != "cone":
        return False
    dx, dr = abs(s["q"][0] - s["p"][0]), abs(s["q"][1] - s["p"][1])
    small, large = sorted((dx, dr))
    if small > max(1.0, 0.2 * max(s["p"][1], s["q"][1])) + NEAR or large > 4 * small:
        return False
    kinds = [{o["kind"] for o in _beside(profile, s, e)} for e in (s["p"], s["q"])]
    return any("plane" in a and b for a, b in (kinds, kinds[::-1]))


def _is_fillet(profile, s):
    if s["kind"] != "arc":
        return False
    (cx, cr), r = s["c"], s["r"]
    for e in (s["p"], s["q"]):
        out = ((e[0] - cx) / r, (e[1] - cr) / r)
        beside = _beside(profile, s, e)
        if not beside:
            return False
        for o in beside:
            if o["kind"] == "arc":
                w = ((e[0] - o["c"][0]) / o["r"], (e[1] - o["c"][1]) / o["r"])
                if abs(w[0] * out[1] - w[1] * out[0]) > 1e-4:
                    return False
            else:
                w = _way(o)
                if abs(w[0] * out[0] + w[1] * out[1]) > 1e-4:
                    return False
    return True


def _is_tip(profile, s):
    return s["kind"] == "cone" and s["inner"] and min(s["p"][1], s["q"][1]) < NEAR


def _one_surface(profile, a, b):
    x0, x1 = a["q"][0], b["p"][0]
    if x1 - x0 > max(6.0, 0.6 * a["p"][1]):
        return False
    r = a["p"][1] + (-0.01 if a["inner"] else 0.01)
    return not any(turned.solid(profile, x0 + (x1 - x0) * k, r) for k in (0.02, 0.35, 0.65, 0.98))


def _diameters(profile, length):
    rows = []
    for s in sorted((s for s in profile if s["kind"] == "cyl"), key=lambda s: s["p"][0]):
        old = next((o for o in rows if o["inner"] == s["inner"] and abs(o["p"][1] - s["p"][1]) < NEAR
                    and repr(o.get("thread")) == repr(s.get("thread")) and _one_surface(profile, o, s)), None)
        if old is not None:
            old["q"] = s["q"]
            old["faces"] = old["faces"] + s["faces"]
        else:
            rows.append(dict(s))
    if _even(profile, length):
        for s in list(rows):
            twin = next((o for o in rows if o["p"][0] > length / 2 and o["inner"] == s["inner"] and _same(o["p"], [length - s["q"][0], s["q"][1]])
                         and _same(o["q"], [length - s["p"][0], s["p"][1]])), None)
            if twin is not None and s["q"][0] < length / 2:
                s["faces"] = s["faces"] + twin["faces"]
                rows.remove(twin)
    return [_diameter(profile, s) for s in rows]


def _even(profile, length):
    turn = lambda e: [length - e[0], e[1]]
    return all(any(o["kind"] == s["kind"] and o["inner"] == s["inner"] and repr(o.get("thread")) == repr(s.get("thread")) and (
        _same(o["p"], turn(s["p"])) and _same(o["q"], turn(s["q"])) or _same(o["p"], turn(s["q"])) and _same(o["q"], turn(s["p"])))
        for o in profile) for s in profile)


def _diameter(profile, s):
    r, x0, x1 = s["p"][1], s["p"][0], s["q"][0]
    beside = r + (-0.01 if s["inner"] else 0.01)
    ways = {}
    if turned.free(profile, x0, beside, -1):
        ways["left"] = x0
    if turned.free(profile, x1, beside, 1):
        ways["right"] = x1
    thread = s.get("thread")
    words = "Ø" + number(2 * r)
    if thread and not thread.get("inferred"):
        words = thread_words(thread)
    return {"id": "dia:%d" % min(s["faces"]), "kind": "dia", "view": "main", "words": words, "faces": list(s["faces"]), "r": r,
            "size": None if words[0] != "Ø" else 2 * r, "x": [x0, x1], "inner": s["inner"], "ways": ways}


def thread_words(thread):
    return thread["size"].replace(".", ",") + ("×" + number(thread["pitch"]) if thread["fine"] else "") + ("-" + thread["cls"] if thread["cls"] else "")


class _Stop:
    def __init__(self, x):
        self.x = x
        self.marks = []

    def of(self, zone):
        return [m for m in self.marks if zone in m["zone"]]


def _zone(profile, x, r, length):
    if x < NEAR or x > length - NEAR:
        return ("outer", "inner")
    for beside in (x - 1e-3, x + 1e-3):
        if any(a > r + 0.01 for a in turned.radii(profile, beside)):
            return ("inner",)
    return ("outer",)


def _line(s):
    return s["p"], {"plane": (0.0, 1.0), "cyl": (1.0, 0.0)}.get(s["kind"]) or _way(s)


def _meet(a, b):
    (p, u), (q, v) = _line(a), _line(b)
    size = u[0] * v[1] - u[1] * v[0]
    if abs(size) < 1e-6:
        return None
    t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / size
    return [round(p[0] + u[0] * t, 5), round(p[1] + u[1] * t, 5)]


def sharp(profile, small=None):
    small = _small(profile) if small is None else small
    rows = {id(s): dict(s) for s in profile if id(s) not in small}
    for s in profile:
        if id(s) not in small:
            continue
        ends = [next((o for o in _beside(profile, s, e) if id(o) not in small and o["kind"] != "arc"), None) for e in (s["p"], s["q"])]
        if None in ends or not any(o["kind"] == "plane" for o in ends):
            continue
        corner = _meet(*ends)
        for o, e in zip(ends, (s["p"], s["q"])) if corner else ():
            row = rows[id(o)]
            row["p" if _same(o["p"], e) else "q"] = corner
    return list(rows.values())


def _grooves(profile):
    out = set()
    planes = [s for s in profile if s["kind"] == "plane"]
    for a in planes:
        for b in planes:
            d = b["p"][0] - a["p"][0]
            lo, hi = max(a["p"][1], b["p"][1]), min(a["q"][1], b["q"][1])
            if a["way"] == 1 and b["way"] == -1 and 0 < d <= max(6.0, 0.6 * hi) and hi - lo > NEAR and not any(
                    turned.solid(profile, a["p"][0] + d * t, (lo + hi) / 2) for t in (0.02, 0.5, 0.98)):
                out |= {id(a), id(b)}
    return out


def _stops(part, small):
    profile, length = part["profile"], part["length"]
    corners, grooves, out = sharp(profile, small), _grooves(profile), []

    def add(x, r, way, faces, ring=None, groove=False):
        stop = next((s for s in out if abs(s.x - x) < 1e-3), None)
        if stop is None:
            stop = _Stop(x)
            out.append(stop)
        stop.marks.append({"r": r, "zone": _zone(profile, x, r, length), "way": way, "faces": faces, "ring": ring, "groove": groove})
    for s in profile:
        if s["kind"] == "plane":
            add(s["p"][0], s["q"][1], s["way"], s["faces"], [s["p"][1], s["q"][1]], id(s) in grooves)
    for s in corners:
        if s["kind"] in ("cone", "arc"):
            for e in (s["p"], s["q"]):
                if e[1] > NEAR and not any(o["kind"] == "plane" for o in _beside(corners, s, e)):
                    add(e[0], e[1], 0, s["faces"])
                elif e[1] <= NEAR and not s["inner"]:
                    add(e[0], 0.0, 0, s["faces"])
    ends = sorted(s.x for s in out)
    for s in profile:
        own = turned.borders(s.get("thread"), s["p"][0], s["q"][0])
        for x, n in own:
            start = s["thread"]["x"][1 - n] if len(own) > 1 else next(
                (e for e in (ends[::-1] if n else ends) if (e - s["pq"[1 - n]][0]) * (1 if n else -1) < NEAR), x)
            add(x, s["thread"]["nominal"] / 2 if s["inner"] else s["p"][1], 0, [])
            next(o for o in out if abs(o.x - x) < 1e-3).marks[-1]["thread"] = start
    return sorted(out, key=lambda s: s.x)


def _thick(profile, a, b, m, n):
    if not m["ring"] or not n["ring"]:
        return False
    lo, hi = max(m["ring"][0], n["ring"][0]), min(m["ring"][1], n["ring"][1])
    return hi - lo > NEAR and all(turned.solid(profile, a.x + (b.x - a.x) * t, (lo + hi) / 2) for t in (0.02, 0.25, 0.5, 0.75, 0.98))


def _weight(profile, a, b, length, beside):
    d = b.x - a.x
    best = (3.0, "inner")
    first, last = a.x < NEAR, b.x > length - NEAR
    for zone in ("outer", "inner"):
        for m in a.of(zone):
            for n in b.of(zone):
                ways = (m["way"], n["way"])
                if "thread" in m or "thread" in n:
                    w = 0.1 if abs(m.get("thread", -1.0) - b.x) < NEAR or abs(n.get("thread", -1.0) - a.x) < NEAR else 2.5
                elif ways == (1, -1):
                    w = 0.2 if d < max(8.0, 0.2 * length) else 1.0
                elif ways == (-1, 1) and not (first and last) and _thick(profile, a, b, m, n) and (
                        d <= min(m["r"], n["r"]) or zone == "outer" and (first or last)):
                    w = 0.3 if zone == "outer" and d <= min(m["r"], n["r"]) else 0.55
                elif m["groove"] or n["groove"]:
                    w = 0.75 if first or last else 1.5
                elif first and ways[1] == -1 or last and ways[0] == 1:
                    w = 0.5
                elif first or last:
                    w = 1.0
                else:
                    w = 0.65 if beside else 1.2
                best = min(best, (w, zone))
    more = max(0, len((figure(d) + ",").split(",")[1]) - 1)
    return best[0] + 0.3 * d / length + 0.2 * more, best[1]


def _lengths(part, small):
    stops, length = _stops(part, small), part["length"]
    pairs = sorted(((-1.0, "outer") if a is stops[0] and b is stops[-1] else _weight(part["profile"], a, b, length, m == n + 1)) + (n, m)
                   for n, a in enumerate(stops) for m, b in enumerate(stops) if m > n)
    tree, out = list(range(len(stops))), []

    def root(n):
        while tree[n] != n:
            n = tree[n]
        return n
    for _w, zone, n, m in pairs:
        if root(n) == root(m):
            continue
        tree[root(n)] = root(m)
        a, b = stops[n], stops[m]
        ends = [[s.x, max(k["r"] for k in s.of(zone) or s.marks)] for s in (a, b)]
        out.append({"id": "len:%s:%s" % (figure(a.x), figure(b.x)), "kind": "len", "view": "main", "words": number(b.x - a.x),
                    "size": b.x - a.x, "p": ends[0], "q": ends[1], "zone": zone, "whole": n == 0 and m == len(stops) - 1,
                    "faces": sorted({i for s in (a, b) for k in s.marks for i in k["faces"]})})
    return out


def _slope(s):
    return round(math.degrees(math.atan2(abs(s["q"][1] - s["p"][1]), abs(s["q"][0] - s["p"][0]))), 2)


def _half(angle):
    return angle if abs(angle * 2 - round(angle * 2)) <= 0.02 else float(round(angle))


def legs(s):
    leg, true = round(abs(s["q"][0] - s["p"][0]), 4), _slope(s)
    angle = _half(true)
    if abs(angle - true) > 0.02:
        _instead(degrees(angle), num(true, 2) + "°")
    if not exact(leg):
        _instead(figure(leg), num(leg, 4))
    return leg if exact(leg) else round(leg, 2), angle


def chamfer_words(legs):
    return "%s×%s" % (number(legs[0]), degrees(legs[1]))


def _often(rows, least):
    count = {}
    for key, times in rows:
        count[key] = count.get(key, 0) + times
    if not count:
        return None
    key = max(count, key=lambda k: (count[k], k))
    return key if count[key] >= least and count[key] >= 0.5 * sum(count.values()) else None


def _hole_chamfers(group):
    out = []
    for s in {id(s): s for s in (group["segs"][0], group["segs"][-1])}.values():
        d = 2 * min(s["p"][1], s["q"][1])
        if s["kind"] == "cone" and d > NEAR:
            leg, angle = legs(s)
            if abs(s["q"][1] - s["p"][1]) <= max(0.5, 0.25 * d) + 1e-6 and leg <= max(0.5, 0.5 * d) + 1e-6:
                out.append((s, (leg, angle)))
    return out


def _times(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def _chamfers(part):
    profile = part["profile"]
    rows = [(s, legs(s)) for s in profile if _is_chamfer(profile, s)]
    inside = [(g, _hole_chamfers(g)) for g in part["holes"] + part["radials"]]
    common = _often([(k, 1) for _s, k in rows] + [(k, len(g["angles"]) * len(g.get("xs", (0,)))) for g, found in inside for _s, k in found], 4)
    items, tt = [], []
    covered = [i for s, _k in rows for i in s["faces"]]
    if common:
        tt.append("Неуказанные фаски %s." % chamfer_words(common))
    for key in dict.fromkeys(k for _s, k in rows if k != common):
        same = [s for s, k in rows if k == key]
        words = chamfer_words(key)
        if len(same) > 1:
            words = "%d %s %s" % (len(same), _times(len(same), "фаска", "фаски", "фасок"), words)
        items.append({"id": "chamfer:%d" % min(same[0]["faces"]), "kind": "chamfer", "view": "main", "words": words, "leg": key[0],
                      "angle": key[1], "times": len(same), "faces": [i for s in same for i in s["faces"]],
                      "places": [{"p": s["p"], "q": s["q"], "inner": s["inner"]} for s in same]})
    return items, tt, common, covered


def _radii(part):
    profile = part["profile"]
    rows = [s for s in profile if s["kind"] == "arc" and _is_fillet(profile, s)]
    common = _often([(round(s["r"], 4), 1) for s in rows], 2)
    tt = ["Неуказанные радиусы %s мм." % number(common)] if common else []
    items = []
    for s in profile:
        if s["kind"] != "arc" or s in rows and round(s["r"], 4) == common:
            continue
        ball = s["c"][1] < NEAR and s["r"] > 0
        items.append({"id": "radius:%d" % min(s["faces"]), "kind": "radius", "view": "main", "c": s["c"], "r": s["r"], "a": s["a"],
                      "words": ("Сфера R" if ball else "R") + number(s["r"]), "faces": s["faces"], "inner": s["inner"]})
    return items, tt, [i for s in rows for i in s["faces"]]


def hole_words(group, common=None, side=None):
    segs, common = group["segs"], tuple(common) if common else None
    side = side or next(iter(turned.made_from(segs, group["open"], group.get("thread"))), -1)

    rows = [(s, s["p"], s["q"]) for s in segs] if side < 0 else [(s, s["q"], s["p"]) for s in segs[::-1]]
    r = min(s["p"][1] for s in segs if s["kind"] == "cyl")
    core = [n for n, (s, a, _b) in enumerate(rows) if s["kind"] == "cyl" and abs(a[1] - r) < 5e-4]
    mouth, back, through = rows[0][1][0], rows[-1][2][0], all(group["open"])
    depth = abs(rows[core[-1]][2][0] - mouth)
    small = {id(s): k for s, k in _hole_chamfers(group)}

    def steps(rows, face):
        out = []
        for (s, a, b), (_s, begin, _b) in zip(rows, rows[1:]):
            if s["kind"] == "cyl":
                out.append("Ø%s×%s" % (number(2 * a[1]), number(max(abs(b[0] - face), abs(begin[0] - face)))))
            elif id(s) in small:
                out += [chamfer_words(small[id(s)])] if small[id(s)] != common else []
            else:
                true = 2 * _slope(s)
                if abs(_half(true) - true) > 0.02:
                    _instead(degrees(_half(true)), num(true, 2) + "°")
                out.append("Ø%s×%s" % (number(2 * max(a[1], b[1])), degrees(_half(true))))
        return out
    near = steps(rows[:core[0] + 1], mouth)
    far = steps([(s, b, a) for s, a, b in rows[:core[-1] - 1 if core[-1] else None:-1]], back) if through else []
    thread, notes = group.get("thread"), []
    if thread and not thread.get("inferred"):
        words, reach = thread_words(thread), depth
        if thread.get("x"):
            reach = min(depth, abs(thread["x"][1 if side < 0 else 0] - mouth))
        if reach < depth - 1e-3:
            words += "×%s-%s" % (number(reach), number(depth))
        elif not through:
            words += "×" + number(depth)
    else:
        words = "Ø" + number(2 * r) + ("" if through else "×" + number(depth))
        if thread:
            notes.append("Отверстия Ø%s: сверло под резьбу %s, но в модели резьба не задана." % (number(2 * r), thread["size"].replace(".", ",")))
    if near and near == far:
        return "/".join([words, *near]) + " с двух сторон", notes
    return "/".join([words, *near]) + (", с обратной стороны " + "/".join(far) if far else ""), notes


def _holes(part, common):
    groups = part["holes"]
    items, notes = [], []
    circles = {}
    for n, g in enumerate(groups):
        view = "left" if g["seen"][0] or not g["seen"][1] else "right"
        turn = (lambda a: a) if view == "left" else (lambda a: (180 - a) % 360)
        angles = [turn(a) for a in g["angles"]]
        at = [[g["r"] * math.cos(math.radians(a)), g["r"] * math.sin(math.radians(a))] for a in angles]
        words, more = hole_words(g, common)
        notes += more
        times = len(angles)
        half = min(s["p"][1] for s in g["segs"] if s["kind"] == "cyl")
        near = g["segs"][0] if view == "left" else g["segs"][-1]
        items.append({"id": "holes:%d" % n, "kind": "holes", "view": view, "group": n, "times": times, "at": at,
                      "r": half, "edge": max(near["p"][1], near["q"][1]),
                      "words": ("%d отв. " % times if times > 1 else "") + words, "faces": g["faces"]})
        off = min(angles, key=lambda a: abs((a + 45) % 90 - 45))
        turnby = (off + 45) % 90 - 45
        if times == 1 and abs(turnby) < turned.EVEN:
            items.append({"id": "offset:%d" % n, "kind": "offset", "view": view, "at": at[0], "words": number(g["r"]),
                          "size": g["r"], "faces": []})
            continue
        circles.setdefault((view, round(g["r"], 3)), []).append(n)
        if abs(turnby) > turned.EVEN:
            axis = off - turnby
            a, b = sorted((axis, off))
            items.append({"id": "angle:%d" % n, "kind": "angle", "view": view, "r": g["r"], "from": a, "to": b, "group": n,
                          "words": degrees(abs(turnby)), "faces": []})
    for (view, r), own in circles.items():
        items.append({"id": "circle:%s" % own[0], "kind": "circle", "view": view, "r": groups[own[0]]["r"], "groups": own,
                      "words": "Ø" + number(2 * groups[own[0]]["r"]), "size": 2 * groups[own[0]]["r"], "faces": []})
    return items, list(dict.fromkeys(notes))


LETTERS = "АБВГДЕЖИКЛМНПРСТУФ"


def _turned(angle, along, across):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return [round(along * c - across * s, 5) + 0.0, round(along * s + across * c, 5) + 0.0]


def _length(a, ra, b, rb, side=0):
    (a, ra), (b, rb) = sorted(((a, ra), (b, rb)))
    return {"id": "len:%s:%s" % (figure(a), figure(b)), "kind": "len", "view": "main", "words": number(b - a), "size": b - a,
            "p": [a, ra], "q": [b, rb], "zone": "inner", "whole": False, "faces": [], "side": side}


def _where(part, f, stops):
    (x0, x1), items = f["x"], []
    hollow = part["views"]["main"]["cut"] is not None
    rim = f["r"] if hollow else 0.0 if f["kind"] == "key" else math.sqrt(f["r"] ** 2 - f["h"] ** 2)

    if f["ends"] == ["open", "open"]:
        return items
    items.append(_length(x0, rim, x1, rim))
    if "open" not in f["ends"]:
        end, stop = min(((e, s) for e in (x0, x1) for s in stops if s.of("outer") and abs(s.x - e) > 1e-3 and not x0 < s.x < x1),
                        key=lambda p: (abs(p[0] - p[1].x) + (0 if p[1].marks[0]["way"] else 0.1), p[0]))
        items.append(_length(end, rim, stop.x, max(m["r"] for m in stop.marks)))
    return items


def side(g, angle, main):
    apart = lambda a, b: abs((a - b + 180) % 360 - 180) < turned.EVEN
    ways = [angle] + ([angle + 180] if g["whole"] else [])
    if main["cut"]:
        return next((s for a, s in zip(main["cut"], (1, -1)) if any(apart(w, a) for w in ways)), None)
    return 0 if any(apart(w, 0.0) for w in ways) else None


def _spot(g, x, y, c, s):
    turn = lambda far, r: [x + far * c - r * s, y + far * s + r * c]
    walls = [turn(e["p"][0], w * e["p"][1]) + turn(e["q"][0], w * e["q"][1]) for e in g["segs"] if e["kind"] == "cyl" for w in (1, -1)]
    return {"at": turn(g["segs"][-1]["q"][0], 0.0), "way": [c, s], "walls": walls}


def _radials(part, common, stops):
    items, notes, main = [], [], part["views"]["main"]
    for n, g in enumerate(part["radials"]):
        words, more = hole_words(g, common)
        notes += more
        cut = next((name for name, v in part["views"].items() if n in v.get("radials", ())), None)
        seen = [(a, way) for a in g["angles"] for way in (side(g, a, main),) if way is not None]
        r = min(s["p"][1] for s in g["segs"] if s["kind"] == "cyl")
        spots, view = [], cut or "main"
        if view == "main":
            for _a, way in seen:
                spots += [_spot(g, x, 0.0, 0.0, way) if way else {"at": [x, 0.0], "r": r} for x in g["xs"]]
        else:
            spots = [_spot(g, 0.0, 0.0, math.cos(math.radians(a)), math.sin(math.radians(a))) for a in g["angles"]]
        times = len(g["xs"]) * len(g["angles"])

        same = next((i for i in items if i["kind"] == "radial" and i["hole"] == words and i["view"] == view
                     and part["radials"][i["groups"][0]]["xs"] == g["xs"]), None)
        if same:
            times += same["times"]
            same.update(groups=same["groups"] + [n], times=times, spots=same["spots"] + spots, faces=same["faces"] + g["faces"])
        else:
            same = {"id": "radial:%d" % n, "kind": "radial", "view": view, "groups": [n], "times": times, "spots": spots, "r": r,
                    "hole": words, "faces": g["faces"]}
            items.append(same)
        same["words"] = ("%d отв. " % times if times > 1 else "") + words

        far = g["segs"][-1]["q"][0]
        above = seen[0][1] if seen else 0
        rim = far if above or not seen else 0.0
        first, last = g["xs"][0], g["xs"][-1]
        stop, x = min(((s, e) for s in stops if s.of("outer") for e in (first, last)), key=lambda p: (
            abs(p[0].x - p[1]) + (0 if p[0].marks[0]["way"] else 0.1) + (0.5 if any(m["groove"] for m in p[0].marks) else 0), p[1]))
        items.append(_length(x, rim, stop.x, max(m["r"] for m in stop.marks), above))
        items += [_length(a, rim, b, rim, above) for a, b in zip(g["xs"], g["xs"][1:])]
        for a in g["angles"][:1] if cut else ():
            by = (a + 45) % 90 - 45
            if abs(by) > turned.EVEN:
                items.append({"id": "angle:r%d" % n, "kind": "angle", "view": cut, "r": far, "from": min(a, a - by), "to": max(a, a - by),
                              "words": degrees(abs(by)), "faces": []})
    return items, notes


def _hidden(part, f):
    cut = part["views"]["main"]["cut"]
    apart = lambda b: abs((f["angle"] - b + 180) % 360 - 180)
    return min(apart(b) for b in cut) > turned.EVEN if cut else apart(0.0) > 90 + turned.EVEN


def _cuts(part, stops):
    items, cuts = [], part["cuts"]
    names = [name for name in part["views"] if name.startswith("cut")]
    for n, f in enumerate(cuts):
        view = next((name for name in names if n in part["views"][name]["features"]), "left")
        angle, r, h = f["angle"], f["r"], f["h"]
        twin = next((m for m, o in enumerate(cuts) if m != n and f["kind"] == o["kind"] == "flat" and o["x"] == f["x"]
                     and abs(o["h"] - h) < NEAR and abs(abs(o["angle"] - angle) - 180) < turned.EVEN), None)
        if twin is not None and twin < n:
            continue
        if f["kind"] != "slot":
            items += _where(part, f, stops)
        if f["kind"] in ("key", "slot"):
            half = f["b"] / 2
            mouth = math.sqrt(r * r - half * half)
            across = abs(math.sin(math.radians(angle))) > 0.5
            items.append({"id": "size:%d:b" % n, "kind": "size", "view": view, "words": number(f["b"]), "size": f["b"], "level": across, "cut": n,
                          "p": _turned(angle, h if f["kind"] == "slot" else mouth, -half),
                          "q": _turned(angle, h if f["kind"] == "slot" else mouth, half), "faces": f["faces"], "out": angle})
            items.append({"id": "size:%d:h" % n, "kind": "size", "view": view, "words": number(r + h), "size": r + h, "level": not across, "cut": n,
                          "p": _turned(angle, -r, 0.0), "q": _turned(angle, h, half), "faces": f["faces"]})
            continue
        level = abs(math.cos(math.radians(angle))) > 0.5
        rim = math.sqrt(r * r - h * h)
        far = h if twin is not None else r
        items.append({"id": "size:%d:h" % n, "kind": "size", "view": view, "words": number(h + far), "size": h + far, "level": level, "cut": n,
                      "p": _turned(angle, -far, rim if twin is not None else 0.0), "q": _turned(angle, h, rim),
                      "faces": f["faces"] + (cuts[twin]["faces"] if twin is not None else [])})
    for name, letter in zip(names, LETTERS):
        own = [cuts[n] for n in part["views"][name]["features"]]
        inset = [f["b"] / 2 if "b" in f else 0.0 for f in own]
        span = [max((f["x"][0] + d for f, d in zip(own, inset)), default=0.0), min((f["x"][1] - d for f, d in zip(own, inset)), default=0.0)]
        if part["views"][name]["radials"]:
            span = [part["views"][name]["x"]] * 2
        items.append({"id": "section:" + name, "kind": "section", "view": "main", "words": letter, "x": span, "cut": name, "faces": []})
        items.append({"id": "title:" + name, "kind": "title", "view": name, "words": "%s–%s" % (letter, letter), "faces": []})
    return items


def _tapers(part, small):
    profile, corners, out = part["profile"], sharp(part["profile"], small), []
    for s in corners:
        if s["kind"] != "cone":
            continue
        for e, end in ((s["p"], 0), (s["q"], 1)):
            if e[1] < NEAR or any(o["kind"] == "cyl" for o in _beside(corners, s, e)):
                continue
            if any(abs(k["r"] - e[1]) < NEAR and abs(k["x"][0] - e[0]) < NEAR for k in out):
                continue
            row = _diameter(profile, dict(s, p=e, q=e))
            out.append(dict(row, id="dia:%d:%d" % (min(s["faces"]), end), edge=True))
    return out


def _small(profile):
    return {id(s) for s in profile if _is_chamfer(profile, s) or _is_fillet(profile, s) or _is_tip(profile, s) and any(
        o["kind"] == "cyl" for e in (s["p"], s["q"]) for o in _beside(profile, s, e))}


def plan(part):
    with rounding() as lost:
        said = _plan(part)
    said["warnings"] = rounded(lost, [i["words"] for i in said["items"]] + [t["text"] for t in said["tt"]])
    return said


def _plan(part):
    profile = part["profile"]
    small = _small(profile)
    items = _diameters(profile, part["length"]) + _tapers(part, small)

    tips = [s for s in profile if _is_tip(profile, s) and id(s) in small]
    items += _lengths(dict(part, profile=profile), small - {id(s) for s in tips})
    chamfers, tt, common, chamfered = _chamfers(part)
    radii, more, blended = _radii(part)
    holes, notes = _holes(part, common)
    stops = _stops(part, small)
    across, more_notes = _radials(part, common, stops)
    items += chamfers + radii + holes + _cuts(part, stops) + across
    items = list({(i["view"], i["id"]): i for i in reversed(items)}.values())[::-1]
    notes = list(dict.fromkeys(notes + more_notes))
    named = {i for it in items for i in it["faces"]} | set(chamfered) | set(blended) | {i for s in tips for i in s["faces"]}
    every = {i for row in (profile, part["holes"], part["cuts"], part["radials"]) for s in row for i in s["faces"]}

    same = lambda a, b: a["kind"] == b["kind"] == "flat" and a["x"] == b["x"] and abs(a["h"] - b["h"]) < NEAR
    unseen = [f for f in part["cuts"] if f["kind"] != "slot" and f["ends"] != ["open", "open"]
              and all(_hidden(part, o) for o in part["cuts"] if o is f or same(o, f))]
    faults = ["%s не видно на главном виде, а размеры длины показаны на нём" % ("Паз шириной %s" % number(f["b"]) if "b" in f else "Лыску")
              for f in unseen]
    return {"items": items, "tt": [{"text": t, "group": "dims"} for t in more + tt], "common": common, "notes": notes, "faults": faults,
            "left": sorted(every - named)}
