# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""An operation left out of its part (Suppressed) and counted again, without the later ones reading another thing for it."""
from hybriddesign.ops import delete, readings


def _as_it_is(_reader, _prop, _gone, _left):
    return False


def set_suppressed(obj, on):
    if bool(obj.Suppressed) == bool(on):
        return
    read = readings.Readings(delete._later([obj], []), [obj], delete._counts)
    read.links = []
    obj.Suppressed = bool(on)
    with read.kept(_as_it_is):
        obj.Document.recompute()
