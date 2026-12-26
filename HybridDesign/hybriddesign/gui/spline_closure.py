# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A B-spline closed on its start point stops leaving a corner."""
import math

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore

from hybriddesign import HDError
from hybriddesign.ops import sketch_spline

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "SplineClosure"
SMOOTH = "Smooth"
SHARP = "Sharp"
POLL_MS = 400


def closure_mode():
    value = App.ParamGet(PARAM).GetString(KEY, SMOOTH)
    return SHARP if value == SHARP else SMOOTH


def set_closure_mode(value):
    App.ParamGet(PARAM).SetString(KEY, SHARP if value == SHARP else SMOOTH)


def fingerprint(spline):
    try:
        return tuple(sorted((round(p.x, 6), round(p.y, 6), round(p.z, 6))
                            for p in sketch_spline.knots_of(spline)))
    except Exception:
        return None


def sharp_now(sketch):
    if sketch is None:
        return set()
    try:
        return set(f for f in (fingerprint(g) for _i, g in sketch_spline.closed_splines(sketch))
                   if f is not None)
    except Exception:
        return set()


def dependents(sketch):
    out = []
    if sketch is None:
        return out
    for obj in getattr(sketch, "InList", ()) or ():
        if getattr(obj, "TypeId", "") in ("PartDesign::Body", "App::Part", "App::Origin",
                                          "App::DocumentObjectGroup"):
            continue
        try:
            shape = getattr(obj, "Shape", None)
            if shape is not None and not shape.isNull():
                out.append(obj.Label)
        except Exception:
            continue
    return out


def pending_splines(sketch, skip=()):
    if sketch is None:
        return []
    try:
        found = sketch_spline.closed_splines(sketch)
    except Exception as exc:
        App.Console.PrintLog("[HD] spline closure could not be read: %s\n" % exc)
        return []
    if skip:
        found = [(i, g) for i, g in found if fingerprint(g) not in skip]
    return found


def blocked_line(sketch, built_on, pending):
    worst = 0.0
    for _geo, geometry in pending:
        worst = max(worst, sketch_spline.tangent_break(geometry) or 0.0)
    return ("%d spline%s in %s still close%s with a corner of %.1f deg, left alone because %s "
            "%s built on this sketch. Close Spline makes the closure smooth when you want it."
            % (len(pending), "" if len(pending) == 1 else "s", sketch.Label,
               "s" if len(pending) == 1 else "", math.degrees(worst),
               ", ".join(built_on), "is" if len(built_on) == 1 else "are"))


def auto_smooth(sketch, skip=()):
    pending = pending_splines(sketch, skip)
    if not pending:
        return ""
    built_on = dependents(sketch)
    if built_on:
        return blocked_line(sketch, built_on, pending)
    problems = []
    return report_line(smooth_sketch(sketch, skip=skip, problems=problems), problems)


def smooth_sketch(sketch, transaction=True, skip=(), problems=None):
    pending = pending_splines(sketch, skip)
    if not pending:
        return []
    doc = sketch.Document
    if transaction:
        doc.openTransaction("HD Smooth Closure")
    reports = []
    try:
        for geo_id, _geometry in sorted(pending, key=lambda pair: -pair[0]):
            try:
                reports.append(sketch_spline.make_periodic(sketch, geo_id))
            except HDError as exc:
                say_problem(problems, "spline %d: %s" % (geo_id, exc.message))
            except Exception as exc:
                say_problem(problems, "spline %d: %s" % (geo_id, exc))
        if not reports:
            if transaction:
                doc.abortTransaction()
            return []
        doc.recompute()
    except Exception as exc:
        if transaction:
            doc.abortTransaction()
        App.Console.PrintLog("[HD] spline closure failed: %s\n" % exc)
        say_problem(problems, str(exc))
        return []
    if transaction:
        doc.commitTransaction()
    return reports


def say_problem(problems, text):
    App.Console.PrintLog("[HD] spline closure: %s\n" % text)
    if problems is not None:
        problems.append(text)


def report_line(reports, problems=()):
    trouble = "; ".join(problems or ())
    if not reports:
        return ("nothing was closed smoothly - " + trouble) if trouble else ""
    worst = max(r.get("before") or 0.0 for r in reports)
    left = max(r.get("after") or 0.0 for r in reports)
    kept = sum(r.get("kept_constraints") or 0 for r in reports)
    lost = []
    for report in reports:
        lost.extend(report.get("lost_constraints") or ())
    text = ("%d spline%s closed smoothly: the corner of %.1f deg is gone (%.4f deg left)"
            % (len(reports), "" if len(reports) == 1 else "s", math.degrees(worst), math.degrees(left)))
    if kept:
        text += "; %d constraint%s kept" % (kept, "" if kept == 1 else "s")
    if lost:
        text += ("; %d constraint%s of the old ends removed: %s"
                 % (len(lost), "" if len(lost) == 1 else "s", ", ".join(lost)))
    if trouble:
        text += "; " + trouble
    return text


def say(text):
    if not text:
        return
    App.Console.PrintLog("[HD] %s\n" % text)
    try:
        from hybriddesign.gui import status
        status.show("HybridDesign: " + text, 8000)
    except Exception:
        pass


_watchers = {}


def _key(sketch):
    return (sketch.Document.Name, sketch.Name)


def watching(sketch):
    return _key(sketch) in _watchers


def stop(sketch):
    timer = _watchers.pop(_key(sketch), None)
    if timer is not None:
        try:
            timer.stop()
        except Exception:
            pass


def watch(sketch, skip=None):
    if sketch is None or watching(sketch):
        return None
    from hybriddesign.gui import sketchmode
    key = _key(sketch)
    known = sharp_now(sketch) if skip is None else set(skip)
    timer = QtCore.QTimer()
    timer.setInterval(POLL_MS)

    def tick():
        try:
            alive = sketch.Document.getObject(sketch.Name) is not None
        except Exception:
            alive = False
        if not alive:
            timer.stop()
            _watchers.pop(key, None)
            return
        if sketchmode.editing_sketch() is sketch:
            return
        timer.stop()
        _watchers.pop(key, None)
        if closure_mode() == SHARP:
            return
        say(auto_smooth(sketch, skip=known))

    timer.timeout.connect(tick)
    timer.start()
    _watchers[key] = timer
    return timer


def arm_after_spline(alias):
    try:
        from hybriddesign.gui import sketchmode
        watch(sketchmode.editing_sketch())
    except Exception as exc:
        App.Console.PrintLog("[HD] spline closure watcher not armed: %s\n" % exc)
    return True


def disarm_for_poles(alias):
    try:
        from hybriddesign.gui import sketchmode
        stop_all(sketchmode.editing_sketch())
    except Exception as exc:
        App.Console.PrintLog("[HD] spline closure watcher not disarmed: %s\n" % exc)
    return True


def stop_all(sketch):
    if sketch is not None:
        stop(sketch)
        return
    for key in list(_watchers):
        timer = _watchers.pop(key, None)
        try:
            timer.stop()
        except Exception:
            pass


def run_close_spline(ctx):
    from hybriddesign.gui.panels.spline_panel import SplinePanel
    from hybriddesign.gui.commands import PANEL
    SplinePanel(ctx).show()
    return PANEL
