# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
import os
import FreeCAD as App
import FreeCADGui as Gui


def _hd_locate(init_file=None):
    import os
    import FreeCAD
    candidates = []
    if init_file:
        candidates.append(os.path.dirname(os.path.abspath(init_file)))
    if "__file__" in globals():
        candidates.append(os.path.dirname(os.path.abspath(__file__)))
    for d in getattr(FreeCAD, "__ModDirs__", []):
        if os.path.basename(os.path.normpath(d)).lower() == "hybriddesign":
            candidates.append(os.path.normpath(d))
    candidates.append(os.path.join(FreeCAD.getUserAppDataDir(), "Mod", "HybridDesign"))
    for d in candidates:
        if os.path.isfile(os.path.join(d, "hybriddesign", "gui", "workbench.py")):
            return os.path.normpath(d)
    return candidates[-1]


class HybridDesignWorkbench(Gui.Workbench):
    MenuText = "HybridDesign"
    ToolTip = "Fusion-style command set: Extrude, Hole, Combine, Joint, automatic cross-body references"
    HD_DIR = ""
    Icon = ""

    def Initialize(self):
        import sys
        if self.HD_DIR and self.HD_DIR not in sys.path:
            sys.path.insert(0, self.HD_DIR)
        from hybriddesign.gui import workbench as wb
        wb.initialize(self)

    def Activated(self):
        from hybriddesign.gui import workbench as wb
        wb.activated(self)

    def Deactivated(self):
        from hybriddesign.gui import workbench as wb
        wb.deactivated(self)

    def ContextMenu(self, recipient):
        from hybriddesign.gui import workbench as wb
        wb.context_menu(self, recipient)

    def GetClassName(self):
        return "Gui::PythonWorkbench"


def _hd_startup_hooks(hd_dir, when):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import startup_progress
        getattr(startup_progress, when)()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] start-up window hook (%s) failed: %s\n" % (when, exc))


def _hd_first_run(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign import build_info, first_run

        FreeCAD.Console.PrintMessage("[HD] %s\n" % build_info.describe(hd_dir))

        try:
            first_run.apply_default_theme(hd_dir)
        except Exception as exc:
            FreeCAD.Console.PrintLog("[HD] default theme not applied: %s\n" % exc)
        first_run.keep_agent_access()

        first_run.migrate_names()
        first_run.set_selection_colours()
        if first_run.draw_without_rebuilding():
            FreeCAD.Console.PrintLog("[HD] the Sketcher's auto recompute switched off (a tick in the sketch's panel)\n")
        if first_run.take_superfluous_away():
            FreeCAD.Console.PrintLog("[HD] the Sketcher takes superfluous constraints away from now on\n")
        steps = first_run.keep_more_steps()
        if steps:
            FreeCAD.Console.PrintLog("[HD] Undo keeps %d steps (was %d)\n" % (steps[1], steps[0]))
        if first_run.home_from_the_corner():
            FreeCAD.Console.PrintLog("[HD] the home view is the corner a new file opens in\n")
        if first_run.cube_beside_the_panel():
            FreeCAD.Console.PrintLog("[HD] a small screen: the navigation cube begins in the upper left corner\n")
        if first_run.start_maximized():
            FreeCAD.Console.PrintLog("[HD] the first window fills the screen\n")
        added = first_run.preload_workbenches()
        added += first_run.preload_workbenches(wanted=first_run.PRELOADED_SKETCHER, done=first_run.PRELOAD_SKETCHER_DONE)
        if added:
            FreeCAD.Console.PrintLog("[HD] loaded at start-up from now on: %s\n" % ", ".join(added))
        shown = first_run.enable_workbenches()
        if shown:
            FreeCAD.Console.PrintLog("[HD] switched on in the workbench list: %s\n" % ", ".join(shown))
        changed, previous = first_run.claim_default_workbench()
        if changed:
            FreeCAD.Console.PrintLog("[HD] HybridDesign is now the start-up workbench (was %s)\n"
                                     % (previous or "not set"))
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] start-up workbench not claimed: %s\n" % exc)


def _hd_document_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import fillet_view
        fillet_view.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] fillet document hook not installed: %s\n" % exc)

    try:
        from hybriddesign.gui import model_watchers
        model_watchers.install()
    except Exception as exc:
        FreeCAD.Console.PrintWarning("[HD] models will not be watched while they are edited: %s\n" % exc)

    try:
        from hybriddesign.gui import health
        health.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] health close watcher not installed: %s\n" % exc)

    try:
        from hybriddesign.ops import offset_face
        offset_face.install_cache_watcher()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] shape cache watcher not installed: %s\n" % exc)

    try:
        from hybriddesign.gui import sketch_repair
        sketch_repair.install()
    except Exception as exc:
        FreeCAD.Console.PrintWarning("[HD] sketches on broken plane references will not be repaired on open: %s\n"
                                     % exc)


