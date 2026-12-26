# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Hole: the numbers of a hole read from its feature and given to it anew (gui/panels/hole_edit_panel.py)."""
import FreeCAD as App

from hybriddesign import HDError, log
from hybriddesign.ops import context, geometry, hole, retry, solids

SEATS = ("None", "Counterbore", "Countersink")
THREADS = ("Hole Depth", "Dimension")
DRIVEN = ("Diameter", "Depth", "HoleCutDiameter", "HoleCutDepth", "HoleCutCountersinkAngle")


def sketch_of(h):
    profile = h.Profile[0] if isinstance(h.Profile, tuple) else h.Profile
    return profile if profile is not None and profile.isDerivedFrom("Sketcher::SketchObject") else None


def editable(obj):
    try:
        return (obj is not None and obj.TypeId == "PartDesign::Hole" and sketch_of(obj) is not None
                and obj.HoleCutType in SEATS and not obj.Tapered and obj.DepthType in ("Dimension", "ThroughAll")
                and obj.ThreadType in ("None",) + tuple(hole.THREAD_TYPES) and not obj.UseCustomThreadClearance
                and not (obj.Threaded and obj.ThreadDepthType not in THREADS) and not obj.DrillForDepth
                and (obj.DrillPoint == "Flat" or abs(float(obj.DrillPointAngle) - hole.DRILL_POINT_ANGLE) < 1e-6))
    except (AttributeError, ReferenceError):
        return False


def values(h):
    threaded, seat = h.ThreadType != "None", h.HoleCutType
    fit = "close" if h.ThreadFit in ("Close", "Fine") else "loose" if h.ThreadFit in ("Loose", "Coarse") else "normal"
    return dict(tap="tapped" if h.Threaded else "clearance" if threaded else "simple", fit=fit,
                thread=(h.ThreadType, str(h.ThreadSize)) if threaded else None, model_thread=bool(h.ModelThread),
                diameter=float(h.Diameter), through=h.DepthType == "ThroughAll", depth=float(h.Depth),
                drill_point="flat" if h.DrillPoint == "Flat" else "angled",
                counterbore=(float(h.HoleCutDiameter), float(h.HoleCutDepth)) if seat == "Counterbore" else None,
                countersink=(float(h.HoleCutDiameter), float(h.HoleCutCountersinkAngle)) if seat == "Countersink" else None)


def places(h):
    normal = geometry.global_placement(sketch_of(h)).Rotation.multVec(App.Vector(0, 0, 1))
    return hole.hole_centers(h), normal if h.Reversed else normal * -1.0


def _asked(diameter=None, thread=None, depth=None, through=False, counterbore=None, countersink=None, model_thread=False,
           drill_point=hole.DEFAULT_DRILL_POINT, tap=None, fit="normal"):
    tap = tap or ("tapped" if thread else "simple")
    drill = hole._check_numbers(depth, through, diameter, thread, tap, fit, drill_point, counterbore, countersink)
    return diameter, thread, tap, fit, model_thread, depth, through, drill, counterbore, countersink


def tool(h, **sizes):
    diameter, thread, tap, fit, _model, depth, through, drill, counterbore, countersink = _asked(**sizes)
    centres, down = places(h)
    return hole.bore(context.body_of(h), centres, down, diameter, thread, tap, fit, depth, through, drill, counterbore,
                     countersink)


def change(h, **sizes):
    asked = _asked(**sizes)
    doc, body, circles = h.Document, context.body_of(h), _circles(h)
    short = float(h.ThreadDepth) if h.Threaded and h.ThreadDepthType == "Dimension" else None
    for prop in DRIVEN:
        h.setExpression(prop, None)
    hole.give(h, *asked)
    if short is not None and h.Threaded:
        h.ThreadDepthType = "Dimension"
        h.ThreadDepth = short if h.DepthType == "ThroughAll" else min(short, float(h.Depth))
    diameter, thread = asked[:2]
    for sketch, index in circles:
        sketch.setDatum(index, App.Units.Quantity((hole.thread_diameter(thread) if thread else float(diameter)) / 2.0,
                                                  App.Units.Length))
    retry.run(doc, h)
    retry.check_single_solid(h, separates=True)
    base = h.BaseFeature
    if base is not None and h.Shape.Volume > base.Shape.Volume - 1e-9:
        raise HDError("%s does not reach the material" % h.Label, "Make it deeper")
    if len(solids.solids_of(h.Shape)) > 1:
        solids.separate_solids(body, inside=True)
    log("hole %s changed" % h.Label)
    return h


def _circles(h):
    sketch, was = sketch_of(h), values(h)
    if any(user is not h and user is not context.body_of(h) for user in sketch.InList):
        return []
    size = hole.thread_diameter(was["thread"]) if was["thread"] else was["diameter"]
    return [(sketch, i) for i, c in enumerate(sketch.Constraints)
            if c.Type == "Radius" and c.Driving and abs(c.Value * 2.0 - size) < 1e-6
            and not any(path.lstrip(".") in ("Constraints[%d]" % i, "Constraints.%s" % c.Name)
                        for path, _text in sketch.ExpressionEngine)]
