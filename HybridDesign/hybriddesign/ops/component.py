# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""New components and bodies, and their moves from one parent to another, on top of App::Part and PartDesign::Body."""
import FreeCAD as App

from hybriddesign import HDError, log, warn
from hybriddesign.ops import absorbed, context, joint_chains, move, refs, riding
from hybriddesign.ops.broken import newly_stuck
from hybriddesign.ops import joints as joint_ops

TOL = 1e-6


JOINT_POLICIES = ("refuse", "retarget", "release", "ignore")


def local_keeping_world(parent_global, world):
    return App.Placement(parent_global).inverse().multiply(App.Placement(world))


def offset_keeping_world(offset, world_now, wanted):
    return App.Placement(offset).multiply(App.Placement(world_now).inverse()).multiply(App.Placement(wanted))


def placement_expressions(obj):
    out = []
    for entry in getattr(obj, "ExpressionEngine", None) or []:
        try:
            path, expr = entry[0], entry[1]
        except (TypeError, IndexError):
            continue
        if str(path).lstrip(".").split(".")[0] in ("Placement", "LinkPlacement"):
            out.append((str(path), str(expr)))
    return out


def new_component(doc, name=None, parent=None, with_body=True, from_bodies=None, activate=True):
    container = parent if parent is not None else context.active_component(doc)
    if not context.is_container(container):
        raise HDError("Components can only be created inside a component or the root assembly")
    if from_bodies:
        for b in from_bodies:
            if not context.is_body(b):
                raise HDError("%s is not a body" % b.Label)
        parts, moved = [], []
        try:
            for b in from_bodies:
                label = name or context.next_label(doc, "Component")
                part = container.newObject(context.PART_TYPE, "Component")
                part.Label = label
                parts.append(part)
                old = context.parent_container(b)
                reparent(b, part, keep_position=True)
                moved.append((b, old))
        except Exception:
            for b, old in reversed(moved):
                if old is None:
                    continue
                try:
                    reparent(b, old, keep_position=True, joints="ignore")
                except Exception as exc:
                    log("could not put %s back into %s: %s" % (b.Label, old.Label, exc))
            for part in reversed(parts):
                try:
                    doc.removeObject(part.Name)
                except Exception as exc:
                    log("could not remove %s: %s" % (part.Name, exc))
            doc.recompute()
            raise
        doc.recompute()
        if activate and parts:
            context.set_active_component(parts[-1])
        return parts, None
    label = name or context.next_label(doc, "Component")
    part = container.newObject(context.PART_TYPE, "Component")
    part.Label = label
    if activate:
        context.set_active_component(part)
    body = None
    if with_body:
        body = context.new_body(doc, component=part)
        if not activate:
            context.set_active_body(None)
    return part, body


def new_body(doc, name=None, parent=None):
    return context.new_body(doc, component=parent, name=name)


def activate(obj):
    if context.is_body(obj):
        context.set_active_body(obj)
    elif context.is_container(obj):
        context.set_active_component(obj)
        context.set_active_body(None) if False else None
    else:
        raise HDError("%s is neither a component nor a body" % obj.Label)


def container_chain(obj):
    out = []
    seen = set()
    node = obj
    while node is not None and getattr(node, "Name", None) not in seen:
        out.append(node)
        seen.add(node.Name)
        node = context.parent_container(node)
    return out


def _index(chain, obj):
    if obj is None:
        return None
    for i, node in enumerate(chain):
        if node is obj or node.Name == obj.Name:
            return i
    return None


def _inside(container, obj):
    if container is None or obj is None:
        return False
    return _index(container_chain(obj), container) is not None


def _assembly_of(obj):
    return context.nearest_assembly(obj)


def _assemblies_of(obj):
    return context.enclosing_assemblies(obj)


def _solve_order(*objs):
    found = {}
    for o in objs:
        for asm in _assemblies_of(o):
            found.setdefault(asm.Name, asm)
    return sorted(found.values(), key=lambda a: -len(container_chain(a)))


def _solve(assemblies):
    for asm in assemblies:
        if _alive(asm):
            try:
                with riding.following(asm.Document):
                    joint_chains.solve(asm)
            except Exception as exc:
                log("solve() of %s failed: %s" % (asm.Name, exc))


