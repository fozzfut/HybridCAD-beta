# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HybridDesign, the workbench of HybridCAD."""
VERSION = "0.3.1-perf"
MIN_FREECAD = (1, 1)


class HDError(Exception):
    def __init__(self, message, hint=""):
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self):
        return self.message if not self.hint else "%s (%s)" % (self.message, self.hint)


def log(msg):
    try:
        import FreeCAD
        FreeCAD.Console.PrintLog("[HD] %s\n" % msg)
    except Exception:
        print("[HD] %s" % msg)


def warn(msg):
    try:
        import FreeCAD
        FreeCAD.Console.PrintWarning("[HD] %s\n" % msg)
    except Exception:
        print("[HD] warning: %s" % msg)
