# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Workbench lifecycle: toolbars, the ribbon, menus, keymap and sketch-mode watcher."""
import os
import sys

import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import VERSION, MIN_FREECAD, warn

_initialized = False
NATIVE_ACTION_TOOLBAR = "HD Native Actions"
PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
FUSION_NAVIGATION = "Gui::RevitNavigationStyle"


RIBBON_PREF = "Ribbon"
TOOLBAR_BACKUP_GROUP = "ToolbarBackup"
TOOLBAR_BACKUP = PREF + "/" + TOOLBAR_BACKUP_GROUP
BACKUP_TAKEN = "__taken__"
STOCK_TOOLBARS = "User parameter:BaseApp/MainWindow/Toolbars"

_ribbon = None


def _check_version():
    try:
        v = tuple(int(x) for x in App.Version()[:2])
    except Exception:
        return True
    if v < MIN_FREECAD:
        warn("HybridDesign %s needs FreeCAD %d.%d or newer (found %s)" % (VERSION, MIN_FREECAD[0], MIN_FREECAD[1], ".".join(App.Version()[:3])))
        return False
    return True


def _step(what):
    mod = sys.modules.get("hybriddesign.gui.startup_progress")
    if mod is not None:
        mod.step(what)


STARTUP_DEFER_PREF = "StartupDeferActivation"
WORKBENCH_NAME = "HybridDesignWorkbench"
_startup = {"activations": 0, "deferred": False}


def _starting_up():
    mw = Gui.getMainWindow()
    return mw is not None and not mw.property("eventLoop")


def _main_window_restored():
    get = getattr(Gui, "getMainWindow", None)
    mw = get() if get is not None else None
    return mw is None or mw.isVisible()


def _startup_activation_is_transient():
    try:
        if not _starting_up():
            return False
        _startup["activations"] += 1
        if not _main_window_restored():
            _startup["why"] = "the main window is not restored yet"
            return True
        if not App.ParamGet(PREF).GetBool(STARTUP_DEFER_PREF, True):
            return False
        _startup["why"] = "FreeCAD activates another workbench next"
        from hybriddesign.gui import startup_progress
        seq = startup_progress.effective_activations(startup_progress.startup_sequence())
        ours = [i for i, name in enumerate(seq) if name == WORKBENCH_NAME]
        k = _startup["activations"]
        return k <= len(ours) and ours[k - 1] < len(seq) - 1
    except Exception as exc:
        App.Console.PrintLog("[HD] start-up activation not deferred: %s\n" % exc)
        return False


def _review_block(what):
    import sys
    module = sys.modules.get("hybriddesign.gui.review_tasks")
    if module is not None:
        try:
            getattr(module, what)()
        except Exception as exc:
            warn("the review's block of the Tasks view: %s" % exc)


def _complete_deferred_activation():
    if not _startup["deferred"]:
        return
    if _starting_up():
        from PySide import QtCore
        QtCore.QTimer.singleShot(100, _complete_deferred_activation)
        return
    try:
        active = Gui.activeWorkbench()
        if active is not None and active.name() == WORKBENCH_NAME:
            App.Console.PrintLog("[HD] deferred start-up activation completed\n")
            activated(Gui.getWorkbench(WORKBENCH_NAME))
        else:
            _startup["deferred"] = False
    except Exception as exc:
        _startup["deferred"] = False
        warn("the deferred activation failed: %s" % exc)


STOCK_ASSEMBLY_MODULES = ("CommandCreateAssembly", "CommandInsertLink", "CommandInsertNewPart", "CommandCreateJoint",
                          "CommandSolveAssembly", "CommandExportASMT", "CommandCreateView", "CommandCreateSimulation",
                          "CommandCreateSnapshot", "CommandCreateBom")


STOCK_ASSEMBLY_CMDLIST = ["Assembly_CreateAssembly", "Assembly_Insert", "Part_LinkArrays", "Assembly_SolveAssembly",
                          "Assembly_CreateView", "Assembly_CreateSnapshot", "Assembly_CreateSimulation",
                          "Assembly_CreateBom"]