def top_component(obj, assembly=None):
    asm = assembly if assembly is not None else _assembly_of(obj)
    if asm is None:
        return None
    chain = container_chain(obj)
    idx = _index(chain, asm)
    if idx is None or idx == 0:
        return None
    return chain[idx - 1]


def _joint_group(asm):
    return context.find_joint_group(asm) if asm is not None else None


def split_path(root_obj, sub):
    doc = root_obj.Document
    objs = [root_obj]
    names = [n for n in str(sub).split(".")]
    for i, n in enumerate(names):
        if not n:
            continue
        o = doc.getObject(n) if objs[-1].TypeId not in context.LINK_TYPES else None
        if o is None:
            return objs, ".".join(x for x in names[i:] if x)
        objs.append(o)
    return objs, ""


def _reference_objects(joint):
    out = []
    for attr in ("Reference1", "Reference2"):
        ref = getattr(joint, attr, None)
        if not ref or ref[0] is None:
            continue
        subs = list(ref[1]) if len(ref) > 1 and ref[1] else [""]
        for sub in subs:
            objs, element = split_path(ref[0], sub)
            out.extend(objs)

            last = objs[-1]
            if element and getattr(last, "TypeId", "") == "PartDesign::Body":
                tip = getattr(last, "Tip", None)
                if tip is not None:
                    out.append(tip)
    return out


def joints_of(obj):
    out = []
    for asm in _assemblies_of(obj):
        group = _joint_group(asm)
        if group is None:
            continue
        for j in group.Group:
            ground = getattr(j, "ObjectToGround", None)
            if ground is not None:
                if _inside(obj, ground):
                    out.append(j)
                continue
            if not hasattr(j, "JointType"):
                continue
            for o in _reference_objects(j):
                if _inside(obj, o):
                    out.append(j)
                    break
    return out


def _chain_after(obj, comp, new_parent):
    chain = container_chain(obj)
    if new_parent is None:
        return chain
    idx = _index(chain, comp)
    if idx is None:
        return chain
    return chain[:idx + 1] + container_chain(new_parent)


def reference_from_chain(chain, asm, elements):
    idx = _index(chain, asm)
    if idx is None or idx == 0:
        return None
    top = chain[idx - 1]
    inner = list(reversed(chain[:idx - 1]))
    prefix = "".join(o.Name + "." for o in inner)
    return [top, [prefix + e for e in elements]]


def _same_reference(ref, other):
    if ref is None or other is None:
        return ref is other
    return ref[0].Name == other[0].Name and list(ref[1]) == list(other[1])


def owner_assembly(joint, fallback=None):
    return _assembly_of(joint) or fallback


def _ends_after(joint, comp, new_parent):
    out = {}
    for attr in ("Reference1", "Reference2"):
        ref = getattr(joint, attr, None)
        if ref and ref[0] is not None:
            named = [split_path(ref[0], sub) for sub in (ref[1] if len(ref) > 1 and ref[1] else [""])]
            out[attr] = [(_chain_after(objs[-1], comp, new_parent), element) for objs, element in named]
    return out


def _references_in(ends, asm):
    out = {}
    for attr, halves in ends.items():
        rebuilt = [reference_from_chain(chain, asm, [element]) for chain, element in halves]
        if None in rebuilt or any(r[0].Name != rebuilt[0][0].Name for r in rebuilt):
            return None
        out[attr] = [rebuilt[0][0], [r[1][0] for r in rebuilt]]
    return out if len(set(ref[0].Name for ref in out.values())) == 2 else None


def _home_after(ends):
    chains = [chain for halves in ends.values() for chain, _element in halves]
    for asm in chains[0] if len(ends) == 2 else ():
        if context.is_assembly(asm) and all(_index(chain, asm) for chain in chains):
            wanted = _references_in(ends, asm)
            if wanted is not None:
                return asm, wanted
    return None, None


def joints_keep(comp, new_parent):
    if not context.is_assembly(new_parent if new_parent is not None else context.parent_container(comp)):
        return False
    for j in joints_of(comp):
        if getattr(j, "ObjectToGround", None) is not None:
            continue
        _home, there = _home_after(_ends_after(j, comp, new_parent))
        if there is None or all(ref[0].Name != comp.Name for ref in there.values()):
            return False
    return True


