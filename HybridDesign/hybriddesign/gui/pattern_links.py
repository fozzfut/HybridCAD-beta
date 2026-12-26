# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A group pattern's steps follow their source (ops/patterns.pattern_group, sync_group_links)."""
import FreeCAD as App
from hybriddesign import main_thread
import FreeCADGui as Gui
from PySide import QtCore

from hybriddesign.ops import group_hooks

LINKS = ("Direction", "Direction2", "Axis", "MirrorPlane")
WATCHED = LINKS + ("Originals", "Transformations")
GROUP_SOURCE = group_hooks.GROUP_SOURCE
_opener = None
_watcher = None
_closing = set()


def has_groups(doc):
    try:
        return any(o.TypeId in group_hooks.STEP_TYPES and GROUP_SOURCE in o.PropertiesList for o in doc.Objects)
    except Exception:
        return False


def _is_copy(obj):
    return GROUP_SOURCE in obj.PropertiesList and getattr(obj, GROUP_SOURCE, None) is not None


def _has_copies(obj):
    return any(GROUP_SOURCE in o.PropertiesList and getattr(o, GROUP_SOURCE, None) is obj for o in obj.InList)


def _warn(msg):
    App.Console.PrintWarning("[HD] %s\n" % msg)


BUSY_RETRY_MS = 20
BUSY_RETRIES = 500


def _busy(doc):
    return bool(getattr(doc, "Recomputing", False) or getattr(doc, "Transacting", False))


def say_gaps(gaps):
    for mt, missing, stray in gaps:
        what = []
        if missing:
            what.append("does not repeat %s" % ", ".join(s.Label for s in missing))
        if stray:
            what.append("still repeats %s, no longer part of its source" % ", ".join(s.Label for s in stray))
        _warn("%s %s: steps changed in a pattern after a pattern of it was made are not carried into it - "
              "make the pattern of the pattern again" % (mt.Label, "; ".join(what)))


class Watcher:
    def __init__(self):
        self._pending = {}
        self._gaps = set()

    def slotChangedObject(self, obj, prop):
        if prop not in WATCHED:
            return
        try:
            doc = obj.Document
            if doc.Restoring or not obj.isDerivedFrom("PartDesign::Transformed"):
                return
            if prop in LINKS:
                steps = [obj]
            else:
                steps = list(obj.Transformations) if obj.TypeId == group_hooks.MULTI_TYPE else [obj]
            if prop == "Transformations":
                if any(_has_copies(s) for s in steps):
                    self._later_gaps((doc.Name, obj.Name))
                return
            for step in steps:
                if _is_copy(step):
                    self._later(doc.Name, getattr(step, GROUP_SOURCE).Name, obj.Name)
                if _has_copies(step):
                    self._later(doc.Name, step.Name)
        except Exception:
            return

    def _later(self, doc_name, source_name, edited=None):
        key = (doc_name, source_name)
        first = key not in self._pending
        hand = self._pending.setdefault(key, set())
        if edited:
            hand.add(edited)
        if first:
            QtCore.QTimer.singleShot(0, lambda k=key: self._sync(k))

    def _later_gaps(self, key):
        if key not in self._gaps:
            self._gaps.add(key)
            QtCore.QTimer.singleShot(0, lambda k=key: self._say_gaps(k))

    def slotDeletedObject(self, obj):
        try:
            doc = obj.Document
            if doc.Name in _closing or getattr(doc, "Transacting", False) \
                    or not obj.isDerivedFrom("PartDesign::Transformed") or not _has_copies(obj):
                return
            from hybriddesign.ops import patterns
            released = patterns.release_group(obj)
        except Exception as exc:
            App.Console.PrintLog("[HD] group of a deleted pattern not released: %s\n" % exc)
            return
        if released:
            names = [s.Name for s in released]
            QtCore.QTimer.singleShot(0, lambda d=doc.Name, l=obj.Label, n=names: _say_released(d, l, n))

    def _sync(self, key, tries=0):
        doc = App.listDocuments().get(key[0])
        if doc is not None and _busy(doc) and tries < BUSY_RETRIES:
            QtCore.QTimer.singleShot(BUSY_RETRY_MS, lambda k=key, t=tries + 1: self._sync(k, t))
            return
        hand = self._pending.pop(key, set())
        obj = doc.getObject(key[1]) if doc is not None else None
        if obj is None:
            return
        try:
            from hybriddesign.ops import patterns
            changed = patterns.sync_group_links(obj)
        except Exception as exc:
            App.Console.PrintLog("[HD] group steps of %s not synced: %s\n" % (key[1], exc))
            return
        if not changed:
            return
        App.Console.PrintLog("[HD] %s: references carried into %s\n"
                             % (obj.Label, ", ".join(s.Label for s in changed)))
        source = patterns.source_group(obj) or obj
        for o in changed:
            if o.Name in hand:
                _warn("%s repeats %s, which controls it: the edit was taken back - change %s instead"
                      % (o.Label, source.Label, source.Label))
        if not Gui.Control.activeDialog():
            doc.recompute()

    def _say_gaps(self, key):
        self._gaps.discard(key)
        doc = App.listDocuments().get(key[0])
        obj = doc.getObject(key[1]) if doc is not None else None
        if obj is None:
            return
        try:
            from hybriddesign.ops import patterns
            say_gaps(patterns.composition_gaps(obj))
        except Exception as exc:
            App.Console.PrintLog("[HD] steps of %s not compared with its groups: %s\n" % (key[1], exc))


