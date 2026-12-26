# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A feature that refuses to rebuild says why in ONE line of the Report view."""
import functools


class Refused(ValueError):
    pass


def one_line(*classes):
    classes = classes or (Refused,)

    def wrap(execute):
        @functools.wraps(execute)
        def run(self, obj):
            from hybriddesign.ops import fillet_feature
            quiet = fillet_feature._QUIET
            quiet.release()
            try:
                execute(self, obj)
            except classes:
                quiet.hold()
                raise
        return run
    return wrap
