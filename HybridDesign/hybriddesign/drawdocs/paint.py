# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sheets painted with Qt: to the window, to a picture, and to the raster the check of overlapping ink looks at."""
import math

import numpy as np
try:
    from PySide import QtCore, QtGui
except ImportError:
    from PySide6 import QtCore, QtGui

from . import font, page as page_mod

INK = QtGui.QColor(0, 0, 0)

_glyphs = {}


def glyph(ch):
    p = _glyphs.get(ch)
    if p is None:
        p = QtGui.QPainterPath()
        p.setFillRule(QtCore.Qt.WindingFill)
        for seg in font.outline(ch):
            op = seg[0]
            if op == "M": p.moveTo(seg[1], seg[2])
            elif op == "L": p.lineTo(seg[1], seg[2])
            elif op == "Q": p.quadTo(*seg[1:])
            elif op == "C": p.cubicTo(*seg[1:])
            else: p.closeSubpath()
        _glyphs[ch] = p
    return p


def text_path(mark):
    out = QtGui.QPainterPath()
    out.setFillRule(QtCore.Qt.WindingFill)
    (ux, uy), (vx, vy) = page_mod.text_axes(mark)
    em, sx, space = font.em(mark["size"]), mark.get("sx", 1.0), mark.get("space", 0.0)
    x, y = mark["at"]
    at = 0.0
    for ch in mark["s"]:
        g = glyph(ch)
        if not g.isEmpty():
            out.addPath(QtGui.QTransform(ux * em * sx, uy * em * sx, vx * em, vy * em, x + ux * at * sx, y + uy * at * sx).map(g))
        at += font.advance(ch) * em + space
    return out


def mark_path(mark):
    k = mark["k"]
    if k == "text":
        return text_path(mark)
    out = QtGui.QPainterPath()
    if k == "line":
        x1, y1, x2, y2 = mark["p"]
        out.moveTo(x1, y1)
        out.lineTo(x2, y2)
    elif k == "circle":
        (x, y), r = mark["c"], mark["r"]
        out.addEllipse(QtCore.QPointF(x, y), r, r)
    else:
        for seg in mark["d"]:
            op = seg[0]
            if op == "M": out.moveTo(seg[1], seg[2])
            elif op == "L": out.lineTo(seg[1], seg[2])
            elif op == "A":
                cx, cy, r, a0, sweep = seg[1:]
                x, y = page_mod.arc_point(cx, cy, r, a0)
                if out.elementCount() == 0:
                    out.moveTo(x, y)
                elif math.hypot(out.currentPosition().x() - x, out.currentPosition().y() - y) > 1e-3:
                    out.lineTo(x, y)
                for c in page_mod.beziers(cx, cy, r, a0, sweep): out.cubicTo(*c)
            else: out.closeSubpath()
    return out


def mark_pen(mark, ink=None):
    w = mark.get("bold") if mark["k"] == "text" else None if mark.get("bare") else mark["w"]
    if not w:
        return None
    c = mark.get("color")
    pen = QtGui.QPen(ink or (QtGui.QColor.fromRgbF(*c) if c else INK), w)
    pen.setCapStyle(QtCore.Qt.RoundCap if mark.get("round") else QtCore.Qt.FlatCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    if mark.get("dash"): pen.setDashPattern([v / w for v in mark["dash"]])
    return pen


def mark_brush(mark, ink=None):
    if mark["k"] == "text":
        return QtGui.QBrush(ink or INK)
    g = mark.get("fill")
    if g is None:
        return None
    return QtGui.QBrush(ink if ink is not None and g < 0.5 else QtGui.QColor.fromRgbF(g, g, g))


def draw(painter, marks, ink=None):
    for m in marks:
        pen, brush = mark_pen(m, ink), mark_brush(m, ink)
        painter.setPen(pen if pen is not None else QtCore.Qt.NoPen)
        painter.setBrush(brush if brush is not None else QtCore.Qt.NoBrush)
        if m["k"] == "line":
            painter.drawLine(QtCore.QPointF(m["p"][0], m["p"][1]), QtCore.QPointF(m["p"][2], m["p"][3]))
        else:
            painter.drawPath(mark_path(m))


def page_transform(pg, scale, left=0.0, top=0.0):
    return QtGui.QTransform(scale, 0, 0, -scale, -left * scale, (pg["h"] - top) * scale)


def image(pg, dpi=150):
    k = dpi / 25.4
    img = QtGui.QImage(max(1, int(round(pg["w"] * k))), max(1, int(round(pg["h"] * k))), QtGui.QImage.Format_RGB32)
    img.fill(QtCore.Qt.white)
    img.setDotsPerMeterX(int(round(dpi / 0.0254)))
    img.setDotsPerMeterY(int(round(dpi / 0.0254)))
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setTransform(page_transform(pg, k))
    draw(p, pg["marks"])
    p.end()
    return img


def ink(pg, marks, dpi, box):
    k = dpi / 25.4
    x0, y0, x1, y1 = box
    w, h = max(1, int(math.ceil((x1 - x0) * k))), max(1, int(math.ceil((y1 - y0) * k)))
    img = QtGui.QImage(w, h, QtGui.QImage.Format_Grayscale8)
    img.fill(QtCore.Qt.white)
    p = QtGui.QPainter(img)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setTransform(page_transform(pg, k, x0, pg["h"] - y1))
    draw(p, marks, INK)
    p.end()
    a = np.frombuffer(img.constBits(), dtype=np.uint8, count=img.bytesPerLine() * h).reshape(h, img.bytesPerLine())[:, :w]
    return 255 - a
