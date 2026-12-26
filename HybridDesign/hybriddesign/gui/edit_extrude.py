# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Extrude: the Extrude panel reopened on a Pad or a Pocket HybridDesign made (ops/extrude_edit.py), and Edit Hole, the Hole panel on a hole (ops/hole_edit.py)."""
import FreeCAD as App
from hybriddesign import HDError, main_thread

try:
    import FreeCADGui as Gui
except ImportError:
    Gui = None

from hybriddesign.gui.provider_object import gui_document, provider_object

STATS = {"replaced": 0, "direct": 0}
_observer = None
_new_features = None
_busy = [False]
_tree_filter = None
_filtered = []
TREE_PARAM = "User parameter:BaseApp/Preferences/TreeView"


def _log(msg):
    App.Console.PrintLog("[HD] edit extrude: %s\n" % msg)


def editor(obj):
    from hybriddesign.gui.panels import edit_of
    from hybriddesign.ops import construct, extrude_edit, hole_edit, pattern_edit, split
    return ("HD_EditExtrude" if extrude_edit.editable(obj) else "HD_EditHole" if hole_edit.editable(obj)
            else "HD_EditPattern" if pattern_edit.editable(obj) else "HD_EditSplit" if split.is_split(obj)
            else "HD_EditPlane" if construct.distance_of(obj) is not None
            else "HD_EditFeature" if edit_of.module_of(obj) is not None else None)


def selected_feature():
    from hybriddesign.gui import selection
    try:
        for sel in Gui.Selection.getSelectionEx("", 0):
            for sub in (sel.SubElementNames or ("",)):
                owner = selection.pick_of(sel.Object, sub).owner
                if editor(owner) is not None:
                    return owner
    except Exception:
        return None
    return None


def run(ctx):
    from hybriddesign.gui.panels import extrude_edit_panel
    return _run(ctx, "HD_EditExtrude", extrude_edit_panel, "Select an Extrude to edit",
                "Pick it in the tree; one up to a face or along a direction of its own opens with a double click")


def run_hole(ctx):
    from hybriddesign.gui.panels import hole_edit_panel
    return _run(ctx, "HD_EditHole", hole_edit_panel, "Select a hole to edit",
                "Pick it in the tree; one with a taper or the seat of a screw standard opens with a double click")


def run_plane(ctx):
    from hybriddesign.gui.panels import plane_edit_panel
    return _run(ctx, "HD_EditPlane", plane_edit_panel, "Select an offset plane to edit",
                "Pick it in the tree; a plane of another kind opens with a double click")


def run_pattern(ctx):
    from hybriddesign.gui.panels import pattern_edit_panel
    return _run(ctx, "HD_EditPattern", pattern_edit_panel, "Select a pattern or a mirror to edit",
                "Pick it in the tree; one with gaps of several lengths opens with a double click")


def run_split(ctx):
    from hybriddesign.gui.panels import split_edit_panel
    return _run(ctx, "HD_EditSplit", split_edit_panel, "Select a split to edit",
                "Pick 'Split1' in the tree or in the Timeline of the body it stands in")


def run_feature(ctx):
    from hybriddesign.gui.panels import edit_of
    return _run(ctx, "HD_EditFeature", edit_of, "Select a Revolve, a Draft, a Combine, a Coil or a Fillet to edit",
                "Pick it in the tree; one HybridDesign has no panel for opens with a double click")


def _run(ctx, command, panel, missing, hint):
    from hybriddesign.gui.commands import PANEL
    feature = next((pick.owner for pick in ctx.get("selection") or [] if editor(pick.owner) == command), None)
    if feature is None:
        raise HDError(missing, hint)
    if feature.Document is not ctx["doc"]:
        raise HDError("%s is in %s, not in %s" % (feature.Label, feature.Document.Label, ctx["doc"].Label),
                      "Pick it in the tree of the file that shows it")
    ctx["edit_feature"] = feature
    ctx["tx"].at_ok()
    panel.open(ctx)
    return PANEL


def _cancel_stock_dialog():
    from PySide import QtWidgets
    try:
        dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "Tasks")
        for box in (dock.findChildren(QtWidgets.QDialogButtonBox) if dock is not None else []):
            button = box.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
            if button is not None and button.isVisible():
                button.click()
                return True
    except Exception as exc:
        _log("stock dialog not cancelled: %s" % exc)
    try:
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
            return True
    except Exception:
        pass
    return False


