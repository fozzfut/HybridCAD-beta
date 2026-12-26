# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Picks on imported objects become picks on bodies before a body command runs."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import log
from hybriddesign.gui import selection
from hybriddesign.gui.selection import Pick
from hybriddesign.ops import context, external, geometry


COMMANDS = frozenset(("HD_Extrude", "HD_Revolve", "HD_Hole", "HD_PressPull", "HD_Fillet", "HD_Chamfer",
                      "HD_CreateSketch",
                      "HD_Combine", "HD_SplitBody", "HD_Shell", "HD_Draft", "HD_Scale", "HD_MoveSeam",
                      "HD_RectangularPattern", "HD_CircularPattern", "HD_Mirror",

                      "HD_TransformToComponent",

                      "HD_DeleteFace"))


def _kind(element):
    return "".join(ch for ch in element if ch.isalpha())


def _signature(sub):
    if sub.ShapeType == "Vertex":
        return App.Vector(sub.Point), 0.0
    if sub.ShapeType == "Edge":
        return App.Vector(sub.CenterOfMass), sub.Length
    return App.Vector(sub.CenterOfMass), sub.Area


def _placed_copy(element, frame):
    element = element.copy()
    element.Placement = frame.multiply(element.Placement)
    return element


def _world_element(obj, name):
    shape = external.shape_of(obj)
    if shape is None:
        return None
    element = shape.getElement(name)
    parent = context.parent_container(obj)
    if parent is None:
        return element
    try:
        frame = geometry.global_placement(parent)
    except Exception:
        frame = parent.Placement
    return _placed_copy(element, frame)


def _same_named(world_element, bodies, name, tol):
    kind = world_element.ShapeType
    if not name or _kind(name) != kind:
        return None
    centre, size = _signature(world_element)
    for body in bodies:
        try:
            shape = body.Shape
            item = shape.getElement(name)
            if item is None or item.isNull() or item.ShapeType != kind:
                continue

            frame = geometry.global_placement(body).multiply(shape.Placement.inverse())
            c, s = _signature(_placed_copy(item, frame))
        except Exception:
            continue
        if (c - centre).Length + abs(s - size) <= tol:
            return body
    return None


def matching_element(world_element, bodies, hint=""):
    kind = world_element.ShapeType
    tol = max(1e-6, 1e-6 * max(1.0, world_element.BoundBox.DiagonalLength))
    body = _same_named(world_element, bodies, hint, tol)
    if body is not None:
        return body, hint
    centre, size = _signature(world_element)
    best = None
    for body in bodies:
        shape = geometry.global_shape(body)
        items = {"Face": shape.Faces, "Edge": shape.Edges, "Vertex": shape.Vertexes}.get(kind, [])
        for index, item in enumerate(items, 1):
            c, s = _signature(item)
            score = (c - centre).Length + abs(s - size)
            if best is None or score < best[0]:
                best = (score, body, "%s%d" % (kind, index))
    if best is None or best[0] > max(tol, 1e-3):
        return None, ""
    return best[1], best[2]


def convert(doc, picks):
    picks = selection.through_body_links(picks)
    owners = []
    for p in picks:
        if external.convertible(p.owner) and all(p.owner is not o for o in owners):
            owners.append(p.owner)
    if not owners:
        return list(picks)

    wanted = []
    for p in picks:
        element = None
        if p.element and any(p.owner is o for o in owners):
            try:
                element = _world_element(p.owner, p.element)
            except Exception:
                element = None
        wanted.append(element)
    own = App.getActiveTransaction() is None
    if own:
        doc.openTransaction("HD Turn into Body")
    try:
        made = {}
        for owner in owners:
            made[id(owner)] = external.to_bodies(owner, doc)
    except Exception:
        if own:
            doc.abortTransaction()
        raise
    if own:
        doc.commitTransaction()
    out = []
    for p, element in zip(picks, wanted):
        bodies = made.get(id(p.owner))
        if bodies is None:
            out.append(p)
            continue
        body, name = (bodies[0], "")
        if element is not None:
            body, name = matching_element(element, bodies, p.element)
            if body is None:
                body, name = bodies[0], ""
        out.append(Pick(body, body, name, name, p.point))
    try:
        from hybriddesign.gui import linked
        with linked.quiet():
            Gui.Selection.clearSelection()
            for p in out:
                Gui.Selection.addSelection(doc.Name, p.owner.Name, p.element)
    except Exception as exc:
        log("could not re-select the converted picks: %s" % exc)
    log("picks on %s now on %s" % (", ".join(o.Label for o in owners),
                                   ", ".join(b.Label for bodies in made.values() for b in bodies)))
    return out


def for_command(name, doc, picks):
    if name not in COMMANDS:
        return picks
    return convert(doc, picks)
