# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The model tree shows the main files at the top; the part files an assembly loaded live under its links."""
import time

import FreeCAD as App

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "TreeShowAllFiles"
POLL_MS = 500

STATS = {"ticks": 0, "tick_max_ms": 0.0, "hidden": []}
_timer = None
_ours = set()


def show_all():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, False)


def set_show_all(on):
    App.ParamGet(PREF_GROUP).SetBool(PREF, bool(on))
    apply()


def _has_view(name):
    import FreeCADGui as Gui
    try:
        gdoc = Gui.getDocument(name)
        return bool(gdoc.mdiViewsOfType("Gui::View3DInventor"))
    except Exception:
        return False


def hidden_documents():
    if show_all():
        return set()
    docs = dict((n, d) for n, d in App.listDocuments().items() if not getattr(d, "Temporary", False))
    deps = {}
    for name, d in docs.items():
        try:
            deps[name] = set(x.Name for x in d.getDependentDocuments(False) if x.Name != name)
        except Exception:
            deps[name] = set()
    used = set()
    for name in deps:
        used |= deps[name]
    visible = set(n for n in docs if n not in used or _has_view(n))
    hidden = set()
    for name in visible:
        hidden |= deps.get(name, set())
    return set(n for n in hidden if n in docs and n not in visible)


def apply():
    from PySide import QtCore
    from hybriddesign.gui import tree_follow
    hide = hidden_documents()
    docs = App.listDocuments()
    hide_labels = set(docs[n].Label for n in hide)
    keep_labels = set(d.Label for n, d in docs.items() if n not in hide)
    STATS["hidden"] = sorted(docs[n].Label for n in hide)
    for tree in tree_follow.trees():
        model = tree.model()
        root = QtCore.QModelIndex()
        for row in range(model.rowCount(root)):
            label = model.index(row, 0, root).data()
            want = label in hide_labels and label not in keep_labels
            hidden = tree.isRowHidden(row, root)
            if want and not hidden:
                tree.setRowHidden(row, root, True)
                _ours.add(label)
            elif not want and hidden and label in _ours:
                tree.setRowHidden(row, root, False)
                _ours.discard(label)


def _tick():
    t0 = time.perf_counter()
    STATS["ticks"] += 1
    try:
        if not any(d.Restoring for d in App.listDocuments().values()):
            from hybriddesign.gui import stall_watch
            with stall_watch.doing("tree files"):
                apply()
    except Exception as exc:
        App.Console.PrintLog("[HD] tree files: %s\n" % exc)
    ms = (time.perf_counter() - t0) * 1000.0
    STATS["tick_max_ms"] = max(STATS["tick_max_ms"], ms)


class _Soon(object):
    def _later(self, *args):
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, _tick)

    slotCreatedDocument = slotDeletedDocument = slotRelabelDocument = _later


_soon = None


def start():
    global _timer, _soon
    if _timer is not None:
        return
    from PySide import QtCore
    from hybriddesign import main_thread
    if _soon is None:
        _soon = _Soon()
        main_thread.add_app_observer(_soon)
    _timer = QtCore.QTimer()
    _timer.setInterval(POLL_MS)
    _timer.timeout.connect(_tick)
    _timer.start()
    _tick()


def stop():
    global _timer, _soon
    if _soon is not None:
        try:
            from hybriddesign import main_thread
            main_thread.remove_app_observer(_soon)
        except Exception:
            pass
        _soon = None
    if _timer is not None:
        try:
            _timer.stop()
            _timer.timeout.disconnect(_tick)
        except (RuntimeError, TypeError):
            pass
        _timer = None
    try:
        from PySide import QtCore
        from hybriddesign.gui import tree_follow
        for tree in tree_follow.trees():
            root = QtCore.QModelIndex()
            for row in range(tree.model().rowCount(root)):
                if tree.isRowHidden(row, root) and tree.model().index(row, 0, root).data() in _ours:
                    tree.setRowHidden(row, root, False)
        _ours.clear()
    except Exception as exc:
        App.Console.PrintLog("[HD] tree files not shown again: %s\n" % exc)


def running():
    return _timer is not None
