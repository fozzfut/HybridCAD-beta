# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The tolerance of a size that is taken on a sheet: a part of the panel (gui/drawdocs_panel.py)."""
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign.drawdocs import fits

HOLES = ("H7", "H8", "H9", "H11", "H12", "G7", "F8", "E9", "D10", "JS7", "K7", "N7", "P7", "N9", "P9")
SHAFTS = ("h6", "h7", "h8", "h9", "h11", "g6", "f7", "e8", "d9", "js6", "k6", "m6", "n6", "p6", "r6", "s6")
NUMBERS = ("±0,05", "±0,1", "±0,2", "+0,1/0", "0/-0,1")
ANGLES = ("±15′", "±30′", "±1°")
NOTHING = "Click a size on the sheet to give it a tolerance or a fit"
RED, RED_DARK = "#D32F2F", "#FF8A80"


def latin(event):
    text, key = event.text(), event.nativeVirtualKey()
    if len(text) == 1 and text.isalpha() and not text.isascii() and 0x41 <= key <= 0x5A:
        return chr(key) if text.isupper() else chr(key).lower()
    return ""


class _Field(QtWidgets.QLineEdit):
    given_up = QtCore.Signal()

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Escape:
            self.given_up.emit()
            return
        letter = latin(event)
        super().keyPressEvent(QtGui.QKeyEvent(event.type(), event.key(), event.modifiers(), letter) if letter else event)


