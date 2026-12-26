# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A Revolve that is there with another angle, side or axis (gui/panels/revolve_edit_panel.py): a Revolution or a Groove, HybridDesign's or FreeCAD's own."""
from hybriddesign import HDError, log
from hybriddesign.ops import body_ways, context, driven, extrude, geometry, refs, retry, solids

KINDS = ("PartDesign::Revolution", "PartDesign::Groove")
DRIVEN = ("Angle", "Angle2")


def read(f):
    if getattr(f, "TypeId", "") not in KINDS or context.body_of(f) is None or not f.Profile or not f.ReferenceAxis:
        return None
    side = str(getattr(f, "SideType", ""))
    if str(f.Type) not in ("Angle", "TwoAngles") or side == "Two sides" and str(f.Type2) != "Angle":
        return None
    direction = ("two" if side == "Two sides" or f.Type == "TwoAngles"
                 else "symmetric" if side == "Symmetric" or f.Midplane else "one")
    angle = driven.now(f, "Angle")
    subs = [s for s in f.ReferenceAxis[1] if s]
    return dict(axis=(f.ReferenceAxis[0], subs[0] if subs else ""), direction=direction, flip=bool(f.Reversed),
                angle=driven.part(angle, 2) if direction == "symmetric" else angle, angle2=driven.now(f, "Angle2"))


def cuts(f):
    return f.TypeId == "PartDesign::Groove"


def profile_of(f):
    link = f.Profile
    return (link[0], [s for s in link[1] if s]) if isinstance(link, (tuple, list)) else (link, [])


class Axis(object):
    def __init__(self, f):
        place = geometry.global_placement(context.body_of(f))
        self.line = place.multVec(f.Base), place.Rotation.multVec(f.Axis)


def change(f, axis=None, angle=360.0, angle2=0.0, direction="one", flip=False):
    doc, body, was = f.Document, context.body_of(f), f.ReferenceAxis[0]
    problem = extrude.revolve_problem(profile_of(f), axis if axis is not None else Axis(f), angle, direction=direction,
                                      angle2=angle2)
    if problem:
        raise HDError(*problem)
    if axis is not None:
        ax = extrude._axis_reference(body, axis)
        if ax.obj is f or f in ax.obj.OutListRecursive:
            raise HDError("%s is made of %s" % (ax.obj.Label, f.Label), "Pick an axis that is there before it")
        f.ReferenceAxis = ax.as_link() if ax.subs else (ax.obj, [""])
    for prop in DRIVEN:
        f.setExpression(prop, None)
    extrude.give_angles(f, angle, angle2, direction, flip)
    retry.run(doc, f)
    retry.check_single_solid(f, separates=True)
    base = f.BaseFeature.Shape.Volume if f.BaseFeature is not None and not f.BaseFeature.Shape.isNull() else 0.0
    if cuts(f) and f.Shape.Volume > base - extrude.TOL:
        raise HDError("%s does not cut %s any more" % (f.Label, body.Label), "Turn it another way, or further")
    if not cuts(f) and extrude._adds_nothing(f):
        raise HDError("%s adds nothing to %s" % (f.Label, body.Label), "Turn it another way, or further")
    if len(solids.solids_of(f.Shape)) > 1:
        solids.separate_solids(body, inside=True)
    if axis is not None and was in refs.collect_unused(body):
        body_ways.drop_unused(f, [was])
    log("revolve %s changed" % f.Label)
    return f
