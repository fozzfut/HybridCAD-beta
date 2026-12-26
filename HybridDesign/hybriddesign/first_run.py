# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The first load of the workbench: make HybridDesign the workbench FreeCAD starts in, once."""
GENERAL = "User parameter:BaseApp/Preferences/General"
PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
AUTOLOAD = "AutoloadModule"
WORKBENCH = "HybridDesignWorkbench"
CLAIMED = "DefaultWorkbenchClaimed"
BEFORE = "DefaultWorkbenchBefore"
TOOLBARS = "User parameter:BaseApp/MainWindow/Toolbars"
TOOLBAR_BACKUP = PREF + "/ToolbarBackup"
NAMES_MIGRATED = "ToolbarNamesMigrated"
VIEW = "User parameter:BaseApp/Preferences/View"
COLOURS_CLAIMED = "SelectionColoursClaimed"
COLOURS_BEFORE = "SelectionColoursBefore"


HIGHLIGHT = 0xFFD94DFF
SELECTION = 0x29A659FF


STOCK_HIGHLIGHT = (0x246EABFF,)
STOCK_SELECTION = (0x35A047FF,)


def claim_default_workbench(general=GENERAL, pref=PREF):
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(CLAIMED, False):
        return False, None
    group = App.ParamGet(general)
    previous = group.GetString(AUTOLOAD, "")
    changed = previous != WORKBENCH
    if changed:
        group.SetString(AUTOLOAD, WORKBENCH)
    mine.SetString(BEFORE, previous)
    mine.SetBool(CLAIMED, True)
    return changed, previous


FULL_ACCESS = "AgentFullAccess"
FULL_ACCESS_DECIDED = "AgentFullAccessDecided"


def keep_agent_access(pref=PREF):
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(FULL_ACCESS_DECIDED, False):
        return False
    keep = mine.GetBool(CLAIMED, False) and FULL_ACCESS not in mine.GetBools()
    if keep:
        mine.SetBool(FULL_ACCESS, True)
    mine.SetBool(FULL_ACCESS_DECIDED, True)
    return keep


BACKGROUND = "BackgroundAutoloadModules"
PRELOADED = ("AssemblyWorkbench", "TechDrawWorkbench")
PRELOAD_DONE = "PreloadAssemblyTechDraw"


PRELOADED_SKETCHER = ("SketcherWorkbench",)
PRELOAD_SKETCHER_DONE = "PreloadSketcher"


def preload_workbenches(general=GENERAL, pref=PREF, wanted=PRELOADED, done=PRELOAD_DONE):
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(done, False):
        return []
    group = App.ParamGet(general)
    have = [m for m in group.GetString(BACKGROUND, "").split(",") if m.strip()]
    added = [w for w in wanted if w not in have]
    if added:
        group.SetString(BACKGROUND, ",".join(have + added))
    mine.SetBool(done, True)
    return added


WORKBENCHES = "User parameter:BaseApp/Preferences/Workbenches"
DISABLED = "Disabled"
ENABLE_DONE = "EnableAssemblyTechDraw"
STOCK_DISABLED = "NoneWorkbench,TestWorkbench,InspectionWorkbench,RobotWorkbench,OpenSCADWorkbench"


def enable_workbenches(workbenches=WORKBENCHES, pref=PREF, wanted=PRELOADED):
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(ENABLE_DONE, False):
        return []
    group = App.ParamGet(workbenches)
    disabled = [w.strip() for w in group.GetString(DISABLED, STOCK_DISABLED).split(",") if w.strip()]
    on = [w for w in wanted if w in disabled]
    if on:
        group.SetString(DISABLED, ",".join(w for w in disabled if w not in on))
    mine.SetBool(ENABLE_DONE, True)
    return on


SKETCHER = "User parameter:BaseApp/Preferences/Mod/Sketcher"
AUTO_RECOMPUTE = "AutoRecompute"
AUTO_RECOMPUTE_DONE = "SketchAutoRecomputeOff"


def draw_without_rebuilding(sketcher=SKETCHER, pref=PREF):
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(AUTO_RECOMPUTE_DONE, False):
        return False
    group = App.ParamGet(sketcher)
    was_on = group.GetBool(AUTO_RECOMPUTE, False)
    if was_on:
        group.SetBool(AUTO_RECOMPUTE, False)
    mine.SetBool(AUTO_RECOMPUTE_DONE, True)
    return was_on


