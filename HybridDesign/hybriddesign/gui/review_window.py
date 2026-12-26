# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The windows of the review box: the remark dialog (pictures with a pen, the text) and the list of remarks."""
import os

import FreeCAD as App
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign import review_box

RED = QtGui.QColor(0xE5, 0x39, 0x35)
PEN, ARROW, RECT = "pen", "arrow", "rect"
KIND_TITLES = {"window": "Window", "view": "3D view"}


def draw_marks(painter, marks, scale=1.0):
    pen = QtGui.QPen(RED)
    pen.setWidthF(3.0)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
    for tool, points in marks:
        pts = [QtCore.QPointF(p.x() * scale, p.y() * scale) for p in points]
        if len(pts) < 2:
            continue
        if tool == PEN:
            painter.drawPolyline(QtGui.QPolygonF(pts))
        elif tool == RECT:
            painter.drawRect(QtCore.QRectF(pts[0], pts[-1]).normalized())
        elif tool == ARROW:
            a, b = pts[0], pts[-1]
            painter.drawLine(a, b)
            line = QtCore.QLineF(b, a)
            if line.length() > 1e-6:
                head = 18.0 * max(scale, 0.5)
                for angle in (25.0, -25.0):
                    side = QtCore.QLineF(line)
                    side.setLength(head)
                    side.setAngle(line.angle() + angle)
                    painter.drawLine(side)


def annotated_image(path, marks, always=False):
    if not marks and not always:
        return None
    image = QtGui.QImage(path)
    if image.isNull():
        return None
    image = image.convertToFormat(QtGui.QImage.Format_ARGB32)
    painter = QtGui.QPainter(image)
    try:
        draw_marks(painter, marks)
    finally:
        painter.end()
    return image


def marks_data(marks):
    return [[tool, [[round(p.x(), 1), round(p.y(), 1)] for p in points]] for tool, points in marks]


def marks_from_data(data):
    out = []
    for item in data or []:
        try:
            tool, points = item
            if tool in (PEN, ARROW, RECT):
                out.append((tool, [QtCore.QPointF(float(x), float(y)) for x, y in points]))
        except (TypeError, ValueError):
            continue
    return out


class Annotator(QtWidgets.QWidget):
    def __init__(self, path, parent=None, base=None, marks=None):
        super().__init__(parent)
        self.path = path
        self.base = base if base and os.path.normcase(base) != os.path.normcase(path) else None
        self.pixmap = QtGui.QPixmap(self.base or path)
        self.marks = list(marks or [])
        self.tool = PEN
        self._current = None
        self._initial = self.state()
        self.setMinimumSize(320, 220)
        self.setCursor(QtCore.Qt.CrossCursor)

    def drawn_on(self):
        return self.base or self.path

    def state(self):
        return (os.path.basename(self.drawn_on()), marks_data(self.marks))

    def changed(self):
        return self.state() != self._initial

    def has_drawing(self):
        return bool(self.marks) or self.base is not None

    def _scale(self):
        if self.pixmap.isNull():
            return 1.0, QtCore.QPointF(0, 0)
        sx = self.width() / float(self.pixmap.width())
        sy = self.height() / float(self.pixmap.height())
        s = min(sx, sy, 4.0)
        off = QtCore.QPointF((self.width() - self.pixmap.width() * s) / 2.0,
                             (self.height() - self.pixmap.height() * s) / 2.0)
        return s, off

    def to_image(self, pos):
        s, off = self._scale()
        return QtCore.QPointF((pos.x() - off.x()) / s, (pos.y() - off.y()) / s)

    def paintEvent(self, _event):
        painter = QtGui.QPainter(self)
        try:
            painter.fillRect(self.rect(), self.palette().window())
            if self.pixmap.isNull():
                painter.drawText(self.rect(), QtCore.Qt.AlignCenter, "no picture")
                return
            s, off = self._scale()
            target = QtCore.QRectF(off.x(), off.y(), self.pixmap.width() * s, self.pixmap.height() * s)
            painter.drawPixmap(target, self.pixmap, QtCore.QRectF(self.pixmap.rect()))
            painter.translate(off)
            marks = self.marks + ([self._current] if self._current else [])
            draw_marks(painter, marks, s)
        finally:
            painter.end()

    def mousePressEvent(self, event):
        if event.button() != QtCore.Qt.LeftButton or self.pixmap.isNull():
            return
        p = self.to_image(_pos(event))
        self._current = (self.tool, [p, p] if self.tool != PEN else [p])
        self.update()

    def mouseMoveEvent(self, event):
        if self._current is None:
            return
        p = self.to_image(_pos(event))
        tool, pts = self._current
        if tool == PEN:
            pts.append(p)
        else:
            pts[-1] = p
        self.update()

    def mouseReleaseEvent(self, _event):
        if self._current is not None:
            tool, pts = self._current
            if len(pts) >= 2:
                self.marks.append(self._current)
            self._current = None
            self.update()

    def undo(self):
        if self.marks:
            self.marks.pop()
            self.update()

    def clear(self):
        self.marks = []
        if self.base is not None:
            self.base = None
            self.pixmap = QtGui.QPixmap(self.path)
        self.update()

    def add_mark(self, tool, points):
        self.marks.append((tool, [QtCore.QPointF(*p) for p in points]))
        self.update()