def _say_released(doc_name, label, names):
    doc = App.listDocuments().get(doc_name)
    kept = [n for n in names if doc is not None and doc.getObject(n) is not None]
    if kept:
        App.Console.PrintMessage("[HD] %s deleted: %d group step(s) keep their numbers\n" % (label, len(kept)))


class Opener:
    def __init__(self):
        self._opened = set()

    def slotCreatedDocument(self, doc):
        try:
            if getattr(doc, "Temporary", False):
                return
            self._opened.add(doc.Name)
        except Exception:
            pass

    def slotActivateDocument(self, doc):
        try:
            name = doc.Name
        except Exception:
            return
        if name in self._opened:
            self._opened.discard(name)
            QtCore.QTimer.singleShot(0, lambda n=name: self._sync_document(n))

    def slotDeletedDocument(self, doc):
        try:
            name = doc.Name
            if getattr(doc, "Temporary", False):
                return
        except Exception:
            return
        self._opened.discard(name)
        _closing.add(name)
        QtCore.QTimer.singleShot(0, lambda n=name: _closed(n))

    def _sync_document(self, name, tries=0):
        doc = App.listDocuments().get(name)
        if doc is None or not has_groups(doc):
            return
        if _busy(doc) and tries < BUSY_RETRIES:
            QtCore.QTimer.singleShot(BUSY_RETRY_MS, lambda n=name, t=tries + 1: self._sync_document(n, t))
            return
        ensure_watching(doc)
        try:
            from hybriddesign.ops import patterns
            changed = patterns.sync_document(doc)
        except Exception as exc:
            App.Console.PrintLog("[HD] group steps of %s not synced on open: %s\n" % (name, exc))
            return
        if changed:
            App.Console.PrintMessage("[HD] %s: %d pattern step(s) brought in line with their source on open\n"
                                     % (doc.Label, len(changed)))
            doc.recompute()
        try:
            say_gaps(patterns.document_gaps(doc))
        except Exception as exc:
            App.Console.PrintLog("[HD] groups of %s not compared with their sources: %s\n" % (name, exc))


def _closed(name):
    _closing.discard(name)
    if not any(has_groups(d) for d in App.listDocuments().values()):
        _stop_watching()


def ensure_watching(doc=None):
    global _watcher
    if _watcher is not None or (doc is not None and not has_groups(doc)):
        return _watcher
    _watcher = Watcher()
    main_thread.add_app_observer(_watcher)
    return _watcher


def _stop_watching():
    global _watcher
    if _watcher is not None:
        try:
            main_thread.remove_app_observer(_watcher)
        except Exception:
            pass
        _watcher = None


def install():
    global _opener
    if _opener is None:
        _opener = Opener()
        main_thread.add_app_observer(_opener)
    if ensure_watching not in group_hooks.GROUP_MADE:
        group_hooks.GROUP_MADE.append(ensure_watching)
    for doc in App.listDocuments().values():
        ensure_watching(doc)
    return _opener


start = install


def uninstall():
    global _opener
    _stop_watching()
    if _opener is not None:
        try:
            main_thread.remove_app_observer(_opener)
        except Exception:
            pass
        _opener = None
    if ensure_watching in group_hooks.GROUP_MADE:
        group_hooks.GROUP_MADE.remove(ensure_watching)