class _Row(QtWidgets.QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        more = index.data(QtCore.Qt.UserRole)
        if more:
            painter.save()
            role = QtGui.QPalette.HighlightedText if option.state & QtWidgets.QStyle.State_Selected else QtGui.QPalette.PlaceholderText
            painter.setPen(option.palette.color(role))
            painter.drawText(option.rect.adjusted(0, 0, -8, 0), int(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter), more)
            painter.restore()


class Size(QtWidgets.QWidget):
    given = QtCore.Signal(str, str)
    beside_picked = QtCore.Signal(bool)
    grown = QtCore.Signal()
    done = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._taken, self._row, self._quiet = None, None, False
        self.preferred = True
        self.words = QtWidgets.QLabel(NOTHING)
        self.words.setWordWrap(True)
        self.words.setTextFormat(QtCore.Qt.PlainText)
        self.number = QtWidgets.QComboBox()
        self.number.setToolTip("Which number of the inscription")
        self.tolerance = QtWidgets.QComboBox()
        self.tolerance.setEditable(True)
        self.tolerance.setLineEdit(_Field(self.tolerance))
        self.tolerance.setCompleter(None)
        self.tolerance.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.tolerance.setItemDelegate(_Row(self.tolerance))
        self.tolerance.setMaxVisibleItems(24)
        self.tolerance.setToolTip("As it stands on paper: a class (H7, js6), or the deviations (±0,1   +0,2/-0,1   -0,3). An empty field "
                                  "takes it off")
        for box in (self.number, self.tolerance):
            box.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(12)
            box.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.tolerance.view().setMinimumWidth(190)
        self.beside = QtWidgets.QCheckBox("Deviations beside the class")
        self.beside.setToolTip("H7(+0,025) and not H7 alone: who makes the part need not look them up")
        self.told = QtWidgets.QLabel()
        self.told.setWordWrap(True)
        self.told.setTextFormat(QtCore.Qt.PlainText)
        self.rows = QtWidgets.QFormLayout()
        self.rows.setSpacing(5)
        self.rows.setFieldGrowthPolicy(QtWidgets.QFormLayout.ExpandingFieldsGrow)
        self.rows.addRow("Number", self.number)
        self.rows.addRow("Tolerance", self.tolerance)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        lay.addWidget(self.words)
        lay.addLayout(self.rows)
        lay.addWidget(self.beside)
        lay.addWidget(self.told)
        self.number.activated.connect(lambda *_a: self._show(self.number.currentData()))
        self.tolerance.activated.connect(lambda *_a: self._apply())
        self.tolerance.lineEdit().editingFinished.connect(self._apply)
        self.tolerance.lineEdit().textEdited.connect(lambda *_a: self._look())
        self.tolerance.lineEdit().given_up.connect(self._give_up)
        self.beside.clicked.connect(self._beside_clicked)
        self.show_taken(None)

    def show_taken(self, taken):
        before = self._row["key"] if self._row else None
        self._taken = taken if isinstance(taken, dict) and taken["rows"] else None
        self.words.setText(self._title(taken) if self._taken else taken or NOTHING)
        rows = self._taken["rows"] if self._taken else []
        self._quiet = True
        self.number.clear()
        for row in rows:
            tol = row["tols"][0].rstrip("()") if len(set(row["tols"])) == 1 else ""
            self.number.addItem(" ".join(x for x in (_several(row), tol) if x), row["key"])
        self._quiet = False
        self.rows.setRowVisible(self.number, len(rows) > 1)
        self.rows.setRowVisible(self.tolerance, bool(rows))
        self.beside.setVisible(bool(rows))
        keys = [row["key"] for row in rows]
        self._row = None
        self._tell("")
        if rows:
            self._show(next((k for k in (self._taken.get("key"), before) if k in keys), keys[0]))

    @staticmethod
    def _title(taken):
        words = list(dict.fromkeys(taken["words"]))
        return words[0] if len(taken["words"]) == 1 else "%d sizes: %s" % (len(taken["words"]), ", ".join(words[:6]) + (", ..." if len(words) > 6 else ""))

    def _show(self, key):
        self._row = row = next(r for r in self._taken["rows"] if r["key"] == key)
        self._quiet = True
        self.number.setCurrentIndex(self.number.findData(key))
        self.tolerance.clear()
        lone = row["texts"][0] if len(set(row["texts"])) == 1 else None
        for n, group in enumerate(_offered(row)):
            if n:
                self.tolerance.insertSeparator(self.tolerance.count())
            for text in group:
                self.tolerance.addItem(text)
                if lone and fits.CLASS.match(text):
                    self.tolerance.setItemData(self.tolerance.count() - 1, fits.spelled(text, lone), QtCore.Qt.UserRole)
        kept = set(row["tols"])
        own = row["tols"][0] if len(kept) == 1 else ""
        self.tolerance.setCurrentIndex(self.tolerance.findText(own.rstrip("()"), QtCore.Qt.MatchFixedString | QtCore.Qt.MatchCaseSensitive))
        self.tolerance.setEditText(own.rstrip("()"))
        self.tolerance.lineEdit().setPlaceholderText("different ones" if len(kept) > 1 else "none")
        classes = [t for t in kept if t and fits.CLASS.match(t.rstrip("()"))]
        self.beside.setChecked(all(t.endswith("()") for t in classes) if classes else self.preferred)
        self._quiet = False
        self._look()

    def can(self):
        return self._row is not None

    def begin(self, text=""):
        if self._row is None:
            return False
        field = self.tolerance.lineEdit()
        field.setFocus(QtCore.Qt.ShortcutFocusReason)
        if text:
            field.setText(text)
            self._look()
        else:
            field.selectAll()
        return True

    def finish(self):
        if self.tolerance.lineEdit().hasFocus() and self.tolerance.lineEdit().isModified():
            self._apply()

    def _read(self):
        text = self.tolerance.currentText().strip()
        if not text:
            return ""
        kept = fits.read(text, self._row["kind"] == "°")
        if fits.CLASS.match(kept) and self.beside.isChecked():
            kept += "()"
        return kept

    def _apply(self):
        if self._quiet or self._row is None:
            return
        try:
            kept = self._read()
        except ValueError as exc:
            self._tell(str(exc), wrong=True)
            return
        if not kept and len(set(self._row["tols"])) > 1 and not self.tolerance.lineEdit().isModified():
            return
        if any(t != kept for t in self._row["tols"]):
            self.given.emit(self._row["key"], kept)
        if self.tolerance.lineEdit().hasFocus():
            self.tolerance.lineEdit().selectAll()

    def _give_up(self):
        self._show(self._row["key"])
        self.done.emit()

    def _beside_clicked(self, on):
        self.preferred = on
        self.beside_picked.emit(on)
        self._apply()

    def _look(self):
        if self._quiet or self._row is None:
            return
        try:
            kept = self._read()
        except ValueError:
            kept = ""
        self.beside.setEnabled(not kept or bool(fits.CLASS.match(kept.rstrip("()"))))
        out = []
        for text in list(dict.fromkeys(self._row["texts"]))[:4] if kept else ():
            ends = fits.between(kept, text)
            sign = self._row["kind"] if self._row["kind"] != "°" else ""
            out.append("%s%s has no numbers for it" % (sign, text) if ends is None else "%s%s: from %s to %s" % (sign, text, *ends))
        field, hole = fits.CLASS.match(kept.rstrip("()")), self._row["inner"]
        if field and hole is not None and field.group(1).isupper() != hole:
            out.append("%s is for %s, this is the size of %s: %s" % (field.group(), *(("a shaft", "a hole") if hole else ("a hole", "a shaft")), field.group().swapcase()))
        self._tell("\n".join(out))

    def _tell(self, text, wrong=False):
        from hybriddesign.gui import theme
        self.told.setText(text)
        self.told.setVisible(bool(text))
        self.told.setStyleSheet("QLabel{color:%s}" % (RED_DARK if theme.is_dark() else RED) if wrong else "")
        self.grown.emit()


def _several(row):
    sign, texts = row["kind"] if row["kind"] != "°" else "", list(dict.fromkeys(row["texts"]))
    return ", ".join(sign + t for t in texts[:3]) + (", ..." if len(texts) > 3 else "")


def _offered(row):
    if row["kind"] == "°":
        return [ANGLES]
    if row["kind"] == "R":
        return [NUMBERS]
    if row["inner"] is None:
        return [NUMBERS, HOLES[:5], SHAFTS[:5]]
    return [HOLES if row["inner"] else SHAFTS, NUMBERS]
