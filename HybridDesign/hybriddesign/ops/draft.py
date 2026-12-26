# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Draft: FreeCAD's PartDesign::Draft, made with a pull direction of its own and refused with a reason."""
from hybriddesign import HDError, log
from hybriddesign.ops import broken, driven

BODY_TYPE = "PartDesign::Body"
DRAFT_TYPE = "PartDesign::Draft"
NAMED = 8


def _planar(face):
    return face.Surface.__class__.__name__ == "Plane"


def check_plane(names, plane):
    obj, sub = plane
    if not sub:
        return
    if sub in names:
        raise HDError("%s cannot be drafted and be the fixed plane at once" % sub)
    if not _planar(obj.Shape.getElement(sub)):
        raise HDError("The fixed plane has to be flat: %s of %s is not" % (sub, obj.Label),
                      "Pick a planar face or a construction plane")


def stock_reversed(obj, sub):
    if not sub:
        return False
    try:
        face = obj.Shape.getElement(sub)
    except Exception:
        raise HDError("%s is not an element of %s" % (sub, getattr(obj, "Label", obj)))
    if face.ShapeType != "Face" or not _planar(face):
        raise HDError("The fixed plane has to be flat: %s of %s is not" % (sub, obj.Label),
                      "Pick a planar face or a construction plane")
    u0, u1, v0, v1 = face.ParameterRange
    normal = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
    return face.Surface.Axis.dot(normal) < 0


def _failed(feature):
    try:
        state = feature.State
        shape = feature.Shape
        return ("Invalid" in state or "Error" in state or shape.isNull() or not shape.Solids
                or not shape.isValid())
    except Exception:
        return True


def _names(faces):
    text = ", ".join(faces[:NAMED])
    if len(faces) > NAMED:
        text += " and %d more" % (len(faces) - NAMED)
    return text


def create(body, faces, plane, angle=1.5, flip=False, name="Draft"):
    _shape, names, plane_obj, sub, value = _checked(body, faces, plane, angle)
    tip = body.Tip
    reversed_ = stock_reversed(plane_obj, sub) != bool(flip)
    doc = body.Document
    feature = body.newObject(DRAFT_TYPE, name)
    feature.Base = (tip, names)
    feature.NeutralPlane = (plane_obj, [sub] if sub else [])
    feature.Angle = value
    feature.Reversed = reversed_
    feature.recompute()
    if _failed(feature):
        status = feature.getStatusString() or ""
        feature.Reversed = not reversed_
        feature.recompute()
        other_builds = not _failed(feature)
        _remove(feature, tip)
        message = "Draft could not tilt %s of %s by %g deg" % (_names(names), tip.Label, value)
        if status and status not in ("Valid", "Touched"):
            message += " (%s)" % status
        hint = "try a smaller angle"
        hint += (", or flip the pull direction - flipped, it builds" if other_builds
                 else "; flipped, it does not build either")
        raise HDError(message, hint)
    for obj, shown in ((tip, False), (feature, True)):
        try:
            obj.Visibility = shown
        except Exception:
            pass
    doc.recompute()
    return feature


def read(feature):
    if getattr(feature, "TypeId", "") != DRAFT_TYPE or feature.BaseFeature is None or not feature.NeutralPlane \
            or getattr(feature, "PullDirection", None):
        return None
    obj, subs = feature.NeutralPlane
    sub = next((s for s in subs if s), "")
    if sub and not sub.lstrip("?").startswith("Face"):
        return None
    return dict(faces=list(feature.Base[1]), plane=(obj, sub), angle=driven.now(feature, "Angle"),
                flip=bool(feature.Reversed) != (stock_reversed(obj, sub) if not sub.startswith("?") else False))


