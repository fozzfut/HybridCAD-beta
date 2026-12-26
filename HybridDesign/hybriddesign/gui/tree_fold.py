# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The model tree folds away what is not being worked on: open is only the path to the active body or component."""
import time

import FreeCAD as App

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF = "TreeFoldInactive"
POLL_MS = 250
OPEN_SETTLE_S = 0.4
ACTIVE_KEYS = ("pdbody", "part", "assembly")
ROOT_DEPTH = 4
MAX_RECORDS = 20

STATS = {"folds": [], "ticks": 0, "tick_max_ms": 0.0, "skipped": {}, "adopted": 0}

_timer = None
_docs = {}


def enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF, True)


def _log(text):
    App.Console.PrintLog("[HD] tree fold: %s\n" % text)


def _skip(why):
    STATS["skipped"][why] = STATS["skipped"].get(why, 0) + 1
    return None


def _view(gdoc):
    view = getattr(gdoc, "ActiveView", None) if gdoc is not None else None
    return view if view is not None and hasattr(view, "getActiveObject") else None


def _active(view):
    out = []
    for key in ACTIVE_KEYS:
        try:
            found = view.getActiveObject(key, False)
        except Exception:
            found = None
        if found and found[0] is not None and found[1] is not None:
            out.append((key, found[0], found[1], found[2] or ""))
    return out


def _full(obj):
    try:
        return obj.FullName
    except Exception:
        return None


def _key(active):
    return tuple((key, _full(obj), _full(top), sub) for key, obj, top, sub in active)


def _place(key, kind):
    return next(((top, sub) for what, _obj, top, sub in key or () if what == kind), None)


def _body_place(key):
    return _place(key, "pdbody")


def _labels(top, sub):
    labels = [top.Label]
    cur = top
    for name in sub.split(".")[:-1] if sub else []:
        owner = cur.getLinkedObject(True)
        child = owner.Document.getObject(name) if owner is not None else None
        if child is None:
            return None
        labels.append(child.Label)
        cur = child
    return labels


def _path(top, sub):
    try:
        if top.InList:
            parents = top.Parents
            if parents:
                root, rsub = parents[0]
                return _labels(root, rsub + sub)
        return _labels(top, sub)
    except Exception as exc:
        _log("no path to %s.%s: %s" % (getattr(top, "Name", "?"), sub, exc))
        return None


def _in_tree(obj):
    vo = getattr(obj, "ViewObject", None)
    return vo is None or bool(getattr(vo, "ShowInTree", True))


def _component(obj):
    from hybriddesign.ops import context
    try:
        if obj.isDerivedFrom("App::LinkGroup"):
            return True
        target = obj.getLinkedObject(True)
    except Exception:
        return False
    return target is not None and (context.is_container(target) or context.is_body(target))


def _root_chain(doc):
    from hybriddesign.ops import context
    labels = []
    level = [o for o in context.top_objects(doc) if _in_tree(o) and _component(o)]
    for _depth in range(ROOT_DEPTH):
        if len(level) != 1:
            break
        obj = level[0]
        labels.append(obj.Label)
        target = obj.getLinkedObject(True)
        if target is None or context.is_body(target):
            break
        level = [o for o in (getattr(target, "Group", None) or []) if _in_tree(o) and _component(o)]
    return labels


def _collapse(tree, parent, prefix, keep):
    model = tree.model()
    closed = 0
    for row in range(model.rowCount(parent)):
        child = model.index(row, 0, parent)
        if not tree.isExpanded(child):
            continue
        here = prefix + (child.data(),)
        closed += _collapse(tree, child, here, keep)
        if here not in keep:
            tree.collapse(child)
            closed += 1
    return closed


def fold(doc_name, reason="manual"):
    import FreeCADGui as Gui
    from hybriddesign.gui import tree_follow
    t0 = time.perf_counter()
    if doc_name not in App.listDocuments():
        return _skip("no document")
    gdoc = Gui.getDocument(doc_name)
    doc = App.getDocument(doc_name)
    view = _view(gdoc)

    active = (_active(view) if view is not None else [])[:1]
    paths = []
    for _key_name, _obj, top, sub in active:
        if top.Document.Name != doc_name:
            return _skip("foreign top")
        labels = _path(top, sub)
        if labels is None:
            return _skip("no path")
        paths.append([doc.Label] + labels)
    if not paths:
        paths = [[doc.Label] + _root_chain(doc)]
    keep = set()
    for path in paths:
        for i in range(1, len(path) + 1):
            keep.add(tuple(path[:i]))
    closed = opened = trees = 0
    for tree in tree_follow.trees():
        try:
            top_row = tree_follow.find_index(tree, [doc.Label])
            if top_row is None:
                continue
            if any(tree_follow.find_index(tree, path) is None for path in paths):
                _skip("path not in tree")
                _log("%s: the active path %s is not in a tree; left as it is" % (doc_name, paths))
                continue
            tree.setUpdatesEnabled(False)
            try:
                closed += _collapse(tree, top_row, (doc.Label,), keep)
                model = tree.model()
                for path in paths:
                    for i in range(2, len(path) + 1):
                        index = tree_follow.find_index(tree, path[:i])
                        if index is not None and model.hasChildren(index) and not tree.isExpanded(index):
                            tree.expand(index)
                            opened += 1
            finally:
                tree.setUpdatesEnabled(True)
            trees += 1
        except RuntimeError as exc:
            _log("%s: %s" % (doc_name, exc))
    ms = (time.perf_counter() - t0) * 1000.0
    record = {"doc": doc_name, "reason": reason, "closed": closed, "opened": opened, "trees": trees,
              "paths": [list(p) for p in paths], "ms": ms, "t": time.monotonic()}
    STATS["folds"].append(record)
    del STATS["folds"][:-MAX_RECORDS]
    _log("%s (%s): %d closed, %d opened in %d tree(s), %.1f ms, kept %s" % (doc_name, reason, closed, opened, trees,
                                                                            ms, paths))
    return record