def _end_edits_of(obj):
    for name in list(App.listDocuments()):
        gdoc = gui_document(name)
        if gdoc is None:
            continue
        try:
            held = provider_object(gdoc.getInEdit())
            if held is not None and held.Document.Name == obj.Document.Name and held.Name == obj.Name:
                gdoc.resetEdit()
        except Exception:
            continue


_recent = []


def _edit_paths(obj):
    from hybriddesign.gui import selection
    out = []
    for doc_name, obj_name, sub in reversed(_recent):
        try:
            root = App.getDocument(doc_name).getObject(obj_name)
            owner = selection.pick_of(root, sub).owner if root is not None else None
        except Exception:
            owner = None
        if owner is not None and owner.Document.Name == obj.Document.Name and owner.Name == obj.Name:
            out.append((doc_name, obj_name, sub))
            break
    return out


def _edited_at(obj):
    try:
        top, path = Gui.editDocument().InEditInfo[:2]
        if (top.getSubObject(path, retType=1) if path else top) is obj:
            return [(top.Document.Name, top.Name, path)]
    except Exception as exc:
        _log("where %s is edited was not read (%s)" % (obj.Label, exc))
    return []


def _paths_to(obj):
    from hybriddesign.gui import commands, selection
    active = App.ActiveDocument
    for doc_name, obj_name, sub in commands._selection_paths() + list(reversed(_recent)):
        if active is None or doc_name != active.Name:
            continue
        try:
            root = App.getDocument(doc_name).getObject(obj_name)
            owner = selection.pick_of(root, sub).owner if root is not None else None
        except Exception:
            owner = None
        if owner is not None and owner.Document.Name == obj.Document.Name and owner.Name == obj.Name:
            return [(doc_name, obj_name, sub)]
    if obj.Document is active:
        return [(obj.Document.Name, obj.Name, "")]
    return []


class _SelectionMemory(object):
    def addSelection(self, doc_name, obj_name, sub_name, pnt):
        _recent.append((doc_name, obj_name, sub_name or ""))
        del _recent[:-8]

    def removeSelection(self, *args):
        pass

    def setSelection(self, *args):
        pass

    def clearSelection(self, *args):
        pass


_memory = None


def replace_stock_edit(obj):
    from PySide import QtCore
    from hybriddesign.gui import commands
    from hybriddesign.gui.panels import base as panels_base
    if _busy[0] or panels_base.active_panel() is not None:
        return False
    _busy[0] = True
    try:
        paths = commands._selection_paths() or _edit_paths(obj) or _edited_at(obj)
        _cancel_stock_dialog()
        QtCore.QCoreApplication.processEvents()
        _end_edits_of(obj)
        STATS["replaced"] += 1
        _log("%s opened in HD's panel instead of the stock dialog" % obj.Label)
        _open(obj, paths)
        return True
    finally:
        _busy[0] = False


def _replace(doc_name, name):
    doc = App.listDocuments().get(doc_name)
    obj = doc.getObject(name) if doc is not None else None
    if obj is not None and editor(obj) is not None:
        replace_stock_edit(obj)


def _open(obj, paths):
    Gui.Selection.clearSelection()
    for doc_name, obj_name, sub in paths:
        try:
            Gui.Selection.addSelection(doc_name, obj_name, sub)
        except Exception:
            pass
    if selected_feature() is not obj and obj.Document is App.ActiveDocument:
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(obj.Document.Name, obj.Name)
    Gui.runCommand(editor(obj))


def something_open():
    from hybriddesign.gui.panels import base
    return base.active_panel() is not None or bool(Gui.Control.activeDialog())


def say_nothing_to_set(obj):
    from hybriddesign.gui import status
    gdoc = Gui.editDocument()
    view = gdoc.getInEdit() if gdoc is not None else None
    held = provider_object(view) if view is not None else None
    if gdoc is not None and (held is None or held.Name == obj.Name and held.Document is obj.Document):
        gdoc.resetEdit()
    source = getattr(obj, "BaseFeature", None) if obj.TypeId == "PartDesign::FeatureBase" else None
    status.show("HybridDesign: %s has nothing to set%s" % (obj.Label, "" if source is None else ": it follows %s, change it "
                                                           "there" % source.Label), 8000)


