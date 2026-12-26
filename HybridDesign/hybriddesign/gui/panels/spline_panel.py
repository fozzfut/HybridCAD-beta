# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""'Close Spline': the closure of a B-spline, smooth or sharp, with the corner measured."""
import math

import FreeCAD as App

from hybriddesign import HDError
from hybriddesign.gui import spline_closure
from hybriddesign.gui.panels.base import SegmentedChoice
from hybriddesign.gui.panels.floating import FloatingPanel
from hybriddesign.ops import sketch_spline

CLOSURES = [
    (spline_closure.SMOOTH,
     "Smooth: the spline is rebuilt as a periodic curve through the same points, so the tangents "
     "match at the seam (G1/G2) and the corner is gone"),
    (spline_closure.SHARP,
     "Sharp: the closure is left as stock Sketcher makes it - two ends held together by a "
     "Coincident constraint, with the corner they leave"),
]


class SplinePanel(FloatingPanel):
    title = "Close Spline"
    icon_name = "HD_Sketch_Spline"
    closes_with_sketch = True

    def __init__(self, ctx):
        ctx["commit"] = lambda: None
        super().__init__(ctx)

    def build(self, form):
        self.closure = SegmentedChoice(CLOSURES)
        self.closure.set_value(spline_closure.closure_mode())
        form.addRow("Closure", self.closure)
        self.closure.changed.connect(self.refresh_status)

    def sketch(self):
        from hybriddesign.gui import sketchmode
        found = sketchmode.editing_sketch()
        if found is not None:
            return found
        found = self.ctx.get("sketch")
        if found is not None:
            return found
        for pick in self.ctx.get("selection") or ():
            owner = getattr(pick, "owner", None)
            if getattr(owner, "TypeId", "") == "Sketcher::SketchObject":
                return owner
        return None

    def corners(self):
        sketch = self.sketch()
        if sketch is None:
            return []
        out = []
        for geo_id, geometry in sketch_spline.closed_splines(sketch):
            out.append((geo_id, sketch_spline.tangent_break(geometry) or 0.0))
        return out

    def prefill(self, picks):
        self.refresh_status()

    def validate(self):
        if self.sketch() is None:
            return "Open a sketch, or select one"
        if self.closure.value() == spline_closure.SHARP:
            return ""
        if not self.corners():
            return "No spline in this sketch closes with a corner"
        return ""

    def refresh_status(self, *args):
        if self._finished:
            return
        missing = self.refresh_ok()
        if missing:
            self.set_status(missing)
            return
        if self.closure.value() == spline_closure.SHARP:
            self.set_status("OK remembers Sharp closure. Existing geometry stays as drawn; automatic smoothing is disabled.")
            return
        found = self.corners()
        worst = max(angle for _geo, angle in found)
        line = ("%d spline%s close%s with a corner of %.1f deg. OK makes the closure smooth."
                % (len(found), "" if len(found) == 1 else "s",
                   "s" if len(found) == 1 else "", math.degrees(worst)))

        built_on = spline_closure.dependents(self.sketch())
        if built_on:
            line += (" %s %s built on this sketch and will change."
                     % (", ".join(built_on), "is" if len(built_on) == 1 else "are"))
        self.set_status(line)

    def selection_changed(self):
        self.refresh_status()

    def apply(self):
        if self.closure.value() == spline_closure.SHARP:
            spline_closure.set_closure_mode(spline_closure.SHARP)
            return
        sketch = self.sketch()
        if sketch is None:
            raise HDError("No sketch to work on", "Open a sketch first")
        pending = spline_closure.pending_splines(sketch)
        if not pending:
            raise HDError("No spline in this sketch closes with a corner", "Nothing to change")
        from hybriddesign.gui import context_gui, sketchmode
        tx = context_gui.Transaction(sketch.Document, "HD Close Spline").begin()
        try:
            reports = [sketch_spline.make_periodic(sketch, geo_id)
                       for geo_id, _geometry in sorted(pending, key=lambda pair: -pair[0])]
            if sketchmode.editing_sketch() is sketch:
                sketch.recompute()
            else:
                sketch.Document.recompute()
        except Exception:
            tx.abort()
            raise
        tx.commit(recompute=False)
        spline_closure.set_closure_mode(spline_closure.SMOOTH)
        self.reports = reports
        App.Console.PrintLog("[HD] %s\n" % spline_closure.report_line(reports))
