# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Construction geometry, made visible: which mode the sketcher is in, and what it looks like."""
from hybriddesign.gui.provider_object import provider_object
import FreeCAD as App
from hybriddesign import main_thread

PREF_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF_STYLE = "SketchConstructionStyle"
VIEW_GROUP = "User parameter:BaseApp/Preferences/View"

COMMAND = "HD_Sketch_Construction"
STOCK = "Sketcher_ToggleConstruction"
SKETCH_TYPE = "Sketcher::SketchObject"

HINT_ON = "Construction mode: the next curve is reference geometry, not a contour  (X)"


STYLE = {
    "light": {"ConstructionColor": 0x7B4FD4FF, "FullyConstraintConstructionElementColor": 0x5B2FB4FF,
              "ConstructionPattern": 0x0F0F, "ConstructionWidth": 1},
    "dark": {"ConstructionColor": 0xB69BF5FF, "FullyConstraintConstructionElementColor": 0xC3B0F7FF,
             "ConstructionPattern": 0x0F0F, "ConstructionWidth": 1},
}


PREVIOUS = {("ConstructionColor", 6784255), ("ConstructionColor", 2060646399),
            ("FullyConstraintConstructionElementColor", 6905087),
            ("FullyConstraintConstructionElementColor", 2160837887)}

_on = False
_hint = None


def on():
    return _on


def set_on(value):
    global _on
    _on = bool(value)
    sync()
    return _on


def geometry_selected():
    try:
        from hybriddesign.gui import selection
        for pick in selection.picks():
            if getattr(pick.owner, "TypeId", "") != SKETCH_TYPE:
                continue
            if pick.element.startswith(("Edge", "Vertex")) or selection.sketch_element(pick.path).startswith(
                    "ExternalEdge"):
                return True
    except Exception:
        return False
    return False


def after_toggle(was_converting):
    if was_converting:
        sync()
        return _on
    return set_on(not _on)


def in_sketch():
    try:
        import FreeCADGui as Gui
        vobj = Gui.ActiveDocument.getInEdit() if Gui.ActiveDocument is not None else None
        return getattr(provider_object(vobj), "TypeId", "") == SKETCH_TYPE
    except Exception:
        return False


def button_checked():
    for action in _actions():
        if action.isCheckable():
            return bool(action.isChecked())
    return False


def _actions():
    try:
        import FreeCADGui as Gui
        command = Gui.Command.get(COMMAND)
        return list(command.getAction() or []) if command is not None else []
    except Exception:
        return []


def sync():
    if not App.GuiUp:
        return False
    marked = 0
    for action in _actions():
        try:
            if not action.isCheckable():
                action.setCheckable(True)
            if action.isChecked() != _on:
                blocked = action.signalsBlocked()
                action.blockSignals(True)
                try:
                    action.setChecked(_on)
                finally:
                    action.blockSignals(blocked)

                action.setIcon(action.icon())
            marked += 1
        except Exception as exc:
            App.Console.PrintLog("[HD] construction check mark not set: %s\n" % exc)
    try:
        _show_hint(_on and in_sketch())
    except Exception as exc:
        App.Console.PrintLog("[HD] construction hint not shown: %s\n" % exc)
    return marked > 0


def _show_hint(show):
    global _hint
    try:
        import FreeCADGui as Gui
        from PySide import QtWidgets
        if Gui.getMainWindow() is None:
            return False
    except Exception:
        return False
    if _hint is None:
        if not show:
            return False

        _hint = QtWidgets.QLabel()
        _hint.setText(HINT_ON)
        _hint.setObjectName("HDConstructionHint")
        try:
            from hybriddesign.gui import theme
            colour = "#B69BF5" if theme.is_dark() else "#5B2FB4"
        except Exception:
            colour = "#5B2FB4"
        _hint.setStyleSheet("QLabel#HDConstructionHint { color: %s; font-weight: 600; "
                            "padding: 0px 8px; }" % colour)
        from hybriddesign.gui import status
        status.add_permanent(_hint)
    try:
        _hint.setText(HINT_ON if show else "")
    except RuntimeError:
        _hint = None
    return bool(show)


def drop_hint():
    global _hint
    if _hint is not None:
        try:
            _hint.setParent(None)
        except RuntimeError:
            pass
        _hint = None
    return True


def style_enabled():
    return App.ParamGet(PREF_GROUP).GetBool(PREF_STYLE, True)


def set_style_enabled(value):
    App.ParamGet(PREF_GROUP).SetBool(PREF_STYLE, bool(value))
    if bool(value):
        apply_style()
    return bool(value)


def style_for(dark=None):
    if dark is None:
        try:
            from hybriddesign.gui import region_hover
            dark = region_hover._dark_background()
        except Exception:
            dark = False
    return STYLE["dark" if dark else "light"]


def apply_style(dark=None):
    if not style_enabled():
        return {}
    wanted = style_for(dark)
    group = App.ParamGet(VIEW_GROUP)
    ours = set()
    for palette in STYLE.values():
        for key, value in palette.items():
            ours.add((key, value))
    changed = {}
    try:
        from hybriddesign.gui import palette
        palette_on = palette.mode() != "off"
    except Exception:
        palette_on = False
    for key, value in wanted.items():
        if palette_on and key.endswith("Color"):
            continue
        current = (group.GetUnsigned(key, 0) if key.endswith("Color")
                   else group.GetInt(key, 0))
        if current == value:
            continue

        if current and (key, current) not in ours and (key, current) not in PREVIOUS:
            continue
        if key.endswith("Color"):
            group.SetUnsigned(key, value)
        else:
            group.SetInt(key, value)
        changed[key] = (current, value)
    return changed


class _Observer(object):
    def slotInEdit(self, _vobj):
        sync()

    def slotResetEdit(self, _vobj):
        sync()


_observer = None


def start():
    global _observer
    if _observer is None and App.GuiUp:
        candidate = _Observer()
        try:
            import FreeCADGui as Gui
            main_thread.add_gui_observer(candidate)
        except Exception as exc:
            App.Console.PrintLog("[HD] construction mode observer not installed: %s\n" % exc)
        _observer = candidate
    apply_style()
    sync()
    return True


def stop():
    global _observer
    if _observer is not None:
        try:
            import FreeCADGui as Gui
            main_thread.remove_gui_observer(_observer)
        except Exception:
            pass
        _observer = None
    drop_hint()
    return True
