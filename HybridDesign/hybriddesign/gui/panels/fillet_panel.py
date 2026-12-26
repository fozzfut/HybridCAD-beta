# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Fillet: edges on a common radius, and a radius of its own for an edge."""
import collections
import time

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign import HDError
from hybriddesign.gui import adaptive, decimals, formula_box, preview, selection, theme
from hybriddesign.gui.panels import fillet_background
from hybriddesign.gui.panels.base import BasePanel, PickerField, quantity_box
from hybriddesign.ops import context, driven, edge_id, fillet, fillet_feature, visibility

DEFAULT_RADIUS = 1.0
COMMON_DELAY_MS = 250
PREVIEW_MS = 250
PENDING = object()
SAME = 1e-9
ROW_HEIGHT = 24

VISIBLE_ROWS = 8
NAMES_SHOWN = 4
COL_EDGE, COL_RADIUS, COL_ACTIONS = 0, 1, 2
BROKEN = "lost"


PREVIEW_FAILED = "Fillet preview failed"
ADD_INTO = "Add to %s"
CHAIN_PARAM = "FilletTangentChain"
HANDLE_NAME = "HD_FilletRadius"
HANDLE_KEY = "radius"
HANDLE_COLOR = (0.20, 0.55, 0.95)
MIN_DRAG_RADIUS = 0.001
THROUGH_PARAM = "FilletThroughHoles"


class Row(object):
    __slots__ = ("name", "sig", "radius", "note", "chained")

    def __init__(self, name, sig, radius=None, note="", chained=False):
        self.name = name
        self.sig = sig
        self.radius = radius
        self.note = note
        self.chained = chained

    @property
    def broken(self):
        return not self.name

    def label(self, common):
        what = edge_id.describe(None, self.name, self.sig) if self.sig is not None else ""
        head = self.name or BROKEN
        text = "%s - %s" % (head, what) if what and what != head else head
        radius = common if self.radius is None else self.radius
        return "%s, R%s" % (text, _mm(radius))


def _mm(value):
    text = ("%.3f" % float(value)).rstrip("0").rstrip(".")
    return text or "0"


class CellDelegate(QtWidgets.QStyledItemDelegate):
    def updateEditorGeometry(self, editor, option, index):
        editor.setGeometry(option.rect)


class RadiusSpin(QtWidgets.QDoubleSpinBox):
    def _local(self, text):
        return decimals.local_text(self, text)

    def validate(self, text, pos):
        fixed = self._local(text)
        answer = super().validate(fixed, pos)
        if isinstance(answer, tuple):
            return answer[0], fixed, answer[2] if len(answer) > 2 else pos
        return answer, fixed, pos

    def valueFromText(self, text):
        return super().valueFromText(self._local(text))


class EdgePicker(PickerField):
    def __init__(self, panel):
        super().__init__(panel, "Select", multiple=True, kinds=("Edge", "Face"))
        self.button.setToolTip("Pick edges - or faces, for all of their edges - on the body")
        self.clear_button.setToolTip("Remove every edge from the fillet")

    def gate(self):
        return dict(kinds=self.kinds, sketches=False, datums=False)

    def add_pick(self, pick, refresh=True):
        return bool(self.panel.take([pick]).get("added"))

    def clear(self):
        self.panel.clear_edges()

    def _text(self):
        names = [row.name or BROKEN for row in self.panel.items]
        shown = ", ".join(names[:NAMES_SHOWN])
        if len(names) > NAMES_SHOWN:
            shown += ", ... (+%d)" % (len(names) - NAMES_SHOWN)
        return shown


