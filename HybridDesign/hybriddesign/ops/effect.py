# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""An operation that computed and changed nothing: a Join whose whole shape lies inside the body, a cut through air."""
SAME = 1e-9
CUTTING = ("PartDesign::Pocket", "PartDesign::Groove", "PartDesign::Hole")


def without_effect(doc, before):
    out = []
    for obj in doc.Objects:
        if obj.Name in before or not obj.isDerivedFrom("PartDesign::FeatureAddSub") or getattr(obj, "Suppressed", False):
            continue
        base = getattr(obj, "BaseFeature", None)
        if base is not None and "Up-to-date" in obj.State and _same(base.Shape, obj.Shape):
            out.append(obj)
    return out


def _same(a, b):
    if a.isNull() or b.isNull() or len(a.Faces) != len(b.Faces) or len(a.Edges) != len(b.Edges):
        return False
    return abs(a.Volume - b.Volume) <= SAME * abs(a.Volume) and abs(a.Area - b.Area) <= SAME * a.Area


def sentence(obj):
    body = obj.getParentGeoFeatureGroup()
    where = body.Label if body is not None else "the body"
    if obj.TypeId in CUTTING or "Subtractive" in obj.TypeId:
        return "%s removes nothing: there is no material of %s where it goes" % (obj.Label, where)
    if getattr(obj, "Operation", "") == "Common":
        return "%s changes nothing: all of %s lies inside it" % (obj.Label, where)
    return "%s adds nothing: all of it lies inside %s. To remove material choose Cut" % (obj.Label, where)
