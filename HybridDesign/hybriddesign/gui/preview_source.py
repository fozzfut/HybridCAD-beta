# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""One prepared preview result, invalidated by document changes without scanning shapes."""
import FreeCAD as App
from hybriddesign import main_thread


class GeometrySource:
    def __init__(self, doc, ghost=None, on_change=None):
        self.doc_name = doc.Name
        self.ghost = ghost
        self.on_change = on_change
        self._entry = None
        self._revision = 0
        self._request = 0
        self._closed = False
        self._notified = False
        main_thread.add_app_observer(self)

    def _discard(self):
        if self._entry is not None and self.ghost is not None:
            self.ghost.forget_geometry(self._entry[1])
        self._entry = None

    def get(self, input_key, builder):
        if self._closed:
            return None
        if self._entry is not None and self._entry[0] == input_key:
            return self._entry[1:]

        self._notified = False
        self._request += 1
        stamp = self._revision, self._request
        self._discard()
        result = builder()
        if self._closed or stamp != (self._revision, self._request):
            return None
        self._entry = input_key, object(), result
        self._notified = False
        return self._entry[1:]

    def cached(self, input_key):
        if self._closed or self._entry is None or self._entry[0] != input_key:
            return None
        return self._entry[1:]

    def invalidate(self):
        if self._closed:
            return
        self._revision += 1
        self._discard()
        if not self._notified:
            self._notified = True
            if self.ghost is not None:
                self.ghost.clear()
            if self.on_change is not None:
                self.on_change()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._revision += 1
        self._discard()
        main_thread.remove_app_observer(self)
        self.on_change = None
        if self.ghost is not None:
            self.ghost.clear()
        self.ghost = None

    @staticmethod
    def _scratch(doc):
        try:
            if bool(getattr(doc, "Temporary", False)):
                return True
        except Exception:
            return False
        if doc is None:
            return False
        try:
            from hybriddesign.gui import prepared
            return prepared.hidden_copy(doc)
        except Exception:
            return False

    def _from(self, obj):
        try:
            return obj.Document
        except Exception:
            return None

    def slotChangedObject(self, obj, prop):
        if not self._scratch(self._from(obj)):
            self.invalidate()

    def slotCreatedObject(self, obj):
        if not self._scratch(self._from(obj)):
            self.invalidate()

    def slotDeletedObject(self, obj):
        if not self._scratch(self._from(obj)):
            self.invalidate()

    def slotRecomputedDocument(self, doc):
        if not self._scratch(doc):
            self.invalidate()

    def slotUndoDocument(self, doc):
        if not self._scratch(doc):
            self.invalidate()

    def slotRedoDocument(self, doc):
        if not self._scratch(doc):
            self.invalidate()

    def slotDeletedDocument(self, doc):
        if doc.Name == self.doc_name:
            self.close()
        elif not self._scratch(doc):
            self.invalidate()
