# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Closing a B-spline without leaving a corner."""
import math

import FreeCAD as App
import Part

from hybriddesign import HDError


CLOSED_TOL = 1e-6

SMOOTH = 1e-6


def is_bspline(geometry):
    return isinstance(geometry, Part.BSplineCurve)


def knots_of(spline):
    return [App.Vector(spline.value(k)) for k in spline.getKnots()]


def is_closed(spline, tol=CLOSED_TOL):
    if spline.isPeriodic():
        return True
    points = knots_of(spline)
    if len(points) < 3:
        return False
    return (points[0] - points[-1]).Length <= tol


def tangent_break(spline):
    if not is_closed(spline):
        return None
    if spline.isPeriodic():
        first, last = spline.FirstParameter, spline.LastParameter
        before = spline.tangent(last)[0]
        after = spline.tangent(first)[0]
    else:
        before = spline.tangent(spline.LastParameter)[0]
        after = spline.tangent(spline.FirstParameter)[0]
    a, b = App.Vector(after), App.Vector(before)
    if a.Length < 1e-12 or b.Length < 1e-12:
        return None
    return float(a.getAngle(b))


def periodic_through(points):
    pts = [App.Vector(p) for p in points]
    if len(pts) > 2 and (pts[0] - pts[-1]).Length <= CLOSED_TOL:
        pts = pts[:-1]
    if len(pts) < 3:
        raise HDError("A closed spline needs at least three points",
                      "Draw more points before closing it")
    spline = Part.BSplineCurve()
    spline.interpolate(pts, PeriodicFlag=True)
    return spline


def deviation_at(old, new, samples=64):
    worst, where = 0.0, None
    shape = old.toShape()
    first, last = new.FirstParameter, new.LastParameter
    for i in range(samples + 1):
        point = new.value(first + (last - first) * i / float(samples))
        try:
            distance = float(shape.distToShape(Part.Vertex(point))[0])
        except Exception:
            continue
        if distance > worst:
            worst, where = distance, point
    return worst, where


def deviation(old, new, samples=64):
    return deviation_at(old, new, samples)[0]


def closed_splines(sketch):
    out = []
    for index, geometry in enumerate(sketch.Geometry):
        if not is_bspline(geometry) or geometry.isPeriodic():
            continue
        if is_closed(geometry):
            out.append((index, geometry))
    return out


GEO_UNDEF = -2000

END_POS = (1, 2)


def _constraints_on(sketch, geo_id):
    return [c for c in sketch.Constraints if geo_id in (c.First, c.Second, c.Third)]


def _refs(constraint):
    return ((constraint.First, constraint.FirstPos),
            (constraint.Second, constraint.SecondPos),
            (constraint.Third, constraint.ThirdPos))


def describe_constraint(constraint):
    others = [str(geo) for geo, _pos in _refs(constraint)
              if geo != GEO_UNDEF and geo >= 0]
    name = constraint.Name or constraint.Type
    return "%s (geometry %s)" % (name, ", ".join(others)) if others else name


def _copy_constraint(constraint):
    import Sketcher
    forms = []

    if constraint.Third != GEO_UNDEF:
        forms.append((constraint.Type, constraint.First, constraint.FirstPos,
                      constraint.Second, constraint.SecondPos, constraint.Third, constraint.ThirdPos))
    if constraint.SecondPos:
        forms.append((constraint.Type, constraint.First, constraint.FirstPos,
                      constraint.Second, constraint.SecondPos))
    if constraint.Second != GEO_UNDEF:
        forms += [(constraint.Type, constraint.First, constraint.FirstPos, constraint.Second),
                  (constraint.Type, constraint.First, constraint.Second)]
    forms += [(constraint.Type, constraint.First, constraint.FirstPos, constraint.Value),
              (constraint.Type, constraint.First, constraint.Value),
              (constraint.Type, constraint.First, constraint.FirstPos),
              (constraint.Type, constraint.First)]
    for args in forms:
        try:
            fresh = Sketcher.Constraint(*args)
        except Exception:
            continue
        try:
            fresh.First, fresh.FirstPos = constraint.First, constraint.FirstPos
            fresh.Second, fresh.SecondPos = constraint.Second, constraint.SecondPos
            fresh.Third, fresh.ThirdPos = constraint.Third, constraint.ThirdPos
        except Exception:
            return None
        for field in ("Value", "Name", "Driving", "IsActive", "LabelDistance", "LabelPosition",
                      "InVirtualSpace"):
            try:
                setattr(fresh, field, getattr(constraint, field))
            except Exception:
                pass
        return fresh
    return None


