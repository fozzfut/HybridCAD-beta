# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What stands round a centre at equal angles on a milled part (milled.py): ribs between pockets, slots."""
import itertools
import math

NEAR = 1e-3
EVEN = 0.01
LEAST = 3


def plane(axis):
    return [k for k in range(3) if k != axis]


def askew(deg):
    return (deg + 45) % 90 - 45


def rough(deg):
    aside = abs(askew(deg))
    return 0 if aside < EVEN else next((n for n, step in enumerate((5.0, 1.0, 0.5), 1) if abs(aside / step - round(aside / step)) < 2 * EVEN), 4), aside


def runs(angles, least=LEAST):
    n = len(angles)
    if n < least:
        return []
    gaps = [(b - a) % 360 for a, b in zip(angles, angles[1:] + angles[:1])]
    if max(gaps) - min(gaps) < EVEN:
        return [(list(angles), 360.0 / n, True)]
    first = max(range(n), key=lambda k: gaps[k]) + 1
    angles, gaps = angles[first:] + [a + 360 for a in angles[:first]], gaps[first:] + gaps[:first]
    out, k = [], 0
    while k < n - 1:
        m = k
        while m + 1 < n - 1 and abs(gaps[m + 1] - gaps[k]) < EVEN:
            m += 1
        if m - k + 2 >= least:
            own = angles[k:m + 2]
            out.append((own, (own[-1] - own[0]) / (len(own) - 1), False))
            k = m + 1
        else:
            k += 1
    return out


