# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What an engineer changes by hand on a sheet the planner has made: a layer over it, so that the sheet planned anew keeps the changes."""
import copy
import functools
import math
import re

from .. import fits
from ..standards import current as standard
from . import details, keep, marks, milled, own as own_things, place, walls

MAIN = ("front", "main")
ROW, COLUMN = ("left", "right", "back", "cutx"), ("top", "bottom", "cuty")
STICK = 1.2
TAIL = (6.5, 30.0)
ALIKE = 0.45
SAME = 0.05
NUMBER = re.compile(r"\d+(?:,\d+)?")
SIZED = ("linear", "running", "leader", "across", "angular", "gap")


def key(b):
    detail = getattr(b, "detail", None)
    return b.view + (":" + detail["letter"] if detail else "")


def _here(b, item):
    return details.moved(item, b.detail) if getattr(b, "detail", None) else item


def _slide(a, c, t, wide):
    if a <= t <= c:
        return (2 * t - a - c) / ((c - a) or 1.0)
    return [1, t - wide / 2 - c] if t > c else [-1, a - t - wide / 2]


def _slid(a, c, s, wide):
    if isinstance(s, (list, tuple)):
        return c + s[1] + wide / 2 if s[0] > 0 else a - s[1] - wide / 2
    return (a + c + s * (c - a)) / 2


def _wide(how):
    return max(marks.width(how["words"], how["size"]), marks.width(how["under"], how["size"]) if how.get("under") else 0.0)


def _foot(b, item, c, old, at):
    k, rows = b.k, None
    if item["kind"] == "size" and "ends" in item:
        end = min(item["ends"], key=lambda e: abs(e["c"] * k - c))
        rows = [(lo * k, hi * k, pad * k + place.OUT if pad else 0.0) for lo, hi, pad in end["at"]]
    elif item["kind"] == "dia":
        x0, x1 = (x * k for x in item["x"])
        ways = item.get("ways") or {}
        rows = [(min(x0, ways.get("left", item["x"][0]) * k), max(x1, ways.get("right", item["x"][1]) * k), 0.0)]
    elif item["kind"] in ("len", "chamfer"):
        return math.copysign(abs(old), at)
    elif item["kind"] == "width":
        i = 0 if abs(item["places"][0]["c"][0][0] - item["places"][0]["c"][1][0]) < 1e-3 else 1
        own = min(item["places"], key=lambda s: abs(abs(s["c"][0][i] * k - c) - s["r"] * k) + max(0.0, *(side * (old - side_of(s["c"][n][1 - i] for n in (0, 1)) * k)
                                                                                                          for side, side_of in ((-1, min), (1, max)))))
        rows = [(*sorted(e[1 - i] * k for e in own["c"]), 0.0)]
    if not rows:
        return old
    lo, hi, pad = min(rows, key=lambda row: max(row[0] - at, at - row[1], 0.0))
    return at if lo - 1e-6 <= at <= hi + 1e-6 else lo - pad if at < lo else hi + pad


def _size_read(b, item, mark):
    how = mark["make"][1]
    i, at = (0 if how["level"] else 1), how["at"]
    lo, hi = b.image()[1 - i], b.image()[3 - i]
    out = {"side": 1, "far": at - hi} if at > hi else {"side": -1, "far": lo - at} if at < lo else {"side": 0, "far": (at - lo) / (hi - lo)}
    if "t" in mark:
        out["slide"] = _slide(*sorted((how["p"][i], how["q"][i])), mark["t"], _wide(how))
    return out


def _size_write(b, item, mark, move):
    i = 0 if mark["make"][1]["level"] else 1
    lo, hi = b.image()[1 - i], b.image()[3 - i]
    at = hi + move["far"] if move["side"] > 0 else lo - move["far"] if move["side"] < 0 else lo + (hi - lo) * move["far"]
    how = mark["make"][1]
    t = _slid(*sorted((how["p"][i], how["q"][i])), move["slide"], _wide(how)) if "slide" in move and "t" in mark else None
    return _sized(b, item, mark, at, t)


def _sized(b, item, mark, at, t=None):
    name, how, *_by = mark["make"]
    i, ends = (0 if how["level"] else 1), []
    at = how["at"] if abs(at - how["at"]) < 1e-3 else at
    for e in (how["p"], how["q"]):
        foot = _foot(b, item, e[i], e[1 - i], at) if abs(at - how["at"]) > 1e-6 else e[1 - i]
        ends.append((e[i], foot) if i == 0 else (foot, e[i]))
    if name == "running":
        lo, hi = b.image()[1 - i], b.image()[3 - i]
        return marks.remade(mark, p=ends[0], q=ends[1], at=at, way=1 if at > hi else -1 if at < lo else how["way"])
    return marks.remade(mark, p=ends[0], q=ends[1], at=at, t=mark["t"] if t is None else t)


def _anchors(b, item, mark):
    k, tip = b.k, mark["tip"]
    if item["kind"] == "holes":
        rows = [(x * k, y * k) for x, y in item["at"]]
        r = min(math.dist(tip, c) for c in rows)
        return [(x, y, r, 0.0, 360.0) for x, y in rows]
    if item["kind"] == "radius" and "places" in item:
        return [(p["c"][0] * k, p["c"][1] * k, p["r"] * k, *p["a"]) for p in item["places"]]
    if item["kind"] == "radius":
        a0, a1 = (math.degrees(a) for a in item["a"])
        return [(item["c"][0] * k, way * item["c"][1] * k, item["r"] * k, *sorted((way * a0, way * a1))) for way in (1, -1)]
    if item["kind"] == "circle" and item.get("part"):
        return [(o["c"][0] * k, o["c"][1] * k, item["r"] * k, a, c) for o in (item, *item["also"]) for a, c in zip(o["angles"], o["angles"][1:])]
    if item["kind"] == "depth":
        return [(u * k, v * k, 0.0, 0.0, 0.0) for spots in item["at"] for u, v in spots]
    if item["kind"] == "chamfer" and "places" in item:
        return [((s["p"][0] + s["q"][0]) / 2 * k, (s["p"][1] + s["q"][1]) / 2 * k, 0.0, 0.0, 0.0) for s in item["places"]]
    return [(*tip, 0.0, 0.0, 0.0)]


def _on(anchor, p):
    x, y, r, a, c = anchor
    if not r:
        return x, y
    turn = (math.degrees(math.atan2(p[1] - y, p[0] - x)) - a) % 360
    if turn > c - a + 1e-9:
        turn = 0.0 if 360 - turn < turn - (c - a) else c - a
    t = math.radians(a + turn)
    return x + r * math.cos(t), y + r * math.sin(t)