def adopt(doc_name):
    STATS["adopted"] += 1
    st = _docs.get(doc_name)
    if st is None or not st["opened"]:
        return
    try:
        import FreeCADGui as Gui
        gdoc = Gui.getDocument(doc_name)
    except Exception:
        gdoc = None
    view = _view(gdoc)
    if view is not None:
        st["key"] = _key(_active(view))


def known(doc_name, kind):
    for what, full, _top, _sub in (_docs.get(doc_name) or {}).get("key") or ():
        if what == kind and full:
            doc = App.listDocuments().get(full.split("#")[0])
            return doc.getObject(full.split("#")[-1]) if doc is not None else None
    return None


def hd_set_active(doc_name, view, *args):
    try:
        return view.setActiveObject(*args)
    finally:
        adopt(doc_name)


def _trees_busy():
    from hybriddesign.gui import tree_follow
    from PySide import QtCore, QtWidgets
    if QtWidgets.QApplication.mouseButtons() != QtCore.Qt.MouseButton.NoButton:
        return True
    focus = QtWidgets.QApplication.focusWidget()
    if isinstance(focus, QtWidgets.QLineEdit):
        for tree in tree_follow.trees():
            try:
                if tree.isAncestorOf(focus):
                    return True
            except RuntimeError:
                pass
    return False


def _entry(name, doc):
    st = _docs.get(name)
    if st is None or st["doc"] is not doc:
        st = _docs[name] = {"doc": doc, "seen": None, "opened": False, "key": None}
    return st


def _tick():
    t0 = time.perf_counter()
    STATS["ticks"] += 1
    try:
        _poll()
    except Exception as exc:
        _log("%s" % exc)
    ms = (time.perf_counter() - t0) * 1000.0
    if ms > STATS["tick_max_ms"]:
        STATS["tick_max_ms"] = ms


def _poll():
    import FreeCADGui as Gui
    docs = App.listDocuments()
    for name in list(_docs):
        if name not in docs:
            del _docs[name]
    if any(d.Restoring for d in docs.values()):
        return
    if _trees_busy():
        return
    on = enabled()
    now = time.monotonic()
    for name, doc in docs.items():
        st = _entry(name, doc)
        if st["opened"]:
            continue
        view = _view(Gui.getDocument(name))
        if view is None:
            continue
        if st["seen"] is None:
            st["seen"] = now
            continue
        if now - st["seen"] < OPEN_SETTLE_S:
            continue
        st["opened"] = True
        key = _key(_active(view))

        st["key"] = None if _place(key, "part") and not _body_place(key) else key
        if on:
            fold(name, "open")
    gdoc = Gui.ActiveDocument
    if gdoc is None:
        return
    name = gdoc.Document.Name
    st = _docs.get(name)
    if st is None or not st["opened"]:
        return
    view = _view(gdoc)
    if view is None:
        return
    key = _key(_active(view))
    if key != st["key"]:
        from hybriddesign.gui import linked
        if _body_place(key) != _body_place(st["key"]):
            linked.keep_active(gdoc.Document)
        elif _place(key, "part") != _place(st["key"], "part") and linked.component_activated(gdoc):
            key = _key(_active(view))
        linked.worked_on(gdoc)
        st["key"] = key
        if on:
            fold(name, "active")


def look_now():
    if _timer is not None:
        _tick()


def _known_now():
    import FreeCADGui as Gui
    for name, doc in App.listDocuments().items():
        st = _entry(name, doc)
        if st["opened"]:
            continue
        view = _view(Gui.getDocument(name))
        if view is not None and not doc.Restoring:
            st["opened"] = True
            st["key"] = _key(_active(view))


def start():
    global _timer
    if _timer is not None:
        return
    from PySide import QtCore
    try:
        _known_now()
    except Exception as exc:
        _log("%s" % exc)
    _timer = QtCore.QTimer()
    _timer.setInterval(POLL_MS)
    _timer.timeout.connect(_tick)
    _timer.start()


def stop():
    global _timer
    if _timer is None:
        return
    try:
        _timer.stop()
        _timer.timeout.disconnect(_tick)
    except (RuntimeError, TypeError):
        pass
    _timer = None


def running():
    return _timer is not None