def joint_changes(asm, comp, new_parent):
    changes, broken = [], []
    for j in joints_of(comp):
        owner = owner_assembly(j, asm)
        if owner is None:
            continue
        ground = getattr(j, "ObjectToGround", None)
        if ground is not None:
            new_top = reference_from_chain(_chain_after(ground, comp, new_parent), owner, [])
            if new_top is None:
                changes.append((j, {"ObjectToGround": None}, owner))
            elif new_top[0].Name != ground.Name:
                changes.append((j, {"ObjectToGround": new_top[0]}, owner))
            continue
        home, there = _home_after(_ends_after(j, comp, new_parent))
        if home is not None and home.Name != owner.Name:
            changes.append((j, there, home))
            continue
        wanted, lost = {}, False
        for attr in ("Reference1", "Reference2"):
            ref = getattr(j, attr, None)
            if not ref or ref[0] is None:
                continue

            top, new_subs = None, []
            for sub in (list(ref[1]) if len(ref) > 1 and ref[1] else [""]):
                objs, element = split_path(ref[0], sub)
                if not _inside(comp, objs[-1]):
                    top, new_subs = None, []
                    break
                rebuilt = reference_from_chain(_chain_after(objs[-1], comp, new_parent), owner, [element])
                if rebuilt is None or (top is not None and rebuilt[0].Name != top.Name):
                    top, new_subs = None, []
                    lost = lost or rebuilt is None
                    break
                top = rebuilt[0]
                new_subs.append(rebuilt[1][0])
            new_ref = [top, new_subs] if top is not None else None
            if new_ref is not None and not _same_reference(ref, new_ref):
                wanted[attr] = new_ref
        if lost:
            broken.append(j)
        elif wanted:
            changes.append((j, wanted, owner))
    return changes, broken


def _binders_concerned(comp):
    doc = comp.Document
    out = []
    for b in doc.Objects:
        if not refs.is_auto_binder(b) or refs.is_static(b):
            continue
        body = refs.host_body(b)
        if body is not None and _inside(comp, body):
            out.append(b)
            continue
        target, _subs = refs.target_of(b)
        if target is not None and _inside(comp, target):
            out.append(b)
    return out


def _rebind_binders(comp, undo):
    for b in _binders_concerned(comp):
        snapshot = (b, refs.state_of(b))
        if refs.rebind(b):
            undo["binders"].append(snapshot)
            log("rebound %s: %s" % (b.Label, [(o.Name, list(s)) for o, s in b.Support]))


def _same_placement(a, b, tol=TOL):
    if (a.Base - b.Base).Length > tol:
        return False
    qa, qb = a.Rotation.Q, b.Rotation.Q
    direct = max(abs(qa[i] - qb[i]) for i in range(4))
    flipped = max(abs(qa[i] + qb[i]) for i in range(4))
    return min(direct, flipped) <= tol


def _stuck(doc):
    return set(o.Name for o in doc.Objects
               if "Touched" in o.State or "Invalid" in o.State or "Error" in o.State)


def _placement_snapshot(comp, assemblies):
    objs = [comp]
    for asm in assemblies:
        for o in (getattr(asm, "Group", []) or []):
            if hasattr(o, "Placement") and _index(objs, o) is None:
                objs.append(o)
    return [(o, App.Placement(o.Placement)) for o in objs]


def _held_components(affected):
    out = {}
    for j in affected:
        ground = getattr(j, "ObjectToGround", None)
        if ground is not None:
            out.setdefault(ground.Name, ground)
        for attr in ("Reference1", "Reference2"):
            ref = getattr(j, attr, None)
            if ref and ref[0] is not None:
                out.setdefault(ref[0].Name, ref[0])
    return list(out.values())


def _world_snapshot(objs):
    return [(o, move.global_placement(o)) for o in objs]


def _collateral(snapshot, skip):
    out = []
    for obj, plc in snapshot:
        if obj.Name == skip or not _alive(obj):
            continue
        now = move.global_placement(obj)
        if not _same_placement(now, plc):
            out.append((obj, (now.Base - plc.Base).Length))
    return sorted(out, key=lambda pair: -pair[1])


def _move_into(comp, parent):
    old = context.parent_container(comp)
    if old is not None and old is not parent:
        try:
            old.removeObject(comp)
        except Exception as exc:
            raise HDError("%s could not be taken out of %s: %s" % (comp.Label, old.Label, exc))
    parent.addObject(comp)


