# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The base of the task panels: a form, picker fields fed by the 3D selection, commit and abort."""
from hybriddesign.gui import qtclass
import os
import weakref

import FreeCAD as App
from hybriddesign import main_thread
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign import HDError
from hybriddesign.gui import adaptive, decimals, formula_box, origin_show, pick_gate, selection
from hybriddesign.ops import driven, external, progress


ICON_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "Resources", "icons")
ROW_ICON = 16


SEGMENT_ICON = 16


ICON_PROPERTY = "hdIcon"
ITEM_ICONS_PROPERTY = "hdItemIcons"


def icon(name, dark=None):
    if not name:
        return QtGui.QIcon()
    path = os.path.join(ICON_DIR, name + ".svg")
    if os.path.isfile(path):
        from hybriddesign.gui import theme
        return theme.qicon(path, dark)
    if name.startswith("HD_"):
        return QtGui.QIcon()
    try:
        return Gui.getIcon(name)
    except Exception:
        return QtGui.QIcon()


def set_icon(widget, name, dark=None):
    art = icon(name, dark)
    if not art.isNull():
        widget.setIcon(art)
        widget.setProperty(ICON_PROPERTY, name)
    return art


def set_item_icon(box, index, name, dark=None):
    art = icon(name, dark)
    if art.isNull():
        return art
    names = [str(n or "") for n in (box.property(ITEM_ICONS_PROPERTY) or [])]
    names.extend([""] * (index + 1 - len(names)))
    names[index] = name
    box.setProperty(ITEM_ICONS_PROPERTY, names)
    box.setItemIcon(index, art)
    return art


def retheme(dark=None):
    roots = []
    try:
        dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "Tasks")
    except Exception:
        dock = None
    if dock is not None:
        roots.append(dock)
    panel = BasePanel._active
    try:
        if panel is not None and (dock is None or not dock.isAncestorOf(panel.form)):
            roots.append(panel.form)
    except RuntimeError:
        pass
    changed = 0
    for root in roots:
        try:
            widgets = root.findChildren(QtWidgets.QWidget)
        except RuntimeError:
            continue
        for widget in widgets:
            try:
                name = widget.property(ICON_PROPERTY)
                if name and hasattr(widget, "setIcon"):
                    widget.setIcon(icon(str(name), dark))
                    changed += 1
                names = widget.property(ITEM_ICONS_PROPERTY)
                if names and isinstance(widget, QtWidgets.QComboBox):
                    for index, item in enumerate(names):
                        if item and index < widget.count():
                            widget.setItemIcon(index, icon(str(item), dark))
                            changed += 1
                if isinstance(widget, SegmentedChoice):
                    widget.restyle(dark)
            except RuntimeError:
                continue
    if panel is not None and panel.retheme(dark):
        changed += 1
    if panel is not None:
        try:
            panel.paint_status(dark)
        except RuntimeError:
            pass
    return changed


def quantity_box(unit="mm", value=0.0, minimum=-1e9, maximum=1e9):
    try:
        w = Gui.UiLoader().createWidget("Gui::QuantitySpinBox")
        w.setProperty("unit", unit)
        w.setProperty("minimum", minimum)
        w.setProperty("maximum", maximum)
        w.setProperty("rawValue", float(value))
        w.hd_value = lambda: formula_box.value(w)
        w.hd_set = lambda v: formula_box.put(w, v)
        decimals.fix(w)
        formula_box.fix(w)
        return w
    except Exception:
        w = QtWidgets.QDoubleSpinBox()
        w.setDecimals(3)
        w.setRange(minimum, maximum)
        w.setValue(float(value))
        w.setSuffix(" " + unit)
        w.hd_value = lambda: float(w.value())
        w.hd_set = lambda v: w.setValue(float(v))
        decimals.fix(w)
        return w


def count_box(value=1, minimum=1, maximum=1000):
    w = quantity_box("", value, minimum, maximum)
    if isinstance(w, QtWidgets.QDoubleSpinBox):
        w.setDecimals(0)
        return w
    w.setProperty("decimals", 0)
    w.hd_set(value)
    w.value = lambda: driven.whole(w.hd_value())
    w.setValue = w.hd_set
    return w


class SegmentedChoice(QtWidgets.QWidget):
    changed = QtCore.Signal(object)

    def __init__(self, options, current=0, parent=None):
        super().__init__(parent)
        from hybriddesign.gui import theme
        self._restyling = False
        self.values = [o[0] for o in options]
        self.buttons = []
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)

        row.setSpacing(0)
        group = QtWidgets.QButtonGroup(self)
        group.setExclusive(True)
        for index, option in enumerate(options):
            value, tip = option[0], option[1] if len(option) > 1 else str(option[0])
            name = option[2] if len(option) > 2 else ""
            button = QtWidgets.QToolButton()
            button.setProperty(theme.SEGMENT_PROPERTY, True)
            button.setCheckable(True)
            button.setAutoRaise(True)
            button.setToolTip(tip)
            button.setIconSize(QtCore.QSize(SEGMENT_ICON, SEGMENT_ICON))
            art = set_icon(button, name)

            button.setText(option[3] if len(option) > 3 else str(value))
            button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon
                                      if not art.isNull()
                                      else QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.clicked.connect(lambda checked=False, i=index: self._pick(i))
            group.addButton(button, index)
            self.buttons.append(button)
            row.addWidget(button)
        row.addStretch(1)
        if self.buttons:
            self.buttons[max(0, min(current, len(self.buttons) - 1))].setChecked(True)
        self.place_segments()
        self.restyle()

    def place_segments(self):
        from hybriddesign.gui import theme
        shown = [b for b in self.buttons if not b.isHidden()]
        places = []
        for button in self.buttons:
            if button.isHidden():
                places.append("")
                continue
            index = shown.index(button)
            if len(shown) == 1:
                place = "only"
            elif index == 0:
                place = "first"
            elif index == len(shown) - 1:
                place = "last"
            else:
                place = "middle"
            places.append(place)
            if button.property(theme.SEGMENT_POSITION) != place:
                button.setProperty(theme.SEGMENT_POSITION, place)
                button.style().unpolish(button)
                button.style().polish(button)
        return places

    def restyle(self, dark=None):
        if getattr(self, "_restyling", True):
            return self.styleSheet()
        from hybriddesign.gui import theme
        self._restyling = True
        try:
            app = QtWidgets.QApplication.instance()
            wanted = ""
            if not theme.sheet_styles_segments(app.styleSheet() if app is not None else ""):
                if dark is None:
                    dark = theme.is_dark()
                self.ensurePolished()
                palette = self.palette()

                plane = QtGui.QColor(theme.painted_colour(self))
                text = palette.color(QtGui.QPalette.ColorRole.WindowText).name()
                highlight = palette.color(QtGui.QPalette.ColorRole.Highlight).name()
                if (plane.lightness() < 128) != bool(dark) and not theme.missing_sheet():
                    plane, highlight = QtGui.QColor(theme.DISABLED_PLANE if dark else "#FFFFFF"), None
                    if theme.contrast(text, plane.name()) < theme.LABEL_FLOOR:
                        text = theme.DARK_INK if dark else "#000000"
                fill, edge = theme.segment_colours(plane.name(), text, highlight,
                                                   theme.DARK_INK if dark else theme.INK)
                wanted = theme.segment_fallback_sheet(fill, edge,
                                                      theme.segment_labels(plane.name(), fill, text))
            if wanted != self.styleSheet():
                self.setStyleSheet(wanted)
            return wanted
        finally:
            self._restyling = False

    def showEvent(self, event):
        self.place_segments()
        self.restyle()
        super().showEvent(event)

    def event(self, event):
        if event.type() == QtCore.QEvent.Type.LayoutRequest:
            self.place_segments()
        return super().event(event)

    def changeEvent(self, event):
        if event.type() in (QtCore.QEvent.Type.StyleChange, QtCore.QEvent.Type.PaletteChange):
            self.restyle()
        super().changeEvent(event)

    def _pick(self, index):
        self.changed.emit(self.values[index])

    def value(self):
        for index, button in enumerate(self.buttons):
            if button.isChecked():
                return self.values[index]
        return self.values[0] if self.values else None

    def set_value(self, value):
        for index, own in enumerate(self.values):
            if own == value:
                self.buttons[index].setChecked(True)
                return True
        return False

    def currentIndex(self):
        for index, button in enumerate(self.buttons):
            if button.isChecked():
                return index
        return -1

    def setCurrentIndex(self, index):
        if 0 <= index < len(self.buttons):
            self.buttons[index].setChecked(True)
            self._pick(index)
            return True
        return False

    def currentText(self):
        index = self.currentIndex()
        return str(self.values[index]) if index >= 0 else ""

    def count(self):
        return len(self.buttons)

    def setEnabledValue(self, value, enabled):
        for index, own in enumerate(self.values):
            if own == value:
                self.buttons[index].setEnabled(bool(enabled))
                return True
        return False


