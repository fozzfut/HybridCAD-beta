# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The font of the sheets: OpenGost type B (GOST 2.304, the letters of ISO 3098 type B) with the signs of ISO 129-1 added (fonts/SOURCE.md), read from its file."""
import os

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "HybridCADDrawing-Regular.ttf")

_cache = {}
_adv = {}


def _tables():
    if not _cache:
        from fontTools.ttLib import TTFont
        f = TTFont(FILE)
        cmap, upm, hmtx = f.getBestCmap(), float(f["head"].unitsPerEm), f["hmtx"]
        _cache.update(font=f, glyphs=f.getGlyphSet(), cmap=cmap, upm=upm, hmtx=hmtx, outlines={}, bounds={},
                      box=hmtx[".notdef"][0] * 1000.0 / upm)
        _adv.update((code, hmtx[name][0] * 1000.0 / upm) for code, name in cmap.items())
        _cache["cap"] = bounds("Н")[3]
    return _cache


def cap():
    return (_cache or _tables())["cap"]


def em(size):
    return size / cap()


def widths():
    return _adv, (_cache or _tables())["box"]


def advance(ch):
    adv, box = widths()
    return adv.get(ord(ch), box) * 0.001


def width(text, size):
    adv, box = widths()
    return 0.001 * em(size) * sum([adv.get(ord(ch), box) for ch in text])


def missing(text):
    cmap = _tables()["cmap"]
    return sorted({ch for ch in text if ord(ch) not in cmap and ch not in "\n\r\t"})


def bounds(ch):
    t = _cache or _tables()
    if ch not in t["bounds"]:
        from fontTools.pens.boundsPen import BoundsPen
        name = t["cmap"].get(ord(ch))
        box = None
        if name:
            pen = BoundsPen(t["glyphs"])
            t["glyphs"][name].draw(pen)
            box = pen.bounds and tuple(v / t["upm"] for v in pen.bounds)
        t["bounds"][ch] = box
    return t["bounds"][ch]


def outline(ch):
    t = _tables()
    if ch not in t["outlines"]:
        from fontTools.pens.basePen import BasePen
        k, out = 1.0 / t["upm"], []

        class Pen(BasePen):
            def _moveTo(self, p): out.append(("M", p[0] * k, p[1] * k))

            def _lineTo(self, p): out.append(("L", p[0] * k, p[1] * k))

            def _qCurveToOne(self, a, b): out.append(("Q", a[0] * k, a[1] * k, b[0] * k, b[1] * k))

            def _curveToOne(self, a, b, c): out.append(("C",) + tuple(v * k for p in (a, b, c) for v in p))

            def _closePath(self): out.append(("Z",))

            def _endPath(self): out.append(("Z",))

        t["glyphs"][t["cmap"].get(ord(ch), ".notdef")].draw(Pen(t["glyphs"]))
        t["outlines"][ch] = out
    return t["outlines"][ch]