STOCK_ASSEMBLY_MENU_ONLY = ["Assembly_LinkSelectLinked", "Assembly_ExportASMT", "Assembly_SelectJointsOfComponent"]
STOCK_ASSEMBLY_JOINTS = ["Assembly_ToggleGrounded", "Assembly_CreateJointRigidGroup", "Separator",
                         "Assembly_CreateJointFixed", "Assembly_CreateJointRevolute", "Assembly_CreateJointCylindrical",
                         "Assembly_CreateJointSlider", "Assembly_CreateJointBall", "Assembly_CreateJointPlanar",
                         "Separator",
                         "Assembly_CreateJointDistance", "Assembly_CreateJointParallel",
                         "Assembly_CreateJointPerpendicular", "Assembly_CreateJointAngle", "Separator",
                         "Assembly_CreateJointRackPinion", "Assembly_CreateJointScrew", "Assembly_CreateJointGearBelt",
                         "Assembly_CreateJointMotionLink"]


STOCK_ASSEMBLY_ACTIVATE = "Assembly_ActivateAssembly"
STOCK_ASSEMBLY_MESSAGES = ["Assembly_SelectConflictingConstraints", "Assembly_SelectRedundantConstraints",
                           "Assembly_SelectMalformedConstraints", "Assembly_SelectComponentsWithDoFs"]


STOCK_ASSEMBLY_MENU = (STOCK_ASSEMBLY_CMDLIST[:1] + [STOCK_ASSEMBLY_ACTIVATE] + STOCK_ASSEMBLY_CMDLIST[1:]
                       + STOCK_ASSEMBLY_MENU_ONLY + ["Separator"] + STOCK_ASSEMBLY_JOINTS
                       + ["Separator"] + STOCK_ASSEMBLY_MESSAGES)
STOCK_ASSEMBLY_MENU_TITLE = "FreeCAD Assembly"


STARTUP_MODULES = ("PartDesignGui", "SketcherGui", "PartGui", "AssemblyGui", "CommandCreateSimulation",
                   "CommandCreateView", "TechDrawGui", "MatGui", "ImageGui", "MeshPart")


def _load_modules():
    for mod in STARTUP_MODULES + STOCK_ASSEMBLY_MODULES:
        try:
            __import__(mod)
        except Exception as exc:
            App.Console.PrintLog("[HD] optional module %s not loaded: %s\n" % (mod, exc))


def ribbon_enabled():
    return App.ParamGet(PREF).GetBool(RIBBON_PREF, True)


def _ribbon_module(load=True):
    mod = sys.modules.get("hybriddesign.gui.ribbon")
    if mod is not None or not load:
        return mod
    try:
        from hybriddesign.gui import ribbon
        return ribbon
    except Exception as exc:
        App.Console.PrintLog("[HD] no ribbon module, using the toolbars: %s\n" % exc)
        return None


def _ribbon_targets():
    mod = _ribbon_module(load=False)
    targets = [_ribbon, mod]
    factory = getattr(mod, "ribbon", None)
    if callable(factory):
        try:
            targets.append(factory())
        except Exception:
            pass
    return [t for t in targets if t is not None]


def _ribbon_call(names, **kwargs):
    import inspect
    for target in _ribbon_targets():
        for name in names:
            fn = getattr(target, name, None)
            if not callable(fn):
                continue
            args = dict(kwargs)
            try:
                params = inspect.signature(fn).parameters
                if not any(p.kind is p.VAR_KEYWORD for p in params.values()):
                    args = dict((k, v) for k, v in args.items() if k in params)
            except (TypeError, ValueError):
                args = {}
            return True, fn(**args)
    return False, None


def _layout_refusal():
    from hybriddesign.gui import commands
    missing, unknown, duplicated, unpromoted = commands.ribbon_gaps()
    parts = []
    if missing:
        parts.append("%d command(s) on no panel: %s" % (len(missing), ", ".join(missing[:5])))
    if unknown:
        parts.append("%d name(s) no command answers to: %s" % (len(unknown), ", ".join(unknown[:5])))
    if duplicated:
        parts.append("%d command(s) placed twice: %s" % (len(duplicated), ", ".join(duplicated[:5])))
    if unpromoted:
        parts.append("%d keyed command(s) only in a drop-down: %s"
                     % (len(unpromoted), ", ".join("%s (%s)" % (n, k) for n, k in unpromoted)))
    return "; ".join(parts)


