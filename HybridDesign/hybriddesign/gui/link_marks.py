# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A copy of a part is not to be computed again because the original was put somewhere else."""
from hybriddesign import main_thread

_observer = [None]


def _unmarked_links(obj):
    return [link for link in obj.InList
            if link.hasExtension("App::LinkBaseExtension") and getattr(link, "LinkedObject", None) == obj
            and not getattr(link, "LinkTransform", True) and "Touched" not in link.State]


class _Observer(object):
    HD_COPY_SLOTS = {"slotBeforeChangeObject": main_thread.COPY_SKIP, "slotChangedObject": main_thread.COPY_SKIP,
                     "slotRecomputedObject": main_thread.COPY_SKIP}

    def __init__(self):
        self.moved, self.links = [], []

    def slotBeforeChangeObject(self, obj, prop):
        if prop == "Placement":
            self.moved, self.links = [obj], _unmarked_links(obj)

    def slotChangedObject(self, obj, prop):
        if not self.links or prop == "Placement":
            return
        if prop == "_LinkTouched" and obj in self.links:
            obj.purgeTouched()
            self.moved.append(obj)
            self.links.extend(_unmarked_links(obj))
        elif obj in self.moved:
            self.links = []

    def slotRecomputedObject(self, obj):
        self.links = []


def start():
    if _observer[0] is None:
        _observer[0] = _Observer()
        main_thread.add_app_observer(_observer[0])


def stop():
    if _observer[0] is not None:
        main_thread.remove_app_observer(_observer[0])
        _observer[0] = None
