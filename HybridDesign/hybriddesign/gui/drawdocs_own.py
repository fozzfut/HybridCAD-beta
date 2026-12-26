# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The words of a note and what a sign of roughness says: a part of the panel beside a sheet (gui/drawdocs_panel.py)."""
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign.drawdocs.auto import own
from hybriddesign.drawdocs.eskd import eskd_pdf
from hybriddesign.gui.drawdocs_size import RED, RED_DARK, _Field

VALUES = ("Ra 0,2", "Ra 0,4", "Ra 0,8", "Ra 1,6", "Ra 3,2", "Ra 6,3", "Ra 12,5", "Ra 25", "Rz 20", "Rz 40", "Rz 80", "Rz 160")

WAYS = (("Any process", "", "How the surface is made is left to the shop"),
        ("Material removed", "cut", "Turned, milled, ground: a layer of material is taken off"),
        ("Material not removed", "kept", "Cast, rolled, drawn, or left as it was supplied"))
SIGNS = "Ø±°×√"
FIRST = {"value": "Ra 1,6", "how": "", "more": ""}


def _picture(how, colour):
    picture = QtGui.QPixmap(36, 36)
    picture.setDevicePixelRatio(2.0)
    picture.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(picture)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setPen(QtGui.QPen(colour, 1.4, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin))
    p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(*q) for q in ((2.0, 8.5), (6.0, 15.5), (13.5, 2.5))]))
    if how == "cut":
        p.drawLine(QtCore.QPointF(2.0, 8.5), QtCore.QPointF(10.0, 8.5))
    elif how == "kept":
        p.drawEllipse(QtCore.QPointF(6.0, 10.9), 2.3, 2.3)
    p.end()
    return QtGui.QIcon(picture)


class _Words(QtWidgets.QPlainTextEdit):
    done, given_up, left = QtCore.Signal(), QtCore.Signal(), QtCore.Signal()

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
            if event.modifiers() & QtCore.Qt.ShiftModifier:
                self.insertPlainText("\n")
            else:
                self.done.emit()
        elif event.key() == QtCore.Qt.Key_Escape:
            self.given_up.emit()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() not in (QtCore.Qt.ActiveWindowFocusReason, QtCore.Qt.PopupFocusReason, QtCore.Qt.MenuBarFocusReason):
            self.left.emit()


