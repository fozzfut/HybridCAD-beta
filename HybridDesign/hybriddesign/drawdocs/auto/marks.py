# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Dimensions, leaders, hatching: first their geometry, in mm of the paper, then how it is drawn."""
import functools
import math

from .. import font
from ..eskd.eskd_pdf import S, ink_above, ink_below, shelf_base
from ..standards import current, say

ARROW = 3.5
OVER = 2.0
SIZE = 3.5


@functools.lru_cache(4096)
def _ink(printed, size):
    return font.width(printed, size), ink_below(printed, size), max(size, ink_above(printed, size)), shelf_base(printed, size)


def width(words, size=SIZE):
    return _ink(say(words), size)[0]


def top(words, size=SIZE):
    return _ink(say(words), size)[2]


def _base(words, size):
    return _ink(say(words), size)[3]


def _text(x, y, words, size, angle):
    w, low, high, _over = _ink(say(words), size)
    if angle == 0:
        box = (x, y - low, x + w, y + high)
    elif angle == 90:
        box = (x - high, y, x + low, y + w)
    else:
        a = math.radians(angle)
        c, s = math.cos(a), math.sin(a)
        pts = [(x + u * c - v * s, y + u * s + v * c) for u in (0, w) for v in (-low, high)]
        box = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
    return (x, y, words, size, angle), box


def _pieces(text, step=3.0):
    x, y, words, size, angle = text
    w, low, high, _over = _ink(say(words), size)
    c, s, n = math.cos(math.radians(angle)), math.sin(math.radians(angle)), max(1, math.ceil(w / step))
    out = []
    for k in range(n):
        pts = [(x + u * c - v * s, y + u * s + v * c) for u in (w * k / n, w * (k + 1) / n) for v in (-low, high)]
        out.append((min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))
    return out


def _made(out, name, **how):
    out["make"] = [name, how, 0.0, 0.0]
    return out


def made(name, how, dx=0.0, dy=0.0):
    return moved(MAKERS[name](**how), dx, dy)


def remade(mark, **changes):
    name, how, dx, dy = mark["make"]
    return made(name, {**how, **changes}, dx, dy)


def linear(p, q, at, words, level=True, t=None, size=SIZE, under=None, joins=(None, None)):
    how = dict(p=p, q=q, at=at, words=words, level=level, t=t, size=size, under=under, joins=joins)
    i = 0 if level else 1
    a, b = sorted((p[i], q[i]))
    room, w = b - a, max(width(words, size), width(under, size) if under else 0.0)
    if t is None:
        t = (a + b) / 2 if room >= w + 1 else b + ARROW + 1 + w / 2
    number = (t - w / 2, t + w / 2)
    between = number[0] > a and number[1] < b
    inward = room >= 2 * ARROW + 1 and (not between or min(number[0] - a, b - number[1]) >= ARROW + 0.3)
    lo, hi = (a, b) if inward else (a - ARROW - 2 if joins[0] is None else a, b + ARROW + 2 if joins[1] is None else b)
    if not between:
        lo, hi = min(lo, number[0] - 0.5), max(hi, number[1] + 0.5)
    pt = (lambda u, v: (u, v)) if level else (lambda u, v: (v, u))
    lines = []
    for e in (p, q):
        if abs(at - e[1 - i]) > 1e-6:
            lines.append((*e, *pt(e[i], at + (OVER if at > e[1 - i] else -OVER))))
    ext = len(lines)
    lines.append((*pt(lo, at), *pt(hi, at)))
    back, on = (180, 0) if level else (270, 90)
    arrows = [row for row, own in zip([(*pt(a, at), back if inward else on), (*pt(b, at), on if inward else back)], joins) if inward or own is None]
    dots = [pt(e, at) for e, own in zip((a, b), joins) if own == "dot"]
    base, start = _base(words, size), t - width(words, size) / 2
    texts = [_text(start, at + base, words, size, 0) if level else _text(at - base, start, words, size, 90)]
    if under:
        start = t - width(under, size) / 2
        drop = 1 + top(under, size)
        texts.append(_text(start, at - drop, under, size, 0) if level else _text(at + drop, start, under, size, 90))
    return _made({"lines": lines, "ext": ext, "arrows": arrows, "arcs": [], "texts": [t[0] for t in texts], "boxes": [t[1] for t in texts],
                  "ends": [tuple(p), tuple(q)], "level": level, "at": at, "t": t, "span": (lo, hi), "words": words, "dots": dots}, "linear", **how)