def icon_combo(options, current=0):
    box = QtWidgets.QComboBox()
    box.setIconSize(QtCore.QSize(ROW_ICON, ROW_ICON))
    for option in options:
        label = option[0] if isinstance(option, (tuple, list)) else option
        name = option[1] if isinstance(option, (tuple, list)) and len(option) > 1 else ""
        box.addItem(label)
        set_item_icon(box, box.count() - 1, name)
    box.setCurrentIndex(current)
    return box


class Section(QtWidgets.QWidget):
    def __init__(self, title, expanded=False, parent=None):
        super().__init__(parent)
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        self.header = QtWidgets.QToolButton()
        self.header.setText(title)
        self.header.setCheckable(True)
        self.header.setChecked(bool(expanded))
        self.header.setAutoRaise(True)
        self.header.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setArrowType(QtCore.Qt.ArrowType.DownArrow if expanded else QtCore.Qt.ArrowType.RightArrow)
        self.header.clicked.connect(self._toggle)
        self.body = QtWidgets.QWidget()
        self.form = QtWidgets.QFormLayout(self.body)
        self.form.setContentsMargins(12, 2, 0, 2)
        self.form.setVerticalSpacing(4)
        self.form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.body.setVisible(bool(expanded))
        column.addWidget(self.header)
        column.addWidget(self.body)

    def _toggle(self):
        expanded = self.header.isChecked()
        self.header.setArrowType(QtCore.Qt.ArrowType.DownArrow if expanded else QtCore.Qt.ArrowType.RightArrow)
        self.body.setVisible(expanded)

    def add_row(self, label, widget):
        self.form.addRow(label, widget)
        return widget

    def expanded(self):
        return self.header.isChecked()


class ElidedLabel(QtWidgets.QLabel):
    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full = ""
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QtWidgets.QSizePolicy.Policy.Ignored)
        self.setSizePolicy(policy)
        self.setText(text)

    def setText(self, text):
        self._full = "" if text is None else str(text)
        self._elide()

    def text(self):
        return self._full

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def minimumSizeHint(self):
        return QtCore.QSize(0, super().minimumSizeHint().height())

    def _elide(self):
        shown = self._full
        width = self.contentsRect().width()
        if width > 0:
            shown = self.fontMetrics().elidedText(self._full, QtCore.Qt.TextElideMode.ElideRight, width)
        if QtWidgets.QLabel.text(self) != shown:
            QtWidgets.QLabel.setText(self, shown)
        self.setToolTip(self._full if shown != self._full else "")


class PickerField(QtWidgets.QWidget):
    EMPTY_TEXT = "nothing selected"
    COUNT_TEXT = "%d selected: %s"

    origin = None

    flat = False

    straight = False

    sketch_points = False

    containers = None

    datums = None

    def __init__(self, panel, title, multiple=False, kinds=("Face", "Edge", "Vertex", ""), owner_types=(),
                 required=True):
        super().__init__()
        self.panel = panel
        self.multiple = multiple
        self.kinds = kinds
        self.required = bool(required)

        self.owner_types = tuple(owner_types)
        self.items = []
        self._sigs = {}
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.button = QtWidgets.QPushButton(title)
        self.button.setCheckable(True)
        self.button.clicked.connect(self.activate)

        self.label = ElidedLabel(self.EMPTY_TEXT)

        self.clear_button = QtWidgets.QToolButton()
        self.clear_button.setText("×")
        self.clear_button.setAutoRaise(True)
        self.clear_button.setToolTip("Clear this selection")
        self.clear_button.clicked.connect(self.clear)

        policy = self.clear_button.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.clear_button.setSizePolicy(policy)
        self.clear_button.hide()
        lay.addWidget(self.button)
        lay.addWidget(self.label, 1)
        lay.addWidget(self.clear_button)

    def activate(self):
        self.panel.set_active_field(self)
        if self.origin and self.items:
            self.panel._follow_field(again=True)

    def gate(self):
        datums = self.datums
        if datums is None:
            datums = "" in self.kinds or bool(self.origin) or any("Plane" in t or "Line" in t for t in self.owner_types)
        if {"Face", "Edge", "Vertex"} <= set(self.kinds):
            return dict(kinds=None, datums=datums)
        return dict(kinds=self.kinds, whole=self.owner_types, flat=self.flat, straight=self.straight,
                    points=self.sketch_points, datums=datums)

    def identity(self, pick):
        return pick.owner.Name, pick.element

    def set_picks(self, picks):
        self.items = []
        for p in picks:
            self.add_pick(p, refresh=False)
        self.refresh()

    def batch_key(self, pick):
        pick = self._normalize(pick)
        return None if pick is None else self.identity(pick)

    def add_picks(self, picks):
        before = tuple(self.items)
        message = getattr(self.panel, "hd_pick_message", None)
        known = {key for p in self.items if (key := self.batch_key(p)) is not None}
        for pick in picks:
            key = self.batch_key(pick)
            if key is not None and key in known:
                continue
            previous = tuple(self.items)
            self.add_pick(pick, refresh=False)
            if tuple(self.items) != previous:
                known = {key for p in self.items if (key := self.batch_key(p)) is not None}
        changed = tuple(self.items) != before
        if changed:
            self.refresh()
        refused = getattr(self.panel, "hd_pick_message", None)
        return changed or bool(refused and refused != message)

    def add_pick(self, pick, refresh=True):
        pick = self._normalize(pick)
        if pick is None:
            return False
        if not self.multiple:
            self.items = [pick]
        elif self.identity(pick) not in [self.identity(p) for p in self.items]:
            self.items.append(pick)
        if refresh:
            self.refresh()
        return True

    def _normalize(self, pick):
        if pick.owner.TypeId in self.owner_types:
            if pick.element and not pick.element.startswith(("Face", "Wire")):
                return selection.Pick(pick.root, pick.owner, "", pick.path, pick.point)
            return pick
        kind = "".join(ch for ch in pick.element if ch.isalpha())
        if kind in self.kinds or ("" in self.kinds and not pick.element):
            holds = not pick.element and hasattr(pick.owner.getLinkedObject(True), "Group")
            whole = self.origin is None if self.containers is None else self.containers
            return pick if whole or not holds else None
        return None

    def _accepts(self, pick):
        return self._normalize(pick) is not None

    def remember(self):
        from hybriddesign.ops import edge_id
        had = getattr(self, "_sigs", {})
        sigs = {}
        for pick in self.items:
            element = str(getattr(pick, "element", "") or "")
            if not element.startswith(("Face", "Edge")):
                continue
            key = (pick.owner.Name, element)
            try:
                shape = pick.owner.Shape
                sig = (edge_id.of_face_name(shape, element) if element.startswith("Face")
                       else edge_id.of_name(shape, element))
            except Exception:
                sig = None
            if sig is None:
                sig = had.get(key)
            if sig is not None:
                sigs[key] = sig
        self._sigs = sigs

    def follow(self):
        from hybriddesign.ops import edge_id
        renamed, pending, kept = 0, 0, []
        for pick in self.items:
            element = str(getattr(pick, "element", "") or "")
            sig = getattr(self, "_sigs", {}).get((getattr(pick.owner, "Name", None), element))
            if sig is None:
                kept.append(pick)
                continue
            try:
                shape = pick.owner.Shape
                index = (edge_id.resolve_face(shape, sig) if element.startswith("Face")
                         else edge_id.resolve(shape, sig))
            except Exception:
                index = None
            if index is None:
                pending += 1
                kept.append(pick)
                continue
            name = ("Face%d" if element.startswith("Face") else "Edge%d") % index
            if name == element:
                kept.append(pick)
                continue
            path = getattr(pick, "path", "") or ""
            if path.endswith(element):
                path = path[:-len(element)] + name
            if type(pick) is selection.Pick:
                kept.append(selection.Pick(pick.root, pick.owner, name, path, pick.point))
            else:
                pick.element, pick.path = name, path
                kept.append(pick)
            renamed += 1
        if renamed:
            self.items = kept
            self.refresh()
        return renamed, pending

    def clear(self):
        self.items = []
        self.refresh()

    def _text(self):
        return ", ".join("%s%s" % (p.owner.Label, (" : " + p.element) if p.element else "")
                         for p in self.items)

    def refresh(self):
        self.remember()
        if not self.items:
            self.label.setText(self.EMPTY_TEXT)
        else:
            named = self._text()

            self.label.setText(self.COUNT_TEXT % (len(self.items), named) if self.multiple else named)
        self.clear_button.setVisible(bool(self.items))
        panel = getattr(self, "panel", None)
        if panel is not None:
            try:
                panel.refresh_ok()
            except Exception:
                pass
            emptied = getattr(panel, "field_emptied", None)
            if emptied is not None and not self.items:
                emptied(self)
            if self.origin and panel.active_field is self:
                QtCore.QTimer.singleShot(0, panel._follow_field)

    @property
    def refs(self):
        return [p.ref for p in self.items]

    @property
    def first(self):
        return self.items[0] if self.items else None