def _geometry_ids(sketch):
    try:
        return dict((index, sketch.getGeometryId(index)) for index in range(len(sketch.Geometry)))
    except Exception:
        return None


def _split_constraints(sketch, geo_id):
    carried, lost = [], []
    for constraint in sketch.Constraints:
        if geo_id not in (constraint.First, constraint.Second, constraint.Third):
            continue
        if constraint.Type == "InternalAlignment":
            continue
        if any(geo == geo_id and pos in END_POS for geo, pos in _refs(constraint)):
            lost.append(describe_constraint(constraint))
            continue
        copy = _copy_constraint(constraint)
        if copy is None:
            lost.append(describe_constraint(constraint))
        else:
            carried.append(copy)
    return carried, lost


def _readd(sketch, carried, geo_id, new_id, before_ids, after_ids):
    kept, lost = 0, []
    index_of = None
    if before_ids is not None and after_ids is not None:
        index_of = dict((ident, index) for index, ident in after_ids.items())

    def remap(geo):
        if geo == GEO_UNDEF or geo < 0:
            return geo
        if geo == geo_id:
            return new_id
        if index_of is None:
            return None
        return index_of.get(before_ids.get(geo))

    for constraint in carried:
        moved = [remap(geo) for geo, _pos in _refs(constraint)]
        if None in moved:
            lost.append(describe_constraint(constraint))
            continue
        constraint.First, constraint.Second, constraint.Third = moved
        try:
            sketch.addConstraint(constraint)
            kept += 1
        except Exception as exc:
            App.Console.PrintLog("[HD] constraint not carried over: %s\n" % exc)
            lost.append(describe_constraint(constraint))
    return kept, lost


def make_periodic(sketch, geo_id):
    geometry = sketch.Geometry
    if geo_id < 0 or geo_id >= len(geometry):
        raise HDError("There is no geometry %d in %s" % (geo_id, sketch.Label), "Pick the spline again")
    spline = geometry[geo_id]
    if not is_bspline(spline):
        raise HDError("%s is not a B-spline" % type(spline).__name__,
                      "Pick a B-spline drawn through knots")
    if spline.isPeriodic():
        raise HDError("This spline is already closed smoothly", "Nothing to do")
    if not is_closed(spline):
        raise HDError("This spline is not closed",
                      "Close it on its start point first, then make the closure smooth")
    before = tangent_break(spline)
    construction = sketch.getConstruction(geo_id) if hasattr(sketch, "getConstruction") else False
    new_spline = periodic_through(knots_of(spline))
    moved = deviation(spline, new_spline)
    carried, lost = _split_constraints(sketch, geo_id)
    before_ids = _geometry_ids(sketch)

    try:
        sketch.deleteUnusedInternalGeometry(geo_id)
    except Exception as exc:
        App.Console.PrintLog("[HD] spline internal geometry not removed: %s\n" % exc)
    sketch.delGeometry(geo_id)
    new_id = sketch.addGeometry(new_spline, construction)
    try:
        sketch.exposeInternalGeometry(new_id)
    except Exception as exc:
        App.Console.PrintLog("[HD] spline poles not exposed: %s\n" % exc)
    kept, refused = _readd(sketch, carried, geo_id, new_id, before_ids, _geometry_ids(sketch))
    lost.extend(refused)
    after = tangent_break(sketch.Geometry[new_id])
    return {"geo_id": new_id, "before": before, "after": after,
            "removed_constraints": len(lost), "lost_constraints": lost,
            "kept_constraints": kept, "deviation": moved}


def _constraint_line(report):
    lost = report.get("lost_constraints") or []
    kept = report.get("kept_constraints") or 0
    text = ""
    if kept:
        text += "; %d constraint%s kept" % (kept, "" if kept == 1 else "s")
    if lost:
        text += ("; %d constraint%s of the old ends removed: %s"
                 % (len(lost), "" if len(lost) == 1 else "s", ", ".join(lost)))
    return text


def smooth_report(report):
    before = report.get("before")
    after = report.get("after")
    text = "Closure smooth: the corner of %.1f deg is gone (%.4f deg left)" % (
        math.degrees(before or 0.0), math.degrees(after or 0.0))
    text += _constraint_line(report)
    moved = report.get("deviation")
    if moved is not None:
        text += "; the curve moved %.6f mm" % moved
    return text
