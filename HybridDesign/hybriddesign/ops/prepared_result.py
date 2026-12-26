# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Transfer one validated pure build into its feature's immediate recompute."""
from contextlib import contextmanager


_ATTRIBUTE = "_hd_prepared_result"


class PreparedResult:
    __slots__ = ("_data",)

    def __init__(self, source, parameters, result):
        self._data = (source, parameters, result,
                      tuple(source.Placement.toMatrix().A), source.Orientation)

    def clear(self):
        self._data = None

    def take(self, source, parameters):
        data, self._data = self._data, None
        if data is None:
            return None
        original, wanted, result, placement, orientation = data
        try:
            if (parameters == wanted and original.isEqual(source)
                    and source.Orientation == orientation
                    and tuple(source.Placement.toMatrix().A) == placement):
                return result
        except Exception:
            pass
        return None


def clear(proxy):
    prepared = proxy.__dict__.pop(_ATTRIBUTE, None)
    if prepared is not None:
        prepared.clear()


def take(proxy, source, parameters):
    prepared = proxy.__dict__.pop(_ATTRIBUTE, None)
    return prepared.take(source, parameters) if prepared is not None else None


@contextmanager
def during_recompute(proxy, prepared):
    clear(proxy)
    setattr(proxy, _ATTRIBUTE, prepared)
    try:
        yield
    finally:
        if getattr(proxy, _ATTRIBUTE, None) is prepared:
            clear(proxy)
        prepared.clear()
