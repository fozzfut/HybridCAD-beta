# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sketch Dimension: the click that places the number places it."""
import re

import FreeCAD as App
import FreeCADGui as Gui
import Part

STEP = re.compile(r"Add .*constraints?$")
NEAR = 1e-6
NOTHING = -2000

_off = [None]


def at_work():
    step = App.getActiveTransaction()
    return step is not None and STEP.match(step[0]) is not None


def released(selection):
    from hybriddesign.gui import sketchmode
    sketch = sketchmode.editing_sketch() if at_work() else None
    if sketch is None:
        return False
    picked = _picked(sketch)
    if len(picked) == 1:
        under = "".join(Gui.Selection.getPreselection().SubElementNames[:1]).rpartition(".")[2]
        if under not in _idle_axes(sketch, *picked.pop()):
            return False
    elif not picked:
        return False
    Gui.Selection.clearPreselection()
    if selection.selectionEnabled.getValue():
        selection.selectionEnabled.setValue(False)
        _off[0] = selection
    return True


def restore():
    selection, _off[0] = _off[0], None
    if selection is not None and App.getActiveTransaction() is not None:
        selection.selectionEnabled.setValue(True)


def _picked(sketch):
    made = sketch.Constraints[-1]
    ends = [(made.First, made.FirstPos), (made.Second, made.SecondPos)]
    ends = [end for end in ends if end[0] != NOTHING]
    names = [name for picks in Gui.Selection.getSelectionEx() for name in picks.SubElementNames]
    if len(names) > 1:
        return set(names)
    others = {end for end in ends if end != (-1, 1)}
    if len(others) < len(ends):
        return others
    return {(curve, 0) for curve, _end in others}


def _idle_axes(sketch, curve, end):
    if end:
        centre = sketch.getPoint(curve, end)
    else:
        shape = sketch.Geometry[curve] if curve >= 0 else sketch.ExternalGeo[-curve - 1]
        centre = getattr(shape, "Center", None)
        if centre is None:
            if not isinstance(shape, Part.LineSegment):
                return ()
            a, b = shape.StartPoint, shape.EndPoint
            near = NEAR * max(a.distanceToPoint(b), 1.0)
            return [name for name, along, off in (("H_Axis", b.x - a.x, (a.y, b.y)), ("V_Axis", b.y - a.y, (a.x, b.x)))
                    if abs(along) < near or max(map(abs, off)) < near]
    return [name for name, off in (("H_Axis", centre.y), ("V_Axis", centre.x)) if abs(off) < NEAR]
