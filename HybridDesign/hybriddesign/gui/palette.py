# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""One palette for what the 3D view draws: the model, its highlight, and every kind of sketch curve."""
import json

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
MODE_KEY = "Palette"
APPLIED_KEY = "PaletteApplied"
SNAPSHOT_KEY = "PaletteSnapshot"
WRITTEN_KEY = "PaletteWritten"
MODES = ("hd2026", "stock", "off")
DEFAULT_MODE = "hd2026"
NAME = "hd2026"
VERSION = "hd2026.1"

VIEW = "View"
SKETCHER_GENERAL = "Mod/Sketcher/General"
ROOT = "User parameter:BaseApp/Preferences/"
MAIN_WINDOW = "User parameter:BaseApp/Preferences/MainWindow"


ROLE_KEYS = {
    "model_face": [(VIEW, "DefaultShapeColor")],
    "model_edge": [(VIEW, "DefaultShapeLineColor"), (VIEW, "DefaultShapeVertexColor")],
    "hover": [(VIEW, "HighlightColor")],
    "selection": [(VIEW, "SelectionColor")],
    "sketch_curve": [(VIEW, "EditedEdgeColor")],
    "sketch_shown": [(VIEW, "SketchEdgeColor"), (VIEW, "SketchVertexColor")],
    "fully": [(VIEW, "FullyConstrainedColor"), (VIEW, "FullyConstraintElementColor")],
    "construction": [(VIEW, "ConstructionColor")],
    "construction_fully": [(VIEW, "FullyConstraintConstructionElementColor")],
    "external": [(VIEW, "ExternalColor")],
    "external_defining": [(VIEW, "ExternalDefiningColor")],
    "internal": [(VIEW, "InternalAlignedGeoColor")],
    "internal_fully": [(VIEW, "FullyConstraintInternalAlignmentColor")],
    "invalid": [(VIEW, "InvalidSketchColor")],
    "dimension": [(VIEW, "ConstrainedDimColor"), (VIEW, "ConstrainedIcoColor")],
    "dimension_reference": [(VIEW, "NonDrivingConstrDimColor")],
    "dimension_expression": [(VIEW, "ExprBasedConstrDimColor")],
    "dimension_off": [(VIEW, "DeactivatedConstrDimColor")],
    "cursor_text": [(VIEW, "CursorTextColor")],
    "crosshair": [(VIEW, "CursorCrosshairColor")],
}


PALETTE = {
    "light": {
        "model_face": "#CDD2D7",
        "model_edge": "#2E3439",
        "hover": "#007BA8",
        "selection": "#1D4ED8",
        "sketch_curve": "#2B3238",
        "sketch_shown": "#4A5258",
        "fully": "#1E7A34",
        "construction": "#B45309",
        "construction_fully": "#8A3D06",
        "external": "#9353D1",
        "external_defining": "#541A9E",
        "internal": "#5E6A12",
        "internal_fully": "#3F4A0C",
        "invalid": "#A3120F",
        "dimension": "#BA1B1B",
        "dimension_reference": "#475A66",
        "dimension_expression": "#A14100",
        "dimension_off": "#8A8F94",
        "cursor_text": "#006784",
        "crosshair": "#333333",
    },
    "dark": {
        "model_face": "#5F676E",
        "model_edge": "#15191C",
        "hover": "#4FD6F2",
        "selection": "#A3BEFF",
        "sketch_curve": "#E6EAED",
        "sketch_shown": "#C3CBD1",
        "fully": "#8ADB9C",
        "construction": "#FFB067",
        "construction_fully": "#FFCB94",
        "external": "#D7AEFF",
        "external_defining": "#EBDDFF",
        "internal": "#D6D48C",
        "internal_fully": "#E3E2B0",
        "invalid": "#FFB0A8",
        "dimension": "#FFB4A9",
        "dimension_reference": "#B0BEC5",
        "dimension_expression": "#FFB691",
        "dimension_off": "#8A9297",
        "cursor_text": "#7AD2F7",
        "crosshair": "#DFE3E6",
    },
}


GROUNDS = {
    "light": {"bg": "#FFFFFF", "face": "#CDD2D7"},
    "dark": {"bg_top": "#13181B", "bg_bottom": "#2A3035", "face": "#5F676E"},
}