def _validate(comp, new_parent, policy):
    if policy not in JOINT_POLICIES:
        raise HDError("Unknown joint policy %r" % (policy,),
                      "One of: %s" % ", ".join(JOINT_POLICIES))
    if comp is None or not hasattr(comp, "TypeId"):
        raise HDError("Re-parenting needs a component or a body")
    if comp.TypeId != context.PART_TYPE and not context.is_body(comp) and comp.TypeId not in context.LINK_TYPES:
        raise HDError("%s cannot be re-parented" % getattr(comp, "Label", comp),
                      "Only a component (App::Part), a copy of one or a body can be moved into another container")
    if new_parent is None or not context.is_container(new_parent):
        raise HDError("%s is not a container" % getattr(new_parent, "Label", new_parent),
                      "Drop the component into another component or into the root assembly")
    if comp.Document is not new_parent.Document:
        raise HDError("%s and %s live in different documents" % (comp.Label, new_parent.Label),
                      "Use Insert Derive to bring geometry across documents")
    absorbed.refuse_used_up(comp)
    shown = comp.getLinkedObject(True) if comp.TypeId in context.LINK_TYPES else None
    if shown is not None and shown is not comp and _inside(shown, new_parent):
        raise HDError("%s is a copy of %s and cannot be moved into it" % (comp.Label, shown.Label),
                      "Pick another component, or Make Independent first")
    if new_parent is comp or _inside(comp, new_parent):
        raise HDError("%s cannot be moved into itself" % comp.Label,
                      "%s is already inside %s" % (new_parent.Label, comp.Label))
    if context.parent_container(comp) is new_parent:
        raise HDError("%s already sits in %s" % (comp.Label, new_parent.Label),
                      "Pick a different parent")
    return comp.Document


def transform_to_component(body, parent=None, name=None, activate=True):
    if not context.is_body(body):
        raise HDError("%s is not a body" % getattr(body, "Label", body),
                      "Select a body in the tree, or a face of one")
    doc = body.Document
    if parent is not None and not context.is_container(parent):
        raise HDError("%s is not a component" % getattr(parent, "Label", parent),
                      "Pick a component (App::Part) or an assembly")
    absorbed.refuse_used_up(body)
    here = context.parent_container(body)
    if here is not None and not context.is_assembly(here) and _only_body_of(body, here):
        raise HDError("%s is already the body of the component %s" % (body.Label, here.Label),
                      "Use Move to Component to put %s somewhere else" % here.Label)

    if parent is not None:
        container = parent
    elif here is not None:
        container = here
    else:
        container = context.ensure_main_assembly(doc)
    was = body.Label
    wanted = name or was
    if was == wanted:
        body.Label = context.next_label(doc, "Body")
    try:
        parts, _ = new_component(doc, name=wanted, parent=container,
                                 from_bodies=[body], activate=activate)
    except Exception:
        body.Label = was
        raise
    part = parts[0]
    log("transformed %s into component %s inside %s" % (body.Label, part.Label, container.Label))
    return part


def _only_body_of(container, parent=None):
    parent = parent if parent is not None else context.parent_container(container)
    if parent is None:
        return False
    kept = [o for o in (getattr(parent, "Group", []) or [])
            if o.TypeId not in (context.ORIGIN_TYPE, context.JOINT_GROUP_TYPE)]
    return len(kept) == 1 and kept[0] is container


def is_empty_container(obj):
    if not context.is_container(obj):
        return False
    return not [o for o in (getattr(obj, "Group", []) or [])
                if o.TypeId not in (context.ORIGIN_TYPE, context.JOINT_GROUP_TYPE)]


