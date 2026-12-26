# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Remove: take bodies out of the design and keep the operation in the model."""
import FreeCAD as App
import Part

from hybriddesign import HDError, log
from hybriddesign.ops import context

FEATURE_TYPE = "PartDesign::FeaturePython"
KIND = "HDRemove"


class RemoveFeature(object):
    def __init__(self, obj):
        self.ensure_properties(obj)
        obj.Proxy = self

    @staticmethod
    def ensure_properties(obj):
        if "HDKind" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "HDKind", "Remove", "Marks a HybridDesign Remove")
        if obj.HDKind != KIND:
            obj.HDKind = KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)

    def execute(self, obj):
        obj.Shape = Part.makeCompound([])

    def dumps(self):
        return None

    def loads(self, state):
        return None


class RemoveResult(object):
    def __init__(self, message, features):
        self.message = message
        self.features = list(features)


def is_remove(obj):
    return obj is not None and getattr(obj, "HDKind", "") == KIND


def removed_by(body):
    tip = getattr(body, "Tip", None)
    return tip if is_remove(tip) else None


def bodies_for(objects):
    out = []
    for obj in objects:
        body = context.body_of(obj)
        if body is None:
            if context.is_container(obj):
                raise HDError("Remove works on bodies: %s is a component" % obj.Label, "Pick its bodies")
            raise HDError("Remove works on bodies: %s is not in a body" % getattr(obj, "Label", obj))
        if all(body is not b for b in out):
            out.append(body)
    return out


LINK_TYPES = ("App::Link", "App::LinkPython")


def _shows(user, body):
    if user.TypeId not in LINK_TYPES:
        return False
    try:
        target = user.LinkedObject
        if isinstance(target, tuple):
            target = target[0]
        return target is body or (target is not None and target.getLinkedObject(True) is body)
    except Exception:
        return False


def users(body):
    from hybriddesign.ops import delete, solids
    pieces = solids.piece_bodies_of(body)
    clones = [solids.piece_parts(p)[0] for p in pieces]
    return [u for u in delete.outside_users(delete.body_content(body))
            if all(u is not c for c in clones) and not _shows(u, body)]


def refusal(body):
    if not context.is_body(body):
        return "%s is not a body" % getattr(body, "Label", body)
    if removed_by(body) is not None:
        return "%s is already removed by %s: delete %s to bring it back" % (body.Label, body.Tip.Label, body.Tip.Label)
    parent = context.parent_container(body)
    if parent is not None and not context.is_container(parent):
        return "%s is a tool of %s: it has no result of its own to remove" % (body.Label, parent.Label)
    used = users(body)
    if used:
        return "%s is used by %s, which would be left with nothing" % (body.Label, ", ".join(u.Label for u in used))
    return ""


def _add_remove(body):
    from hybriddesign.ops import solids
    doc = body.Document
    old_tip = body.Tip
    feature = body.newObject(FEATURE_TYPE, "Remove")
    RemoveFeature(feature)
    solids.attach_view(feature)
    feature.Label = context.next_label(doc, "Remove")
    if body.Tip is not feature:
        body.Tip = feature

    for obj, shown in ((old_tip, False), (feature, True)):
        if obj is not None:
            try:
                obj.Visibility = shown
            except Exception:
                pass
    return feature


def empty(body):
    if removed_by(body) is not None:
        return body.Tip
    feature = _add_remove(body)
    feature.recompute()
    body.recompute()
    if solids_left(body):
        raise HDError("%s could not be emptied: it still holds a solid" % body.Label)
    return feature


def solids_left(body):
    from hybriddesign.ops import solids
    try:
        return bool(solids.solids_of(body.Shape))
    except Exception:
        return False


def remove(bodies, transaction=True):
    bodies = [b for b in bodies if b is not None]
    if not bodies:
        raise HDError("Select the bodies to remove")
    for body in bodies:
        why = refusal(body)
        if why:
            raise HDError("Nothing was removed: %s" % why, "Remove works on bodies nothing else uses")
        from hybriddesign.ops import broken
        broken.require(body, "Remove")
    doc = bodies[0].Document
    undo_mode = doc.UndoMode
    if transaction and undo_mode == 0:
        doc.UndoMode = 1
    if transaction:
        doc.openTransaction("HD Remove")
    try:
        from hybriddesign.ops import solids
        made = [_add_remove(body) for body in bodies]
        doc.recompute()
        for body, feature in zip(bodies, made):
            bad = [o for o in (feature, body) if set(o.State) & {"Invalid", "Error", "Touched"}]
            if bad or solids.solids_of(body.Shape):
                raise HDError("%s could not be removed: %s" % (
                    body.Label, bad[0].getStatusString() if bad else "it still holds a solid"))
        if transaction:
            doc.commitTransaction()
    except Exception:
        if transaction:
            doc.abortTransaction()
            doc.recompute()
        raise
    finally:
        if transaction and undo_mode == 0:
            try:
                doc.UndoMode = 0
            except Exception:
                pass
    pairs = ", ".join("%s (%s)" % (b.Label, f.Label) for b, f in zip(bodies, made))
    message = "Removed %s: delete %s to bring %s back" % (
        pairs, " / ".join(f.Label for f in made), "it" if len(made) == 1 else "them")
    log(message)
    return RemoveResult(message, made)
