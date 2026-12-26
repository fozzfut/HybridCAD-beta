# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The mouse of the review dock's mini scene = the mouse of the main 3D view."""
import FreeCAD as App

VIEW = "User parameter:BaseApp/Preferences/View"
HD = "User parameter:BaseApp/Preferences/Mod/HybridDesign"


STYLES = {
    "Gui::RevitNavigationStyle": {"pan": [("M", ())], "orbit": [("M", ("shift",))]},
    "Gui::BlenderNavigationStyle": {"orbit": [("M", ())], "pan": [("M", ("shift",))]},
    "Gui::CADNavigationStyle": {"pan": [("M", ())], "orbit": [("LM", ()), ("M", ("ctrl",))]},
    "Gui::InventorNavigationStyle": {"orbit": [("L", ()), ("L", ("alt",))], "pan": [("M", ())]},
    "Gui::GestureNavigationStyle": {"orbit": [("L", ()), ("L", ("alt",))], "pan": [("R", ())]},
    "Gui::OpenSCADNavigationStyle": {"orbit": [("L", ()), ("L", ("alt",))], "pan": [("R", ())]},
    "Gui::OpenCascadeNavigationStyle": {"pan": [("M", ("ctrl",))], "orbit": [("R", ("ctrl",))],
                                        "zoom": [("L", ("ctrl",))]},
    "Gui::TinkerCADNavigationStyle": {"orbit": [("R", ())], "pan": [("M", ())]},
    "Gui::MayaGestureNavigationStyle": {"orbit": [("L", ("alt",))], "pan": [("M", ("alt",))],
                                        "zoom": [("R", ("alt",))]},
    "Gui::TouchpadNavigationStyle": {"orbit": [("R", ())], "pan": [("M", ())]},
}
DEFAULT = {"orbit": [("R", ())], "pan": [("M", ())]}
HD_ORBIT = {"Shift+MMB": ("M", ("shift",)), "MMB": ("M", ()), "Alt+LMB": ("L", ("alt",))}
WORDS = {"L": "left", "M": "middle", "R": "right"}


def style():
    return App.ParamGet(VIEW).GetString("NavigationStyle", "Gui::CADNavigationStyle")


def bindings():
    out = dict((k, list(v)) for k, v in STYLES.get(style(), DEFAULT).items())
    g = App.ParamGet(HD)
    if g.GetBool("HDOrbit", True):
        name = g.GetString("OrbitGesture", "Shift+MMB")
        hd = HD_ORBIT.get(name, HD_ORBIT["Shift+MMB"])
        out["orbit"] = [hd]

        out["pan"] = [b for b in out.get("pan", []) if b != hd] or [("M", ("shift",))]
    return out


def level_orbit():
    return App.ParamGet(HD).GetBool("HDOrbit", True) or App.ParamGet(VIEW).GetInt("OrbitStyle", 1) in (0, 2)


def orbit_at_cursor():
    return App.ParamGet(HD).GetBool("HDOrbit", True) or App.ParamGet(VIEW).GetInt("RotationMode", 0) == 1


def wheel():
    g = App.ParamGet(VIEW)
    step = g.GetFloat("ZoomStep", 0.2) or 0.2
    factor = max(0.05, min(0.95, 1.0 - step))
    if not g.GetBool("InvertZoom", True):
        factor = 1.0 / factor
    return g.GetBool("ZoomAtCursor", True), factor


def action_for(buttons, mods, view_mode):
    pressed = "".join(sorted(buttons))
    best = None
    for action, keys in bindings().items():
        for b, m in keys:
            if "".join(sorted(b)) != pressed or set(m) != set(mods):
                continue
            if b == "L" and not m and not view_mode:
                continue
            if best is None or len(m) > len(best[1]):
                best = (action, m)
    return best[0] if best else None


def describe():
    parts = []
    for action in ("orbit", "pan", "zoom"):
        keys = [k for k in bindings().get(action, []) if not (k[0] == "L" and not k[1])]
        if keys:
            parts.append("%s: %s" % (action, " or ".join("+".join([m.capitalize() for m in mods] +
                                                                  [" ".join(WORDS[c] for c in b)]) for b, mods in keys)))
    at, _f = wheel()
    parts.append("zoom: wheel%s" % (" at the cursor" if at else ""))
    return "; ".join(parts) + " - as in the main view (%s)" % style().replace("Gui::", "").replace("NavigationStyle", "")
