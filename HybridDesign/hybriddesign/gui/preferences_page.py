# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Preferences > HybridDesign: the page class behind Resources/ui/PreferencesHybridDesign.ui."""
import math
import os

import FreeCAD as App

from hybriddesign.ops import imports

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
UI = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                  "Resources", "ui", "PreferencesHybridDesign.ui")

GESTURE_ORDER = ["Shift+MMB", "MMB", "Alt+LMB"]
ANGLE_MIN, ANGLE_MAX = 1.0, 180.0
DEVIATION_MIN, DEVIATION_MAX = 0.01, 100.0
ANGLE_TICKS = 10
DEVIATION_STEPS = 1000


def deviation_minimum():
    value = App.ParamGet("User parameter:BaseApp/Preferences/Mod/Part").GetFloat("MinimumDeviation", DEVIATION_MIN)
    return max(DEVIATION_MIN, min(value, DEVIATION_MAX))


def angle_to_slider(angle):
    return int(round(max(ANGLE_MIN, min(angle, ANGLE_MAX)) * ANGLE_TICKS))


def slider_to_angle(position):
    return position / float(ANGLE_TICKS)


def deviation_to_slider(value, low):
    value = max(low, min(value, DEVIATION_MAX))
    span = math.log10(DEVIATION_MAX) - math.log10(low)
    return int(round((math.log10(value) - math.log10(low)) / span * DEVIATION_STEPS))


def slider_to_deviation(position, low):
    span = math.log10(DEVIATION_MAX) - math.log10(low)
    return round(10 ** (math.log10(low) + span * position / float(DEVIATION_STEPS)), 2)


BOOLEANS = (
    ("FusionKeys", True),
    ("FusionNavigation", True),
    ("AutoHideSketch", True),
    ("AutoLookAtSketch", True),
    ("ProjectFaceEdges", True),
    ("DropKeepsWorldPosition", True),
    ("ReferenceHealthNotice", True),
    ("LayoutGrid", True),
    ("ImportAsBodies", True),
    ("BackgroundPull", True),
    ("MeasureType", True),
    ("GpuBooleanPreview", True),
)


