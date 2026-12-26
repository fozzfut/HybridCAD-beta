# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The paper: the sheets of a drawing side by side, moved and zoomed as the 3D view is."""
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign.drawdocs import paint

GAP = 15.0
MARGIN = 14
BAND = 30
NEAREST, FARTHEST = 400.0, 0.1
QUICK_MS = 25
SHARP_MS = 80
TIMES = 4
_MIDDLE = int(QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap)
DESK = {False: "#8A9099", True: "#2A3035"}


def _layers(marks):
    out, lines, letters = [], {}, {}

    def flush():
        out.extend(lines.values())
        out.extend(letters.values())
        lines.clear()
        letters.clear()

    def place(path, pen):
        q, wide = path.controlPointRect(), (pen.widthF() if pen is not None else 0.0) + 0.1
        return path, (q.left() - wide, q.top() - wide, q.right() + wide, q.bottom() + wide)
    for m in marks:
        pen, brush = paint.mark_pen(m), paint.mark_brush(m)
        if m["k"] == "text":
            path = paint.mark_path(m)
            path.setFillRule(QtCore.Qt.WindingFill)
            letters.setdefault(m.get("bold"), (pen, brush, [], []))[3].append(place(path, pen))
        elif brush is None:
            if pen is not None:
                key = (m["w"], tuple(m.get("dash") or ()), tuple(m.get("color") or ()), bool(m.get("round")))
                row = lines.setdefault(key, (pen, None, [], []))
                if m["k"] == "line":
                    row[2].append(QtCore.QLineF(*m["p"]))
                else:
                    row[3].append(place(paint.mark_path(m), pen))
        else:
            if m["fill"] > 0:
                flush()
            out.append((pen, brush, [], [place(paint.mark_path(m), pen)]))
    flush()
    return out