def reparent(comp, new_parent, *, keep_position=True, joints="refuse", name=None):
    doc = _validate(comp, new_parent, joints)
    old_parent = context.parent_container(comp)
    assemblies = _solve_order(new_parent, comp)
    asm = _assembly_of(new_parent) or _assembly_of(comp)
    old_local = App.Placement(comp.Placement)
    old_global = move.global_placement(comp)
    old_label = comp.Label
    affected = joints_of(comp)
    changes, unfixable = joint_changes(asm, comp, new_parent) if asm is not None else ([], [])
    held = _world_snapshot(_held_components(affected))

    owners = dict((j.Name, owner_assembly(j, asm)) for j in affected)
    nested_after = any(o is None or new_parent.Name != o.Name for o in owners.values())

    if affected and joints == "refuse" and (nested_after or changes or unfixable):
        labels = ", ".join(j.Label for j in affected)
        if nested_after:
            reason = "the assembly solver only moves components that sit directly in the assembly"
        else:
            reason = "their references still spell out the place %s is leaving" % comp.Label
        raise HDError("%s is held by %s: %s" % (comp.Label, labels, reason),
                      "Move it with joints='retarget' to point %s at the new direct child of the "
                      "assembly, with joints='release' to suppress them, or delete them first"
                      % ("them" if len(affected) > 1 else labels))
    if unfixable and joints == "retarget":
        labels = ", ".join(j.Label for j in unfixable)
        raise HDError("%s cannot be re-targeted: %s could no longer name %s from %s"
                      % (comp.Label, labels, comp.Label,
                         ", ".join(sorted(set(getattr(owners.get(j.Name), "Label", "?")
                                              for j in unfixable)))),
                      "No assembly would hold both parts of %s any more. Suppress the joints, or delete them first"
                      % labels)

    undo = {
        "parent": old_parent,
        "placements": _placement_snapshot(comp, assemblies),
        "joints": [(j, dict((a, list(getattr(j, a)) if a != "ObjectToGround" else getattr(j, a))
                            for a in ("Reference1", "Reference2", "ObjectToGround") if hasattr(j, a)))
                   for j in affected],
        "suppressed": [(j, j.Suppressed) for j in affected if hasattr(j, "Suppressed")],
        "binders": [],
        "grounds": [],
    }
    stuck_before = _stuck(doc)
    wanted_global = App.Placement(old_global)

    try:
        _move_into(comp, new_parent)
        if keep_position:
            comp.Placement = local_keeping_world(move.global_placement(new_parent), old_global)
        else:
            wanted_global = move.global_placement(new_parent).multiply(old_local)
        if joints == "retarget":
            apply_joint_changes(changes, comp, undo)
        elif joints == "release":
            _release_joints(affected, comp, undo)

        _rebind_binders(comp, undo)
        doc.recompute()
        after = _solve_order(comp, new_parent, old_parent)
        if after:
            _solve(after)
            doc.recompute()
        new_stuck = newly_stuck(doc, _stuck(doc), stuck_before)
        if new_stuck:
            raise HDError("%s could not be moved into %s: %s cannot be recomputed there"
                          % (old_label, new_parent.Label, ", ".join(sorted(new_stuck))),
                          "A reference between the two components would become circular; "
                          "clean the references first (Clean References) or move a body instead")
        if not _same_placement(move.global_placement(comp), wanted_global):
            names = ", ".join(j.Label for j in affected)
            raise HDError("%s did not stay where it was put: the assembly solver moved it%s"
                          % (old_label, (" (%s)" % names) if names else ""),
                          "Move it with joints='retarget' or joints='release'" if names
                          else "Check the joints of the assembly")
        drifted = _collateral(held, comp.Name)
        if drifted:
            names = ", ".join(j.Label for j in affected)
            raise HDError("%s did not move alone: the assembly solver moved %s"
                          % (old_label, ", ".join("%s by %.3f mm" % (o.Label, d) for o, d in drifted)),
                          "%s holds it in the assembly %s is leaving; move %s with joints='release', "
                          "or re-target %s by hand first" % (names or "A joint", old_label, old_label,
                                                             names or "the joint"))
    except Exception:
        _rollback(doc, comp, assemblies, undo)
        raise
    if name:
        comp.Label = name
    log("re-parented %s into %s (world %s, joints=%s)"
        % (comp.Label, new_parent.Label,
           tuple(round(v, 3) for v in move.global_placement(comp).Base), joints))
    return comp


