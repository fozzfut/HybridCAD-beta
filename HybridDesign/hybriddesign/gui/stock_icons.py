# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Lend our icons to FreeCAD's own commands while HybridDesign is up, and give them back."""
import os

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtGui

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
SWITCH = "StockIcons"
ICON_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "Resources", "icons")

_backup = {}
_keepers = {}


def enabled():
    return App.ParamGet(PREF).GetBool(SWITCH, True)


def pairs():
    try:
        from hybriddesign.gui import commands, theme
        table = commands.aliases()
    except Exception as exc:
        App.Console.PrintLog("[HD] stock icons: no alias table (%s)\n" % exc)
        return []
    out = []
    for ours, stock in sorted(table.items()):
        icon = os.path.join(ICON_DIR, ours + ".svg")
        if os.path.isfile(icon):
            out.append((stock, theme.icon_path(icon)))
    return out


def icon_for(name, dark=None):
    if not enabled() or not name or name.startswith("HD_"):
        return None
    try:
        from hybriddesign.gui import commands, theme
        table = commands.aliases()
    except Exception:
        return None
    found = None
    for ours, stock in sorted(table.items()):
        if stock == name and os.path.isfile(os.path.join(ICON_DIR, ours + ".svg")):
            found = os.path.join(ICON_DIR, ours + ".svg")
    if found is None:
        return None
    return theme.qicon(theme.icon_path(found), theme.is_dark() if dark is None else dark)


def _action(name):
    try:
        command = Gui.Command.get(name)
        actions = command.getAction() if command is not None else []
        return actions[0] if actions else None
    except Exception:
        return None


def _keep(stock, action, icon):
    _unkeep(stock)
    key = icon.cacheKey()

    def slot(*_args):
        try:
            if action.icon().cacheKey() != key:
                action.setIcon(icon)
        except RuntimeError:
            pass

    action.changed.connect(slot)
    _keepers[stock] = (action, slot)


def _unkeep(stock):
    action, slot = _keepers.pop(stock, (None, None))
    if action is not None:
        try:
            action.changed.disconnect(slot)
        except (RuntimeError, TypeError):
            pass


def apply():
    if not enabled():
        return []
    from hybriddesign.gui import theme
    dark = theme.is_dark()
    changed = []
    for stock, icon in pairs():
        action = _action(stock)
        if action is None:
            continue
        try:
            if stock not in _backup:
                _backup[stock] = action.icon()

            art = theme.qicon(icon, dark)
            _unkeep(stock)
            action.setIcon(art)
            _keep(stock, action, art)
            changed.append(stock)
        except Exception as exc:
            App.Console.PrintLog("[HD] stock icons: %s not changed (%s)\n" % (stock, exc))
    if changed:
        App.Console.PrintLog("[HD] our icons lent to %d stock commands\n" % len(changed))
    return changed


def restore():
    restored = []
    for stock in list(_keepers):
        _unkeep(stock)
    for stock, icon in list(_backup.items()):
        action = _action(stock)
        if action is not None:
            try:
                action.setIcon(icon)
                restored.append(stock)
            except Exception as exc:
                App.Console.PrintLog("[HD] stock icons: %s not restored (%s)\n" % (stock, exc))
        _backup.pop(stock, None)
    return restored


def borrowed():
    return sorted(_backup)