def _install_ribbon():
    global _ribbon
    if _ribbon is not None:
        return _ribbon
    if not ribbon_enabled():
        return None
    if _ribbon_module() is None:
        return None
    refusal = _layout_refusal()
    if refusal:
        warn("the ribbon layout would hide commands, using the toolbars: %s" % refusal)
        return None
    from hybriddesign.gui import commands
    try:
        _ribbon_call(("build", "set_layout"), layout=commands.ribbon_layout(),
                     short_labels=commands.ribbon_short_labels())
        called, handle = _ribbon_call(("install", "create"))
    except Exception as exc:
        warn("the ribbon could not be installed, using the toolbars: %s" % exc)
        _teardown_ribbon()
        return None
    if not called:
        warn("the ribbon module has no install(): using the toolbars")
        return None
    _ribbon = handle if handle is not None else _ribbon_module(load=False)
    App.Console.PrintLog("[HD] ribbon installed (%d commands, %d promoted, %d in drop-downs)\n"
                         % (len(commands.ribbon_commands()), len(commands.ribbon_promoted()),
                            len(commands.ribbon_commands()) - len(commands.ribbon_promoted())))
    return _ribbon


def _teardown_ribbon():
    global _ribbon
    try:
        if _ribbon is not None or _ribbon_module(load=False) is not None:
            called, _result = _ribbon_call(("uninstall", "teardown", "remove"))
            if _ribbon is not None and not called:
                warn("the ribbon module has no teardown(): restoring the toolbars from the backup")
    except Exception as exc:
        warn("the ribbon did not tear itself down: %s" % exc)
    finally:
        _ribbon = None
    return _recover_toolbars()


def _backup_visible(grp):
    names = []
    for key in grp.GetStrings():
        if key == BACKUP_TAKEN:
            continue
        for part in grp.GetString(key, "").replace(";", "\n").replace(",", "\n").replace("|", "\n").split("\n"):
            part = part.strip()
            if part and part not in names:
                names.append(part)
    return names


def _show_toolbars(names):
    if not names:
        return 0
    try:
        from PySide import QtWidgets
        shown = 0
        for tb in Gui.getMainWindow().findChildren(QtWidgets.QToolBar):
            if tb.objectName() in names or tb.windowTitle() in names:
                tb.setVisible(True)
                shown += 1
        return shown
    except Exception as exc:
        App.Console.PrintLog("[HD] could not show the backed-up toolbars: %s\n" % exc)
        return 0


def _recover_toolbars():
    if not App.ParamGet(PREF).HasGroup(TOOLBAR_BACKUP_GROUP):
        return 0
    grp = App.ParamGet(TOOLBAR_BACKUP)
    if not (grp.GetBool(BACKUP_TAKEN, False) or grp.GetString(BACKUP_TAKEN, "")):
        return 0
    bars = App.ParamGet(STOCK_TOOLBARS)
    restored = 0
    for key in grp.GetBools():
        if key == BACKUP_TAKEN:
            continue
        bars.SetBool(key, grp.GetBool(key))
        restored += 1
    shown = _show_toolbars(_backup_visible(grp))
    App.ParamGet(PREF).RemGroup(TOOLBAR_BACKUP_GROUP)
    App.Console.PrintLog("[HD] toolbars restored from the ribbon backup: %d preference(s), %d shown\n"
                         % (restored, shown))
    return restored


def _ribbon_show_tab(name):
    try:
        _ribbon_call(("set_tab", "show_tab", "select_tab", "setCurrentTab"), name=name, tab=name)
    except Exception as exc:
        App.Console.PrintLog("[HD] ribbon tab %s not selected: %s\n" % (name, exc))


def _ribbon_current_tab():
    try:
        called, value = _ribbon_call(("current_tab", "active_tab", "currentTab"))
        return value if called else None
    except Exception:
        return None


def _tell_sketchmode(handle):
    from hybriddesign.gui import commands, sketchmode
    sketchmode.use_ribbon(_ribbon_show_tab if handle is not None else None,
                          current_tab=_ribbon_current_tab if handle is not None else None,
                          solid_tab=commands.RIBBON_SOLID_TAB,
                          sketch_tab=commands.RIBBON_SKETCH_TAB)


_quit_hooked = False