def running(p, q, at, words, level=True, way=1, start=None, zero=False, size=SIZE):
    i = 0 if level else 1
    a, c = p[i], q[i]
    pt = (lambda u, v: (u, v)) if level else (lambda u, v: (v, u))
    rows, lines, texts = [(q, words)] + ([(p, "0")] if zero else []), [], []
    for e, s in rows:
        w = width(s, size)
        lines.append((*e, *pt(e[i], at + way * (w + 2))))
        begin = at + 1 if way > 0 else at - 1 - w
        texts.append(_text(e[i] - _base(s, size), begin, s, size, 90) if level else _text(begin, e[i] + _base(s, size), s, size, 0))
    ext = len(lines)
    lines.append((*pt(a if start is None else start, at), *pt(c, at)))
    ring = zero and current().origin == "ring"
    return _made({"lines": lines, "ext": ext, "arrows": [(*pt(c, at), (0 if level else 90) + (0 if c > a else 180))],
                  "arcs": [(*pt(a, at), 1.5, 0, 360)] if ring else [], "texts": [t[0] for t in texts], "boxes": [t[1] for t in texts],
                  "ends": [tuple(p), tuple(q)], "level": level, "at": at, "span": tuple(sorted((a, c))), "words": words,
                  "dots": [pt(a, at)] if zero and not ring else []},
                 "running", p=p, q=q, at=at, words=words, level=level, way=way, start=start, zero=zero, size=size)


def leader(tip, knee, words, way=None, arrow=True, size=SIZE, more=(), dot=False, root=None):
    how = dict(tip=tip, knee=knee, words=words, way=way, arrow=arrow, size=size, more=more, dot=dot, root=root)
    way = way or (1 if knee[0] >= tip[0] else -1)
    w = max([width(s, size) for s in (words, *more)]) + 2
    x0 = knee[0] if way > 0 else knee[0] - w
    lines = [(*tip, *knee), (x0, knee[1], x0 + w, knee[1])] + ([(*root, *tip)] if root else [])
    texts, boxes = [], []
    for n, s in enumerate((words, *more)):
        y = knee[1] + _base(s, size) if n == 0 else knee[1] - 1 - top(s, size) - (n - 1) * (size + 1.5)
        text, box = _text(x0 + 1, y, s, size, 0)
        texts.append(text)
        boxes.append(box)
    arrows = [(*tip, math.degrees(math.atan2(tip[1] - knee[1], tip[0] - knee[0])))] if arrow and not dot else []
    out = {"lines": lines, "ext": 0, "arrows": arrows, "arcs": [], "texts": texts, "boxes": boxes, "tip": tuple(tip), "knee": tuple(knee), "words": words}
    out.update({"dots": [tuple(tip)]} if dot else {}, **{"root": tuple(root)} if root else {})
    return _made(out, "leader", **how)


def region(x, y, r, deg, reach, letter, size=5.0, under=None):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    out = leader((x + r * c, y + r * s), (x + (r + reach) * c, y + (r + reach) * s), letter, None, False, size)
    if under:
        (x0, y0, x1, _y), w = out["lines"][1], width(under)
        way = 1 if x0 >= x - 1e-9 else -1
        more = max(0.0, w + 2 - (x1 - x0))
        x0, x1 = (x0, x1 + more) if way > 0 else (x0 - more, x1)
        out["lines"][1] = (x0, y0, x1, y0)
        text, box = _text(x0 + 1, y0 - 1 - top(under), under, SIZE, 0)
        out["texts"].append(text)
        out["boxes"].append(box)
    pts = [(x + r * math.cos(math.radians(a)), y + r * math.sin(math.radians(a))) for a in range(0, 361, 15)]
    out.update(arcs=[(x, y, r, 0, 360)], chords=[(*p, *q) for p, q in zip(pts, pts[1:])])
    return _made(out, "region", x=x, y=y, r=r, deg=deg, reach=reach, letter=letter, size=size, under=under)


