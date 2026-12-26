# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Document observers that never run HD code off the GUI thread."""
import sys
import threading
import time

import FreeCAD as App

_main = [threading.main_thread().ident]
_guards = {}
_relay = [None]
stats = {"deferred": 0, "ran": 0, "dropped": 0}


def _log(text):
    try:
        App.Console.PrintLog("[HD] main thread: %s\n" % text)
    except Exception:
        pass


def on_main_thread():
    return threading.get_ident() == _main[0]


def _make_relay():
    from PySide import QtCore

    class Relay(QtCore.QObject):
        job = QtCore.Signal(object)

        def __init__(self):
            super().__init__()
            self.setObjectName("hdMainThreadRelay")
            self.job.connect(self.run, QtCore.Qt.ConnectionType.QueuedConnection)

        @QtCore.Slot(object)
        def run(self, job):
            fn, args, label = job
            try:
                fn(*args)
                stats["ran"] += 1
            except (ReferenceError, RuntimeError) as exc:
                stats["dropped"] += 1
                _log("%s dropped: %s" % (label, exc))
            except Exception as exc:
                stats["dropped"] += 1
                _log("%s failed: %s" % (label, exc))

    return Relay()


def relay():
    if _relay[0] is None and App.GuiUp:
        from PySide import QtCore, QtWidgets
        app = QtWidgets.QApplication.instance()
        if app is not None and QtCore.QThread.currentThread() == app.thread():
            _main[0] = threading.get_ident()
            _relay[0] = _make_relay()
    return _relay[0]


def call_on_main(fn, *args, label=None):
    if on_main_thread():
        fn(*args)
        return True
    hop = _relay[0]
    if hop is None:
        stats["dropped"] += 1
        _log("%s dropped: no relay to the GUI thread" % (label or getattr(fn, "__qualname__", fn)))
        return False
    stats["deferred"] += 1
    try:
        hop.job.emit((fn, args, label or getattr(fn, "__qualname__", "call")))
    except RuntimeError as exc:
        stats["dropped"] += 1
        _log("call dropped at shutdown: %s" % exc)
    return False


def _slot_names(target):
    return [name for name in dir(target)
            if name.startswith("slot") and name[4:5].isupper() and callable(getattr(target, name, None))]


def _forward(name):
    def slot(self, *args):
        quiet = _copy[0] or _open[0]
        if quiet is not None and args:
            only = self._hd_copy.get(name)

            if only is not None and (only is COPY_SKIP or len(args) < 2 or args[1] not in only)                     and quiet.about(args[0]):
                return None
        method = getattr(self._hd_target, name)
        if on_main_thread():
            return method(*args)
        call_on_main(method, *args, label="%s.%s" % (type(self._hd_target).__name__, name))
        return None
    slot.__name__ = name
    return slot


COPY_SKIP = "skip"
COPY_RULES = [True]
_copy = [None]


class _Copy(object):
    def __init__(self):
        self.before = set(App.listDocuments())
        self.memo = {}
        self.docs = []

    def about(self, x):
        hit = self.memo.get(id(x))
        if hit is not None:
            return hit[1]
        name = _document_name(x)
        if name is None:
            return False
        new = name not in self.before
        if new and name not in self.docs:
            self.docs.append(name)
        self.memo[id(x)] = (x, new)
        return new


def _document_name(x):
    try:
        if hasattr(x, "Objects") and not hasattr(x, "Object") and hasattr(x, "Name")                 and not hasattr(x, "ActiveView"):
            return x.Name
        target = getattr(x, "Object", None)
        if target is not None:
            x = target
        doc = x.Document
        inner = getattr(doc, "Document", None)
        return (inner if inner is not None else doc).Name
    except Exception:
        return None


active_stats = {"given_back": 0}