SUPERFLUOUS = "AutoRemoveRedundants"
SUPERFLUOUS_DONE = "SketchSuperfluousGo"


def take_superfluous_away(sketcher=SKETCHER, pref=PREF):
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(SUPERFLUOUS_DONE, False):
        return False
    group = App.ParamGet(sketcher)
    chosen = SUPERFLUOUS in group.GetBools()
    if not chosen:
        group.SetBool(SUPERFLUOUS, True)
    mine.SetBool(SUPERFLUOUS_DONE, True)
    return not chosen


DOCUMENT = "User parameter:BaseApp/Preferences/Document"
UNDO_SIZE = "MaxUndoSize"
UNDO_SIZE_DONE = "UndoStepsRaised"
STOCK_UNDO_STEPS = 20
UNDO_STEPS = 100


def keep_more_steps(document=DOCUMENT, pref=PREF):
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(UNDO_SIZE_DONE, False):
        return None
    group = App.ParamGet(document)
    before = group.GetInt(UNDO_SIZE, STOCK_UNDO_STEPS)
    raised = before == STOCK_UNDO_STEPS
    if raised:
        group.SetInt(UNDO_SIZE, UNDO_STEPS)
    mine.SetBool(UNDO_SIZE_DONE, True)
    return (before, UNDO_STEPS) if raised else None


HOME_VIEW = "NewDocumentCameraOrientation"
HOME_VIEW_DONE = "HomeViewSet"


def home_from_the_corner(view=VIEW, pref=PREF):
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(HOME_VIEW_DONE, False):
        return False
    group = App.ParamGet(view)
    chosen = bool(group.GetString(HOME_VIEW, ""))
    if not chosen:
        group.SetString(HOME_VIEW, "Trimetric")
    mine.SetBool(HOME_VIEW_DONE, True)
    return not chosen


NAVICUBE = "User parameter:BaseApp/Preferences/NaviCube"
CUBE_CORNER = "CornerNaviCube"
UPPER_LEFT = 0
SMALL_SCREEN = 800


def screen_height():
    try:
        from PySide import QtGui
        screen = QtGui.QGuiApplication.primaryScreen()
        return screen.availableGeometry().height() if screen is not None else 0
    except Exception:
        return 0


def cube_beside_the_panel(cube=NAVICUBE, pref=PREF, height=None):
    import FreeCAD as App
    group = App.ParamGet(cube)
    if App.ParamGet(pref).GetBool(CLAIMED, False) or CUBE_CORNER in group.GetInts():
        return False
    if height is None:
        height = screen_height()
    if not 0 < height < SMALL_SCREEN:
        return False
    group.SetInt(CUBE_CORNER, UPPER_LEFT)
    return True


def migrate_names(toolbars=TOOLBARS, backup=TOOLBAR_BACKUP, pref=PREF):
    import FreeCAD as App
    from hybriddesign import names as name_table
    mine = App.ParamGet(pref)
    if mine.GetBool(NAMES_MIGRATED, False):
        return []
    moved = []
    for group_name in (toolbars, backup):
        group = App.ParamGet(group_name)
        present = set(group.GetBools())
        for old, new in name_table.TOOLBARS.items():
            if old not in present:
                continue
            if new not in present:
                group.SetBool(new, group.GetBool(old, True))
                moved.append((old, new))
            group.RemBool(old)
    mine.SetBool(NAMES_MIGRATED, True)
    if moved:
        App.Console.PrintLog("[HD] toolbar settings carried over: %s\n"
                             % ", ".join("%s -> %s" % pair for pair in moved))
    return moved


def set_selection_colours(view=VIEW, pref=PREF):
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(COLOURS_CLAIMED, False):
        return []
    group = App.ParamGet(view)
    written, before = [], []
    for key, wanted, stock in (("HighlightColor", HIGHLIGHT, STOCK_HIGHLIGHT),
                               ("SelectionColor", SELECTION, STOCK_SELECTION)):
        present = key in group.GetUnsigneds()
        current = group.GetUnsigned(key, 0) if present else None
        before.append("%s=%s" % (key, "unset" if current is None else hex(current)))
        if present and current not in stock and current != wanted:
            continue
        if current != wanted:
            group.SetUnsigned(key, wanted)
            written.append((key, current, wanted))
    mine.SetString(COLOURS_BEFORE, ", ".join(before))
    mine.SetBool(COLOURS_CLAIMED, True)
    if written:
        App.Console.PrintLog("[HD] 3D highlight colours set: %s\n"
                             % ", ".join("%s %s -> %s" % (k, "unset" if o is None else hex(o), hex(n))
                                         for k, o, n in written))
    return written


