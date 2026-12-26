# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""FreeCAD's joints are prepared as their module, JointObject, is imported - with a window and without one."""
import importlib.util
import sys

NAME = "JointObject"


class Finder(object):
    def find_spec(self, name, path=None, target=None):
        if name != NAME:
            return None
        sys.meta_path.remove(self)
        try:
            spec = importlib.util.find_spec(name)
        finally:
            sys.meta_path.insert(0, self)
        run = getattr(getattr(spec, "loader", None), "exec_module", None)
        if run is None:
            return spec

        def exec_module(module):
            run(module)
            try:
                prepare()
            except Exception as exc:
                from hybriddesign import log
                log("FreeCAD's joints were not prepared: %s: %s" % (type(exc).__name__, exc))
        spec.loader.exec_module = exec_module
        return spec


def prepare():
    module = sys.modules.get(NAME)
    if module is not None and hasattr(module, "Joint"):
        from hybriddesign.ops import joint_facing, joints
        joints.follow_first(module)
        joint_facing.install()


def install():
    if not any(isinstance(finder, Finder) for finder in sys.meta_path):
        sys.meta_path.insert(0, Finder())
    prepare()