def _from_centre(anchor, knee):
    x, y, r, *_arc = anchor
    tip = _on(anchor, knee)
    c, s = (tip[0] - x) / r, (tip[1] - y) / r
    far = (knee[0] - x) * c + (knee[1] - y) * s
    return tip, (x + far * c, y + far * s)


def _led(mark, anchor, tip, knee, way=None):
    dx, dy = mark["make"][2:]
    how = {}
    if mark["make"][1].get("root"):
        tip, knee = _from_centre(anchor, knee)
        how["root"] = (anchor[0] - dx, anchor[1] - dy)
    if way is None:
        way = _side(mark) if abs(knee[0] - tip[0]) < 1.0 else 1 if knee[0] > tip[0] else -1
    return marks.remade(mark, tip=(tip[0] - dx, tip[1] - dy), knee=(knee[0] - dx, knee[1] - dy), way=way, **how)


def _side(mark):
    return mark["make"][1]["way"] or (1 if mark["knee"][0] >= mark["make"][2] + mark["make"][1].get("tip", mark["tip"])[0] else -1)


def _leader_read(b, item, mark):
    rows, (x, y) = _anchors(b, item, mark), mark["knee"]
    n = min(range(len(rows)), key=lambda n: (round(math.dist(_on(rows[n], mark["tip"]), mark["tip"]), 3), n))
    return {"of": n, "knee": [x - rows[n][0], y - rows[n][1]], "tip": [mark["tip"][0] - rows[n][0], mark["tip"][1] - rows[n][1]], "way": _side(mark)}


def _leader_write(b, item, mark, move):
    rows = _anchors(b, item, mark)
    x, y, *_round = own = rows[min(move["of"], len(rows) - 1)]
    return _led(mark, own, _on(own, (x + move["tip"][0], y + move["tip"][1])), (x + move["knee"][0], y + move["knee"][1]), move["way"])


def _round_read(b, item, mark):
    name, how, *_by = mark["make"]
    if name == "across":
        return {"deg": how["deg"], "reach": how["reach"] - how["r"], "way": how["way"] or (1 if math.cos(math.radians(how["deg"])) >= 0 else -1)}
    return {"deg": how["deg"], "reach": how["reach"]}


def _round_write(b, item, mark, move):
    name, how, *_by = mark["make"]
    return marks.remade(mark, **dict(move, reach=how["r"] + move["reach"]) if name == "across" else move)


def _angle_read(b, item, mark):
    return {"r": mark["make"][1]["r"] / b.k, "share": mark["make"][1]["share"]}


def _angle_write(b, item, mark, move):
    _name, how, dx, dy = mark["make"]
    if abs(move["r"] * b.k - how["r"]) < 1e-6:
        return marks.remade(mark, share=move["share"])
    return b.angle(max(move["r"] * b.k, 6.0), how["a"], how["b"], how["words"], dx, dy, move["share"], how["under"])


def _gap_way(how):
    dx, dy = (how["q"][n] - how["p"][n] for n in (0, 1))
    return 1 if (dx if abs(dx) > 1e-3 else dy) > 0 else -1


def _gap_read(b, item, mark):
    return {"reach": mark["make"][1]["reach"], "end": _gap_way(mark["make"][1])}


def _gap_write(b, item, mark, move):
    how = mark["make"][1]
    if move.get("end", _gap_way(how)) == _gap_way(how):
        return marks.remade(mark, reach=move["reach"])
    return marks.remade(mark, p=how["q"], q=how["p"], reach=move["reach"], way=None)


def _tails(mark):
    tail = mark["make"][1]["tail"]
    return list(tail) if isinstance(tail, (list, tuple)) else [tail, tail]


def _cut_read(b, item, mark):
    return {"tail": _tails(mark), **({"x": mark["make"][1]["x"] / b.k} if mark["make"][0] == "cutting" else {})}


def _cut_write(b, item, mark, move):
    how = {"tail": [min(max(t, TAIL[0]), TAIL[1]) for t in move["tail"]]}
    if "x" in move:
        how["x"] = _through(b, item, move["x"] * b.k)
    return marks.remade(mark, **how)


def _through(b, item, x):
    x0, x1 = item["x"]
    pad = min(1.0, 0.1 * (x1 - x0))
    return min(max(x, (x0 + pad) * b.k), (x1 - pad) * b.k)


def _title_read(b, item, mark):
    return {"by": [0.0, 0.0]}


def _title_write(b, item, mark, move):
    how = mark["make"][1]
    return marks.remade(mark, x=how["x"] + move["by"][0], y=how["y"] + move["by"][1])


READ = {"linear": _size_read, "running": _size_read, "leader": _leader_read, "region": _round_read, "across": _round_read, "angular": _angle_read,
        "gap": _gap_read, "cutting": _cut_read, "cut_line": _cut_read, "title": _title_read}
WRITE = {"linear": _size_write, "running": _size_write, "leader": _leader_write, "region": _round_write, "across": _round_write,
         "angular": _angle_write, "gap": _gap_write, "cutting": _cut_write, "cut_line": _cut_write, "title": _title_write}


def read(b, item, mark):
    return READ[mark["make"][0]](b, _here(b, item), mark)


def write(b, item, mark, move):
    if set(move) - set(read(b, item, mark)):
        return None
    return WRITE[mark["make"][0]](b, _here(b, item), mark, move)


def _joined(b, lines):
    for level, at in lines:
        row = []
        for n, (_item, m) in enumerate(b.marks):
            if m["make"][0] == "linear" and m["level"] == level and abs(m["at"] - at) < 0.05:
                how, i = m["make"][1], 0 if level else 1
                a, c = sorted((how["p"][i], how["q"][i]))
                row.append([a, c, n, m["t"], c - a >= _wide(how) + 2 * marks.ARROW + 0.8, None, None])
        row.sort()
        for r, o in zip(row, row[1:]):
            if abs(r[1] - o[0]) < 1e-3 and not (r[4] and o[4]):
                if r[4] or o[4]:
                    small, end = (o, 5) if r[4] else (r, 6)
                    small[end] = "arrow"
                else:
                    r[6] = o[5] = "dot"
        for a, c, n, t, _big, left, right in row:
            if left and t < a or right and t > c:
                left = right = None
            item, m = b.marks[n]
            if tuple(m["make"][1]["joins"]) != (left, right):
                b.marks[n] = (item, marks.remade(m, joins=(left, right), t=t))


