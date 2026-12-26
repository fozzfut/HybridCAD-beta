# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a finished sheet is made of, as plain data: from it the sheet is drawn again in a moment, as it was or as the engineer has changed it by hand (edit.py), without looking for the places anew."""
from . import layout, marks, place


def _plain(x):
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set, frozenset)):
        return [_plain(v) for v in (sorted(x) if isinstance(x, (set, frozenset)) else x)]
    return round(float(x), 6) + 0.0 if isinstance(x, float) else x


def packed(chosen, kind, notes, warnings):
    said = chosen["said"]
    number = {id(item): n for n, item in enumerate(said["items"])}
    blocks = []
    for b, at in zip(chosen["blocks"], chosen["at"]):
        detail = getattr(b, "detail", None)
        blocks.append({"view": b.view, "k": b.k, "at": at, "size": [b.wide, b.high] if hasattr(b, "wide") else None,
                       "detail": said["details"].index(detail) if detail else None,
                       "lines": b.lines, "thin": b.thin, "hatch": b.hatch, "axes": b.axes, "rings": b.rings,
                       "marks": [[number[id(item.get("item", item))], *mark["make"]] for item, mark in b.marks]})
    return _plain({"kind": kind, "format": chosen["format"], "scale": chosen["scale"], "notes": notes, "warnings": warnings, "said": said,
                   "blocks": blocks, "iso": chosen["iso"]})


def unpacked(data):
    items, blocks = data["said"]["items"], []
    for row in data["blocks"]:
        b = (layout.View if data["kind"] == "milled" else place.Block)(row["view"], 1.0, row["lines"])
        b.k, b.thin, b.hatch, b.axes, b.rings = row["k"], row["thin"], row["hatch"], row["axes"], row["rings"]
        if row["size"]:
            b.wide, b.high = row["size"]
        if row["detail"] is not None:
            b.detail = data["said"]["details"][row["detail"]]
        b.marks = [(items[n], marks.made(*make)) for n, *make in row["marks"]]
        blocks.append(b)
    return {"format": data["format"], "scale": data["scale"], "notes": data["notes"], "said": data["said"], "blocks": blocks,
            "at": [list(row["at"]) for row in data["blocks"]],
            "iso": data["iso"] and dict(data["iso"])}