def _install_quit_hook():
    global _quit_hooked
    if _quit_hooked:
        return
    try:
        from PySide import QtWidgets
        from hybriddesign.gui import keymap
        app = QtWidgets.QApplication.instance()

        def _on_quit():
            try:
                _teardown_ribbon()
            except Exception:
                pass
            try:
                keymap.restore()
            except Exception:
                pass
            try:
                from hybriddesign.gui import tree_follow
                tree_follow.stop()
            except Exception:
                pass
            try:
                _restore_navigation()
            except Exception:
                pass
            try:
                from hybriddesign.gui import theme
                theme.detach()
            except Exception:
                pass

        app.aboutToQuit.connect(_on_quit)
        from hybriddesign.gui import static_objects
        static_objects.install()
        _quit_hooked = True
    except Exception as exc:
        App.Console.PrintLog("[HD] quit hook not installed: %s\n" % exc)


def stock_assembly_menu(registered=None):
    known = set(Gui.listCommands() if registered is None else registered)
    names = []
    for name in STOCK_ASSEMBLY_MENU:
        if name == "Separator":
            if names and names[-1] != "Separator":
                names.append(name)
        elif name in known:
            names.append(name)
    while names and names[-1] == "Separator":
        names.pop()
    return names


STOCK_ASSEMBLY_WORKBENCH = "AssemblyWorkbench"

_DEFAULT_DISABLED_WORKBENCHES = "NoneWorkbench,TestWorkbench,InspectionWorkbench,RobotWorkbench,OpenSCADWorkbench"


def stock_assembly_preferences_wanted(disabled=None, initialized=None, background=None):
    if initialized is None:
        try:
            initialized = hasattr(Gui.getWorkbench(STOCK_ASSEMBLY_WORKBENCH), "__Workbench__")
        except Exception:
            return False
    if initialized:
        return False
    if background is None:
        background = App.ParamGet("User parameter:BaseApp/Preferences/General").GetString(
            "BackgroundAutoloadModules", "")
    if STOCK_ASSEMBLY_WORKBENCH in [w.strip() for w in background.split(",")]:
        return False
    if disabled is None:
        disabled = App.ParamGet("User parameter:BaseApp/Preferences/Workbenches").GetString(
            "Disabled", _DEFAULT_DISABLED_WORKBENCHES)
    return STOCK_ASSEMBLY_WORKBENCH in [w.strip() for w in disabled.split(",")]


_stock_assembly_preferences = {"added": 0}


def stock_assembly_preferences_added():
    return _stock_assembly_preferences["added"]


def _add_stock_assembly_preferences():
    if not stock_assembly_preferences_wanted():
        return False
    try:
        import Preferences
        if os.path.basename(os.path.dirname(os.path.abspath(Preferences.__file__))) != "Assembly":
            App.Console.PrintLog("[HD] Assembly preferences not added: 'Preferences' is %s\n" % Preferences.__file__)
            return False
        from PySide.QtCore import QT_TRANSLATE_NOOP
        Gui.addPreferencePage(Preferences.PreferencesPage, QT_TRANSLATE_NOOP("QObject", "Assembly"))
        _stock_assembly_preferences["added"] += 1
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] Assembly preferences not added: %s\n" % exc)
        return False


