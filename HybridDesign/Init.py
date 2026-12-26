# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
class HDJointFinder(object):
    def find_spec(self, name, path=None, target=None):
        import sys
        if name != "JointObject":
            return None
        if self in sys.meta_path:
            sys.meta_path.remove(self)
        try:
            from hybriddesign import joint_import
            joint_import.install()
        except Exception as exc:
            import FreeCAD
            FreeCAD.Console.PrintLog("[HD] FreeCAD's joints are not prepared: %s\n" % exc)
            return None
        return next(f for f in sys.meta_path if isinstance(f, joint_import.Finder)).find_spec(name, path, target)


import sys
sys.meta_path.insert(0, HDJointFinder())