def _points(x):
    if isinstance(x, dict):
        return [p for k in ("p", "q", "c", "at", "places", "box") if k in x for p in _points(x[k])]
    if not isinstance(x, (list, tuple)):
        return []
    if x and all(isinstance(v, (int, float)) for v in x):
        return [tuple(x[n:n + 2]) for n in range(0, len(x) - 1, 2)]
    return [p for v in x for p in _points(v)]


def _images(blocks):
    return {b.view: [v / b.k for v in b.image()] for b in blocks if not getattr(b, "detail", None)}


def _pictures(part, said):
    if part.get("kind") == "milled":
        return {name: [0.0, 0.0, *(part["size"][a] for a, _s in milled.VIEWS[name][:2])] for name in said["names"]}
    out = {}
    for name, view in part["views"].items():
        pts = [p for line in view.get("lines") or () for piece in place.chords(line) for p in piece] if isinstance(view, dict) else ()
        if pts:
            out[name] = [f(p[n] for p in pts) for f in (min, max) for n in (0, 1)]
    return out


def _of(images, item, hold=None):
    if "ends" in item:
        rows = [(0 if item["level"] else 1, e["c"]) for e in item["ends"]]
    elif item["kind"] == "dia":
        rows = [(0, x) for x in item["x"]]
    else:
        pts = _points(item)
        rows = [(n, f(p[n] for p in pts)) for f in (min, max) for n in (0, 1)] if pts else []
    image = images.get(item["view"], [0.0] * 4)
    return keep._plain({"kind": item["kind"], "view": item["view"], "level": item.get("level"), "words": fits.bare(item["words"]),
                        "at": [[n, round(v - image[n], 3), round(image[n + 2] - v, 3)] for n, v in rows], "from": hold and hold.names(item)})


def _bare(words):
    row = re.match(r"^\d+×(.+)=[\d,°′]+$", words)
    return row.group(1) if row else re.sub(r"^\d+ [^\W\d]+\.? ", "", words)


def _common(a, b):
    if not a or not b:
        return None
    share = lambda a, b: min(len(set(p) & set(q)) / len(set(p) | set(q)) for p, q in zip(a, b)) if len(a) == len(b) else 0.0
    return max(share(a, b), share(a, b[::-1]))


def _differ(a, b):
    if a == b:
        return 0.0
    a, b = _bare(a), _bare(b)
    if a == b:
        return 0.1
    rows = [[float(t.replace(",", ".")) for t in NUMBER.findall(words)] for words in (a, b)]
    if not rows[0] or NUMBER.sub("0", a) != NUMBER.sub("0", b):
        return 0.3
    return 0.2 + 0.1 * max(abs(p - q) / (max(p, q) or 1.0) for p, q in zip(*rows))


def _unlike(a, b):
    if a["kind"] != b["kind"]:
        return None
    common, far = _common(a.get("from"), b.get("from")), _elsewhere(a, b)
    if common:
        return 0.05 * (1 - common) + 0.01 * (1.0 if far is None else min(far, 1.0))
    return None if far is None or common is not None and (far > SAME or _differ(a["words"], b["words"]) > 0.1) else 0.1 + far


def _elsewhere(a, b):
    if any(a[k] != b[k] for k in ("view", "level")):
        return None
    share = lambda p: p[1] / ((p[1] + p[2]) or 1.0)
    far = [min(abs(p[1] - q[1]), abs(p[2] - q[2]), abs(share(p) - share(q)) * (q[1] + q[2])) for p, q in zip(a["at"], b["at"])]
    said = _differ(a["words"], b["words"])
    if said > 0.1 and far and min(far) > 0.5:
        return None
    away = sum(far) / len(far) / max(max(q[1] + q[2] for q in b["at"]), 1.0) if far else 0.0
    return 0.2 * said + 3 * away if a["kind"] == "size" else said + away


class _Match:
    def __init__(self, there, was=None):
        self.there, self.was = there, was or {}
        self.known = self._pairs(self.was)

    def _pairs(self, rows):
        out = [(_unlike(a, b), ident != name, ident, name) for ident, a in rows.items() for name, b in self.there.items()]
        return [p for p in out if p[0] is not None and p[0] < 0.1 + ALIKE]

    def homes(self, asked):
        found, taken = {}, set()
        for _far, _other, ident, name in sorted(self.known + self._pairs({i: of for i, of in asked.items() if i not in self.was})):
            if ident not in found and name not in taken:
                found[ident] = name
                taken.add(name)
        return {ident: name for ident, name in found.items() if ident in asked}

    def changes(self, rows):
        left, new, unsure = dict(rows), {}, []
        for ident, name in self.homes({ident: change["of"] for ident, change in rows.items()}).items():
            change, of, now = left[ident], left[ident]["of"], self.there[name]
            if any(of[k] != now[k] for k in ("view", "level")):
                change = {k: v for k, v in change.items() if k != "move"}
                if set(change) <= {"of"} and "move" in left[ident]:
                    continue
            del left[ident]
            new[name] = dict(change, of=now)
            if change.get("tol") and _differ(of["words"], now["words"]) > 0.1 and not _common(of.get("from"), now.get("from")):
                unsure.append((of["words"], now["words"], change))
        return new, left, unsure


def _said(chosen, hold):
    images = _images(chosen["blocks"])
    return {item["id"]: _of(images, item, hold) for b in chosen["blocks"] for item, _m in b.marks}


def things(layout, part=None):
    return _said(keep.unpacked(layout), part and walls.Walls(part))


def _carried(layout, rows, part, was):
    if not any(edits.get("marks") or edits.get("own") for edits in rows):
        return [(edits, []) for edits in rows]
    chosen = keep.unpacked(layout)
    hold, out = own_things.Own(chosen, part), []
    match = _Match(_said(chosen, hold.walls), was)
    for edits in rows:
        new, left, unsure = match.changes(edits.get("marks") or {})
        told = ["допуск %s стоял у размера «%s», теперь он у «%s»: проверьте, тот ли это размер" % (
            ", ".join(t.replace("()", "") for t in change["tol"].values()), a, b) for a, b, change in unsure]
        out.append((dict(edits, marks={**new, **{"?" + ident.lstrip("?"): change for ident, change in left.items()}}), told))
        if edits.get("own") and part:
            out[-1][0]["own"] = {ident: hold.found(thing, match.homes({thing["on"]["mark"]: thing["on"]["of"]}).get(thing["on"]["mark"])
                                                   if "of" in thing["on"] else None) for ident, thing in edits["own"].items()}
    return out


def carried(layout, rows, part=None, was=None):
    return [edits for edits, _told in _carried(layout, rows, part, was)]