_ALL = ("bg", "bg_top", "bg_bottom", "face")
_BACKGROUND = ("bg", "bg_top", "bg_bottom")
LINE_ROLES = dict((role, _ALL) for role in ROLE_KEYS if role not in ("model_face", "model_edge"))
LINE_ROLES["model_edge"] = ("face",)
LINE_ROLES["dimension_off"] = _BACKGROUND

PAIRS = (("hover", "selection"), ("selection", "external_defining"), ("selection", "external"),
         ("hover", "construction"), ("sketch_curve", "fully"), ("external", "external_defining"),
         ("construction", "external"), ("construction", "invalid"), ("fully", "internal"),
         ("selection", "sketch_curve"), ("hover", "internal"), ("invalid", "external_defining"),
         ("hover", "dimension_reference"), ("dimension_reference", "dimension_off"))


CURRENT_OWNER = {
    "model_face": "#727980", "model_edge": "#191919", "hover": "#FFD94D", "selection": "#29A659",
    "sketch_curve": "#333333", "sketch_shown": "#333333", "fully": "#2E7D32", "construction": "#7B4FD4",
    "construction_fully": "#5B2FB4", "external": "#7B1FA2", "external_defining": "#CC3399", "internal": "#006784",
    "invalid": "#A14100", "dimension": "#BA1B1B",
}


OVERLAYS = {
    "light": {"profile_hover_fill": "#FF991A", "profile_hover_line": "#CC5C00", "profile_picked_fill": "#2178E0",
              "profile_picked_line": "#0F4A9E", "ghost_join": "#29A659", "ghost_new": "#3DBD7A",
              "ghost_cut": "#D94738", "ghost_intersect": "#3373CC", "plane": "#ED9933"},
    "dark": {"profile_hover_fill": "#FFB842", "profile_hover_line": "#FFDE85", "profile_picked_fill": "#5CABFF",
             "profile_picked_line": "#ADD9FF", "ghost_join": "#29A659", "ghost_new": "#3DBD7A",
             "ghost_cut": "#D94738", "ghost_intersect": "#3373CC", "plane": "#ED9933"},
}


STOCK = {
    "DefaultShapeColor": 0xCCCCCCFF, "DefaultShapeLineColor": 0x000000FF, "DefaultShapeVertexColor": 0x191919FF,
    "HighlightColor": 0x0AC8FFFF, "SelectionColor": 0x00ABFFFF,
    "EditedEdgeColor": 0xFFFFFFFF, "SketchEdgeColor": 0xFFFFFFFF, "SketchVertexColor": 0xFFFFFFFF,
    "FullyConstrainedColor": 0x00FF00FF, "FullyConstraintElementColor": 0x80CF9EFF,
    "ConstructionColor": 0x0000DBFF, "FullyConstraintConstructionElementColor": 0x8FA8FCFF,
    "ExternalColor": 0xCC3399FF, "ExternalDefiningColor": 0xCC3399FF,
    "InternalAlignedGeoColor": 0xB2B27FFF, "FullyConstraintInternalAlignmentColor": 0xDEDEC7FF,
    "InvalidSketchColor": 0xFF6B00FF,
    "ConstrainedDimColor": 0xFF2600FF, "ConstrainedIcoColor": 0xFF2600FF, "NonDrivingConstrDimColor": 0x0026FFFF,
    "ExprBasedConstrDimColor": 0xFF7F26FF, "DeactivatedConstrDimColor": 0x7F7F7FFF,
    "CursorTextColor": 0x0000FFFF, "CursorCrosshairColor": 0xFFFFFFFF,
}


STOCK_PAGE = {
    "ExternalColor": (0xCC3373FF,), "ExternalDefiningColor": (0xCC3399FF,), "EditedEdgeColor": (0xFFFFFFFF,),
    "ConstructionColor": (0x0000DCFF,), "FullyConstraintElementColor": (0x80D0A0FF,),
    "FullyConstraintConstructionElementColor": (0x8FA9FDFF,), "FullyConstraintInternalAlignmentColor": (0xDEDEC8FF,),
    "InvalidSketchColor": (0xFF6D00FF,), "CreateLineColor": (0x7F7F7FFF,), "CursorTextColor": (0x0000FFFF,),
    "HighlightColor": (0xE1E114FF, 0x246EABFF), "SelectionColor": (0x1CAD1CFF, 0x35A047FF),
    "DefaultShapeLineColor": (0x191919FF,),
}


