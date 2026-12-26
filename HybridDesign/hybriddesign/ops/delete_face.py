# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Delete Face: the picked faces of a solid go away, the faces around them are extended and the body heals."""
import time

import FreeCAD as App

from hybriddesign import HDError, log

FEATURE_TYPE = "PartDesign::Defeaturing"
LABEL = "Delete Face"
PROTRUSION = "protrusion"
HOLLOW = "hollow"
SHARP_DEG = 1.0
PROBE_MM = 1e-3
INSIDE_TOL = 1e-7
MAX_PROTRUSION = 30
VOLUME_TOL = 1e-6
NAMED = 8
_spent = {}


class Candidate(object):
    def __init__(self, faces, shape, change, grown):
        self.faces = faces
        self.shape = shape
        self.change = change
        self.grown = grown


class BodyPlan(object):
    def __init__(self, body, tip, picked, chosen, before):
        self.body = body
        self.tip = tip
        self.picked = picked
        self.chosen = chosen
        self.before = before


class Result(object):
    def __init__(self, features, message):
        self.features = features
        self.message = message


def _names(indices):
    names = ["Face%d" % i for i in indices]
    text = ", ".join(names[:NAMED])
    if len(names) > NAMED:
        text += " and %d more" % (len(names) - NAMED)
    return text


def _index(name):
    name = str(name)
    if name.startswith("Face") and name[4:].isdigit():
        return int(name[4:])
    return None


def _kind(element):
    return "".join(ch for ch in str(element) if ch.isalpha()) or "element"


def _failed(feature, valid_known=False):
    try:
        state = feature.State
        shape = feature.Shape
        return ("Invalid" in state or "Error" in state or shape.isNull() or not shape.Solids
                or (not valid_known and not shape.isValid()))
    except Exception:
        return True


def group_picks(picks):
    from hybriddesign.ops import context
    out = []
    for owner, element in picks:
        element = str(element or "")
        label = getattr(owner, "Label", owner)
        if not element:
            raise HDError("%s is picked as a whole: Delete Face takes faces" % label,
                          "Click the faces to delete in the 3D view")
        if not element.startswith("Face"):
            kind = _kind(element).lower()
            raise HDError("%s of %s is %s %s: only faces can be deleted from a solid"
                          % (element, label, "an" if kind[:1] in "aeiou" else "a", kind),
                          "Pick the faces around it (the body heals), or the feature in the tree to delete the feature")
        body = context.body_of(owner)
        if body is None or not context.is_body(body):
            raise HDError("%s of %s is not a face of a body" % (element, label),
                          "Delete Face works on PartDesign bodies")
        if owner is not body:
            try:
                solid = owner.isDerivedFrom("PartDesign::Feature")
            except Exception:
                solid = False
            if not solid:
                raise HDError("%s of %s is not a face of the solid of %s" % (element, label, body.Label),
                              "Pick the faces of the body's solid")
        group = next((g for g in out if g[0] is body), None)
        if group is None:
            group = (body, [])
            out.append(group)
        if all(not (o is owner and e == element) for o, e in group[1]):
            group[1].append((owner, element))
    docs = {body.Document.Name for body, _faces in out}
    if len(docs) > 1:
        raise HDError("The faces belong to bodies of %d files: one Delete is one undo step in one file" % len(docs),
                      "Delete the faces of one file at a time")
    return out


def _on_tip(body, tip, owner, element):
    if owner is tip or owner is body:
        return element
    from hybriddesign.ops import shell
    moved = shell.follow_faces(owner, tip, [element])[0]
    if str(moved).startswith("?"):
        raise HDError("%s of %s is not a face of %s as it is now" % (element, owner.Label, body.Label),
                      "Pick the face on the body as it is shown")
    return moved


def _built_tip(body):
    tip = getattr(body, "Tip", None)
    if tip is None:
        raise HDError("%s has no solid to delete faces from" % body.Label, "Make a solid first")
    from hybriddesign.ops import broken
    broken.require(body, "Delete Face")
    state = list(getattr(tip, "State", []) or [])
    if "Touched" in state and "Invalid" not in state:
        try:
            tip.recompute(True)
        except Exception as exc:
            log("delete face: %s did not recompute (%s)" % (tip.Label, exc))
        state = list(getattr(tip, "State", []) or [])
    if "Invalid" in state or "Error" in state or "Touched" in state:
        status = ""
        try:
            status = tip.getStatusString() or ""
        except Exception:
            pass
        raise HDError("%s does not build as it is (%s: %s)" % (body.Label, tip.Label,
                                                                status if status not in ("", "Valid", "Touched")
                                                                else ", ".join(state)),
                      "Fix the body first: Delete Face heals the body as it is built")
    if "Touched" in list(getattr(body, "State", []) or []):
        try:
            body.recompute()
        except Exception as exc:
            log("delete face: %s did not recompute (%s)" % (body.Label, exc))
    shape = tip.Shape
    if shape.isNull() or not shape.Solids:
        raise HDError("%s has no solid to delete faces from" % body.Label, "Make a solid first")
    return tip, shape


