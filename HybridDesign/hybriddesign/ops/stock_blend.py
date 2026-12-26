# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""FreeCAD's own Fillet and Chamfer in HybridDesign's panel (gui/panels/fillet_edit_panel.py): what they round, and other edges or another size for them."""
from hybriddesign.ops import context, fillet


SIZES = {"PartDesign::Fillet": "Radius", "PartDesign::Chamfer": "Size"}


def read(feature):
    if getattr(feature, "TypeId", "") not in SIZES or context.body_of(feature) is None or feature.BaseFeature is None:
        return None
    if str(getattr(feature, "ChamferType", "Equal distance")) != "Equal distance":
        return None
    if feature.UseAllEdges:
        return ["Edge%d" % i for i in range(1, feature.BaseFeature.Shape.countElement("Edge") + 1)]
    return fillet.edge_names(feature) if feature.Base and feature.Base[0] is feature.BaseFeature else None


def change(feature, names, size):
    was = feature.Base, feature.UseAllEdges, getattr(feature, SIZES[feature.TypeId])
    if list(names) != read(feature):
        feature.UseAllEdges = False
        feature.Base = (feature.BaseFeature, list(names))
    setattr(feature, SIZES[feature.TypeId], float(size))
    return was


def restore(feature, was):
    feature.Base, feature.UseAllEdges = was[:2]
    setattr(feature, SIZES[feature.TypeId], was[2])
