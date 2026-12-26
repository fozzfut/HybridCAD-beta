# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The keys: give HD_* commands their keys and silence conflicting shortcuts while the workbench is active."""
import FreeCAD as App

PARAM_GROUP = "User parameter:BaseApp/Preferences/Mod/HybridDesign/ShortcutBackup"


_applied = {}


WORKBENCH_KEYS = {"HD_Delete": "Del", "HD_Home": "Home", "HD_CommandSearch": "S", "HD_Copy": "Ctrl+C", "HD_Paste": "Ctrl+V"}


def keys_to_apply(accels):
    keys = {name: key for name, key in accels.items() if key}
    for name, key in WORKBENCH_KEYS.items():
        if name in accels and not keys.get(name):
            keys[name] = key
    return keys


def plan(hd_accels, taken, chords=None):
    out = []
    for cmd, key in hd_accels.items():
        if not key:
            continue
        for other in taken.get(key, []):
            if other == cmd or other.startswith("HD_"):
                continue
            out.append((other, key, ""))
        for other, shortcut in (chords or {}).get(key, []):
            if other == cmd or other.startswith("HD_"):
                continue
            out.append((other, shortcut, ""))

    seen, uniq = set(), []
    for item in out:
        if item[0] not in seen:
            seen.add(item[0])
            uniq.append(item)
    return uniq


def _hd_accels():
    from hybriddesign.gui import commands
    return keys_to_apply(commands.accelerators())


def apply():
    import FreeCADGui as Gui
    accels = _hd_accels()
    taken, chords = {}, {}
    for key in set(accels.values()):
        try:
            taken[key] = list(Gui.Command.listByShortcut(key, False))
        except Exception:
            taken[key] = []
        if _single(key):
            chords[key] = _chords_of(Gui, key)
    changes = plan(accels, taken, chords)
    grp = App.ParamGet(PARAM_GROUP)
    for other, old, new in changes:
        try:
            grp.SetString(other, old)
            Gui.Command.get(other).setShortcut(new)
        except Exception as exc:
            App.Console.PrintLog("[HD] keymap: could not change %s: %s\n" % (other, exc))
    for cmd, key in accels.items():
        try:
            c = Gui.Command.get(cmd)
            if c is None:
                continue
            if c.getShortcut() != key:
                c.setShortcut(key)
            _applied[cmd] = key
        except Exception as exc:
            App.Console.PrintLog("[HD] keymap: could not set %s=%s: %s\n" % (cmd, key, exc))
    park_sequences(set(k for k in accels.values() if _single(k)))
    return changes


def _single(key):
    return bool(key) and "+" not in key and "," not in key


def _first(shortcut):
    return shortcut.replace(" ", "").split(",")[0].upper()


def _chords_of(Gui, key):
    import re
    out = []
    try:
        names = Gui.Command.listByShortcut("^%s," % re.escape(key), True)
    except Exception:
        return out
    for name in names:
        try:
            shortcut = Gui.Command.get(name).getShortcut()
        except Exception:
            continue
        if shortcut and "," in shortcut and _first(shortcut) == key.upper():
            out.append((name, shortcut))
    return out


_parked_actions = {}


def park_sequences(keys):
    try:
        import FreeCADGui as Gui
        from PySide import QtGui, QtWidgets
        kind = getattr(QtGui, "QAction", None) or QtWidgets.QAction
        actions = Gui.getMainWindow().findChildren(kind)
    except Exception:
        return 0
    wanted = set(k.upper() for k in keys)
    parked = 0
    for action in actions:
        try:
            if action.objectName().startswith("HD_"):
                continue
            sequences = list(action.shortcuts())
            keep = [q for q in sequences if not (q.count() > 1 and _first(q.toString()) in wanted)]
            if len(keep) == len(sequences):
                continue
            _parked_actions.setdefault(id(action), (action, sequences))
            action.setShortcuts(keep)
            parked += 1
        except RuntimeError:
            continue
    if parked:
        App.Console.PrintLog("[HD] keymap: %d key sequence(s) starting with an HD key parked\n" % parked)
    return parked


def restore_sequences():
    for key, (action, sequences) in list(_parked_actions.items()):
        try:
            action.setShortcuts(sequences)
        except RuntimeError:
            pass
        _parked_actions.pop(key, None)


def applied():
    return dict(_applied)


def release():
    import FreeCADGui as Gui
    released = []
    for cmd in list(_applied):
        try:
            c = Gui.Command.get(cmd)
            if c is not None and c.getShortcut():
                c.setShortcut("")
                released.append(cmd)
        except Exception as exc:
            App.Console.PrintLog("[HD] keymap: could not release %s: %s\n" % (cmd, exc))
        _applied.pop(cmd, None)
    return released


def restore():
    import FreeCADGui as Gui
    grp = App.ParamGet(PARAM_GROUP)
    restored = []
    for name in list(grp.GetStrings()):
        old = grp.GetString(name)
        try:
            c = Gui.Command.get(name)
            if c is None:
                continue

            c.resetShortcut()
            if c.getShortcut() != old:
                c.setShortcut(old)
            restored.append(name)
        except Exception as exc:
            App.Console.PrintLog("[HD] keymap: could not restore %s: %s\n" % (name, exc))
            continue
        grp.RemString(name)
    release()
    restore_sequences()
    return restored