def _normal(face, point):
    u, v = face.Surface.parameter(point)
    n = App.Vector(face.normalAt(u, v))
    return n.normalize() if n.Length > 1e-12 else n


def _convex_sharp(shape, edge, face, other):
    import math
    try:
        p = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        n1, n2 = _normal(face, p), _normal(other, p)
        if n1.Length < 0.5 or n2.Length < 0.5:
            return False
        if math.degrees(n1.getAngle(n2)) < SHARP_DEG:
            return False
        step = min(PROBE_MM, 0.01 * max(edge.Length, 1e-6))
        probe = p + (n1 - n2) * step
        return not shape.isInside(probe, INSIDE_TOL, True)
    except Exception:
        return False


def _planar(face):
    try:
        return face.Surface.TypeId == "Part::GeomPlane"
    except Exception:
        return False


def concave(face):
    from hybriddesign.ops import offset_face as OF
    try:
        if OF._kind(face.Surface) not in OF.RADIUS_KINDS:
            return False
        where = OF.samples(face, 3)
        return bool(where) and all(OF._radial_sign(face.Surface, p, n) < 0 for p, n in where)
    except Exception:
        return False


def hollow_wall(shape, index):
    import math
    import Part
    face = shape.Faces[index - 1]
    if not concave(face):
        return False
    for edge in face.Edges:
        try:
            neighbours = shape.ancestorsOfType(edge, Part.Face)
        except Exception:
            return False
        for other in neighbours:
            if other.isSame(face) or _same_surface(face.Surface, other.Surface):
                continue
            try:
                p = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
                n1, n2 = _normal(face, p), _normal(other, p)
                if n1.Length < 0.5 or n2.Length < 0.5 or math.degrees(n1.getAngle(n2)) < SHARP_DEG:
                    return False
            except Exception:
                return False
    return True


def _same_surface(a, b):
    from hybriddesign.ops import offset_face as OF
    tol = 1e-6
    try:
        kind = OF._kind(a)
        if kind != OF._kind(b) or kind not in OF.RADIUS_KINDS:
            return False
        ca, cb = App.Vector(a.Center), App.Vector(b.Center)
        if kind == "Sphere":
            return abs(a.Radius - b.Radius) < tol and (ca - cb).Length < tol
        axis = App.Vector(a.Axis).normalize()
        if abs(abs(axis.dot(App.Vector(b.Axis).normalize())) - 1.0) > 1e-9:
            return False
        if kind == "Cylinder":
            off = cb - ca
            return abs(a.Radius - b.Radius) < tol and (off - axis * off.dot(axis)).Length < tol
        return (abs(a.MajorRadius - b.MajorRadius) < tol and abs(a.MinorRadius - b.MinorRadius) < tol
                and (ca - cb).Length < tol)
    except Exception:
        return False


def hollow(shape, picked):
    grown = list(picked)
    for i in picked:
        face = shape.Faces[i - 1]
        if not hollow_wall(shape, i):
            continue
        for j, other in enumerate(shape.Faces, 1):
            if j not in grown and _same_surface(face.Surface, other.Surface):
                grown.append(j)
                if len(grown) > MAX_PROTRUSION:
                    return list(picked)
    return sorted(grown)


def protrusion(shape, picked):
    import Part
    from hybriddesign.ops import offset_face as OF
    grown = list(picked)
    queue = [i for i in picked if not hollow_wall(shape, i)]
    while queue:
        i = queue.pop(0)
        face = shape.Faces[i - 1]
        for edge in face.Edges:
            try:
                neighbours = shape.ancestorsOfType(edge, Part.Face)
            except Exception:
                continue
            for other in neighbours:
                j = OF._index_of(shape, other)
                if j is None or j in grown or _planar(other):
                    continue
                if not _convex_sharp(shape, edge, face, other):
                    continue
                grown.append(j)
                queue.append(j)
                if len(grown) > MAX_PROTRUSION:
                    return list(picked)
    return sorted(grown)


