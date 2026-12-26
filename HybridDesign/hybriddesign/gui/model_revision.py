# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""One number that moves whenever the model may have changed - the key of caches of what HD reads OFF shapes (snap points, the polyline of a lit edge, the box centre of a part)."""
from hybriddesign import main_thread

_count = [0]
_observer = [None]
_quiet = {}


def value():
    if _observer[0] is None:
        _start()
    if _observer[0] is False:
        bump()
    return _count[0]


def bump():
    _count[0] += 1


def _quiet_document(doc):
    try:
        name = doc.Name
    except Exception:
        return False
    hit = _quiet.get(name)
    if hit is None:
        hit = False
        try:
            if bool(getattr(doc, "Temporary", False)):
                hit = True
            else:
                from hybriddesign.gui import prepared
                hit = bool(prepared.hidden_copy(doc))
        except Exception:
            hit = False
        _quiet[name] = hit
    return hit


def _of(obj):
    try:
        return obj.Document
    except Exception:
        return None


class _Observer(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP, "slotCreatedObject": main_thread.COPY_SKIP}

    def copy_restored(self, _doc):
        bump()

    def _object(self, obj):
        doc = _of(obj)
        if doc is None or not _quiet_document(doc):
            bump()

    def slotChangedObject(self, obj, _prop):
        self._object(obj)

    def slotCreatedObject(self, obj):
        self._object(obj)

    def slotDeletedObject(self, obj):
        self._object(obj)

    def _document(self, doc):
        if not _quiet_document(doc):
            bump()

    def slotRecomputedDocument(self, doc):
        self._document(doc)

    def slotUndoDocument(self, doc):
        self._document(doc)

    def slotRedoDocument(self, doc):
        self._document(doc)

    def slotCreatedDocument(self, doc):
        _forget(doc)
        bump()

    def slotDeletedDocument(self, doc):
        quiet = _quiet_document(doc)
        _forget(doc)
        if not quiet:
            bump()


def _forget(doc):
    try:
        _quiet.pop(doc.Name, None)
    except Exception:
        _quiet.clear()


def _start():
    observer = _Observer()
    try:
        main_thread.add_app_observer(observer)
        _observer[0] = observer
    except Exception:
        _observer[0] = False