def across(r, deg, reach, words, way=None, size=SIZE):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    out = leader((-r * c, -r * s), (reach * c, reach * s), words, way or (1 if c >= 0 else -1), False, size)
    out["arrows"] = [(r * c, r * s, deg), (-r * c, -r * s, deg + 180)]
    out["tip"] = (r * c, r * s)
    return _made(out, "across", r=r, deg=deg, reach=reach, words=words, way=way, size=size)


def angular(r, a, b, words, size=SIZE, ends=(None, None), share=0.5, under=None):
    room, w = math.radians(b - a) * r, max(width(words, size), width(under, size) if under else 0.0)
    inward = room >= 2 * ARROW + 1
    more = math.degrees((ARROW + 2) / r)
    half = math.degrees(ARROW / 2 / r)
    lines = []
    for t, end in zip((a, b), ends):
        c, s = math.cos(math.radians(t)), math.sin(math.radians(t))
        lo, hi = (r - OVER, r + OVER) if end is None else (min(end, r - OVER if end >= r else r), max(end, r + OVER if end <= r else r))
        lines.append((lo * c, lo * s, hi * c, hi * s))
    half_w = math.degrees((w / 2 + 0.5) / r)

    def over(t):
        t = (t + 180) % 360 - 180
        return 1 if 1 < t < 179 or abs(t) > 179 else -1
    bent = lambda words: r - math.sqrt(max(r * r - width(words, size) ** 2 / 4, 0.0))

    def fits(t):
        near = r - _base(words, size) - bent(words) - top(words, size) if over(t) < 0 else r - 1 - bent(under) - 2 * top(under, size) if under else r
        return near > 1 and math.degrees(math.atan2(w / 2 + 0.7, near)) <= min(t - a, b - t)
    if inward and min(share, 1 - share) * room >= w / 2 + ARROW + 1 and fits(a + (b - a) * share):
        mid, span = a + (b - a) * share, (a, b)
    elif 0 <= share <= 1 and room >= w + 1 and fits((a + b) / 2):
        mid, span = (a + b) / 2, (a, b) if inward else (a - more, b + more)
    elif share < 0:
        mid = a - more - half_w
        span = (mid - half_w, b if inward else b + more)
    else:
        mid = b + more + half_w
        span = (a if inward else a - more, mid + half_w)
    arrows = []
    for t, way in ((a, -1), (b, 1)):
        turn = way if inward else -way
        x, y = r * math.cos(math.radians(t)), r * math.sin(math.radians(t))
        arrows.append((x, y, t - turn * half + 90 * turn))
    up = over(mid)
    turn = mid - 90 * up

    def text(words, over):
        half, rr = width(words, size) / 2, r + up * over
        return _text(rr * math.cos(math.radians(mid)) - half * math.cos(math.radians(turn)),
                     rr * math.sin(math.radians(mid)) - half * math.sin(math.radians(turn)), words, size, turn)
    rows = [text(words, _base(words, size) + (bent(words) if up < 0 else 0.0))]
    if under:
        rows.append(text(under, -1 - top(under, size) - (bent(under) if up > 0 else 0.0)))
    n = max(1, math.ceil((span[1] - span[0]) / 6), math.ceil(math.radians(span[1] - span[0]) * r / 12))
    pts = [(r * math.cos(t), r * math.sin(t)) for t in (math.radians(span[0] + (span[1] - span[0]) * m / n) for m in range(n + 1))]
    return _made({"lines": lines, "ext": 2, "arrows": arrows, "arcs": [(0.0, 0.0, r, span[0], span[1] - span[0])], "texts": [t[0] for t in rows],
                  "boxes": [b for t in rows for b in _pieces(t[0])], "words": words, "from": a, "to": b, "chords": [(*p, *q) for p, q in zip(pts, pts[1:])]},
                 "angular", r=r, a=a, b=b, words=words, size=size, ends=ends, share=share, under=under)


