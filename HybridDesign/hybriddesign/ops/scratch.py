# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A PartDesign Body in a hidden, temporary document: the only honest way to preview a PartDesign feature."""
import FreeCAD as App
import Part

NAME = "HDScratch"
_SERIAL = 0


def owned(shape):
    if shape is None:
        return None
    copy = mapless(shape, copy_geometry=False)
    return copy if copy is not None else Part.Shape(shape)


def mapless(shape, copy_geometry=True):
    try:
        return shape.copy(copy_geometry, False, noElementMap=True)
    except TypeError:
        return None


IDENTITY = 1e-12


def _same_shape(a, b):
    try:
        return a is b or bool(a.isEqual(b))
    except Exception:
        return False


def planted(shape):
    if shape is None:
        return None

    baked = mapless(shape)
    if baked is None:
        baked = shape.copy()
    placement = baked.Placement
    if placement.Base.Length <= IDENTITY and abs(placement.Rotation.Angle) <= IDENTITY:
        return baked
    matrix = baked.Placement.toMatrix()
    baked.Placement = App.Placement()
    baked.transformShape(matrix, True)
    return baked


class ScratchBody:
    _POOL = {}

    def __init__(self, base_shape=None, name=NAME):
        self.active = App.ActiveDocument.Name if App.ActiveDocument else None
        self.name = name
        self.holder = None
        self.base = None
        self.doc = None
        self.body = None
        self._source = None
        self._baseline = ()
        has_base = base_shape is not None and not base_shape.isNull()
        self._key = (name, bool(has_base))
        held = ScratchBody._POOL.pop(self._key, None)
        if held is not None and held._alive():
            self._adopt(held, base_shape if has_base else None)
        else:
            self._build(base_shape if has_base else None, name)
        self._baseline = tuple(o.Name for o in self.doc.Objects)

    def _hide(self, obj):
        try:
            view = obj.ViewObject
            if view is not None:
                view.Visibility = False
        except Exception:
            pass
        return obj

    def _build(self, base_shape, name):
        global _SERIAL
        _SERIAL += 1
        self.doc = App.newDocument("%s%d" % (name, _SERIAL), hidden=True, temp=True)
        try:
            self.doc.UndoMode = 0

        except Exception:
            pass
        self.body = self._hide(self.doc.addObject("PartDesign::Body", "Body"))
        if base_shape is not None:
            self.holder = self._hide(self.doc.addObject("Part::Feature", "Holder"))

            self.holder.Shape = planted(base_shape)
            self._source = base_shape
            self.base = self._hide(self.doc.addObject("PartDesign::FeatureBase", "Base"))
            self.base.BaseFeature = self.holder
            self.body.Group = list(self.body.Group) + [self.base]
            self.body.Tip = self.base
            self.doc.recompute()

    def _adopt(self, held, base_shape):
        self.doc, self.body = held.doc, held.body
        self.holder, self.base = held.holder, held.base
        self._source = held._source
        if base_shape is not None:
            self._plant(base_shape)

    def _plant(self, base_shape):
        if self._source is not None and _same_shape(self._source, base_shape) \
                and self.body.Tip is self.base:
            return False
        self.holder.Shape = planted(base_shape)
        self._source = base_shape
        self.body.Tip = self.base
        self.doc.recompute()
        return True

    def _alive(self):
        try:
            if self.doc is None or App.listDocuments().get(self.doc.Name) is not self.doc:
                return False
            for obj in (self.body, self.holder, self.base):
                if obj is None:
                    continue
                if self.doc.getObject(obj.Name) is not obj:
                    return False
            return self.body is not None
        except Exception:
            return False

    def new(self, type_id, name):
        return self._hide(self.body.newObject(type_id, name))

    def built(self, feature):
        try:
            state = list(feature.State)
            shape = feature.Shape
        except Exception as exc:
            return None, str(exc)
        if "Invalid" in state or "Error" in state or shape is None or shape.isNull() \
                or not shape.Solids:
            return None, (feature.getStatusString() or "the kernel refused it")
        if not shape.isValid():
            return None, "the result is not a valid solid"
        return owned(shape), ""

    def close(self):
        try:
            if self._emptied():
                waiting = ScratchBody._POOL.get(self._key)
                if waiting is None:
                    ScratchBody._POOL[self._key] = self
                elif waiting is not self:
                    self._discard()
            else:
                self._discard()
        finally:
            self._restore_active()

    def _emptied(self):
        try:
            baseline = set(self._baseline)
            extra = [o for o in self.doc.Objects if o.Name not in baseline]
            if extra:
                try:
                    self.body.Tip = self.base
                except Exception:
                    pass
                for obj in reversed(extra):
                    self.doc.removeObject(obj.Name)
                self.doc.recompute()
            return [o.Name for o in self.doc.Objects] == list(self._baseline)
        except Exception:
            return False

    def _discard(self):
        try:
            App.closeDocument(self.doc.Name)
        except Exception:
            pass
        self.doc = self.body = self.holder = self.base = self._source = None

    def _restore_active(self):
        try:
            if self.active and App.ActiveDocument is not None \
                    and App.ActiveDocument.Name != self.active \
                    and self.active in App.listDocuments():
                App.setActiveDocument(self.active)
        except Exception:
            pass


def release():
    closed = 0
    for key, held in list(ScratchBody._POOL.items()):
        ScratchBody._POOL.pop(key, None)
        try:
            if held.doc is not None and held.doc.Name in App.listDocuments():
                App.closeDocument(held.doc.Name)
                closed += 1
        except Exception:
            pass
        held.doc = held.body = held.holder = held.base = held._source = None
    return closed


def pooled():
    names = []
    for held in ScratchBody._POOL.values():
        try:
            if held.doc is not None:
                names.append(held.doc.Name)
        except Exception:
            pass
    return sorted(names)