def worn(part, plans, edits, was=None):
    changes, out, hold = {k: v for k, v in ((edits or {}).get("marks") or {}).items() if v.get("tol")}, [], walls.Walls(part)
    for said in plans if changes else ():
        images = _pictures(part, said)
        new, _left, _unsure = _Match({item["id"]: _of(images, item, hold) for item in said["items"]}, was).changes(changes)
        out += [(item, fits.dressed(item["words"], new[item["id"]]["tol"])) for item in said["items"] if item["id"] in new]
    return out


def fitting(layout, edits, part=None, was=None):
    (edits, unsure), = _carried(layout, [edits], part, was)
    own = edits.get("own")
    edits, told = _fitting(layout, {k: v for k, v in edits.items() if k != "own"})
    if not own:
        return edits, unsure + told
    hold, out = Desk(layout, edits, part).own, {}
    for ident in own_things.order(own):
        thing = own[ident]
        if not thing.get("waits") and not hold.clear(thing):
            thing = hold.best(thing) or thing
        hold.put(ident, thing)
        out[ident] = thing
    return dict(edits, own=out), unsure + told


def _fitting(layout, edits):
    told, plain = [], keep.unpacked(layout)
    first = {item["id"]: m for b in plain["blocks"] for item, m in b.marks}
    if edits.get("views"):
        desk, was = Desk(layout, {"views": edits["views"]}), list(zip(plain["blocks"], plain["at"]))
        rows = list(zip(desk.blocks, desk.places))
        over = lambda rows, m, n: place.boxes_overlap(_extent(*rows[m], (0.0, 0.0)), _extent(*rows[n], (0.0, 0.0)))
        if edits.get("paper") != _paper(layout) or any(over(rows, m, n) and not over(was, m, n) for n in range(len(rows)) for m in range(n)):
            edits = {k: v for k, v in edits.items() if k not in ("views", "paper")}
            told.append("виды стоят там, где их поставила программа: лист стал другим")
    for _n in range(6):
        desk, gone = Desk(layout, edits), []
        for b in desk.blocks:
            for item, m in b.marks:
                if item["id"] in desk.changed["moved"] and (any(b.grid.hits(place._grown(q, 0.25)) for q in m["boxes"]) and not any(
                        b.grid.hits(place._grown(q, 0.25)) for q in first[item["id"]]["boxes"]) or any(place.clash(m, o) and not place.clash(
                            first[item["id"]], first[other["id"]]) for other, o in b.marks if other is not item)):
                    gone.append(item)
        if not gone:
            break
        told += ["«%s» стоит там, где его поставила программа: на место, куда он был перенесён, пришло другое" % item["words"] for item in gone]
        ids = {item["id"] for item in gone}
        edits = cleaned(dict(edits, marks={k: {n: v for n, v in c.items() if n != "move" or k not in ids} for k, c in edits["marks"].items()}))
    return edits, told


def _paper(layout):
    return [layout["format"], *layout["scale"]]


def apply(chosen, edits):
    changes, moved, hidden, back, tight, cramped = edits.get("marks") or {}, set(), [], [], [], False
    room = place.field(chosen["format"], 0)[0]
    there = {item["id"] for b in chosen["blocks"] for item, _m in b.marks}
    _views(chosen, edits.get("views") or {}, room)
    for n, (b, at) in enumerate(zip(chosen["blocks"], chosen["at"])):
        lines, kept = set(), []
        spot = lambda m: (m["level"], round(m["at"], 3)) if m["make"][0] == "linear" else None
        for m, (item, mark) in enumerate(b.marks):
            change = changes.get(item["id"]) or {}
            words = _worded(mark, change.get("tol")) if not change.get("hide") else None
            if words is None:
                continue
            new, well = _placed(b, item, mark, words, place.about(chosen, n), room, at, bool(change.get("move")))
            cramped |= not well
            if new is None:
                tight.append(item["words"])
                continue
            b.marks[m] = (item, new)
            lines |= {spot(mark), spot(new)}
        for item, mark in b.marks:
            change = changes.get(item["id"]) or {}
            if change.get("hide"):
                hidden.append((n, item, mark))
                lines.add(spot(mark))
                continue
            new = write(b, item, mark, change["move"]) if change.get("move") else None
            if new and not place.inside(marks.moved(new, *at), room):
                new, back = None, back + [item["words"]]
            if new:
                moved.add(item["id"])
                lines |= {spot(mark), spot(new)} if spot(mark) != spot(new) else set()
            kept.append((item, new or mark))
        b.marks = kept
        _joined(b, lines - {None})
    things, hold = edits.get("own") or {}, own_things.Own(chosen)
    away = [own_things.words(things[ident]) for ident in own_things.order(things) if not hold.put(ident, things[ident])]
    return {"moved": moved, "hidden": hidden, "lost": sorted(set(changes) - there), "back": back, "tight": tight, "cramped": cramped, "away": away}


def _worded(mark, tolerances):
    name, how, *_by = mark["make"]
    words = fits.dressed(how["words"], tolerances or {}) if name in SIZED else None
    return words if words != how.get("words") else None


def _placed(b, item, mark, words, about, room, at, held):
    def right(new, clear=True):
        if not place.inside(marks.moved(new, *at), room):
            return False
        return not clear or not any(place.boxes_overlap(q, o, 0.5) for q in new["boxes"] for o in about) and not any(
            b.grid.hits(place._grown(q, 0.25)) for q in new["boxes"]) and not any(place.clash(new, o) for _i, o in b.marks if o is not mark)
    ways = TRY[mark["make"][0]](b, _here(b, item), mark, words)
    first, best = next(ways)[0], None
    if held and right(first, False) or right(first):
        return first, True
    for new, against in [(first, 0.0), *ways]:
        if best and against >= best[0]:
            break
        new = new() if callable(new) else new
        if right(new, False):
            cost = against + b.cost(new, but=mark) + 100 * sum(place.boxes_overlap(q, o, 0.5) for q in new["boxes"] for o in about)
            if best is None or cost < best[0]:
                best = (cost, new)
    return (best[1], right(best[1])) if best else (None, False)


def _sorted(rows):
    return iter(sorted(rows, key=lambda o: o[1]))


