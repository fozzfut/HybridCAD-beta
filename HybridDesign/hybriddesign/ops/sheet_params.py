# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The numbers of a design that stand in a spreadsheet: a row for each with its name, the number or a formula, a note."""
import re

from hybriddesign import HDError
from hybriddesign.ops import params

TYPE = "Spreadsheet::Sheet"
HOLDER = "Params"
UNITS = {"Length": "mm", "Angle": "deg", "": ""}
_ADDRESS = re.compile(r"([A-Z]+)(\d+)$")


class Number(object):
    __slots__ = ("sheet", "cell", "name", "named", "unit", "text", "value", "comment", "note")

    def __init__(self, sheet, cell, name, named, unit, text, value, comment, note):
        self.sheet, self.cell, self.name, self.named, self.unit = sheet, cell, name, named, unit
        self.text, self.value, self.comment, self.note = text, value, comment, note

    @property
    def key(self):
        return self.sheet, self.cell


def sheets(doc):
    return [o for o in doc.Objects if o.TypeId == TYPE]


def _column(letters):
    out = 0
    for letter in letters:
        out = out * 26 + ord(letter) - 64
    return out


def _letters(column):
    out = ""
    while column:
        column, rest = divmod(column - 1, 26)
        out = chr(65 + rest) + out
    return out


def _rows(sheet):
    rows = {}
    for cell in sheet.getUsedCells():
        letters, row = _ADDRESS.match(cell).groups()
        try:
            held = sheet.get(cell)
        except Exception:
            continue
        rows.setdefault(int(row), []).append((_column(letters), cell, held))
    return [(row, sorted(rows[row], key=lambda c: c[0])) for row in sorted(rows)]


def _unit(held):
    return UNITS.get(held.Unit.Type) if hasattr(held, "Unit") else ""


def _say(held):
    unit = _unit(held)
    return str(held.UserString) if unit is None else ("%.10g %s" % (float(getattr(held, "Value", held)), unit)).strip()


def listing(doc):
    out = []
    for sheet in sheets(doc):
        heads = {}
        for row, cells in _rows(sheet):
            told, seen = "", 0
            for i, (column, cell, held) in enumerate(cells):
                if isinstance(held, str):
                    heads.setdefault(column, held.strip())
                    told = held.strip() if held.strip() else told
                    continue
                if isinstance(held, bool) or not (hasattr(held, "Value") or isinstance(held, (int, float))):
                    continue
                alias, right = sheet.getAlias(cell) or "", cells[i + 1] if i + 1 < len(cells) else None
                noted = right is not None and isinstance(right[2], str) and right[0] == column + 1
                name = alias or " - ".join(t for t in (told.split("\n")[0], heads.get(column, "") if seen else "") if t)
                seen += 1
                text = sheet.getContents(cell)
                out.append(Number(sheet.Name, cell, name or cell, bool(alias), _unit(held), text.lstrip("="), _say(held),
                                  right[2] if noted else "",
                                  right[1] if noted else "" if right is not None and right[0] == column + 1
                                  else "%s%d" % (_letters(column + 1), row)))
    return out


def names(doc):
    out = {}
    for sheet in sheets(doc):
        for cell in sheet.getUsedCells():
            alias = sheet.getAlias(cell)
            if alias:
                out.setdefault(alias, "%s.%s" % (called(sheet), alias))
    return out


def called(sheet):
    same = [o for o in sheet.Document.Objects if o.Label == sheet.Label or o.Name == sheet.Label]
    return "<<%s>>" % sheet.Label if len(same) == 1 or same == [sheet] else sheet.Name


def _find(doc, key):
    sheet = doc.getObject(key[0])
    if sheet is None or sheet.TypeId != TYPE:
        raise HDError("The sheet with this number is gone")
    return sheet, key[1]


def write(doc, key, text):
    sheet, cell = _find(doc, key)
    was, text = sheet.get(cell), text.strip().lstrip("=").strip()
    if not text:
        raise HDError("%s needs a value" % (sheet.getAlias(cell) or cell))
    unit = _unit(was)
    why = None
    for spelled in params._spellings(text, unit or ""):
        try:
            got = sheet.evalExpression(spelled)
        except Exception as exc:
            why = why or str(exc).split("\n")[0]
            continue
        if isinstance(got, str) or getattr(getattr(got, "Unit", None), "Type", "") != getattr(getattr(was, "Unit", None),
                                                                                              "Type", ""):
            why = why or "it is no %s" % (params.DIMENSIONS.get(unit) or "number like the one it was").lower()
            continue
        break
    else:
        raise HDError("%s is not understood: %s" % (text, why), "Write a number, or a formula like width * 2 + 5")
    sheet.set(cell, "=" + spelled)
    doc.recompute()
    if not sheet.isValid():
        raise HDError("%s cannot be %s: the formula goes in a circle" % (sheet.getAlias(cell) or cell, text))


def rename(doc, key, new):
    sheet, cell = _find(doc, key)
    if new == (sheet.getAlias(cell) or ""):
        return
    other = sheet.getCellFromAlias(new) if new else None
    if other:
        raise HDError("There is a %s already, in %s" % (new, other))
    try:
        sheet.setAlias(cell, new)
    except Exception as exc:
        raise HDError("%s cannot be a name in formulas: %s" % (new, str(exc).split("\n")[0]),
                      "Letters, digits and _, no unit and no address of a cell")
    doc.recompute()
    if not sheet.isValid():
        raise HDError("%s is used in %s under the name it had" % (cell, sheet.Label))


def set_comment(doc, key, text):
    note = next((n.note for n in listing(doc) if n.key == key), "")
    if not note:
        raise HDError("There is no room for a note beside %s" % key[1])
    sheet = _find(doc, key)[0]
    sheet.set(note, "'" + text if text else "")
    doc.recompute()


def holder(doc):
    found = sheets(doc)
    return next((s for s in found if s.Label == HOLDER), found[0] if len(found) == 1 else None)


def add(doc, name, value, unit):
    sheet = holder(doc)
    row = max([row for row, _cells in _rows(sheet)] or [0]) + 1
    sheet.set("A%d" % row, "'" + name)
    sheet.set("B%d" % row, ("=%.10g %s" % (value, unit)).strip())
    sheet.setAlias("B%d" % row, name)
    doc.recompute()
    return sheet.Name, "B%d" % row


def remove(doc, key):
    raise HDError("%s is a cell of %s" % (key[1], _find(doc, key)[0].Label), "Delete it in the sheet: double-click it in the tree")
