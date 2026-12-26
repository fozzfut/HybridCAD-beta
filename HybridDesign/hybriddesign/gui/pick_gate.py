# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What the pointer passes over while a command asks for a face, for an edge, or for points of a sketch."""
import weakref

import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign.gui import joint_views

SKETCH = "Sketcher::SketchObject"
KINDS = {"Face": "face", "Edge": "line", "Vertex": "point"}
DATUMS = ("Part::Datum", "App::DatumElement")
EVERYTHING = frozenset(("face", "fill", "line", "point"))

_ours = [None]


def _is_datum(obj):
    return any(obj.isDerivedFrom(t) for t in DATUMS)


def _drawn_datums():
    from pivy import coin
    out = set()
    for doc in App.listDocuments().values():
        for obj in (o for t in DATUMS for o in doc.findObjects(t)):
            vobj = getattr(obj, "ViewObject", None)
            if vobj is None or not vobj.Visibility:
                continue
            search = coin.SoSearchAction()
            search.setType(coin.SoShape.getClassTypeId())
            search.setInterest(coin.SoSearchAction.ALL)
            search.setSearchingAll(True)
            search.apply(vobj.RootNode)
            paths = search.getPaths()
            out.update(int(paths[i].getTail().this) for i in range(paths.getLength()))
    return out


class PassOver(object):
    def __init__(self, needed, kinds=("Face",), whole=(), flat=False, straight=False, points=False, sketches=True,
                 datums=True):
        self.needed = needed
        self.whole = tuple(whole)
        self.flat = flat
        self.straight = straight
        self.points = points
        self.marks = joint_views.marks()
        self.datums = datums
        self.glass = set() if datums else _drawn_datums()
        self.everything = kinds is None
        if self.everything:
            self.of_parts = self.of_sketches = EVERYTHING
            return
        taken = frozenset(KINDS[k] for k in kinds if k in KINDS)
        self.of_parts = frozenset() if points else taken
        self.of_sketches = (frozenset() if not sketches else frozenset(("point",)) if points
                            else EVERYTHING if SKETCH in self.whole else taken - {"face"})
        self._curved = {}

    def _is_curved(self, obj, element):
        key = (obj.Document.Name, obj.Name, element)
        if key not in self._curved:
            from hybriddesign.ops import geometry, sketch
            try:
                shape = geometry.sub_shape(obj, element)
                self._curved[key] = not (sketch.is_flat(shape) if element.startswith("Face")
                                         else geometry.is_straight(shape))
            except Exception:
                self._curved[key] = False
        return self._curved[key]

    def allow(self, _doc, obj, sub):
        element = (sub or "").rsplit(".", 1)[-1]
        kind = getattr(obj, "TypeId", "")
        if not self.needed():
            return True
        if joint_views.is_joint(obj) or not self.datums and _is_datum(obj):
            return False
        if self.everything or not element or kind in self.whole:
            return True
        sort = ("line" if element.startswith(("Edge", "ExternalEdge", "H_Axis", "V_Axis"))
                else "point" if element.startswith(("Vertex", "RootPoint")) else "face")
        if kind == SKETCH:
            taken = sort in self.of_sketches
        elif self.points:
            taken = False
        else:
            taken = sort == "face" or sort in self.of_parts
        if taken and (self.flat and element.startswith("Face") or self.straight and sort == "line"):
            taken = not self._is_curved(obj, element)
        return taken


def pass_over(needed, **what):
    nothing()
    gate = PassOver(needed, **what)
    Gui.Selection.addSelectionGate(gate)
    _ours[0] = weakref.ref(gate)


def taken():
    gate = _ours[0]() if _ours[0] is not None else None
    if gate is None or not gate.needed():
        return EVERYTHING, EVERYTHING, False
    return gate.of_parts, gate.of_sketches, gate.straight


def without_marks(points):
    from pivy import coin
    gate = _ours[0]() if _ours[0] is not None else None
    if gate is None or not (gate.marks or gate.glass) or not gate.needed():
        return
    count, gone = points.getLength(), 0
    while gone < count:
        path = points[0].getPath()
        if not joint_views.on_a_mark(path, gate.marks) and int(path.getTail().this) not in gate.glass:
            break
        hit = points[0]
        coin.SbPList.remove(points, 0)
        coin.SbPList.append(points, hit)
        gone += 1
    if gone:
        points.truncate(count - gone)


def nothing():
    gate, _ours[0] = _ours[0], None
    if gate is not None and gate() is not None:
        Gui.Selection.removeSelectionGate()
