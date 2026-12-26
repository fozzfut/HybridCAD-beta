# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What stands on the paper already."""
import bisect
import math

import numpy as np

from ..eskd.eskd_pdf import seg_hits_box

PAD = 1.6


def path(cell, x1, y1, x2, y2, pad=1e-6):
    if x1 > x2:
        x1, y1, x2, y2 = x2, y2, x1, y1
    slope = (y2 - y1) / (x2 - x1) if x2 - x1 > 1e-6 else None
    for gx in range(math.floor((x1 - pad) / cell), math.floor((x2 + pad) / cell) + 1):
        if slope is None:
            lo, hi = (y1, y2) if y1 < y2 else (y2, y1)
        else:
            lo = y1 + slope * (min(max(x1, gx * cell - pad), x2) - x1)
            hi = y1 + slope * (min(max(x1, (gx + 1) * cell + pad), x2) - x1)
            if lo > hi:
                lo, hi = hi, lo
        for gy in range(math.floor((lo - pad) / cell), math.floor((hi + pad) / cell) + 1):
            yield gx, gy


class Ink:
    CELL = 4.0
    DOT = 0.25

    def __init__(self, segs=()):
        self.segs, self.cells, self.table = [], {}, None
        for p, q in segs:
            self.add(p, q)

    def add(self, p, q):
        row = (min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1]), p, q, len(self.segs))
        self.segs.append((p, q))
        self.table = None
        for c in path(self.CELL, *p, *q):
            self.cells.setdefault(c, []).append(row)

    def _picture(self):
        s = np.array([(*p, *q) for p, q in self.segs], dtype=float).reshape(-1, 4)
        lo = np.minimum(s[:, :2], s[:, 2:]).min(axis=0) - 1 if len(s) else np.zeros(2)
        size = (np.maximum(s[:, :2], s[:, 2:]).max(axis=0) + 1 - lo if len(s) else np.ones(2))
        n = (np.hypot(s[:, 2] - s[:, 0], s[:, 3] - s[:, 1]) / (self.DOT / 2)).astype(int) + 2
        own = np.repeat(np.arange(len(s)), n)
        t = (np.arange(len(own)) - np.repeat(np.cumsum(n) - n, n)) / (n[own] - 1)
        at = ((s[own, :2] + (s[own, 2:] - s[own, :2]) * t[:, None] - lo) / self.DOT).astype(int)
        wide, high = (int(v / self.DOT) + 2 for v in size)
        dots = np.zeros((high + 1, wide + 1), dtype=np.int32)
        for dx in (0, 1, 2):
            for dy in (0, 1, 2):
                dots[np.clip(at[:, 1] + dy, 1, high), np.clip(at[:, 0] + dx, 1, wide)] = 1
        self.corner, self.wide, self.high = (float(lo[0]), float(lo[1])), wide, high
        self.table = dots.cumsum(axis=0).cumsum(axis=1)

    def bare(self, box):
        if self.table is None:
            self._picture()
        (x, y), dot, table = self.corner, self.DOT, self.table
        i0, i1 = max(0, min(self.wide, math.floor((box[0] - x) / dot))), max(0, min(self.wide, math.floor((box[2] - x) / dot) + 1))
        j0, j1 = max(0, min(self.high, math.floor((box[1] - y) / dot))), max(0, min(self.high, math.floor((box[3] - y) / dot) + 1))
        return table.item(j1, i1) - table.item(j0, i1) - table.item(j1, i0) + table.item(j0, i0) == 0

    def hits(self, box, enough=math.inf):
        if self.bare(box):
            return 0
        x0, y0, x1, y1 = box
        cell, seen, n = self.CELL, set(), 0
        for gx in range(math.floor(x0 / cell), math.floor(x1 / cell) + 1):
            for gy in range(math.floor(y0 / cell), math.floor(y1 / cell) + 1):
                for row in self.cells.get((gx, gy), ()):
                    if row[0] > x1 or row[2] < x0 or row[1] > y1 or row[3] < y0 or row[6] in seen:
                        continue
                    seen.add(row[6])
                    if seg_hits_box(row[4], row[5], box):
                        n += 1
                        if n >= enough:
                            return n
        return n

    def along(self, p, q, pad=1e-6):
        x0, x1 = (p[0] - pad, q[0] + pad) if p[0] < q[0] else (q[0] - pad, p[0] + pad)
        y0, y1 = (p[1] - pad, q[1] + pad) if p[1] < q[1] else (q[1] - pad, p[1] + pad)
        seen, out = set(), []
        for c in path(self.CELL, *p, *q, pad):
            for row in self.cells.get(c, ()):
                if row[0] > x1 or row[2] < x0 or row[1] > y1 or row[3] < y0 or row[6] in seen:
                    continue
                seen.add(row[6])
                out.append((row[4], row[5]))
        return out