class FilletPanel(BasePanel):
    title = "Fillet"
    converts_external = True
    chamfer = False

    def __init__(self, ctx, feature=None):
        if feature is not None and not self.edits(feature):
            word = "chamfer" if self.chamfer else "fillet"
            raise HDError("%s is not a HybridDesign %s" % (getattr(feature, "Label", feature), word),
                          "The per-edge values live in the %s made by HybridDesign's %s" % (word, word.title()))
        self.feature = feature
        self._shown = None
        self.body = context.body_of(feature) if feature is not None else None
        self.base = None
        self.items = []
        self.made = None
        self._names = []
        self._rows = {}
        self._taken = set()
        self._notes = []
        self._rolled_back = False
        self._refusal = ""

        self._notice = (ctx.get("fillet_notice") if ctx else "") or ""
        self._highlighting = False
        self._highlighted = ""
        self.radius_handle = None
        self._handle_cache = None
        self._drag_rows = None
        self.quick = None
        self.quick_ms = None
        self.quick_costs = collections.deque(maxlen=512)
        self.exact_ms = None
        self._exact_key = None
        self._refused = []
        self._since_exact = []
        self._worker_ms = None
        super().__init__(ctx)

    size = "Radius"

    def edits(self, feature):
        return fillet_feature.is_hd_chamfer(feature) if self.chamfer else fillet_feature.is_hd_fillet(feature)

    def rows_there(self):
        found = fillet_feature.rows(self.feature)

        self._away = [row for row in found if (fillet_feature.gone_with(self.feature, row) or ("", False))[1]]
        return [Row(row.current or "", row.signature, None if row.common else row.radius, "" if row.current else row.why)
                for row in found if fillet_feature.gone_with(self.feature, row) is None]

    def write(self, names, radii, common):
        self.feature.Radius = common
        self.follow(self.feature, radius="Radius")
        if not self.chamfer and bool(getattr(self.feature, "RoundThroughHoles", False)) != self.through_on():
            self.feature.RoundThroughHoles = self.through_on()
        away = getattr(self, "_away", [])
        self.feature.EdgeNames = names + [row.stored for row in away]
        self.feature.EdgeRadii = radii + [0.0 if row.common else row.radius for row in away]
        fillet_feature.adopt_refs(self.feature, self._base_shape(), lost=dict(enumerate(away, len(names))))

    def build(self, form):
        self._timer = QtCore.QTimer()
        self._timer.setSingleShot(True)
        self._timer.setInterval(COMMON_DELAY_MS)
        self._timer.timeout.connect(self.apply_common)

        self.ghost = preview.Ghost()
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(PREVIEW_MS)
        self._ghost_timer.timeout.connect(self.update_preview)

        self._handle_timer = QtCore.QTimer()
        self._handle_timer.setSingleShot(True)
        self._handle_timer.setInterval(0)
        self._handle_timer.timeout.connect(self.handle_follow)

        from hybriddesign.gui import fillet_quick
        self.quick = fillet_quick.QuickGhost(chamfer=self.chamfer)
        self._quick_timer = QtCore.QTimer()
        self._quick_timer.setSingleShot(True)
        self._quick_timer.setInterval(0)
        self._quick_timer.timeout.connect(self.quick_update)
        from hybriddesign.gui.preview_source import GeometrySource
        self._preview_source = GeometrySource(self.doc, self.ghost, self.schedule_preview)

        self._background = fillet_background.BackgroundFillet(self)
        self.preview_ms = None
        self.background_timings = {}

        self.edges = EdgePicker(self)
        self.fields.append(self.edges)
        form.addRow("Edges", self.edges)

        start = getattr(self.feature, self.size).Value if self.feature is not None else DEFAULT_RADIUS
        self.radius = quantity_box("mm", start, 0.0)
        formula_box.keep(self.radius)
        if self.feature is not None:
            self.radius.hd_set(driven.now(self.feature, self.size))
        self.radius.setToolTip("Common radius: every edge without a radius of its own uses it")
        form.addRow("Radius", self.radius)
        for name, slot in (("valueChanged", self._common_typed), ("editingFinished", self.flush)):
            try:
                getattr(self.radius, name).connect(slot)
            except Exception:
                pass

        self.chain = QtWidgets.QCheckBox("Tangent chain")
        self.chain.setChecked(App.ParamGet("User parameter:BaseApp/Preferences/Mod/HybridDesign")
                              .GetBool(CHAIN_PARAM, True))
        self.chain.setToolTip("On: a picked edge brings every edge that runs on from it smoothly. "
                              "Off: only the edges you pick")
        self.chain.toggled.connect(self._chain_toggled)
        form.addRow("", self.chain)

        self.through = QtWidgets.QCheckBox("Round through holes")
        on = App.ParamGet("User parameter:BaseApp/Preferences/Mod/HybridDesign").GetBool(THROUGH_PARAM, True)
        if self.feature is not None:
            on = bool(getattr(self.feature, "RoundThroughHoles", False))
        self.through.setChecked(on)
        self.through.setToolTip("On: holes and cut-outs that cross the rounded edges are cut through the fillet, as if "
                                "made after it - one smooth fillet, each hole keeps its edge; a picked segment of an "
                                "edge the holes interrupt brings the other segments. Off: the fillet runs round them")
        self.through.toggled.connect(self._chain_toggled)
        form.addRow("", self.through)
        self._through_said = ""
        self._rounded = {}
        self._through_plans = {}
        self._through_last = None
        self.plan_ms = None
        self.table = QtWidgets.QTableWidget(0, 3)
        self._cells = CellDelegate(self.table)
        for column in (COL_RADIUS, COL_ACTIONS):
            self.table.setItemDelegateForColumn(column, self._cells)
        self.table.setHorizontalHeaderLabels(["Edge", "Radius", ""])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(adaptive.px(ROW_HEIGHT))

        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(QtCore.Qt.FocusPolicy.ClickFocus)
        self.table.itemSelectionChanged.connect(self._highlight_row)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_EDGE, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_RADIUS, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_ACTIONS, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.setToolTip("Type a radius next to an edge to give it its own; "
                              "↺ puts it back on the common radius, × takes the edge out")
        form.addRow(self.table)
        self._fit_table()

        self.into = QtWidgets.QPushButton(ADD_INTO % "fillet")
        self.into.setProperty("hdButton", True)
        self.into.setToolTip("Put these edges into the fillet the body already ends with instead of a new fillet on "
                             "top of it: one operation rounds the corner where they meet (a die's corner). "
                             "Cancel takes it back")
        self.into.clicked.connect(self.merge_into)
        form.addRow("", self.into)
        self.into.setEnabled(False)

    def prefill(self, picks):
        self.set_active_field(self.edges)
        if self.feature is not None:
            self._start_editing()
        else:
            body = self._first_body(picks) or self.ctx.get("body") or self._active_body()
            if body is not None:
                self.body = body
                self.base = body.Tip
        if picks:
            self.take(picks)
        else:
            self.sync()

    def _active_body(self):
        try:
            return context.active_body(self.doc)
        except Exception:
            return None

    def _first_body(self, picks):
        for pick in picks:
            owner = getattr(pick, "owner", None)
            if self._solid_owner(owner):
                return context.body_of(owner)
        return None

    @staticmethod
    def _solid_owner(owner):
        try:
            body = context.body_of(owner)
            return body is not None and (owner is body or owner.isDerivedFrom("PartDesign::Feature"))
        except Exception:
            return False

    def _start_editing(self):
        self.base = self.feature.BaseFeature
        self.body = context.body_of(self.feature)
        self.through.blockSignals(True)
        try:
            self.through.setChecked(bool(getattr(self.feature, "RoundThroughHoles", False)))
        finally:
            self.through.blockSignals(False)
        self._shown = visibility.roll_back(self.feature)
        self._rolled_back = self._shown is not None
        self.items.extend(self.rows_there())

    def _base_shape(self):
        try:
            shape = self.base.Shape
            return None if shape is None or shape.isNull() else shape
        except Exception:
            return None

    @staticmethod
    def _key(pick):
        try:
            return (pick.owner.Name, pick.element)
        except Exception:
            return (id(pick), "")

    def addSelection(self, doc_name, obj_name, sub_name, pnt):
        if self._finished or self._highlighting or self.active_field is not self.edges:
            return
        try:
            if not self.is_for_us(doc_name, obj_name, sub_name):
                return
        except Exception:
            return
        try:
            fresh = [p for p in selection.picks(self.doc)
                     if self._key(p) not in self._taken and not self._our_highlight(p)]
            if fresh:
                self.take(fresh)
        except Exception as exc:
            self.set_status(str(exc), error=True)

    def _our_highlight(self, pick):
        try:
            return bool(self._highlighted) and pick.owner is self.base                 and pick.element == self._highlighted
        except Exception:
            return False

    def clearSelection(self, *args):
        if self._highlighting:
            return
        self._taken.clear()
        self._highlighted = ""

    def take(self, picks):
        self._notes = []
        self._notice = ""
        groups, order = {}, []
        for pick in picks:
            self._taken.add(self._key(pick))
            owner, element = pick.owner, pick.element or ""
            kind = "".join(ch for ch in element if ch.isalpha())
            if kind not in ("Edge", "Face"):
                self._notes.append("%s is not an edge or a face" % (
                    "%s.%s" % (owner.Label, element) if element else owner.Label))
                continue
            if not self._solid_owner(owner):
                self._notes.append("%s does not belong to a body" % owner.Label)
                continue
            body = context.body_of(owner)
            target = self.body or body
            if body is not target:
                self._notes.append("%s is on %s - this fillet rounds %s"
                                   % (element, body.Label, target.Label))
                continue
            if self.body is None:
                self.body = body
            if self.base is None:
                self.base = body.Tip
            if owner.Name not in groups:
                groups[owner.Name] = (owner, [])
                order.append(owner.Name)
            groups[owner.Name][1].append(element)

        added, skipped, selected = [], [], None
        base_shape = self._base_shape()
        signer = edge_id.Reader(base_shape) if base_shape is not None else None
        chain = self.chain.isChecked() or self.through_on()
        for name in order:
            owner, elements = groups[name]
            if base_shape is None:
                self._notes.append("%s has no shape to round" % getattr(self.base, "Label", "the body"))
                break
            try:
                names, gone = self._to_base(owner, elements)
            except HDError as exc:
                self._notes.append(exc.message)
                continue
            skipped += gone
            for element in names:
                existing = self._index_of(element)
                if existing is not None:
                    selected = existing
                    self.items[existing].chained = False
                    continue
                self.items.append(Row(element, signer.of_name(element)))
                added.append(element)
            if chain and names:
                added += self._add_chain(base_shape, signer, names)
        if skipped and not added:
            self._notes.append("already rounded: %s" % ", ".join(skipped))
        if added:
            QtCore.QTimer.singleShot(0, self._clear_selection)
        self.sync()
        if selected is not None and not added:
            self.select_row(selected)
        return {"added": added, "skipped": skipped, "notes": list(self._notes)}

    def _to_base(self, owner, elements):
        return fillet.onto_base(self.base, owner, elements)

    def _index_of(self, name):
        for position, row in enumerate(self.items):
            if row.name == name:
                return position
        return None

    def _add_chain(self, shape, signer, names):
        added = []
        for name in names:
            lead = self._index_of(name)
            radius = self.items[lead].radius if lead is not None else None
            for element in self._chain_of(shape, name):
                position = self._index_of(element)
                if position is None:
                    self.items.append(Row(element, signer.of_name(element), radius, chained=True))
                    added.append(element)
                else:
                    self.items[position].radius = radius
        return added

    def through_on(self):
        if self.chamfer:
            return False
        try:
            return bool(self.through.isChecked())
        except (AttributeError, RuntimeError):
            return False

    def _chain_of(self, shape, name):
        names = [name]
        if self.through_on():
            from hybriddesign.ops import fillet_through
            try:
                names = fillet_through.siblings(shape, name)
            except Exception as exc:
                App.Console.PrintLog("[HD] fillet: the segments of %s were not found: %s\n" % (name, exc))
            if name in names:
                names.remove(name)
            names.insert(0, name)
        if self.chain.isChecked():
            out = []
            for element in names:
                for other in fillet.tangent_chain(shape, [element]):
                    if other not in out:
                        out.append(other)
            names = out
        return names

    def _same_chain(self, row):
        shape = self._base_shape()
        if not (self.chain.isChecked() or self.through_on()) or not row.name or shape is None:
            return [row]
        names = set(self._chain_of(shape, row.name))
        return [other for other in self.items if other is row or other.name in names]

    def _chain_toggled(self, on=None):
        if self._finished:
            return
        self.items = [row for row in self.items if not row.chained]
        if self.chain.isChecked() or self.through_on():
            shape = self._base_shape()
            picked = [row.name for row in self.items if row.name]
            if shape is not None and picked:
                self._add_chain(shape, edge_id.Reader(shape), picked)
        self.sync()

    def _into_target(self):
        if self.feature is not None or self.body is None or self.chamfer:
            return None
        tip = self.body.Tip
        return tip if fillet.is_fillet(tip) and self.base is tip else None

    def _refresh_into(self):
        target = self._into_target()
        self.into.setText(ADD_INTO % (target.Label if target is not None else "fillet"))
        self.into.setEnabled(target is not None and bool(self.items))

    def merge_into(self):
        if self._finished or self._applying:
            return None
        target = self._into_target()
        names = [row.name for row in self.items if row.name]
        if target is None or not names:
            return None
        typed = self._common_value()
        self._notes = []
        self._refusal = ""
        stacked = fillet_feature.is_hd_fillet(target) and len(fillet.chain(target)) > 1
        if fillet_feature.is_hd_fillet(target) and not stacked:
            report = self._adopt(target, {target.Name: (target, names)}, [target.Name], typed)
        else:
            report = self._extend_stock(names, typed, target)
        if not self._finished:
            QtCore.QTimer.singleShot(0, self._clear_selection)
            self.sync()
        return report

    def _adopt(self, target, groups, order, radius=None):
        self.feature = target
        self.items = []
        self._start_editing()
        self.radius.blockSignals(True)
        try:
            self.radius.hd_set(driven.now(target, "Radius"))
        finally:
            self.radius.blockSignals(False)
        own = None if radius is None or abs(float(radius) - float(target.Radius.Value)) < SAME else float(radius)
        self._notice = ("these edges go into %s; it shows as its base until OK, and Cancel keeps it as it was"
                        % target.Label)
        report = {"added": [], "skipped": [], "notes": []}
        for name in order:
            owner, elements = groups[name]
            try:
                names, gone = self._to_base(owner, elements)
            except HDError as exc:
                self._notes.append(exc.message)
                continue
            base_shape = self._base_shape()
            for element in names:
                if self._index_of(element) is None and base_shape is not None:
                    self.items.append(Row(element, edge_id.of_name(base_shape, element), own))
                    report["added"].append(element)
            report["skipped"] += gone
        report["notes"] = list(self._notes)
        return report

    def _extend_stock(self, elements, radius=None, below=None):
        try:
            report = fillet.extend(self.body, elements, transaction=False)
        except HDError as exc:
            self._notes.append(exc.message)
            return {"added": [], "skipped": [], "notes": list(self._notes)}
        App.Console.PrintMessage("[HD] %s\n" % report["message"])
        target = report.get("feature") or (below if report.get("folded") else None)
        from hybriddesign.gui import commands
        if fillet_feature.is_hd_fillet(target):
            try:
                from hybriddesign.gui import fillet_view
                fillet_view.attach(target)
            except Exception as exc:
                App.Console.PrintLog("[HD] fillet view provider: %s\n" % exc)
            self.feature = target
            self.items = []
            self._start_editing()
            self.radius.blockSignals(True)
            try:
                self.radius.hd_set(driven.now(target, "Radius"))
            finally:
                self.radius.blockSignals(False)
            if radius is not None and abs(float(radius) - float(target.Radius.Value)) >= SAME:
                fresh = set(report.get("added", []))
                for row in self.items:
                    if row.name in fresh and row.radius is None:
                        row.radius = float(radius)
            if report.get("converted"):
                from hybriddesign.ops import fillet_convert
                self._notice = fillet_convert.NOTICE
            return {"added": report.get("added", []), "skipped": report.get("skipped", []),
                    "notes": list(self._notes)}

        if target is not None and report.get("kept_stock"):
            commands.report_hint("%s keeps one radius for every edge" % target.Label,
                                 report["kept_stock"])
        self.made = target
        QtCore.QTimer.singleShot(0, self._finish_kept)
        return {"added": report.get("added", []), "skipped": report.get("skipped", []),
                "notes": [report["message"]]}

    def _finish_kept(self):
        if self._finished:
            return
        self._finished = True
        self._stop()
        self.ctx["commit"]()
        Gui.Control.closeDialog()

    def _clear_selection(self):
        if self._finished:
            return
        try:
            Gui.Selection.clearSelection()
        except Exception:
            pass
        self._taken.clear()
        self._sync_highlight()

    def _common_value(self):
        try:
            return float(self.radius.hd_value())
        except Exception:
            return DEFAULT_RADIUS

    def _common_typed(self, *args):
        if self._finished:
            return
        self._paint_rows()
        self.refresh_status()
        self._timer.start()
        self.quick_soon()

    def flush(self, *args):
        if self._timer.isActive():
            self._timer.stop()
        self.apply_common()

    def apply_common(self):
        if self._finished:
            return
        self.sync()
        self.exact_soon()

    def set_common_radius(self, value):
        self.radius.hd_set(float(value))
        self._timer.stop()
        self.apply_common()
        self.update_preview()

    def rows(self):
        common = self._common_value()
        return [(row.name or BROKEN, common if row.radius is None else row.radius,
                 row.radius is None) for row in self.items]

    def form_state(self):
        return [super().form_state(), self.rows()]

    def row_widgets(self, name):
        position = self._index_of(name)
        if position is None:
            raise KeyError(name)
        return self._rows[position]

    def set_row_radius(self, name, value):
        position = self._index_of(name)
        if position is not None:
            self._set_radius_at(position, value)

    def _set_radius_at(self, position, value):
        if self._finished or not (0 <= position < len(self.items)):
            return
        row = self.items[position]
        value = float(value)
        if value <= 0:
            if row.radius is None:
                self._paint_rows()
                return
            row.radius = None
        elif row.radius is None and abs(value - self._common_value()) < SAME:
            return
        elif row.radius is not None and abs(value - row.radius) < SAME:
            return
        else:
            row.radius = value
        for other in self._same_chain(row):
            other.radius = row.radius
        self.sync()

    def row_to_common(self, name):
        position = self._index_of(name)
        if position is not None:
            self._to_common_at(position)

    def _to_common_at(self, position):
        if self._finished or not (0 <= position < len(self.items)):
            return
        for other in self._same_chain(self.items[position]):
            other.radius = None
        self.sync()

    def remove_row(self, name):
        position = self._index_of(name)
        if position is not None:
            self._remove_at(position)

    def _remove_at(self, position):
        if self._finished or not (0 <= position < len(self.items)):
            return
        del self.items[position]
        self.sync()

    def clear_edges(self):
        if self._finished:
            return
        self.items = []
        self.sync()

    def sync(self):
        if self._finished:
            return
        self._rebuild()
        self._paint_rows()

        self.edges.items = ([selection.Pick(self.base, self.base, row.name or BROKEN, row.name or "")
                             for row in self.items] if self.base is not None else [])
        self.edges.refresh()
        self._refresh_into()
        self.refresh_status()
        self._sync_highlight()
        self.schedule_preview()
        self.handle_soon()

    def _rebuild(self):
        names = [row.name or BROKEN for row in self.items]
        if names == self._names and len(self._rows) == len(names):
            return

        keep = self._highlighted or self.selected_row_name()
        self._names = list(names)
        self.table.setRowCount(0)
        self._rows = {}
        self.table.setRowCount(len(names))
        for position, row in enumerate(self.items):
            item = QtWidgets.QTableWidgetItem("")
            item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsSelectable)
            self.table.setItem(position, COL_EDGE, item)

            spin = RadiusSpin()
            spin.setDecimals(3)
            spin.setRange(0.0, 1e6)
            spin.setSingleStep(0.5)
            spin.setSuffix(" mm")
            spin.setFrame(False)

            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(lambda value, i=position: self._set_radius_at(i, value))
            self.table.setCellWidget(position, COL_RADIUS, spin)

            cell = QtWidgets.QWidget()
            line = QtWidgets.QHBoxLayout(cell)
            line.setContentsMargins(0, 0, 2, 0)
            line.setSpacing(0)
            reset = QtWidgets.QToolButton()

            reset.setProperty("hdButton", True)
            reset.setText("↺")
            reset.setAutoRaise(True)
            reset.setToolTip("Back to the common radius")
            reset.clicked.connect(lambda checked=False, i=position: self._to_common_at(i))
            remove = QtWidgets.QToolButton()
            remove.setProperty("hdButton", True)
            remove.setText("×")
            remove.setAutoRaise(True)
            remove.setToolTip("Take %s out of the fillet" % (row.name or "this row"))
            remove.clicked.connect(lambda checked=False, i=position: self._remove_at(i))
            line.addWidget(reset)
            line.addWidget(remove)
            self.table.setCellWidget(position, COL_ACTIONS, cell)
            self._rows[position] = (spin, reset, remove)
        self._fit_table()

        if keep in names:
            self.table.selectRow(names.index(keep))
            self._highlight_row()

    def selected_row_index(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return rows[0].row() if rows else None

    def selected_row_name(self):
        position = self.selected_row_index()
        if position is None or position >= len(self.items):
            return ""
        return self.items[position].name or BROKEN

    def select_row(self, position):
        if 0 <= position < self.table.rowCount():
            self.table.selectRow(position)
            self._highlight_row()

    def _highlight_row(self, *args):
        if self._finished or self._highlighting or self.base is None:
            return
        self.handle_soon()
        name = self.selected_row_name()
        if name == self._highlighted:
            return
        self._highlighting = True
        try:
            if name and name != BROKEN:
                selection.replace(self.doc, self.base, name)
                self._highlighted = name
            else:
                Gui.Selection.clearSelection()
                self._highlighted = ""
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet: %s could not be highlighted (%s)\n" % (name, exc))
            self._highlighted = ""
        finally:
            self._highlighting = False

    def _sync_highlight(self):
        if self._finished or self._highlighting or self.base is None:
            return
        name = self.selected_row_name()
        if not name or name == BROKEN:
            return
        try:
            current = [(p.owner.Name, p.element) for p in selection.picks(self.doc)]
        except Exception:
            return
        if current == [(self.base.Name, name)]:
            self._highlighted = name
            return
        if current:
            return
        self._highlighted = ""
        self._highlight_row()

    def _drop_highlight(self):
        if not self._highlighted:
            return
        self._highlighting = True
        try:
            picks = [(p.owner, p.element) for p in selection.picks(self.doc)]
            if picks == [(self.base, self._highlighted)]:
                Gui.Selection.clearSelection()
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet: highlight not cleared (%s)\n" % exc)
        finally:
            self._highlighted = ""
            self._highlighting = False

    def _paint_rows(self):
        common_shown = self._common_value()
        grey = self.table.palette().color(QtGui.QPalette.ColorGroup.Disabled,
                                          QtGui.QPalette.ColorRole.Text).name()
        for position, row in enumerate(self.items):
            if position not in self._rows:
                continue
            spin, reset, _remove = self._rows[position]
            common = row.radius is None
            spin.blockSignals(True)
            try:
                spin.setValue(common_shown if common else row.radius)
            finally:
                spin.blockSignals(False)
            spin.setProperty("hd_common", bool(common))

            sheet = "color: %s; font-style: italic;" % grey if common else ""
            if spin.styleSheet() != sheet:
                spin.setStyleSheet(sheet)
            font = spin.font()
            if font.italic() != bool(common):
                font.setItalic(bool(common))
                spin.setFont(font)
            spin.setToolTip("%s uses the common radius - type a value to give it its own" % row.name
                            if common else "%s has its own radius" % row.name)
            reset.setEnabled(not common)
            spin.setEnabled(not row.broken)
            item = self.table.item(position, COL_EDGE)
            if item is not None:
                item.setText(row.label(common_shown))
                bad = row.broken or (self._refusal and ("%s (" % row.name) in self._refusal)
                item.setForeground(QtGui.QBrush(QtGui.QColor(theme.warning_ink())) if bad
                                   else self.table.palette().brush(QtGui.QPalette.ColorRole.Text))
                item.setToolTip(("This edge is no longer on %s: %s. Take the row out and pick the "
                                 "edge again." % (getattr(self.base, "Label", "the base"), row.note))
                                if row.broken else row.label(common_shown))

    def _row_height(self):
        height = adaptive.px(ROW_HEIGHT)
        grid = 1 if self.table.showGrid() else 0
        for spin, reset, remove in self._rows.values():
            try:
                for widget in (spin, reset, remove):
                    widget.ensurePolished()
                    height = max(height, widget.minimumSizeHint().height() + grid)
            except RuntimeError:
                continue
        return height

    def _fit_table(self, again=True):
        if again:
            QtCore.QTimer.singleShot(0, self._fit_table_again)
        shown = max(1, min(len(self.items), VISIBLE_ROWS))
        row = self._row_height()
        vertical = self.table.verticalHeader()
        if vertical.defaultSectionSize() != row:
            vertical.setDefaultSectionSize(row)
        for position in range(self.table.rowCount()):
            if self.table.rowHeight(position) != row:
                self.table.setRowHeight(position, row)
        if self.table.rowCount():
            self.table.resizeColumnToContents(COL_ACTIONS)
            self.table.resizeColumnToContents(COL_RADIUS)
        height = self.table.horizontalHeader().sizeHint().height() + shown * row + 4
        if not again and self.table.isVisible() and self.table.viewport().height() > 0:
            overhead = self.table.height() - self.table.viewport().height()
            height = overhead + shown * row
        self.table.setMinimumHeight(height)

        adaptive.cap_height(self.table, height)

    def _fit_table_again(self):
        try:
            self._fit_table(again=False)
        except RuntimeError:
            pass

    def edge_radii(self):
        common = self._common_value()
        out = []
        for row in self.items:
            if row.broken:
                continue
            try:
                index = fillet_feature.edge_index(row.name)
            except ValueError:
                continue
            out.append((index, common if row.radius is None else row.radius))
        return out

    def schedule_preview(self, *args):
        if self._finished or self._applying:
            return
        try:
            self._ghost_timer.start()
        except Exception:
            self.update_preview()
            return
        self.quick_soon()

    def exact_soon(self):
        if self._finished or self._applying:
            return
        QtCore.QTimer.singleShot(0, self._exact_now)

    def _exact_now(self):
        try:
            if self._finished or self._applying or not self._ghost_timer.isActive():
                return
        except RuntimeError:
            return
        self.update_preview()

    def quick_soon(self):
        if self._finished or self.quick is None:
            return
        try:
            self._quick_timer.start()
        except (AttributeError, RuntimeError):
            pass

    def _known_refusal(self, shape, edges, through):
        radii = dict(edges)
        for refused_shape, refused, refused_through in self._refused:
            if set(refused) != set(radii) or bool(refused_through) != bool(through):
                continue
            try:
                same = refused_shape.isSame(shape)
            except Exception:
                same = False
            if same and all(radii[i] >= refused[i] - SAME for i in radii):
                return True
        return False

    def _remember_refusal(self, shape, edges, through):
        self._refused.append((shape, dict(edges), bool(through)))
        del self._refused[:-16]

    def quick_hide(self):
        if self.quick is not None:
            self.quick.hide()

    def quick_update(self):
        if self._finished or self._applying or self.quick is None:
            return
        started = time.perf_counter()
        inputs = self._preview_inputs()
        view = self.ghost.target_view() if inputs is not None else None
        if inputs is None or view is None:
            self.quick_hide()
            return
        shape, edges, key = inputs
        if key == self._exact_key:
            self.quick_hide()
            self.ghost.set_hidden(False)
            return
        from hybriddesign.gui import fillet_quick
        try:
            done = self.quick.show(view, self.view_frame(view), self._world(), shape, edges,
                                   refused=self._known_refusal(shape, edges, key[2]),
                                   through=bool(key[2]) and self._holes_known(key),
                                   deadline=started + fillet_quick.SLICE_MS / 1000.0)
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet: no quick ghost (%s)\n" % exc)
            self.quick_hide()
            return
        self.ghost.set_hidden(True)
        if not done:
            self._quick_timer.start()
        ms = (time.perf_counter() - started) * 1000.0
        self.quick_ms = ms
        self.quick_costs.append(ms)
        self._since_exact.append(ms)
        try:
            from hybriddesign.gui import responsiveness as rs
            tool = getattr(self, "_response_tool", None)
            if tool and rs.owed(tool) and not rs.updating():
                rs.settle(tool, "quick")
        except Exception:
            pass

    def _exact_drawn(self, started):
        inputs = self._preview_inputs()
        self._exact_key = inputs[2] if inputs is not None else None
        if (inputs is not None and self._refusal and not self._refusal.startswith(PREVIEW_FAILED)):
            self._remember_refusal(inputs[0], inputs[1], inputs[2][2])
        self.quick_hide()
        worker, self._worker_ms = self._worker_ms, None
        ms = worker if worker is not None else (time.perf_counter() - started) * 1000.0
        self.exact_ms = ms
        try:
            from hybriddesign.gui import responsiveness as rs
            tool = getattr(self, "_response_tool", None)
            if tool and inputs is not None:
                rs.record(tool, "exact", ms)
        except Exception:
            pass
        quick, self._since_exact = self._since_exact, []
        if quick and inputs is not None:
            ordered = sorted(quick)
            App.Console.PrintLog("[HD] fillet preview: %d quick ghost%s (median %.1f ms, max %.1f ms), the kernel's "
                                 "%s %.0f ms%s\n" % (len(quick), "" if len(quick) == 1 else "s",
                                                      ordered[len(ordered) // 2], ordered[-1],
                                                      "ghost" if not self._refusal else "answer", ms,
                                                      " (the preview worker)" if worker is not None else ""))

    def _preview_inputs(self):
        shape = self._base_shape()
        edges = self.edge_radii()
        if shape is None or not edges or any(r <= 0 for _i, r in edges):
            return None
        return shape, edges, (self.base.Name, tuple(sorted(edges)), self.through_on())

    def preview_parts(self, background=False):
        inputs = self._preview_inputs()
        if inputs is None:
            self._refusal = ""
            return []
        shape, edges, key = inputs
        prepared = self._preview_source.cached(key)
        if prepared is None and background:
            if self._background.pending(key, shape):
                return PENDING
            if self._background.wanted(shape, edges) and self._background.start(key, shape, edges):
                return PENDING

        through = self.through_on()

        def make():
            from hybriddesign.ops import fillet_ghost
            result, why = fillet_feature.try_build(shape, edges, through=through, chamfer=self.chamfer)
            if through:
                from hybriddesign.ops import fillet_through
                self._rounded[key] = fillet_through.outcome()
            if result is None:
                return (None, why)
            return (fillet_ghost.differences(result, shape, edges), "")

        if prepared is None:
            self._background.cancel()
            started = time.perf_counter()
            prepared = self._preview_source.get(key, make)
            self.preview_ms = (time.perf_counter() - started) * 1000.0
        return self._parts_of(prepared, shape, edges)

    def _parts_of(self, prepared, shape, edges):
        if prepared is None:
            return None
        _token, result = prepared
        parts, why = result[0], result[1]
        keys = result[2] if len(result) > 2 else {}
        if parts is None:
            self._refusal = fillet_feature.refusal_text(shape, edges, why, self.base, chamfer=self.chamfer)
            return []
        self._refusal = ""
        join, cut = parts
        return [(keys.get(op), s, [self._world()], op)
                for s, op in ((join, "join"), (cut, "cut")) if s is not None]

    def background_done(self, key, shape, prepared, elapsed_ms, timings):
        if self._finished or self._applying:
            return
        inputs = self._preview_inputs()
        try:
            current = inputs is not None and inputs[2] == key and inputs[0].isSame(shape)
        except Exception:
            current = False
        if not current:
            self.schedule_preview()
            return
        self.preview_ms = elapsed_ms
        self._worker_ms = elapsed_ms
        self.background_timings = dict(timings or {})
        if self.through_on() and isinstance(self.background_timings.get("through"), dict):
            self._rounded[key] = dict(self.background_timings["through"])
        self._preview_source.get(key, lambda: prepared)
        self.update_preview()
        self.refresh_status()

    def background_failed(self):
        if not self._finished and not self._applying:
            self.update_preview()

    def _show_pending(self, shape, edges):
        try:
            all_edges = shape.Edges
            picked = [all_edges[index - 1] for index, _radius in edges if 0 < index <= len(all_edges)]
            if picked:
                self.ghost.show_instances([(None, Part.Compound(picked), [self._world()], "cut")])
                return
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet: the edges could not be drawn while the ghost is built: %s\n" % exc)
        self.ghost.clear()

    def _world(self):
        from hybriddesign.ops import geometry
        try:
            world = geometry.global_placement(self.base)
            local = App.Placement(self.base.Shape.Placement)
            return world.multiply(local.inverse())
        except Exception:
            return App.Placement()

    def update_preview(self):
        self._ghost_timer.stop()
        if self._applying:
            return
        if self._finished:
            self.ghost.clear()
            return

        self.handle_soon()
        started = time.perf_counter()
        before = self._refusal
        try:
            parts = self.preview_parts(background=True)
        except Exception as exc:
            parts = []
            self._refusal = "%s: %s. Reopen the panel or select another edge." % (PREVIEW_FAILED, exc)
        if parts is PENDING:
            inputs = self._preview_inputs()
            if inputs is not None:
                self._show_pending(inputs[0], inputs[1])

            self._exact_key = None
            self._refusal = ""
            self._paint_rows()
            self.refresh_status()
            self._sync_highlight()
            return
        if parts:
            self.ghost.show_instances(parts)
        else:
            self.ghost.clear()
        self._exact_drawn(started)
        self._plan_at_rest()
        if self._refusal != before:
            self._paint_rows()
            self.refresh_status()
        elif self.through_text() != self._through_said:
            self.refresh_status()

        self._sync_highlight()

    def handle_row(self):
        position = self.selected_row_index()
        if position is not None and 0 <= position < len(self.items):
            row = self.items[position]
            return None if row.broken else row
        for row in self.items:
            if not row.broken:
                return row
        return None

    @staticmethod
    def edge_frame(shape, name):
        edge = shape.Edges[fillet_feature.edge_index(name) - 1]
        try:
            middle = edge.valueAt(edge.getParameterByLength(edge.Length / 2.0))
        except Exception:
            middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        faces = shape.ancestorsOfType(edge, Part.Face)
        if len(faces) != 2 or faces[0].isSame(faces[1]):
            return None
        total = App.Vector()
        for face in faces:
            u, v = face.Surface.parameter(middle)
            normal = App.Vector(face.normalAt(u, v))
            if normal.Length < 1e-12:
                return None
            total = total + normal * (1.0 / normal.Length)
        if total.Length < 1e-9:
            return None
        return App.Vector(middle), total * (1.0 / total.Length)

    def handle_place(self, row):
        shape = self._base_shape()
        if shape is None or row is None or not row.name:
            return None
        key = (self.base.Name, row.name)
        cached = self._handle_cache
        hit = False
        if cached is not None and cached[0] == key:
            try:
                hit = cached[1].isSame(shape)
            except Exception:
                hit = False
        if hit:
            local = cached[2]
        else:
            try:
                local = self.edge_frame(shape, row.name)
            except Exception as exc:
                App.Console.PrintLog("[HD] fillet: no radius handle on %s (%s)\n" % (row.name, exc))
                local = None
            self._handle_cache = (key, shape, local)
        if local is None:
            return None
        world = self._world()
        return world.multVec(local[0]), world.Rotation.multVec(local[1])

    def value_label(self):
        return "Distance" if self.chamfer else "Radius"

    def _row_radius(self, row):
        return self._common_value() if row.radius is None else float(row.radius)

    def handle_spec(self):
        row = self.handle_row()
        found = self.handle_place(row) if row is not None else None
        if found is None:
            return None
        from hybriddesign.gui import draggers
        origin, axis = found
        return draggers.Spec(HANDLE_KEY, draggers.ARROW, origin, axis,
                             lambda r=row: self._row_radius(r), lambda value, r=row: self.drag_radius(r, value),
                             color=HANDLE_COLOR, unit="mm", low=MIN_DRAG_RADIUS,
                             on_start=lambda r=row: self._handle_grabbed(r), on_end=self.handle_released,
                             label=(self.value_label() if row.radius is None
                                    else "%s of %s" % (self.value_label(), row.name)))

    def handle_released(self):
        if self._finished or self._applying:
            return
        self.flush()
        self.exact_soon()

    def _handle_grabbed(self, row):
        self._drag_rows = (row, [row] if row.radius is None else self._same_chain(row))

    def drag_radius(self, row, value):
        if self._finished or self._applying or not any(r is row for r in self.items):
            return
        value = max(float(value), MIN_DRAG_RADIUS)
        if row.radius is None:
            self.radius.hd_set(value)
        else:
            grabbed = self._drag_rows
            rows = grabbed[1] if grabbed is not None and grabbed[0] is row else self._same_chain(row)
            for other in rows:
                if any(r is other for r in self.items):
                    other.radius = value
            self._paint_rows()
            self.refresh_status()
        self.schedule_preview()

    def handle_soon(self):
        if self._finished:
            return
        try:
            self._handle_timer.start()
        except (AttributeError, RuntimeError):
            pass

    def handle_follow(self):
        if self._finished:
            return
        handle = self.radius_handle
        if handle is not None and handle.dragging:
            return
        try:
            spec = self.handle_spec()
            view = self.ghost.target_view() if spec is not None else None
            if spec is None or view is None:
                self.handle_hide()
                return
            from hybriddesign.gui import draggers
            if handle is None:
                handle = self.radius_handle = draggers.Manipulator(HANDLE_NAME, tag="fillet radius")
            handle.place(view, [spec], frame=self.view_frame(view))
        except Exception as exc:
            App.Console.PrintLog("[HD] the fillet radius handle was not placed: %s\n" % exc)
            self.handle_hide()

    def handle_hide(self):
        if self.radius_handle is not None:
            self.radius_handle.clear()

    def handle_close(self):
        handle = self.radius_handle
        if handle is not None:
            try:
                handle.close()
            except Exception as exc:
                App.Console.PrintLog("[HD] the fillet radius handle was not closed: %s\n" % exc)
        self._drag_rows = None

    def validate(self):
        ask = "Select the edges to %s" % ("chamfer" if self.chamfer else "round")
        if self.base is None or self._base_shape() is None:
            return self._notes[0] if self._notes else ask
        if not self.items:
            return ask
        if self._common_value() <= 0:
            return "The %s must be greater than zero" % ("chamfer size" if self.chamfer else "fillet radius")
        lost = [row for row in self.items if row.broken]
        if lost:
            return ("%d row%s no longer name%s an edge of %s - take %s out and pick the edge again"
                    % (len(lost), "" if len(lost) == 1 else "s", "s" if len(lost) == 1 else "",
                       getattr(self.base, "Label", "the base"),
                       "it" if len(lost) == 1 else "them"))
        for row in self.items:
            if row.radius is not None and row.radius <= 0:
                return "%s: the %s must be greater than zero" % (row.name, "size" if self.chamfer else "radius")
        return (self.broken_base(context.body_of(self.base)) if self.feature is None else "") or self._refusal

    def refresh_status(self, *args):
        missing = self.refresh_ok()
        if self._finished:
            return
        if not missing and self._background.pending():
            self.set_status(fillet_background.pending_text(self._background.count, self.chamfer), error=False)
            return
        if missing:
            refused = bool(self._refusal) and missing == self._refusal and not self._refusal.startswith(PREVIEW_FAILED)
            self.set_status(missing, error=bool(self._refusal) or
                            any(row.broken for row in self.items), report=not refused)
            return
        own = sum(1 for row in self.items if row.radius is not None)
        count = len(self.items)
        value = "distance" if self.chamfer else "radius"
        text = "%d edge%s: %d on the common %s" % (count, "" if count == 1 else "s", count - own, value)
        if own:
            text += ", %d with a %s of %s own" % (own, value, "its" if own == 1 else "their")
        through = self.through_text()
        self._through_said = through
        if through:
            text += ". " + through[0].upper() + through[1:]
        if self._notice:
            text += ". " + self._notice
        if self._notes:
            text += ". " + "; ".join(self._notes)

        self.set_status(text + ".", error=bool(self._notes), report=False)

    def through_text(self):
        inputs = self._preview_inputs()
        if inputs is None or self.chamfer:
            return ""
        _shape, edges, key = inputs
        stem = self._through_stem(key)
        known = None
        if self.through_on():
            done = self._rounded.get(key)
            if done is not None:
                known = ""
                if done.get("state") == "through":
                    known = done.get("note", "")
                elif done.get("state") == "fallback":
                    known = ("could not round through the holes (%s), so the fillet runs round them"
                             % done.get("why", "refused"))
        else:
            count = self._through_plans.get(self._plan_key(edges))
            if count is not None:
                known = ("the fillet runs round %d hole%s in its way - tick Round through holes to cut %s through it"
                         % (count, "" if count == 1 else "s", "it" if count == 1 else "them")) if count else ""
        if known is None:
            last = self._through_last
            return last[1] if last is not None and last[0] == stem else ""
        self._through_last = (stem, known)
        return known

    @staticmethod
    def _through_stem(key):
        return (key[0], tuple(index for index, _radius in key[1]), key[2])

    def _plan_key(self, edges):
        return (getattr(self.base, "Name", ""), tuple(sorted(edges)))

    def _holes_known(self, key):
        stem = self._through_stem(key)
        fallback = False
        for other, done in self._rounded.items():
            if self._through_stem(other) != stem:
                continue
            if done.get("state") == "through" and done.get("holes", 1):
                return True
            fallback = fallback or done.get("state") == "fallback"
        if fallback:
            return False
        name, indices = stem[0], stem[1]
        return any(count and plan[0] == name and tuple(i for i, _r in plan[1]) == indices
                   for plan, count in self._through_plans.items())

    def holes_in_way(self, shape, edges):
        key = self._plan_key(edges)
        count = self._through_plans.get(key)
        if count is None:
            from hybriddesign.ops import fillet_through
            started = time.perf_counter()
            try:
                count = len(fillet_through.plan(shape, edges).features)
            except Exception as exc:
                App.Console.PrintLog("[HD] fillet: holes in the fillet's way not read: %s\n" % exc)
                count = 0
            self.plan_ms = (time.perf_counter() - started) * 1000.0
            self._through_plans[key] = count
        return count

    def _plan_at_rest(self):
        if self.through_on() or self._refusal or self.chamfer:
            return
        inputs = self._preview_inputs()
        if inputs is not None:
            self.holes_in_way(inputs[0], inputs[1])

    def selection_changed(self):
        self.refresh_status()

    def show(self):
        super().show()
        self._close_with_document()

        try:
            from hybriddesign.gui import undo_gate
            undo_gate.hold_for_panel(self.reject)
        except Exception as exc:
            App.Console.PrintLog("[HD] the Fillet panel could not hold Undo: %s\n" % exc)

    def _close_with_document(self):
        try:
            dialog = Gui.Control.activeTaskDialog()
            dialog.setDocumentName(self.doc.Name)
            dialog.setAutoCloseOnTransactionChange(True)
            dialog.setAutoCloseOnDeletedDocument(True)
        except Exception as exc:
            App.Console.PrintLog("[HD] the Fillet panel will not close with its document: %s\n" % exc)

    def autoClosedOnTransactionChange(self):
        App.Console.PrintMessage("[HD] Fillet panel closed: an undo or redo changed %s\n" % self.doc.Label)

    def autoClosedOnDeletedDocument(self):
        App.Console.PrintLog("[HD] Fillet panel closed with its document\n")

    def apply(self):
        self.flush()

        try:
            self._build_check()
        except Exception as exc:
            raise HDError("%s build check failed: %s" % (self.title, exc),
                          "Reopen the panel or select another edge") from exc
        problem = self.validate()
        if problem:
            raise HDError(problem)
        if self.feature is None and self.body is not None and self.body.Tip is not self.base:
            raise HDError("%s has changed under the panel" % self.body.Label,
                          "Close the %s panel and pick the edges again" % self.title)
        names = [row.name for row in self.items]
        radii = [0.0 if row.radius is None else float(row.radius) for row in self.items]
        common = self._common_value()
        if self.feature is None:
            self.feature = fillet.create(self.body, [], common, recompute=False, chamfer=self.chamfer,
                                         name="Chamfer" if self.chamfer else "Fillet")
            try:
                from hybriddesign.gui import fillet_view
                fillet_view.attach(self.feature)
            except Exception as exc:
                App.Console.PrintLog("[HD] fillet view provider: %s\n" % exc)
        elif self._shown is not None:
            visibility.put_back(self.feature, self._shown)
        self.open_step()
        self.write(names, radii, common)
        self._rolled_back = False
        try:
            if self._shown is None:
                if self.base is not None and self.body is not None and self.body.Tip is self.feature:
                    self.base.Visibility = False
                self.feature.Visibility = True
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet visibility: %s\n" % exc)
        self.doc.recompute()
        problem = fillet_feature.error(self.feature)
        if problem:
            raise HDError(problem)
        self.made = self.feature

    def _build_check(self):
        inputs = self._preview_inputs()
        if inputs is None:
            self._refusal = ""
            return
        shape, edges, key = inputs
        if self._preview_source.cached(key) is not None:
            self.preview_parts()
            return
        self._background.cancel()
        result, why = fillet_feature.try_build(shape, edges, through=self.through_on(), chamfer=self.chamfer)
        if self.through_on():
            from hybriddesign.ops import fillet_through
            self._rounded[key] = fillet_through.outcome()
        self._refusal = ("" if result is not None
                         else fillet_feature.refusal_text(shape, edges, why, self.base, chamfer=self.chamfer))

    def cleanup(self):
        for timer in ("_timer", "_ghost_timer", "_handle_timer", "_quick_timer"):
            try:
                getattr(self, timer).stop()
            except Exception:
                pass
        self.handle_close()
        try:
            if self.quick is not None:
                self.quick.close()
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet: the quick ghost was not taken away (%s)\n" % exc)
        try:
            self._background.cancel()
        except Exception:
            pass
        try:
            self._preview_source.close()
        except Exception:
            pass
        try:
            self.ghost.clear(forget=True)
        except Exception:
            pass
        self._drop_highlight()

        QtCore.QTimer.singleShot(0, self._show_feature)
        try:
            from hybriddesign.gui import undo_gate
            undo_gate.release_panel()
        except Exception as exc:
            App.Console.PrintLog("[HD] the Fillet panel could not give Undo back: %s\n" % exc)

    def _show_feature(self):
        if not self._rolled_back:
            return
        self._rolled_back = False
        if self.feature is not None:
            visibility.put_back(self.feature, self._shown)


class ChamferPanel(FilletPanel):
    title = "Chamfer"
    chamfer = True

    def build(self, form):
        super().build(form)
        try:
            label = form.labelForField(self.radius)
            if label is not None:
                label.setText("Distance")
        except Exception as exc:
            App.Console.PrintLog("[HD] chamfer: the Distance label not set (%s)\n" % exc)
        self.radius.setToolTip("Common distance: every edge without a distance of its own is chamfered by it, the "
                               "same along both of its faces")
        self.table.setHorizontalHeaderLabels(["Edge", "Distance", ""])
        self.table.setToolTip("Type a distance next to an edge to give it its own; "
                              "↺ puts it back on the common distance, × takes the edge out")
        self.through.blockSignals(True)
        try:
            self.through.setChecked(False)
        finally:
            self.through.blockSignals(False)
        for widget in (self.through, self.into):
            widget.setVisible(False)
        self.edges.clear_button.setToolTip("Remove every edge from the chamfer")


def open(ctx, feature=None):
    FilletPanel(ctx, feature).show()
