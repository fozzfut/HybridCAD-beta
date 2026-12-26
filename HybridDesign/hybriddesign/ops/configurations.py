# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Configurations: named sets of the design's parameter values, switched in one step."""
import json

from hybriddesign import HDError

PROP = "HD_Configurations"


def holder(doc):
    sheets = [o for o in doc.Objects if o.TypeId == "Spreadsheet::Sheet"]
    for s in sheets:
        if s.Label == "Params":
            return s
    if len(sheets) == 1:
        return sheets[0]
    from hybriddesign.ops import params
    vs = params.find(doc)
    if vs is not None:
        return vs
    raise HDError("%s has no parameters (a spreadsheet 'Params' or Change Parameters)" % doc.Label,
                  "Add the design's sizes as named cells of a spreadsheet 'Params' first")


def _store(h):
    try:
        return json.loads(getattr(h, PROP, "") or "{}")
    except ValueError:
        return {}


def _save(h, data):
    if PROP not in h.PropertiesList:
        h.addProperty("App::PropertyString", PROP, "HybridDesign", "Configurations: named sets of parameter values")
        h.setEditorMode(PROP, 2)
    setattr(h, PROP, json.dumps(data, sort_keys=True, ensure_ascii=False))


def _aliases(sheet):
    out = {}
    for cell in sheet.getUsedCells():
        alias = sheet.getAlias(cell)
        if alias:
            out[alias] = cell
    return out


def values(doc):
    h = holder(doc)
    if h.TypeId == "Spreadsheet::Sheet":
        return {alias: h.getContents(cell) for alias, cell in _aliases(h).items()}
    from hybriddesign.ops import params
    return {name: value for name, value, _unit in params.listing(doc)}


def names(doc):
    return sorted(_store(holder(doc)).get("rows", {}))


def active(doc):
    return _store(holder(doc)).get("active", "")


def capture(doc, name):
    name = str(name).strip()
    if not name:
        raise HDError("A configuration needs a name")
    h = holder(doc)
    data = _store(h)
    data.setdefault("rows", {})[name] = values(doc)
    data["active"] = name
    _save(h, data)
    return name


def remove(doc, name):
    h = holder(doc)
    data = _store(h)
    if name not in data.get("rows", {}):
        raise HDError("No configuration %r in %s" % (name, doc.Label))
    del data["rows"][name]
    if data.get("active") == name:
        data["active"] = ""
    _save(h, data)


def apply(doc, name):
    h = holder(doc)
    data = _store(h)
    row = data.get("rows", {}).get(name)
    if row is None:
        raise HDError("No configuration %r in %s (%s)" % (name, doc.Label, ", ".join(names(doc)) or "none yet"))
    changed = []
    if h.TypeId == "Spreadsheet::Sheet":
        cells = _aliases(h)
        for alias, text in row.items():
            cell = cells.get(alias)
            if cell is None:
                continue
            if h.getContents(cell) != text:
                h.set(cell, text)
                changed.append(alias)
    else:
        from hybriddesign.ops import params
        current = {n: v for n, v, _u in params.listing(doc)}
        for pname, value in row.items():
            if pname in current and abs(current[pname] - float(value)) > 1e-12:
                setattr(h, pname, float(value))
                changed.append(pname)
    data["active"] = name
    _save(h, data)
    doc.recompute()
    return changed
