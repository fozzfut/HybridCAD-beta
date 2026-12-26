# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The user's parameters in a table (ops/params.py), and the numbers of the design's sheets (ops/sheet_params.py)."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import HDError

COLUMNS = ("Name", "Unit", "Expression", "Value", "Comment")
NAME, UNIT, EXPRESSION, VALUE, COMMENT = range(5)
EDITED = (NAME, EXPRESSION, COMMENT)
WIDTHS = (170, 40, 210, 90)
FOLLOW_MS = 400
HINT = ("In the number of a sketch dimension, or in a field, write a name of this table, alone or in a formula: "
        "width * 2 + 5. The formulas here may use the names, too")
SHEET_HINT = HINT + ". A name in italics is only what stands beside the cell: type one of letters, digits and _ to use it"

_open = {}


class ParametersDialog(object):
    def __init__(self, doc):
        from PySide import QtCore, QtWidgets
        self.name, self.filling, self.shown = doc.Name, False, None
        self.dialog = dialog = QtWidgets.QDialog(Gui.getMainWindow())
        dialog.setObjectName("HDParameters")
        dialog.setWindowTitle("Parameters - %s" % doc.Label)
        self.find = QtWidgets.QLineEdit(dialog)
        self.find.setPlaceholderText("Find")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(lambda *_a: self.sift())
        self.table = QtWidgets.QTableWidget(0, len(COLUMNS), dialog)
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate(WIDTHS):
            self.table.setColumnWidth(column, width)
        self.note = QtWidgets.QLabel(HINT, dialog)
        self.note.setWordWrap(True)
        self.add_menu = QtWidgets.QMenu(dialog)
        for unit, text in (("mm", "Length, mm"), ("deg", "Angle, deg"), ("", "Plain number")):
            self.add_menu.addAction(text).triggered.connect(lambda *_a, u=unit: self.add(u))
        self.add_button = QtWidgets.QPushButton("Add", dialog)
        self.add_button.setMenu(self.add_menu)
        self.delete_button = QtWidgets.QPushButton("Delete", dialog)
        self.delete_button.clicked.connect(self.delete)
        self.close_button = QtWidgets.QPushButton("Close", dialog)
        self.close_button.clicked.connect(dialog.close)
        for button in (self.add_button, self.delete_button, self.close_button):
            button.setAutoDefault(False)
        self.hint = HINT
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.add_button)
        row.addWidget(self.delete_button)
        row.addStretch(1)
        row.addWidget(self.close_button)
        lay = QtWidgets.QVBoxLayout(dialog)
        lay.addWidget(self.find)
        lay.addWidget(self.table)
        lay.addWidget(self.note)
        lay.addLayout(row)
        self.table.itemChanged.connect(self.changed)
        self.timer = QtCore.QTimer(dialog)
        self.timer.setInterval(FOLLOW_MS)
        self.timer.timeout.connect(self.follow)
        self.timer.start()
        dialog.resize(760, 420)
        self.fill()

    def doc(self):
        return App.listDocuments().get(self.name)

    def rows(self):
        from hybriddesign.ops import params, sheet_params
        doc = self.doc()
        own = [(name, (name, unit, params.formula(doc, name), ("%.10g %s" % (value, unit)).strip(), params.comment(doc, name)),
                True, "%s.%s" % (params.LABEL, name)) for name, value, unit in params.listing(doc)]
        return own + [(n.key, (n.name, n.unit or "", n.text, n.value, n.comment), n.named,
                       "%s.%s" % (doc.getObject(n.sheet).Label, n.cell)) for n in sheet_params.listing(doc)]

    def fill(self, keep=None):
        import time
        from PySide import QtCore, QtWidgets
        started = time.perf_counter()
        rows = self.rows()
        self.timer.setInterval(max(FOLLOW_MS, int((time.perf_counter() - started) * 40000)))
        keep = keep or self.current()
        self.filling = True
        try:
            self.table.setRowCount(len(rows))
            for r, (key, texts, named, where) in enumerate(rows):
                for c, text in enumerate(texts):
                    item = QtWidgets.QTableWidgetItem(text)
                    item.setData(QtCore.Qt.UserRole, key)
                    if c not in EDITED:
                        item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                    if c == NAME:
                        item.setToolTip(where)
                        if not named:
                            font = item.font()
                            font.setItalic(True)
                            item.setFont(font)
                    elif len(text) > 20:
                        item.setToolTip(text)
                    self.table.setItem(r, c, item)
                if key == keep:
                    self.table.setCurrentCell(r, max(0, self.table.currentColumn()))
        finally:
            self.filling = False
        if self.note.text() == self.hint:
            self.note.setText(HINT if all(row[2] for row in rows) else SHEET_HINT)
        self.hint = HINT if all(row[2] for row in rows) else SHEET_HINT
        self.shown = rows
        self.sift()

    def sift(self):
        wanted = self.find.text().strip().lower()
        for r, (_key, texts, _named, where) in enumerate(self.shown or ()):
            self.table.setRowHidden(r, bool(wanted) and not any(wanted in text.lower() for text in texts + (where,)))

    def follow(self):
        from PySide import QtWidgets
        if self.doc() is None:
            self.dialog.close()
            return
        if self.dialog.isVisible() and self.table.state() != QtWidgets.QAbstractItemView.EditingState:
            self.dialog.setWindowTitle("Parameters - %s" % self.doc().Label)
            if self.rows() != self.shown:
                self.fill()

    def current(self):
        from PySide import QtCore
        item = self.table.currentItem()
        return _key(item.data(QtCore.Qt.UserRole)) if item is not None else None

    def step(self, title, work):
        from hybriddesign.gui import context_gui
        tx = context_gui.Transaction(self.doc(), title).begin()
        try:
            out = work(self.doc())
            done = tx.commit()
        except HDError as exc:
            tx.abort()
            self.note.setText("%s. %s" % (exc.message.rstrip("."), exc.hint) if exc.hint else exc.message)
            return None
        except Exception:
            tx.abort()
            raise
        self.note.setText(self.hint if done else tx.failed)
        return out if done else None

    def changed(self, item):
        if self.filling:
            return
        from PySide import QtCore
        from hybriddesign.ops import params, sheet_params
        key, text, column = _key(item.data(QtCore.Qt.UserRole)), item.text().strip(), item.column()
        if text == dict((row[0], row[1]) for row in self.shown)[key][column]:
            return
        of = sheet_params if isinstance(key, tuple) else params
        work = {NAME: of.rename, EXPRESSION: of.write, COMMENT: of.set_comment}[column]
        done = self.step("HD Change Parameter", lambda doc: work(doc, key, text))
        self.fill(text if column == NAME and done and of is params else key)

    def add(self, unit):
        from hybriddesign.ops import params, sheet_params
        value = {"mm": 10.0, "deg": 90.0, "": 1.0}[unit]

        def work(doc):
            if params.find(doc) is None and sheet_params.holder(doc) is not None:
                taken = sheet_params.names(doc)
                return sheet_params.add(doc, next(n for n in ("p%d" % i for i in range(1, 9999)) if n not in taken), value, unit)
            return params.add(doc, params.free_name(doc), value, unit=unit)
        key = self.step("HD Add Parameter", work)
        if key:
            self.find.clear()
            self.fill(key)
            self.table.editItem(self.table.item(self.table.currentRow(), NAME))

    def delete(self):
        from hybriddesign.ops import params, sheet_params
        key = self.current()
        if key:
            of = sheet_params if isinstance(key, tuple) else params
            self.step("HD Delete Parameter", lambda doc: of.remove(doc, key))
            self.fill()


def _key(data):
    return tuple(data) if isinstance(data, list) else data


def run(doc):
    from PySide import QtCore
    held = _open.get(doc.Name)
    if held is None or not held.dialog.isVisible():
        held = _open[doc.Name] = ParametersDialog(doc)
        held.dialog.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        held.dialog.destroyed.connect(lambda *_a, n=doc.Name, me=held: _open.pop(n) if _open.get(n) is me else None)
    held.dialog.show()
    held.dialog.raise_()
    held.dialog.activateWindow()
    return held