def _can_edit(obj):
    try:
        return (obj is not None and not _busy[0] and editor(obj) is not None
                and not Gui.Control.activeDialog())
    except Exception:
        return False


def edit(obj):
    if not _can_edit(obj):
        return False
    paths = _paths_to(obj)
    if not paths:
        return False
    _busy[0] = True
    try:
        STATS["direct"] += 1
        _log("%s opened in HD's panel" % obj.Label)
        _open(obj, paths)
        return True
    finally:
        _busy[0] = False


def _trees():
    from PySide import QtWidgets
    from hybriddesign.gui import qtclass
    mw = Gui.getMainWindow()
    if mw is None:
        return []
    return [w for w in mw.findChildren(QtWidgets.QTreeWidget) if qtclass.class_name(w) == "Gui::TreeWidget"]


def _icons_width(tree):
    from PySide import QtWidgets
    style = tree.style()
    size = max(tree.iconSize().width(), style.pixelMetric(QtWidgets.QStyle.PM_SmallIconSize),
               App.ParamGet(TREE_PARAM).GetInt("IconSize", 0))
    width = style.pixelMetric(QtWidgets.QStyle.PM_FocusFrameHMargin) + 1 + 2 * (size + 4)
    if App.ParamGet(TREE_PARAM).GetBool("CheckBoxesSelection", False):
        width += (style.pixelMetric(QtWidgets.QStyle.PM_IndicatorWidth)
                  + style.pixelMetric(QtWidgets.QStyle.PM_LayoutHorizontalSpacing))
    return width


def _tree_row(tree, event):
    from PySide import QtCore
    if event.button() != QtCore.Qt.LeftButton or event.modifiers() != QtCore.Qt.NoModifier:
        return None
    pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
    item = tree.itemAt(pos)
    if item is None or not item.isSelected() or tree.indexAt(pos).column() != 0:
        return None
    if pos.x() < tree.visualItemRect(item).left() + _icons_width(tree):
        return None
    sels = Gui.Selection.getSelectionEx("", 0)
    if len(sels) != 1 or len(sels[0].SubElementNames or ("",)) != 1:
        return None
    if sels[0].Object.Document is not App.ActiveDocument:
        return None
    from hybriddesign.gui import selection
    path = (sels[0].SubElementNames or ("",))[0]
    obj = selection.pick_of(sels[0].Object, path).owner
    if obj is None or item.text(0) != obj.Label:
        return None
    return obj, sels[0].Object, path


def _opener(obj, root, path):
    from hybriddesign.gui import commands, linked, occurrence_only
    if Gui.Control.activeDialog():
        return None
    if obj.isDerivedFrom("Assembly::AssemblyObject"):
        if linked.in_our_workbench() and not obj.ViewObject.isInEditMode():
            return lambda: linked.assembly_activated(Gui.ActiveDocument, obj, root, path)
        return None
    source = _hidden_source(obj, root, path)
    if source is not None:
        root, path = source
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(root.Document.Name, root.Name, path)
    from hybriddesign.gui import one_place
    from hybriddesign.ops import solids
    maker = solids.maker_of(obj)
    if source is None and maker is None and obj.TypeId != "PartDesign::FeatureBase" and one_place._place(obj, root, path):
        def alone():
            from hybriddesign import HDError
            try:
                copy, there = one_place.before_edit(obj, root, path)
                Gui.Selection.clearSelection()
                Gui.Selection.addSelection(root.Document.Name, root.Name, there)
                if not edit(copy):
                    occurrence_only.edit_at(copy, root, there)
            except Exception as exc:
                commands.report_error(exc if isinstance(exc, HDError) else HDError("%s cannot be edited here: %s" % (obj.Label, exc)))
            finally:
                one_place.opened()
        return alone
    if maker is not None and _can_edit(maker):
        return lambda: edit(maker) or _log("%s: the double click came too late" % maker.Label)
    if obj.TypeId == "PartDesign::FeatureBase" and maker is None:
        return lambda: say_nothing_to_set(obj)
    if _can_edit(obj):
        return lambda: edit(obj) or _log("%s: the double click came too late" % obj.Label)
    if source is None and not occurrence_only.stock_edit_reaches_more(obj, root, path):
        return None

    def here():
        from hybriddesign import HDError
        try:
            occurrence_only.edit_at(obj, root, path)
        except HDError as exc:
            commands.report_error(exc)
    return here