def _hd_tree_drop_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import reparent
        reparent.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] tree drop watcher not installed: %s\n" % exc)


def _hd_theme_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import theme
        from PySide import QtCore
        theme.watch_selector()
        QtCore.QTimer.singleShot(0, theme.refresh_selector_quietly)
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] workbench selector icon not themed: %s\n" % exc)


def _hd_import_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign import import_hook
        import_hook.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] import hook not installed: %s\n" % exc)


def _hd_render_cache_hooks(hd_dir):
    import sys
    import FreeCAD
    import FreeCADGui
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import render_cache
        render_cache.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] render cache hook not installed: %s\n" % exc)
    try:
        import os
        FreeCADGui.addIconPath(os.path.join(hd_dir, "Resources", "icons", "preferences"))
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] preferences icon path not added: %s\n" % exc)
    try:
        from hybriddesign.gui import preferences_page
        FreeCADGui.addPreferencePage(preferences_page.HybridDesignPreferencesPage, "HybridDesign")
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] preferences page class not added (%s): the plain page instead\n" % exc)
        try:
            import os
            FreeCADGui.addPreferencePage(os.path.join(hd_dir, "Resources", "ui", "PreferencesHybridDesign.ui"),
                                         "HybridDesign")
        except Exception as exc2:
            FreeCAD.Console.PrintLog("[HD] preferences page not added: %s\n" % exc2)


def _hd_open_progress_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import open_progress
        open_progress.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] open progress watcher not installed: %s\n" % exc)


def _hd_progressive_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import progressive
        progressive.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] progressive display not installed: %s\n" % exc)


def _hd_prepared_copies_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import prepared
        prepared.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] prepared copies not installed: %s\n" % exc)


def _hd_dynamic_display_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import view_lod
        view_lod.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] dynamic display not installed: %s\n" % exc)


def _hd_realistic_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import realistic
        realistic.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] realistic display not installed: %s\n" % exc)


def _hd_recompute_display_hooks(hd_dir):
    import sys
    import FreeCAD
    if hd_dir and hd_dir not in sys.path:
        sys.path.insert(0, hd_dir)
    for name in ("edit_mesh", "redraw_gate"):
        try:
            module = __import__("hybriddesign.gui." + name, fromlist=[name])
            module.install()
        except Exception as exc:
            FreeCAD.Console.PrintLog("[HD] %s not installed: %s\n" % (name, exc))


def _hd_review_hooks(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import review
        review.install()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] review journal not installed: %s\n" % exc)


def _hd_stall_watch(hd_dir):
    import sys
    import FreeCAD
    try:
        if hd_dir and hd_dir not in sys.path:
            sys.path.insert(0, hd_dir)
        from hybriddesign.gui import stall_watch
        stall_watch.start()
    except Exception as exc:
        FreeCAD.Console.PrintLog("[HD] stall watch not installed: %s\n" % exc)


HybridDesignWorkbench.HD_DIR = _hd_locate(_hd_locate.__code__.co_filename)
_hd_startup_hooks(HybridDesignWorkbench.HD_DIR, "install")
HybridDesignWorkbench.Icon = os.path.join(HybridDesignWorkbench.HD_DIR, "Resources", "icons", "HybridDesign.svg")
Gui.addWorkbench(HybridDesignWorkbench())
_hd_first_run(HybridDesignWorkbench.HD_DIR)
_hd_document_hooks(HybridDesignWorkbench.HD_DIR)
_hd_tree_drop_hooks(HybridDesignWorkbench.HD_DIR)
_hd_theme_hooks(HybridDesignWorkbench.HD_DIR)
_hd_import_hooks(HybridDesignWorkbench.HD_DIR)
_hd_render_cache_hooks(HybridDesignWorkbench.HD_DIR)
_hd_open_progress_hooks(HybridDesignWorkbench.HD_DIR)
_hd_progressive_hooks(HybridDesignWorkbench.HD_DIR)
_hd_recompute_display_hooks(HybridDesignWorkbench.HD_DIR)
_hd_dynamic_display_hooks(HybridDesignWorkbench.HD_DIR)
_hd_prepared_copies_hooks(HybridDesignWorkbench.HD_DIR)
_hd_realistic_hooks(HybridDesignWorkbench.HD_DIR)
_hd_review_hooks(HybridDesignWorkbench.HD_DIR)
_hd_stall_watch(HybridDesignWorkbench.HD_DIR)
_hd_startup_hooks(HybridDesignWorkbench.HD_DIR, "plan")