def _pos(event):
    try:
        return event.position()
    except AttributeError:
        return QtCore.QPointF(event.pos())


def _main_window():
    import FreeCADGui as Gui
    return Gui.getMainWindow()


def summary(cap):
    info = cap.info
    lines = []
    sel = info.get("selection") or []
    for e in sel[:4]:
        what = e.get("element") or "whole object"
        owner = e.get("owner") or {}
        where = owner.get("object_label") or e.get("object_label") or e.get("object")
        doc = owner.get("doc_label") or e.get("doc_label") or e.get("doc")
        lines.append("Selected: %s of %s (%s)" % (what, where, doc))
    if len(sel) > 4:
        lines.append("... and %d more selected" % (len(sel) - 4))
    if not sel:
        lines.append("Nothing selected: the active document is copied")
    project = getattr(cap, "project", None)
    if project and project.get("file"):
        lines.append("Project %s: kept in .reviews next to %s" % (project.get("label") or project.get("name"),
                                                                 os.path.basename(project["file"])))
    elif project:
        lines.append("Project %s is not saved yet: kept in the common box, moves to the project when its main "
                     "file is saved" % (project.get("label") or project.get("name")))
    if cap.copies:
        lines.append("Copies: %s" % ", ".join(v.get("path", "")[len("docs/"):] for v in cap.copies.values()))
    for name, why in cap.copy_failed.items():
        lines.append("No copy of %s: %s" % (name, why))
    panel = info.get("panel")
    if panel:
        hd = panel.get("hd") or {}
        lines.append("Open panel: %s" % (hd.get("title") or ", ".join(panel.get("titles") or []) or "a task panel"))
    edit = info.get("edit")
    if edit:
        lines.append("In edit: %s" % edit.get("label"))
    lines.append("Last actions: %d; log lines: %d (%d Err/Wrn)" % (
        info.get("actions_count", 0), (info.get("log") or {}).get("lines", 0), (info.get("log") or {}).get("messages", 0)))
    if cap.errors:
        lines.append("Not captured: %s" % ", ".join(sorted(cap.errors)))
    return lines


class Stored(object):
    def __init__(self, review):
        self.info = review.get("capture") or {}
        self.copies = review.get("documents_copied") or {}
        self.copy_failed = review.get("documents_not_copied") or {}
        self.errors = review.get("capture_errors") or {}


def edit_summary(review):
    lines = summary(Stored(review))
    lines.insert(0, "Captured %s. An edit keeps what was captured then (selection, actions, log, copies) as it "
                    "was." % (review.get("created") or "?"))
    if review.get("revision"):
        lines.append("Edited %d time(s), last %s" % (review["revision"], review.get("edited")))
    return lines


