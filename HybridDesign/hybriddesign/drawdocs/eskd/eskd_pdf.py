# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""ESKD sheets: frames, title blocks GOST 2.104 (forms 1, 2, 2a), specification GOST 2.106 (form 1/1a), text documents, drawing primitives (views, dimensions, leaders, tables, roughness sign)."""
import math

from .. import fits, font as _font, standards
from ..page import MM as mm, Canvas
from ..standards import say

FONT = "GOST"


class ContentRuleError(ValueError):
    pass


FORMATS = {"A4": (210, 297), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841)}
S = 0.7
STD_SIZES = [2.5, 3.5, 5, 7, 10, 14, 20]
CAP = _font.cap()


def ink_below(s, size=3.5):
    low = lambda words: max((-min(b[1], 0.0) for b in map(_font.bounds, words) if b), default=0.0) / CAP
    return max((low(words) * h - y for _x, y, words, h in _font.runs(say(s), size)[0]), default=0.0)


def ink_above(s, size=3.5):
    return max((y + _ink_top(ch) * h for _x, y, words, h in _font.runs(say(s), size)[0] for ch in words), default=0.0)


def _ink_top(ch):
    b = _font.bounds(ch)
    return max(b[3], 0.0) / CAP if b else (1.0 if _font.missing(ch) else 0.0)


def shelf_base(s, size=3.5, gap=0.5):
    return max(1.0, ink_below(s, size) + gap)


def missing_glyphs(s):
    return _font.missing(say(s))


S2 = 0.35
PAGE_TOL = 0.5
HATCH_STEP_RANGE = (1.0, 10.0)

HATCH_LINES_MAX = 10000

FORM1_ROLES = ("Разраб.", "Пров.", "Т. контр.", "", "Н. контр.", "Утв.")
FORM2_ROLES = ("Разраб.", "Пров.", "", "Н. контр.", "Утв.")


def hatch_lines(vmin, vmax, step, where):
    if not (isinstance(step, (int, float)) and not isinstance(step, bool) and math.isfinite(step) and step > 0):
        raise ContentRuleError("штриховка %s: шаг %r не положительное конечное число (ГОСТ 2.306-68, п. 6: от %s до %s мм)"
                               % (where, step, num(HATCH_STEP_RANGE[0], 1), num(HATCH_STEP_RANGE[1], 1)))
    span = vmax - vmin
    n = span / step
    if n > HATCH_LINES_MAX or vmin + step == vmin or vmax - step == vmax:
        raise ContentRuleError("штриховка %s: шаг %s мм на ширине %s мм даёт %s линий — больше предела %d (ГОСТ 2.306-68, "
                               "п. 6: шаг от %s до %s мм)" % (where, repr(step), num(span, 1),
                                                              ("%.0f" % n if n < 1e6 else "%.1e" % n) if math.isfinite(n) else "∞", HATCH_LINES_MAX,
                                                              num(HATCH_STEP_RANGE[0], 1), num(HATCH_STEP_RANGE[1], 1)))
    return math.ceil(n)


def paper_of(fmt):
    w, h = FORMATS[fmt]
    return (min(w, h), max(w, h)) if fmt == "A4" else (max(w, h), min(w, h))


def frame_of(fmt):
    return standards.current().frame(*paper_of(fmt))


def field_of(frame):
    x0, y0, x1, y1 = frame
    return x0 + 3, y0 + 3, x1 - 3, y1 - standards.current().head - 3


def block_size(kind="drawing"):
    return standards.current().block(kind)


def column_width():
    return block_size()[0] - 4.0


SHY = "­"

NAME_LINES = 4
LIT_CELLS = 3
CELL_LEAST = 55
SCALES =[(5, 1), (4, 1), (5, 2), (2, 1), (1, 1), (1, 2), (2, 5), (1, 4), (1, 5), (1, 10), (1, 20)]


def scale_text(sc):
    a, b = sc
    if b == 2 and a == 5: return "2,5:1"
    if a == 2 and b == 5: return "1:2,5"
    return "%d:%d" % (a, b)


def num(x, nd=2):
    if isinstance(x, int) and not isinstance(x, bool):
        return str(x)
    if not math.isfinite(x):
        raise ContentRuleError("число не конечное (%r) — его нельзя записать в документ" % (x,))
    s = ("%." + str(nd) + "f") % x
    s = s.rstrip("0").rstrip(".") if "." in s else s
    if s == "-0": s = "0"
    return s.replace(".", ",")


HATCH_MATERIALS = ("metal", "nonmetal")
_NONMETAL_RX = (r"\bPLA\b|\bABS\b|\bPETG?\b|\bASA\b|\bTPU\b|\bPA ?\d|\bPOM\b|\bPTFE\b|\bEPDM\b|\bNBR\b|резин|"
                r"полиамид|капролон|фторопласт|полиэтилен|полипропилен|поликарбонат|полиуретан|оргстекл|текстолит|"
                r"стеклотекстолит|гетинакс|пластмасс|пластик|нейлон|каучук|войлок|паронит|картон|кож[аи]")
_METAL_RX = (r"\bД1[69]Т?\b|\bАМг\d|\bАД\d|\bВ95|\bАК\d|алюмини|стал|\bСт\s?\d|\b\d{2}Х|\bХ1[78]|\b12Х18|\bAISI\b|"
             r"латун|\bЛ6\d|\bЛС\d|бронз|\bБр|\bМ[1-3]\b|медь|титан|\bВТ\d|чугун|\bСЧ\d|\bAl\b|\bsteel\b")


def hatch_material_of(text):
    import re as _re
    s = text if isinstance(text, str) else " ".join(str(v) for v in (text or {}).values()) if isinstance(text, dict) else ""
    if not s: return None
    if _re.search(_NONMETAL_RX, s, _re.I): return "nonmetal"
    if _re.search(_METAL_RX, s, _re.I): return "metal"
    return None


ARC_FIT_TOL = 0.01

ARC_MIN_SAG = 0.02

ARC_MAX_STEP = 30.0


def _circle3(a, b, c):
    ax, ay = a; bx, by = b; cx, cy = c
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12: return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    return ux, uy, math.hypot(ax - ux, ay - uy)