def gap(p, q, reach, words, way=None, under=None, size=SIZE):
    how = dict(p=p, q=q, reach=reach, words=words, way=way, under=under, size=size)
    d = math.dist(p, q)
    c, s = (q[0] - p[0]) / d, (q[1] - p[1]) / d
    knee = (q[0] + reach * c, q[1] + reach * s)
    inward, on = d >= 2 * ARROW + 1, math.degrees(math.atan2(s, c))
    start = p if inward else (p[0] - (ARROW + 2) * c, p[1] - (ARROW + 2) * s)
    way = way or (1 if c >= 0 else -1)
    w = max(width(words, size), width(under, size) if under else 0.0) + 2
    x0 = knee[0] if way > 0 else knee[0] - w
    rows = [_text(x0 + 1, knee[1] + _base(words, size), words, size, 0)]
    if under:
        rows.append(_text(x0 + 1, knee[1] - 1 - top(under, size), under, size, 0))
    arrows = [(*p, on + 180), (*q, on)] if inward else [(*p, on), (*q, on + 180)]
    return _made({"lines": [(*start, *knee), (x0, knee[1], x0 + w, knee[1])], "ext": 0, "arrows": arrows, "arcs": [], "texts": [t[0] for t in rows],
                  "boxes": [t[1] for t in rows], "ends": [tuple(p), tuple(q)], "words": words}, "gap", **how)


def cutting(x, r, letter, tail=9.0, size=5.0):
    w, how = width(letter, size), dict(x=x, r=r, letter=letter, tail=tail, size=size)
    tails = tail if isinstance(tail, (tuple, list)) else (tail, tail)
    out = {"lines": [], "ext": 0, "arrows": [], "arcs": [], "texts": [], "boxes": [], "thick": [], "heads": [], "words": letter, "x": x}
    for way in (1, -1):
        near, far, tail = way * (r + 1.5), way * (r + 9.5), tails[way > 0]
        y = far - way * 2.5
        out["thick"].append((x, near, x, far))
        out["lines"].append((x - tail, y, x - 4, y))
        out["heads"].append((x, y, 0))
        text, box = _text(x - tail - 1 - w, y - size / 2, letter, size, 0)
        out["texts"].append(text)
        out["boxes"].append(box)
    return _made(out, "cutting", **how)


def cut_line(at, lo, hi, letter, upright=True, tail=9.0, size=5.0):
    how = dict(at=at, lo=lo, hi=hi, letter=letter, upright=upright, tail=tail, size=size)
    if upright:
        return _made(moved(cutting(at, (hi - lo) / 2, letter, tail, size), 0.0, (lo + hi) / 2), "cut_line", **how)
    w = width(letter, size)
    out = {"lines": [], "ext": 0, "arrows": [], "arcs": [], "texts": [], "boxes": [], "thick": [], "heads": [], "words": letter, "y": at}
    for way, edge, tail in zip((-1, 1), (lo, hi), tail if isinstance(tail, (tuple, list)) else (tail, tail)):
        near, far = edge + way * 1.5, edge + way * 9.5
        x = far - way * 2.5
        out["thick"].append((near, at, far, at))
        out["lines"].append((x, at + tail, x, at + 4))
        out["heads"].append((x, at, 270))
        text, box = _text(x - w / 2, at + tail + 1, letter, size, 0)
        out["texts"].append(text)
        out["boxes"].append(box)
    return _made(out, "cut_line", **how)


def title(words, x, y, size=5.0, turned=False):
    w, r, lines, arcs = width(words, size), 0.6 * size, [], []
    left = x - (w + (2 * r + 2.0 if turned else 0.0)) / 2
    text, box = _text(left, y, words, size, 0)
    if turned:
        u, v = left + w + 2.0 + r, y + size / 2
        arcs.append((u, v, r, 100.0, 290.0))
        end = math.radians(30.0)
        tip = (u + r * math.cos(end), v + r * math.sin(end))
        for a in (30.0 - 90 - 5, 30.0 - 90 + 42):
            lines.append((*tip, tip[0] + 0.42 * size * math.cos(math.radians(a)), tip[1] + 0.42 * size * math.sin(math.radians(a))))
    return _made({"lines": lines, "ext": 0, "arrows": [], "arcs": arcs, "texts": [text], "boxes": [box], "words": words}, "title",
                 words=words, x=x, y=y, size=size, turned=turned)


