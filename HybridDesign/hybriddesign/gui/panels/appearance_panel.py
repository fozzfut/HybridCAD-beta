# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The pastel swatch palette, and the three ways to put a colour on a part."""
from hybriddesign.gui import qtclass
import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign import log, palette
from hybriddesign.ops import appearance, context
from hybriddesign.gui.panels.base import BasePanel

SWATCH_MIME = "application/x-hybriddesign-swatch"


SWATCH = 44
SWATCH_INSET = 6
SWATCH_RATIOS = (1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0)
COLUMNS = 6
TREE_CLASS = "Gui::TreeWidget"


def object_under_cursor(global_pos):
    from hybriddesign.gui import viewhook
    view = viewhook.active_view()
    if view is None:
        return None
    try:
        widget = viewhook.graphics_view(view)
        local = widget.mapFromGlobal(global_pos)
        info = view.getObjectInfo((int(local.x()), int(widget.height() - local.y())))
    except Exception as exc:
        log("appearance: the 3D view could not be asked what is under the cursor: %s" % exc)
        return None
    if not info:
        return None

    parent, sub = info.get("ParentObject"), info.get("SubName")
    if parent is not None and sub:
        try:
            from hybriddesign.gui import selection
            return picked_target(selection.pick_of(parent, sub), parent.Document)
        except Exception as exc:
            log("appearance: the path under the cursor was not resolved (%s): %s" % (sub, exc))
    doc_name, obj_name = info.get("Document"), info.get("Object")
    if not doc_name or not obj_name:
        return None
    try:
        return App.getDocument(doc_name).getObject(obj_name)
    except Exception:
        return None


def picked_target(pick, view_doc):
    from hybriddesign.gui import linked
    occurrence = linked.occurrence(pick, view_doc)
    if occurrence is None:
        return pick.owner

    body = linked.body_of_pick(pick)
    if body is None:
        try:
            shown = pick.owner.getLinkedObject(True) if pick.owner.TypeId == "App::Link" else None
            body = shown if getattr(shown, "TypeId", "") == appearance.BODY_TYPE else None
        except Exception:
            body = None
    if body is not None:
        rest = _below(pick, occurrence)
        target = appearance.element_target(occurrence, rest, body) if rest is not None else None
        if target is not None:
            return target
    return occurrence


def _below(pick, occurrence):
    from hybriddesign.gui import linked
    path = linked.clean_path(pick.path or "")
    parts = path.split(".")
    for k in range(1, len(parts)):
        try:
            obj = pick.root.getSubObject(".".join(parts[:k]) + ".", retType=1)
        except Exception:
            obj = None
        if obj is occurrence:
            return ".".join(parts[k:])
    return None


def trees():
    mw = Gui.getMainWindow()
    if mw is None:
        return []
    return [w for w in mw.findChildren(QtWidgets.QTreeWidget)
            if qtclass.class_name(w) == TREE_CLASS]


def _labels_up(item):
    labels = []
    node = item
    while node is not None and len(labels) < 64:
        labels.insert(0, node.text(0))
        node = node.parent()
    return labels


def _children(current):
    pool = list(getattr(current, "Group", None) or [])
    if not pool:
        pool = [o for o in current.Document.Objects
                if o.getParentGeoFeatureGroup() is current or o.getParentGroup() is current]
    return pool


def path_for_item(item):
    labels = _labels_up(item)
    if not labels:
        return None, []
    doc = None
    for candidate in App.listDocuments().values():
        if candidate.Label == labels[0] or candidate.Name == labels[0]:
            doc = candidate
            break
    if doc is None:
        return None, []
    chain, pool = [], context.top_objects(doc)
    for label in labels[1:]:
        found = [o for o in pool if o.Label == label]
        if len(found) != 1:
            return None, []
        current = found[0]
        chain.append(current)
        pool = _children(current)
    return doc, chain


def object_for_item(item):
    _doc, chain = path_for_item(item)
    return chain[-1] if chain else None


