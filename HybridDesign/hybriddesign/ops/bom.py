# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The bill of materials of a design: every part once, with how many times it is used."""
import os

from hybriddesign.ops import context

CONTAINERS = ("App::Part", "Assembly::AssemblyObject", "App::DocumentObjectGroup")


def _target(obj):
    if obj.TypeId == "App::Link":
        linked = getattr(obj, "LinkedObject", None)
        while linked is not None and linked.TypeId == "App::Link":
            linked = getattr(linked, "LinkedObject", None)
        return linked if linked is not obj else None
    return obj


def _is_assembly(obj):
    if obj.TypeId not in CONTAINERS:
        return False
    kids = list(getattr(obj, "Group", []) or [])
    return any(k.TypeId in ("App::Part", "App::Link", "Assembly::AssemblyObject") for k in kids) or \
        obj.TypeId != "App::Part"


def _is_solid(obj):
    return obj.TypeId == "PartDesign::Body" or (
        obj.isDerivedFrom("Part::Feature") and not obj.isDerivedFrom("PartDesign::Feature"))


def _material(obj):
    for prop in ("ShapeMaterial", "Material"):
        m = getattr(obj, prop, None)
        name = getattr(m, "Name", None) if m is not None else None
        if name and name != "Default":
            return name
    return ""


def _volume(obj):
    try:
        import Part
        s = Part.getShape(obj, noElementMap=True)
        return float(s.Volume) if not s.isNull() else 0.0
    except Exception:
        return 0.0


def rows(doc):
    counts = {}
    seen_top = set()

    def add(obj, n, label=None):
        key = (obj.Document.Name, obj.Name)
        row = counts.get(key)
        if row is None:
            counts[key] = row = {"obj": obj, "quantity": 0, "label": label or obj.Label}
        row["quantity"] += n

    def walk(obj, n, depth=0):
        if depth > 30:
            return
        target = _target(obj)
        if target is None:
            return
        mult = n
        if obj.TypeId == "App::Link":
            mult = n * max(1, int(getattr(obj, "ElementCount", 0) or 1))
        if _is_assembly(target):
            kids = [kid for kid in getattr(target, "Group", []) or [] if not context.is_source(kid)]
            own = [kid for kid in kids if _is_solid(kid)] if target.TypeId == "App::Part" else []
            for kid in kids:
                if len(own) == 1 and kid is own[0]:
                    add(kid, mult, target.Label)
                else:
                    walk(kid, mult, depth + 1)
            return
        if target.TypeId == "App::Part" or _is_solid(target):
            add(target, mult)

    for obj in context.top_objects(doc):
        if (obj.Document.Name, obj.Name) in seen_top:
            continue
        seen_top.add((obj.Document.Name, obj.Name))

        if obj.TypeId in ("App::Origin", "Spreadsheet::Sheet", "App::VarSet") or not getattr(obj, "Visibility", True):
            continue
        walk(obj, 1)
    out = []
    for row in counts.values():
        o = row["obj"]
        out.append({"part": row["label"], "file": os.path.basename(o.Document.FileName or o.Document.Label),
                    "quantity": row["quantity"], "material": _material(o), "volume": round(_volume(o), 3)})
    out.sort(key=lambda r: (r["part"].lower(), r["file"]))
    return out


def csv_text(table):
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Part", "File", "Quantity", "Material", "Volume mm3"])
    for r in table:
        w.writerow([r["part"], r["file"], r["quantity"], r["material"], r["volume"]])
    return buf.getvalue()