def apply_joint_changes(changes, comp, undo=None, *, confirmed=False):
    if undo is None:
        undo = {}
    undo.setdefault("grounds", [])
    undo.setdefault("homes", [])
    report = log if confirmed else warn
    for j, wanted, owner in changes:
        if "ObjectToGround" in wanted:
            new_top = wanted["ObjectToGround"]
            if new_top is None:
                undo["grounds"].append((j.ObjectToGround, j.Label, owner))
                log("removed %s: %s has left %s" % (j.Label, comp.Label, owner.Label))
                j.Document.removeObject(j.Name)
                continue
            if _already_grounded(j, new_top, owner):
                undo["grounds"].append((j.ObjectToGround, j.Label, owner))
                report("removed %s: %s is grounded already, and %s is now inside it"
                     % (j.Label, new_top.Label, comp.Label))
                j.Document.removeObject(j.Name)
                continue
        was = owner_assembly(j)
        if was is not None and was.Name != owner.Name:
            undo["homes"].append((j, _joint_group(was)))
            context.joint_group(owner).addObject(j)
        for attr, value in wanted.items():
            setattr(j, attr, value)
        if was is not None and was.Name != owner.Name:
            log("%s is a joint of %s now, where both of its parts are" % (j.Label, owner.Label))
        elif "ObjectToGround" in wanted:
            report("%s now grounds %s in %s: %s sits inside it and cannot be grounded on its own any more"
                 % (j.Label, wanted["ObjectToGround"].Label, owner.Label, comp.Label))
        elif all(v[0].Name == comp.Name for v in wanted.values()):
            log("%s holds %s itself" % (j.Label, comp.Label))
        else:
            tops = sorted(set(v[0].Label for v in wanted.values()))
            report("%s now holds %s, not %s alone: everything inside it moves together"
                 % (j.Label, ", ".join(tops), comp.Label))


def _already_grounded(joint, obj, owner=None):
    group = _joint_group(owner or owner_assembly(joint, _assembly_of(obj)))
    for other in getattr(group, "Group", []) or []:
        if other.Name == joint.Name:
            continue
        ground = getattr(other, "ObjectToGround", None)
        if ground is not None and ground.Name == obj.Name:
            return True
    return False


def _release_joints(affected, comp, undo):
    doc = comp.Document
    released, dropped = [], []
    for j in affected:
        if hasattr(j, "Suppressed"):
            if not j.Suppressed:
                j.Suppressed = True
            released.append(j.Label)
        elif getattr(j, "ObjectToGround", None) is not None:
            undo["grounds"].append((j.ObjectToGround, j.Label, _assembly_of(j)))
            dropped.append(j.Label)
            doc.removeObject(j.Name)
    if released:
        warn("suppressed %s to move %s; the joint(s) stay suppressed" % (", ".join(released), comp.Label))
    if dropped:
        warn("removed %s: a grounded joint cannot be suppressed" % ", ".join(dropped))


def _alive(obj):
    try:
        return obj is not None and obj.Name is not None and obj.Document is not None
    except Exception:
        return False


def _rollback(doc, comp, assemblies, undo):
    for b, state in undo["binders"]:
        if not _alive(b):
            continue
        try:
            refs.put_state(b, state)
        except Exception as exc:
            log("could not restore the reference of %s: %s" % (b.Name, exc))
    for j, group in undo.get("homes", ()):
        if _alive(j) and _alive(group):
            group.addObject(j)
    for j, values in undo["joints"]:
        if not _alive(j):
            continue
        for attr, value in values.items():
            try:
                setattr(j, attr, value)
            except Exception as exc:
                log("could not restore %s.%s: %s" % (j.Name, attr, exc))
    for j, was in undo["suppressed"]:
        if not _alive(j):
            continue
        try:
            j.Suppressed = was
        except Exception as exc:
            log("could not restore %s.Suppressed: %s" % (j.Name, exc))
    if undo["parent"] is not None and context.parent_container(comp) is not undo["parent"]:
        try:
            _move_into(comp, undo["parent"])
        except Exception as exc:
            log("could not move %s back into %s: %s" % (comp.Label, undo["parent"].Label, exc))
    for obj, plc in undo["placements"]:
        if _alive(obj):
            obj.Placement = plc

    for obj, label, owner in undo["grounds"]:
        if not _alive(obj) or joint_ops.grounded_joint_of(obj) is not None:
            continue
        try:
            g = joint_ops.ground(obj, assembly=owner if _alive(owner) else None)
            if g is not None:
                g.Label = label
        except Exception as exc:
            log("could not re-ground %s: %s" % (obj.Label, exc))
    doc.recompute()
    _solve(assemblies)
    for obj, plc in undo["placements"]:
        if _alive(obj):
            obj.Placement = plc
    doc.recompute()