def target_for_item(item):
    doc, chain = path_for_item(item)
    if not chain:
        return None
    from hybriddesign.gui import selection
    root = chain[0]
    path = "".join(o.Name + "." for o in chain[1:])
    return picked_target(selection.Pick(root, chain[-1], "", path), doc)


def object_for_tree_point(tree, global_pos):
    try:
        item = tree.itemAt(tree.viewport().mapFromGlobal(global_pos))
    except Exception:
        return None
    return target_for_item(item) if item is not None else None


class SwatchButton(QtWidgets.QToolButton):
    def __init__(self, index, panel):
        super().__init__()
        self.index = index
        self.panel = panel
        self._press = None
        self.setFixedSize(SWATCH, SWATCH)
        self.setAutoRaise(True)
        self.retheme()
        self.clicked.connect(self._clicked)

    @property
    def name(self):
        return palette.names()[self.index]

    @property
    def rgb(self):
        return palette.colour(self.index, self.panel.dark())

    def retheme(self):
        self.setToolTip("%s %s - click to colour the selection, or drag it onto a part, "
                        "in the 3D view or in the tree" % (self.name, palette.hex_of(self.rgb)))
        self.setAccessibleName(self.name)

        art = QtGui.QIcon()
        for ratio in sorted(set(SWATCH_RATIOS) | {round(self.devicePixelRatioF(), 2)}):
            art.addPixmap(self._pixmap(ratio=ratio))
        self.setIcon(art)
        self.setIconSize(QtCore.QSize(SWATCH - SWATCH_INSET, SWATCH - SWATCH_INSET))

    def _pixmap(self, side=None, ratio=1.0):
        side = side or (SWATCH - SWATCH_INSET)
        image = QtGui.QPixmap(int(round(side * ratio)), int(round(side * ratio)))
        image.setDevicePixelRatio(ratio)
        image.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(image)
        try:
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            colour = QtGui.QColor.fromRgbF(*self.rgb)
            painter.setBrush(QtGui.QBrush(colour))

            painter.setPen(QtGui.QPen(colour.darker(140), 1))
            painter.drawRoundedRect(0, 0, side - 1, side - 1, 4, 4)
        finally:
            painter.end()
        return image

    def _clicked(self):
        self.panel.apply_to_selection(self.index)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press is None or not (event.buttons() & QtCore.Qt.MouseButton.LeftButton):
            return super().mouseMoveEvent(event)
        moved = (event.pos() - self._press).manhattanLength()
        if moved < QtWidgets.QApplication.startDragDistance():
            return super().mouseMoveEvent(event)
        self._press = None
        data = QtCore.QMimeData()
        data.setData(SWATCH_MIME, QtCore.QByteArray(self.name.encode("utf-8")))
        drag = QtGui.QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self._pixmap(SWATCH))
        self.panel.dragging(self)
        try:
            run = getattr(drag, "exec", None) or getattr(drag, "exec_")
            run(QtCore.Qt.DropAction.CopyAction)
        finally:
            self.panel.dragging(None)

    def mouseReleaseEvent(self, event):
        self._press = None
        super().mouseReleaseEvent(event)