def initialize(wb):
    global _initialized
    _step("commands")
    _check_version()
    _load_modules()
    from hybriddesign.gui import commands, keymap
    if not _initialized:
        commands.register_all()
        _initialized = True

        if _add_stock_assembly_preferences():
            App.Console.PrintLog("[HD] Assembly preference page added (the Assembly workbench is switched off)\n")

        try:
            restored = keymap.restore()
            if restored:
                App.Console.PrintLog("[HD] restored %d shortcuts from a previous session\n" % len(restored))
        except Exception as exc:
            App.Console.PrintLog("[HD] keymap flush failed: %s\n" % exc)

        try:
            from hybriddesign.gui import tree_follow
            if tree_follow.unpark():
                App.Console.PrintLog("[HD] SyncSelection given back from a previous session\n")
        except Exception as exc:
            App.Console.PrintLog("[HD] tree preference flush failed: %s\n" % exc)

        try:
            if App.ParamGet(PREF).HasGroup(TOOLBAR_BACKUP_GROUP) and _ribbon_module() is not None:
                _ribbon_call(("recover", "flush"))
            _recover_toolbars()
        except Exception as exc:
            App.Console.PrintLog("[HD] toolbar backup flush failed: %s\n" % exc)
        _install_quit_hook()

        try:
            from hybriddesign.gui import stock_guards
            stock_guards.guard_orphan_dialogs()
        except Exception as exc:
            App.Console.PrintLog("[HD] orphan task dialogs not guarded: %s\n" % exc)

        try:
            from hybriddesign.gui import measure_types
            if measure_types.register():
                App.Console.PrintLog("[HD] HD Measure registered with the measurement chooser\n")
        except Exception as exc:
            App.Console.PrintLog("[HD] HD Measure not registered: %s\n" % exc)
        try:
            from hybriddesign.gui import stock_menus
            stock_menus.install()
        except Exception as exc:
            App.Console.PrintLog("[HD] FreeCAD's menus keep their own Delete, Copy and Paste: %s\n" % exc)

    native_groups = commands.native_group_targets()
    if native_groups:
        wb.appendToolbar(NATIVE_ACTION_TOOLBAR, native_groups)

    for title, names in commands.TOOLBARS:
        wb.appendToolbar(title, names)
        wb.appendMenu(["HybridDesign", title.replace("HD ", "")], [n for n in names if n != "Separator"])

    for title, names in commands.MENU_ONLY:
        wb.appendMenu(["HybridDesign", title], list(names))
    stock_assembly = stock_assembly_menu()
    if stock_assembly:
        wb.appendMenu(["HybridDesign", STOCK_ASSEMBLY_MENU_TITLE], stock_assembly)
    App.Console.PrintLog("[HD] HybridDesign %s initialized (%d commands)\n" % (VERSION, len(commands.accelerators())))


