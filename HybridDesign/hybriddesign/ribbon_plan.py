# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Which ribbon commands get a button: the ribbon's layout decisions as plain data."""
import json

SAVED_LISTS = ("order", "hidden", "pinned", "kept")


def _names(value):
    if not isinstance(value, (list, tuple)):
        return []
    return [name for name in value if isinstance(name, str)]


def merge_panel(default, saved=None, keyed=()):
    keyed = set(keyed)
    saved = saved if isinstance(saved, dict) else {}
    default = list(default)
    known = set(default)
    order = []
    for name in _names(saved.get("order")):
        if name in known and name not in order:
            order.append(name)
    order += [n for n in default if n not in order]
    wanted = set(_names(saved.get("hidden")))
    hidden = [n for n in order if n in wanted and n not in keyed]
    return order, hidden


def merge_pinned(order, saved=None, hidden=()):
    saved = saved if isinstance(saved, dict) else {}
    wanted = set(_names(saved.get("pinned")))
    hidden = set(hidden)
    return [n for n in order if n in wanted and n not in hidden]


def merge_kept(order, saved=None):
    wanted = set(_names(saved.get("kept"))) if isinstance(saved, dict) else set()
    return [n for n in order if n in wanted]


def panel_width(names, widths, fixed, caption, spacing):
    content = sum(widths.get(n, 0) for n in names) + spacing * max(0, len(names) - 1)
    return fixed + max(caption, content)


def plan(panels, widths, available, keyed=(), spacing=3, base=0, kept=None):
    keyed = set(keyed)
    if kept:
        more = set()
        for key, order, hidden, _fixed, _caption in panels:
            mine = [n for n in order if n in kept.get(key, ()) and n not in hidden]
            if mine or not any(n in keyed for n in order):
                more.update(mine or [n for n in order if n not in hidden][:1])
        rows = [(key, order, [n for n in order if n in hidden or not (n in keyed or n in more)], fixed, caption)
                for key, order, hidden, fixed, caption in panels]
        if plan(rows, widths, available, keyed | more, spacing, base)[1] <= available:
            keyed |= more
    shown, queue, geometry = {}, {}, {}
    used = base
    for key, order, hidden, fixed, caption in panels:
        hidden = set(hidden)
        candidates = [n for n in order if n not in hidden]
        forced = [n for n in candidates if n in keyed] or candidates[:1]
        shown[key] = set(forced)
        queue[key] = [n for n in candidates if n not in shown[key]]
        geometry[key] = (list(order), fixed, caption)
        used += panel_width([n for n in order if n in shown[key]], widths, fixed, caption, spacing)
    open_panels = [key for key, _o, _h, _f, _c in panels if queue[key]]
    while open_panels:
        still_open = []
        for key in open_panels:
            order, fixed, caption = geometry[key]
            name = queue[key][0]
            before = panel_width([n for n in order if n in shown[key]], widths, fixed, caption, spacing)
            after = panel_width([n for n in order if n in shown[key] or n == name],
                                widths, fixed, caption, spacing)
            if used - before + after > available:
                continue
            shown[key].add(name)
            used += after - before
            queue[key].pop(0)
            if queue[key]:
                still_open.append(key)
        open_panels = still_open
    return {key: [n for n in geometry[key][0] if n in shown[key]] for key in geometry}, used


def to_menu(order, hidden, name, keyed=()):
    if name not in order:
        raise ValueError("%s is not in this panel" % name)
    if name in set(keyed):
        raise ValueError("%s carries a Fusion key, so it keeps its button" % name)
    wanted = set(hidden) | {name}
    return list(order), [n for n in order if n in wanted]


def to_row(order, hidden, name, position):
    if name not in order:
        raise ValueError("%s is not in this panel" % name)
    rest = [n for n in order if n != name]
    position = max(0, min(int(position), len(rest)))
    rest.insert(position, name)
    return rest, [n for n in hidden if n != name]


def position_for_drop(order, shown, slot, name=None):
    if name in shown:
        here = shown.index(name)
        if slot in (here, here + 1):
            return order.index(name)
    reduced = [n for n in order if n != name]
    others = [n for n in shown if n != name]
    if not others:
        return 0
    if slot < len(shown):
        return reduced.index(shown[slot])
    return reduced.index(others[-1]) + 1


def pull_into_view(order, hidden, name, shown_of, keyed=()):
    keyed = set(keyed)
    for _ in range(len(order) + 1):
        shown = shown_of(order, hidden)
        if name in shown:
            break
        ahead = [n for n in shown if n not in keyed and order.index(n) < order.index(name)]
        if not ahead:
            break
        order, hidden = to_row(order, hidden, name, order.index(ahead[-1]))
    return order, hidden


def dumps(state):
    out = {}
    for key, panel in state.items():
        out[key] = {"order": list(panel[0]), "hidden": list(panel[1]),
                    "pinned": list(panel[2]) if len(panel) > 2 else []}
        if len(panel) > 3 and panel[3]:
            out[key]["kept"] = list(panel[3])
    return json.dumps(out, sort_keys=True)


def loads(text):
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: {name: _names(value.get(name)) for name in SAVED_LISTS if name in value}
            for key, value in data.items() if isinstance(value, dict)}
