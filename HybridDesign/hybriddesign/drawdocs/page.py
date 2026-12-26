# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A sheet as data: every mark on it, in millimetres from the lower left corner of the paper."""
import math

from . import font

MM = 72 / 25.4
ND = 4


def _r(v):
    v = round(float(v), ND)
    return 0.0 if v == 0 else v


class Path:
    def __init__(self, m):
        self._m, self.d = m, []

    def _pt(self, x, y):
        a, b, c, d, e, f = self._m
        return _r((a * x + c * y + e) / MM), _r((b * x + d * y + f) / MM)

    def moveTo(self, x, y): self.d.append(["M", *self._pt(x, y)])

    def lineTo(self, x, y): self.d.append(["L", *self._pt(x, y)])

    def arcTo(self, x1, y1, x2, y2, startAng=0, extent=90):
        cx, cy = self._pt((x1 + x2) / 2, (y1 + y2) / 2)
        self.d.append(["A", cx, cy, _r((x2 - x1) / 2 / MM), _r(startAng), _r(extent)])

    def close(self): self.d.append(["Z"])


class TextLine:
    def __init__(self):
        self.x = self.y = self.space = 0.0
        self.font, self.outlined, self.runs = None, False, []

    def setTextOrigin(self, x, y): self.x, self.y = x, y

    def setFont(self, name, size, leading=None): self.font = size

    def setCharSpace(self, space): self.space = space

    def setTextRenderMode(self, mode): self.outlined = mode == 2

    def textOut(self, text): self.runs.append(text)


class Canvas:
    def __init__(self, path=None):
        self.path, self.title, self.author = path, "", ""
        self.pages, self._size = [], (210 * MM, 297 * MM)
        self._new()

    def _new(self):
        self._marks, self._objects, self._open = [], [], []
        self._st = {"w": 1.0, "dash": None, "cap": 0, "join": 0, "color": None, "fill": 0.0, "font": 10.0,
                    "m": (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)}
        self._stack = []

    def setTitle(self, s): self.title = s

    def setAuthor(self, s): self.author = s

    def setPageSize(self, size): self._size = size

    def showPage(self):
        self.pages.append({"w": _r(self._size[0] / MM), "h": _r(self._size[1] / MM), "marks": self._marks,
                           "objects": self._objects})
        self._new()

    def save(self):
        if self.path:
            from . import pdf
            pdf.write(self.path, self.pages, self.title, self.author)

    def begin(self, kind, **data):
        if not self._open:
            self._objects.append(dict({"id": "", "kind": kind}, **data))
        self._open.append(len(self._objects) - 1)
        return self._objects[self._open[-1]]

    def end(self): self._open.pop()

    def saveState(self): self._stack.append(dict(self._st))

    def restoreState(self): self._st = self._stack.pop()

    def setLineWidth(self, w): self._st["w"] = w

    def setDash(self, dash, phase=0): self._st["dash"] = [_r(d / MM) for d in dash] if dash else None

    def setLineCap(self, cap): self._st["cap"] = cap

    def setLineJoin(self, join): self._st["join"] = join

    def setStrokeColorRGB(self, r, g, b): self._st["color"] = [r, g, b]

    def setFillGray(self, g): self._st["fill"] = float(g)

    def setFont(self, name, size, leading=None): self._st["font"] = size

    def _mul(self, m):
        a, b, c, d, e, f = self._st["m"]
        A, B, C, D, E, F = m
        self._st["m"] = (a * A + c * B, b * A + d * B, a * C + c * D, b * C + d * D, a * E + c * F + e, b * E + d * F + f)

    def translate(self, x, y): self._mul((1, 0, 0, 1, x, y))

    def rotate(self, deg):
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        self._mul((c, s, -s, c, 0, 0))

    def scale(self, x, y): self._mul((x, 0, 0, y, 0, 0))

    def _add(self, mark, stroke=True, fill=False):
        st = self._st
        if stroke:
            mark["w"] = _r(st["w"] / MM)
            if st["dash"]: mark["dash"] = st["dash"]
            if st["color"]: mark["color"] = st["color"]
            if st["cap"]: mark["round"] = True
        else:
            mark["bare"] = True
        if fill: mark["fill"] = st["fill"]
        self._put(mark)

    def _put(self, mark):
        if self._open: mark["o"] = self._open[-1]
        self._marks.append(mark)

    def beginPath(self): return Path(self._st["m"])

    def drawPath(self, path, stroke=1, fill=0): self._add({"k": "path", "d": path.d}, bool(stroke), bool(fill))

    def line(self, x1, y1, x2, y2):
        p = Path(self._st["m"])
        self._add({"k": "line", "p": [*p._pt(x1, y1), *p._pt(x2, y2)]})

    def circle(self, x, y, r, stroke=1, fill=0):
        self._add({"k": "circle", "c": [*Path(self._st["m"])._pt(x, y)], "r": _r(r / MM)}, bool(stroke), bool(fill))

    def _text(self, x, y, s, space=0.0, size=None, bold=False):
        if not s: return
        a, b, c, d, e, f = self._st["m"]
        mark = {"k": "text", "at": [_r((a * x + c * y + e) / MM), _r((b * x + d * y + f) / MM)], "s": s,
                "size": _r((size or self._st["font"]) / MM * font.cap() * math.hypot(c, d))}
        angle, sx = math.degrees(math.atan2(b, a)), math.hypot(a, b) / math.hypot(c, d)
        if abs(angle) > 1e-9: mark["angle"] = _r(angle)
        if abs(sx - 1) > 1e-9: mark["sx"] = _r(sx)
        if space: mark["space"] = _r(space / MM)
        if bold: mark["bold"] = _r(self._st["w"] / MM)
        self._put(mark)

    def _width(self, s): return font.width(s, font.cap()) * self._st["font"]

    def drawString(self, x, y, s): self._text(x, y, s)

    def drawCentredString(self, x, y, s): self._text(x - self._width(s) / 2, y, s)

    def drawRightString(self, x, y, s): self._text(x - self._width(s), y, s)

    def beginText(self): return TextLine()

    def drawText(self, t): self._text(t.x, t.y, "".join(t.runs), t.space, t.font, t.outlined)


