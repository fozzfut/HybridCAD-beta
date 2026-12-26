# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""FreeCAD's save takes an old error number for its own: after one "Access denied" anywhere no document could be saved."""
import ctypes
import os

_observer = [None]


def clear():
    number = ctypes.CDLL("ucrtbase")._errno
    number.restype = ctypes.POINTER(ctypes.c_int)
    number()[0] = 0


class _Observer(object):
    def slotStartSaveDocument(self, doc, filename):
        clear()


def install():
    if _observer[0] is None and os.name == "nt":
        from hybriddesign import main_thread
        _observer[0] = _Observer()
        main_thread.add_app_observer(_observer[0])