class ReviewDialog(QtWidgets.QDialog):
    def __init__(self, cap=None, parent=None, edit=None):
        super().__init__(parent or _main_window())
        self.cap = cap
        self.edit = edit
        self.finished_with = None
        stored = edit.base if edit is not None else None
        if edit is not None:
            self.setWindowTitle("Review - edit remark %s" % edit.id)
            folder = edit.dir
            files = stored.get("files") or {}
            shots = files.get("screenshots") or {}
        else:
            self.setWindowTitle("Review - remark %s" % cap.id)
            folder = cap.dir
            shots = cap.pictures()
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.Window)
        self.setModal(False)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
        outer = QtWidgets.QHBoxLayout(self)
        left = QtWidgets.QVBoxLayout()
        self.tabs = QtWidgets.QTabWidget()
        self.annotators = {}
        for kind in ("window", "view"):
            name = shots.get(kind)
            if not name:
                continue
            base, marks = None, None
            if stored is not None:
                kept = (stored.get("marks") or {}).get(kind)
                drawn = (files.get("annotated") or {}).get(kind)
                if kept and drawn:
                    base = os.path.join(folder, kept.get("on") or name)
                    marks = marks_from_data(kept.get("marks"))
                elif drawn:
                    base = os.path.join(folder, drawn)
                if base is not None and not os.path.isfile(base):
                    base = None
            a = Annotator(os.path.join(folder, name), base=base, marks=marks)
            self.annotators[kind] = a
            self.tabs.addTab(a, KIND_TITLES[kind])
        left.addWidget(self.tabs, 1)
        tools = QtWidgets.QHBoxLayout()
        self.tool_buttons = {}
        group = QtWidgets.QButtonGroup(self)
        for tool, text in ((PEN, "Pen"), (ARROW, "Arrow"), (RECT, "Rectangle")):
            b = QtWidgets.QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setChecked(tool == PEN)
            b.clicked.connect(lambda _c=False, t=tool: self.set_tool(t))
            group.addButton(b)
            tools.addWidget(b)
            self.tool_buttons[tool] = b
        undo = QtWidgets.QToolButton()
        undo.setText("Undo mark")
        undo.clicked.connect(lambda: self._annotator() and self._annotator().undo())
        clear = QtWidgets.QToolButton()
        clear.setText("Clear")
        clear.clicked.connect(lambda: self._annotator() and self._annotator().clear())
        tools.addWidget(undo)
        tools.addWidget(clear)
        tools.addStretch(1)
        left.addLayout(tools)
        outer.addLayout(left, 3)

        right = QtWidgets.QFormLayout()
        self.title = QtWidgets.QLineEdit()
        self.title.setPlaceholderText("What is wrong, in a few words")
        right.addRow("Title", self.title)
        self.category = QtWidgets.QComboBox()
        for key, label in review_box.CATEGORIES:
            self.category.addItem(label, key)
        right.addRow("Category", self.category)
        self.severity = QtWidgets.QComboBox()
        for key, label in review_box.SEVERITIES:
            self.severity.addItem(label, key)
        self.severity.setCurrentIndex(1)
        right.addRow("Severity", self.severity)
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setPlaceholderText("What you did, what you expected, what happened")
        right.addRow("Remark", self.text)
        self.pin = QtWidgets.QCheckBox("Pin to the selected place in the view")
        if edit is not None:
            has_place = edit.can_pin()
            self.pin.setChecked(bool(stored.get("anchor")))
        else:
            has_place = any(e.get("point") for e in cap.info.get("selection") or [])
            self.pin.setChecked(has_place)
        self.pin.setEnabled(has_place)
        right.addRow(self.pin)
        self.all_docs = QtWidgets.QCheckBox("Also copy every open document")
        right.addRow(self.all_docs)
        self.withdrawn = QtWidgets.QCheckBox("Withdrawn: not a problem after all")
        self.withdrawn.setToolTip("The remark stays in the box with its history, dimmed in the list and without a pin; "
                                  "say in the text what it turned out to be")
        right.addRow(self.withdrawn)
        if edit is not None:
            self.all_docs.setVisible(False)
            self.withdrawn.setChecked(stored.get("status") == review_box.WITHDRAWN)
            self.title.setText(stored.get("title") or "")
            self.text.setPlainText(stored.get("text") or "")
            for combo, key in ((self.category, stored.get("category")), (self.severity, stored.get("severity"))):
                i = combo.findData(key)
                if i < 0 and key:
                    combo.addItem(str(key), key)
                    i = combo.count() - 1
                if i >= 0:
                    combo.setCurrentIndex(i)
            facts = edit_summary(stored)
        else:
            self.withdrawn.setVisible(False)
            facts = summary(cap)
        self.facts = QtWidgets.QLabel("\n".join(facts))
        self.facts.setWordWrap(True)
        right.addRow(self.facts)
        self.state = QtWidgets.QLabel("")
        self.state.setWordWrap(True)
        right.addRow(self.state)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        self.buttons = buttons
        right.addRow(buttons)
        holder = QtWidgets.QWidget()
        holder.setLayout(right)
        holder.setMinimumWidth(320)
        outer.addWidget(holder, 2)
        self.resize(1100, 680)
        self.text.setFocus()

    def _annotator(self):
        return self.tabs.currentWidget()

    def set_tool(self, tool):
        for a in self.annotators.values():
            a.tool = tool
        for t, b in self.tool_buttons.items():
            b.setChecked(t == tool)

    def values(self):
        return {"text": self.text.toPlainText(), "title": self.title.text().strip(),
                "category": self.category.currentData(), "severity": self.severity.currentData()}

    def drawings(self):
        out = {}
        for kind, a in self.annotators.items():
            if not a.changed():
                continue
            if not a.has_drawing():
                out[kind] = (None, None)
                continue
            image = annotated_image(a.drawn_on(), a.marks, always=True)
            if image is None:
                raise RuntimeError("the picture %s could not be read" % os.path.basename(a.drawn_on()))
            out[kind] = (image, {"on": os.path.basename(a.drawn_on()), "marks": marks_data(a.marks)})
        return out

    def save_edit(self):
        from hybriddesign.gui import review
        self.buttons.setEnabled(False)
        status = None
        was_withdrawn = self.edit.base.get("status") == review_box.WITHDRAWN
        if self.withdrawn.isChecked() != was_withdrawn:
            status = review_box.WITHDRAWN if self.withdrawn.isChecked() else "restore"
        try:
            review.save_edit(self.edit, pin=self.pin.isChecked(), drawings=self.drawings(), status=status,
                             **self.values())
        except Exception as exc:
            self.edit.save_error = "%s: %s" % (type(exc).__name__, exc)
            self.buttons.setEnabled(True)
            self.state.setText("Not saved: %s" % exc)
            review.say("edit of remark %s not saved: %s" % (self.edit.id, exc))
            return
        refresh_list(select=self.edit.dir)
        self.done(QtWidgets.QDialog.Accepted)

    def save(self):
        if self.edit is not None:
            return self.save_edit()
        from hybriddesign.gui import review
        self.state.setText("Saving: copies of the documents, the element check...")
        self.buttons.setEnabled(False)
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ExcludeUserInputEvents)
        annotated = {kind: annotated_image(a.path, a.marks) for kind, a in self.annotators.items()}
        marks = {kind: {"on": os.path.basename(a.path), "marks": marks_data(a.marks)}
                 for kind, a in self.annotators.items() if a.marks}

        try:
            review.save(self.cap, annotated=annotated, all_open=self.all_docs.isChecked(),
                        pin=self.pin.isChecked(), marks=marks, **self.values())
        except Exception as exc:
            self.cap.save_error = "%s: %s" % (type(exc).__name__, exc)
            self.buttons.setEnabled(True)
            self.state.setText("Not saved: %s" % exc)
            review.say("remark %s not saved: %s" % (self.cap.id, exc))
            return
        self.done(QtWidgets.QDialog.Accepted)

    @property
    def saved(self):
        if self.edit is not None:
            return self.edit.result[0] if self.edit.result else None
        return self.cap.review

    def reject(self):
        if self.edit is None and self.cap.review is None:
            self.cap.discard()
        super().reject()

    def done(self, result):
        super().done(result)
        if callable(self.finished_with):
            self.finished_with()