def _arc_of(pts, tol, sag_min=ARC_MIN_SAG):
    if len(pts) < 4: return None
    n = len(pts)
    c = _circle3(pts[0], pts[n // 3], pts[(2 * n) // 3])
    if c is None: return None
    cx, cy, r = c
    if any(abs(math.hypot(x - cx, y - cy) - r) > tol for x, y in pts): return None
    angs = [math.atan2(y - cy, x - cx) for x, y in pts]
    steps = [(b - a + math.pi) % (2 * math.pi) - math.pi for a, b in zip(angs, angs[1:])]
    if not all(st > 1e-9 for st in steps) and not all(st < -1e-9 for st in steps): return None
    if max(abs(st) for st in steps) > math.radians(ARC_MAX_STEP): return None
    sweep = sum(steps)
    if abs(sweep) > 2 * math.pi + 1e-6: return None
    sag = r * (1 - math.cos(min(abs(sweep), math.pi) / 2)) if abs(sweep) <= math.pi else r
    if sag < sag_min: return None
    return cx, cy, r, math.degrees(angs[0]), math.degrees(sweep)


def arc_runs(pts, tol=ARC_FIT_TOL):
    pts = [tuple(q) for q in pts]
    out, i, n = [], 0, len(pts)
    while i < n - 1:
        best = None
        j = i + 3
        while j < n and _arc_of(pts[i:j + 1], tol, sag_min=0.0) is not None:
            j += 1
        if j - 1 >= i + 3:
            a = _arc_of(pts[i:j], tol)
            if a is not None: best = (j - 1, a)
        if best is None:
            out.append(("L", pts[i], pts[i + 1])); i += 1
        else:
            j, a = best
            out.append(("A",) + a + (pts[i], pts[j])); i = j
    return out


def box_seg_dist(box, p, q):
    if seg_hits_box(p, q, box):
        return 0.0
    x0, y0, x1, y1 = box

    def pt_seg(a, b, c):
        dx, dy = c[0] - b[0], c[1] - b[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, ((a[0] - b[0]) * dx + (a[1] - b[1]) * dy) / L2))
        return math.hypot(a[0] - b[0] - t * dx, a[1] - b[1] - t * dy)
    pt_box = lambda a: math.hypot(max(x0 - a[0], 0.0, a[0] - x1), max(y0 - a[1], 0.0, a[1] - y1))
    corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
    return min([pt_box(p), pt_box(q)] + [pt_seg(c, p, q) for c in corners])


def seg_hits_box(p, q, box):
    x0, y0, x1, y1 = box
    (px, py), (qx, qy) = p, q
    dx, dy = qx - px, qy - py
    t0, t1 = 0.0, 1.0
    for pp, qq in ((-dx, px - x0), (dx, x1 - px), (-dy, py - y0), (dy, y1 - py)):
        if abs(pp) < 1e-12:
            if qq < 0: return False
        else:
            r = qq / pp
            if pp < 0:
                if r > t1: return False
                t0 = max(t0, r)
            else:
                if r < t0: return False
                t1 = min(t1, r)
    return t0 <= t1


class ImageBox(tuple):
    pass


def boxes_overlap(a, b, pad=0.0):
    return a[0] - pad < b[2] and b[0] - pad < a[2] and a[1] - pad < b[3] and b[1] - pad < a[3]


class SegGrid:
    def __init__(self, segs=(), cell=5.0):
        self.cell, self.g, self.segs = cell, {}, []
        for s in segs: self.add(*s)

    def add(self, p, q):
        i = len(self.segs); self.segs.append((p, q)); c = self.cell
        for gx in range(int(math.floor(min(p[0], q[0]) / c)), int(math.floor(max(p[0], q[0]) / c)) + 1):
            for gy in range(int(math.floor(min(p[1], q[1]) / c)), int(math.floor(max(p[1], q[1]) / c)) + 1):
                self.g.setdefault((gx, gy), []).append(i)

    def near(self, box):
        c = self.cell; seen = set()
        for gx in range(int(math.floor(box[0] / c)), int(math.floor(box[2] / c)) + 1):
            for gy in range(int(math.floor(box[1] / c)), int(math.floor(box[3] / c)) + 1):
                for i in self.g.get((gx, gy), ()):
                    if i not in seen:
                        seen.add(i)
                        yield self.segs[i]

    def along(self, p, q):
        c = self.cell; seen = set()
        (x0, y0), (x1, y1) = (p, q) if p[0] <= q[0] else (q, p)
        slope = (y1 - y0) / (x1 - x0) if x1 - x0 > 1e-9 else None
        for gx in range(int(math.floor(x0 / c)), int(math.floor(x1 / c)) + 1):
            if slope is None:
                lo, hi = y0, y1
            else:
                lo = y0 + slope * (max(x0, gx * c) - x0); hi = y0 + slope * (min(x1, (gx + 1) * c) - x0)
            if lo > hi: lo, hi = hi, lo
            for gy in range(int(math.floor(lo / c - 1e-6)), int(math.floor(hi / c + 1e-6)) + 1):
                for i in self.g.get((gx, gy), ()):
                    if i not in seen:
                        seen.add(i)
                        yield self.segs[i]

    def hits(self, box):
        c = self.cell; seen = set(); n = 0
        for gx in range(int(math.floor(box[0] / c)), int(math.floor(box[2] / c)) + 1):
            for gy in range(int(math.floor(box[1] / c)), int(math.floor(box[3] / c)) + 1):
                for i in self.g.get((gx, gy), ()):
                    if i in seen: continue
                    seen.add(i)
                    if seg_hits_box(self.segs[i][0], self.segs[i][1], box): n += 1
        return n


RA_CONTOUR_D = 4.5


class Sheet:
    def __init__(self, doc, fmt="A4", landscape=None, kind="drawing", tb=None, sheet_no=1, sheets=1):
        self.doc = doc
        w, h = FORMATS[fmt]
        if landscape is None:
            landscape = fmt != "A4"
        if landscape and w < h: w, h = h, w
        if not landscape and w > h: w, h = h, w
        self.std = standards.current()
        if fmt == "A4" and w > h and not (tb or {}).get("spec") and self.std.key == "eskd":
            doc.warnings.append("лист %d: формат А4 альбомный — недопустим (ГОСТ Р 2.104-2023, Б.5)" % (doc.pages,))
        self.w, self.h, self.fmt, self.kind = w, h, fmt, kind
        self.c = doc.c
        self.c.setPageSize((w * mm, h * mm))
        self.tb = tb or {}
        self.sheet_no, self.sheets = sheet_no, sheets
        self.x0, self.y0, self.x1, self.y1 = self.std.frame(w, h)
        self.std.draw_frame(self)

    def lw(self, t): self.c.setLineWidth(t * mm)

    def thin(self):
        return max(S2, 0.3 if self.fmt in ("A1", "A0") else 0.2)

    def anno(self):
        a = getattr(self, "_anno_rec", None)
        if a is None:
            a = self._anno_rec = {"dims": [], "leaders": [], "boxes": []}
        return a

    def line(self, x1, y1, x2, y2, t=S2, dash=None, color=None):
        c = self.c
        c.saveState()
        self.lw(t)
        if color: c.setStrokeColorRGB(*color)
        if dash: c.setDash([d * mm for d in dash], 0)
        c.line(x1 * mm, y1 * mm, x2 * mm, y2 * mm)
        c.restoreState()

    def poly(self, pts, t=S, dash=None, close=False, fill=None, arcs=False):
        if len(pts) < 2: return
        c = self.c
        c.saveState()
        self.lw(t)
        c.setLineCap(1); c.setLineJoin(1)
        if dash: c.setDash([d * mm for d in dash], 0)
        p = c.beginPath()
        p.moveTo(pts[0][0] * mm, pts[0][1] * mm)
        if arcs:
            ring = list(pts) + ([pts[0]] if close and tuple(pts[0]) != tuple(pts[-1]) else [])
            for pc in arc_runs(ring):
                if pc[0] == "L":
                    p.lineTo(pc[2][0] * mm, pc[2][1] * mm)
                else:
                    _, cx, cy, r, a0, sw = pc[:6]
                    p.arcTo((cx - r) * mm, (cy - r) * mm, (cx + r) * mm, (cy + r) * mm, startAng=a0, extent=sw)
                    self._arcs_drawn = getattr(self, "_arcs_drawn", 0) + 1
        else:
            for x, y in pts[1:]: p.lineTo(x * mm, y * mm)
        if close: p.close()
        if fill is not None:
            c.setFillGray(fill); c.drawPath(p, stroke=1, fill=1)
        else:
            c.drawPath(p, stroke=1, fill=0)
        c.restoreState()

    def rect(self, x, y, w, h, t=S):
        self.poly([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], t, close=True)

    def circle(self, x, y, r, t=S2, fill=None, dash=None):
        c = self.c
        c.saveState(); self.lw(t)
        if dash: c.setDash([d * mm for d in dash], 0)
        if fill is not None:
            c.setFillGray(fill); c.circle(x * mm, y * mm, r * mm, stroke=1, fill=1)
        else:
            c.circle(x * mm, y * mm, r * mm, stroke=1, fill=0)
        c.restoreState()

    def arc(self, x, y, r, a0, sweep, t=S2, dash=None):
        c = self.c
        c.saveState(); self.lw(t); c.setLineCap(1)
        if dash: c.setDash([d * mm for d in dash], 0)
        p = c.beginPath()
        p.moveTo((x + r * math.cos(math.radians(a0))) * mm, (y + r * math.sin(math.radians(a0))) * mm)
        p.arcTo((x - r) * mm, (y - r) * mm, (x + r) * mm, (y + r) * mm, startAng=a0, extent=sweep)
        c.drawPath(p, stroke=1, fill=0)
        c.restoreState()

    def chain_line(self, x1, y1, x2, y2, t=S2, dash=10.0, two_dots=False):
        L = math.hypot(x2 - x1, y2 - y1)
        if L < 1e-6: return
        ux, uy = (x2 - x1) / L, (y2 - y1) / L
        g, dot = (1.2, 0.4) if two_dots else (1.5, 0.5)
        G = (3 * g + 2 * dot) if two_dots else (2 * g + dot)
        best = None
        for n in range(1, 200, 2):
            D = (L - (n - 1) * G) / n
            if D < 5: break
            if D <= 30 and (best is None or abs(D - dash) < abs(best[1] - dash)): best = (n, D)
        if best is None:
            self.line(x1, y1, x2, y2, t); return
        n, D = best
        s = 0.0
        for i in range(n):
            self.line(x1 + ux * s, y1 + uy * s, x1 + ux * (s + D), y1 + uy * (s + D), t)
            s += D
            if i < n - 1:
                ndots = 2 if two_dots else 1
                q = s + g
                for _ in range(ndots):
                    self.line(x1 + ux * q, y1 + uy * q, x1 + ux * (q + dot), y1 + uy * (q + dot), t)
                    q += dot + g
                s += G

    def hatch(self, polys, step=2.0, angle=45.0, t=S2):
        a = math.radians(angle)
        ca, sa = math.cos(a), math.sin(a)

        rot = [[(x * ca + y * sa, -x * sa + y * ca) for x, y in pl] for pl in polys if len(pl) >= 3]
        if not rot: return 0
        vs = [q[1] for pl in rot for q in pl]

        hatch_lines(min(vs), max(vs), step, "на листе %s" % ((getattr(self, "tb", None) or {}).get("designation") or "чертежа"))
        v = math.floor(min(vs) / step) * step + step / 2
        nseg = 0
        while v < max(vs):
            xs = []
            for pl in rot:
                for i in range(len(pl)):
                    (u1, v1), (u2, v2) = pl[i], pl[(i + 1) % len(pl)]
                    if (v1 <= v < v2) or (v2 <= v < v1):
                        xs.append(u1 + (v - v1) * (u2 - u1) / (v2 - v1))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                ua, ub = xs[i], xs[i + 1]
                if ub - ua < 0.05: continue
                self.line(ua * ca - v * sa, ua * sa + v * ca, ub * ca - v * sa, ub * sa + v * ca, t)
                nseg += 1
            v += step
        return nseg

    def hatch_material(self, polys, material="metal", step=2.0, angle=45.0, t=None):
        t = self.thin() if t is None else t
        material = self.std.hatching(material)
        n = self.hatch(polys, step=step, angle=angle, t=t)
        if material == "nonmetal":
            n += self.hatch(polys, step=step, angle=angle + 90.0, t=t)
        elif material not in (None, "metal"):
            self.doc.warnings.append("штриховка «%s» не поддержана (ГОСТ 2.306 табл. 1: metal, nonmetal) — "
                                     "дано общее обозначение (черт. 1а)" % material)
        return n

    def layout(self, s, size=3.5, maxw=None, hscale=100, least=80):
        size = min(self.std.sizes, key=lambda h: abs(h - size))
        if maxw:
            low = min(size, STD_SIZES[0])
            for h in [h for h in self.std.sizes if low <= h <= size][::-1]:
                if self.twidth(s, h) <= maxw:
                    size = h
                    break
            else:
                size = low
                hscale = max(least, min(100, 100 * maxw / self.twidth(s, low)))
        return size, hscale, self.twidth(s, size) * hscale / 100.0

    def extent(self, x, y, s, size, align="left", angle=0, hscale=100):
        w = self.twidth(s, size) * hscale / 100.0
        u0 = {"center": -w / 2, "right": -w}.get(align, 0.0)
        v0, v1 = -ink_below(s, size), ink_above(s, size)
        corners = [(u0, v0), (u0 + w, v0), (u0, v1), (u0 + w, v1)]
        if angle:
            a = math.radians(angle)
            ca, sa = math.cos(a), math.sin(a)
            corners = [(u * ca - v * sa, u * sa + v * ca) for u, v in corners]
        xs, ys = [x + u for u, _v in corners], [y + v for _u, v in corners]
        return min(xs), min(ys), max(xs), max(ys)

    def on_page(self, box, s):
        x0, y0, x1, y1 = box
        if x0 < -PAGE_TOL or y0 < -PAGE_TOL or x1 > self.w + PAGE_TOL or y1 > self.h + PAGE_TOL:
            shown = s if len(s) <= 40 else s[:37] + "…"
            if self.doc.lenient:
                self.doc.warnings.append("печать: надпись «%s» выходит за край листа" % shown)
                return
            raise ContentRuleError("надпись «%s» выходит за край листа %s×%s мм (x %s…%s, y %s…%s мм) — текст был бы "
                                   "потерян за краем" % (shown, num(self.w, 1), num(self.h, 1), num(x0, 1), num(x1, 1),
                                                         num(y0, 1), num(y1, 1)))

    def text(self, x, y, s, size=3.5, align="left", angle=0, maxw=None, hscale=100, least=80):
        words, s = fits.bare(s), say(s)
        if say(words) != words: self.doc.said[words] = say(words)
        s = s.replace(SHY, "")
        size, hscale, w = self.layout(s, size, maxw, hscale, least)
        if maxw and w > maxw + 0.05:
            self.doc.warnings.append("печать: не помещается надпись «%s»: %s мм, а места %s мм" % (s, num(w, 1), num(maxw, 1)))
        if s.strip():
            self.on_page(self.extent(x, y, s, size, align, angle, hscale), s)
        miss = missing_glyphs(s)
        if miss:
            self.doc.warnings.append("печать: в шрифте нет знаков %s — напечатаются пустыми: %s" % (" ".join(miss), s))
        if _font.UP in s:
            a, start = math.radians(angle), {"center": -w / 2, "right": -w}.get(align, 0.0)
            for dx, dy, piece, h in _font.runs(s, size)[0]:
                dx = start + dx * hscale / 100.0
                self._put(x + dx * math.cos(a) - dy * math.sin(a), y + dx * math.sin(a) + dy * math.cos(a), piece, h, "left", angle, hscale)
        else:
            self._put(x, y, s, size, align, angle, hscale)

    def _put(self, x, y, s, size, align, angle, hscale):
        c = self.c
        c.saveState()
        c.setFont(FONT, size * mm / CAP)
        c.translate(x * mm, y * mm)
        if angle: c.rotate(angle)
        if hscale != 100: c.scale(hscale / 100.0, 1)
        if align == "center": c.drawCentredString(0, 0, s)
        elif align == "right": c.drawRightString(0, 0, s)
        else: c.drawString(0, 0, s)
        c.restoreState()

    def twidth(self, s, size=3.5):
        return _font.width(say(s).replace(SHY, ""), size)

    def wrap(self, s, width, size=3.5):
        words, lines, cur = say(s).split(" "), [], ""
        for w_ in words:
            t = (cur + " " + w_).strip()
            if self.twidth(t, size) <= width or not cur: cur = t
            else: lines.append(cur); cur = w_
        if cur: lines.append(cur)
        return lines

    def arrow(self, x, y, ang, L=3.5, W=None):
        if W is None: W = 2 * L * math.tan(math.radians(10))
        a = math.radians(ang)
        ux, uy = math.cos(a), math.sin(a)
        px, py = -uy, ux
        pts = [(x, y), (x - ux * L + px * W / 2, y - uy * L + py * W / 2), (x - ux * L - px * W / 2, y - uy * L - py * W / 2)]
        c = self.c
        c.saveState(); c.setFillGray(0)
        p = c.beginPath(); p.moveTo(pts[0][0] * mm, pts[0][1] * mm)
        for q in pts[1:]: p.lineTo(q[0] * mm, q[1] * mm)
        p.close(); c.drawPath(p, stroke=0, fill=1); c.restoreState()

    ARROW_L = 3.5
    EXT_OVER = 2.0

    def dim_linear(self, p1, p2, off, txt, horizontal=None, size=3.5, view=None, at=None, text_at="max", text_c=None):
        (x1, y1), (x2, y2) = p1, p2
        if horizontal is None: horizontal = abs(x2 - x1) >= abs(y2 - y1)
        t = self.thin()
        AL, EX = self.ARROW_L, self.EXT_OVER
        tw = self.twidth(txt, size)
        segs, ext = [], []

        def ln(a, b, c_, d):
            self.line(a, b, c_, d, t); segs.append(((a, b), (c_, d)))

        def ln_ext(a, b, c_, d):
            drawn = self.anno().setdefault("ext_drawn", [])
            vert = abs(a - c_) < 1e-6
            k0, k1 = sorted((b, d)) if vert else sorted((a, c_))
            pos = a if vert else b
            free = [(k0, k1)]
            for v_, e0, e1 in drawn:
                if v_ != vert or abs(e0[0] - pos) > 1e-3: continue
                nxt = []
                for f0, f1 in free:
                    if e0[2] <= f0 or e0[1] >= f1: nxt.append((f0, f1)); continue
                    if f0 < e0[1]: nxt.append((f0, e0[1]))
                    if e0[2] < f1: nxt.append((e0[2], f1))
                free = nxt
            for f0, f1 in free:
                if f1 - f0 > 1e-3:
                    if vert: self.line(pos, f0, pos, f1, t)
                    else: self.line(f0, pos, f1, pos, t)
            drawn.append((vert, (pos, k0, k1), None))
            segs.append(((a, b), (c_, d)))
        if horizontal:
            if at is not None: yd = at
            elif abs(y1 - y2) < 1e-6: yd = y1 + off
            else: yd = (max(y1, y2) + off) if off > 0 else (min(y1, y2) + off)
            for (x, y) in (p1, p2):
                s = 1 if yd > y else -1
                if abs(yd - y) > 1e-6: ln_ext(x, y, x, yd + s * EX); ext.append(segs[-1])
            xa, xb = min(x1, x2), max(x1, x2)
            L = xb - xa
            if L >= tw + 2 * AL + 2:
                ln(xa, yd, xb, yd)
                self.arrow(xa, yd, 180); self.arrow(xb, yd, 0)
                tx0 = (xa + xb) / 2 - tw / 2
                if text_c is not None: tx0 = min(max(text_c - tw / 2, xa + AL + 0.5), xb - AL - 0.5 - tw)
                mode = "inside"
            else:
                e = AL + 2
                if L >= tw + 2:
                    ln(xa - e, yd, xb + e, yd); tx0 = (xa + xb) / 2 - tw / 2; mode = "outside"
                    if text_c is not None: tx0 = min(max(text_c - tw / 2, xa + 0.5), xb - 0.5 - tw)
                elif text_at == "min":
                    tx0 = xa - AL - 1.0 - tw
                    ln(tx0 - 0.5, yd, xb + e, yd); mode = "outside_text_out"
                else:
                    tx0 = xb + AL + 1.0
                    ln(xa - e, yd, tx0 + tw + 0.5, yd); mode = "outside_text_out"
                self.arrow(xa, yd, 0); self.arrow(xb, yd, 180)
            gd = shelf_base(txt, size)
            self.text(tx0, yd + gd, txt, size)
            box = (tx0, yd + gd, tx0 + tw, yd + gd + size)
            rec = {"horizontal": True, "pos": yd, "a": xa, "b": xb, "p1": p1, "p2": p2}
        else:
            if at is not None: xd = at
            else: xd = (min(x1, x2) - off) if off > 0 else (max(x1, x2) - off)
            for (x, y) in (p1, p2):
                s = 1 if xd > x else -1
                if abs(xd - x) > 1e-6: ln_ext(x, y, xd + s * EX, y); ext.append(segs[-1])
            ya, yb = min(y1, y2), max(y1, y2)
            L = yb - ya
            if L >= tw + 2 * AL + 2:
                ln(xd, ya, xd, yb)
                self.arrow(xd, ya, 270); self.arrow(xd, yb, 90)
                ty0 = (ya + yb) / 2 - tw / 2; mode = "inside"
                if text_c is not None: ty0 = min(max(text_c - tw / 2, ya + AL + 0.5), yb - AL - 0.5 - tw)
            else:
                e = AL + 2
                if L >= tw + 2:
                    ln(xd, ya - e, xd, yb + e); ty0 = (ya + yb) / 2 - tw / 2; mode = "outside"
                    if text_c is not None: ty0 = min(max(text_c - tw / 2, ya + 0.5), yb - 0.5 - tw)
                elif text_at == "min":
                    ty0 = ya - AL - 1.0 - tw
                    ln(xd, ty0 - 0.5, xd, yb + e); mode = "outside_text_out"
                else:
                    ty0 = yb + AL + 1.0
                    ln(xd, ya - e, xd, ty0 + tw + 0.5); mode = "outside_text_out"
                self.arrow(xd, ya, 90); self.arrow(xd, yb, 270)
            gd = shelf_base(txt, size)
            self.text(xd - gd, ty0, txt, size, angle=90)
            box = (xd - gd - size, ty0, xd - gd, ty0 + tw)
            rec = {"horizontal": False, "pos": xd, "a": ya, "b": yb, "p1": p1, "p2": p2}
        dline = [s_ for s_ in segs if s_ not in ext]
        rec.update({"text": txt, "mode": mode, "segs": segs, "box": box, "view": view, "ext": ext, "dline": dline})
        self.anno()["dims"].append(rec)
        return rec

    def leader_pos(self, x, y, xt, yt, label, size=5, end="dot", shelf=None):
        t = self.thin()
        if end == "dot": self.circle(x, y, 0.5, t, fill=0)
        self.line(x, y, xt, yt, t)
        w = max(self.twidth(label, size) + 2, 6)
        right = (xt >= x) if shelf is None else (shelf == "right")
        x0 = xt if right else xt - w
        self.line(x0, yt, x0 + w, yt, t)
        b = shelf_base(label, size)
        self.text(x0 + w / 2 - self.twidth(label, size) / 2, yt + b, label, size)
        self.anno()["leaders"].append({"seg": ((x, y), (xt, yt)), "shelf": ((x0, yt), (x0 + w, yt)), "labels": [label],
                                       "box": (x0, yt, x0 + w, yt + b + size)})

    def leader_stack(self, x, y, xt, yt, labels, size=5, end="dot", step=None, shelf=None):
        t = self.thin()
        step = step or (size + 3)
        if end == "dot": self.circle(x, y, 0.5, t, fill=0)
        self.line(x, y, xt, yt, t)
        w = max(max(self.twidth(l, size) for l in labels) + 2, 6)
        right = (xt >= x) if shelf is None else (shelf == "right")
        x0 = xt if right else xt - w
        n = len(labels)
        top = yt + (n - 1) * step
        xv = xt
        self.line(xv, yt, xv, top, t)
        for i, lb in enumerate(labels):
            yy = top - i * step
            self.line(x0, yy, x0 + w, yy, t)
            self.text(x0 + w / 2 - self.twidth(lb, size) / 2, yy + shelf_base(lb, size), lb, size)
        self.anno()["leaders"].append({"seg": ((x, y), (xt, yt)), "shelf": ((x0, yt), (x0 + w, top)), "labels": list(labels),
                                       "box": (x0, yt, x0 + w, top + max(shelf_base(l, size) for l in labels) + size)})

    def roughness_corner(self, txt="Ra 3,2", bracket=False, method="none", gap=7.0, star=False):
        h, vs, t = 5.0, 5, 0.5
        k = 1 / math.tan(math.radians(60))
        top = self.y1 - gap
        xr = self.x1 - gap
        if star:
            ws = self.twidth("*", vs)
            xr = self.x1 - max(5.5, gap - ws - 0.5)
            self.text(xr - ws, top - 3.0, "*", vs)
            self.anno()["boxes"].append(("roughness_star", (xr - ws, top - 3.0, xr, top + 2.0)))
            xr -= ws + 0.5
        if bracket:
            hb = 3.5
            wr = self.twidth(")", 7); wl = self.twidth("(", 7)
            sw = 3 * hb * k
            y_tip = top - 2 * h
            self.text(xr - wr, y_tip, ")", 7)
            self._sign(xr - wr - 0.6 - 2 * hb * k, y_tip + 0.8, hb, None, "none", S2)
            self.text(xr - wr - 1.2 - sw - wl, y_tip, "(", 7)
            self.anno()["boxes"].append(("roughness_bracket", (xr - wr - wl - sw - 1.2, y_tip, xr, y_tip + 2 * hb)))
            xr -= wr + wl + sw + 1.2 + 2.0
        if method == "not_processed": txt = None
        tw = self.twidth(txt, vs) if txt else 0
        right = (tw + 1.5) if txt else 0
        x0 = xr - right - 2 * h * k
        self._sign(x0, top - 2 * h, h, txt, method, t, vs)
        self.anno()["boxes"].append(("roughness", (x0 - h * k, top - 2 * h, xr, top)))

    def _sign(self, x, y, h, txt=None, method="none", t=S2, size=3.5, contour=False):
        k = 1 / math.tan(math.radians(60))
        x0, y0 = x, y
        x1, y1 = x0 - h * k, y0 + h
        x2, y2 = x0 + 2 * h * k, y0 + 2 * h
        self.poly([(x1, y1), (x0, y0), (x2, y2)], t)
        if method == "remove":
            self.line(x1, y1, x0 + h * k, y1, t)
        elif method in ("no_removal", "not_processed"):
            self.circle(x0, y0 + 2 * h / 3, h / 3, t)
        if contour:
            r = RA_CONTOUR_D / 2
            cx, cy = x2 + r * 0.5, y2 + r * math.sqrt(3) / 2
            self.circle(cx, cy, r, t)
            x2, y2 = cx + r, cy
        if txt:
            w = self.twidth(txt, size)
            self.line(x2, y2, x2 + w + 1.5, y2, t)
            self.text(x2 + 0.8, y2 - size - 1.2, txt, size)

    def base_symbol(self, x, y, ang, letter, h=3.5, size=None, link=7.0):
        t = self.thin()
        size = size or h
        a = math.radians(ang)
        ux, uy = math.cos(a), math.sin(a)
        px, py = -uy, ux
        side = h
        th = side * math.sqrt(3) / 2
        c = self.c
        c.saveState(); c.setFillGray(0)
        p = c.beginPath()
        p.moveTo((x + px * side / 2) * mm, (y + py * side / 2) * mm)
        p.lineTo((x - px * side / 2) * mm, (y - py * side / 2) * mm)
        p.lineTo((x + ux * th) * mm, (y + uy * th) * mm)
        p.close(); c.drawPath(p, stroke=0, fill=1); c.restoreState()
        F = 2 * h
        ax, ay = x + ux * (th + link), y + uy * (th + link)
        if link > 0: self.line(x + ux * th, y + uy * th, ax, ay, t)

        cx = ax + ux * F / 2 * (1 if abs(ux) > 1e-9 else 0)
        cy = ay + uy * F / 2 * (1 if abs(uy) > 1e-9 else 0)
        if abs(ux) > 1e-9 and abs(uy) > 1e-9:
            cx, cy = ax + ux * F / 2 * math.sqrt(2), ay + uy * F / 2 * math.sqrt(2)
        self.rect(cx - F / 2, cy - F / 2, F, F, t)
        self.text(cx - self.twidth(letter, size) / 2, cy - size / 2, letter, size)
        frame = (cx - F / 2, cy - F / 2, cx + F / 2, cy + F / 2)
        tri = (min(x - abs(px) * side / 2, x + ux * th), min(y - abs(py) * side / 2, y + uy * th),
               max(x + abs(px) * side / 2, x + ux * th), max(y + abs(py) * side / 2, y + uy * th))
        self.anno()["boxes"].append(("base", frame))
        self.anno()["boxes"].append(("base_tri", tri))
        self.anno().setdefault("bases", []).append({"letter": letter, "tip": (x, y), "frame": frame, "link": link,
                                                    "dir": (ux, uy), "line": ((x + ux * th, y + uy * th), (ax, ay))})
        return frame

    GT_SYMBOLS = ("flatness", "straightness", "parallelism", "perpendicularity")

    def _gt_symbol(self, kind, x0, y0, c, t):
        m = c * 0.25; L = c - 2 * m; sk = L * 0.35
        if kind == "flatness":
            y1, y2 = y0 + c * 0.38, y0 + c * 0.62
            self.poly([(x0 + m, y1), (x0 + c - m - sk, y1), (x0 + c - m, y2), (x0 + m + sk, y2)], t, close=True)
        elif kind == "straightness":
            self.line(x0 + m, y0 + c / 2, x0 + c - m, y0 + c / 2, t)
        elif kind == "parallelism":
            for dx in (-0.12 * c, 0.12 * c):
                self.line(x0 + c / 2 + dx - sk / 2, y0 + m, x0 + c / 2 + dx + sk / 2, y0 + c - m, t)
        elif kind == "perpendicularity":
            self.line(x0 + m, y0 + m, x0 + c - m, y0 + m, t)
            self.line(x0 + c / 2, y0 + m, x0 + c / 2, y0 + c - m, t)

    def tol_frame_size(self, cells, h=3.5):
        F = 2 * h
        return F + sum(max(F, self.twidth(c_, h) + 3.0) for c_ in cells[1:]), F

    def tol_frame(self, x, y, ang, cells, link=7.0, h=3.5):
        t = self.thin()
        a = math.radians(ang); ux, uy = math.cos(a), math.sin(a)
        W, F = self.tol_frame_size(cells, h)
        ex, ey = x + ux * link, y + uy * link
        if abs(uy) >= abs(ux):
            fx0 = ex - W / 2; fy0 = ey if uy > 0 else ey - F
        else:
            fx0 = ex if ux > 0 else ex - W; fy0 = ey - F / 2
        self.line(x, y, ex, ey, t)
        self.arrow(x, y, ang + 180)
        self.rect(fx0, fy0, W, F, t)
        self._gt_symbol(cells[0], fx0, fy0, F, t)
        xx = fx0 + F
        for c_ in cells[1:]:
            w_ = max(F, self.twidth(c_, h) + 3.0)
            self.line(xx, fy0, xx, fy0 + F, t)
            self.text(xx + (w_ - self.twidth(c_, h)) / 2, fy0 + (F - h) / 2, c_, h)
            xx += w_
        box = (fx0, fy0, fx0 + W, fy0 + F)
        self.anno()["boxes"].append(("tol", box))
        self.anno().setdefault("tols", []).append({"tip": (x, y), "frame": box, "cells": list(cells),
                                                   "line": ((x, y), (ex, ey))})
        return box

    def ra_mark_size(self, txt, method="none", h=3.5, contour=False):
        k = 1 / math.tan(math.radians(60))
        r = RA_CONTOUR_D / 2 if contour else 0.0
        return 3 * h * k + (self.twidth(txt, h) + 1.5 if txt else 0) + 2.0 + 1.5 * r, 2 * h + r * (1 + math.sqrt(3) / 2)

    def ra_mark(self, x, y, ang, txt=None, method="none", link=7.0, h=3.5, star=False, contour=False):
        t = self.thin()
        a = math.radians(ang); ux, uy = math.cos(a), math.sin(a)
        txt = (txt + "*" if star and txt else txt)
        W, H = self.ra_mark_size(txt, method, h, contour)
        ex, ey = x + ux * link, y + uy * link
        sx0 = ex if ux >= -1e-9 else ex - W
        self.line(x, y, ex, ey, t)
        self.arrow(x, y, ang + 180)
        self.line(sx0, ey, sx0 + W, ey, t)
        kk = 1 / math.tan(math.radians(60))
        self._sign(sx0 + 1.0 + h * kk, ey, h, txt if method != "not_processed" else None, method, t, contour=contour)
        box = (sx0, ey, sx0 + W, ey + H)
        self.anno()["boxes"].append(("ra", box))
        return box

    def section_line(self, pa, pb, view_dir, letter, stroke=10.0, size=7, avoid=None, grid=None):
        (xa, ya), (xb, yb) = pa, pb
        L = math.hypot(xb - xa, yb - ya)
        ux, uy = (xb - xa) / L, (yb - ya) / L
        vx, vy = view_dir
        tk = S * 1.4
        out = []
        for (x, y, sx, sy) in ((xa, ya, -ux, -uy), (xb, yb, ux, uy)):
            xe, ye = x + sx * stroke, y + sy * stroke
            self.line(x, y, xe, ye, tk)

            tx, ty = xe - sx * 2.5, ye - sy * 2.5
            self.line(tx - vx * 10, ty - vy * 10, tx - vx * 5, ty - vy * 5, self.thin())
            self.arrow(tx, ty, math.degrees(math.atan2(vy, vx)), L=5.0, W=2 * 5 * math.tan(math.radians(10)))
            own = [((x, y), (xe, ye)), ((tx - vx * 10, ty - vy * 10), (tx, ty))]
            self.anno().setdefault("cut_segs", []).extend(own)

            self.anno().setdefault("cut_ends", []).append({"stroke": own[0], "tail": own[1][0], "tip": (tx, ty), "head": 5.0})
            lx, ly = self.letter_spot(letter, size, (xe, ye), (sx, sy), (tx - vx * 10, ty - vy * 10), (vx, vy),
                                      avoid, grid, own)
            self.text(lx - self.twidth(letter, size) / 2, ly - size / 2, letter, size)
            out.append((lx, ly))
        return out

    LETTER_AT_HEAD = True

    def letter_spot(self, txt, size, end, sdir, tail, vdir, avoid=None, grid=None, own=(), first=None):
        w = self.twidth(txt, size); h = size
        (xe, ye), (sx, sy), (qx, qy), (vx, vy) = end, sdir, tail, vdir
        hw = abs(sx) * w / 2 + abs(sy) * h / 2
        hv = abs(vx) * w / 2 + abs(vy) * h / 2
        cands = [first or (xe + sx * 1.5 - vx * 6, ye + sy * 1.5 - vy * 6)]
        for d in (1.5, 4.0, 7.0, 10.0, 14.0, 19.0):
            cands.append((xe + sx * (d + hw) - vx * 6, ye + sy * (d + hw) - vy * 6))
        for d in (1.0, 3.0, 6.0, 10.0):
            for f in (0.0, 1.0, -1.0):
                cands.append((qx - vx * (d + hv) + sx * f * hw, qy - vy * (d + hv) + sy * f * hw))
        mx, my, = (qx + (xe - sx * 2.5)) / 2, (qy + (ye - sy * 2.5)) / 2
        for f in (1.0, -1.0):
            cands.append((mx + sx * f * (hw + 1.5), my + sy * f * (hw + 1.5)))
        tx, ty = xe - sx * 2.5, ye - sy * 2.5
        for r in (6.0, 8.0, 10.0, 12.0, 14.0, 17.0, 20.0):
            for a in range(0, 360, 15):
                cands.append((tx + r * math.cos(math.radians(a)), ty + r * math.sin(math.radians(a))))
        if self.LETTER_AT_HEAD:
            def gap_own(c):
                b_ = (c[0] - w / 2, c[1] - h / 2, c[0] + w / 2, c[1] + h / 2)
                return min([box_seg_dist(b_, p_, q_) for p_, q_ in own] or [0.0])
            cv_ = lambda c: (c[0] - xe) * vx + (c[1] - ye) * vy
            near = [c for c in cands if cv_(c) < 0 and gap_own(c) <= size + 1e-9]
            mirrored = []
            for c in near:
                cv = (c[0] - xe) * vx + (c[1] - ye) * vy
                mirrored.append((c[0] - 2 * cv * vx, c[1] - 2 * cv * vy))
            cands = near + mirrored + [c for c in cands if c not in near]
        boxes = list(avoid or []) + [b for k_, b in self.anno()["boxes"] if k_ == "section_letter"]

        bw, bh = self.std.block()
        boxes += [(self.x1 - bw, self.y0, self.x1, self.y0 + bh)]
        if self.kind == "drawing" and self.std.head: boxes.append((self.x0, self.y1 - self.std.head, self.x0 + 70, self.y1))
        g = grid
        best = None
        ex = 0.25 * h + 1.0
        for (cx, cy) in cands:
            b = (cx - w / 2 - 1.0, cy - h / 2 - ex, cx + w / 2 + 1.0, cy + h / 2 + ex)
            n = sum(6 if isinstance(o, ImageBox) else 3 for o in boxes if boxes_overlap(b, o))
            if b[0] < self.x0 + 1 or b[1] < self.y0 + 1 or b[2] > self.x1 - 1 or b[3] > self.y1 - 1: n += 50
            if g is not None:
                n += g.hits(b)

            n += sum(1 for p, q in own if seg_hits_box(p, q, b))
            if best is None or n < best[0]: best = (n, cx, cy, b)
            if n == 0: break
        n, cx, cy, b = best
        self.anno()["boxes"].append(("section_letter", (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)))
        self.anno().setdefault("cut_letters", []).append({"txt": txt, "size": size, "own": [tuple(map(tuple, o)) for o in own],
                                                          "box": (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)})
        if n: self.anno().setdefault("label_conflicts", []).append((txt, round(cx, 1), round(cy, 1), n))
        return cx, cy

    def material_bar(self, lines, size=3.5):
        if len(lines) != 2 or self.std.key != "eskd": return
        X, Y = self.x1 - 185, self.y0
        R = X + 65
        w = min(68, max(self.twidth(l, size) for l in lines))
        self.line(R + 35 - w / 2, Y + 7.75, R + 35 + w / 2, Y + 7.75, self.thin())

    def eskd_frame(self):
        self.rect(self.x0, self.y0, self.x1 - self.x0, self.y1 - self.y0, S)
        X = self.x1 - 185
        self.text(X + 160, 1.5, "Формат " + self.fmt.replace("A", "А"), 2.5, "center")
        self.text(X + 100, 1.5, "Копировал", 2.5, "center")
        if self.kind == "drawing": self._form1()
        elif self.kind == "text1": self._form2()
        else: self._form2a()
        self._left_strip()
        if self.kind == "drawing" or (self.kind == "text2" and self.tb.get("graphic")):
            bx, by = self.x0, self.y1 - 14
            self.rect(bx, by, 70, 14, S)
            des = self.tb.get("designation", "")
            h26 = next((h for h in (5, 3.5, 2.5) if self.twidth(des, h) <= 66), 2.5)

            self.text(bx + 35, by + 7 + h26 / 2, des, h26, "center", angle=180, maxw=66)

    def _left_strip(self):
        x0, x1, x2 = 8, 13, 20
        cells = [(5, 30, "Инв. № подл."), (30, 65, "Подп. и дата"), (65, 90, "Взам. инв. №"),
                 (90, 115, "Инв. № дубл."), (115, 150, "Подп. и дата")]
        vals = self.tb.get("strip", {})
        if self.kind in ("drawing", "text1") and self.tb.get("sprav"):
            top = min(292, self.y1) - 60
            cells.append((top - 60, top, "Справ. №"))
            vals = dict(vals); vals["Справ. №"] = self.tb["sprav"]
        for ya, yb, lb in cells:
            self.rect(x0, ya, x2 - x0, yb - ya, S)
            self.line(x1, ya, x1, yb, S)
            self.text(x0 + 3.75, (ya + yb) / 2, lb, 2.5, "center", angle=90, maxw=yb - ya - 1)
            v = vals.get(lb)
            if v: self.text(x1 + 4.75, (ya + yb) / 2, v, 2.5, "center", angle=90, maxw=yb - ya - 1)

    def _cells(self, x, y, widths, h, labels, size=2.5):
        cx = x
        for wd, lb in zip(widths, labels):
            self.line(cx, y, cx, y + h, S)
            if lb: self.text(cx + wd / 2, y + 1.3, lb, size, "center", maxw=wd - 0.6)
            cx += wd
        self.line(cx, y, cx, y + h, S)

    def _left_part(self, X, Y, rows_total, sign_rows):
        widths = [7, 10, 23, 15, 10]
        for i in range(rows_total + 1):
            yy = Y + i * 5
            t = S if i in (0, rows_total, len(sign_rows), len(sign_rows) + 1) else S2
            self.line(X, yy, X + 65, yy, t)
        cx = X
        top = Y + rows_total * 5
        hy = Y + len(sign_rows) * 5
        for k, wd in enumerate(widths):
            cx += wd
            if cx < X + 65:
                self.line(cx, hy if k == 0 else Y, cx, top, S)
        for lb, xx, wd in zip(["Изм.", "Лист", "№ докум.", "Подп.", "Дата"], [0, 7, 17, 40, 55], widths):
            self.text(X + xx + wd / 2, hy + 1.3, lb, 2.5, "center", maxw=wd - 0.5)
        names = self.tb.get("signs", {})
        for i, role in enumerate(sign_rows):
            yy = Y + (len(sign_rows) - 1 - i) * 5
            self.text(X + 1, yy + 1.3, role, 2.5)
            nm = names.get(role, "")
            if nm: self.text(X + 18, yy + 1.3, nm, 2.5, maxw=21, least=CELL_LEAST)
            if nm and self.tb.get("date") and role == "Разраб.":
                self.text(X + 60, yy + 1.3, self.tb["date"], 2.5, "center", maxw=9, least=CELL_LEAST)

    def _form1(self):
        X, Y = self.x1 - 185, self.y0
        self.rect(X, Y, 185, 55, S)
        self._left_part(X, Y, 11, list(FORM1_ROLES))
        R = X + 65
        self.line(R, Y, R, Y + 55, S)
        self.line(R, Y + 40, X + 185, Y + 40, S)
        self.line(R, Y + 15, X + 185, Y + 15, S)
        self.line(R + 70, Y, R + 70, Y + 40, S)
        self._ver(X + 175, Y + 40)
        self.text(X + 120, Y + 45, self.tb.get("designation", ""), 7, "center", maxw=106, least=CELL_LEAST)
        self._name(R, Y + 15, 25)
        mat = self.tb.get("material", "")
        mls = mat.split("\n")
        for i, ln in enumerate(mls):
            self.text(R + 35, Y + 6 + (len(mls) - 1) * 3 - i * 6, ln, 3.5 if len(mls) > 1 else 5, "center", maxw=68,
                      least=CELL_LEAST)

        Q = R + 70
        self.line(Q, Y + 35, Q + 50, Y + 35, S)
        self.line(Q, Y + 20, Q + 50, Y + 20, S)
        for xx in (5, 10):
            self.line(Q + xx, Y + 20, Q + xx, Y + 35, S)
        self.line(Q + 15, Y + 20, Q + 15, Y + 40, S)
        self.line(Q + 32, Y + 20, Q + 32, Y + 40, S)
        self.text(Q + 7.5, Y + 36.3, "Лит.", 2.5, "center")
        self.text(Q + 23.5, Y + 36.3, "Масса", 2.5, "center")
        self.text(Q + 41, Y + 36.3, "Масштаб", 2.5, "center")
        for i, ch in enumerate(self._lit()): self.text(Q + 2.5 + 5 * i, Y + 25.5, ch, 3.5, "center")
        if self.tb.get("mass"): self.text(Q + 23.5, Y + 25.5, self.tb["mass"], 3.5, "center", maxw=16)
        if self.tb.get("scale"): self.text(Q + 41, Y + 25.5, self.tb["scale"], 3.5, "center", maxw=17)
        self.line(Q + 20, Y + 15, Q + 20, Y + 20, S)
        self.text(Q + 1, Y + 16.3, "Лист %d" % self.sheet_no, 2.5)
        self.text(Q + 21, Y + 16.3, "Листов %d" % self.sheets, 2.5)
        org = self.tb.get("org", "")
        if org: self.text(Q + 25, Y + 6, org, 3.5, "center", maxw=48, least=CELL_LEAST)

    def _form2(self):
        X, Y = self.x1 - 185, self.y0
        self.rect(X, Y, 185, 40, S)
        self._left_part(X, Y, 8, list(FORM2_ROLES))
        R = X + 65
        self.line(R, Y, R, Y + 40, S)
        self.line(R, Y + 25, X + 185, Y + 25, S)
        self.line(R + 70, Y, R + 70, Y + 25, S)
        self._ver(X + 175, Y + 25)
        self.text(X + 120, Y + 30, self.tb.get("designation", ""), 7, "center", maxw=106)
        self._name(R, Y, 25)
        Q = R + 70
        self.line(Q, Y + 20, Q + 50, Y + 20, S)
        self.line(Q, Y + 15, Q + 50, Y + 15, S)
        self.line(Q + 15, Y + 15, Q + 15, Y + 25, S)
        self.line(Q + 30, Y + 15, Q + 30, Y + 25, S)
        for xx in (5, 10): self.line(Q + xx, Y + 15, Q + xx, Y + 20, S)
        self.text(Q + 7.5, Y + 21.3, "Лит.", 2.5, "center")
        self.text(Q + 22.5, Y + 21.3, "Лист", 2.5, "center")
        self.text(Q + 40, Y + 21.3, "Листов", 2.5, "center")
        for i, ch in enumerate(self._lit()): self.text(Q + 2.5 + 5 * i, Y + 15.75, ch, 3.5, "center")
        self.text(Q + 22.5, Y + 15.75, str(self.sheet_no), 3.5, "center")
        self.text(Q + 40, Y + 15.75, str(self.sheets), 3.5, "center")
        org = self.tb.get("org", "")
        if org: self.text(Q + 25, Y + 6, org, 3.5, "center", maxw=48, least=CELL_LEAST)

    def _form2a(self):
        X, Y = self.x1 - 185, self.y0
        self.rect(X, Y, 185, 15, S)
        widths = [7, 10, 23, 15, 10]
        for i in range(1, 3): self.line(X, Y + i * 5, X + 65, Y + i * 5, S2 if i == 2 else S)
        cx = X
        for wd in widths:
            cx += wd; self.line(cx, Y, cx, Y + 15, S)
        for lb, xx, wd in zip(["Изм.", "Лист", "№ докум.", "Подп.", "Дата"], [0, 7, 17, 40, 55], widths):
            self.text(X + xx + wd / 2, Y + 1.3, lb, 2.5, "center", maxw=wd - 0.5)
        self.line(X + 175, Y, X + 175, Y + 15, S)
        self.line(X + 175, Y + 10, X + 185, Y + 10, S)
        self.text(X + 180, Y + 11.25, "Лист", 2.5, "center")
        self.text(X + 180, Y + 2.5, str(self.sheet_no), 5, "center")
        self._ver(X + 165, Y)
        self.text(X + 115, Y + 4.5, self.tb.get("designation", ""), 7, "center", maxw=96)

    def _ver(self, x, y):
        self.line(x, y, x, y + 15, S2)
        self.line(x, y + 10, x + 10, y + 10, S2)
        self.text(x + 5, y + 11.25, "Вер.", 2.5, "center")
        v = self.tb.get("ver", "")
        if v: self.text(x + 5, y + 3.25, v, 3.5, "center", maxw=9)

    def _lit(self):
        lit = self.tb.get("lit", "")
        if len(lit) > LIT_CELLS:
            self.doc.warnings.append("печать: литера «%s» длиннее %d знаков, в графе 4 основной надписи для неё %d клетки (ГОСТ Р 2.104-2023)" % (
                lit, LIT_CELLS, LIT_CELLS))
        return lit[:LIT_CELLS]

    def _name(self, R, y0, h):
        name = self.tb.get("name", "")
        parts = name.split("\n")
        if len(parts) == 1 and self.twidth(parts[0], 5) <= 68:
            self.text(R + 35, y0 + h / 2 - 2.5, parts[0], 5, "center")
            return
        lines = []
        for p_ in parts: lines += self.wrap(p_, 67, 3.5)
        if len(lines) > NAME_LINES:
            shown = name.replace("\n", " / ")
            self.doc.warnings.append("печать: наименование «%s» занимает %d строк, а в графе 1 основной надписи помещаются %d "
                                     "(ГОСТ Р 2.104-2023)" % (shown if len(shown) <= 60 else shown[:57] + "…", len(lines), NAME_LINES))
            lines = lines[:NAME_LINES]
        top = y0 + h / 2 + (len(lines) - 1) * 3 - 1.75
        for i, ln in enumerate(lines):
            self.text(R + 35, top - i * 6, ln, 3.5, "center", maxw=68)

    def field(self):
        top = self.y1 - (self.std.head if self.kind == "drawing" else 0)
        tb_h = self.std.block(self.kind)[1]
        return self.x0 + 3, self.y0 + 3, self.x1 - 3, top - 3, tb_h


class Doc:
    def __init__(self, path=None, title="", author=""):
        self.path = path
        self.c = Canvas(path)
        self.c.setTitle(title); self.c.setAuthor(author)
        self.pages = 0
        self.warnings = []
        self.formats = []
        self.sizes = []
        self.said = {}
        self.sheet_counts = []
        self.lenient = False

    def new(self, *a, **k):
        if self.pages: self.c.showPage()
        self.pages += 1
        sh = Sheet(self, *a, **k)
        self.formats.append(sh.fmt); self.sizes.append((sh.w, sh.h)); self.sheet_counts.append(sh.sheets)
        return sh

    def save(self, check_print=True):
        self.c.showPage(); self.c.save()
        self.sheets = self.c.pages
        for page in self.sheets: standards.current().finish(page)
        self.print_issues = []
        if check_print:
            from . import eskd_inkcheck
            self.print_issues = eskd_inkcheck.check_pages(self.sheets)
            names = {"missing_glyph": "нет знака в шрифте", "text_on_line": "надпись на линии",
                     "text_on_text": "надпись на надписи"}
            for x in self.print_issues:
                self.warnings.append("печать: %s, лист %d, «%s», x %s…%s y %s…%s мм" % (
                    names.get(x["kind"], x["kind"]), x["page"], x["text"][:60], *(
                        num(v, 1) for v in (x["bbox_mm"][0], x["bbox_mm"][2], x["bbox_mm"][1], x["bbox_mm"][3]))))


def _split_long(words, width, size):
    out = []
    for w in words:
        while _font.width(w, size) > width and len(w) > 1:
            k = len(w)
            while k > 1 and _font.width(w[:k], size) > width: k -= 1
            out.append(w[:k]); w = w[k:]
        out.append(w)
    return out


class _Probe:
    def twidth(self, s, size): return _font.width(say(s), size)

    def wrap(self, s, width, size):
        words, lines, cur = _split_long(say(s).split(" "), width, size), [], ""
        for w_ in words:
            t = (cur + " " + w_).strip()
            if self.twidth(t, size) <= width or not cur: cur = t
            else: lines.append(cur); cur = w_
        if cur: lines.append(cur)
        return lines or [""]
