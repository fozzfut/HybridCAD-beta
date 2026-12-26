# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The observers that keep a model whole while it is edited, in the window and in the agent's own FreeCAD without one."""
import importlib

import FreeCAD as App


WATCHERS = (
    ("hybriddesign.gui.undo_state", "install",
     "an Undo leaves the whole model to compute, and a hole with another size"),

    ("hybriddesign.ops.solids", "install_watcher", "the pieces of a cut will not outlive the body they follow"),

    ("hybriddesign.gui.face_watch", "install", "lost faces will not be looked for"),

    ("hybriddesign.gui.empty_watch", "install",
     "a Combine that leaves nothing and a sketch that is not solved will not be reported"),

    ("hybriddesign.ops.sketch_solver", "install", "a sketch may refuse a dimension or cross itself"),

    ("hybriddesign.ops.external_kinds", "install", "a line cut by Intersect may turn into an outline"),
    ("hybriddesign.gui.followed_files", "install", "a part of another file that is gone or was moved will not be reported"),

    ("hybriddesign.gui.pattern_links", "install", "the steps of a group pattern will not follow their source"),
)


def install():
    for module, function, without in WATCHERS:
        try:
            getattr(importlib.import_module(module), function)()
        except Exception as exc:
            App.Console.PrintWarning("[HD] %s: %s\n" % (without, exc))


def opened(doc):
    from hybriddesign.ops import broken, face_follow
    broken.remember(doc)
    face_follow.register_document(doc)
    while face_follow.remember_some(1000.0):
        pass