class Paper(QtWidgets.QWidget):
    menu_asked = QtCore.Signal(QtCore.QPoint)
    cancel_asked = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pages = []
        self._drawn = []
        self._size = (0.0, 0.0)
        self._scale, self._at = 1.0, QtCore.QPointF()
        self._fitted = True
        self._grab = None
        self.hand, self._lifted = None, frozenset()
        self._picture = (None, None)
        self._took, self._age = 0, QtCore.QElapsedTimer()
        self._rest = QtCore.QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.setInterval(SHARP_MS)
        self._rest.timeout.connect(self.update)
        self._busy = self._message = self._warning = ""
        self._since = QtCore.QElapsedTimer()
        self._clock = QtCore.QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self.update)
        self.cancel = QtWidgets.QPushButton("Cancel", self)
        self.cancel.setToolTip("Stop drawing this sheet (Esc)")
        self.cancel.setCursor(QtCore.Qt.ArrowCursor)
        self.cancel.clicked.connect(self.cancel_asked.emit)
        self.cancel.hide()
        self.setObjectName("HDSheetPaper")
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(200, 150)

    def set_pages(self, pages):
        self.pages, self._drawn, self._lifted, x, h = pages, [], frozenset(), 0.0, 0.0
        self._picture = (None, None)
        for pg in pages:
            self._drawn.append((x, pg, _layers(pg["marks"])))
            x += pg["w"] + GAP
            h = max(h, pg["h"])
        size = (max(0.0, x - GAP), h)
        if size != self._size:
            self._size = size
            self.fit()
        self.update()

    layers = staticmethod(_layers)

    def lift(self, objects):
        objects = frozenset(objects)
        if objects != self._lifted and self._drawn:
            self._lifted, self._picture = objects, (None, None)
            left, pg, _all = self._drawn[0]
            self._drawn[0] = (left, pg, _layers([m for m in pg["marks"] if m.get("o") not in objects] if objects else pg["marks"]))
            self.update()

    def busy(self, text=""):
        if text != self._busy:
            before, self._busy = self._busy, text
            if text and not before:
                self._since.start()
                self._clock.start()
            elif not text:
                self._clock.stop()
            self.cancel.setVisible(bool(text))
            self._place_cancel()
            self.update()

    def _words(self):
        took = self._since.elapsed() // 1000 if self._busy else 0
        return "%s  %d s" % (self._busy, took) if took > 1 else self._busy or self._message

    def message(self, text=""):
        if text != self._message:
            self._message = text
            self.update()

    def warn(self, text=""):
        if text != self._warning:
            self._warning = text
            if self._fitted:
                self.fit()
            self.update()

    def fit(self):
        w, h = self._size
        top = BAND if self._warning else 0
        if w and h and self.width() > 2 * MARGIN and self.height() > 2 * MARGIN + top:
            k = min((self.width() - 2 * MARGIN) / w, (self.height() - top - 2 * MARGIN) / h)
            self._scale = k
            self._at = QtCore.QPointF((self.width() - w * k) / 2, top + (self.height() - top - h * k) / 2)
        self._fitted = True
        self.update()

    def zoom(self, factor, at=None):
        at = at if at is not None else QtCore.QPointF(self.width() / 2, self.height() / 2)
        k = max(FARTHEST, min(NEAREST, self._scale * factor))
        self._at = at + (self._at - at) * (k / self._scale)
        self._scale, self._fitted = k, False
        self._rest.start()
        self.update()

    def sheet_at(self, pos):
        x, y = (pos.x() - self._at.x()) / self._scale, (pos.y() - self._at.y()) / self._scale
        for n, (left, pg, _layers_of) in enumerate(self._drawn):
            if left <= x <= left + pg["w"] and 0 <= y <= pg["h"]:
                return n, x - left, pg["h"] - y
        return None

    def place_on(self, pos):
        return (pos.x() - self._at.x()) / self._scale, self._drawn[0][1]["h"] - (pos.y() - self._at.y()) / self._scale

    def scale(self):
        return self._scale

    def _still(self):
        from hybriddesign.gui import theme
        dots, desk = self.devicePixelRatioF(), DESK[bool(theme.is_dark())]
        size = QtCore.QSize(int(self.width() * dots + 0.5), int(self.height() * dots + 0.5))
        now = (self._scale, self._at.x(), self._at.y(), size, dots, desk)
        before, picture = self._picture
        if before == now:
            return picture
        if before is not None and before[3:] == now[3:]:
            if self._rest.isActive() and self._took > QUICK_MS and self._age.elapsed() < TIMES * self._took:
                return self._moved(before, picture, desk)
        else:
            picture = QtGui.QPixmap(size)
            picture.setDevicePixelRatio(dots)
        clock = QtCore.QElapsedTimer()
        clock.start()
        picture.fill(QtGui.QColor(desk))
        p = QtGui.QPainter(picture)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        for left, pg, layers in self._drawn:
            self._paint_sheet(p, left, pg, layers)
        p.end()
        self._picture, self._took = (now, picture), clock.elapsed()
        self._age.start()
        return picture

    def _moved(self, before, picture, desk):
        out = QtGui.QPixmap(picture.size())
        out.setDevicePixelRatio(picture.devicePixelRatio())
        out.fill(QtGui.QColor(desk))
        p = QtGui.QPainter(out)
        for left, pg, _layers_of in self._drawn:
            p.fillRect(self._sheet(left, pg), QtCore.Qt.white)
        k = self._scale / before[0]
        p.drawPixmap(QtCore.QRectF(self._at.x() - before[1] * k, self._at.y() - before[2] * k, self.width() * k, self.height() * k),
                     picture, QtCore.QRectF(picture.rect()))
        p.end()
        return out

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.drawPixmap(0, 0, self._still())
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        if self.hand is not None and self._drawn:
            p.setTransform(self._transform(*self._drawn[0][:2]))
            self.hand.paint(p, 1.0 / self._scale)
        p.resetTransform()
        if self._warning and self._drawn:
            band = QtCore.QRectF(0, 0, self.width(), BAND)
            p.fillRect(band, QtGui.QColor("#B3261E"))
            p.setPen(QtGui.QColor("#FFFFFF"))
            p.drawText(band, int(QtCore.Qt.AlignCenter), QtGui.QFontMetricsF(self.font()).elidedText(
                self._warning, QtCore.Qt.ElideRight, band.width() - 16))
        if self._busy or not self._drawn:
            self._paint_words(p, self._words())
        p.end()

    def _transform(self, left, pg):
        k = self._scale
        return QtGui.QTransform(k, 0, 0, -k, self._at.x() + left * k, self._at.y() + pg["h"] * k)

    def _sheet(self, left, pg):
        k = self._scale
        return QtCore.QRectF(self._at.x() + left * k, self._at.y(), pg["w"] * k, pg["h"] * k)

    def _paint_sheet(self, p, left, pg, layers):
        sheet = self._sheet(left, pg)
        if not sheet.intersects(QtCore.QRectF(self.rect())):
            return
        p.resetTransform()
        p.setPen(QtCore.Qt.NoPen)
        p.fillRect(sheet.translated(2, 2), QtGui.QColor(0, 0, 0, 70))
        p.fillRect(sheet, QtCore.Qt.white)
        p.setTransform(self._transform(left, pg))
        self.paint_layers(p, layers)

    def paint_layers(self, p, layers, colour=None):
        k, dots = self._scale, self.devicePixelRatioF()
        q = p.worldTransform().inverted()[0].mapRect(QtCore.QRectF(self.rect()))
        x0, y0, x1, y1 = q.left(), q.top(), q.right(), q.bottom()
        for pen, brush, lines, paths in layers:
            if pen is not None:
                pen = QtGui.QPen(pen)
                w = pen.widthF()
                shown = _shown_width(w * k * dots) / (k * dots)
                if pen.style() == QtCore.Qt.CustomDashLine:
                    pen.setDashPattern([v * w / shown for v in pen.dashPattern()])
                pen.setWidthF(shown)
                if colour is not None:
                    pen.setColor(colour)
            if brush is not None and colour is not None and brush.color().lightness() < 128:
                brush = QtGui.QBrush(colour)
            p.setPen(pen if pen is not None else QtCore.Qt.NoPen)
            p.setBrush(brush if brush is not None else QtCore.Qt.NoBrush)
            if lines:
                p.drawLines(lines)
            for path, (a, b, c, d) in paths:
                if a < x1 and c > x0 and b < y1 and d > y0:
                    p.drawPath(path)

    def _plate(self, words):
        room = QtCore.QRectF(self.rect()).adjusted(40, 40, -40, -40)
        box = QtGui.QFontMetricsF(self.font()).boundingRect(room, _MIDDLE, words).adjusted(-16, -9, 16, 9)
        if self._drawn:
            box.moveTop(12 + (BAND if self._warning else 0))
        return box

    def _place_cancel(self):
        if self._busy:
            box = self._plate(self._words())
            self.cancel.adjustSize()
            self.cancel.move(int(box.center().x() - self.cancel.width() / 2), int(box.bottom() + 8))

    def _paint_words(self, p, words):
        if not words:
            return
        box = self._plate(words)
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(32, 38, 43, 225))
        p.drawRoundedRect(box, 6, 6)
        p.setPen(QtGui.QColor("#FFFFFF"))
        p.drawText(box, _MIDDLE, words)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fitted:
            self.fit()
        self._place_cancel()

    def wheelEvent(self, event):
        from hybriddesign.gui import review_nav
        at_pointer, notch = review_nav.wheel()
        steps = event.angleDelta().y() / 120.0
        if steps:
            self.zoom((1.0 / notch) ** steps, event.position() if at_pointer else None)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MiddleButton:
            self._grab = event.position() - self._at
            self.setCursor(QtCore.Qt.ClosedHandCursor)
        elif event.button() == QtCore.Qt.LeftButton and self.hand is not None and self._drawn:
            self.hand.pressed(event)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._grab is not None:
            self._at = event.position() - self._grab
            self._fitted = False
            self._rest.start()
            self.update()
        elif self.hand is not None and self._drawn:
            self.hand.moved(event)
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.MiddleButton and self._grab is not None:
            self._grab = None
            self.unsetCursor()
        elif event.button() == QtCore.Qt.LeftButton and self.hand is not None and self._drawn:
            self.hand.released(event)
        elif event.button() == QtCore.Qt.RightButton and self.rect().contains(event.position().toPoint()):
            self.menu_asked.emit(event.globalPosition().toPoint())
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.MiddleButton:
            self.fit()
        elif event.button() == QtCore.Qt.LeftButton and self.hand is not None and self._drawn:
            self.hand.doubled(event)
        event.accept()

    def leaveEvent(self, event):
        if self.hand is not None:
            self.hand.left()
        super().leaveEvent(event)


def _shown_width(px):
    return px if px >= 2.0 else 0.6 + 0.7 * px