def text_width(mark):
    s = mark["s"]
    return (font.width(s, mark["size"]) + mark.get("space", 0.0) * len(s)) * mark.get("sx", 1.0)


def text_axes(mark):
    a = math.radians(mark.get("angle", 0.0))
    return (math.cos(a), math.sin(a)), (-math.sin(a), math.cos(a))


def text_chars(mark):
    (ux, uy), (vx, vy) = text_axes(mark)
    em, sx, space = font.em(mark["size"]), mark.get("sx", 1.0), mark.get("space", 0.0)
    x, y = mark["at"]
    out, at = [], 0.0
    for ch in mark["s"]:
        b = font.bounds(ch)
        if b is None:
            out.append((ch, None))
        else:
            pts = [(x + ux * (at + u * em) * sx + vx * v * em, y + uy * (at + u * em) * sx + vy * v * em)
                   for u in (b[0], b[2]) for v in (b[1], b[3])]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            out.append((ch, (min(xs), min(ys), max(xs), max(ys))))
        at += font.advance(ch) * em + space
    return out


def text_cells(mark):
    (ux, uy), (vx, vy) = text_axes(mark)
    em, sx, space, half = font.em(mark["size"]), mark.get("sx", 1.0), mark.get("space", 0.0), mark["size"] / 2
    x, y = mark["at"]
    out, at = [], 0.0
    for ch in mark["s"]:
        w = font.advance(ch) * em
        u = (at + w / 2) * sx
        out.append((ch, (x + ux * u + vx * half, y + uy * u + vy * half)))
        at += w + space
    return out


def arc_point(cx, cy, r, deg):
    return cx + r * math.cos(math.radians(deg)), cy + r * math.sin(math.radians(deg))


def beziers(cx, cy, r, start, sweep):
    n = max(1, int(math.ceil(abs(sweep) / 90.0 - 1e-9)))
    step = math.radians(sweep / n)
    k = 4.0 / 3.0 * math.tan(step / 4.0)
    out, a = [], math.radians(start)
    for _i in range(n):
        b = a + step
        ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
        out.append((cx + r * (ca - k * sa), cy + r * (sa + k * ca), cx + r * (cb + k * sb), cy + r * (sb - k * cb),
                    cx + r * cb, cy + r * sb))
        a = b
    return out
