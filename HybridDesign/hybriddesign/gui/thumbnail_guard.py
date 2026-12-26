# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A file saved twice from a document without a 3D view must not lose its colours (a FreeCAD 26.3 bug, guarded)."""
import os

import FreeCAD as App

from hybriddesign import log
from hybriddesign.ops import independent as fcstd

_observer = [None]
STATS = {"repaired": 0}


def repair(path):
    if not path or not os.path.isfile(path) or not fcstd.thumbnail_empty(path):
        return False
    from hybriddesign.gui import independent
    fcstd.rewrite(path, thumbnail=independent.blank_png())
    STATS["repaired"] += 1
    log("%s: its empty thumbnail would have emptied the colours at this save; a blank one put in" % path)
    return True


class _Observer(object):
    def slotStartSaveDocument(self, doc, filename):
        try:
            if filename and doc.FileName and fcstd.norm(filename) == fcstd.norm(doc.FileName):
                repair(filename)
        except Exception as exc:
            App.Console.PrintWarning("[HD] the thumbnail of %s was not checked before saving: %s\n" % (doc.Label, exc))


def install():
    if _observer[0] is not None:
        return
    from hybriddesign import main_thread
    obs = _Observer()
    main_thread.add_app_observer(obs)
    _observer[0] = obs