def _heal(shape, indices, refine):
    from hybriddesign.ops import offset_face as OF
    faces = [shape.Faces[i - 1] for i in indices]
    try:
        healed = shape.defeaturing(faces)
    except Exception as exc:
        return None, "the kernel could not close the body (%s)" % OF._kernel_text(exc)
    if healed.isNull() or not healed.Solids:
        return None, "nothing solid was left"
    if refine:
        try:
            healed = healed.removeSplitter()
        except Exception as exc:
            log("delete face: refine of the check failed (%s)" % exc)
    if len(healed.Solids) != len(shape.Solids):
        return None, "the body would fall into %d pieces" % len(healed.Solids)
    if not healed.isValid():
        return None, "the healed body is not a valid solid"
    if abs(healed.Volume - shape.Volume) < VOLUME_TOL:
        return None, "the faces around them cannot be extended to close the body"
    for i in indices:
        try:
            if OF.matching_face(healed, shape.Faces[i - 1]) is not None:
                return None, "Face%d is still there after the heal" % i
        except Exception:
            continue
    return healed, None


def _tip_indices(body, tip, shape, faces):
    picked = []
    for owner, element in faces:
        name = _on_tip(body, tip, owner, element)
        index = _index(name)
        if index is None or not 0 < index <= len(shape.Faces):
            raise HDError("%s is not a face of %s" % (name, body.Label))
        if index not in picked:
            picked.append(index)
    return sorted(picked)


def _wrong_way(shape, healed, fill):
    change = healed.Volume - shape.Volume
    if fill and change <= VOLUME_TOL:
        return ("the kernel could only close it by taking %.3f mm3 of the body away, where deleting the wall of a "
                "hollow must fill it" % -change)
    if not fill and change >= -VOLUME_TOL:
        return "the kernel closed it by adding %.3f mm3, where taking a protrusion off must remove material" % change
    return ""


def made_by(body, tip, shape, picked):
    from hybriddesign.ops import offset_face as OF
    features = []
    for f in getattr(body, "Group", []) or []:
        try:
            if f.isDerivedFrom("PartDesign::Feature") and not f.isDerivedFrom("Part::Part2DObject"):
                features.append(f)
        except Exception:
            continue
        if f is tip:
            break
    makers = set()
    for i in picked:
        face = shape.Faces[i - 1]
        maker = None
        for f in features:
            try:
                if f.Shape.Solids and OF.matching_face(f.Shape, face) is not None:
                    maker = f
                    break
            except Exception:
                continue
        if maker is None:
            return None
        makers.add(maker.Name)
    if len(makers) != 1:
        return None
    return body.Document.getObject(makers.pop())


def plan_body(body, faces, refine=True):
    t = time.perf_counter()
    tip, shape = _built_tip(body)
    _spent["tip"] = _spent.get("tip", 0.0) + time.perf_counter() - t
    picked = _tip_indices(body, tip, shape, faces)
    if len(picked) >= len(shape.Faces):
        raise HDError("Every face of %s is picked: nothing would be left to heal it with" % body.Label,
                      "To delete the body, pick it in the tree")
    candidates, reasons = [], []

    fills = all(hollow_wall(shape, i) for i in picked)
    t = time.perf_counter()
    healed, why = _heal(shape, picked, refine)
    if healed is not None and fills:
        why = _wrong_way(shape, healed, True)
        if why:
            log("delete face: %s of %s - %s" % (_names(picked), body.Label, why))
            healed = None
    _spent["check"] = _spent.get("check", 0.0) + time.perf_counter() - t
    if healed is not None:
        candidates.append(Candidate(picked, healed, abs(healed.Volume - shape.Volume), ""))
    else:
        reasons.append(why)
    tried = [picked]
    for kind, grow, fill in ((PROTRUSION, protrusion, False), (HOLLOW, hollow, True)):
        t = time.perf_counter()
        grown = grow(shape, picked)
        _spent[kind] = _spent.get(kind, 0.0) + time.perf_counter() - t
        if grown in tried:
            continue
        tried.append(grown)
        healed, why_grown = _heal(shape, grown, refine)
        if healed is not None:
            why_grown = _wrong_way(shape, healed, fill)
            if why_grown:
                healed = None
        if healed is not None:
            candidates.append(Candidate(grown, healed, abs(healed.Volume - shape.Volume), kind))
        log("delete face: %s of %s - the %s they bound is %s: %s"
            % (_names(picked), body.Label, kind, _names(grown),
               "%.6f mm3 of change" % candidates[-1].change if healed is not None else why_grown))
    if not candidates:
        hint = "Pick more of the feature they belong to together, or delete that feature in the tree"
        maker = made_by(body, tip, shape, picked)
        if (maker is not None and not maker.isDerivedFrom("PartDesign::FeatureBase")
                and getattr(maker, "BaseFeature", None) is not None):
            hint = "%s made %s: edit or delete it in the tree" % (
                maker.Label, "this face" if len(picked) == 1 else "these faces")
        raise HDError("Nothing was deleted: %s of %s cannot be deleted - %s" % (_names(picked), body.Label, reasons[0]),
                      hint)
    chosen = min(candidates, key=lambda c: (c.change, bool(c.grown)))
    log("delete face: %s of %s -> %s, %.6f -> %.6f mm3"
        % (_names(picked), body.Label, _names(chosen.faces), shape.Volume, chosen.shape.Volume))
    return BodyPlan(body, tip, picked, chosen, shape.Volume)