MAIN_WINDOW = "User parameter:BaseApp/Preferences/MainWindow"
START = "User parameter:BaseApp/Preferences/Mod/Start"
THEME_APPLIED = "DefaultThemeApplied"
THEME_BEFORE = "DefaultThemeBefore"
THEME_CHOSEN = "DefaultThemeChosen"


STOCK_SHEETS = ("", "FreeCAD.qss")
STOCK_THEMES = ("", "Classic", "FreeCAD Classic", "FreeCAD Dark", "FreeCAD Light")
HD_SHEET_PREFIX = "HybridDesign_"


MAXIMIZED = "Maximized"
GEOMETRY = "Geometry"


def start_maximized(main_window=MAIN_WINDOW, pref=PREF):
    import FreeCAD as App
    group = App.ParamGet(main_window)
    if App.ParamGet(pref).GetBool(CLAIMED, False) or MAXIMIZED in group.GetBools() or group.GetString(GEOMETRY, ""):
        return False
    group.SetBool(MAXIMIZED, True)
    return True


def system_dark():
    try:
        from PySide import QtCore, QtGui
        hints = QtGui.QGuiApplication.styleHints()
        scheme = hints.colorScheme() if hints is not None else None
        if scheme == QtCore.Qt.ColorScheme.Dark:
            return True
        if scheme == QtCore.Qt.ColorScheme.Light:
            return False
    except Exception:
        pass
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except Exception:
        return False


def insert_cfg(path):
    import xml.etree.ElementTree as ET
    import FreeCAD as App
    setters = {"FCText": lambda g, n, e: g.SetString(n, e.text or ""),
               "FCBool": lambda g, n, e: g.SetBool(n, e.get("Value") == "1"),
               "FCInt": lambda g, n, e: g.SetInt(n, int(e.get("Value"))),
               "FCUInt": lambda g, n, e: g.SetUnsigned(n, int(e.get("Value"))),
               "FCFloat": lambda g, n, e: g.SetFloat(n, float(e.get("Value")))}
    root = ET.parse(path).getroot()
    top = root.find("FCParamGroup")
    count = [0]

    def walk(element, names):
        group = App.ParamGet("User parameter:" + "/".join(names)) if names else None
        for child in element:
            if child.tag == "FCParamGroup":
                walk(child, names + [child.get("Name")])
            elif child.tag in setters and group is not None:
                setters[child.tag](group, child.get("Name"), child)
                count[0] += 1
    walk(top if top is not None else root, [])
    return count[0]


def apply_default_theme(hd_dir, dark=None, main_window=MAIN_WINDOW, start=START, pref=PREF):
    import os
    import FreeCAD as App
    mine = App.ParamGet(pref)
    if mine.GetBool(THEME_APPLIED, False):
        return None
    group = App.ParamGet(main_window)
    sheet = group.GetString("StyleSheet", "")
    theme = group.GetString("Theme", "")
    mine.SetString(THEME_BEFORE, "Theme=%s; StyleSheet=%s" % (theme, sheet))
    applied = None
    if (os.path.basename(sheet) in STOCK_SHEETS and theme in STOCK_THEMES
            and not os.path.basename(sheet).startswith(HD_SHEET_PREFIX)):
        if dark is None:
            dark = system_dark()
        name = "HybridDesign_Dark" if dark else "HybridDesign_Light"
        pack = os.path.join(hd_dir, name, name + ".cfg")
        if os.path.isfile(pack):
            insert_cfg(pack)
            applied = name
            mine.SetString(THEME_CHOSEN, name)
            App.Console.PrintLog("[HD] theme %s applied on the first load (was Theme=%r, StyleSheet=%r)\n"
                                 % (name, theme, sheet))
    starting = App.ParamGet(start)
    starting.SetBool("FirstStart2024", False)
    starting.SetBool("Migration2024Complete", True)
    mine.SetBool(THEME_APPLIED, True)
    return applied
