# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The parts of a design at every place they stand in it, and which of them come near each other: what the Interference check looks at."""
import FreeCAD as App
import Part

from hybriddesign.ops import bom, context, geometry

SLACK = 1e-4


class Placed(object):
    __slots__ = ("path", "root", "sub", "key", "matrix", "box")

    def __init__(self, path, root, sub, key, matrix, box):
        self.path, self.root, self.sub, self.key, self.matrix, self.box = path, root, sub, key, matrix, box

    @property
    def label(self):
        return self.path[-1]


def _hidden(obj):
    return not getattr(obj, "Visibility", True)


def places(tops):
    out = []

    def walk(root, sub, obj, labels):
        if len(labels) > 30:
            return
        target = bom._target(obj)
        if target is None:
            return
        count = int(getattr(obj, "ElementCount", 0) or 0) if obj.TypeId == "App::Link" else 0
        shown = list(getattr(obj, "VisibilityList", ()) or ())
        for i in range(count) if count else (None,):
            if i is not None and i < len(shown) and not shown[i]:
                continue
            here, names = (sub, labels) if i is None else ("%s%d." % (sub, i), labels[:-1] + ["%s %d" % (labels[-1], i + 1)])
            if bom._is_assembly(target):
                for kid in target.Group:
                    if not context.is_source(kid) and not _hidden(kid):
                        walk(root, here + kid.Name + ".", kid, names + [kid.Label])
            elif target.TypeId == "App::Part" or bom._is_solid(target):
                out.append((tuple(names), root, here, target))
    for top in tops:
        if not _hidden(top) and top.TypeId not in ("App::Origin", "Spreadsheet::Sheet", "App::VarSet"):
            walk(top, "", top, [top.Label])
    return out


def parts(tops):
    found, shapes = [], {}
    for path, root, sub, target in places(tops):
        key = "%s.%s" % (target.Document.Name, target.Name)
        try:
            shape, matrix = Part.getShape(root, sub, retType=1, noElementMap=True)[:2]
            shape = geometry.unnamed(shape)
        except Exception:
            continue
        if shape.isNull() or not shape.Solids:
            continue
        if key not in shapes:
            shapes[key] = Part.Shape(shape)
            shapes[key].Placement = App.Placement()
        found.append(Placed(path, root, sub, key, matrix, shapes[key].BoundBox.transformed(matrix)))
    return found, shapes


def near(placed):
    order = sorted(range(len(placed)), key=lambda i: placed[i].box.XMin)
    out, open_ = [], []
    for i in order:
        a = placed[i].box
        open_ = [j for j in open_ if placed[j].box.XMax >= a.XMin - SLACK]
        for j in open_:
            b = placed[j].box
            if (a.YMin <= b.YMax + SLACK and b.YMin <= a.YMax + SLACK
                    and a.ZMin <= b.ZMax + SLACK and b.ZMin <= a.ZMax + SLACK):
                out.append((min(i, j), max(i, j)))
        open_.append(i)
    return sorted(out)