def activated(wb):
    from PySide import QtWidgets
    for toolbar in Gui.getMainWindow().findChildren(QtWidgets.QToolBar):
        if toolbar.objectName() == NATIVE_ACTION_TOOLBAR or toolbar.windowTitle() == NATIVE_ACTION_TOOLBAR:
            toolbar.hide()
    if _startup_activation_is_transient():
        _startup["deferred"] = True
        App.Console.PrintLog("[HD] start-up activation deferred: %s\n" % _startup.get("why", ""))
        try:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, _complete_deferred_activation)
        except Exception:
            pass
        return
    _startup["deferred"] = False
    from hybriddesign.gui import keymap, sketchmode
    prefs = App.ParamGet(PREF)
    if prefs.GetBool("FusionKeys", True):
        _step("keymap")
        try:
            changes = keymap.apply()
            if changes:
                App.Console.PrintLog("[HD] keymap: %d conflicting shortcuts parked\n" % len(changes))
        except Exception as exc:
            warn("keymap could not be applied: %s" % exc)

    _step("theme")
    try:
        from hybriddesign.gui import theme
        theme.attach(chrome=False)
        theme.refresh()
    except Exception as exc:
        warn("our icons do not follow the theme: %s" % exc)
        try:
            from hybriddesign.gui import theme
            theme.material_chrome()
        except Exception as exc2:
            App.Console.PrintLog("[HD] material chrome not installed (%s)\n" % exc2)

    _step("icons")
    try:
        from hybriddesign.gui import stock_icons
        stock_icons.apply()
    except Exception as exc:
        warn("our icons were not lent to the stock commands: %s" % exc)

    _step("ribbon")
    try:
        handle = _install_ribbon()
    except Exception as exc:
        handle = None
        warn("the ribbon could not be installed, using the toolbars: %s" % exc)
    try:
        _tell_sketchmode(handle)
    except Exception as exc:
        warn("the sketch watcher was not told about the ribbon: %s" % exc)
    _step("viewport tools")
    try:
        sketchmode.start()
    except Exception as exc:
        warn("sketch mode watcher failed: %s" % exc)

    try:
        from hybriddesign.gui import grid
        grid.start()
    except Exception as exc:
        warn("the layout grid could not be shown: %s" % exc)

    try:
        from hybriddesign.gui import construction_mode
        construction_mode.start()
    except Exception as exc:
        warn("construction mode feedback could not be started: %s" % exc)

    try:
        from hybriddesign.gui import palette
        palette.start()
    except Exception as exc:
        warn("the palette could not be applied: %s" % exc)

    try:
        from hybriddesign.gui import chamfer_view
        chamfer_view.start()
    except Exception as exc:
        warn("the chamfer face hint could not be started: %s" % exc)

    try:
        from hybriddesign.gui import edit_guard
        edit_guard.start()

        from hybriddesign.gui import assembly_tools
        assembly_tools.start()

        from hybriddesign.gui import edit_extrude
        edit_extrude.start()

        from hybriddesign.gui import property_step
        property_step.start()
    except Exception as exc:
        warn("cross-file edits are not watched: %s" % exc)

    try:
        from hybriddesign.gui import formula_box
        formula_box.watch()
    except Exception as exc:
        warn("FreeCAD's own fields take no names of parameters: %s" % exc)

    try:
        from hybriddesign.gui import part_files
        part_files.start()
    except Exception as exc:
        warn("an assembly does not follow its parts' files by itself: %s" % exc)

    try:
        from hybriddesign.gui import clipboard_wait
        clipboard_wait.start()
    except Exception as exc:
        warn("a held clipboard may stop the window: %s" % exc)

    try:
        from hybriddesign.gui import one_side
        one_side.start()
    except Exception as exc:
        warn("closed parts are lit on both sides: %s" % exc)

    try:
        from hybriddesign.gui import hole_cut
        hole_cut.start()
    except Exception as exc:
        warn("the sizes of a counterbore are not kept: %s" % exc)

    try:
        from hybriddesign.gui import link_marks
        link_marks.start()
    except Exception as exc:
        warn("copies of parts are computed again at every solve: %s" % exc)

    try:
        from hybriddesign.gui import stock_dialog
        stock_dialog.start()
    except Exception as exc:
        warn("OK in FreeCAD's dialogs builds everything again: %s" % exc)

    try:
        from hybriddesign.gui import region_hover
        region_hover.start()
    except Exception as exc:
        warn("the region highlight could not be started: %s" % exc)

    try:
        from hybriddesign.gui import sketch_pick
        sketch_pick.start()
    except Exception as exc:
        warn("the sketch-first pick could not be started: %s" % exc)

    try:
        from hybriddesign.gui import sketch_smoothing
        sketch_smoothing.start()
    except Exception as exc:
        warn("sketch line smoothing could not be started: %s" % exc)

    try:
        from hybriddesign.gui import sketch_nearest
        sketch_nearest.start()
    except Exception as exc:
        warn("the nearest pick in sketches could not be started: %s" % exc)

    try:
        from hybriddesign.gui import edge_highlight
        edge_highlight.start()
    except Exception as exc:
        warn("the thick edge highlight could not be started: %s" % exc)

    try:
        from hybriddesign.gui import orbit
        orbit.start()
    except Exception as exc:
        warn("our orbit could not be installed: %s" % exc)

    try:
        from hybriddesign.gui import zoom_clamp
        zoom_clamp.start()
    except Exception as exc:
        warn("the zoom limits could not be applied: %s" % exc)

    try:
        from hybriddesign.gui import hover_gate
        hover_gate.start()
    except Exception as exc:
        warn("the hover gate could not be installed: %s" % exc)
    try:
        from hybriddesign.gui import reparent

        reparent.install()
    except Exception as exc:
        warn("tree watcher could not be started: %s" % exc)

    try:
        from hybriddesign.gui import linked
        linked.install()
    except Exception as exc:
        warn("picked bodies are not activated: %s" % exc)

    try:
        from hybriddesign.gui import preview_process
        preview_process.install_pick_warmup()
    except Exception as exc:
        warn("the preview worker is not started ahead: %s" % exc)

    try:
        from hybriddesign.ops import refs
        refs.install_pin_follow()
    except Exception as exc:
        warn("sketches on referenced faces do not follow them: %s" % exc)

    try:
        from hybriddesign.ops import refs
        refs.install_foreign_names()
    except Exception as exc:
        warn("references to other files keep their names: %s" % exc)

    try:
        from hybriddesign.gui import xundo
        xundo.install()
    except Exception as exc:
        warn("undo across files is not available: %s" % exc)

    try:
        from hybriddesign.gui import exact_indicator
        exact_indicator.install()
    except Exception as exc:
        warn("the exact geometry indicator is not available: %s" % exc)

    try:
        from hybriddesign import save_errno
        save_errno.install()
    except Exception as exc:
        warn("a save may be refused for an old error: %s" % exc)

    try:
        from hybriddesign.gui import thumbnail_guard
        thumbnail_guard.install()
    except Exception as exc:
        warn("colours of part files saved without a view are not guarded: %s" % exc)

    try:
        from hybriddesign.gui import show_guard
        show_guard.install()
    except Exception as exc:
        warn("the start of the sketch editor is not guarded: %s" % exc)

    try:
        from hybriddesign.gui import appearance_follow
        appearance_follow.install()
    except Exception as exc:
        warn("new features do not keep the body's colour: %s" % exc)

    try:
        from hybriddesign.gui import tree_follow
        if tree_follow.enabled():
            tree_follow.start()
    except Exception as exc:
        warn("the tree does not follow the 3D selection: %s" % exc)

    try:
        from hybriddesign.gui import tree_fold
        tree_fold.start()
    except Exception as exc:
        warn("the tree does not fold what is not active: %s" % exc)

    try:
        from hybriddesign.gui import tree_docs
        tree_docs.start()
    except Exception as exc:
        warn("the tree shows every open file at the top: %s" % exc)

    try:
        from hybriddesign.gui import quick_measure
        quick_measure.start()
    except Exception as exc:
        warn("quick measure is not shown: %s" % exc)

    try:
        from hybriddesign.gui import timeline
        timeline.start()
    except Exception as exc:
        warn("the timeline is not shown: %s" % exc)
    _review_block("back")
    if prefs.GetBool("FusionNavigation", True):
        nav = App.ParamGet("User parameter:BaseApp/Preferences/View")
        previous = nav.GetString("NavigationStyle", "")
        if previous != FUSION_NAVIGATION:
            prefs.SetString("NavigationBackup", previous)
            nav.SetString("NavigationStyle", FUSION_NAVIGATION)