def _hidden_source(obj, root, path):
    from hybriddesign.gui import linked
    if not (obj.isDerivedFrom("PartDesign::Feature") or obj.isDerivedFrom("Sketcher::SketchObject")):
        return None
    parts = linked.picked_parts(root, path)
    if not parts or not linked.hidden_at(*linked.own_place(parts[0][0])):
        return None
    body, top, prefix = parts[0]
    return None if top is root and path.startswith(prefix) else (top, prefix + obj.Name + ".")


def _drop_unused_step():
    doc, gdoc = App.ActiveDocument, Gui.ActiveDocument
    if doc is None or gdoc is None or gdoc.Document is not doc or doc.HasPendingTransaction:
        return
    if gdoc.getInEdit() is not None or Gui.Control.activeDialog():
        return
    from hybriddesign.gui import xundo
    from hybriddesign.gui.panels import base
    if base.active_panel() is None and doc.getBookedTransactionID():
        xundo.release(doc)


def _make_tree_filter():
    from PySide import QtCore

    class TreeDoubleClick(QtCore.QObject):
        def eventFilter(self, watched, event):
            try:
                if event.type() != QtCore.QEvent.MouseButtonDblClick:
                    return False
                row = _tree_row(watched.parent(), event)
                opens = _opener(*row) if row is not None else None
                if opens is None:
                    QtCore.QTimer.singleShot(0, _drop_unused_step)
                    return False
                QtCore.QTimer.singleShot(0, opens)
                return True
            except Exception as exc:
                _log("tree double click not handled (%s)" % exc)
                return False

    return TreeDoubleClick()


_being_made = set()


class _NewFeatures(object):
    def slotCreatedObject(self, obj):
        if obj.TypeId.startswith("PartDesign::") and not obj.Document.Restoring:
            if not _being_made:
                from PySide import QtCore
                QtCore.QTimer.singleShot(0, self._look)
            _being_made.add((obj.Document.Name, obj.Name))

    def _look(self):
        docs, step = App.listDocuments(), App.getActiveTransaction() is not None
        _being_made.intersection_update([key for key in _being_made
                                         if key[0] in docs and (step or docs[key[0]].HasPendingTransaction)])
        if _being_made:
            from PySide import QtCore
            QtCore.QTimer.singleShot(300, self._look)

    def _over(self, doc):
        if _being_made:
            _being_made.difference_update([key for key in _being_made if key[0] == doc.Name])

    slotCommitTransaction = slotAbortTransaction = slotDeletedDocument = _over


class _GuiObserver(object):
    def slotInEdit(self, vobj):
        try:
            obj = provider_object(vobj)
            if obj is None or _busy[0] or (obj.Document.Name, obj.Name) in _being_made or editor(obj) is None:
                return
            if obj.Document.Partial:
                return
            from PySide import QtCore

            doc_name, name = obj.Document.Name, obj.Name
            QtCore.QTimer.singleShot(0, lambda: _replace(doc_name, name))
        except Exception as exc:
            _log("edit start not handled (%s)" % exc)


def start():
    global _observer
    if Gui is None or _observer is not None:
        return
    _observer = _GuiObserver()
    main_thread.add_gui_observer(_observer)
    global _new_features
    _new_features = _NewFeatures()
    main_thread.add_app_observer(_new_features)
    global _memory
    if _memory is None:
        _memory = _SelectionMemory()
        Gui.Selection.addObserver(_memory, 0)
    global _tree_filter
    if _tree_filter is None:
        _tree_filter = _make_tree_filter()
        for tree in _trees():
            viewport = tree.viewport()
            viewport.installEventFilter(_tree_filter)
            _filtered.append(viewport)


def stop():
    global _observer
    global _memory
    if _observer is not None:
        try:
            main_thread.remove_gui_observer(_observer)
            main_thread.remove_app_observer(_new_features)
        except Exception:
            pass
        _observer = None
        _being_made.clear()
    if _memory is not None:
        try:
            Gui.Selection.removeObserver(_memory)
        except Exception:
            pass
        _memory = None
    del _recent[:]
    global _tree_filter
    for viewport in _filtered:
        try:
            viewport.removeEventFilter(_tree_filter)
        except (RuntimeError, AttributeError):
            pass
    del _filtered[:]
    _tree_filter = None


def started():
    return _observer is not None