class BasePanel(QtCore.QObject):
    title = "HybridDesign"

    icon_name = None

    converts_external = False

    edits_body = False

    takes_linked_picks = False

    takes_shown_parts = False

    undo_cancels = True

    STATUS_RESERVE_LINES = 2

    STATUS_AT_TOP = True
    _applying = False
    _active = None

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.doc = ctx["doc"]

        self.view_doc = ctx.get("view_doc")
        self.shown_copies = {}
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle(self.title)

        self.form.setWindowIcon(icon(self.command_icon_name()))
        outer = QtWidgets.QVBoxLayout(self.form)
        outer.setContentsMargins(6, 6, 6, 4)
        outer.setSpacing(4)
        self.layout = QtWidgets.QFormLayout()
        self.layout.setLabelAlignment(QtCore.Qt.AlignRight)

        self.layout.setVerticalSpacing(4)
        self.layout.setHorizontalSpacing(8)
        self.layout.setContentsMargins(0, 0, 0, 0)

        self.occurrence_note = QtWidgets.QLabel("")
        self.occurrence_note.setWordWrap(True)
        self.occurrence_note.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)
        self._occurrence_key = None
        self._occurrence_ready = False
        self._occurrence_reserved = self._shows_other_files(ctx)
        if self._occurrence_reserved:
            self.occurrence_note.setFixedHeight(self.occurrence_note.fontMetrics().lineSpacing() * 2)
        self.occurrence_note.setVisible(self._occurrence_reserved)
        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        self.status.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)

        self._warning = False
        if self.STATUS_RESERVE_LINES > 0:
            self.status.setMinimumHeight(self.status.fontMetrics().lineSpacing() * self.STATUS_RESERVE_LINES)
        self.status.setVisible(self.STATUS_RESERVE_LINES > 0)

        if self.STATUS_AT_TOP:
            outer.addWidget(self.status)
            outer.addWidget(self.occurrence_note)
            outer.addLayout(self.layout)
        else:
            outer.addLayout(self.layout)
            outer.addWidget(self.occurrence_note)
            outer.addWidget(self.status)
        self.fields = []
        self.active_field = None
        self._observing = False
        self._watching_document = False
        self._following = False
        self._doc_name = self.doc.Name
        self._finished = False
        self._guidance = ""

        self._time_responses()
        self.build(self.layout)
        ghost = getattr(self, "ghost", None)
        if ghost is not None:
            me = weakref.ref(self)
            ghost.frame_for = lambda view: me().view_frame(view) if me() is not None else None
        self.prefill(ctx.get("selection") or [])
        self._place_follows()
        self._occurrence_ready = True
        self.refresh_occurrence_note()
        self._clock_inputs()

        adaptive.settle(self.form)

        self.form.destroyed.connect(self._on_form_destroyed)

    def response_tool(self):
        name = self.ctx.get("command") if isinstance(self.ctx, dict) else None
        if name:
            return str(name)
        name = type(self).__name__
        return "HD_" + (name[:-len("Panel")] if name.endswith("Panel") else name)

    def _time_responses(self):
        from hybriddesign.gui import responsiveness as rs
        tool = self.response_tool()
        self._response_tool = tool
        has_preview = callable(getattr(type(self), "update_preview", None))

        def nothing_owed():
            if not rs.owed(tool) or rs.awaited(tool) or rs.updating():
                return
            timer = getattr(self, "_ghost_timer", None)
            try:
                if timer is not None and timer.isActive():
                    return
            except RuntimeError:
                pass
            if timer is not None or not has_preview:
                rs.drop(tool)

        def wrap(name, before, after):
            original = getattr(self, name, None)
            if not callable(original):
                return
            code = getattr(getattr(original, "__func__", original), "__code__", None)
            if code is None:
                return

            takes = None if code.co_flags & 0x04 else max(0, code.co_argcount - 1)

            def wrapper(*args, **kwargs):
                if takes is not None:
                    args = args[:takes]
                state = before()
                try:
                    return original(*args, **kwargs)
                finally:
                    after(state)
            wrapper.__name__ = name
            wrapper.__doc__ = getattr(original, "__doc__", None)
            wrapper.hd_measured = original
            setattr(self, name, wrapper)

        def changed():
            rs.change(tool)

        def scheduled(_state):
            nothing_owed()

        def selected(_state):
            if has_preview:
                nothing_owed()
            else:
                rs.settle(tool, "change")

        def update_begin():
            span = rs.update(tool)
            span.__enter__()
            return span

        def update_end(span):
            span.__exit__(None, None, None)
            if rs.awaited(tool):
                self._watch_background()

        def span_begin():
            return rs.now(), rs.marks(), self._finished

        def ok_end(state):
            if not state[2]:
                rs.until_idle(tool, "ok", state[0], state[1])

        def cancel_end(state):
            rs.drop(tool)
            if not state[2]:
                rs.until_idle(tool, "cancel", state[0], state[1])

        def checked(state):
            rs.record(tool, "change", (rs.now() - rs.started(tool, state[0])) * 1000.0, None, state[1])

        def picked_in_view():
            rs.forget_input(tool)

        wrap("addSelection", picked_in_view, lambda _state: None)
        wrap("schedule_preview", changed, scheduled)
        wrap("selection_changed", changed, selected)
        if has_preview:
            wrap("update_preview", update_begin, update_end)
        else:
            wrap("refresh_ok", span_begin, checked)
        wrap("accept", span_begin, ok_end)
        wrap("reject", span_begin, cancel_end)
        if has_preview:
            self._gate_preview()

    PREVIEW_RETRY_MS = 100

    def _gate_preview(self):
        from hybriddesign import kernel_gate
        measured = self.update_preview

        def gated(*args, **kwargs):
            if kernel_gate.busy():
                if not self._finished and not getattr(self, "_preview_retry", False):
                    kernel_gate.deferred("preview")
                    self._preview_retry = True
                    QtCore.QTimer.singleShot(self.PREVIEW_RETRY_MS, self._retry_preview)
                return None
            return measured(*args, **kwargs)
        gated.__name__ = "update_preview"
        gated.__doc__ = getattr(measured, "__doc__", None)
        gated.hd_measured = getattr(measured, "hd_measured", measured)
        gated.hd_gated = measured
        self.update_preview = gated

    def _retry_preview(self):
        self._preview_retry = False
        if self._finished:
            return
        try:
            self.update_preview()
        except Exception as exc:
            App.Console.PrintLog("[HD] put-off preview failed: %s\n" % exc)

    WAIT_SAY_S = 0.7
    WAIT_TICK_MS = 250

    def _watch_background(self):
        timer = getattr(self, "_wait_timer", None)
        if timer is None:
            timer = self._wait_timer = QtCore.QTimer(self.form)
            timer.setInterval(self.WAIT_TICK_MS)
            timer.timeout.connect(self._say_waiting)
        if not timer.isActive():
            timer.start()

    BACKGROUND_BUSY = ("Calculating preview...", "Calculating the preview", "Computing the fillet preview",
                       "Computing the chamfer preview")
    OK_FOLLOWS = "OK follows when it is ready."

    def _say_waiting(self):
        from hybriddesign.gui import responsiveness as rs
        tool = getattr(self, "_response_tool", None)
        since = rs.owed_since(tool) if tool else None
        try:
            if self._finished or since is None or not rs.awaited(tool):
                self._wait_timer.stop()
                if self.status.text().startswith(self.BACKGROUND_BUSY) and not (self._finished or self._applying):
                    self.refresh_status() if hasattr(self, "refresh_status") else self.set_status("")
                return
            waited = rs.now() - since
            current = self.status.text()
            if waited < self.WAIT_SAY_S or (current and not current.startswith(self.BACKGROUND_BUSY)):
                return
            if current.startswith("Computing the "):
                text = "%s (%.1f s)" % (current.split(" (")[0], waited)
            else:
                text = "Calculating the preview in the background: %.1f s" % waited
            if current.endswith(self.OK_FOLLOWS):
                text = "%s. %s" % (text, self.OK_FOLLOWS)
            self.status.setText(text)
            self.status.setVisible(True)
            rs.progress(text)
        except RuntimeError:
            pass

    def _say_applying(self):
        from hybriddesign.gui import responsiveness as rs
        text = "Applying %s..." % self.title
        try:
            self.status.setText(text)
            self.status.setVisible(True)
            self.status.repaint()
        except RuntimeError:
            return
        rs.progress(text)

    def _clock_inputs(self):
        from hybriddesign.gui import responsiveness as rs
        tool = self._response_tool
        kinds = (QtCore.QEvent.Type.KeyPress, QtCore.QEvent.Type.MouseButtonRelease, QtCore.QEvent.Type.Wheel)

        class _InputClock(QtCore.QObject):
            def eventFilter(self, _obj, event):
                try:
                    if event.type() in kinds:
                        rs.user_input(tool)
                except Exception:
                    pass
                return False

        try:
            self._input_clock = _InputClock(self.form)
            for widget in [self.form] + self.form.findChildren(QtWidgets.QWidget):
                widget.installEventFilter(self._input_clock)
        except Exception as exc:
            App.Console.PrintLog("[HD] panel inputs are not timed: %s\n" % exc)

    def command_icon_name(self):
        candidates = [self.icon_name] if self.icon_name else []
        for klass in type(self).__mro__:
            name = klass.__name__
            if name.endswith("Panel") and name != "BasePanel":
                candidates.append("HD_" + name[:-len("Panel")])
        for name in candidates:
            if os.path.isfile(os.path.join(ICON_DIR, name + ".svg")):
                return name
        return "HybridDesign"

    def _with_header(self, action):
        try:
            box = self.form.parentWidget()
            while box is not None and qtclass.class_name(box) != "Gui::TaskView::TaskBox":
                box = box.parentWidget()
            if box is None:
                return None
            found = box.findChildren(QtWidgets.QToolButton)
            for label in found:
                if label.property("class") == "header" and not self.form.isAncestorOf(label):
                    return action(label)
        except RuntimeError:
            pass
        return None

    def header_icon(self):
        return self._with_header(lambda label: QtGui.QIcon(label.icon()))

    def retheme(self, dark=None):
        art = icon(self.command_icon_name(), dark)
        try:
            self.form.setWindowIcon(art)
        except RuntimeError:
            return False
        self._with_header(lambda label: label.setIcon(art))
        return True

    def build(self, form):
        raise NotImplementedError

    def view_frame(self, view):
        from hybriddesign.gui import linked
        return linked.view_frame(view, self.doc)

    def prefill(self, picks):
        pass

    def apply(self):
        raise NotImplementedError

    def selection_changed(self):
        pass

    def cleanup(self):
        pass

    def _open_host(self):
        self._host_doc_name = _active_gui_doc_name()
        Gui.Control.showDialog(self)

    def _close_host(self):
        gdoc = None
        name = getattr(self, "_host_doc_name", None)
        if name:
            try:
                gdoc = Gui.getDocument(name)
            except Exception:
                gdoc = None
        if gdoc is not None:
            try:
                Gui.Control.closeDialog(gdoc)
                return
            except TypeError:
                pass
        Gui.Control.closeDialog()

    def picker(self, title, multiple=False, kinds=("Face", "Edge", "Vertex", ""), owner_types=(),
               required=True):
        f = PickerField(self, title, multiple, kinds, owner_types, required)
        self.fields.append(f)
        return f

    def validate(self):
        empty = [f for f in self.fields if f.required and not f.items]
        if not empty:
            return ""
        name = empty[0].button.text().replace("&", "")
        return "Select %s" % name.lower() if not name.lower().startswith("select") else name

    def broken_base(self, body):
        from hybriddesign.ops import broken
        refused = broken.refusal(body, self.title) if body is not None else None
        return "%s. %s" % refused if refused else ""

    def ok_button(self):
        try:
            dock = Gui.getMainWindow().findChild(QtWidgets.QWidget, "Tasks")
            if dock is None:
                return None
            for box in dock.findChildren(QtWidgets.QDialogButtonBox):
                if not box.isVisible():
                    continue
                button = box.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
                if button is not None:
                    return button
        except Exception:
            pass
        return None

    def occurrence_applies(self):
        return True

    def before_copy(self):
        pass

    def after_copy(self, state):
        pass

    def occurrence_picks(self):
        return list(self.fields[0].items) if self.fields else []

    def occurrence_body(self):
        from hybriddesign.ops import context
        feature = getattr(self, "feature", None)
        if feature is not None:
            return context.body_of(feature)
        from hybriddesign.gui import occurrence_only
        return occurrence_only.target_body(self.occurrence_picks(), self.doc)

    def occurrence_for_ok(self):
        from hybriddesign.gui import occurrence_only
        return occurrence_only.for_ok(self)

    def reopen_after(self, reason):
        return False

    @staticmethod
    def _shows_other_files(ctx):
        view = ctx.get("view_doc") or App.ActiveDocument
        if view is None:
            return False
        return ctx.get("view_doc") is not None or any(d is not view for d in view.getDependentDocuments(False))

    def refresh_occurrence_note(self):
        if self._finished or self._applying or not self._occurrence_ready:
            return
        note = getattr(self, "occurrence_note", None)
        if note is None:
            return
        from hybriddesign import HDError
        from hybriddesign.gui import occurrence_only
        try:
            key = occurrence_only.note_key(self)
            if key == self._occurrence_key:
                return
            self._occurrence_key = key
            text, tip = occurrence_only.panel_note(self)
        except Exception as exc:
            self._occurrence_key = None
            text = tip = "The place of this change could not be read: %s" % (exc.message if isinstance(exc, HDError)
                                                                              else exc)
            App.Console.PrintLog("[HD] %s: %s\n" % (self.title, text))
        try:
            note.setText(text)
            note.setToolTip(tip)
            if not self._occurrence_reserved:
                note.setVisible(bool(text))
        except RuntimeError:
            pass

    def ok_waits(self):
        return False

    def refresh_ok(self):
        if self._finished or self._applying:
            return ""
        if not self.document_alive():
            missing = "The document of this panel was closed"
        else:
            self.prune_picks()
            try:
                missing = self.validate() or ""
            except Exception as exc:
                missing = str(exc)
            try:
                self.refresh_occurrence_note()
            except Exception as exc:
                App.Console.PrintLog("[HD] %s: the line about the place was not made: %s\n" % (self.title, exc))
        button = self.ok_button()
        if button is not None:
            try:
                button.setEnabled(not missing or self.ok_waits())
            except RuntimeError:
                pass
        if missing != self._guidance:
            if missing or self.status.text() == self._guidance:
                self.set_status(missing)
            self._guidance = missing
        return missing

    def set_active_field(self, field, keep=False):
        self.active_field = field
        for f in self.fields:
            f.button.setChecked(f is field)
        self._follow_field()
        if not keep:
            Gui.Selection.clearSelection()

    _origin_shown = None

    def _follow_field(self, again=False):
        try:
            self._let_the_view_follow(again)
        except Exception as exc:
            App.Console.PrintError("[HD] %s: the view does not follow the field: %s\n" % (self.title, exc))

    def _let_the_view_follow(self, again):
        field = self.active_field if self._observing else None
        if field is not None:
            pick_gate.pass_over(lambda me=weakref.ref(self): me() is not None and me()._observing, **field.gate())
        else:
            pick_gate.nothing()
        shown, self._origin_shown = self._origin_shown, None
        if shown is not None:
            shown.put_back()
        if field is not None and field.origin and (again or not field.items):
            self._origin_shown = origin_show.show_of(self._body_worked_on(), field.origin)

    def _body_worked_on(self):
        from hybriddesign.ops import context
        for pick in [p for f in self.fields for p in f.items]:
            body = pick.owner if context.is_body(pick.owner) else context.body_of(pick.owner)
            if body is not None:
                return body
        return self.ctx.get("body")

    def set_status(self, text, error=None, report=True):
        try:
            self.status.setText(text)
            self._warning = bool(error)
            self.paint_status()
            self._keep_status_height()
        except RuntimeError:
            return

        if error and text and report:
            if text != getattr(self, "_reported_refusal", None):
                App.Console.PrintError("[HD] %s\n" % text)
            self._reported_refusal = text
        elif error and text:
            if text != getattr(self, "_logged_preview_refusal", None):
                App.Console.PrintLog("[HD] %s preview refused: %s\n" % (self.title, text))
            self._logged_preview_refusal = text
        elif not text:
            self._reported_refusal = None
            self._logged_preview_refusal = None

    def _keep_status_height(self):
        if not self.STATUS_AT_TOP or not self.status.text() or not self.status.isVisible() or self.status.width() < 50:
            return
        need = self.status.heightForWidth(self.status.width())
        if need > self.status.minimumHeight():
            self.status.setMinimumHeight(need)

    def paint_status(self, dark=None):
        from hybriddesign.gui import theme
        self.status.setStyleSheet("color: %s;" % theme.warning_ink(dark) if self._warning else "")
        self.status.setVisible(bool(self.status.text()) or self.STATUS_RESERVE_LINES > 0)

    def from_our_documents(self, doc_name):
        if not doc_name:
            return True
        try:
            if doc_name == self.doc.Name:
                return True
            return self.view_doc is not None and doc_name == self.view_doc.Name
        except Exception:
            return False

    def foreign_file_pick(self, doc_name, obj_name, sub_name):
        try:
            if self.view_doc is None or not doc_name or doc_name == self.doc.Name:
                return None
            if doc_name == self.view_doc.Name:
                root = self.view_doc.getObject(obj_name)
                prefix, _element = selection._split(sub_name or "")
                owner = root.getSubObject(prefix, retType=1) if (root is not None and prefix) else root
            else:
                owner = App.getDocument(doc_name).getObject(obj_name)
            if owner is None or owner.Document is self.doc or owner.Document is self.view_doc:
                return None
            return ("%s belongs to %s, another file than %s which this tool changes: pick geometry of %s, or a "
                    "construction plane made in it" % (owner.Label, owner.Document.Label, self.doc.Label,
                                                       self.doc.Label))
        except Exception:
            return None

    def linked_file_pick(self, doc_name):
        try:
            for pick in selection.picks(self.doc):
                owner = pick.owner
                if pick.root.Document is self.doc and owner is not None and owner.Document.Name == doc_name:
                    return ("%s belongs to %s, another file than %s which this tool changes: pick geometry of %s, "
                            "or a construction plane made in it" % (owner.Label, owner.Document.Label,
                                                                     self.doc.Label, self.doc.Label))
        except Exception:
            return None
        return None

    def is_for_us(self, doc_name, obj_name, sub_name):
        if self.takes_shown_parts or self.own_part() is not None:
            return True
        foreign = self.foreign_file_pick(doc_name, obj_name, sub_name)
        if foreign:
            self.set_status(foreign, error=True)
            return False
        target = self.part_file_to_adopt()
        if target is not None:
            return self.adopt_part_file(target)
        if self.from_our_documents(doc_name):
            return True
        linked = self.linked_file_pick(doc_name)
        if linked is not None and not self.takes_linked_picks:
            self.set_status(linked, error=True)
        return linked is not None and self.takes_linked_picks

    def addSelection(self, doc_name, obj_name, sub_name, pnt):
        if self.active_field is None or self._finished or self._applying:
            return
        if not self.is_for_us(doc_name, obj_name, sub_name):
            return
        try:
            own = self.own_part()
            if self.takes_shown_parts or own is not None:
                picks = [p for p in selection.picks() if p.root.Document in (self.doc, self.view_doc)]
                if own is not None and any(p.owner.Document is not self.doc for p in picks):
                    QtCore.QTimer.singleShot(0, lambda: self._bring_in(own, picks))
                    return
            else:
                picks = selection.picks(self.doc, body_links=self.converts_external)
            if not picks:
                return
            if self.converts_external and any(external.convertible(p.owner) for p in picks):
                QtCore.QTimer.singleShot(0, lambda found=picks: self._convert_picks(found))
                return
            field = self.active_field
            if self._pick_waits(field, picks):
                return
            self._land_picks(field, picks)
        except Exception as exc:
            self.set_status(str(exc), error=True)

    def follow(self, made, **sizes):
        from hybriddesign.gui import commands
        for feature in made if isinstance(made, (list, tuple)) else [made]:
            for name, prop in sizes.items():
                number = getattr(self, name).hd_value()
                if prop.split(".")[0] in feature.PropertiesList and not driven.drive(feature, prop, number):
                    commands.answer("%s stays a number: %s of it does not follow %s" % (feature.Label, prop, number.formula))

    def own_part(self):
        return None

    def _bring_in(self, body, picks):
        if self.active_field is None or self._finished or self._applying:
            return
        from hybriddesign.gui import linked, shown_parts
        try:
            place = linked.into_file(self.view_doc, self.doc)
            self._land_picks(self.active_field, shown_parts.into(body, picks, self.shown_copies, place))
        except Exception as exc:
            self.set_status(str(exc), error=True)

    def _place_follows(self, field=None):
        if field is not None and (not self.fields or field is not self.fields[0]):
            return
        from hybriddesign.gui import occurrence_only
        try:
            occurrence_only.activate_place(self)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: the preview's place was not followed: %s\n" % (self.title, exc))

    def _land_picks(self, field, picks):
        if field.multiple:
            if field.add_picks(picks):
                self._place_follows(field)
                self.selection_changed()
        else:
            if field.add_pick(picks[-1]):
                self._place_follows(field)
                self.selection_changed()
                QtCore.QTimer.singleShot(0, self.advance_field)

    def _pick_waits(self, field, picks):
        try:
            from hybriddesign.gui import background
            from hybriddesign.ops import context
            m = background.manager()
            if not m.running():
                return False
            keys, labels = set(), []
            for pick in picks:
                body = context.body_of(pick.owner)
                if body is not None and m.pending((body.Document.Name, body.Name)):
                    keys.add((body.Document.Name, body.Name))
                    labels.append(body.Label)
            if not keys:
                return False
            frozen = selection.signatures(picks)

            def land():
                if self._finished or self.active_field is not field:
                    return
                moved = []
                for pick, sig in frozen:
                    owner = pick.owner
                    body = context.body_of(owner)
                    tip = getattr(body, "Tip", None) if body is not None else None
                    if tip is not None and owner is not body and tip is not owner:
                        path = pick.path.replace(owner.Name + ".", tip.Name + ".") if pick.path else pick.path
                        pick = selection.Pick(pick.root, tip, pick.element, path, pick.point)
                    moved.append((pick, sig))
                again, lost = selection.refreshed(moved)
                if lost:
                    App.Console.PrintLog("[HD] %d pick(s) did not survive the exact geometry\n" % lost)
                if again:
                    self._land_picks(field, again)
            m.wait_for(keys, land, "the pick waits for the exact geometry of %s" % ", ".join(sorted(set(labels))))
            self.set_status("Waiting for the exact geometry of %s" % ", ".join(sorted(set(labels))))
            return True
        except Exception as exc:
            App.Console.PrintLog("[HD] background pick check failed: %s\n" % exc)
            return False

    def may_adopt_part_file(self):
        if not self.ctx.get("adopts_part_file") or self.view_doc is not None or self._finished or self._applying:
            return False

        return not any(f.items for f in self.fields)

    def part_file_to_adopt(self, picks=None):
        if not self.may_adopt_part_file():
            return None
        from hybriddesign.gui import linked
        try:
            picks = selection.picks(self.doc, body_links=self.converts_external) if picks is None else picks
            target = linked.operation_document(picks, self.doc)
        except Exception:
            return None
        return target if target is not None and target is not self.doc else None

    def adopt_part_file(self, target, body=None):
        if not self.may_adopt_part_file():
            return False
        from hybriddesign.gui import agent_lock, context_gui, linked
        view, name = self.doc, target.Name
        tx = self.ctx.get("tx")
        locked = agent_lock.held(target)
        if locked:
            self.set_status(locked, error=True, report=False)
            return False
        picks = [p for p in selection.picks(view, body_links=self.converts_external) if p.owner.Document is target]
        try:
            if tx is not None:
                tx.start_over()
            if linked.partial_files(target, view, picks):
                suspended = tx.suspend() if tx is not None else None
                try:
                    picks = linked.load_fully(target, view, picks)
                    if self.converts_external:
                        picks = selection.through_body_links(picks)
                finally:
                    if tx is not None:
                        tx.resume(suspended)
                target = App.getDocument(name)
                picks = [p for p in picks if p.owner.Document is target]
            if tx is not None:
                tx.retarget(target, view)
            linked.activate_for_picks(Gui.getDocument(view.Name), picks)
        except Exception as exc:
            self.set_status(str(exc), error=True)
            return False
        self.view_doc, self.doc, self._doc_name = view, target, target.Name
        self.ctx["doc"], self.ctx["view_doc"] = target, view
        if body is None:
            active = (context_gui.current(view) or {}).get("body")
            mine = [b for b in [active] + [linked.body_of_pick(p) for p in picks] if b is not None]
            body = next((b for b in mine if b.Document is target), None)
        self.ctx["body"] = body
        App.Console.PrintLog("[HD] %s works in %s, shown in %s\n" % (self.title, target.Label, view.Label))
        return True

    def _convert_picks(self, picks):
        if self._finished or self.active_field is None:
            return
        from hybriddesign.gui import external_picks
        try:
            converted = external_picks.convert(self.doc, picks)
        except HDError as exc:
            self.set_status("%s. %s" % (exc.message.rstrip("."), exc.hint) if exc.hint else exc.message, error=True)
            return
        except Exception as exc:
            self.set_status(str(exc), error=True)
            return
        field = self.active_field
        if field.multiple:
            if field.add_picks(converted):
                self.selection_changed()
        elif converted and field.add_pick(converted[-1]):
            self.selection_changed()
            QtCore.QTimer.singleShot(0, self.advance_field)

    def advance_field(self):
        if self._finished or self.active_field is None:
            return
        try:
            start = self.fields.index(self.active_field)
        except ValueError:
            return
        for f in self.fields[start + 1:]:
            if not f.items:
                self.set_active_field(f)
                return

    def removeSelection(self, *args):
        pass

    def setSelection(self, *args):
        pass

    def clearSelection(self, *args):
        pass

    def show(self):
        previous = BasePanel._active
        Gui.Selection.addObserver(self)
        self._observing = True
        self._follow_field()
        try:
            main_thread.add_app_observer(self)
            self._watching_document = True
        except Exception as exc:
            App.Console.PrintLog("[HD] the panel cannot watch its document: %s\n" % exc)
        BasePanel._active = self
        try:
            self._open_host()
            self._hold_undo()
            _arm_keys()

            QtCore.QTimer.singleShot(0, self.refresh_ok)
            QtCore.QTimer.singleShot(250, self.refresh_ok)
            QtCore.QTimer.singleShot(0, self._widen_tasks)
            QtCore.QTimer.singleShot(250, self._widen_tasks)
            formula_box.show_all(self.form)
            self._opened_as = self.form_state() if getattr(self, "feature", None) is not None else None
        except Exception:
            self._finished = True
            self._stop()
            BasePanel._active = previous
            raise

    def _widen_tasks(self):
        main = Gui.getMainWindow()
        dock = main.findChild(QtWidgets.QDockWidget, "Tasks")
        if self._finished or dock is None or dock.isFloating() or not dock.isAncestorOf(self.form):
            return
        area = self.form.parentWidget()
        while area is not None and not isinstance(area, QtWidgets.QScrollArea):
            area = area.parentWidget()
        if area is None or main.dockWidgetArea(dock) not in (QtCore.Qt.DockWidgetArea.LeftDockWidgetArea,
                                                             QtCore.Qt.DockWidgetArea.RightDockWidgetArea):
            return
        missing = area.widget().minimumSizeHint().width() - area.viewport().width()
        if missing > 0:
            main.resizeDocks([dock], [min(dock.width() + missing, main.width() // 3)], QtCore.Qt.Orientation.Horizontal)

    _opened_as = None

    def form_state(self):
        out = [[(getattr(p.owner, "Name", None), p.element, p.path) for p in f.items] for f in self.fields]
        for w in self.form.findChildren(QtWidgets.QWidget):
            if hasattr(w, "hd_value"):
                value = w.hd_value()
                out.append((value, getattr(value, "formula", None)))
            elif isinstance(w, QtWidgets.QAbstractSpinBox):
                out.append(w.text())
            elif isinstance(w, QtWidgets.QComboBox):
                out.append(w.currentIndex())
            elif isinstance(w, QtWidgets.QAbstractButton) and w.isCheckable():
                out.append(w.isChecked())
        return out

    def _edit_changed_nothing(self):
        if self._opened_as is None:
            return False
        feature = getattr(self, "feature", None)
        try:
            return feature is not None and feature.isValid() and "Touched" not in feature.State \
                and self.form_state() == self._opened_as
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: what the Edit changed was not read: %s\n" % (self.title, exc))
            return False

    def open_step(self):
        tx = self.ctx.get("tx") if isinstance(self.ctx, dict) else None
        if tx is not None and not tx.open:
            tx.begin()

    def _hold_undo(self):
        if not self.undo_cancels:
            return
        try:
            from hybriddesign.gui import undo_gate
            undo_gate.hold_for_panel(self.reject)
        except Exception as exc:
            App.Console.PrintLog("[HD] the panel could not take Undo: %s\n" % exc)

    def _release_undo(self):
        if not self.undo_cancels:
            return
        try:
            from hybriddesign.gui import undo_gate
            undo_gate.release_panel()
        except Exception as exc:
            App.Console.PrintLog("[HD] the panel could not give Undo back: %s\n" % exc)

    def _stop(self):
        try:
            from hybriddesign.gui import responsiveness
            if getattr(self, "_response_tool", None):
                responsiveness.drop(self._response_tool)
        except Exception:
            pass
        self._release_undo()
        if self._observing:
            try:
                Gui.Selection.removeObserver(self)
            except Exception:
                pass
            self._observing = False
            self._follow_field()
        if self._watching_document:
            try:
                main_thread.remove_app_observer(self)
            except Exception:
                pass
            self._watching_document = False
        try:
            self.cleanup()
        except Exception as exc:
            App.Console.PrintLog("[HD] panel cleanup failed: %s\n" % exc)
        if BasePanel._active is self:
            BasePanel._active = None

    def document_alive(self):
        try:
            return self.doc.Name in App.listDocuments()
        except Exception:
            return False

    def prune_picks(self):
        changed = False
        for field in self.fields:
            kept = [p for p in field.items
                    if object_alive(getattr(p, "owner", None)) and object_alive(getattr(p, "root", None))]
            if len(kept) != len(field.items):
                field.items = kept
                changed = True
                try:
                    field.refresh()
                except RuntimeError:
                    pass
        return changed

    def slotDeletedDocument(self, doc):
        try:
            mine = doc.Name == self._doc_name
        except Exception:
            mine = False
        if mine and not self._finished:
            QtCore.QTimer.singleShot(0, self._document_gone)

    def slotActivateDocument(self, doc):
        if self._finished or self._applying or not self.ctx.get("converted_external"):
            return
        try:
            if doc is not None and doc.Name == self._doc_name:
                return
        except ReferenceError:
            pass
        if getattr(self, "_conversion_cancel_pending", False):
            return
        self._conversion_cancel_pending = True
        self.ctx["abort"]()
        QtCore.QTimer.singleShot(0, self.reject)

    def slotRecomputedDocument(self, doc):
        self._schedule_follow(doc)

    def slotUndoDocument(self, doc):
        self._schedule_follow(doc)

    def slotRedoDocument(self, doc):
        self._schedule_follow(doc)

    def _schedule_follow(self, doc):
        if self._finished or self._applying or self._following:
            return
        try:
            if doc is not None and doc.Name != self._doc_name:
                return
        except Exception:
            return
        self._following = True
        QtCore.QTimer.singleShot(0, self._follow_picks)

    def _follow_picks(self):
        self._following = False
        if self._finished or self._applying:
            return
        renamed = pending = 0
        for field in self.fields:
            try:
                a, b = field.follow()
            except RuntimeError:
                return
            except Exception as exc:
                App.Console.PrintLog("[HD] a pick could not be followed: %s\n" % exc)
                continue
            renamed += a
            pending += b
        if pending:
            App.Console.PrintLog("[HD] %s: %d pick(s) not in the shape this instant; their "
                                 "geometry is kept for the next recompute\n"
                                 % (type(self).__name__, pending))
        if not renamed:
            return
        App.Console.PrintLog("[HD] %s: %d pick(s) followed through a recompute\n"
                             % (type(self).__name__, renamed))
        try:
            self.selection_changed()
        except Exception as exc:
            App.Console.PrintLog("[HD] refresh after a recompute failed: %s\n" % exc)
        self.refresh_ok()

    def slotDeletedObject(self, obj):
        if self._finished:
            return
        try:
            if obj.Document.Name != self._doc_name:
                return
            name = obj.Name
        except Exception:
            return
        dropped = False
        for field in self.fields:
            kept = []
            for p in field.items:
                try:
                    hit = p.owner.Name == name or (p.root is not None and p.root.Name == name)
                except Exception:
                    hit = True
                if not hit:
                    kept.append(p)
            if len(kept) != len(field.items):
                field.items = kept
                dropped = True
        if dropped:
            QtCore.QTimer.singleShot(0, self._picks_deleted)

    def _picks_deleted(self):
        if self._finished:
            return
        for field in self.fields:
            try:
                field.refresh()
            except RuntimeError:
                pass
        try:
            self.selection_changed()
        except Exception as exc:
            App.Console.PrintLog("[HD] refresh after a deletion failed: %s\n" % exc)
        self.refresh_ok()

    def _document_gone(self):
        if self._finished:
            return
        was_shown = BasePanel._active is self
        self._finished = True
        self._stop()
        for field in self.fields:
            field.items = []
        App.Console.PrintLog("[HD] %s closed with its document\n" % self.title)
        if was_shown:
            try:
                self._close_host()
            except Exception as exc:
                App.Console.PrintLog("[HD] could not close the panel of a closed document: %s\n" % exc)

    def accept(self):
        if self._finished:
            return True
        if not self.document_alive():
            self._document_gone()
            return True
        if self._applying:
            return False
        if not formula_box.take_all(self.form):
            return False
        if self.prune_picks():
            missing = self.validate()
            if missing:
                self.set_status(missing)
                return False
        if self._edit_changed_nothing():
            label = self.feature.Label
            self.reject()
            from hybriddesign.gui import status
            status.show("HybridDesign: %s is as it was: nothing was changed" % label, 5000)
            return True

        self._applying = True
        applied = False
        here = None
        try:
            self._say_applying()

            tx = self.ctx.get("tx") if isinstance(self.ctx, dict) else None
            if tx is not None:
                tx.occurrence = self.occurrence_for_ok()
                from hybriddesign.gui import agent_lock
                for d in tx.documents():
                    agent_lock.refuse_change(d)
                tx.rebook()
            from hybriddesign import kernel_gate
            from hybriddesign.gui import occurrence_only
            with kernel_gate.operation():
                here = occurrence_only.part_in_file(self)
                self.apply()
            applied = True
        except progress.Cancelled as exc:
            self.set_status("%s. %s" % (exc.message.rstrip().rstrip("."), exc.hint) if exc.hint else exc.message)
            App.Console.PrintMessage("[HD] %s\n" % exc.message)
            return False
        except HDError as exc:
            self._say_ok_refused("%s. %s" % (exc.message.rstrip().rstrip("."), exc.hint) if exc.hint else exc.message)
            App.Console.PrintError("[HD] %s\n" % exc)
            return False
        except Exception as exc:
            import traceback
            self._say_ok_refused("Error: %s" % exc)
            App.Console.PrintError("[HD] %s\n" % traceback.format_exc())
            return False
        finally:
            self._applying = False
            if not applied:
                if here is not None:
                    here.take_back()
                self.refresh_ok()
        self._finished = True
        if here is not None:
            here.say()

        Gui.Selection.clearSelection()
        background_job = getattr(self, "_exact_job", None)
        self._exact_job = None
        if background_job is not None:
            hand_over = getattr(self, "gpu_hand_over", None)
            background_job.preview = hand_over() if hand_over is not None else None
            self._stop()
            self._close_host()
            from hybriddesign.gui import background
            background.manager().start(background_job)
            return True
        self._stop()
        later = getattr(self, "_finish_later", None)
        self._finish_later = None
        if later is not None:
            self._close_host()
            self.finish_in_slices(later)
            return True
        if self.ctx["commit"]() is False:
            tx = self.ctx.get("tx")
            try:
                self.reopen_after(getattr(tx, "failed", None) or "")
            except Exception as exc:
                App.Console.PrintError("[HD] %s could not be opened again: %s\n" % (self.title, exc))
            self._close_host()
            return True
        try:
            from hybriddesign.gui import occurrence_only
            occurrence_only.follow_panel(self)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: the panel did not follow the copy: %s\n" % (self.title, exc))
        self._close_host()
        return True

    def _say_ok_refused(self, shown):
        self._reported_refusal = shown
        self.set_status(shown, error=True)

    def finish_in_slices(self, steps):
        from hybriddesign import kernel_gate
        from hybriddesign.gui import background, job_progress, render_hold, undo_gate
        gate = kernel_gate.operation()
        gate.__enter__()
        undo_gate.hold_finishing(self.title)
        commit = self.ctx["commit"]
        tx, doc, view_doc = self.ctx.get("tx"), self.doc, self.ctx.get("view_doc")
        finished = [False]
        count = [0]

        def docs():
            names = set()
            for d in list(tx.documents() if tx is not None else [doc]) + [getattr(tx, "view_doc", None), view_doc]:
                if d is None:
                    continue
                try:
                    names.add(d.Name)
                except Exception as exc:
                    App.Console.PrintLog("[HD] %s: a document of its held views is gone (%s)\n" % (self.title, exc))
            return names
        token = render_hold.hold(self.title, docs, alive=lambda: not finished[0])
        job_progress.show_steps(self.title)

        def done():
            try:
                try:
                    commit()
                except Exception as exc:
                    App.Console.PrintError("[HD] %s: %s\n" % (self.title, exc))
                finally:
                    gate.__exit__(None, None, None)
                    undo_gate.release_finishing()
            finally:
                finished[0] = True
                render_hold.release(token)
                job_progress.hide()

        def turn():
            try:
                if tx is not None:
                    tx.rebook()
                with background._StepGuard(background.manager(), self.title):
                    next(steps)
            except StopIteration:
                done()
                return
            except Exception as exc:
                App.Console.PrintError("[HD] %s: %s\n" % (self.title, exc))
                done()
                return
            except BaseException as exc:
                App.Console.PrintError("[HD] %s: %s\n" % (self.title, exc or type(exc).__name__))
                done()
                if not isinstance(exc, background._abort_types()):
                    raise
                return
            count[0] += 1
            job_progress.step(count[0])
            QtCore.QTimer.singleShot(0, turn)

        QtCore.QTimer.singleShot(0, lambda: QtCore.QTimer.singleShot(0, turn))

    def reject(self):
        if self._finished:
            try:
                self.ctx["abort"]()
            except Exception as exc:
                App.Console.PrintLog("[HD] abort on a finished panel failed: %s\n" % exc)
            return True
        self._finished = True
        self._stop()
        try:
            self.ctx["abort"]()
        except Exception as exc:
            App.Console.PrintLog("[HD] abort on reject failed: %s\n" % exc)
        for f in self.fields:
            f.items = []
        self._close_host()
        return True

    def _on_form_destroyed(self, *args):
        if self._finished:
            return
        self._finished = True
        self._stop()
        try:
            self.ctx["abort"]()
        except Exception as exc:
            App.Console.PrintLog("[HD] abort after dialog teardown failed: %s\n" % exc)
        for f in self.fields:
            f.items = []

    buttons = "ok_cancel"

    def getStandardButtons(self):
        if self.buttons == "close":
            return QtWidgets.QDialogButtonBox.Close
        return QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel


def _arm_keys():
    try:
        from hybriddesign.gui import panel_keys
        panel_keys.arm()
    except Exception as exc:
        App.Console.PrintLog("[HD] Enter/Esc keys not armed: %s\n" % exc)


def active_panel():
    return BasePanel._active


def _active_gui_doc_name():
    try:
        gdoc = Gui.ActiveDocument
        return gdoc.Document.Name if gdoc is not None else None
    except Exception:
        return None


def object_alive(obj):
    if obj is None:
        return True
    try:
        attached = getattr(obj, "isAttachedToDocument", None)
    except ReferenceError:
        return False
    except Exception:
        return True
    if attached is None:
        return True
    try:
        return bool(attached())
    except Exception:
        return False


def combo(options, current=0):
    c = QtWidgets.QComboBox()
    for o in options:
        c.addItem(o)
    c.setCurrentIndex(current)
    return c
