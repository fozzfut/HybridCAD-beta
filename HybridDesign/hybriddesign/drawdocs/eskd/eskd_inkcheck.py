# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Check of a finished sheet by what is actually printed (GOST 2.304, GOST Р 2.316 p. 5.1: an inscription is clear; GOST 2.307 p. 5.31: a dimension number is not crossed by any line)."""
import math

import numpy as np

from .. import font, page as page_mod

DARK = 96


def _components(mask):
    todo = set(zip(*(a.tolist() for a in np.nonzero(mask))))
    comps = []
    while todo:
        y, x = todo.pop()
        stack, y0, y1, x0, x1, n = [(y, x)], y, y, x, x, 0
        while stack:
            cy, cx = stack.pop()
            n += 1
            y0 = min(y0, cy); y1 = max(y1, cy); x0 = min(x0, cx); x1 = max(x1, cx)
            for q in ((cy + dy, cx + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                if q in todo:
                    todo.discard(q)
                    stack.append(q)
        comps.append((y0, x0, y1, x1, n))
    return comps


def _extent(m):
    k = m["k"]
    if k == "line":
        x, y = (m["p"][0], m["p"][2]), (m["p"][1], m["p"][3])
    elif k == "circle":
        x, y = (m["c"][0] - m["r"], m["c"][0] + m["r"]), (m["c"][1] - m["r"], m["c"][1] + m["r"])
    else:
        x, y = [], []
        for s in m["d"]:
            if s[0] == "A": x += [s[1] - s[3], s[1] + s[3]]; y += [s[2] - s[3], s[2] + s[3]]
            elif s[0] != "Z": x.append(s[1]); y.append(s[2])
    w = m.get("w", 0.0) / 2
    return min(x) - w, min(y) - w, max(x) + w, max(y) + w


def _meet(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


class _Cells:
    def __init__(self, marks, size=20.0):
        self.size, self.cells, self.all = size, {}, [(m, _extent(m)) for m in marks]
        for i, (_m, b) in enumerate(self.all):
            for q in self._of(b): self.cells.setdefault(q, []).append(i)

    def _of(self, b):
        s = self.size
        return [(i, j) for i in range(int(b[0] // s), int(b[2] // s) + 1) for j in range(int(b[1] // s), int(b[3] // s) + 1)]

    def near(self, box):
        idx = sorted({i for q in self._of(box) for i in self.cells.get(q, ())})
        return [self.all[i][0] for i in idx if _meet(self.all[i][1], box)]


def _round(box):
    return tuple(round(v, 1) for v in box)


def check_page(pg, no=1, dpi=300, min_px=2):
    from .. import paint
    res, k = [], dpi / 25.4
    texts = [m for m in pg["marks"] if m["k"] == "text" and m["s"].strip()]
    graphics = _Cells([m for m in pg["marks"] if m["k"] != "text"])
    ink = []
    for i, m in enumerate(texts):
        chars = [(ch, b) for ch, b in page_mod.text_chars(m) if b is not None]
        if font.missing(m["s"]):
            res.append({"page": no, "kind": "missing_glyph", "text": m["s"], "bbox_mm": _round(_union([b for _c, b in chars]))
                        if chars else (0.0, 0.0, 0.0, 0.0), "detail": "no glyph for %s" % " ".join(font.missing(m["s"]))})
        if not chars:
            continue
        ink += [b + (i, ch) for ch, b in chars]
        x0, y0, x1, y1 = _union([b for _c, b in chars])

        x0, y0 = math.floor(x0 * k - 1) / k, math.floor(y0 * k - 1) / k
        x1, y1 = math.ceil(x1 * k + 1) / k, math.ceil(y1 * k + 1) / k
        under = graphics.near((x0, y0, x1, y1))
        if not under:
            continue
        both = (paint.ink(pg, [m], dpi, (x0, y0, x1, y1)) >= DARK) & (paint.ink(pg, under, dpi, (x0, y0, x1, y1)) >= DARK)
        if not both.any():
            continue
        for r0, c0, r1, c1, n in _components(both):
            if n >= min_px:
                res.append({"page": no, "kind": "text_on_line", "text": m["s"].strip(),
                            "bbox_mm": _round((x0 + c0 / k, y1 - (r1 + 1) / k, x0 + (c1 + 1) / k, y1 - r0 / k)),
                            "detail": "%d px at %d dpi (%.2f mm2)" % (n, dpi, n * (25.4 / dpi) ** 2)})
    ink.sort(key=lambda b: b[0])
    for i, a in enumerate(ink):
        for b in ink[i + 1:]:
            if b[0] >= a[2]:
                break
            if a[4] == b[4] or not _meet(a, b):
                continue
            box = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
            res.append({"page": no, "kind": "text_on_text", "text": "%s | %s" % (texts[a[4]]["s"].strip(), texts[b[4]]["s"].strip()),
                        "bbox_mm": _round(box), "detail": "glyph ink boxes overlap (%s, %s)" % (a[5], b[5])})
    return res


def _group(res, near_mm=2.0):
    out = []
    for r in res:
        for o in out:
            if o["page"] == r["page"] and o["kind"] == r["kind"] and o["text"] == r["text"]:
                a, b = o["bbox_mm"], r["bbox_mm"]
                if a[0] - near_mm <= b[2] and b[0] - near_mm <= a[2] and a[1] - near_mm <= b[3] and b[1] - near_mm <= a[3]:
                    o["bbox_mm"] = _union([a, b])
                    o["spots"] = o.get("spots", 1) + 1
                    break
        else:
            out.append(dict(r))
    return out


def check_pages(pages, dpi=300, min_px=2):
    return [x for i, pg in enumerate(pages, 1) for x in _group(check_page(pg, i, dpi, min_px))]