def change(feature, faces, plane, angle=1.5, flip=False):
    body, base = feature.getParentGeoFeatureGroup(), feature.BaseFeature
    _shape, names, plane_obj, sub, value = _checked(body, faces, plane, angle, tip=base)
    if feature in plane_obj.OutListRecursive:
        raise HDError("%s is made of %s" % (plane_obj.Label, feature.Label), "Pick a plane that is there before it")
    feature.setExpression("Angle", None)
    feature.Base = (base, names)
    feature.NeutralPlane = (plane_obj, [sub] if sub else [])
    feature.Angle = value
    feature.Reversed = stock_reversed(plane_obj, sub) != bool(flip)
    feature.recompute()
    if _failed(feature):
        raise HDError("Draft could not tilt %s of %s by %g deg" % (_names(names), base.Label, value),
                      "Try a smaller angle, or flip the pull direction")
    feature.Document.recompute()
    log("draft %s changed" % feature.Label)
    return feature


def preview(body, faces, plane, angle=1.5, flip=False, tip=None):
    from hybriddesign.ops.scratch import ScratchBody
    shape, names, plane_obj, sub, value = _checked(body, faces, plane, angle, tip=tip)
    reversed_ = stock_reversed(plane_obj, sub) != bool(flip)
    scratch = ScratchBody(shape, name="HDDraftScratch")
    try:
        feature = scratch.new(DRAFT_TYPE, "Draft")
        feature.Base = (scratch.base, names)
        feature.NeutralPlane = (scratch.base, [sub] if sub else [])
        feature.Angle = value
        feature.Reversed = reversed_
        feature.recompute()
        built, why = scratch.built(feature)
    finally:
        scratch.close()
    if built is None:
        return None, why
    return in_world(body, built), why


def in_world(body, shape):
    from hybriddesign.ops import geometry
    placed = shape.copy()
    placed.Placement = geometry.global_placement(body).multiply(placed.Placement)
    return placed


def _checked(body, faces, plane, angle, tip=None):
    if body is None or getattr(body, "TypeId", "") != BODY_TYPE:
        raise HDError("Draft needs a PartDesign Body", "Pick faces of a body")
    new = tip is None
    tip = body.Tip if new else tip
    if tip is None or tip.Shape.isNull() or not tip.Shape.Solids:
        raise HDError("%s has nothing to draft yet" % body.Label, "Make a solid first")
    if new:
        broken.require(body, "Draft")
    value = float(getattr(angle, "Value", angle))
    if not 0.0 < value < 90.0:
        raise HDError("A draft angle must be between 0 and 90 degrees, not %g" % value,
                      "Fusion refuses 90 as well: the taper angle is not valid")
    names = [str(f) for f in faces or []]
    if not names:
        raise HDError("Pick the faces to draft")
    count = len(tip.Shape.Faces)
    bad = [n for n in names if not n.startswith("Face") or not n[4:].isdigit() or not 0 < int(n[4:]) <= count]
    if bad:
        raise HDError("%s %s not a face of %s" % (_names(bad), "is" if len(bad) == 1 else "are", body.Label))
    plane_obj, sub = plane
    if plane_obj is None:
        raise HDError("Pick the fixed plane", "A planar face or a construction plane")
    if sub and plane_obj is not tip and (plane_obj is body or
                                         (getattr(plane_obj, "TypeId", "").startswith("PartDesign::")
                                          and _in_body(body, plane_obj))):
        sub = _on_the_tip(body, plane_obj, tip, sub)
        plane_obj = tip
    if sub and sub in names:
        raise HDError("%s cannot be drafted and be the fixed plane at once" % sub)
    return tip.Shape, names, plane_obj, sub, value


def _on_the_tip(body, owner, tip, sub):
    if owner is body:
        return sub
    from hybriddesign.ops import shell
    moved = shell.follow_faces(owner, tip, [sub])[0]
    if str(moved).startswith("?"):
        raise HDError("%s of %s is not a face of %s any more" % (sub, owner.Label, tip.Label),
                      "Pick the fixed plane on the body as it is now")
    return moved


def _in_body(body, obj):
    from hybriddesign.ops import context
    return context.body_of(obj) is body


def _remove(feature, tip):
    body = feature.getParentGeoFeatureGroup()
    doc = feature.Document
    doc.removeObject(feature.Name)
    if body is not None and body.Tip is not tip:
        body.Tip = tip
    try:
        tip.Visibility = True
    except Exception:
        pass
    doc.recompute()