class Cut:
    STEP = 1.0

    def __init__(self, loops):
        self.edges = [(p, q) for loop in loops for p, q in zip(loop, loop[1:] + loop[:1])]
        self.rows = {}

    def _row(self, n):
        if n not in self.rows:
            y = (n + 0.5) * self.STEP
            self.rows[n] = sorted(p[0] + (y - p[1]) * (q[0] - p[0]) / (q[1] - p[1]) for p, q in self.edges if (p[1] < y) != (q[1] < y))
        return self.rows[n]

    def through(self, line):
        x1, y1, x2, y2 = line
        size = math.hypot(x2 - x1, y2 - y1)
        n = int(size / self.STEP) + 1
        inside = 0
        for i in range(n):
            t = (i + 0.5) / n
            inside += bisect.bisect(self._row(math.floor((y1 + (y2 - y1) * t) / self.STEP)), x1 + (x2 - x1) * t) % 2
        return size * inside / n


class Marks:
    CELL = 8.0

    def __init__(self):
        self.lines, self.boxes = {}, {}

    def add(self, mark, every):
        own = id(mark)
        for n, s in enumerate(every):
            row = (min(s[0], s[2]) - PAD, min(s[1], s[3]) - PAD, max(s[0], s[2]) + PAD, max(s[1], s[3]) + PAD, s, own, n < mark["ext"])
            for c in path(self.CELL, *s, PAD):
                self.lines.setdefault(c, []).append(row)
        for b in mark["boxes"]:
            for c in self._over((b[0] - PAD, b[1] - PAD, b[2] + PAD, b[3] + PAD)):
                self.boxes.setdefault(c, []).append((b, own))

    def drop(self, mark, every):
        own = id(mark)
        for s in every:
            for c in path(self.CELL, *s, PAD):
                self.lines[c] = [row for row in self.lines[c] if row[5] != own]
        for b in mark["boxes"]:
            for c in self._over((b[0] - PAD, b[1] - PAD, b[2] + PAD, b[3] + PAD)):
                self.boxes[c] = [row for row in self.boxes[c] if row[1] != own]

    def _over(self, box):
        cell = self.CELL
        for gx in range(math.floor(box[0] / cell), math.floor(box[2] / cell) + 1):
            for gy in range(math.floor(box[1] / cell), math.floor(box[3] / cell) + 1):
                yield gx, gy

    def words(self, box, but):
        x0, y0, x1, y1 = box
        return {id(b): b for c in self._over(box) for b, own in self.boxes.get(c, ()) if own != but and b[0] < x1 and b[2] > x0 and b[1] < y1 and b[3] > y0}.values()

    def through(self, box, but):
        x0, y0, x1, y1 = box
        found = {id(r): r for c in self._over(box) for r in self.lines.get(c, ()) if r[5] != but and r[0] < x1 and r[2] > x0 and r[1] < y1 and r[3] > y0}
        return sum(seg_hits_box(r[4][:2], r[4][2:], box) for r in found.values())

    def written(self, line, but, pad):
        x0, x1 = (line[0], line[2]) if line[0] < line[2] else (line[2], line[0])
        y0, y1 = (line[1], line[3]) if line[1] < line[3] else (line[3], line[1])
        found = {id(b): b for c in path(self.CELL, *line) for b, own in self.boxes.get(c, ())
                 if own != but and b[0] - pad < x1 and b[2] + pad > x0 and b[1] - pad < y1 and b[3] + pad > y0}
        return sum(seg_hits_box(line[:2], line[2:], (b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad)) for b in found.values())

    def near(self, line, but):
        x0, x1 = (line[0], line[2]) if line[0] < line[2] else (line[2], line[0])
        y0, y1 = (line[1], line[3]) if line[1] < line[3] else (line[3], line[1])
        found = {id(r): r for c in path(self.CELL, *line) for r in self.lines.get(c, ())
                 if r[5] != but and r[0] < x1 and r[2] > x0 and r[1] < y1 and r[3] > y0}
        return [(r[4], r[6]) for r in found.values()]