class Own(QtWidgets.QWidget):
    told = QtCore.Signal()
    done = QtCore.Signal()
    given_up = QtCore.Signal()
    grown = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.kind, self._quiet = None, False
        self.hint = self._label()
        self.value, self.way = QtWidgets.QComboBox(), QtWidgets.QComboBox()
        self.value.setEditable(True)
        self.value.setLineEdit(_Field(self.value))
        self.value.setCompleter(None)
        self.value.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.value.addItems(VALUES)
        self.value.setMaxVisibleItems(len(VALUES))
        self.value.setToolTip("Ra or Rz with its value: 1,6 is Ra 1,6")
        for name, how, tip in WAYS:
            self.way.addItem(_picture(how, self.palette().color(QtGui.QPalette.Text)), name, how)
            self.way.setItemData(self.way.count() - 1, tip, QtCore.Qt.ToolTipRole)
        self.way.setToolTip("How the surface is made: the sign tells it by a bar or a circle")
        for box in (self.value, self.way):
            box.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(12)
            box.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.more = QtWidgets.QLineEdit()
        self.more.setPlaceholderText("none")
        self.more.setToolTip("Stands over the shelf of the sign when only this process gives the surface it needs: polished, lapped")
        self.words = _Words()
        self.words.setTabChangesFocus(True)
        self.words.setFixedHeight(self.words.fontMetrics().lineSpacing() * 3 + 12)
        self.signs = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(self.signs)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)
        for sign in SIGNS:
            key = QtWidgets.QToolButton()
            key.setText(sign)
            key.setFocusPolicy(QtCore.Qt.NoFocus)
            key.clicked.connect(lambda _on=False, sign=sign: self.words.insertPlainText(sign))
            row.addWidget(key)
        row.addStretch(1)
        self.wrong = self._label()
        self.rows = QtWidgets.QFormLayout()
        self.rows.setSpacing(5)
        self.rows.setFieldGrowthPolicy(QtWidgets.QFormLayout.ExpandingFieldsGrow)
        self.rows.addRow("Value", self.value)
        self.rows.addRow("Surface", self.way)
        self.rows.addRow("Process", self.more)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        for item in (self.hint, self.rows, self.words, self.signs, self.wrong):
            lay.addLayout(item) if item is self.rows else lay.addWidget(item)
        self.value.activated.connect(lambda *_a: self._value_given())
        self.value.lineEdit().editingFinished.connect(self._value_given)
        self.value.lineEdit().returnPressed.connect(self.done.emit)
        self.value.lineEdit().given_up.connect(self.given_up.emit)
        self.way.activated.connect(lambda *_a: self._tell())
        self.more.editingFinished.connect(self._tell)
        self.more.returnPressed.connect(self.done.emit)
        self.words.textChanged.connect(self._tell)
        self.words.done.connect(self.done.emit)
        self.words.given_up.connect(self.given_up.emit)

    @staticmethod
    def _label():
        label = QtWidgets.QLabel()
        label.setWordWrap(True)
        label.setTextFormat(QtCore.Qt.PlainText)
        return label

    def show_fields(self, kind, fields=None, hint=""):
        self._quiet = True
        self.kind = kind
        rough = kind == "rough"
        for n in range(self.rows.rowCount()):
            self.rows.setRowVisible(n, rough)
        self.words.setVisible(not rough)
        self.signs.setVisible(not rough)
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint))
        fields = fields or {}
        if rough:
            self.value.setCurrentIndex(self.value.findText(fields.get("value") or ""))
            self.value.setEditText(fields.get("value") or "")
            self.way.setCurrentIndex(max(0, self.way.findData(fields.get("how") or "")))
            self.more.setText(fields.get("more") or "")
        elif self.words.toPlainText() != "\n".join(fields.get("text") or ()):
            self.words.setPlainText("\n".join(fields.get("text") or ()))
        self._quiet = False
        self._look()

    def fields(self):
        if self.kind == "rough":
            return {"value": own.rough_value(self.value.currentText()), "how": self.way.currentData() or "", "more": " ".join(self.more.text().split())}
        rows = [" ".join(t.split()) for t in self.words.toPlainText().split("\n")]
        while rows and not rows[-1]:
            rows.pop()
        return {"text": rows if any(rows) else []}

    def begin(self, text=""):
        field = self.value.lineEdit() if self.kind == "rough" else self.words
        field.setFocus(QtCore.Qt.ShortcutFocusReason)
        if text and self.kind == "rough":
            field.setText(text)
        else:
            field.selectAll()
        return True

    def typing(self):
        return self.value.lineEdit().hasFocus() or self.more.hasFocus() or self.words.hasFocus()

    def finish(self):
        if self.value.lineEdit().hasFocus():
            self._value_given()
        elif self.more.hasFocus():
            self._tell()

    def _value_given(self):
        if not self._quiet:
            self.value.setEditText(own.rough_value(self.value.currentText()))
            self._tell()

    def _tell(self):
        if not self._quiet:
            self._look()
            self.told.emit()

    def _look(self):
        from hybriddesign.gui import theme
        said = self.fields()
        text = "".join(said["text"]) if self.kind == "note" else said["value"] + said["more"]
        missing = sorted(eskd_pdf.missing_glyphs(text))
        self.wrong.setText("The letters of the sheet have no %s" % ", ".join(missing) if missing else "")
        self.wrong.setVisible(bool(missing))
        self.wrong.setStyleSheet("QLabel{color:%s}" % (RED_DARK if theme.is_dark() else RED))
        self.grown.emit()
