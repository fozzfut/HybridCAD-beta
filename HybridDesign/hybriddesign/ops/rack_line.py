# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A rack rolls the way it slides, whatever was picked on it."""
import FreeCAD as App

AXES = ("Part::GeomCylinder", "Part::GeomCone", "Part::GeomCircle", "Part::GeomSurfaceOfRevolution")
Z = App.Vector(0, 0, 1)


def _geometry(ref):
    import UtilsAssembly
    name, obj = UtilsAssembly.getElementName(ref[1][0]), UtilsAssembly.getObject(ref)
    if obj is None or not name:
        return ""
    element = UtilsAssembly.get_element(obj.Shape, name)
    return getattr(getattr(element, "Curve" if name.startswith("Edge") else "Surface", None), "TypeId", "")


def _slide(joint, part):
    from hybriddesign.ops import joints
    for other in joints._sibling_joints(joint):
        if other is joint or other.JointType not in joints.SLIDING_JOINTS or getattr(other, "Suppressed", False):
            continue
        for index, ref in enumerate((other.Reference1, other.Reference2)):
            if ref and ref[0] is part and not joints.lost_reference(other):
                return joints.jcs_axis(other, index)[1]
    return None


def settle(assembly):
    from hybriddesign.ops import joints
    for joint in joints.real_joints(assembly):
        if joint.JointType == "RackPinion":
            settle_one(joint)


def settle_one(joint):
    from hybriddesign import log
    from hybriddesign.ops import joints
    if joint.Document.Transacting or not joint.Reference1 or not joint.Reference2 or joints.lost_reference(joint):
        return
    try:
        _settle(joint)
    except Exception as exc:
        log("%s: the way its rack rolls was not looked at: %s" % (joint.Label, exc))


def _settle(joint):
    from hybriddesign import log
    from hybriddesign.ops import joint_frames, joints
    kinds = [_geometry(ref) for ref in (joint.Reference1, joint.Reference2)]
    if (kinds[0] in AXES) == (kinds[1] in AXES):
        return
    rack = 1 if kinds[0] in AXES else 0
    slide, axis = _slide(joint, (joint.Reference1, joint.Reference2)[rack][0]), joints.jcs_axis(joint, 1 - rack)[1]
    if slide is None or abs(slide.dot(axis)) > 0.5:
        return
    across = axis.cross(slide)
    across.normalize()
    along = across.cross(axis)
    at, flat = joints.jcs_global(joint, rack), kinds[rack] == "Part::GeomPlane"
    if _line(at.Rotation, axis, flat).cross(along).Length < 1e-6:
        return
    name = "Offset%d" % (rack + 1)
    if any(str(path).lstrip(".").startswith(name) for path, _text in joint.ExpressionEngine or []):
        return

    want = across if flat else along
    turned = App.Rotation(axis, want.cross(axis), want, "ZXY")
    offset = getattr(joint, name)
    joint_frames._write(joint, {name: App.Placement(offset.Base, offset.Rotation * (at.Rotation.inverted() * turned))})
    joint.Proxy.updateJCSPlacements(joint)
    log("%s: its rack rolls the way it slides" % joint.Label)


def _line(rotation, axis, flat):
    normal = rotation.multVec(Z)
    if flat and abs(normal.dot(axis)) < 0.5:
        line = normal.cross(axis)
        line.normalize()
        return line
    for local in ((App.Vector(1, 0, 0),) if flat else (Z, App.Vector(1, 0, 0))):
        line = rotation.multVec(local)
        line = line - axis * line.dot(axis)
        if line.Length >= 0.5:
            line.normalize()
            return line
    return App.Vector()
