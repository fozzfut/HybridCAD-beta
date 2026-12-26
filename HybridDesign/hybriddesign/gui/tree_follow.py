# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The model tree shows what a click in the 3D view picked: its row is opened up, scrolled to and highlighted."""
from hybriddesign.gui import qtclass
import time

import FreeCAD as App

TREE_GROUP = "User parameter:BaseApp/Preferences/TreeView"
SYNC = "SyncSelection"
BACKUP_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign/TreeBackup"
PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "FusionTree"

PENDING_SECONDS = 1.5
MAX_PENDING = 50
TREE_CLASS = "Gui::TreeWidget"
FEATURE_TYPE = "PartDesign::Feature"
BODY_TYPE = "PartDesign::Body"

_follower = None


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


def park():
    tree = App.ParamGet(TREE_GROUP)
    if tree.GetBool(SYNC, True):
        return False
    backup = App.ParamGet(BACKUP_GROUP)
    if SYNC not in backup.GetBools():
        backup.SetBool(SYNC, False)
    tree.SetBool(SYNC, True)
    return True


def unpark():
    backup = App.ParamGet(BACKUP_GROUP)
    if SYNC not in backup.GetBools():
        return False
    old = backup.GetBool(SYNC, True)
    tree = App.ParamGet(TREE_GROUP)
    changed = False
    if tree.GetBool(SYNC, True) and not old:
        tree.SetBool(SYNC, old)
        changed = True
    backup.RemBool(SYNC)
    return changed


def fold_target(doc_name, obj_name, sub):
    if not sub or "." not in sub or doc_name not in App.listDocuments():
        return None
    doc = App.getDocument(doc_name)
    obj = doc.getObject(obj_name)
    if obj is None:
        return None
    chain = list(obj.getSubObjectList(sub) or [])
    if len(chain) < 2:
        return None
    leaf = chain[-1]
    bodies = [i for i, o in enumerate(chain[:-1]) if o.isDerivedFrom(BODY_TYPE)]
    if not bodies or not leaf.isDerivedFrom(FEATURE_TYPE):
        return None
    return [doc.Label] + [o.Label for o in chain[:bodies[-1] + 1]], leaf.Label


def find_index(tree, labels):
    from PySide import QtCore
    model = tree.model()
    parent = QtCore.QModelIndex()
    index = None
    for label in labels:
        index = None
        for row in range(model.rowCount(parent)):
            candidate = model.index(row, 0, parent)
            if candidate.data() == label:
                index = candidate
                break
        if index is None:
            return None
        parent = index
    return index


def selected_below(tree, index, label, depth=4):
    if depth <= 0:
        return False
    model, selection = tree.model(), tree.selectionModel()
    for row in range(model.rowCount(index)):
        child = model.index(row, 0, index)
        if child.data() == label and selection.isSelected(child):
            return True
        if selected_below(tree, child, label, depth - 1):
            return True
    return False


def trees():
    import FreeCADGui as Gui
    from PySide import QtWidgets
    mw = Gui.getMainWindow()
    if mw is None:
        return []
    return [w for w in mw.findChildren(QtWidgets.QTreeWidget) if qtclass.class_name(w) == TREE_CLASS]


def has_pill(tree):
    from PySide import QtCore
    from hybriddesign.gui import theme

    return theme.material_sheet_active() and tree.findChild(QtCore.QObject, theme.PILL_PAINTER_NAME) is not None


class Follower(object):
    def __init__(self):
        self.pending = []
        self.connected = []
        self.scheduled = False
        self.folded = []

    def addSelection(self, doc, obj, sub, pnt):
        try:
            self._note(doc, obj, sub)
        except Exception as exc:
            App.Console.PrintLog("[HD] tree follow: %s\n" % exc)

    def setSelection(self, doc):
        pass

    def removeSelection(self, doc, obj, sub):
        pass

    def clearSelection(self, doc):
        pass

    def _note(self, doc, obj, sub):
        self._expire()
        if not sub or len(self.pending) >= MAX_PENDING or doc not in App.listDocuments():
            return
        picked = App.getDocument(doc).getObject(obj)
        if picked is None or not picked.isDerivedFrom(FEATURE_TYPE):
            return

        import FreeCADGui as Gui
        target = None
        for entry in Gui.Selection.getSelectionEx(doc, 0):
            for full in entry.SubElementNames:
                if full.endswith(sub) and ("%s." % obj) in full:
                    target = fold_target(doc, entry.ObjectName, full) or target
        if target is None:
            return
        labels, feature = target
        for tree in trees():
            self._connect(tree)
            if not has_pill(tree):
                continue
            body = find_index(tree, labels)
            if body is None or not tree.isExpanded(body):
                self.pending.append((time.monotonic(), labels, feature))
                return

    def _connect(self, tree):
        if any(t is tree for t in self.connected):
            return
        tree.itemExpanded.connect(self._on_tree)
        tree.itemSelectionChanged.connect(self._on_tree)
        self.connected.append(tree)

    def disconnect(self):
        for tree in self.connected:
            try:
                tree.itemExpanded.disconnect(self._on_tree)
                tree.itemSelectionChanged.disconnect(self._on_tree)
            except (RuntimeError, TypeError):
                pass
        self.connected = []
        self.pending = []

    def _on_tree(self, *args):
        if self.pending and not self.scheduled:
            from PySide import QtCore
            self.scheduled = True
            QtCore.QTimer.singleShot(0, self._fold)

    def _expire(self):
        now = time.monotonic()
        self.pending = [p for p in self.pending if now - p[0] <= PENDING_SECONDS]

    def _fold(self):
        self.scheduled = False
        try:
            self._expire()
            waiting = []
            for noted, labels, feature in self.pending:
                done = False
                for tree in list(self.connected):
                    if not has_pill(tree):
                        continue
                    body = find_index(tree, labels)
                    if body is not None and tree.isExpanded(body) and selected_below(tree, body, feature):
                        tree.collapse(body)
                        tree.scrollTo(body)
                        self.folded.append((labels, (time.monotonic() - noted) * 1000.0))
                        del self.folded[:-10]
                        done = True
                if not done:
                    waiting.append((noted, labels, feature))
            self.pending = waiting
        except RuntimeError:
            self.pending = []


def start():
    global _follower
    import FreeCADGui as Gui
    changed = park()
    if _follower is None:
        _follower = Follower()
        Gui.Selection.addObserver(_follower)
        for tree in trees():
            _follower._connect(tree)
    return changed


def stop():
    global _follower
    import FreeCADGui as Gui
    if _follower is not None:
        try:
            Gui.Selection.removeObserver(_follower)
        except Exception:
            pass
        _follower.disconnect()
        _follower = None
    return unpark()


def follower():
    return _follower