def _restore_navigation():
    prefs = App.ParamGet(PREF)
    previous = prefs.GetString("NavigationBackup", "")
    if not previous:
        return
    nav = App.ParamGet("User parameter:BaseApp/Preferences/View")
    if nav.GetString("NavigationStyle", "") == FUSION_NAVIGATION:
        nav.SetString("NavigationStyle", previous)
    prefs.RemString("NavigationBackup")


def deactivated(wb):
    if _startup["deferred"]:
        _startup["deferred"] = False
        return
    from hybriddesign.gui import commands, keymap, sketchmode

    _review_block("leave")

    try:
        commands.cancel_sketch_gate()
    except Exception:
        pass

    try:
        _tell_sketchmode(None)
    except Exception:
        pass
    try:
        _teardown_ribbon()
    except Exception as exc:
        warn("the ribbon could not be removed: %s" % exc)

    try:
        from hybriddesign.gui import grid
        grid.stop()
    except Exception as exc:
        warn("the layout grid could not be removed: %s" % exc)

    try:
        from hybriddesign.gui import section
        section.stop_all()
    except Exception as exc:
        warn("the section display mode could not be switched off: %s" % exc)
    try:
        from hybriddesign.gui import construction_mode
        construction_mode.stop()
    except Exception as exc:
        warn("construction mode feedback could not be removed: %s" % exc)

    try:
        from hybriddesign.gui import region_hover
        region_hover.stop()
    except Exception as exc:
        warn("the region highlight could not be removed: %s" % exc)
    try:
        from hybriddesign.gui import sketch_pick
        sketch_pick.stop()
    except Exception as exc:
        warn("the sketch-first pick could not be removed: %s" % exc)
    try:
        from hybriddesign.gui import sketch_smoothing
        sketch_smoothing.stop()
    except Exception as exc:
        warn("sketch line smoothing could not be removed: %s" % exc)
    try:
        from hybriddesign.gui import sketch_nearest
        sketch_nearest.stop()
    except Exception as exc:
        warn("the nearest pick in sketches could not be removed: %s" % exc)
    try:
        from hybriddesign.gui import edge_highlight
        edge_highlight.stop()
    except Exception as exc:
        warn("the thick edge highlight could not be removed: %s" % exc)

    try:
        from hybriddesign.gui import orbit
        orbit.stop()
    except Exception as exc:
        warn("our orbit could not be removed: %s" % exc)

    try:
        from hybriddesign.gui import zoom_clamp
        zoom_clamp.stop()
    except Exception as exc:
        warn("the zoom limits could not be removed: %s" % exc)

    try:
        from hybriddesign.gui import hover_gate
        hover_gate.stop()
    except Exception as exc:
        warn("the hover gate could not be removed: %s" % exc)

    try:
        from hybriddesign.gui import theme
        theme.detach()
    except Exception as exc:
        warn("the theme watcher could not be stopped: %s" % exc)

    try:
        from hybriddesign.gui import stock_icons
        stock_icons.restore()
    except Exception as exc:
        warn("the stock icons could not be given back: %s" % exc)
    try:
        _restore_navigation()
    except Exception as exc:
        warn("navigation style could not be restored: %s" % exc)
    try:
        sketchmode.stop()
    except Exception:
        pass

    try:
        from hybriddesign.gui import tree_follow
        tree_follow.stop()
    except Exception as exc:
        warn("the tree preference could not be given back: %s" % exc)
    try:
        from hybriddesign.gui import tree_fold
        tree_fold.stop()
    except Exception as exc:
        warn("the tree fold could not be stopped: %s" % exc)
    try:
        from hybriddesign.gui import tree_docs
        tree_docs.stop()
    except Exception as exc:
        warn("the hidden file rows of the tree could not be shown again: %s" % exc)
    try:
        from hybriddesign.gui import quick_measure
        quick_measure.stop()
    except Exception as exc:
        warn("quick measure could not be stopped: %s" % exc)
    try:
        from hybriddesign.gui import timeline
        timeline.stop()
    except Exception as exc:
        warn("the timeline could not be closed: %s" % exc)
    try:
        from hybriddesign.gui import preview_process
        preview_process.uninstall_pick_warmup()
    except Exception as exc:
        warn("the preview worker's pick watch was not removed: %s" % exc)

    try:
        keymap.restore()
    except Exception as exc:
        warn("keymap could not be restored: %s" % exc)