class HybridDesignPreferencesPage(object):
    def __init__(self, parent=None):
        import FreeCADGui as Gui
        self.form = Gui.PySideUic.loadUi(UI)
        f = self.form
        self.low = deviation_minimum()
        f.ImportAngularDeflection.setRange(ANGLE_MIN, ANGLE_MAX)
        f.ImportAngularDeflectionSlider.setRange(angle_to_slider(ANGLE_MIN), angle_to_slider(ANGLE_MAX))
        f.ImportDeviation.setRange(self.low, DEVIATION_MAX)
        f.ImportDeviationSlider.setRange(0, DEVIATION_STEPS)
        f.ImportAngularDeflection.valueChanged.connect(self._angle_typed)
        f.ImportAngularDeflectionSlider.valueChanged.connect(self._angle_slid)
        f.ImportDeviation.valueChanged.connect(self._deviation_typed)
        f.ImportDeviationSlider.valueChanged.connect(self._deviation_slid)
        f.ImportUseFreeCADMesh.toggled.connect(self._use_freecad_toggled)

        try:
            from hybriddesign.gui import decimals
            decimals.fix_all(f.ImportAngularDeflection, f.ImportDeviation, f.ProgressiveFirstPicture,
                             f.DynamicDisplayPixelError)
        except Exception as exc:
            App.Console.PrintLog("[HD] preferences page: decimal separators not wired (%s)\n" % exc)
        self.booleans = [(key, default) for key, default in BOOLEANS if hasattr(f, key)]
        missing = [key for key, _d in BOOLEANS if not hasattr(f, key)]
        if missing:
            App.Console.PrintLog("[HD] preferences page: no widget for %s\n" % ", ".join(missing))

    @staticmethod
    def _quiet(widget, value):
        widget.blockSignals(True)
        try:
            widget.setValue(value)
        finally:
            widget.blockSignals(False)

    def _angle_typed(self, value):
        self._quiet(self.form.ImportAngularDeflectionSlider, angle_to_slider(value))

    def _angle_slid(self, position):
        self._quiet(self.form.ImportAngularDeflection, slider_to_angle(position))

    def _deviation_typed(self, value):
        self._quiet(self.form.ImportDeviationSlider, deviation_to_slider(value, self.low))

    def _deviation_slid(self, position):
        self._quiet(self.form.ImportDeviation, slider_to_deviation(position, self.low))

    def _use_freecad_toggled(self, on):
        f = self.form
        for widget in (f.labelAngular, f.ImportAngularDeflectionSlider, f.ImportAngularDeflection,
                       f.labelDeviation, f.ImportDeviationSlider, f.ImportDeviation):
            widget.setEnabled(not on)

    def _load_look(self):
        f = self.form
        if not hasattr(f, "DisplayLook"):
            return
        from hybriddesign.gui import realistic

        f.DisplayLook.hide()
        f.labelDisplayLook.hide()
        f.TangentEdges.setCurrentIndex(["Visible", "Faint", "Hidden"].index(realistic.tangent_edges()))
        for i, samples in enumerate(realistic.AA_LEVELS):
            text = "Off" if samples == 0 else "%dx" % samples
            cost = realistic.AA_COST_MS.get(samples)
            if samples and cost is not None:
                text += "  (+%.0f ms Realistic, +%.0f ms Classic)" % cost
            f.AntiAliasingHD.setItemText(i, text)
        current = realistic.antialiasing()
        f.AntiAliasingHD.setCurrentIndex(realistic.AA_LEVELS.index(current) if current in realistic.AA_LEVELS else 0)
        self._aa_shown = f.AntiAliasingHD.currentIndex()

    def _save_look(self):
        f = self.form
        if not hasattr(f, "DisplayLook"):
            return
        from hybriddesign.gui import realistic
        realistic.set_tangent_edges(["Visible", "Faint", "Hidden"][f.TangentEdges.currentIndex()])
        if f.AntiAliasingHD.currentIndex() != getattr(self, "_aa_shown", -1):
            realistic.set_antialiasing(realistic.AA_LEVELS[f.AntiAliasingHD.currentIndex()], apply_now=False)
            realistic.apply_antialiasing_later()
            self._aa_shown = f.AntiAliasingHD.currentIndex()

    def loadSettings(self):
        f = self.form
        grp = App.ParamGet(PARAM)
        try:
            self._load_look()
        except Exception as exc:
            App.Console.PrintLog("[HD] preferences page: display look not read (%s)\n" % exc)
        try:
            from hybriddesign.gui import render_cache
            f.RenderCache.setChecked(render_cache.enabled())
            f.RenderCacheMaxTriangles.setValue(render_cache.max_triangles())
        except Exception:
            f.RenderCache.setChecked(grp.GetBool("RenderCache", True))
        try:
            from hybriddesign.gui import hover_gate
            f.HoverGate.setChecked(hover_gate.enabled())
        except Exception:
            f.HoverGate.setChecked(grp.GetBool("HoverGate", True))
        try:
            from hybriddesign.gui import open_progress
            f.OpenProgressWindow.setChecked(open_progress.enabled())
        except Exception:
            f.OpenProgressWindow.setChecked(grp.GetBool("OpenProgressWindow", True))
        try:
            from hybriddesign.gui import zoom_clamp
            f.ZoomClamp.setChecked(zoom_clamp.enabled())
        except Exception:
            f.ZoomClamp.setChecked(grp.GetBool("ZoomClamp", True))
        try:
            from hybriddesign.gui import orbit
            f.HDOrbit.setChecked(orbit.enabled())
            f.OrbitLevelHorizon.setChecked(orbit.levelling())
            f.OrbitGesture.setCurrentIndex(GESTURE_ORDER.index(orbit.gesture()))
        except Exception:
            f.HDOrbit.setChecked(grp.GetBool("HDOrbit", True))
        try:
            from hybriddesign.gui import region_hover
            f.RegionHighlight.setChecked(region_hover.enabled())
        except Exception:
            f.RegionHighlight.setChecked(grp.GetBool("RegionHighlight", True))
        try:
            from hybriddesign.gui import construction_mode
            f.SketchConstructionStyle.setChecked(construction_mode.style_enabled())
        except Exception:
            f.SketchConstructionStyle.setChecked(grp.GetBool("SketchConstructionStyle", True))
        try:
            from hybriddesign.gui import section
            f.SectionCaps.setChecked(section.caps_enabled())
            f.SectionHatchSpacingPx.setValue(section.hatch_spacing_px())
            f.SectionHatchDarkness.setValue(section.hatch_ink())
            f.SectionCapOutline.setChecked(section.outline_enabled())
            f.SectionCapBudget.setValue(section.cap_budget_s())
        except Exception:
            f.SectionCaps.setChecked(grp.GetBool("SectionCaps", True))
            f.SectionCapBudget.setValue(grp.GetFloat("SectionCapBudget", 20.0))
        try:
            from hybriddesign.gui import progressive
            f.ProgressiveDisplay.setChecked(progressive.enabled())
            f.ProgressiveFirstPicture.setValue(progressive.budget_s())
            f.ProgressiveTriangleBudget.setValue(progressive.triangle_budget())
            from hybriddesign.ops import mesh_cache
            f.DisplayMeshCache.setChecked(mesh_cache.enabled())
            f.DisplayMeshCacheMB.setValue(mesh_cache.limit_mb())
        except Exception:
            f.ProgressiveDisplay.setChecked(grp.GetBool("ProgressiveDisplay", True))
        try:
            from hybriddesign.gui import view_lod
            f.DynamicDisplay.setChecked(view_lod.enabled())
            f.DynamicDisplayPixelError.setValue(view_lod.pixel_error())
            f.DynamicDisplayMaxTriangles.setValue(view_lod.triangle_cap())
        except Exception as exc:
            App.Console.PrintLog("[HD] preferences page: dynamic display not read (%s)\n" % exc)
        angle, deviation, use_freecad = imports.display_quality_settings()
        f.ImportAngularDeflection.setValue(angle)
        self._angle_typed(f.ImportAngularDeflection.value())
        f.ImportDeviation.setValue(deviation)
        self._deviation_typed(f.ImportDeviation.value())
        f.ImportUseFreeCADMesh.setChecked(use_freecad)
        self._use_freecad_toggled(use_freecad)
        for key, default in self.booleans:
            getattr(f, key).setChecked(grp.GetBool(key, default))

        self._dedup_shown = None
        try:
            from hybriddesign.ops import dedup
            self._dedup_shown = dedup.enabled()
            if hasattr(f, "ImportDedup"):
                f.ImportDedup.setChecked(self._dedup_shown)
        except Exception as exc:
            App.Console.PrintLog("[HD] preferences page: ImportDedup not read (%s)\n" % exc)

    def saveSettings(self):
        f = self.form
        grp = App.ParamGet(PARAM)
        try:
            self._save_look()
        except Exception as exc:
            App.Console.PrintLog("[HD] preferences page: display look not saved (%s)\n" % exc)
        try:
            from hybriddesign.gui import render_cache
            render_cache.set_max_triangles(f.RenderCacheMaxTriangles.value())
            render_cache.set_enabled(f.RenderCache.isChecked())
        except Exception:
            grp.SetBool("RenderCache", f.RenderCache.isChecked())
            grp.SetInt("RenderCacheMaxTriangles", f.RenderCacheMaxTriangles.value())

        try:
            from hybriddesign.gui import hover_gate
            hover_gate.set_enabled(f.HoverGate.isChecked())
        except Exception:
            grp.SetBool("HoverGate", f.HoverGate.isChecked())
        grp.SetBool("OpenProgressWindow", f.OpenProgressWindow.isChecked())
        try:
            from hybriddesign.gui import zoom_clamp
            zoom_clamp.set_enabled(f.ZoomClamp.isChecked())
        except Exception:
            grp.SetBool("ZoomClamp", f.ZoomClamp.isChecked())
        try:
            from hybriddesign.gui import orbit
            orbit.set_enabled(f.HDOrbit.isChecked())
            orbit.set_levelling(f.OrbitLevelHorizon.isChecked())
            orbit.set_gesture(GESTURE_ORDER[f.OrbitGesture.currentIndex()])
        except Exception:
            grp.SetBool("HDOrbit", f.HDOrbit.isChecked())
        try:
            from hybriddesign.gui import construction_mode
            construction_mode.set_style_enabled(f.SketchConstructionStyle.isChecked())
        except Exception:
            grp.SetBool("SketchConstructionStyle", f.SketchConstructionStyle.isChecked())

        try:
            from hybriddesign.gui import region_hover
            region_hover.set_enabled(f.RegionHighlight.isChecked())
        except Exception:
            grp.SetBool("RegionHighlight", f.RegionHighlight.isChecked())
        grp.SetFloat("SectionCapBudget", f.SectionCapBudget.value())
        try:
            from hybriddesign.gui import section
            section.set_caps_enabled(f.SectionCaps.isChecked())
            section.set_hatch(spacing_px=f.SectionHatchSpacingPx.value(),
                              ink=f.SectionHatchDarkness.value(),
                              outline=f.SectionCapOutline.isChecked())
        except Exception:
            grp.SetBool("SectionCaps", f.SectionCaps.isChecked())
        try:
            from hybriddesign.gui import progressive
            progressive.set_enabled(f.ProgressiveDisplay.isChecked())
            progressive.set_budget_s(f.ProgressiveFirstPicture.value())
            progressive.set_triangle_budget(f.ProgressiveTriangleBudget.value())
            from hybriddesign.ops import mesh_cache
            mesh_cache.set_enabled(f.DisplayMeshCache.isChecked())
            mesh_cache.set_limit_mb(f.DisplayMeshCacheMB.value())
        except Exception:
            grp.SetBool("ProgressiveDisplay", f.ProgressiveDisplay.isChecked())

        try:
            from hybriddesign.gui import view_lod

            if abs(f.DynamicDisplayPixelError.value() - view_lod.pixel_error()) > 1e-9:
                view_lod.set_pixel_error(f.DynamicDisplayPixelError.value())
            if f.DynamicDisplayMaxTriangles.value() != view_lod.triangle_cap():
                view_lod.set_triangle_cap(f.DynamicDisplayMaxTriangles.value())
            if f.DynamicDisplay.isChecked() != view_lod.enabled():
                view_lod.set_enabled(f.DynamicDisplay.isChecked())
            view_lod.sync_command()
        except Exception as exc:
            App.Console.PrintLog("[HD] preferences page: dynamic display not saved (%s)\n" % exc)
        imports.set_display_quality(f.ImportAngularDeflection.value(), f.ImportDeviation.value(),
                                    f.ImportUseFreeCADMesh.isChecked())
        for key, _default in self.booleans:
            grp.SetBool(key, getattr(f, key).isChecked())
        if hasattr(f, "ImportDedup") and getattr(self, "_dedup_shown", None) is not None \
                and f.ImportDedup.isChecked() != self._dedup_shown:
            from hybriddesign.ops import dedup
            dedup.set_enabled(f.ImportDedup.isChecked())
            self._dedup_shown = f.ImportDedup.isChecked()

        try:
            from hybriddesign.gui import grid
            grid.set_enabled(f.LayoutGrid.isChecked())
            grid.sync_command()
        except Exception as exc:
            App.Console.PrintLog("[HD] preferences page: the layout grid was not applied (%s)\n" % exc)


PreferencesPage = HybridDesignPreferencesPage