class _KeepActive(object):
    def __init__(self):
        active = App.ActiveDocument
        try:
            self.name = active.Name if active is not None else None
        except ReferenceError:
            self.name = None
        self.before = dict(App.listDocuments())

    def give_back(self):
        if self.name is None:
            return False
        try:
            docs = App.listDocuments()
            if self.name not in docs:
                return False
            now = App.ActiveDocument
            try:
                now_name = now.Name if now is not None else None
            except ReferenceError:
                now_name = None
            if now_name == self.name and now is docs[self.name]:
                return False

            App.setActiveDocument(self.name)
            active_stats["given_back"] += 1
            _log("the active document is %s again (the open made %s active)" % (self.name, now_name))
            return True
        except Exception as exc:
            _log("the active document %s was not given back: %s" % (self.name, exc))
            return False


class restoring_copy(object):
    def __init__(self):
        self.copy = None
        self.keep = None

    def __enter__(self):
        _making["copy"] += 1
        try:
            self.keep = _KeepActive()
            if COPY_RULES[0] and App.GuiUp and _copy[0] is None and on_main_thread():
                self.copy = _Copy()
                _copy[0] = self.copy
        except BaseException:
            _making["copy"] -= 1
            raise
        return self

    def __exit__(self, *exc):
        _making["copy"] -= 1
        if self.copy is not None and _copy[0] is self.copy:
            _copy[0] = None
        if self.keep is not None:
            self.keep.give_back()
        return False

    def documents(self):
        return list(self.copy.docs) if self.copy is not None else []

    def finish(self, doc):
        if self.copy is None:
            return 0
        docs = [doc] if doc is not None else []
        for name in self.copy.docs:
            other = App.listDocuments().get(name)
            if other is not None and all(other is not d for d in docs):
                docs.append(other)
        return _copy_restored(docs, COPY)


restored_s = {}
COPY, OPEN, HD_OPEN = "copy", "open", "hd-open"
_finishing = [None]
_making = {"copy": 0, "own": 0}
_made_kind = {}


class opening_for_hd(object):
    def __enter__(self):
        self.keep = _KeepActive()
        _making["own"] += 1
        return self

    def __exit__(self, *exc):
        _making["own"] -= 1
        self.keep.give_back()
        return False


def restored_kind():
    return _finishing[0]


def _copy_restored(docs, kind=None):
    was = _finishing[0]
    _finishing[0] = kind
    try:
        return _copy_restored_each(docs)
    finally:
        _finishing[0] = was


def _copy_restored_each(docs):
    n = 0
    for d in docs:
        for stand_in in list(_guards.values()):
            fn = getattr(stand_in._hd_target, "copy_restored", None)
            if fn is None:
                continue
            try:
                t = time.perf_counter()
                fn(d)
                n += 1
                name = type(stand_in._hd_target).__module__.rsplit(".", 1)[-1]
                restored_s[name] = restored_s.get(name, 0.0) + time.perf_counter() - t
            except Exception as exc:
                _log("%s.copy_restored failed for %s: %s" % (type(stand_in._hd_target).__name__,
                                                             getattr(d, "Name", "?"), exc))
    return n


OPEN_RULES = [True]
_open = [None]
_open_stats = {"opens": 0, "documents": 0, "finished": 0}


class _Open(object):
    def __init__(self):
        self.memo = {}
        self.docs = {}
        _open_stats["opens"] += 1

    def about(self, x):
        hit = self.memo.get(id(x))
        if hit is None:
            doc = _document_of(x)
            key = None
            if doc is not None:
                key = id(doc)
                if key not in self.docs:
                    try:
                        if doc.Restoring:
                            self.docs[key] = (doc, doc.Name)
                            _open_stats["documents"] += 1
                    except Exception:
                        key = None
            hit = (x, key)
            self.memo[id(x)] = hit
        return hit[1] in self.docs

    def finish(self):
        n = 0
        while self.docs:
            n += self.finish_next()
        return n

    def finish_next(self):
        if not self.docs:
            return 0
        key = next(iter(self.docs))
        doc, name = self.docs.pop(key)
        if not self.docs:
            self.memo.clear()
        if App.listDocuments().get(name) is not doc:
            return 0
        _open_stats["finished"] += 1
        t = time.perf_counter()
        n = _copy_restored([doc], _made_kind.get(name, OPEN))
        _open_stats["finish_s"] = round(_open_stats.get("finish_s", 0.0) + time.perf_counter() - t, 4)
        return n


