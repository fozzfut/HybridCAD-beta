# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""End a helper process of HybridDesign's at once (no imports: the windows that say what FreeCAD is doing run without it)."""
import os
import sys


def end_process(code=0):
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k32.TerminateProcess(ctypes.c_void_p(-1), code)
    os._exit(code)