def _try_size(b, item, mark, words):
    how = mark["make"][1]
    i = 0 if how["level"] else 1
    a, c = sorted((how["p"][i], how["q"][i]))
    new = marks.remade(mark, words=words, t=mark["t"])
    was, wide = _wide(how), _wide(new["make"][1])
    spots = [_slid(a, c, _slide(a, c, mark["t"], was), wide)]
    if c - a > wide + 1:
        spots = [min(max(spots[0], a + wide / 2 + 0.5), c - wide / 2 - 0.5) if a <= mark["t"] <= c else spots[0], (a + c) / 2]
    elif a <= mark["t"] <= c:
        spots = []
    spots += [c + marks.ARROW + 1 + wide / 2, a - marks.ARROW - 1 - wide / 2]
    return _sorted((functools.partial(_sized, b, item, new, at, t) if n or at != how["at"] else _sized(b, item, new, at, t),
                    abs(at - how["at"]) / place.NEXT + 0.3 * n) for at in [how["at"], *_lanes(b, mark)] for n, t in enumerate(spots))


def _try_running(b, item, mark, words):
    return iter([(marks.remade(mark, words=words), 0.0)])


def _try_leader(b, item, mark, words):
    move, new = _leader_read(b, item, mark), marks.remade(mark, words=words)
    steps, out = (0, -5, 5, -10, 10, -16, 16), [(_leader_write(b, item, new, move), 0.0)]
    for u, v, turned in ((u, v, turned) for u in steps for v in steps for turned in (0, 1) if u or v or turned):
        how = dict(move, knee=[move["knee"][0] + u, move["knee"][1] + v], way=-move["way"] if turned else move["way"])
        out.append((functools.partial(_leader_write, b, item, new, how), 0.1 * math.hypot(u, v) + 0.5 * turned))
    for n, own in enumerate(_anchors(b, item, mark)[:12]):
        x, y, r, a, e = own
        for turn in range(15, 360, 15):
            if turn % 90 == 0 or r and not (turn - a) % 360 <= e - a:
                continue
            c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
            for reach in (8, 12, 17, 24, 32, 44, 60):
                knee = (x + (r + reach) * c, y + (r + reach) * s)
                out.append((functools.partial(_led, new, own, (x + r * c, y + r * s), knee), 1 + 0.12 * reach + 0.02 * n))
    return _sorted(out)


def _try_round(b, item, mark, words):
    move, new, out = _round_read(b, item, mark), marks.remade(mark, words=words), []
    for turn in range(-90, 91, 15):
        for more in (0, 5, 10, 20):
            deg = move["deg"] + turn
            way = move["way"] if not turn else 1 if math.cos(math.radians(deg)) >= 0 else -1
            out.append((_round_write(b, item, new, {"deg": deg, "reach": move["reach"] + more, "way": way}), abs(turn) / 30 + more / 10))
    return _sorted(out)


def _try_angle(b, item, mark, words):
    move, new, out = _angle_read(b, item, mark), marks.remade(mark, words=words), []
    for more in (0, 1, -1, 2, 3):
        for share in dict.fromkeys((move["share"], 0.5, 1.5, -0.5)):
            r = move["r"] + more * place.NEXT / b.k
            if not more or r * b.k > 6:
                out.append((_angle_write(b, item, new, {"r": r, "share": share}), abs(more) + 0.5 * (share != move["share"])))
    return _sorted(out)


def _try_gap(b, item, mark, words):
    move, new = _gap_read(b, item, mark), marks.remade(mark, words=words)
    return _sorted((_gap_write(b, item, new, {"reach": move["reach"] + more, "end": end}), 0.1 * more + (end != move["end"]))
                   for end in (move["end"], -move["end"]) for more in (0, 5, 10, 16, 24, 32))


TRY = {"linear": _try_size, "running": _try_running, "leader": _try_leader, "across": _try_round, "angular": _try_angle, "gap": _try_gap}


def _views(chosen, views, room):
    main = next((views[name] for name in MAIN if name in views), (0.0, 0.0))
    shifts = [_shift(key(b), views, main) for b in chosen["blocks"]]
    boxes = [_extent(b, at, shift) for b, at, shift in zip(chosen["blocks"], chosen["at"], shifts) if any(shift)]
    iso = views.get("iso") if chosen["iso"] else None
    if iso:
        boxes.append(tuple(v + d for v, d in zip(chosen["iso"]["box"], (*iso, *iso))))
    if any(q[0] < room[0] - 0.5 or q[1] < room[1] - 0.5 or q[2] > room[2] + 0.5 or q[3] > room[3] + 0.5 for q in boxes):
        return
    for at, (dx, dy) in zip(chosen["at"], shifts):
        at[0], at[1] = at[0] + dx, at[1] + dy
    if iso:
        chosen["iso"] = dict(chosen["iso"], at=[v + d for v, d in zip(chosen["iso"]["at"], iso)], box=list(boxes[-1]))


def _extent(b, at, shift):
    rows = [b.image()] + [marks.extent(m) for _i, m in b.marks]
    return tuple(f(q[n] for q in rows) + at[n % 2] + shift[n % 2] for n, f in enumerate((min, min, max, max)))


def _shift(name, views, main):
    own = views.get(name)
    if name in MAIN:
        return main
    if name in ROW:
        return (own[0] if own else 0.0), (own[1] if own and name.startswith("cut") else main[1])
    if name in COLUMN:
        return (own[0] if own and name.startswith("cut") else main[0]), (own[1] if own else 0.0)
    return own or (0.0, 0.0)