_list = [None]


def show_list(select=None):
    w = _list[0]
    try:
        alive = w is not None and w.isVisible() is not None
    except RuntimeError:
        alive = False
    if not alive:
        w = ReviewList()
        _list[0] = w
    try:
        from hybriddesign.gui import review
        review.sweep("the list opened", elements=True)
    except Exception as exc:
        App.Console.PrintLog("[HD] review: remarks not looked at: %s\n" % exc)
    w.reload(select=select)
    w.show()
    w.raise_()
    w.activateWindow()
    return w


def dim_item(item, columns, italic=False):
    colour = QtWidgets.QApplication.palette().color(QtGui.QPalette.Disabled, QtGui.QPalette.Text)
    brush = QtGui.QBrush(colour)
    for i in range(columns):
        item.setForeground(i, brush)
        if italic:
            font = item.font(i)
            font.setItalic(True)
            item.setFont(i, font)
    item.setData(0, QtCore.Qt.UserRole + 1, "dimmed")


AGENT_TASK = "agent_task"


def kind_label(r):
    return "agent task" if r.get("kind") == AGENT_TASK else "remark"


def select_anchor(doc, anchor):
    import FreeCADGui as Gui
    from hybriddesign.ops import review_element
    Gui.Selection.clearSelection()
    what = anchor.get("element") or anchor["object"]
    top, sub = doc.getObject(anchor["object"]), anchor.get("sub", "") or ""
    if top is None:
        return "%s is not in %s any more" % (anchor["object"], doc.Label)

    def there(path):
        try:
            return top.getSubObject(path) is not None if review_element.element_of(path) else \
                (not path or top.getSubObject(path, retType=1) is not None)
        except Exception:
            return False
    if there(review_element.short_subname(sub)):
        Gui.Selection.addSelection(doc.Name, top.Name, sub)
        return "Selected %s" % what
    path = review_element.object_path(sub)
    while path and not there(path):
        path = path[:-1].rpartition(".")[0]
        path += "." if path else ""
    Gui.Selection.addSelection(doc.Name, top.Name, path)
    shown = top.getSubObject(path, retType=1) if path else top
    return "%s is not there any more: selected %s" % (what, shown.Label)