def clusters(angles):
    a, n = sorted(t % 360 for t in angles), len(angles)
    gaps = [(q - p) % 360 for p, q in zip(a, a[1:] + a[:1])]
    first = max(range(n), key=lambda k: gaps[k]) + 1
    a, gaps = a[first:] + [t + 360 for t in a[:first]], gaps[first:] + gaps[:first]
    for m in range(2, n // 2 + 1):
        whole = all(abs(gaps[k] - gaps[(k + m) % n]) < EVEN for k in range(n))
        if n % m == 0 and max(gaps[:m - 1]) < gaps[m - 1] - EVEN and (whole or all(abs(p - q) < EVEN for p, q in zip(gaps[:-1], gaps[m:-1]))):
            return [a[k:k + m] for k in range(0, n, m)], 360.0 * m / n if whole else a[m] - a[0], whole
    return None


class _Walls:
    def __init__(self, axis, planes, slants):
        i, j = plane(axis)
        self.rows = []
        for n, p in enumerate(planes):
            if p["axis"] != axis:
                m = j if p["axis"] == i else i
                ends = [((p["at"], v) if p["axis"] == i else (v, p["at"])) for v in p["box"][m]]
                self.rows.append(("planes", n, *ends, (p["way"], 0.0) if p["axis"] == i else (0.0, p["way"]), p["faces"]))
        for n, s in enumerate(slants):
            if s["axis"] == axis:
                self.rows.append(("slants", n, (s["p"][i], s["p"][j]), (s["q"][i], s["q"][j]), (s["n"][i], s["n"][j]), s["faces"]))

    def about(self, c):
        out = []
        for row in self.rows:
            _kind, _n, (px, py), (qx, qy), normal, _faces = row
            size = math.hypot(qx - px, qy - py)
            if size < NEAR:
                continue
            ux, uy = (qx - px) / size, (qy - py) / size
            t0, t1 = (px - c[0]) * ux + (py - c[1]) * uy, (qx - c[0]) * ux + (qy - c[1]) * uy
            if t0 + t1 < 0:
                ux, uy, t0, t1 = -ux, -uy, -t1, -t0
            if t0 < -NEAR:
                continue
            d = ux * (py - c[1]) - uy * (px - c[0])
            if abs(d) < NEAR or abs(d) > 0.35 * (t0 + t1):
                continue
            left = normal[1] * ux - normal[0] * uy
            out.append((math.degrees(math.atan2(uy, ux)) % 360, d, left * d > 0, t0, t1, row))
        return out


def _together(values, near):
    order = sorted(range(len(values)), key=lambda n: values[n])
    out = []
    for n in order:
        if out and values[n] - values[out[-1][-1]] < near:
            out[-1].append(n)
        else:
            out.append([n])
    return out


def _angles(rows):
    groups = _together([r[0] for r in rows], EVEN)
    if len(groups) > 1 and rows[groups[0][0]][0] + 360 - rows[groups[-1][-1]][0] < EVEN:
        groups[0] = groups.pop() + groups[0]
    return groups


def _level(rows):
    lo, hi = (sorted(w[n] for w in rows)[len(rows) // 2] for n in (3, 4))
    return [w for w in rows if min(abs(w[3] - lo), abs(w[4] - hi)) < 0.1 * (hi - lo) + NEAR]


def _of_walls(c, walls, taken):
    rows = [w for w in walls.about(c) if (w[5][0], w[5][1]) not in taken]
    out = []
    for away in (True, False):
        own = [w for w in rows if w[2] == away]
        for alike in _together([abs(w[1]) for w in own], NEAR):
            same = _level([own[n] for n in alike])
            rays = [[same[n] for n in g] for g in _angles(same)]
            turns = [math.degrees(math.atan2(sum(math.sin(math.radians(w[0])) for w in g), sum(math.cos(math.radians(w[0])) for w in g))) % 360 for g in rays]
            order = sorted(range(len(rays)), key=lambda n: turns[n])
            for angles, step, even in runs([turns[n] for n in order]):
                if sum(abs(askew(a)) > EVEN for a in angles) < 2:
                    continue
                of = [next(rays[n] for n in order if abs((turns[n] - a + 180) % 360 - 180) < EVEN) for a in angles]

                if sum(len({w[1] > 0 for w in g}) == 2 for g in of) < max(1, len(of) - 2):
                    continue
                spans = [(min(w[3] for w in g), max(w[4] for w in g)) for g in of]
                lo, hi = sorted(s[0] for s in spans)[len(spans) // 2], sorted(s[1] for s in spans)[len(spans) // 2]
                if any(min(b, hi) - max(a, lo) < 0.3 * (hi - lo) for a, b in spans):
                    continue
                out.append({"c": c, "kind": "rib" if away else "gap", "half": sum(abs(w[1]) for g in of for w in g) / sum(map(len, of)),
                            "rays": [[a, *s, sorted({1 if w[1] > 0 else -1 for w in g})] for a, s, g in zip(angles, spans, of)], "step": step, "even": even,
                            "walls": [(w[5][0], w[5][1]) for g in of for w in g], "faces": [f for g in of for w in g for f in w[5][5]]})
    return out


def _of_slots(axis, c, slots, taken):
    i, j = plane(axis)
    rows = []
    for n, s in enumerate(slots):
        if s["axis"] != axis or ("slots", n) in taken:
            continue
        p, q = ((e[i] - c[0], e[j] - c[1]) for e in s["c"])
        if math.hypot(*p) > math.hypot(*q):
            p, q = q, p
        a, b = math.hypot(*p), math.hypot(*q)
        if b - a < NEAR or abs(p[0] * q[1] - p[1] * q[0]) > NEAR * b or a > NEAR and p[0] * q[0] + p[1] * q[1] < 0:
            continue
        rows.append((math.degrees(math.atan2(q[1], q[0])) % 360, a, b, s["r"], n))
    out = []
    for key in dict.fromkeys((round(r[1], 2), round(r[2], 2), round(r[3], 3)) for r in rows):
        same = sorted(r for r in rows if (round(r[1], 2), round(r[2], 2), round(r[3], 3)) == key)
        for angles, step, even in runs([r[0] for r in same]):
            if sum(abs(askew(a)) > EVEN for a in angles) < 2:
                continue
            of = [next(r for r in same if abs((r[0] - a + 180) % 360 - 180) < EVEN) for a in angles]
            out.append({"c": c, "kind": "oval", "half": of[0][3], "rays": [[a, r[1], r[2], [-1, 1]] for a, r in zip(angles, of)], "step": step, "even": even,
                        "walls": [("slots", r[4]) for r in of], "faces": [f for r in of for f in slots[r[4]]["faces"]]})
    return out


def _centres(axis, rounds, slots, holes):
    i, j = plane(axis)
    count = {}

    def add(p, weight):
        key = next((k for k in count if math.dist(k, p) < NEAR), None)
        count[key or p] = count.get(key or p, 0) + weight
    for r in rounds:
        if r["axis"] == axis:
            add((r["c"][i], r["c"][j]), 1)
    for h in holes:
        if h["axis"] == axis:
            add((h["c"][i], h["c"][j]), 0.5)
    lines = []
    for s in slots:
        if s["axis"] == axis:
            (px, py), (qx, qy) = ((e[i], e[j]) for e in s["c"])
            if min(abs(px - qx), abs(py - qy)) > NEAR:
                lines.append((px, py, qx - px, qy - py))
    for (x, y, dx, dy), (u, v, du, dv) in itertools.combinations(lines[:6], 2):
        size = dx * dv - dy * du
        if abs(size) > 1e-6 * math.hypot(dx, dy) * math.hypot(du, dv):
            t = ((u - x) * dv - (v - y) * du) / size
            add((round(x + t * dx, 4), round(y + t * dy, 4)), 1)
    return sorted(count, key=lambda p: (-count[p], p))


def fans(planes, slants, rounds, slots, holes):
    out = []
    for axis in range(3):
        i, j = plane(axis)
        walls = _Walls(axis, planes, slants)
        if len(walls.rows) + len(slots) < LEAST:
            continue
        centres, taken = _centres(axis, rounds, slots, holes), set()
        while True:
            found = [f for c in centres for f in _of_walls(c, walls, taken) + _of_slots(axis, c, slots, taken)]
            if not found:
                break
            best = max(found, key=lambda f: (len(f["walls"]), len(f["rays"])))
            taken |= set(best["walls"])
            c = best.pop("c")
            row = dict(best, axis=axis, c=[round(c[0], 5) if k == i else round(c[1], 5) if k == j else None for k in range(3)])
            for kind in ("planes", "slants", "slots"):
                row[kind] = sorted({n for k, n in best["walls"] if k == kind})
            del row["walls"]
            lo, hi = min(r[1] for r in row["rays"]) - 2 * row["half"], max(r[2] for r in row["rays"]) + 2 * row["half"]
            corner = max((r["r"] for r in rounds if r["axis"] == axis and r["kind"] == "fillet" and r["r"] < 0.3 * (hi - lo)), default=0.0)
            high = [planes[n]["box"][axis] for n in row["planes"]] + [slants[n]["span"] for n in row["slants"]]
            beside = lambda r: any(min(b, r["span"][1]) - max(a, r["span"][0]) > NEAR for a, b in high)
            row["arcs"] = [n for n, r in enumerate(rounds) if r["axis"] == axis and r["kind"] != "boss" and row["kind"] != "oval" and beside(r)
                           and math.dist((r["c"][i], r["c"][j]), c) < NEAR and lo - 2 * corner < r["r"] < hi + 2 * corner]
            out.append(row)
    return out
