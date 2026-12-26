# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel beside the paper: what the sheet says beside the geometry, how the part is shown, what the check found."""
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign.drawdocs import materials, standards, store
from hybriddesign.drawdocs.eskd.eskd_pdf import scale_text
from hybriddesign.gui.drawdocs_own import Own
from hybriddesign.gui.drawdocs_size import Size

PAUSE_MS = 700
WIDTH = 310
AUTO = "Automatic"
SELECTED = {None: "SELECTED SIZE", "rough": "ROUGHNESS", "note": "NOTE"}
VIEWS = ((AUTO, "auto"), ("Front", "front"), ("Back", "back"), ("Right", "right"), ("Left", "left"), ("Top", "top"),
         ("Bottom", "bottom"), ("As in the 3D view", "camera"))
TURNS = (("As it is", 0), ("90°", 1), ("180°", 2), ("270°", 3))
SIGNERS = ("Drawn", "Checked", "Process", "Standards", "Approved")
ROUGHNESS = ("Ra 0,8", "Ra 1,6", "Ra 3,2", "Ra 6,3", "Ra 12,5")
RED, AMBER, GREEN = "#D32F2F", "#B26A00", "#2E7D32"
RED_DARK, AMBER_DARK, GREEN_DARK = "#FF8A80", "#FFCC80", "#A5D6A7"


class _Part(QtWidgets.QWidget):
    def __init__(self, title, folded=False, lines=False):
        super().__init__()
        self.head = QtWidgets.QToolButton()
        self.head.setText(title)
        self.head.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.head.setCheckable(True)
        self.head.setAutoRaise(True)
        font = self.head.font()
        font.setBold(True)
        self.head.setFont(font)
        self.head.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.body = QtWidgets.QWidget()
        self.rows = QtWidgets.QVBoxLayout(self.body) if lines else QtWidgets.QFormLayout(self.body)
        self.rows.setContentsMargins(6, 2, 2, 6)
        self.rows.setSpacing(5)
        if not lines:
            self.rows.setFieldGrowthPolicy(QtWidgets.QFormLayout.ExpandingFieldsGrow)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)
        lay.addWidget(self.head)
        lay.addWidget(self.body)
        self.head.toggled.connect(self._show)
        self.head.setChecked(not folded)
        self._show(not folded)

    def _show(self, on):
        self.head.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
        self.body.setVisible(on)


class Findings(QtWidgets.QTextEdit):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.setObjectName("HDSheetFindings")
        self.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("#HDSheetFindings{background:transparent;border:none;padding:0}")
        self.viewport().setAutoFillBackground(False)
        self.document().setDocumentMargin(0)

    def show_rows(self, rows):
        if rows == self.rows:
            return
        self.rows = rows
        self.clear()
        self.setVisible(bool(rows))
        cursor, block, plain = QtGui.QTextCursor(self.document()), QtGui.QTextBlockFormat(), self.palette().color(QtGui.QPalette.WindowText)
        block.setBottomMargin(5)
        cursor.beginEditBlock()
        for n, (colour, text, _all) in enumerate(rows):
            letters = QtGui.QTextCharFormat()
            letters.setForeground(QtGui.QColor(colour) if colour else plain)
            cursor.setBlockFormat(block) if not n else cursor.insertBlock(block)
            cursor.insertText(" ".join(text.splitlines()), letters)
        cursor.endEditBlock()

    def fit(self, width):
        self.document().setTextWidth(width)
        self.setFixedHeight(int(self.document().size().height()) + 1)

    def all_of(self, pos):
        n = self.cursorForPosition(pos).blockNumber()
        return self.rows[n][2] if n < len(self.rows) else ""

    def viewportEvent(self, event):
        if event.type() == QtCore.QEvent.ToolTip:
            QtWidgets.QToolTip.showText(event.globalPos(), self.all_of(event.pos()), self.viewport())
            return True
        return super().viewportEvent(event)

    def wheelEvent(self, event):
        event.ignore()