class Desk:
    def __init__(self, layout, edits=None, part=None):
        self.edits = copy.deepcopy(edits or {})
        self.chosen = keep.unpacked(layout)
        self.changed = apply(self.chosen, self.edits)
        self.own = own_things.Own(self.chosen, part)
        self.blocks, self.places = self.chosen["blocks"], self.chosen["at"]
        self.images = _images(self.blocks)
        self.room, self.paper = place.field(layout["format"], 0)[0], _paper(layout)

    def mark(self, thing):
        return marks.moved(self.blocks[thing["view"]].marks[thing["mark"]][1], *self.places[thing["view"]])

    def item(self, thing):
        return self.blocks[thing["view"]].marks[thing["mark"]][0]

    def find(self, ident):
        return next(({"view": n, "mark": m, "id": ident, "part": "line"} for n, b in enumerate(self.blocks)
                     for m, (item, _mark) in enumerate(b.marks) if item["id"] == ident), None)

    def view(self, name):
        views = [n for n, b in enumerate(self.blocks) if key(b) == name] + (["iso"] if name == "iso" and self.chosen["iso"] else [])
        return {"view": views[0], "mark": None, "id": None, "part": "view"} if views else None

    def within(self, x0, y0, x1, y1):
        x0, x1, y0, y1 = *sorted((x0, x1)), *sorted((y0, y1))
        return [{"view": n, "mark": m, "id": item["id"], "part": "line"} for n, (b, at) in enumerate(zip(self.blocks, self.places))
                for m, (item, mark) in enumerate(b.marks)
                if mark["boxes"] and all(x0 < q[0] + at[0] and q[2] + at[0] < x1 and y0 < q[1] + at[1] and q[3] + at[1] < y1 for q in mark["boxes"])]

    def box(self, view):
        if view == "iso":
            return tuple(self.chosen["iso"]["box"])
        (x, y), q = self.places[view], self.blocks[view].image()
        return x + q[0], y + q[1], x + q[2], y + q[3]

    def name(self, view):
        return "iso" if view == "iso" else key(self.blocks[view])

    def hit(self, x, y, near=1.5):
        best = None
        for n, (b, at) in enumerate(zip(self.blocks, self.places)):
            u, v = x - at[0], y - at[1]
            for m, (item, mark) in enumerate(b.marks):
                found = self._touched(mark, u, v, near)
                if found and (best is None or found[0] < best[0]):
                    best = (found[0], {"view": n, "mark": m, "id": item["id"], "part": found[1]})
        if best:
            return best[1]
        views = [n for n in range(len(self.blocks))] + (["iso"] if self.chosen["iso"] else [])
        inside = lambda q: q[0] - near < x < q[2] + near and q[1] - near < y < q[3] + near
        found = [n for n in views if inside(self.box(n))]
        if not found:
            return None
        n = min(found, key=lambda n: (self.box(n)[2] - self.box(n)[0]) * (self.box(n)[3] - self.box(n)[1]))
        (u0, v0), lines = (self.chosen["iso"]["at"], self.chosen["iso"]["lines"]) if n == "iso" else (self.places[n], self.blocks[n].lines)
        return {"view": n, "mark": None, "id": None, "part": "outline" if any(_along(line, x - u0, y - v0) < near for line in lines) else "view"}

    @staticmethod
    def _touched(mark, u, v, near):
        if any(b[0] - 0.4 < u < b[2] + 0.4 and b[1] - 0.4 < v < b[3] + 0.4 for b in mark["boxes"]):
            return 0.0, "words"
        if "tip" in mark and math.dist(mark["tip"], (u, v)) < max(near, 2.0):
            return 0.1, "tip"
        off = min((_off((u, v), s) for s in marks.every(mark)), default=near)
        return (0.2 + off, "line") if off < near else None

    def together(self, thing):
        b, mark = self.blocks[thing["view"]], self.blocks[thing["view"]].marks[thing["mark"]][1]
        if mark["make"][0] != "running":
            things = self.edits.get("own") or {}
            return [thing["mark"]] + [m for m, (item, _o) in enumerate(b.marks) if item["kind"] == "own" and things[item["id"]]["on"].get("mark") == thing["id"]]
        return [m for m, (_i, o) in enumerate(b.marks) if o["make"][0] == "running" and o["level"] == mark["level"] and abs(o["at"] - mark["at"]) < 1e-3]

    def dragged(self, things, start, now, free=False):
        if things[0]["mark"] is None:
            return self._follow(things[0]["view"], now[0] - start[0], now[1] - start[1], free)
        out, held = {}, self._pulled_own(things, start, now, free)
        for thing in things:
            b, at = self.blocks[thing["view"]], self.places[thing["view"]]
            p, q = ((e[0] - at[0], e[1] - at[1]) for e in (start, now))
            for m in self.together(thing):
                item, mark = b.marks[m]
                if item["kind"] == "own":
                    held.setdefault(item["id"], self.edits["own"][item["id"]])
                else:
                    out[item["id"]] = marks.moved(DRAG[mark["make"][0]](b, _here(b, item), mark, thing["part"], p, q, free), *at)
        for ident, own_thing in held.items():
            ident_of = own_thing["on"].get("mark")
            n = self.find(ident_of)["view"] if ident_of in out else None
            found = self.own.mark(own_thing, {ident_of: marks.moved(out[ident_of], *(-v for v in self.places[n]))} if n is not None else None)
            if found is None:
                return None
            out[ident] = marks.moved(found[1], *self.places[found[0]])
        return out if all(place.inside(m, self.room) for m in out.values()) else None

    def _pulled_own(self, things, start, now, free):
        out = {}
        for thing in things:
            item, mark = self.blocks[thing["view"]].marks[thing["mark"]]
            if item["kind"] == "own":
                at = self.places[thing["view"]]
                p, q = ((e[0] - at[0], e[1] - at[1]) for e in (start, now))
                out[item["id"]] = self.own.pulled(self.edits["own"][item["id"]], mark, thing["part"], p, q, free)
        return out

    def _follow(self, view, dx, dy, free):
        name, out = self.name(view), {}
        dx, dy = self._pulled(view, dx, dy, free)
        views = self._views(name, dx, dy)
        old, new = self.edits.get("views") or {}, views
        main = [next((v[n] for n in MAIN if n in v), (0.0, 0.0)) for v in (old, new)]
        for b, at in zip(self.blocks, self.places):
            was, now = (_shift(key(b), v, m) for v, m in zip((old, new), main))
            shift = now[0] - was[0], now[1] - was[1]
            if any(abs(d) > 1e-9 for d in shift):
                q = _extent(b, at, shift)
                if q[0] < self.room[0] or q[1] < self.room[1] or q[2] > self.room[2] or q[3] > self.room[3]:
                    return None
                out[key(b)] = shift
        if name == "iso":
            q = [v + d for v, d in zip(self.chosen["iso"]["box"], (dx, dy, dx, dy))]
            if q[0] < self.room[0] or q[1] < self.room[1] or q[2] > self.room[2] or q[3] > self.room[3]:
                return None
            out["iso"] = (dx, dy)
        return out

    def _views(self, name, dx, dy):
        out = copy.deepcopy(self.edits.get("views") or {})
        old = out.get(name) or (0.0, 0.0)
        out[name] = [round(old[0] + dx, 3), round(old[1] + dy, 3)]
        return out

    def _pulled(self, view, dx, dy, free):
        name = self.name(view)
        if name in ROW and not name.startswith("cut"):
            return dx, 0.0
        if name in COLUMN and not name.startswith("cut"):
            return 0.0, dy
        if name.startswith("cut") and name in ROW + COLUMN and not free:
            main = next((n for n, b in enumerate(self.blocks) if key(b) in MAIN), None)
            if main is not None:
                axis = 1 if name in ROW else 0
                off = self.places[view][axis] + (dx, dy)[axis] - self.places[main][axis]
                if abs(off) < 2 * STICK:
                    dx, dy = (dx - off, dy) if axis == 0 else (dx, dy - off)
        return dx, dy

    def moved(self, things, start, now, free=False):
        out, new = copy.deepcopy(self.edits), self.dragged(things, start, now, free)
        if new is None:
            return out
        if things[0]["mark"] is None:
            out["views"] = self._views(self.name(things[0]["view"]), *self._pulled(things[0]["view"], now[0] - start[0], now[1] - start[1], free))
            out["paper"] = self.paper
            return cleaned(out)
        if out.get("own"):
            out["own"].update(self._pulled_own(things, start, now, free))
        for thing in things:
            b, at = self.blocks[thing["view"]], self.places[thing["view"]]
            for item, _mark in b.marks:
                if item["id"] not in new or item["kind"] == "own":
                    continue
                mark = new.pop(item["id"])
                move = read(b, item, marks.moved(mark, -at[0], -at[1]))
                if mark["make"][0] == "title":
                    old = ((out.get("marks") or {}).get(item["id"]) or {}).get("move") or {"by": [0.0, 0.0]}
                    move = {"by": [old["by"][n] + now[n] - start[n] for n in (0, 1)]}
                out.setdefault("marks", {}).setdefault(item["id"], {}).update(move=keep._plain(move), of=_of(self.images, item, self.own.walls))
        return out

    def numbers(self, thing):
        if thing["mark"] is None or self.item(thing)["kind"] == "own":
            return []
        name, how, *_by = self.blocks[thing["view"]].marks[thing["mark"]][1]["make"]
        own = ((self.edits.get("marks") or {}).get(thing["id"]) or {}).get("tol") or {}
        return [dict(s, tol=own.get(s["key"], "")) for s in fits.spots(fits.bare(how["words"]))] if name in SIZED else []

    def number_at(self, thing, x, y):
        found, texts = self.numbers(thing), self.mark(thing)["texts"] if thing["mark"] is not None else ()
        if len(found) < 2:
            return found[0]["key"] if found else None
        left, low, words, size, angle = texts[0]
        along = (x - left) * math.cos(math.radians(angle)) + (y - low) * math.sin(math.radians(angle))
        middles = fits.middles(words, standard(), size)
        return min(found, key=lambda s: abs(along - middles[s["n"]]))["key"]

    def toleranced(self, things, key, kept):
        out = copy.deepcopy(self.edits)
        for thing in things:
            if any(s["key"] == key for s in self.numbers(thing)):
                own = out.setdefault("marks", {}).setdefault(thing["id"], {})
                own["tol"] = {k: v for k, v in {**(own.get("tol") or {}), key: kept}.items() if v}
                own["of"] = _of(self.images, self.item(thing), self.own.walls)
        return cleaned(out)

    def owned(self, thing):
        return (self.edits.get("own") or {}).get(thing["id"]) if thing["mark"] is not None else None

    def offered(self, new, x, y, near=2.0, knee=None):
        at = self.hit(x, y, near)
        views = range(len(self.blocks))
        away = lambda q: math.hypot(max(q[0] - x, 0.0, x - q[2]), max(q[1] - y, 0.0, y - q[3]))
        n = at["view"] if at and at["view"] != "iso" else min(views, key=lambda n: away(self.box(n)))
        found = self.own.touch(n, (x - self.places[n][0], y - self.places[n][1]), near, new["kind"])
        if found is None:
            return None
        new = dict(new, **found, stands=None)
        if "mark" in new["on"]:
            new["on"]["of"] = _of(self.images, next(item for item, _m in self.blocks[n].marks if item["id"] == new["on"]["mark"]), self.own.walls)
            new = self.own.best(new)
        elif knee and not new["on"].get("free"):
            _n, tip, _foot = self.own.at(new)
            dx, dy = knee[0] - self.places[n][0] - tip[0], knee[1] - self.places[n][1] - tip[1]
            new["stands"] = [round(dx, 3), round(dy, 3), 1 if dx >= 0 else -1]
        else:
            new = self.own.best(new, slide=False)
        mark = new and self.pictured(new)
        return (new, mark) if mark else None

    def pictured(self, new):
        mark = self.own.mark(new)
        return mark and marks.moved(mark[1], *self.places[mark[0]])

    def put(self, new):
        out = copy.deepcopy(self.edits)
        things = out.setdefault("own", {})
        ident = "own:%d" % (1 + max((int(k.rpartition(":")[2]) for k in things), default=0))
        things[ident] = keep._plain(new)
        return out, ident

    def told(self, ids, **fields):
        out = copy.deepcopy(self.edits)
        for ident in ids:
            out["own"][ident].update(fields)
        return out

    def hidden(self, things):
        out = copy.deepcopy(self.edits)
        for thing in things:
            if self.owned(thing):
                out["own"].pop(thing["id"])
            elif thing["mark"] is not None:
                out.setdefault("marks", {}).setdefault(thing["id"], {}).update(hide=True, of=_of(self.images, self.item(thing), self.own.walls))
        return out

    def shown(self, ids=None):
        out = copy.deepcopy(self.edits)
        for ident, change in (out.get("marks") or {}).items():
            if ids is None or ident in ids:
                change.pop("hide", None)
        return cleaned(out)

    def reset(self, things):
        out = copy.deepcopy(self.edits)
        for thing in things:
            if thing["mark"] is None:
                (out.get("views") or {}).pop(self.name(thing["view"]), None)
            else:
                (out.get("marks") or {}).get(thing["id"], {}).pop("move", None)
        return cleaned(out)