class DropCatcher(QtCore.QObject):
    def __init__(self, widget, resolve, panel):
        super().__init__(widget)
        self.widget = widget
        self.resolve = resolve
        self.panel = panel
        self._accepted_drops = widget.acceptDrops()
        if not self._accepted_drops:
            widget.setAcceptDrops(True)
        widget.installEventFilter(self)

    def detach(self):
        try:
            self.widget.removeEventFilter(self)
            if not self._accepted_drops:
                self.widget.setAcceptDrops(False)
        except Exception:
            pass

    @staticmethod
    def _name(event):
        data = event.mimeData()
        if data is None or not data.hasFormat(SWATCH_MIME):
            return None
        return bytes(data.data(SWATCH_MIME)).decode("utf-8")

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind not in (QtCore.QEvent.Type.DragEnter, QtCore.QEvent.Type.DragMove,
                        QtCore.QEvent.Type.Drop):
            return False
        name = self._name(event)
        if name is None:
            return False
        if kind in (QtCore.QEvent.Type.DragEnter, QtCore.QEvent.Type.DragMove):
            event.acceptProposedAction()
            return True
        try:
            target = self.resolve(self.widget, self._global(self.widget, event))
            self.panel.dropped(name, target)
        except Exception as exc:
            log("appearance: a dropped swatch could not be applied: %s" % exc)
        event.acceptProposedAction()
        return True

    @staticmethod
    def _global(widget, event):
        position = event.position() if hasattr(event, "position") else event.pos()
        local = position.toPoint() if hasattr(position, "toPoint") else position
        return widget.mapToGlobal(local)


