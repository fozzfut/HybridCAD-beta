# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a section shows too small at the scale of the sheet is drawn once more, larger (GOST 2.305-2008, a detail: its place in a circle with a letter, over the larger image the letter and its scale)."""
import math

from ..eskd.eskd_pdf import SCALES, scale_text
from . import milled, place
from .plan import LETTERS

SEEN = 3.0
WIDE, HIGH = 80.0, 55.0
NEAR_BY = 12.0
MOST = 3


def _spots(it, n, reach):
    if it["kind"] == "chamfer":
        return [[(p["p"][1 - n] + p["q"][1 - n]) / 2] * 2 for p in it["places"]]
    out = []
    for a0, a1, _pad in it["ends"][0]["at"]:
        for b0, b1, _pad in it["ends"][1]["at"]:
            lo, hi = max(a0, b0), min(a1, b1)
            if lo > hi and lo - hi <= 1.5 * reach:
                out.append([hi, lo])
            elif lo <= hi:
                more = min(0.35 * reach, hi - lo)
                out += [[lo, lo + more], [hi - more, hi]]
    return out


def _windows(rows, wide, edge):
    left, out, shows = dict(enumerate(rows)), [], []
    while left and len(out) < MOST:
        best = None
        for a in {s[0] for own in left.values() for s in own}:
            fits = {n: min((s for s in own if s[0] >= a - 1e-6 and s[1] <= a + edge(wide)), key=lambda s: s[1], default=None) for n, own in left.items()}
            fits = {n: s for n, s in fits.items() if s}
            if fits:
                to = max(s[1] for s in fits.values())
                key = (len(fits), -(to - a))
                if best is None or key > best[0]:
                    best = (key, [a, to], set(fits))
        if best is None:
            break
        out.append(best[1])
        shows.append(best[2])
        left = {n: own for n, own in left.items() if n not in best[2]}
    return out, shows, len(left)


def _drawn(part, said, name, k):
    n = milled.level(name, 2)
    size = [part["size"][a] for a, _s in milled.VIEWS[name][:2]]
    thick, length = size[n], size[1 - n]
    own = [i for i in said["items"] if i["view"] == name]
    small = [i for i in own if i["kind"] == "size" and i["axis"] == 2 and not i["whole"] and i["size"] * k < SEEN]
    small += [i for i in own if i["kind"] == "chamfer" and not i.get("strip") and i["legs"][0] * k < 0.35 * SEEN]
    if not small or not any(i["size"] * k < 0.7 * SEEN if i["kind"] == "size" else thick * k < 4 * SEEN for i in small):
        return []
    best = None
    for sc in SCALES:
        larger = sc[0] / sc[1]
        if larger < 1.9 * k or larger > 10:
            continue
        reach = min(thick, HIGH / larger)
        rows = [(i, _spots(i, n, reach)) for i in small]
        rows = [(i, s) for i, s in rows if s]
        margin = max(0.25 * reach, 4.0 / larger)
        spots, shows, lost = _windows([s for _i, s in rows], WIDE / larger, lambda wide: wide - 2 * margin)
        if not spots:
            continue
        least = min(i["size"] if i["kind"] == "size" else 2.5 * i["legs"][0] for i, _s in rows)
        area = sum((b - a + 2 * margin) * reach for a, b in spots) * larger ** 2
        cost = len(spots) + 2 * lost + 5 * max(0.0, 1 - least * larger / SEEN) + 2 * max(0.0, 1 - reach * larger / 15) + area / 6000
        if best is None or cost < best[0]:
            best = (cost, sc, margin, [(spot, [rows[m][0] for m in sorted(own)]) for spot, own in zip(spots, shows)])
    if best is None:
        return []
    _cost, sc, margin, rows = best
    larger, out = sc[0] / sc[1], []
    walls = sorted(x for x, _lo, _hi in _walls(part["views"][name]["lines"], n))
    for (a, b), items in rows:
        for own in (e["at"] for i in items if i["kind"] == "size" for e in i["ends"]):
            for before in (True, False):
                gap, at = min(((a - q, max(p, q - margin)) if before else (p - b, min(q, p + margin)) for p, q, _pad in own if (q < a if before else p > b)),
                              default=(math.inf, 0.0))
                if (gap - margin) * larger < NEAR_BY and (max(b, at) - min(a, at) + 2 * margin) * larger < WIDE:
                    a, b = min(a, at), max(b, at)
        lo, hi = a - margin, b + margin
        for _n in range(3):
            lo -= next((2.5 / larger for w in walls if abs(w - lo) * larger < 1.5), 0.0)
            hi += next((2.5 / larger for w in walls if abs(w - hi) * larger < 1.5), 0.0)
        lo = 0.0 if lo < 2.5 * margin else lo
        hi = length if hi > length - 2.5 * margin else hi
        low, high = 0.0, thick
        if thick * larger > HIGH:
            levels = [e["c"] for i in items if i["kind"] == "size" for e in i["ends"]] + [p[e][n] for i in items if i["kind"] == "chamfer" for p in i["places"] for e in "pq"]
            low, high = max(0.0, min(levels) - margin), min(thick, max(levels) + margin)
        out.append(([low, lo, high, hi] if n == 0 else [lo, low, hi, high], sc, items))
    return sorted(out, key=lambda row: row[0][1 - n])