def _document_of(x):
    try:
        if hasattr(x, "Objects") and not hasattr(x, "Object") and hasattr(x, "Name") and not hasattr(x, "ActiveView"):
            return x
        target = getattr(x, "Object", None)
        if target is not None:
            x = target
        doc = x.Document
        inner = getattr(doc, "Document", None)
        return inner if inner is not None else doc
    except Exception:
        return None


def _open_poll():
    session = _open[0]
    if session is None:
        return
    try:
        busy = bool(App.isRestoring()) or any(doc.Restoring for doc, _n in list(session.docs.values()))
    except Exception:
        busy = False
    if busy:
        _later(_open_poll, 10)
        return
    session.finish_next()
    if session.docs:
        _later(_open_poll, 0)
        return
    _open[0] = None


def _later(fn, ms):
    from PySide import QtCore
    QtCore.QTimer.singleShot(ms, fn)


class _Watch(object):
    def slotCreatedDocument(self, doc):
        kind = COPY if _making["copy"] else HD_OPEN if _making["own"] else None
        if kind is not None:
            _made_kind[doc.Name] = kind
        if _open[0] is not None or not OPEN_RULES[0] or not App.GuiUp:
            return
        _open[0] = _Open()
        _later(_open_poll, 0)

    def slotDeletedDocument(self, doc):
        _made_kind.pop(doc.Name, None)


_watch = [None]


def restore_running():
    if _copy[0] is not None:
        return True
    session = _open[0]
    if session is None:
        return False
    if session.docs:
        return True
    try:
        return bool(App.isRestoring())
    except Exception:
        return False


def restoring(x):
    quiet = _copy[0] or _open[0]
    return quiet is not None and quiet.about(x)


def guard(target):
    names = _slot_names(target)
    attrs = {name: _forward(name) for name in names}

    attrs["DocumentCopySlots"] = property(
        lambda self: dict(self._hd_copy) if _copy[0] is not None else {})
    cls = type("MainThread_" + type(target).__name__, (object,), attrs)
    stand_in = cls()
    stand_in._hd_target = target
    stand_in._hd_copy = dict(getattr(target, "HD_COPY_SLOTS", None) or {})
    stand_in._hd_props = dict(getattr(target, "HD_PROPS", None) or {})
    stand_in._hd_slots = frozenset(names)
    return stand_in


class Hub(object):
    def __init__(self, kind):
        self.kind = kind
        self.members = ()
        self.names = ()
        self.routes = {}
        self.registered = None

    def rebuild(self):
        self.routes = {}

    def route(self, name, prop):
        hit = self.routes.get((name, prop))
        if hit is None:
            everyone = tuple(m for m in self.members if name in m._hd_slots and
                             (prop is None or name not in m._hd_props or prop in m._hd_props[name]))
            keep = []
            for m in everyone:
                only = m._hd_copy.get(name)
                if only is None or (only is not COPY_SKIP and prop is not None and prop in only):
                    keep.append(m)
            hit = self.routes[(name, prop)] = (everyone, None if len(keep) == len(everyone) else tuple(keep))
        return hit

    def copy_slots(self):
        out = {}
        for name in self.names:
            rules = [m._hd_copy.get(name) for m in self.members if name in m._hd_slots]
            if not rules:
                out[name] = COPY_SKIP
                continue
            if any(r is None for r in rules):
                continue
            tuples = [r for r in rules if r is not COPY_SKIP]
            out[name] = COPY_SKIP if not tuples else tuple(sorted(set().union(*tuples)))
        return out