HD_BEFORE = {
    "ConstrainedDimColor": (0xBA1B1BFF, 0xFFB4A9FF),
    "ConstrainedIcoColor": (0xBA1B1BFF, 0xFFB4A9FF),
    "ConstructionColor": (0x006784FF, 0x7AD2F7FF, 0x7B4FD4FF, 0xB69BF5FF),
    "CursorCrosshairColor": (0x333333FF, 0xDFE3E6FF),
    "CursorTextColor": (0x006784FF, 0x7AD2F7FF),
    "DeactivatedConstrDimColor": (0x6E6E6EFF, 0x9AA1A5FF),
    "DefaultShapeLineColor": (0x191919FF,),
    "EditedEdgeColor": (0x333333FF, 0xDFE3E6FF),
    "ExprBasedConstrDimColor": (0xA14100FF, 0xFFB691FF),
    "ExternalColor": (0x7B1FA2FF, 0xD0A8FFFF),
    "FullyConstrainedColor": (0x1B481DFF, 0x2E7D32FF, 0xA5D6A7FF),
    "FullyConstraintConstructionElementColor": (0x00695CFF, 0x5B2FB4FF, 0x80CBC4FF, 0x8E74D6FF, 0xC3B0F7FF),
    "FullyConstraintElementColor": (0x1B481DFF, 0x2E7D32FF, 0xA5D6A7FF),
    "FullyConstraintInternalAlignmentColor": (0x00695CFF, 0x80CBC4FF),
    "InternalAlignedGeoColor": (0x006784FF, 0x7AD2F7FF),
    "InvalidSketchColor": (0xA14100FF, 0xFFB691FF),
    "NonDrivingConstrDimColor": (0x006784FF, 0x7AD2F7FF),
    "SketchEdgeColor": (0x333333FF, 0xDFE3E6FF),
    "SketchVertexColor": (0x333333FF, 0xDFE3E6FF),
    "HighlightColor": (0xFFD94DFF,),
    "SelectionColor": (0x29A659FF,),
}


def pack(colour):
    return (int(colour.lstrip("#"), 16) << 8) | 0xFF


def unpack(packed):
    return "#%06X" % ((int(packed) >> 8) & 0xFFFFFF)


def wanted(variant, mode=NAME):
    out = {}
    for role, keys in ROLE_KEYS.items():
        for group, key in keys:
            if mode == "stock":
                out[(group, key)] = STOCK[key]
            else:
                out[(group, key)] = pack(PALETTE[variant][role])
    return out


def _name(group, key):
    return "%s/%s" % (group, key)


def _group(group):
    import FreeCAD as App
    return App.ParamGet(ROOT + group)


def read(group, key):
    grp = _group(group)
    return grp.GetUnsigned(key, 0) if key in grp.GetUnsigneds() else None


def _pack_values(paths):
    import os
    import xml.etree.ElementTree as ET
    out = {}
    for path in paths:
        if not os.path.isfile(path):
            continue
        try:
            root = ET.parse(path).getroot()
        except Exception:
            continue

        def walk(element, names):
            for child in element:
                if child.tag == "FCParamGroup":
                    walk(child, names + [child.get("Name")])
                elif child.tag == "FCUInt" and names[-1:] in (["View"], ["General"]):
                    try:
                        out.setdefault(child.get("Name"), set()).add(int(child.get("Value")))
                    except (TypeError, ValueError):
                        pass
        walk(root, [])
    return out


_known = {}


def known_values():
    if _known:
        return _known
    import glob
    import os
    stock, hd = {}, {}
    for key, value in STOCK.items():
        stock.setdefault(key, set()).add(value)
    for key, values in STOCK_PAGE.items():
        stock.setdefault(key, set()).update(values)
    try:
        import FreeCAD as App
        packs = glob.glob(os.path.join(App.getResourceDir(), "Gui", "PreferencePacks", "*", "*.cfg"))
    except Exception:
        packs = []
    for key, values in _pack_values(packs).items():
        stock.setdefault(key, set()).update(values)
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ours = [os.path.join(here, n, n + ".cfg") for n in ("HybridDesign_Light", "HybridDesign_Dark")]
    for key, values in _pack_values(ours).items():
        hd.setdefault(key, set()).update(values)
    for key, values in HD_BEFORE.items():
        hd.setdefault(key, set()).update(values)
    _known["stock"], _known["hd"] = stock, hd
    return _known