def _selection_holds_a_body():
    try:
        from hybriddesign.ops import context
        return any(context.body_of(sel.Object) is not None for sel in Gui.Selection.getSelectionEx("", 1))
    except Exception:
        return False


def _selection_holds_an_occurrence():
    try:
        from hybriddesign.gui import independent
        return independent.offered()
    except Exception:
        return False


def _selection_can_become_a_component():
    try:
        from hybriddesign.ops import context, external
        for sel in Gui.Selection.getSelectionEx("", 1):
            obj = sel.Object
            if context.body_of(obj) is not None or external.convertible(obj):
                return True
    except Exception:
        return False
    return False


def _selection_can_go_to_file():
    try:
        from hybriddesign.ops import to_file
        for sel in Gui.Selection.getSelectionEx("", 1):
            obj = sel.Object
            if obj is None or obj.TypeId == "App::Link" or obj.Document is not App.ActiveDocument:
                continue
            to_file.target_of(obj)
            return True
    except Exception:
        return False
    return False


def context_menu(wb, recipient):
    from hybriddesign.gui import open_original
    original = ["HD_OpenOriginal"] if open_original.offered() else []
    try:
        from hybriddesign.gui import followed_files
        original += ["HD_StopFollowing"] if followed_files.selected() else []
    except Exception as exc:
        App.Console.PrintLog("[HD] the menu does not know what follows another file: %s\n" % exc)
    body = _selection_holds_a_body()
    wrappable = body or _selection_can_become_a_component()
    try:
        from hybriddesign.gui import edit_extrude
        edit = [name for name in (edit_extrude.editor(edit_extrude.selected_feature()),) if name]
    except Exception:
        edit = []
    independent = ["HD_MakeIndependent"] if _selection_holds_an_occurrence() else []
    to_file = ["HD_SaveToFile"] if _selection_can_go_to_file() else []
    if recipient == "View":
        wb.appendContextMenu("", original + independent + edit + ["HD_Extrude", "HD_Hole", "HD_PressPull", "HD_Joint", "HD_CreateSketch"]
                             + (["HD_TransformToComponent"] if wrappable else []) + to_file
                             + (["HD_Copy"] if body else []) + ["HD_Paste"]
                             + (["HD_Remove"] if body else []))
    elif recipient == "Tree":
        wb.appendContextMenu("", original + edit + independent
                             + (["HD_TransformToComponent"] if wrappable else []) + to_file
                             + ["HD_NewComponent", "HD_NewBody", "HD_Ground", "HD_TreeShowAllFiles"]
                             + (["HD_Remove"] if body else []))