_OF_A_VIEW = ("slotBeforeChangeObject", "slotChangedObject")


def _being_made(view):
    try:
        return view.Document is None
    except Exception:
        return True


def _hub_slot(name):
    def slot(self, *args):
        hub = self._hd_hub
        prop = args[1] if len(args) >= 2 and isinstance(args[1], str) else None
        members, keep = hub.route(name, prop)
        if not members:
            return None
        if hub.kind == "gui" and name in _OF_A_VIEW and args and _being_made(args[0]):
            return None
        quiet = _copy[0] or _open[0]
        if keep is not None and quiet is not None and args and quiet.about(args[0]):
            members = keep
        first = None
        main = on_main_thread()
        for m in members:
            method = getattr(m._hd_target, name)
            try:
                if main:
                    method(*args)
                else:
                    call_on_main(method, *args, label="%s.%s" % (type(m._hd_target).__name__, name))
            except Exception:
                if first is None:
                    first = sys.exc_info()
                else:
                    _report_extra(name, m)
        if first is not None:
            raise first[1].with_traceback(first[2])
        return None
    slot.__name__ = name
    return slot


def _report_extra(name, member):
    import traceback
    try:
        App.Console.PrintError("%s.%s: %s" % (type(member._hd_target).__name__, name, traceback.format_exc()))
    except Exception:
        pass


def _hub_class(kind, names):
    attrs = {name: _hub_slot(name) for name in names}
    attrs["DocumentCopySlots"] = property(lambda self: self._hd_hub.copy_slots() if _copy[0] is not None else {})
    return type("MainThreadHub_" + kind, (object,), attrs)


def _register(kind, observer):
    (App if kind == "app" else _gui()).addDocumentObserver(observer)


def _unregister(kind, observer):
    (App if kind == "app" else _gui()).removeDocumentObserver(observer)


_hubs = {}


def _hub_set(kind, members):
    hub = _hubs.get(kind)
    if hub is None:
        hub = _hubs[kind] = Hub(kind)
    hub.members = tuple(members)
    hub.rebuild()
    needed = set().union(*(m._hd_slots for m in hub.members)) if hub.members else set()
    if hub.registered is None or not needed <= set(hub.names):
        names = tuple(sorted(needed | set(hub.names)))
        if hub.registered is not None:
            _unregister(kind, hub.registered)
            hub.registered = None
        hub.names = names
        observer = _hub_class(kind, names)()
        observer._hd_hub = hub
        _register(kind, observer)
        hub.registered = observer
    return hub


def _add(kind, target):
    if not App.GuiUp:
        (App if kind == "app" else _gui()).addDocumentObserver(target)
        return target
    key = (kind, id(target))
    if key in _guards:
        return _guards[key]
    if _watch[0] is None:
        _watch[0] = _Watch()
        _add("app", _watch[0])
    relay()
    stand_in = guard(target)
    _guards[key] = stand_in
    hub = _hubs.get(kind)
    _hub_set(kind, (hub.members if hub is not None else ()) + (stand_in,))
    return stand_in


def _remove(kind, target):
    if not App.GuiUp:
        (App if kind == "app" else _gui()).removeDocumentObserver(target)
        return
    stand_in = _guards.pop((kind, id(target)), None)
    hub = _hubs.get(kind)
    if stand_in is None or hub is None:
        return
    _hub_set(kind, tuple(m for m in hub.members if m is not stand_in))


def _gui():
    import FreeCADGui
    return FreeCADGui


def add_app_observer(target):
    return _add("app", target)


def remove_app_observer(target):
    _remove("app", target)


def add_gui_observer(target):
    return _add("gui", target)


def remove_gui_observer(target):
    _remove("gui", target)


def registered(target, kind="app"):
    return (kind, id(target)) in _guards
