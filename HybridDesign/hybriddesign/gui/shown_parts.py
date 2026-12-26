# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a sketch, a plane, an axis or a point takes from the other parts in the view, taken where the view shows it."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import HDError
from hybriddesign.gui import selection
from hybriddesign.gui.panels import component_dialog
from hybriddesign.ops import context, geometry, refs, scratch
from hybriddesign.ops import sketch as sketch_ops

SAME_MM = 1e-5


class ShownPick(selection.Pick):
    __slots__ = ("said", "source")

    def __init__(self, pick, reference, element):
        super().__init__(reference, reference, element, element, pick.point)
        self.said, self.source = component_dialog.target_text(pick), pick


def place_of(sketch):
    shown = App.Placement(Gui.ActiveDocument.EditingTransform)
    return geometry.global_placement(sketch).multiply(shown.inverse())


def _same_place(first, a, second, b):
    if first.isPartner(second):
        one, other = a.multiply(first.Placement), b.multiply(second.Placement)
        return (one.Base - other.Base).Length <= SAME_MM and one.Rotation.isSame(other.Rotation, 1e-9)
    middles = [s.Point if s.ShapeType == "Vertex" else s.CenterOfGravity for s in (first, second)]
    return (a.multVec(middles[0]) - b.multVec(middles[1])).Length <= SAME_MM


def is_elsewhere(sketch, pick, place=None):
    owner = pick.owner
    if owner.Document is not sketch.Document:
        return True
    shown = pick.root.getSubObject(pick.path)
    own = owner.getSubObject(pick.element) if pick.element else owner.Shape
    if shown is None or own is None or shown.isNull() or own.isNull():
        return False
    place = place_of(sketch) if place is None else place
    return not _same_place(shown, place, own, geometry.global_placement(owner).multiply(owner.Placement.inverse()))


def _edges(pick):
    if not pick.element.startswith("Face"):
        return [pick.element]
    shape = scratch.mapless(pick.owner.Shape, False)
    border = sketch_ops.reference_edges(shape.getElement(pick.element))
    return ["Edge%d" % i for i, e in enumerate(shape.Edges, 1) if any(e.isSame(f) for f in border)]


def bring_in(sketch, picks, faces=False):
    place, groups = place_of(sketch), []
    for pick in picks:
        prefix = refs.split_path(pick.path)[0]
        names = [pick.element] if faces or not pick.element else _edges(pick)
        paths = next((g[1] for g in groups if g[0] is pick.root and g[2] == prefix), None)
        if paths is None:
            paths = []
            groups.append((pick.root, paths, prefix))
        paths.extend(prefix + name for name in names if prefix + name not in paths)
    return [refs.as_shown(context.body_of(sketch), root, paths, place) for root, paths, _prefix in groups]


def into(body, picks, made, place=None):
    out = []
    for pick in picks:
        if pick.owner.Document is body.Document:
            out.append(pick)
            continue
        key = pick.root.Name, "".join(refs.split_path(pick.path))
        if key not in made:
            if not pick.element:
                raise HDError("%s is in another file: pick a face, an edge or a vertex of it" % pick.owner.Label)
            reference, names = refs.as_shown(body, pick.root, [pick.path], place)
            made[key] = ShownPick(pick, reference, names[0])
        out.append(made[key])
    return out


def keep_used(made):
    used = []
    for pick in made.values():
        body = context.body_of(pick.owner)
        if any(user is not body for user in pick.owner.InList):
            used.append(pick.source)
        else:
            pick.owner.Document.removeObject(pick.owner.Name)
    made.clear()
    return used


def part_name(pick):
    here, steps, name = pick.root.Document, refs.split_path(pick.path)[0].split(".")[:-1], None
    if pick.owner.Document is not here:
        for i in range(len(steps)):
            step = pick.root.getSubObject(".".join(steps[:i + 1]) + ".", retType=1)
            if step is not None and step.Document is here:
                name = step.Label
    return name or (context.component_of(pick.owner) or context.body_of(pick.owner) or pick.owner).Label


def say(made_in, picks, what):
    from hybriddesign.gui import commands
    parts = list(dict.fromkeys(part_name(pick) for pick in picks))
    commands.answer("%s: %s in %s as shown now, a copy that does not follow later changes"
                    % (what, ", ".join(parts), component_dialog.object_text(made_in) if context.is_body(made_in)
                       else made_in.Label))