class Panel(QtWidgets.QScrollArea):
    card_edited = QtCore.Signal()
    options_edited = QtCore.Signal()
    update_asked = QtCore.Signal()
    follow_asked = QtCore.Signal(bool)
    standard_picked = QtCore.Signal(str)
    hand_asked = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("HDSheetPanel")
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.setMinimumWidth(WIDTH - 40)
        self._quiet = False
        self._technology = None
        self._camera = None
        self._card_timer, self._options_timer = self._timer(self.card_edited), self._timer(self.options_edited)
        page = QtWidgets.QWidget()
        self.lay = QtWidgets.QVBoxLayout(page)
        self.lay.setContentsMargins(8, 8, 8, 8)
        self.lay.setSpacing(6)
        self._state_row()
        self._selected()
        self._standard_row()
        self._title_block()
        self._requirements()
        self._layout_rows()
        self._company()
        self._check()
        self.lay.addStretch(1)
        self.setWidget(page)
        for part in page.findChildren(_Part):
            part.head.toggled.connect(lambda _on: QtCore.QTimer.singleShot(0, self, self._fit))
        self.set_standard(standards.DEFAULT)

    def sizeHint(self):
        return QtCore.QSize(WIDTH, 600)

    def _fit(self):
        page = self.widget()
        if page is not None:
            wide = self.viewport().width()
            sides = [lay.contentsMargins() for lay in (self.lay, self.check.rows)]
            self.found.fit(wide - sum(m.left() + m.right() for m in sides))
            self.lay.invalidate()
            page.setMinimumHeight(max(0, self.lay.totalHeightForWidth(wide)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _timer(self, signal):
        t = QtCore.QTimer(self)
        t.setSingleShot(True)
        t.setInterval(PAUSE_MS)
        t.timeout.connect(signal.emit)
        return t

    def _state_row(self):
        self.state = QtWidgets.QLabel()
        self.state.setWordWrap(True)
        self.update_button = QtWidgets.QPushButton("Update")
        self.update_button.setToolTip("Draw the sheet again from the part as it is now")
        self.update_button.clicked.connect(self.update_asked.emit)
        self.update_button.setVisible(False)
        self.follow = QtWidgets.QCheckBox("Update automatically")
        self.follow.setToolTip("The sheet in front is drawn again by itself when its part has changed. What was changed by hand stays "
                               "on it, and it can be worked on meanwhile")
        self.follow.clicked.connect(lambda *_a: self.follow_asked.emit(self.follow.isChecked()))
        self.verdict = QtWidgets.QLabel()
        self.verdict.setWordWrap(True)
        self.verdict.setTextFormat(QtCore.Qt.RichText)
        self.verdict.linkActivated.connect(self._to_check)
        self.by_hand = QtWidgets.QLabel()
        self.by_hand.setWordWrap(True)
        self.by_hand.setTextFormat(QtCore.Qt.RichText)
        self.by_hand.linkActivated.connect(self.hand_asked.emit)
        self.by_hand.setVisible(False)
        self.lay.addWidget(self.state)
        self.lay.addWidget(self.update_button)
        self.lay.addWidget(self.follow)
        self.lay.addWidget(self.verdict)
        self.lay.addWidget(self.by_hand)

    def _selected(self):
        self.selected = _Part(SELECTED[None], lines=True)
        self.sized, self.own = Size(), Own()
        for fields in (self.sized, self.own):
            fields.grown.connect(lambda: QtCore.QTimer.singleShot(0, self, self._fit))
            self.selected.rows.addWidget(fields)
        self.own.setVisible(False)
        self.lay.addWidget(self.selected)

    def show_own(self, kind, fields, hint):
        self.selected.head.setText(SELECTED[kind])
        self.selected.head.setChecked(True)
        self.sized.setVisible(False)
        self.own.show_fields(kind, fields, hint)
        self.own.setVisible(True)
        return self.own.fields()

    def show_sized(self):
        self.selected.head.setText(SELECTED[None])
        self.own.setVisible(False)
        self.sized.setVisible(True)

    def _standard_row(self):
        self.standard = QtWidgets.QComboBox()
        self.standard.setToolTip("The standard all the drawings of the project are made by: the frame and the title block, the "
                                 "language, how sizes, holes and threads are written. The views and the numbers stay the same, "
                                 "and every standard has names and materials of its own")
        self.standard.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        for key, name in standards.STANDARDS:
            self.standard.addItem(name, key)
        self.standard.activated.connect(lambda _n: self.standard_picked.emit(self.standard.currentData()))
        row = QtWidgets.QFormLayout()
        row.setContentsMargins(6, 0, 2, 0)
        row.setFieldGrowthPolicy(QtWidgets.QFormLayout.ExpandingFieldsGrow)
        row.addRow("Standard", self.standard)
        self.lay.addLayout(row)

    def _line(self, part, label, tip=""):
        box = QtWidgets.QLineEdit()
        box.setToolTip(tip)
        box.textEdited.connect(self._card_touched)
        box.returnPressed.connect(self._card_now)
        part.rows.addRow(label, box)
        return box

    def _combo(self, part, label, items, tip="", editable=False):
        box = QtWidgets.QComboBox()
        box.setToolTip(tip)
        box.setEditable(editable)
        box.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        box.setMinimumContentsLength(12)
        box.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        for text, data in items:
            box.addItem(text, data)
        part.rows.addRow(label, box)
        return box

    def _title_block(self):
        part = _Part("TITLE BLOCK")
        self.designation = self._line(part, "Designation", "The number of the document")
        self.name = self._line(part, "Name", "What the part is called")
        self.material = self._combo(part, "Material", (), "As the title block is to say it. A material of the list brings its "
                                    "density; any other is typed in. By ESKD a slash between spaces puts the rolled product over "
                                    "the grade", editable=True)
        self.material.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.material.view().setMinimumWidth(270)
        self.material.activated.connect(self._material_picked)
        self.material.lineEdit().textEdited.connect(self._card_touched)
        self.density = QtWidgets.QDoubleSpinBox()
        self.density.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.density.setRange(0, 25)
        self.density.setDecimals(3)
        self.density.setSingleStep(0.05)
        self.density.setSpecialValueText("not set")
        self.density.setSuffix(" g/cm³")
        self.density.setToolTip("The mass on the sheet is the volume of the part times this")
        self.density.valueChanged.connect(self._card_touched)
        part.rows.addRow("Density", self.density)
        self.mass = QtWidgets.QLabel("-")
        part.rows.addRow("Mass", self.mass)
        self.ra = self._combo(part, "Roughness", [(r, r) for r in ROUGHNESS], "Of the surfaces that have no sign of their own",
                              editable=True)
        self.ra.activated.connect(self._card_now)
        self.ra.lineEdit().textEdited.connect(self._card_touched)
        self.tolerances = self._line(part, "Tolerances", "The general tolerances: of the sizes that have none of their own")
        self.lit = self._line(part, "Letter", "The letter of the document, graph 4 of the title block")
        self.ver = self._line(part, "Version", "The version of the document")
        self.lay.addWidget(part)

    def _requirements(self):
        part = _Part("REQUIREMENTS")
        self.tr = QtWidgets.QPlainTextEdit()
        self.tr.setToolTip("Technical requirements over the title block, a line for each. Those the sheet itself needs "
                           "(its tables, the radii not shown) are added to them")
        self.tr.setTabChangesFocus(True)
        self.tr.setFixedHeight(84)
        self.tr.textChanged.connect(self._card_touched)
        part.rows.addRow(self.tr)
        self.lay.addWidget(part)

    def _layout_rows(self):
        part = _Part("VIEWS AND SHEET")
        self.side = self._combo(part, "Main view", VIEWS, "Which side of the part the main view shows")
        self.turn = self._combo(part, "Turned by", TURNS, "The main view turned on the sheet")
        self.format = self._combo(part, "Format", [(AUTO, None)] + [(f, f) for f in ("A4", "A3", "A2", "A1")],
                                  "Automatic: the smallest one the part fits on")
        self.scale = self._combo(part, "Scale", [(AUTO, None)], "Automatic: the largest one that fits. The list has those of the standard")
        self.iso, self._iso = QtWidgets.QCheckBox("Axonometric view"), None
        self.iso.setToolTip("Drawn where the sheet has room for it")
        part.rows.addRow(self.iso)
        for box in (self.side, self.turn, self.format, self.scale):
            box.activated.connect(self._options_now)
        self.iso.clicked.connect(self._iso_asked)
        self.lay.addWidget(part)

    def _company(self):
        part = _Part("COMPANY AND SIGNATURES", folded=True)
        self.org = self._line(part, "Company", "Company, letter, date and signatures are the same on every sheet of the project")
        self.date = self._line(part, "Date", "The date beside the first signature")
        self.signs = {role: self._line(part, name) for role, name in zip(store.ROLES, SIGNERS)}
        self.lay.addWidget(part)

    def _check(self):
        self.check, self.found = _Part("CHECK", lines=True), Findings()
        self.check.rows.addWidget(self.found)
        self.lay.addWidget(self.check)

    def _card_touched(self, *_args):
        if not self._quiet:
            self._card_timer.start()

    def _card_now(self, *_args):
        if not self._quiet:
            self._card_timer.stop()
            self.card_edited.emit()

    def _options_now(self, *_args):
        if not self._quiet:
            self._options_timer.start(1)

    def _iso_asked(self, checked):
        self._iso = checked
        self._options_now()

    def _material_picked(self, *_args):
        density = materials.density_of(self.material.currentText())
        if density:
            self._quiet = True
            self.density.setValue(density)
            self._quiet = False
        self._card_now()

    def flush(self):
        self.sized.finish()
        self.own.finish()
        for timer in (self._card_timer, self._options_timer):
            if timer.isActive():
                timer.stop()
                timer.timeout.emit()

    def set_standard(self, key):
        std = standards.get(key)
        self._quiet = True
        self._pick(self.standard, std.key)
        self._key, self._absent = std.key, std.absent
        boxes = dict(self.signs, lit=self.lit, tolerances=self.tolerances)
        for name, box in boxes.items():
            box.parentWidget().layout().setRowVisible(box, name not in std.absent)
        self.material.clear()
        for name, density in materials.offered(std.key):
            self.material.addItem(name, density)
        asked = self.scale.currentData()
        self.scale.clear()
        self.scale.addItem(AUTO, None)
        for sc in std.scales:
            self.scale.addItem(scale_text(sc), list(sc))
        self._pick(self.scale, asked)
        self._quiet = False
        QtCore.QTimer.singleShot(0, self, self._fit)

    def set_card(self, card):
        self._quiet = True
        self._technology = card.get("technology")
        self.designation.setText(card["designation"])
        self.name.setText(card["name"])
        self.material.setCurrentIndex(self.material.findText(card["material"]))
        self.material.setEditText(card["material"])
        self.density.setValue(card.get("density") or 0.0)
        self.ra.setCurrentIndex(self.ra.findText(card["ra"]))
        self.ra.setEditText(card["ra"])
        self.tolerances.setText(card.get("tolerances") or "")
        self.lit.setText(card["lit"])
        self.ver.setText(card["ver"])
        self.tr.setPlainText("\n".join(card["tr"]))
        self.org.setText(card["org"])
        self.date.setText(card["date"])
        for role, box in self.signs.items():
            box.setText(card["signs"].get(role, ""))
        self._quiet = False

    def card(self):
        card = {"designation": self.designation.text().strip(), "name": self.name.text().strip(),
                "material": self.material.currentText().strip(), "density": round(self.density.value(), 3) or None,
                "technology": self._technology, "ra": self.ra.currentText().strip(), "lit": self.lit.text().strip(),
                "ver": self.ver.text().strip(), "tr": [t.strip() for t in self.tr.toPlainText().splitlines() if t.strip()],
                "org": self.org.text().strip(), "date": self.date.text().strip(),
                "signs": {role: box.text().strip() for role, box in self.signs.items() if box.text().strip()}}
        if "tolerances" not in self._absent:
            card["tolerances"] = self.tolerances.text().strip()
        return card

    def set_options(self, options):
        self._quiet = True
        side = options.get("side") or "auto"
        self._camera = side if not isinstance(side, str) else None
        self._pick(self.side, "camera" if self._camera else side)
        self._pick(self.turn, options.get("turn") or 0)
        formats = options.get("formats") or []
        self._pick(self.format, formats[0] if len(formats) == 1 else None)
        self._pick(self.scale, options.get("scale"))
        self._iso = options.get("iso")
        self.iso.setChecked(self._iso is not False)
        self._quiet = False

    @staticmethod
    def _pick(box, data):
        box.setCurrentIndex(next((n for n in range(box.count()) if box.itemData(n) == data), 0))

    def options(self, camera=None):
        side = self.side.currentData()
        if side == "camera":
            if self._camera is None and camera is not None:
                self._camera = camera()
            side = self._camera or "auto"
        else:
            self._camera = None
        fmt = self.format.currentData()
        return {"standard": self._key, "side": side, "turn": self.turn.currentData(),
                "formats": [fmt] if fmt else None, "scale": self.scale.currentData(), "iso": self._iso}

    def set_state(self, text, update=False, enabled=True):
        self.state.setText(text)
        self.state.setVisible(bool(text))
        self.update_button.setVisible(update)
        self.standard.setEnabled(enabled)
        for part in self.widget().findChildren(_Part):
            if part not in (self.check, self.selected):
                part.body.setEnabled(enabled)
        self._fit()

    def set_mass(self, mass):
        self.mass.setText("-" if mass is None else ("%.3f kg" if mass < 1 else "%.2f kg") % mass)

    def set_by_hand(self, edits):
        marks, own = list((edits.get("marks") or {}).values()), [t["kind"] for t in (edits.get("own") or {}).values()]
        moved = sum(bool(m.get("move")) and not m.get("hide") for m in marks) + len(edits.get("views") or {})
        kinds = ((moved, "moved", "move", "put back"), (sum(bool(m.get("hide")) for m in marks), "taken off", "hide", "show"),
                 (sum(len(m.get("tol") or ()) for m in marks), "with a tolerance", "tol", "remove"),
                 (own.count("rough"), "sign%s" % "s"[:own.count("rough") != 1], "rough", "remove"),
                 (own.count("note"), "note%s" % "s"[:own.count("note") != 1], "note", "remove"))
        said = ['%d %s (<a href="%s">%s</a>)' % (n, words, kind, back) for n, words, kind, back in kinds if n]
        self.by_hand.setText("By hand: %s" % ", ".join(said) if said else "")
        self.by_hand.setVisible(bool(said))
        self._fit()

    def set_report(self, report, options=None):
        from hybriddesign.gui import theme
        red, amber, green = (RED_DARK, AMBER_DARK, GREEN_DARK) if theme.is_dark() else (RED, AMBER, GREEN)
        self.verdict.setVisible(bool(report))
        if not report:
            self.verdict.setText("")
            self.found.show_rows([])
            return
        if self._iso is None:
            self.iso.setChecked(bool(report.get("iso")))
        errors, warnings = list(report.get("errors") or []), list(report.get("warnings") or [])
        errors += [p for p in report.get("print") or [] if p not in errors]
        asked = (options or {}).get("scale")
        if asked and scale_text(asked) != report["scale"]:
            warnings.insert(0, "%s does not fit on %s: drawn %s" % (scale_text(asked), report["format"], report["scale"]))
        found = [(red, t) for t in errors] + [(amber, t) for t in warnings] + [(None, t) for t in report.get("notes") or []]
        rows = [(colour, *_short(text)) for colour, text in found]
        if report.get("checked"):
            rows.insert(0, (green, "%d numbers of the sheet measured on the part" % report["checked"],
                            "Every number printed on the sheet was measured again on the solid"))
        self.found.show_rows(rows)
        if errors:
            colour, words = red, "%d to put right on this sheet" % len(errors)
        elif warnings:
            colour, words = amber, "Checked: %d to look at" % len(warnings)
        else:
            colour, words = green, "Checked: nothing to put right"
        self.verdict.setText('<a href="check" style="color:%s">%s</a>' % (colour, words))
        QtCore.QTimer.singleShot(0, self, self._fit)

    def _to_check(self, *_args):
        self.check.head.setChecked(True)
        self.ensureWidgetVisible(self.check, 0, 0)
        self.verticalScrollBar().setValue(min(self.verticalScrollBar().maximum(), self.check.y()))


def _short(text):
    return text.split(" — ")[0], text