def without(edits, what):
    out = copy.deepcopy(edits)
    out["own"] = {k: v for k, v in (out.get("own") or {}).items() if v["kind"] != what}
    for change in (out.get("marks") or {}).values():
        change.pop(what, None)
    if what == "move":
        out.pop("views", None)
    return cleaned(out)


def cleaned(edits):
    own = {k: {n: v for n, v in change.items() if v} for k, change in (edits.get("marks") or {}).items()}
    out = {"marks": {k: v for k, v in own.items() if set(v) - {"of"}}, "views": {k: v for k, v in (edits.get("views") or {}).items() if any(v)}}
    out.update(paper=out["views"] and edits.get("paper"), own=edits.get("own"))
    return {k: v for k, v in out.items() if v}


def _off(p, s):
    dx, dy = s[2] - s[0], s[3] - s[1]
    size = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - s[0]) * dx + (p[1] - s[1]) * dy) / size)) if size > 1e-12 else 0.0
    return math.hypot(p[0] - s[0] - t * dx, p[1] - s[1] - t * dy)


def _along(line, x, y):
    if line[0] == "L":
        return _off((x, y), line[1:])
    if line[0] != "A":
        return min(_off((x, y), (*p, *q)) for p, q in zip(line[1], line[1][1:]))
    cx, cy, r, a, sweep = line[1:]
    turn = (math.degrees(math.atan2(y - cy, x - cx)) - a) % 360 if sweep >= 0 else (a - math.degrees(math.atan2(y - cy, x - cx))) % 360
    if turn <= abs(sweep):
        return abs(math.hypot(x - cx, y - cy) - r)
    return min(math.dist((x, y), (cx + r * math.cos(math.radians(d)), cy + r * math.sin(math.radians(d)))) for d in (a, a + sweep))


