# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""An assembly opened after its parts were changed in their own files: its joints stand where the faces used to be."""
import FreeCAD as App

from hybriddesign import log
from hybriddesign.ops import joint_chains, joints

STEP = "HD Update joints"
MOVED = 1e-4
TURNED = 1e-6


def _elsewhere(joint, index):
    if getattr(joint, "Detach%d" % (index + 1), False):
        return False
    now, kept = joints.jcs_placement(joint, index), getattr(joint, "Placement%d" % (index + 1))
    return (now.Base - kept.Base).Length > MOVED or (now.Rotation.inverted() * kept.Rotation).Angle > TURNED


def _news(joint):
    if "Invalid" not in joint.State:
        return True
    from hybriddesign.ops import face_follow
    return face_follow.can_follow(joint)


def outdated(doc):
    out = []
    for joint in doc.Objects:
        if not hasattr(joint, "JointType") or not hasattr(joint, "Placement1") or getattr(joint, "Suppressed", False):
            continue
        if not joint.Reference1 or not joint.Reference2:
            continue
        try:
            if _news(joint) if joints.lost_reference(joint) else _elsewhere(joint, 0) or _elsewhere(joint, 1):
                out.append(joint)
        except Exception as exc:
            log("%s: where its faces are was not read (%s)" % (joint.Label, exc))
    return out


def update(doc):
    found = outdated(doc)
    if not found:
        return "", ""
    joints._mods()
    stood, broken = _places(found), [j.Label for j in found if "Invalid" in j.State]
    doc.openTransaction(STEP)
    try:
        for joint in found:
            joint.touch()
        doc.recompute()
        refused = [a for a in dict((a.Name, a) for a in map(joints.assembly_of, found) if a is not None).values()
                   if joints.apart(a)]
        for asm in refused:
            joint_chains.solve(asm)
        if refused:
            doc.recompute()
        still = outdated(doc)
        left = [j.Label for j in found if "Invalid" in j.State or j in still]
        done = [j.Label for j in found if j.Label not in left]
    except Exception:
        doc.abortTransaction()
        raise
    if done:
        doc.commitTransaction()
    else:
        doc.abortTransaction()
    now = _places(found)
    moved = [label for label, at in stood.items() if not at.isSame(now.get(label, at), MOVED)]
    whole = [label for label in done if label in broken]
    if done and not moved and not whole:
        log("%s: the faces of %s were found again" % (doc.Label, _names(done)))
    return ("%s: parts were changed since this assembly was saved: what is joined to them moved with them (%s). Ctrl+Z puts "
            "it back" % (doc.Label, _names(done)) if moved and done else
            "%s: the face that was gone is there again: %s hold%s" % (
                doc.Label, _names(whole), "s" if len(whole) == 1 else "") if whole else "",
            "%s: %s no longer fit%s the parts, which were changed since this assembly was saved: edit or delete the joint"
            % (doc.Label, _names(left), "s" if len(left) == 1 else "") if left else "")


def _places(found):
    assemblies = dict((a.Name, a) for a in map(joints.assembly_of, found) if a is not None)
    return dict((part.Label, App.Placement(part.Placement)) for a in assemblies.values() for part in joints.components(a))


def _names(labels):
    return ", ".join(labels[:4]) + (" and %d more" % (len(labels) - 4) if len(labels) > 4 else "")