def _walls(lines, n):
    out = []
    for line in lines:
        if line[0] == "L":
            p, q = line[1:3], line[3:5]
            if abs(p[1 - n] - q[1 - n]) < milled.NEAR and abs(p[n] - q[n]) > milled.NEAR:
                out.append((p[1 - n], *sorted((p[n], q[n]))))
    return out


def split(part, said, k):
    details, items = [], list(said["items"])
    letters = [i["words"] for i in items if i["kind"] == "section"]
    free = [c for c in LETTERS if c not in letters]
    for name in said["names"]:
        if not name.startswith("cut") or milled.level(name, 2) is None:
            continue
        for box, sc, own in _drawn(part, said, name, k):
            if len(details) == MOST:
                break
            n, letter = len(details), free[len(details)]
            details.append({"view": name, "box": box, "scale": sc, "letter": letter})
            for i in own:
                items[next(m for m, o in enumerate(items) if o is i)] = dict(i, detail=n)
            items.append({"id": "region:" + letter, "kind": "region", "view": name, "words": letter, "box": box, "faces": []})
            items.append({"id": "title:" + letter, "kind": "title", "view": name, "detail": n, "words": "%s (%s)" % (letter, scale_text(sc)), "faces": []})
    return dict(said, items=items, details=details) if details else None


def _cut(p, q, box):
    t0, t1, d = 0.0, 1.0, (q[0] - p[0], q[1] - p[1])
    for n in (0, 1):
        near, far = box[n] - p[n], box[n + 2] - p[n]
        if abs(d[n]) < 1e-12:
            if near > 1e-9 or far < -1e-9:
                return None
            continue
        a, b = sorted((near / d[n], far / d[n]))
        t0, t1 = max(t0, a), min(t1, b)
    if t1 - t0 < 1e-9:
        return None
    return [(p[0] + d[0] * t - box[0], p[1] + d[1] * t - box[1]) for t in (t0, t1)]


def piece(lines, box):
    out = []
    for line in lines:
        if line[0] == "L":
            own = _cut(line[1:3], line[3:5], box)
            if own:
                out.append(["L", *own[0], *own[1]])
            continue
        run = []
        for p, q in place.chords(line):
            own = _cut(p, q, box)
            if own and run and math.dist(run[-1], own[0]) < 1e-6:
                run.append(own[1])
                continue
            if len(run) > 1:
                out.append(["P", [list(e) for e in run]])
            run = list(own) if own else []
        if len(run) > 1:
            out.append(["P", [list(e) for e in run]])
    return out


def loops(hatch, box):
    out = []
    for loop in hatch:
        pts = [tuple(p) for p in loop]
        for n, at, more in ((0, box[0], True), (0, box[2], False), (1, box[1], True), (1, box[3], False)):
            inside, own = lambda p: p[n] >= at if more else p[n] <= at, []
            for p, q in zip(pts, pts[1:] + pts[:1]):
                if inside(p):
                    own.append(p)
                if inside(p) != inside(q):
                    t = (at - p[n]) / (q[n] - p[n])
                    own.append(tuple(at if m == n else p[m] + (q[m] - p[m]) * t for m in (0, 1)))
            pts = own
            if not pts:
                break
        if len(pts) > 2:
            out.append([(x - box[0], y - box[1]) for x, y in pts])
    return out


def edges(lines, box):
    out, bit = [], 1e-4
    for n, at in ((0, box[0] - bit), (0, box[2] + bit), (1, box[1] - bit), (1, box[3] + bit)):
        ends = [p[1 - n] + (q[1 - n] - p[1 - n]) * (at - p[n]) / (q[n] - p[n]) for p, q in lines if (p[n] < at) != (q[n] < at)]
        ends = [e - box[1 - n] for e in ends if box[1 - n] - bit < e < box[3 - n] + bit]
        if ends and max(ends) - min(ends) > 1e-6:
            a, b, c = min(ends), max(ends), at - box[n]
            out.append(((c, a), (c, b)) if n == 0 else ((a, c), (b, c)))
    return out


def moved(item, box):
    out = dict(item, item=item)
    if item["kind"] == "size":
        n = 0 if item["level"] else 1
        low, far = box[1 - n], box[3 - n]
        out["ends"] = [{"c": e["c"] - box[n], "at": [[max(a, low) - low, min(b, far) - low, pad] for a, b, pad in e["at"] if a < far + 1e-6 and b > low - 1e-6]}
                       for e in item["ends"]]
        out["field"] = None
    elif item["kind"] == "chamfer":
        near = lambda p: box[0] - 1e-6 < p[0] < box[2] + 1e-6 and box[1] - 1e-6 < p[1] < box[3] + 1e-6
        out["places"] = [{e: (s[e][0] - box[0], s[e][1] - box[1]) for e in "pq"} for s in item["places"] if near(s["p"]) and near(s["q"])]
    return out


def wave(p, q, high=0.6, step=6.0):
    d = math.dist(p, q)
    c, s = (q[0] - p[0]) / d, (q[1] - p[1]) / d
    n = max(2, round((d + 3.0) / step)) * 8
    out = []
    for i in range(n + 1):
        t = -1.5 + (d + 3.0) * i / n
        off = high * math.sin(2 * math.pi * i / 8)
        out.append([p[0] + t * c - off * s, p[1] + t * s + off * c])
    return out
