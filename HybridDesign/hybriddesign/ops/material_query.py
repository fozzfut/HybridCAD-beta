# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Conservative spatial rejection before exact material intersections."""
import math
from itertools import product

import FreeCAD as App

from hybriddesign.ops import geometry


def _bounds(shape):
    try:
        box = shape.optimalBoundingBox(False, True)
        values = (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)
        if (all(math.isfinite(v) for v in values)
                and all(values[i] <= values[i + 3] for i in range(3))):
            return values
    except Exception:
        pass
    return None


def _disjoint(a, b):
    return (a is not None and b is not None
            and any(a[i + 3] < b[i] - 1e-6 or b[i + 3] < a[i] - 1e-6 for i in range(3)))


def _world_bounds(obj, shape, bounds=None):
    bounds = _bounds(shape) if bounds is None else bounds
    if bounds is None:
        return None
    try:
        location = geometry.global_placement(obj)
        if tuple(location.toMatrix().A) == tuple(shape.Placement.toMatrix().A):
            return bounds

        delta = location.multiply(shape.Placement.inverse())
        corners = [delta.multVec(App.Vector(*p)) for p in product(
            (bounds[0], bounds[3]), (bounds[1], bounds[4]), (bounds[2], bounds[5]))]
        values = tuple(min(p[i] for p in corners) for i in range(3)) + tuple(
            max(p[i] for p in corners) for i in range(3))
        if not all(math.isfinite(v) for v in values):
            return None

        scale = max(abs(v) for v in bounds + values + tuple(delta.Base))
        margin = scale * 1e-14 + 1e-9
        return tuple(v - margin if i < 3 else v + margin for i, v in enumerate(values))
    except Exception:
        return None


def local_bounds(shape):
    return _bounds(shape)


def world_bounds(obj, shape, bounds=None):
    return _world_bounds(obj, shape, bounds)


def bounds_of(shape):
    return _bounds(shape)


def disjoint(a, b):
    return _disjoint(a, b)


def located(obj, shape=None):
    shape = obj.Shape if shape is None else shape
    where = geometry.global_placement(obj)
    if max(where.Base.Length, shape.Placement.Base.Length) > 1e6:
        return geometry.global_shape(obj)
    delta = where.multiply(shape.Placement.inverse())
    return shape.transformed(delta.toMatrix(), False)


def rough_world_box(obj, margin=0.0):
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return None
    box = shape.BoundBox
    if not box.isValid():
        return None
    location = geometry.global_placement(obj)
    delta = location.multiply(shape.Placement.inverse())
    out = App.BoundBox()
    for p in product((box.XMin, box.XMax), (box.YMin, box.YMax), (box.ZMin, box.ZMax)):
        out.add(delta.multVec(App.Vector(*p)))
    if margin:
        out.enlarge(margin * out.DiagonalLength + 1.0)
    return out


def intersections(tool, objects, volume_tol, on_error=None):
    if tool is None or tool.isNull():
        return
    tool_bounds = _bounds(tool)

    local = {}
    for obj in objects:
        try:
            shape = getattr(obj, "Shape", None)
            if shape is None or shape.isNull() or not shape.Solids:
                continue
            bounds = None
            if tool_bounds is not None:
                owner = getattr(obj, "body", None) or obj
                if id(owner) not in local:
                    local[id(owner)] = (owner, _bounds(shape))
                bounds = _world_bounds(obj, shape, local[id(owner)][1])
            if _disjoint(tool_bounds, bounds):
                continue
            hit = tool.common(located(obj, shape))
            if hit.Volume > volume_tol:
                yield obj, hit
        except Exception as exc:
            if on_error is not None:
                on_error(obj, exc)