def refresh_list(select=None):
    w = _list[0]
    try:
        if w is None or not w.isVisible():
            return None
    except RuntimeError:
        return None
    w.reload(select=select)
    return w


class ReviewList(QtWidgets.QDialog):
    COLUMNS = ("Id", "Status", "Category", "Severity", "Title", "Document", "Element", "Project", "Kind")

    def __init__(self, parent=None):
        super().__init__(parent or _main_window())
        self.setWindowTitle("Reviews")
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.Window)
        self.setModal(False)
        outer = QtWidgets.QVBoxLayout(self)
        filters = QtWidgets.QHBoxLayout()
        self.status_filter = QtWidgets.QComboBox()

        self.status_filter.addItem("All (closed ones dimmed)", "")
        self.status_filter.addItem("Open (new, accepted)", "open")
        for s in review_box.STATUSES:
            self.status_filter.addItem(review_box.status_label(s), s)
        self.category_filter = QtWidgets.QComboBox()
        self.category_filter.addItem("Every category", "")
        for key, label in review_box.CATEGORIES:
            self.category_filter.addItem(label, key)
        self.session_only = QtWidgets.QCheckBox("This session only")
        self.project_only = QtWidgets.QCheckBox("This project only")
        self.project_only.setToolTip("The remarks of the active document's project (its box and every remark about "
                                     "a file of it); off: every box this computer knows")
        self.project_only.setChecked(True)
        for w in (self.status_filter, self.category_filter):
            w.currentIndexChanged.connect(lambda _i: self.reload())
        self.session_only.toggled.connect(lambda _c: self.reload())
        self.project_only.toggled.connect(lambda _c: self.reload())
        filters.addWidget(QtWidgets.QLabel("Status"))
        filters.addWidget(self.status_filter)
        filters.addWidget(self.category_filter)
        filters.addWidget(self.session_only)
        filters.addWidget(self.project_only)
        filters.addStretch(1)
        self.box_label = QtWidgets.QLabel("")
        filters.addWidget(self.box_label)
        outer.addLayout(filters)
        split = QtWidgets.QSplitter()
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(list(self.COLUMNS))
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.tree.setRootIsDecorated(False)
        self.tree.currentItemChanged.connect(lambda *_a: self.show_current())
        self.tree.itemDoubleClicked.connect(lambda item, _col: self.edit_item(item))
        split.addWidget(self.tree)
        detail = QtWidgets.QWidget()
        dl = QtWidgets.QVBoxLayout(detail)
        self.picture = QtWidgets.QLabel()
        self.picture.setAlignment(QtCore.Qt.AlignCenter)
        self.picture.setMinimumHeight(240)
        dl.addWidget(self.picture, 1)
        self.details = QtWidgets.QPlainTextEdit()
        self.details.setReadOnly(True)
        dl.addWidget(self.details, 1)
        split.addWidget(detail)
        split.setSizes([520, 520])
        outer.addWidget(split, 1)
        actions = QtWidgets.QHBoxLayout()
        self.edit_button = QtWidgets.QPushButton("Edit...")
        self.edit_button.setToolTip("Change the title, text, category, severity, pin or drawing (also a double click "
                                    "on the row); what was captured stays as it was")
        self.edit_button.clicked.connect(self.edit_current)
        self.withdraw_button = QtWidgets.QPushButton("Withdraw")
        self.withdraw_button.setToolTip("Not a problem after all: the remark stays in the box, dimmed, without a pin")
        self.withdraw_button.clicked.connect(self.withdraw_selected)
        self.new_status = QtWidgets.QComboBox()
        for s in review_box.STATUSES:
            self.new_status.addItem(review_box.status_label(s), s)
        set_status = QtWidgets.QPushButton("Set status")
        set_status.clicked.connect(self.set_status)
        folder = QtWidgets.QPushButton("Open folder")
        folder.clicked.connect(self.open_folder)
        select = QtWidgets.QPushButton("Select element")
        select.clicked.connect(self.select_element)
        delete = QtWidgets.QPushButton("Delete")
        delete.clicked.connect(self.delete)
        self.move_button = QtWidgets.QPushButton("Move to project")
        self.move_button.setToolTip("Move the selected remarks into the box of the current project (.reviews next to "
                                    "its main file) - e.g. remarks of the common box written before projects")
        self.move_button.clicked.connect(self.move_to_project)
        export_sel = QtWidgets.QPushButton("Export selected...")
        export_sel.clicked.connect(self.export_selected)
        export_session = QtWidgets.QPushButton("Export session...")
        export_session.clicked.connect(self.export_session)
        import_zip = QtWidgets.QPushButton("Import ZIP...")
        import_zip.clicked.connect(self.import_zip)
        for w in (self.edit_button, self.withdraw_button, self.new_status, set_status, folder, select, delete,
                  self.move_button):
            actions.addWidget(w)
        actions.addStretch(1)
        for w in (export_sel, export_session, import_zip):
            actions.addWidget(w)
        outer.addLayout(actions)
        self.state = QtWidgets.QLabel("")
        self.state.setWordWrap(True)
        outer.addWidget(self.state)
        self.resize(1100, 640)
        self.items = []

    def box(self):
        from hybriddesign.gui import review
        return review.project_box_of(review.current_project())

    def boxes(self):
        from hybriddesign.gui import review
        return review.all_boxes()

    def reload(self, select=None):
        from hybriddesign.gui import review
        status = self.status_filter.currentData()
        category = self.category_filter.currentData()
        project = review.current_project() if self.project_only.isChecked() else None
        if project is not None:
            self.box_label.setText("Project %s: %s" % (project.get("label") or project.get("name"), self.box()))
        else:
            self.box_label.setText("Every project")
        self.tree.clear()
        self.items = []
        chosen = None
        want = os.path.normcase(os.path.abspath(select)) if select else None
        for d, r in review_box.load_boxes(self.boxes()):
            is_selected = want is not None and os.path.normcase(os.path.abspath(d)) == want
            if project is not None and not is_selected and not review_box.belongs(r, project):
                continue
            if status == "open" and r.get("status") not in review_box.OPEN_STATUSES:
                continue
            if status and status != "open" and r.get("status") != status:
                continue
            if category and r.get("category") != category:
                continue
            if self.session_only.isChecked() and r.get("session") != review_box.SESSION_ID:
                continue
            anchor = r.get("anchor") or {}
            now = r.get("element_now") or {}
            check = ("element not found" if now.get("check") == "missing" else
                     "element renamed" if now.get("check") == "renamed" else r.get("element_check") or "")
            proj = r.get("project") or {}
            item = QtWidgets.QTreeWidgetItem([r.get("id", ""), review_box.status_label(r.get("status", "")),
                                              r.get("category", ""), r.get("severity", ""), r.get("title", ""),
                                              anchor.get("doc_label") or "", check,
                                              proj.get("label") or proj.get("doc") or "", kind_label(r)])
            item.setData(0, QtCore.Qt.UserRole, d)
            if r.get("status") not in review_box.OPEN_STATUSES:
                dim_item(item, len(self.COLUMNS), italic=r.get("status") in review_box.SET_ASIDE)
            self.tree.addTopLevelItem(item)
            self.items.append((d, r))
            if select and os.path.normcase(os.path.abspath(select)) == os.path.normcase(os.path.abspath(d)):
                chosen = item
        for i in range(len(self.COLUMNS)):
            self.tree.resizeColumnToContents(i)
        if chosen is not None:
            self.tree.setCurrentItem(chosen)
        elif self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(0))
        else:
            self.show_current()

    def selected_dirs(self):
        out = [i.data(0, QtCore.Qt.UserRole) for i in self.tree.selectedItems()]
        if not out and self.tree.currentItem() is not None:
            out = [self.tree.currentItem().data(0, QtCore.Qt.UserRole)]
        return out

    def current(self):
        item = self.tree.currentItem()
        if item is None:
            return None, None
        d = item.data(0, QtCore.Qt.UserRole)
        try:
            return d, review_box.read_json(os.path.join(d, review_box.REVIEW_FILE))
        except (OSError, ValueError):
            return d, None

    def show_current(self):
        d, r = self.current()
        if r is None:
            self.picture.clear()
            self.details.setPlainText("")
            return
        files = r.get("files") or {}
        name = (files.get("annotated") or {}).get("window") or (files.get("annotated") or {}).get("view") \
            or (files.get("screenshots") or {}).get("window") or (files.get("screenshots") or {}).get("view")
        pix = QtGui.QPixmap(os.path.join(d, name)) if name else QtGui.QPixmap()
        if not pix.isNull():
            pix = pix.scaled(self.picture.width() or 480, max(self.picture.height(), 240), QtCore.Qt.KeepAspectRatio,
                             QtCore.Qt.SmoothTransformation)
        self.picture.setPixmap(pix)
        self.withdraw_button.setText("Restore" if r.get("status") == review_box.WITHDRAWN else "Withdraw")
        lines = ["%s  [%s / %s / %s]" % (r.get("id"), review_box.status_label(r.get("status")), r.get("category"),
                                         r.get("severity")),
                 r.get("title", ""), "", r.get("text", ""), ""]
        if r.get("revision"):
            lines.insert(1, "edited %d time(s), last %s" % (r["revision"], r.get("edited")))
        proj = r.get("project") or {}
        lines.append("Project: %s; box %s" % (proj.get("file") or proj.get("label") or "(none: written before "
                                              "projects)", os.path.dirname(d)))
        if r.get("part_now"):
            lines.append("NOW (%s): %s" % (r["part_now"].get("at"), review_box.copies_note(r["part_now"])))
        now = r.get("element_now")
        if now:
            for x in now.get("elements") or []:
                lines.append("NOW (%s): %s %s%s" % (now.get("at"), x.get("element"),
                                                    "not found" if x.get("element_check") == "missing"
                                                    else "is named %s" % x.get("name_now"),
                                                    " - the part is there; decide whether the remark still holds"))
        for e in (r.get("capture") or {}).get("selection") or []:
            owner = e.get("owner") or {}
            lines.append("Selected %s of %s in %s; element check: %s%s" % (
                e.get("element") or "object", owner.get("object_label") or e.get("object"),
                owner.get("file") or owner.get("doc_label") or "", e.get("element_check", "-"),
                (" (in the copy: %s)" % e.get("name_in_copy")) if e.get("element_check") == "renamed" else ""))
        copies = r.get("documents_copied") or {}
        if copies:
            lines.append("Copies: " + ", ".join(v.get("path", "") for v in copies.values()))
        for h in r.get("history") or []:
            what = ("edited %s" % ", ".join(h["edit"])) if h.get("edit") else review_box.status_label(h.get("status"))
            if h.get("moved"):
                what = "moved to %s" % h["moved"].get("to")
            lines.append("%s  %s  by %s%s%s%s" % (
                h.get("at"), what, h.get("by"), " (came with an import)" if h.get("via") == "import" else "",
                (": " + h["note"]) if h.get("note") else "",
                (" - the sender's status: %s" % review_box.status_label(h["sender_status"]))
                if h.get("sender_status") else ""))
        self.details.setPlainText("\n".join(lines))

    def edit_item(self, item):
        if item is None:
            return None
        from hybriddesign.gui import review
        d = item.data(0, QtCore.Qt.UserRole)
        try:
            r = review_box.read_json(os.path.join(d, review_box.REVIEW_FILE))
            if r.get("kind") == AGENT_TASK:
                from hybriddesign.gui import review_task
                return review_task.load_task(d)
            return review.run_edit(d)
        except (OSError, ValueError) as exc:
            self.state.setText("Cannot edit %s: %s" % (os.path.basename(d), exc))
            return None

    def edit_current(self):
        item = self.tree.currentItem()
        if item is None:
            self.state.setText("Select a remark first")
            return None
        return self.edit_item(item)

    def withdraw_selected(self):
        dirs = self.selected_dirs()
        if not dirs:
            self.state.setText("Select remarks first")
            return
        reviews = []
        for d in dirs:
            try:
                reviews.append((d, review_box.read_json(os.path.join(d, review_box.REVIEW_FILE))))
            except (OSError, ValueError):
                continue
        if reviews and all(r.get("status") == review_box.WITHDRAWN for _d, r in reviews):
            for d, _r in reviews:
                review_box.restore(d, by="user")
            text = "%d restored" % len(reviews)
        else:
            n = 0
            for d, r in reviews:
                if r.get("status") != review_box.WITHDRAWN:
                    review_box.withdraw(d, by="user")
                    n += 1
            text = "%d withdrawn: kept in the box, dimmed, no pin; Export marks them withdrawn" % n
        current = self.tree.currentItem()
        self._changed(text, select=current.data(0, QtCore.Qt.UserRole) if current is not None else None)
    def set_status(self):
        status = self.new_status.currentData()
        for d in self.selected_dirs():
            review_box.set_status(d, status, by="user")
        self._changed("status %s set" % status)

    def _changed(self, text, select=None):
        from hybriddesign.gui import review
        review.MARKERS.refresh()
        self.reload(select=select)
        self.state.setText(text)

    def open_folder(self):
        d, _r = self.current()
        if d:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(d))

    def select_element(self):
        _d, r = self.current()
        anchor = (r or {}).get("anchor")
        if not anchor:
            self.state.setText("This remark is not pinned to a place")
            return
        from hybriddesign.gui import review

        doc = review.document_of(anchor, r)
        if doc is None:
            self.state.setText("Open %s first" % (anchor.get("file") or anchor.get("doc_label") or anchor.get("doc")))
            return
        self.state.setText(select_anchor(doc, anchor))

    def delete(self):
        dirs = self.selected_dirs()
        if not dirs:
            return
        answer = QtWidgets.QMessageBox.question(self, "Reviews", "Delete %d remark(s) and their files?" % len(dirs))
        if answer != QtWidgets.QMessageBox.Yes:
            return
        boxes = {review_box.norm_path(b) for b in self.boxes()}
        for d in dirs:
            parent = os.path.dirname(os.path.abspath(d))
            if review_box.norm_path(parent) not in boxes:
                continue
            review_box.delete_review(d, parent)
        self._changed("%d deleted" % len(dirs))

    def _ask_zip(self):
        start = os.path.join(os.path.expanduser("~"), review_box.export_name())
        path, _f = QtWidgets.QFileDialog.getSaveFileName(self, "Export remarks", start, "ZIP (*.zip)")
        return path

    def export_selected(self):
        dirs = self.selected_dirs()
        if not dirs:
            self.state.setText("Select remarks first")
            return
        path = self._ask_zip()
        if path:
            manifest = export(dirs, path)
            self.state.setText(export_line(path, manifest))

    def move_to_project(self):
        from hybriddesign.gui import review
        dirs = self.selected_dirs()
        if not dirs:
            self.state.setText("Select remarks first")
            return
        try:
            moved = review.move_to_project(dirs)
        except (OSError, ValueError) as exc:
            self.state.setText("Not moved: %s" % exc)
            return
        self._changed("%d remark(s) moved to %s" % (len(moved), self.box()),
                      select=moved[0] if moved else None)

    def export_session(self):
        path = self._ask_zip()
        if path:
            manifest = export_session(path, self.boxes())
            self.state.setText(export_line(path, manifest))

    def import_zip(self):
        path, _f = QtWidgets.QFileDialog.getOpenFileName(self, "Import remarks", os.path.expanduser("~"),
                                                         "ZIP (*.zip)")
        if not path:
            return
        report = {}
        try:
            review_box.import_zip(path, self.box(), report=report)
        except review_box.ImportRefused as exc:
            self.state.setText("Not imported: %s" % exc)
            return
        self._changed(import_line(path, report))