def _state():
    import FreeCAD as App
    grp = App.ParamGet(PARAM)

    def load(key):
        try:
            data = json.loads(grp.GetString(key, "") or "{}")
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}
    return grp, load(SNAPSHOT_KEY), load(WRITTEN_KEY)


def owner_of(group, key, current, written=None):
    if current is None:
        return "free"
    if written is not None and written.get(_name(group, key)) == current:
        return "free"
    known = known_values()
    if current in known["stock"].get(key, ()) or current in known["hd"].get(key, ()):
        return "free"
    return "user"


def mode():
    import FreeCAD as App
    value = App.ParamGet(PARAM).GetString(MODE_KEY, DEFAULT_MODE) or DEFAULT_MODE
    return value if value in MODES else DEFAULT_MODE


def dark():
    try:
        from hybriddesign.gui import grid, theme
        background = grid.background_colour()
        return theme.contrast("#FFFFFF", background) > theme.contrast("#000000", background)
    except Exception:
        return False


def apply(variant=None, how=None):
    import FreeCAD as App
    how = how or mode()
    if how == "off":
        return {"written": rollback(), "kept": {}}
    variant = variant or ("dark" if dark() else "light")
    grp, snapshot, written = _state()
    out, kept = {}, {}
    for (group, key), value in wanted(variant, how).items():
        current = read(group, key)
        if current == value:
            written[_name(group, key)] = value
            continue
        if owner_of(group, key, current, written) == "user":
            kept[_name(group, key)] = current
            continue
        name = _name(group, key)
        if name not in snapshot:
            snapshot[name] = current
        _group(group).SetUnsigned(key, value)
        written[name] = value
        out[name] = (current, value)
    _put(grp, SNAPSHOT_KEY, json.dumps(snapshot, sort_keys=True))
    _put(grp, WRITTEN_KEY, json.dumps(written, sort_keys=True))
    _put(grp, APPLIED_KEY, "%s/%s" % (VERSION if how == NAME else how, variant))
    if out:
        App.Console.PrintLog("[HD] palette %s/%s: %d colour(s) written%s\n"
                             % (how, variant, len(out), ", %d of the user's kept" % len(kept) if kept else ""))
    return {"written": out, "kept": kept}


def _put(grp, key, text):
    if grp.GetString(key, "") != text:
        grp.SetString(key, text)


def rollback():
    import FreeCAD as App
    grp, snapshot, written = _state()
    out = {}
    if not snapshot and not written and not grp.GetString(APPLIED_KEY, ""):
        return out
    for name, before in sorted(snapshot.items()):
        group, key = name.rsplit("/", 1)
        current = read(group, key)
        if name in written and current != written[name]:
            continue
        if before is None:
            _group(group).RemUnsigned(key)
        else:
            _group(group).SetUnsigned(key, int(before))
        out[name] = (current, before)
    for key in (SNAPSHOT_KEY, WRITTEN_KEY, APPLIED_KEY):
        if key in grp.GetStrings():
            grp.RemString(key)
    if out:
        App.Console.PrintLog("[HD] palette rolled back: %d colour(s) restored\n" % len(out))
    return out


_observers = []
_pending = [False]


def _deferred():
    _pending[0] = False
    try:
        apply()
    except Exception as exc:
        import FreeCAD as App
        App.Console.PrintLog("[HD] palette not applied (%s)\n" % exc)


class _Observer(object):
    def __init__(self, names):
        self.names = names

    def onChange(self, grp, name):
        if name not in self.names or _pending[0]:
            return
        _pending[0] = True
        try:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, _deferred)
        except Exception:
            _deferred()


def start():
    import FreeCAD as App
    if not _observers:
        for path, names in ((MAIN_WINDOW, ("StyleSheet", "Theme")), (PARAM, (MODE_KEY,))):
            grp = App.ParamGet(path)
            observer = _Observer(names)
            grp.Attach(observer)
            _observers.append((grp, observer))
    try:
        return apply()
    except Exception as exc:
        App.Console.PrintLog("[HD] palette not applied (%s)\n" % exc)
        return {"written": {}, "kept": {}}


def stop():
    while _observers:
        grp, observer = _observers.pop()
        try:
            grp.Detach(observer)
        except Exception:
            pass
    return True
