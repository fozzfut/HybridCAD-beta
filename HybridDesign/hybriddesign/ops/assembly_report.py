# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A document's assembly as data: what stands where, what holds it, what the solver left open."""
import math
import os

import Part

from hybriddesign.ops import context, joint_facing, joint_frames, joints, subassembly

MAX_BOXES = 300


def _round(v, n=4):
    out = round(float(v), n)
    return 0.0 if out == 0 else out


def _place(placement):
    out = {"at_mm": [_round(c) for c in placement.Base]}
    if abs(placement.Rotation.Angle) > 1e-9:
        out["turned"] = {"axis": [_round(c) for c in placement.Rotation.Axis],
                         "deg": _round(math.degrees(placement.Rotation.Angle))}
    return out


def top_level(doc):
    return [o for o in context.top_objects(doc) if context.is_container(o) or context.is_body(o)
            or o.isDerivedFrom("App::Link")
            or o.isDerivedFrom("Part::Feature") and not o.isDerivedFrom("Part::Part2DObject")]


def _components(doc, assembly):
    if assembly is None:
        return [o for o in top_level(doc) if getattr(o, "Visibility", True)]
    return [o for o in joints.components(assembly) if not context.is_source(o)]


def _source(obj):
    src = obj.getLinkedObject(True) if obj.isDerivedFrom("App::Link") else obj
    if src is None or src is obj and obj.isDerivedFrom("App::Link"):
        return None, None, None
    return src, "%s#%s" % (src.Document.Name, src.Name), os.path.basename(src.Document.FileName or "")


def _component(obj, assembly, grounded, box):
    src, name, file = _source(obj)
    out = {"name": obj.Name, "label": obj.Label, "part": name}
    if file and src.Document is not obj.Document:
        out["file"] = file
    if assembly is not None and context.parent_container(assembly) is not None:
        out["in"] = assembly.Name
    out.update(_place(obj.Placement))
    out["grounded"] = obj.Name in grounded
    if src is None:
        out["broken"] = "its file or its object is not there"
    elif box:
        shape = Part.getShape(obj, noElementMap=True)
        if not shape.isNull():
            b = shape.BoundBox
            out["box_mm"] = dict((a, [_round(getattr(b, a.upper() + "Min")), _round(getattr(b, a.upper() + "Max"))])
                                 for a in "xyz")
    return out


def _side(ref):
    if not ref or ref[0] is None:
        return None
    sub = ref[1][0] if ref[1] else ""
    from hybriddesign.ops import review_element
    return "%s.%s" % (ref[0].Name, review_element.short_subname(sub)) if sub else ref[0].Name


KINDS = dict((v, k) for k, v in joints.FUSION_TO_FREECAD.items() if k != "fixed")
LIMITS = (("AngleMin", "deg"), ("AngleMax", "deg"), ("LengthMin", "mm"), ("LengthMax", "mm"))


def _joint(j, assembly, gap):
    out = {"name": j.Name, "label": j.Label, "kind": KINDS.get(j.JointType, j.JointType),
           "between": [_side(getattr(j, "Reference1", None)), _side(getattr(j, "Reference2", None))]}
    if context.parent_container(assembly) is not None:
        out["in"] = assembly.Name
    if hasattr(j, joint_frames.BUILT):
        out["as_built"] = True
    for index, prop in enumerate(("Offset1", "Offset2")):
        p = joint_frames.typed(j, index) if hasattr(j, prop) else None
        if p is not None and not p.isIdentity(1e-9):
            out[prop.lower()] = _place(p)
    limits = dict((n, _round(getattr(j, n))) for n, _unit in LIMITS if getattr(j, "Enable" + n, False))
    if limits:
        out["limits"] = limits
    if getattr(j, "Suppressed", False):
        out["suppressed"] = True
    if gap is not None:
        out["gap_mm"] = _round(gap, 6)
    return out


def describe(doc):
    root = context.find_root(doc)
    assemblies = subassembly.assemblies_in(doc)
    out = {"document": doc.Name, "assembly": root.Name if root is not None else None, "components": [], "joints": [],
           "problems": []}
    count = sum(len(_components(doc, a)) for a in assemblies or [None])
    for asm in assemblies or [None]:
        grounded = set(o.Name for o in joints.grounded_parts(asm)) if asm is not None else ()
        out["components"] += [_component(o, asm, grounded, count <= MAX_BOXES) for o in _components(doc, asm)]
    if count > MAX_BOXES:
        out["note"] = "%d components: their boxes are left out, ask geometry_check for those you need" % count
    gaps = dict((j.Name, gap) for j, gap in joints.residuals(assemblies))
    for asm in assemblies:
        real = joints.real_joints(asm)
        out["joints"] += [_joint(j, asm, gaps.get(j.Name)) for j in real]
        if real and not joints.grounded_parts(asm):
            out["problems"].append("nothing is grounded in %s: solving moves nothing" % asm.Label)
        for j in joint_facing.turned_over(asm):
            out["problems"].append("%s is not satisfied: a part is turned over in it" % j.Label)
        for j, comp, _where in subassembly.detached_joints(asm):
            out["problems"].append("%s names %s, which is not where the joint looks for it" % (j.Label, comp.Label))
    for name, gap in gaps.items():
        if gap > joints.RESIDUAL_TOL:
            out["problems"].append("%s is not satisfied: %.6f mm between its two sides"
                                   % (doc.getObject(name).Label, gap))
    if root is None:
        out["note"] = "no assembly object yet: the first joint or ground makes it, the components go into it"
    return out