class AppearancePanel(BasePanel):
    title = "Appearance"
    icon_name = "HD_Appearance"

    def build(self, form):
        self._catchers = []
        self._dragging = None
        self._dark = None
        grid_holder = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(grid_holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        self.swatches = []
        for index in range(len(palette.names())):
            button = SwatchButton(index, self)
            self.swatches.append(button)
            grid.addWidget(button, index // COLUMNS, index % COLUMNS)
        grid.setColumnStretch(COLUMNS, 1)
        form.addRow("Colour", grid_holder)
        self.clear = QtWidgets.QPushButton("No colour")
        self.clear.setToolTip("Put the selection back to the colour a part wears before anybody "
                              "colours it (FreeCAD's own default shape colour)")
        self.clear.clicked.connect(self.clear_selection_colour)
        form.addRow("", self.clear)
        self.per_face = QtWidgets.QPushButton("Face colours...")
        self.per_face.setToolTip("FreeCAD's own per-face colour dialog, for the one face a "
                                 "palette swatch cannot express")
        self.per_face.clicked.connect(self.open_stock_dialog)
        form.addRow("", self.per_face)
        self._attach_catchers()
        self.refresh_status()

    def _attach_catchers(self):
        from hybriddesign.gui import viewhook
        view = viewhook.active_view()
        if view is not None:
            try:
                widget = viewhook.graphics_view(view)
                self._catchers.append(DropCatcher(widget, self._resolve_view, self))
            except Exception as exc:
                log("appearance: the 3D view takes no drops: %s" % exc)
        for tree in trees():
            try:
                self._catchers.append(DropCatcher(tree.viewport(), self._resolve_tree, self))
            except Exception as exc:
                log("appearance: the tree takes no drops: %s" % exc)

    @staticmethod
    def _resolve_view(_widget, global_pos):
        return object_under_cursor(global_pos)

    @staticmethod
    def _resolve_tree(viewport, global_pos):
        return object_for_tree_point(viewport.parent(), global_pos)

    def dark(self):
        if self._dark is not None:
            return self._dark
        try:
            from hybriddesign.gui import theme
            return bool(theme.is_dark())
        except Exception:
            return False

    def retheme(self, dark=None):
        if dark is not None:
            self._dark = bool(dark)
        changed = super().retheme(dark)
        for button in getattr(self, "swatches", ()):
            try:
                button.retheme()
            except RuntimeError:
                continue
        return changed

    def dragging(self, button):
        self._dragging = button
        if button is not None:
            self.set_status("Drop %s on a part in the 3D view, or on its row in the tree."
                            % button.name)
        else:
            self.refresh_status()

    def _timed_apply(self, step, *args):
        from hybriddesign.gui import responsiveness
        t0, since = responsiveness.now(), responsiveness.marks()
        try:
            return step(*args)
        finally:
            responsiveness.until_idle(self.response_tool(), "apply", t0, since)

    def dropped(self, name, target):
        return self._timed_apply(self._dropped, name, target)

    def _dropped(self, name, target):
        if target is None:
            self.set_status("Nothing under the cursor to colour: drop the swatch on a part.",
                            error=True)
            return
        names = list(palette.names())
        self._paint([target], names.index(name) if name in names else None)

    def picked_objects(self):
        from hybriddesign.gui import selection
        picked = []
        for pick in selection.picks(self.doc):
            target = picked_target(pick, self.doc)
            if target is not None and all(target is not o for o in picked):
                picked.append(target)
        return picked

    def apply_to_selection(self, index):
        return self._timed_apply(self._apply_to_selection, index)

    def _apply_to_selection(self, index):
        picked = self.picked_objects()
        if not picked:
            self.set_status("Select a part first, or drag %s onto one."
                            % palette.names()[index], error=True)
            return
        self._paint(picked, index)

    def _transaction(self, name, objects):
        from hybriddesign.gui import context_gui
        docs = []
        for obj in objects:
            if all(obj.Document is not d for d in docs):
                docs.append(obj.Document)
        first = docs[0] if docs else self.doc
        tx = context_gui.Transaction(first, name, view_doc=self.doc if first is not self.doc else None)
        tx.begin()
        for other in docs[1:]:
            tx.include(other)
        return tx

    def _paint(self, objects, index):
        if index is None:
            return
        name = palette.names()[index]
        bodies = appearance.targets(objects)
        if not bodies:
            self.set_status("%s is not a part that can take a colour"
                            % ", ".join(getattr(o, "Label", "?") for o in objects), error=True)
            return
        tx = self._transaction("Colour %s" % name, bodies)
        try:
            painted = appearance.paint(bodies, palette.colour(index, self.dark()))
        except Exception:
            tx.abort()
            raise
        tx.commit(recompute=False)
        if not painted:
            self.set_status("Nothing took the colour.", error=True)
            return
        self.set_status("%s is now %s." % (", ".join(b.Label for b in painted), name))

    def clear_selection_colour(self):
        picked = self.picked_objects()
        if not picked:
            self.set_status("Select a part first, then press No colour.", error=True)
            return
        bodies = appearance.targets(picked)
        if not bodies:
            self.set_status("Nothing selected that can take a colour.", error=True)
            return
        tx = self._transaction("Clear colour", bodies)
        try:
            cleared = appearance.reset(bodies)
        except Exception:
            tx.abort()
            raise
        tx.commit(recompute=False)
        if cleared:
            self.set_status("%s has no colour of its own now."
                            % ", ".join(b.Label for b in cleared))
        else:
            self.set_status("Nothing took the change.", error=True)

    def open_stock_dialog(self):
        commands = Gui.listCommands()
        Gui.runCommand("Part_ColorPerFace" if "Part_ColorPerFace" in commands
                       else "Std_SetAppearance")

    def selection_changed(self):
        self.refresh_status()

    def addSelection(self, doc_name, obj_name, sub_name, pnt):
        if not self._finished:
            self.refresh_status()

    def removeSelection(self, *args):
        if not self._finished:
            self.refresh_status()

    def clearSelection(self, *args):
        if not self._finished:
            self.refresh_status()

    def refresh_status(self, *args):
        if self._finished:
            return
        picked = self.picked_objects()
        bodies = appearance.targets(picked)
        if not bodies:
            self.set_status("Click a swatch to colour what is selected, or drag one onto a part "
                            "in the 3D view or onto its row in the tree.")
            return
        wearing = appearance.swatch_of(bodies[0], dark=self.dark())
        text = "%s selected" % ", ".join(b.Label for b in bodies[:4])
        if len(bodies) > 4:
            text += " and %d more" % (len(bodies) - 4)
        if wearing is not None:
            text += ", wearing %s" % wearing[1]
        self.set_status(text + ". Click a swatch to colour it.")

    def validate(self):
        return ""

    def apply(self):
        pass

    def cleanup(self):
        for catcher in self._catchers:
            catcher.detach()
        self._catchers = []


def open(ctx):
    AppearancePanel(ctx).show()