def _stuck(v, spots, free):
    near = min(spots, key=lambda s: abs(s - v), default=None)
    return near if near is not None and not free and abs(near - v) < STICK else v


def _lanes(b, mark):
    free, over, i = [], [], 0 if mark["make"][1]["level"] else 1
    lo, hi = sorted((mark["make"][1]["p"][i], mark["make"][1]["q"][i]))
    for _item, m in b.marks:
        if m is mark or m.get("level") != mark["level"] or "at" not in m or m["make"][0] == mark["make"][0] == "running" and abs(m["at"] - mark["at"]) < 1e-3:
            continue
        a, c = sorted((m["make"][1]["p"][i], m["make"][1]["q"][i]))
        (free if min(hi, c) - max(lo, a) < 0.5 else over).append(m["at"])
    free += [at + side * place.NEXT for at in over for side in (-1, 1)]
    return [at for at in free if all(abs(at - o) > 0.7 * place.NEXT for o in over)]


def _drag_size(b, item, mark, part, p, q, free):
    name, how, *_by = mark["make"]
    i = 0 if how["level"] else 1
    lo, hi = b.image()[1 - i], b.image()[3 - i]
    at = _stuck(how["at"] + q[1 - i] - p[1 - i], _lanes(b, mark) + [how["at"]], free)
    if hi < at < hi + 6 or lo - 6 < at < lo:
        at = at if free else hi + 6 if at > hi else lo - 6
    if name == "running" or part != "words":
        return _sized(b, item, mark, at)
    a, c = sorted((how["p"][i], how["q"][i]))
    return _sized(b, item, mark, at, _stuck(mark["t"] + q[i] - p[i], [(a + c) / 2, mark["t"]], free))


def _drag_leader(b, item, mark, part, p, q, free):
    rows = _anchors(b, item, mark)
    if part == "tip" and len(rows) + sum(r[2] > 0 for r in rows) > 1:
        own = min(rows, key=lambda r: math.dist(_on(r, q), q))
        knee = mark["knee"] if not mark["make"][1].get("root") else q
        return _led(mark, own, _on(own, q), knee)
    own = rows[_leader_read(b, item, mark)["of"]]
    knee = (mark["knee"][0] + q[0] - p[0], mark["knee"][1] + q[1] - p[1])
    if not free:
        knee = (knee[0], _stuck(knee[1], [m["knee"][1] for _i, m in b.marks if m is not mark and "knee" in m], False))
    return _led(mark, own, _on(own, knee) if own[2] else mark["tip"], knee)


def _drag_round(b, item, mark, part, p, q, free):
    name, how, dx, dy = mark["make"]
    x, y = (dx, dy) if name == "across" else (how["x"] + dx, how["y"] + dy)
    knee = mark["knee"]
    u, v = knee[0] + q[0] - p[0] - x, knee[1] + q[1] - p[1] - y
    deg, far = math.degrees(math.atan2(v, u)), math.hypot(u, v)
    if not free:
        deg = _stuck(deg, [round(deg / 15) * 15], False)
    if name == "across":
        return marks.remade(mark, deg=deg, reach=max(far, how["r"] + 3), way=1 if math.cos(math.radians(deg)) >= 0 else -1)
    return marks.remade(mark, deg=deg, reach=max(far - how["r"], 3.0))


def _drag_angle(b, item, mark, part, p, q, free):
    _name, how, dx, dy = mark["make"]
    turn = lambda e: math.degrees(math.atan2(e[1] - dy, e[0] - dx))
    r = max(how["r"] + math.hypot(q[0] - dx, q[1] - dy) - math.hypot(p[0] - dx, p[1] - dy), 6.0)
    share = how["share"]
    if part == "words" and how["b"] - how["a"] > 1e-6:
        share += ((turn(q) - turn(p) + 180) % 360 - 180) / (how["b"] - how["a"])
        if not 0 <= share <= 1:
            share = 1.5 if share > 1 else -0.5
        else:
            share = min(max(share, 0.05), 0.95)
            share = share if free else _stuck(share * 100, [50.0], False) / 100 if abs(share - 0.5) > 0.04 else 0.5
    return b.angle(r, how["a"], how["b"], how["words"], dx, dy, share, how["under"])


def _drag_gap(b, item, mark, part, p, q, free):
    how = mark["make"][1]
    d = math.dist(how["p"], how["q"])
    c, s = (how["q"][0] - how["p"][0]) / d, (how["q"][1] - how["p"][1]) / d
    reach = how["reach"] + (q[0] - p[0]) * c + (q[1] - p[1]) * s
    if reach < -d / 2:
        return marks.remade(mark, p=how["q"], q=how["p"], reach=max(-reach - d, 5.0), way=None)
    return marks.remade(mark, reach=max(reach, 5.0))


def _drag_cut(b, item, mark, part, p, q, free):
    name, how, *_by = mark["make"]
    upright = name == "cutting" or how["upright"]
    pull = (p[0] - q[0]) if upright else (q[1] - p[1])
    if name == "cutting" and part != "words":
        return marks.remade(mark, x=_through(b, item, how["x"] + q[0] - p[0]))
    middle = sum(b[2 if not upright else 3] + b[0 if not upright else 1] for b in mark["boxes"]) / 4
    end = int((p[1] if upright else p[0]) > middle)
    return marks.remade(mark, tail=[min(max(t + pull * (n == end or part != "words"), TAIL[0]), TAIL[1]) for n, t in enumerate(_tails(mark))])


def _drag_title(b, item, mark, part, p, q, free):
    how = mark["make"][1]
    return marks.remade(mark, x=how["x"] + q[0] - p[0], y=how["y"] + q[1] - p[1])


DRAG = {"linear": _drag_size, "running": _drag_size, "leader": _drag_leader, "region": _drag_round, "across": _drag_round, "angular": _drag_angle,
        "gap": _drag_gap, "cutting": _drag_cut, "cut_line": _drag_cut, "title": _drag_title}