def rough(tip, value="", how="", more="", turn=0.0, foot=None, knee=None, way=None, dot=False, size=SIZE):
    given = dict(tip=tip, value=value, how=how, more=more, turn=turn, foot=foot, knee=knee, way=way, dot=dot, size=size)
    (low, high), k, rows, ext = (size * v for v in current().rough), 1 / math.tan(math.radians(60)), [s for s in (value, more) if s], 0
    shelf = max(width(s, size) for s in rows) + 1.5 if rows else 0.0
    wide, lines, out = (low + high) * k + shelf, [], {"arrows": [], "arcs": [], "texts": [], "boxes": [], "words": value or more or "√"}
    if knee:
        way = way or (1 if tip is None or knee[0] >= tip[0] else -1)
        x0 = knee[0] if way > 0 else knee[0] - wide - 2
        lines += ([(*tip, *knee)] if tip else []) + [(x0, knee[1], x0 + wide + 2, knee[1])]
        (x, y), turn = (x0 + 1 + low * k, knee[1]), 0.0
        if tip:
            out.update(tip=tuple(tip), knee=tuple(knee), **{"dots": [tuple(tip)]} if dot else {})
            out["arrows"] += [] if dot else [(*tip, math.degrees(math.atan2(tip[1] - knee[1], tip[0] - knee[0])))]
    else:
        (x, y) = tip
        if foot:
            far = math.dist(foot, tip)
            lines.append((*foot, *(t + (t - f) / far * OVER for t, f in zip(tip, foot))))
            ext = 1
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    at = lambda u, v: (x + u * c - v * s, y + u * s + v * c)
    piece = lambda *p: lines.append((*at(*p[:2]), *at(*p[2:])))
    piece(-low * k, low, 0.0, 0.0)
    piece(0.0, 0.0, high * k, high)
    if how == "cut":
        piece(-low * k, low, low * k, low)
    elif how == "kept":
        out["arcs"].append((*at(0.0, 2 * low / 3), low / 3, 0, 360))
    if rows:
        piece(high * k, high, high * k + shelf, high)
    for words, base in ((value, high - 1 - top(value, size) if value else 0.0), (more, high + _base(more, size) if more else 0.0)):
        if words:
            text, box = _text(*at(high * k + 0.8, base), words, size, turn)
            out["texts"].append(text)
            out["boxes"] += [box] if turn % 90 == 0 else _pieces(text)
    return _made(dict(out, lines=lines, ext=ext), "rough", **given)


def text(x, y, rows, size=SIZE):
    made = [_text(x, y - n * (size + 2.0), s, size, 0) for n, s in enumerate(rows)]
    return _made({"lines": [], "ext": 0, "arrows": [], "arcs": [], "texts": [t[0] for t in made], "boxes": [t[1] for t in made], "words": rows[0]},
                 "text", x=x, y=y, rows=rows, size=size)


MAKERS = {f.__name__: f for f in (linear, running, leader, region, across, angular, gap, cutting, cut_line, title, rough, text)}


def every(mark):
    return mark["lines"] + mark.get("thick", []) + mark.get("chords", [])


def moved(mark, dx, dy):
    out = dict(mark)
    for k in ("lines", "thick", "chords"):
        if k in mark:
            out[k] = [(a + dx, b + dy, c + dx, d + dy) for a, b, c, d in mark[k]]
    for k in ("arrows", "heads"):
        if k in mark:
            out[k] = [(x + dx, y + dy, a) for x, y, a in mark[k]]
    out["arcs"] = [(x + dx, y + dy, *rest) for x, y, *rest in mark["arcs"]]
    out["texts"] = [(x + dx, y + dy, *rest) for x, y, *rest in mark["texts"]]
    out["boxes"] = [(a + dx, b + dy, c + dx, d + dy) for a, b, c, d in mark["boxes"]]
    for k in ("tip", "knee", "root"):
        if k in mark:
            out[k] = (mark[k][0] + dx, mark[k][1] + dy)
    if "ends" in mark:
        out["ends"] = [(x + dx, y + dy) for x, y in mark["ends"]]
    for k, d in (("x", dx), ("y", dy)):
        if k in mark:
            out[k] = mark[k] + d
    if "dots" in mark:
        out["dots"] = [(x + dx, y + dy) for x, y in mark["dots"]]
    if "make" in mark:
        name, how, x, y = mark["make"]
        out["make"] = [name, how, x + dx, y + dy]
    return out


def extent(mark):
    xs = [v for a, _b, c, _d in every(mark) for v in (a, c)] + [v for b in mark["boxes"] for v in (b[0], b[2])]
    ys = [v for _a, b, _c, d in every(mark) for v in (b, d)] + [v for b in mark["boxes"] for v in (b[1], b[3])]
    for x, y, r, a, sweep in mark["arcs"]:
        for k in range(9):
            t = math.radians(a + sweep * k / 8)
            xs.append(x + r * math.cos(t))
            ys.append(y + r * math.sin(t))
    return min(xs), min(ys), max(xs), max(ys)


