# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Boxes that are safe to answer "is this inside that?" with: read off the GEOMETRY, never off a mesh."""
import contextlib
from collections import OrderedDict

import FreeCAD as App
import Part

SLACK = 0.12


def bare_copy(shape):
    if shape is None or shape.isNull():
        return shape
    placement = shape.Placement
    if placement.isIdentity():
        return shape.copy(False, False, noElementMap=True)
    at_origin = Part.Shape(shape)
    at_origin.Placement = App.Placement()
    out = at_origin.copy(False, False, noElementMap=True)
    out.Placement = placement
    return out


def geometric_box(shape, placement=None):
    copy = bare_copy(shape)
    if placement is not None:
        copy.Placement = placement
    box = App.BoundBox(copy.BoundBox)
    box.enlarge(shape.getTolerance(1))
    return box


def geometric_corners(shape, placement=None):
    box = geometric_box(shape, placement)
    return (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)


def placed_corners(box, placement):
    matrix = placement.toMatrix()
    points = [matrix.multVec(App.Vector(x, y, z)) for x in (box.XMin, box.XMax)
              for y in (box.YMin, box.YMax) for z in (box.ZMin, box.ZMax)]
    return (min(p.x for p in points), min(p.y for p in points), min(p.z for p in points),
            max(p.x for p in points), max(p.y for p in points), max(p.z for p in points))


def _tshape_label(shape):
    return (shape.ShapeType, int(shape.countElement("Face")))


class ShapeBoxes(object):
    def __init__(self, limit=4096):
        self.limit = max(1, int(limit))
        self._entries = OrderedDict()
        self._files = {}
        self._serial = 0
        self._read = None

    def __len__(self):
        return len(self._entries)

    def clear(self):
        self._entries.clear()
        self._files.clear()
        if self._read is not None:
            self._read = set()

    def holds(self, shape):
        return any(held.isPartner(shape) for _label, held, _box in self._entries.values())

    @contextlib.contextmanager
    def scene_pass(self):
        outer = self._read is None
        if outer:
            self._read = set()
        try:
            yield self
        finally:
            if outer:
                read, self._read = self._read, None
                for serial in [serial for serial in self._entries if serial not in read]:
                    self._drop(serial)

    def corners(self, shape, placement):
        return placed_corners(self.box(shape), placement)

    def box(self, shape):
        label = _tshape_label(shape)
        for serial in self._files.get(label, ()):
            _label, held, box = self._entries[serial]
            if held.isPartner(shape):
                self._entries.move_to_end(serial)
                self._note(serial)
                return box
        box = geometric_box(shape, App.Placement())
        self._serial += 1
        self._entries[self._serial] = (label, shape, box)
        self._files.setdefault(label, []).append(self._serial)
        self._note(self._serial)
        while len(self._entries) > self.limit:
            self._drop(next(iter(self._entries)))
        return box

    def _note(self, serial):
        if self._read is not None:
            self._read.add(serial)

    def _drop(self, serial):
        label, _shape, _box = self._entries.pop(serial)
        serials = self._files[label]
        serials.remove(serial)
        if not serials:
            del self._files[label]


def outer_box(shape, slack=None):
    box = App.BoundBox(shape.BoundBox)
    box.enlarge(SLACK if slack is None else float(slack))
    return box
