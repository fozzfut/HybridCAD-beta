# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The edges or faces a feature picked on the feature under it, when it gets another feature under it."""
import FreeCAD as App

from hybriddesign import log

STOCK = ("PartDesign::Fillet", "PartDesign::Chamfer", "PartDesign::Thickness", "PartDesign::Draft")


def prop_of(feature):
    if getattr(feature, "TypeId", "") in STOCK:
        return "Base"
    from hybriddesign.ops import fillet_feature, offset_face, shell
    if fillet_feature.is_hd_blend(feature):
        return "EdgeLinks"
    kind = getattr(feature, "HDKind", "")
    return {offset_face.KIND: "FaceLinks", shell.KIND: "Faces"}.get(kind)


def image(owner, name, base):
    from hybriddesign.ops import extrude_edit, face_follow
    if not name or name.startswith("?"):
        return []
    row = face_follow.described(owner, name)
    if row is None:
        return []
    found, _why = face_follow.find(base, row, pieces=True)
    if found is not None:
        return [x.strip() for x in found.split(",")]

    left = face_follow.lying_on(owner.Shape.getElement(name), base.Shape) if name.startswith("Face") else []

    return ["Face%d" % i for i in left] or extrude_edit.same_part(owner, name, base)


def moved_from(owner, name, base):
    from hybriddesign.ops import offset_face, scale
    if getattr(owner, "HDKind", "") not in (offset_face.KIND, scale.KIND) or not name.startswith("Face"):
        return None
    try:
        from hybriddesign.ops import edge_id
        for row in edge_id.history(owner, name):
            if row[0] is base:
                found = str(base.Shape.getElementName(row[1]))
                return found if found.startswith("Face") and base.Shape.getElement(found) is not None else None
    except Exception as exc:
        log("%s of %s was not looked for on %s (%s: %s)" % (name, owner.Label, base.Label, type(exc).__name__, exc))
    return None


def images(owner, names, base):
    try:
        if base is None or base.Shape.isNull() or owner.Shape.isNull() or not names:
            return None
        found = [image(owner, str(name), base) for name in names]
        return list(dict.fromkeys(x for to in found for x in to)) if all(found) else None
    except Exception as exc:
        log("%s of %s were not looked for on the feature below (%s: %s)" % (list(names), owner.Label, type(exc).__name__, exc))
        return None


def _behind(feature):
    from hybriddesign.ops import face_follow
    base, prop = getattr(feature, "BaseFeature", None), prop_of(feature)
    if base is None or prop is None or base.Shape.isNull():
        return None
    owner, names = face_follow.link(feature, prop)
    if owner is None or owner is base or not [n for n in names if n] or getattr(owner, "Shape", None) is None \
            or owner.Shape.isNull():
        return None
    return prop, owner, names


def bring(feature):
    try:
        behind = _behind(feature)
        if behind is None:
            return False
        prop, owner, names = behind
        base = feature.BaseFeature
        found = [image(owner, name, base) for name in names]
        lost = [name for name, to in zip(names, found) if not to]
        if feature.TypeId in STOCK:
            if not lost:
                feature.Base = (base, list(dict.fromkeys(x for to in found for x in to)))
        elif prop == "EdgeLinks":
            from hybriddesign.ops import fillet_feature
            fillet_feature.take_names(feature, dict(zip(names, found)), names)
        elif prop == "FaceLinks":
            from hybriddesign.ops import offset_face
            offset_face.take_names(feature, found, names)
        else:
            feature.Faces = (base, list(dict.fromkeys(x for name, to in zip(names, found)
                                                      for x in (to or ["?" + name.lstrip("?")]))))
        log("%s: its picks moved from %s to %s: %s%s"
            % (feature.Label, owner.Label, base.Label,
               ", ".join("%s is %s" % (name, " and ".join(to)) for name, to in zip(names, found) if to) or "none",
               "; gone: " + ", ".join(lost) if lost else ""))
        return not lost or feature.TypeId not in STOCK
    except Exception as exc:
        log("%s: its picks were not moved to its new base (%s: %s)" % (getattr(feature, "Label", "?"), type(exc).__name__, exc))
        return False


def base_changed(feature):
    if "Restore" not in feature.State and not feature.Document.Transacting:
        bring(feature)


def base_built(base):
    if base.Document.Transacting or App.isRestoring():
        return
    for feature in base.InList:
        if getattr(feature, "TypeId", "") in STOCK and feature.BaseFeature is base:
            bring(feature)