def draw(sh, mark, drawn=None):
    t = sh.thin()
    for n, line in enumerate(mark["lines"]):
        if n < mark["ext"] and drawn is not None:
            for piece in _fresh(line, drawn):
                sh.line(*piece, t)
        else:
            sh.line(*line, t)
    for x, y, r, a, sweep in mark["arcs"]:
        if sweep == 360:
            sh.circle(x, y, r, t)
        else:
            sh.arc(x, y, r, a, sweep, t)
    for line in mark.get("thick", ()):
        sh.line(*line, 1.4 * S)
    for x, y, a in mark["arrows"]:
        sh.arrow(x, y, a, ARROW)
    for x, y, a in mark.get("heads", ()):
        sh.arrow(x, y, a, 5.0)
    for x, y in mark.get("dots", ()):
        sh.circle(x, y, 0.5, t, fill=0)
    for x, y, words, size, angle in mark["texts"]:
        sh.text(x, y, words, size, angle=angle)


def _fresh(line, drawn):
    x1, y1, x2, y2 = line
    if abs(x1 - x2) > 1e-6 and abs(y1 - y2) > 1e-6:
        return [line]
    upright = abs(x1 - x2) < 1e-6
    where = round(x1 if upright else y1, 3)
    free = [tuple(sorted((y1, y2) if upright else (x1, x2)))]
    for kind, at, a, b in drawn:
        if kind != upright or at != where:
            continue
        free = [p for lo, hi in free for p in ((lo, min(hi, a)), (max(lo, b), hi)) if p[1] - p[0] > 1e-3]
    span = sorted((y1, y2) if upright else (x1, x2))
    drawn.add((upright, where, *span))
    return [(x1, a, x1, b) if upright else (a, y1, b, y1) for a, b in free]


def broken(line, boxes, least=3.0):
    x1, y1, x2, y2 = line
    size = math.hypot(x2 - x1, y2 - y1)
    spans = [(0.0, 1.0)] if size > 1e-9 else []
    for b in boxes:
        t0, t1 = 0.0, 1.0
        for d, near, far in ((x2 - x1, b[0] - x1, b[2] - x1), (y2 - y1, b[1] - y1, b[3] - y1)):
            if abs(d) < 1e-9:
                if near > 0 or far < 0:
                    t1 = -1.0
                continue
            a, c = sorted((near / d, far / d))
            t0, t1 = max(t0, a), min(t1, c)
        if t1 > t0:
            spans = [p for a, c in spans for p in ((a, min(c, t0)), (max(a, t1), c)) if p[1] > p[0]]
    if len(spans) == 1 and spans[0] == (0.0, 1.0):
        return [line]
    return [(x1 + (x2 - x1) * a, y1 + (y2 - y1) * a, x1 + (x2 - x1) * c, y1 + (y2 - y1) * c) for a, c in spans if (c - a) * size > least]


def hatching(loops, step=2.0, angle=45.0, bare=()):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    turned = [[(x * c + y * s, y * c - x * s) for x, y in loop] for loop in loops if len(loop) > 2]
    if not turned:
        return []
    bare = [[(x * c + y * s, y * c - x * s) for x, y in ((b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3]))] for b in bare]

    def cut(polygon, v):
        out = []
        for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
            if (y0 <= v) != (y1 <= v):
                out.append(x0 + (v - y0) * (x1 - x0) / (y1 - y0))
        return out
    lo, hi = min(p[1] for q in turned for p in q), max(p[1] for q in turned for p in q)
    out, n = [], math.ceil(lo / step - 0.5)
    while (n + 0.5) * step < hi:
        v = (n + 0.5) * step
        n += 1
        xs = sorted(x for q in turned for x in cut(q, v))
        spans = [(a, b) for a, b in zip(xs[::2], xs[1::2])]
        for q in bare:
            gap = sorted(cut(q, v))
            if gap:
                spans = [p for a, b in spans for p in ((a, min(b, gap[0])), (max(a, gap[-1]), b))]
        out += [(a * c - v * s, a * s + v * c, b * c - v * s, b * s + v * c) for a, b in spans if b - a > 0.1]
    return out