def _scrubber():
    extra = App.ParamGet("User parameter:BaseApp/Preferences/Mod/HybridDesign").GetString("ReviewExportScrub", "")
    return review_box.Scrubber(review_box.personal_strings(extra=[s for s in extra.split(";") if s.strip()]))


def _versions():
    from hybriddesign.gui import review
    try:
        return review._versions()
    except Exception:
        return {}


def export(dirs, path, include_docs=True):
    manifest = review_box.export_zip(path, dirs, scrubber=_scrubber(), versions=_versions(),
                                     include_docs=include_docs)
    App.Console.PrintLog("[HD] review: %d remark(s) exported to %s, leak check %s\n"
                         % (len(dirs), path, manifest.get("leak_check")))
    return manifest


def export_session(path, boxes):
    from hybriddesign.gui import review, review_journal
    boxes = [boxes] if isinstance(boxes, str) else list(boxes)
    dirs = [d for d, r in review_box.load_boxes(boxes) if r.get("session") == review_box.SESSION_ID]
    session = {"id": review_box.SESSION_ID, "started": review_box.SESSION_STARTED, "exported": review_box.now_iso(),
               "journal": review_journal.journal().dump(), "log_path": review.log_path()}
    manifest = review_box.export_zip(path, dirs, session=session, scrubber=_scrubber(), versions=_versions())
    App.Console.PrintLog("[HD] review: session %s exported to %s (%d remarks), leak check %s\n"
                         % (review_box.SESSION_ID, path, len(dirs), manifest.get("leak_check")))
    return manifest


def import_line(path, report):
    parts = ["%d new" % len(report.get("new") or [])]
    if report.get("updated"):
        parts.append("%d updated (an edit arrived; the status here kept)" % len(report["updated"]))
    if report.get("unchanged"):
        parts.append("%d unchanged" % len(report["unchanged"]))
    return "From %s: %s" % (os.path.basename(path), ", ".join(parts))


def export_line(path, manifest):
    leak = manifest.get("leak_check") or {}
    withdrawn = manifest.get("withdrawn") or []
    obsolete = manifest.get("obsolete") or []
    return "Exported %d remark(s) to %s%s%s%s" % (
        len(manifest.get("reviews") or []), path,
        "" if not withdrawn else " (%d withdrawn, marked so in the manifest)" % len(withdrawn),
        "" if not obsolete else " (%d obsolete: the part was deleted, marked so in the manifest)" % len(obsolete),
        "" if not leak else "; personal strings left: %s" % leak)