def _make(the_plan):
    from hybriddesign.ops import context
    body, tip = the_plan.body, the_plan.tip
    doc = body.Document
    feature = context.new_feature(body, FEATURE_TYPE, "DeleteFace")
    try:
        feature.Label = context.next_label(doc, LABEL)
    except Exception:
        feature.Label = LABEL
    feature.Base = (tip, ["Face%d" % i for i in the_plan.chosen.faces])
    t = time.perf_counter()
    feature.recompute()
    _spent["feature"] = _spent.get("feature", 0.0) + time.perf_counter() - t
    why = ""

    failed = _failed(feature, valid_known=True)
    if not failed:
        volume = feature.Shape.Volume
        if abs(volume - the_plan.chosen.shape.Volume) > max(VOLUME_TOL, 1e-9 * abs(volume)):
            failed = _failed(feature)
            if not failed:
                why = "it built %.6f mm3 where the check built %.6f" % (volume, the_plan.chosen.shape.Volume)
    if failed:
        try:
            why = feature.getStatusString() or ""
        except Exception:
            why = ""
    if why or failed:
        context.remove_feature(feature)
        raise HDError("Nothing was deleted: the Delete Face feature of %s did not build (%s)"
                      % (body.Label, why or "no valid solid"),
                      "Delete the feature the faces belong to in the tree instead")
    context.reveal(feature)
    return feature


def _refine_default():
    return bool(App.ParamGet("User parameter:BaseApp/Preferences/Mod/PartDesign").GetBool("RefineModel", True))


def _delete_faces_of(body, faces, refine):
    the_plan = plan_body(body, faces, refine)
    feature = _make(the_plan)
    extra = [i for i in the_plan.chosen.faces if i not in the_plan.picked]
    text = "%s of %s" % (_names(the_plan.picked), body.Label)
    if extra and the_plan.chosen.grown == HOLLOW:
        text += " with %s, the rest of the wall of the hollow %s" % (
            _names(extra), "it is part of" if len(the_plan.picked) == 1 else "they are part of")
    elif extra:
        text += " with %s, the rest of the protrusion %s" % (_names(extra), "it bounds" if len(the_plan.picked) == 1
                                                               else "they bound")
    text += " (%s, %.3f -> %.3f mm3); the faces around them were extended to close the body" % (
        feature.Label, the_plan.before, feature.Shape.Volume)
    return feature, text


def delete(picks, refine=None):
    _spent.clear()
    t = time.perf_counter()
    groups = group_picks(picks)
    _spent["picks"] = time.perf_counter() - t
    if not groups:
        raise HDError("Select the faces to delete", "Click faces of a body in the 3D view")
    use_refine = _refine_default() if refine is None else refine
    made, parts = [], []
    try:
        for body, faces in groups:
            feature, text = _delete_faces_of(body, faces, use_refine)
            made.append(feature)
            parts.append(text)
    except Exception:
        from hybriddesign.ops import context
        for feature in reversed(made):
            if feature is None or getattr(feature, "TypeId", "") != FEATURE_TYPE:
                continue
            try:
                context.remove_feature(feature)
            except Exception as exc:
                log("delete face: could not take %s back (%s)" % (feature.Label, exc))
        raise
    t = time.perf_counter()
    groups[0][0].Document.recompute()
    _spent["recompute"] = _spent.get("recompute", 0.0) + time.perf_counter() - t
    log("delete face: time %s" % ", ".join("%s %d ms" % (k, v * 1000) for k, v in _spent.items()))
    return Result(made, "Deleted " + "; ".join(parts))
