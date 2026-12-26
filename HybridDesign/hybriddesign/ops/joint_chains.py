# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""An assembly the solver refused is solved from parts put to their joints first."""
import FreeCAD as App


SOLVED = (0, -5)
NOTHING_GROUNDED = -6

TURNED_OVER_STILL = -9


ASKS = {"Fixed": ("point", "all"), "Revolute": ("point", "z"), "Ball": ("point", None), "Cylindrical": ("axis", "z"),
        "Slider": ("axis", "all"), "Planar": ("plane", "z")}

Z = App.Vector(0, 0, 1)
TURNED_OVER = App.Placement(App.Vector(), App.Rotation(App.Vector(1, 0, 0), 180))


def solve(assembly, first=False):
    from hybriddesign import log
    from hybriddesign.ops import joint_facing, joints, riding
    parts = joints.components(assembly)
    before = dict((o.Name, App.Placement(o.Placement)) for o in parts)
    code = None if first else joint_facing.solved(assembly, assembly.solve)
    if code in SOLVED or code == NOTHING_GROUNDED:
        return code
    grounded = dict((o.Name, before[o.Name]) for o in joints.grounded_parts(assembly) if o.Name in before)
    with riding.following(assembly.Document):
        put = put_together(assembly)
        if not put:
            return assembly.solve() if first else code
        again = assembly.solve()
        if again in SOLVED and not joints._moved_grounds(parts, grounded) and not joint_facing.turned_over(assembly):
            joint_facing.note(assembly)
            log("%s: solved with %s put to their joints first" % (assembly.Label, ", ".join(put)))
            return again
        joints._restore_placements(parts, before)
        return assembly.solve() if first else code


def right_way_round(assembly, before):
    from hybriddesign import log
    from hybriddesign.ops import joint_facing, joints, riding
    parts = joints.components(assembly)
    grounded = dict((o.Name, before[o.Name]) for o in joints.grounded_parts(assembly) if o.Name in before)
    with riding.following(assembly.Document):
        joints._restore_placements(parts, before)
        put = put_together(assembly)
        code = assembly.solve()
        if code in SOLVED and not joint_facing.turned_over(assembly) and not joints._moved_grounds(parts, grounded):
            log("%s: solved the right way round: %s" % (assembly.Label, ", ".join(put)))
            return code
        joints._restore_placements(parts, before)
    return TURNED_OVER_STILL


def put_together(assembly):
    from hybriddesign.ops import joint_facing, joints
    world = assembly.getGlobalPlacement()
    links = []
    for j in joints.real_joints(assembly):
        if getattr(j, "Suppressed", False) or joints.lost_reference(j) or "Invalid" in j.State:
            continue
        ends = [ref[0] if ref else None for ref in (j.Reference1, j.Reference2)]
        if None in ends or ends[0].Name == ends[1].Name:
            continue

        links.append((j, ends, [world.inverse() * at for at in joint_facing.frames(j)]))
    went = dict((o.Name, App.Placement()) for o in joints.grounded_parts(assembly))
    moved = []
    while True:
        reach = [link for link in links if (link[1][0].Name in went) != (link[1][1].Name in went)]
        if not reach:
            return moved
        j, ends, at = min(reach, key=lambda link: link[0].JointType not in ASKS)
        held = 0 if ends[0].Name in went else 1
        carried = went[ends[held].Name]
        fixed, own = carried * at[held], carried * at[1 - held]
        step = _onto(fixed, own, *ASKS[j.JointType], joint_facing.known(j)) * carried if j.JointType in ASKS else carried
        part = ends[1 - held]
        went[part.Name] = step
        if not step.isIdentity(1e-9):
            part.Placement = step * part.Placement
            moved.append(part.Label)


def _onto(fixed, own, place, turn, facing=""):
    way = fixed.Rotation.multVec(Z)
    if facing and turn:
        from hybriddesign.ops import joint_facing
        fixed = fixed * App.Placement(App.Vector(), joint_facing.WAYS[facing])
        way = fixed.Rotation.multVec(Z)
        if turn == "z" and way.dot(own.Rotation.multVec(Z)) < -1 + 1e-12:
            turned = App.Rotation(own.Rotation.multVec(App.Vector(1, 0, 0)), 180)
            own = App.Placement(own.Base, turned * own.Rotation)
            return _onto(fixed, own, place, turn) * App.Placement(own.Base, turned) * App.Placement(own.Base, App.Rotation()).inverse()
    elif way.dot(own.Rotation.multVec(Z)) < -1e-9 and turn:
        way = way.negative()
        fixed = fixed * TURNED_OVER
    if turn == "all":
        rotation = fixed.Rotation * own.Rotation.inverted()
    elif turn == "z":
        rotation = App.Rotation(own.Rotation.multVec(Z), way)
    else:
        rotation = App.Rotation()
    gap = fixed.Base - own.Base
    if place == "axis":
        gap = gap - way * gap.dot(way)
    elif place == "plane":
        gap = way * gap.dot(way)
    return App.Placement(own.Base + gap, rotation) * App.Placement(own.Base, App.Rotation()).inverse()
