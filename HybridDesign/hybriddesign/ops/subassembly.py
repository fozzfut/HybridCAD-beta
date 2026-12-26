# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Create Sub-assembly: nested Assembly::AssemblyObject, and what it costs."""
import FreeCAD as App

from hybriddesign import HDError, log, warn
from hybriddesign.ops import component, context, joint_chains, move, refs, riding
from hybriddesign.ops.broken import newly_stuck
from hybriddesign.ops import joints as joint_ops

TOL = 1e-6


JOINT_POLICIES = ("retarget", "refuse", "release")


LABEL_PREFIX = "Assembly"


def can_be_part(obj):
    if obj is None or not hasattr(obj, "TypeId"):
        return False
    if obj.TypeId in (context.PART_TYPE, context.ASSEMBLY_TYPE) or context.is_body(obj):
        return True
    if obj.TypeId in context.LINK_TYPES:
        return True
    try:
        return bool(obj.isDerivedFrom("Part::Feature"))
    except Exception:
        return False


def _alive(obj):
    try:
        return obj is not None and obj.Name is not None and obj.Document is not None
    except Exception:
        return False


def _is(a, b):
    return a is not None and b is not None and getattr(a, "Name", None) == getattr(b, "Name", None)


def _joints(assembly):
    jg = context.find_joint_group(assembly)
    return list(jg.Group) if jg is not None else []


def _ground_target(joint):
    return getattr(joint, "ObjectToGround", None)


def _suppressed(joint):
    return bool(getattr(joint, "Suppressed", False))


def _refs_of(joint):
    out = []
    for attr in ("Reference1", "Reference2"):
        ref = getattr(joint, attr, None)
        if ref and ref[0] is not None:
            out.append((attr, ref[0], list(ref[1]) if len(ref) > 1 and ref[1] else []))
    return out


def _path_objects(comp, sub):
    return component.split_path(comp, sub)[0]


def _unresolved(comp, subs):
    for sub in (subs or [""]):
        node = comp
        for o in _path_objects(comp, sub)[1:]:
            parent = context.parent_container(o)
            if not _is(parent, node):
                return o, parent
            node = o
    return None, None


def _reference_faults(assembly, joint):
    out = []
    target = _ground_target(joint)
    if target is not None:
        parent = context.parent_container(target)
        if not _is(parent, assembly):
            out.append((target, parent))
        return out
    if not hasattr(joint, "JointType"):
        return out
    for _attr, comp, subs in _refs_of(joint):
        parent = context.parent_container(comp)
        if not _is(parent, assembly):
            out.append((comp, parent))
            continue
        bad, where = _unresolved(comp, subs)
        if bad is not None:
            out.append((bad, where))
    return out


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


def _own_transaction(doc, name, wanted):
    if not wanted or doc.HasPendingTransaction:
        return False
    doc.openTransaction(name)
    return True


def is_assembly(obj):
    return context.is_assembly(obj)


def is_subassembly(obj):
    return is_assembly(obj) and context.parent_container(obj) is not None


def assemblies_in(doc):
    found = [o for o in doc.Objects if is_assembly(o)]
    found.sort(key=lambda o: len(component.container_chain(o)))
    return found


def nearest_assembly(obj):
    return context.nearest_assembly(obj)


def inner_assemblies(assembly):
    found = []

    def walk(container, depth):
        for o in getattr(container, "Group", []):
            if context.is_container(o):
                if is_assembly(o):
                    found.append((depth, o))
                walk(o, depth + 1)

    walk(assembly, 1)
    found.sort(key=lambda pair: -pair[0])
    return [o for _, o in found]


def grounded_components(assembly):
    out = []
    for j in _joints(assembly):
        target = _ground_target(j)
        if target is not None and _is(context.parent_container(target), assembly):
            out.append(target)
    return out


def detached_joints(assembly):
    out = []
    for j in _joints(assembly):
        if _suppressed(j):
            continue
        for obj, where in _reference_faults(assembly, j):
            out.append((j, obj, where))
    return out


def self_referential_joints(assembly):
    out = []
    for j in _joints(assembly):
        if _suppressed(j) or _ground_target(j) is not None or not hasattr(j, "JointType"):
            continue
        pairs = _refs_of(j)
        if len(pairs) == 2 and _is(pairs[0][1], pairs[1][1]):
            out.append(j)
    return out


def _refuse_bad_parent(container):
    if container is None or not hasattr(container, "TypeId"):
        raise HDError("A sub-assembly needs a component or an assembly to live in",
                      "Activate a component or the root assembly first")
    if context.is_body(container):
        raise HDError("%s is a body: it cannot hold a sub-assembly" % container.Label,
                      "Activate the component that holds the body, or the root assembly")
    if context.is_type(container, context.JOINT_GROUP_TYPE):
        raise HDError("%s is the joints group: it cannot hold a sub-assembly" % container.Label,
                      "Pick the assembly itself, not its Joints group")
    if not context.is_container(container):
        raise HDError("%s cannot hold a sub-assembly" % container.Label,
                      "Only a component (App::Part) or an assembly can")


def _create_subassembly(doc, container, name, activate):
    _refuse_bad_parent(container)
    label = name or context.next_label(doc, LABEL_PREFIX)
    sub = container.newObject(context.ASSEMBLY_TYPE, "Assembly")
    sub.Label = label
    sub.Type = "Assembly"
    context.joint_group(sub)
    if activate:
        context.set_active_component(sub)
    return sub


def new_subassembly(doc, *, parent=None, name=None, activate=True, transaction=True):
    if parent is not None:
        _refuse_bad_parent(parent)
    owns = _own_transaction(doc, "New Sub-assembly", transaction)
    sub = None
    try:
        container = parent if parent is not None else context.active_component(doc)
        _refuse_bad_parent(container)
        sub = _create_subassembly(doc, container, name, activate)
        doc.recompute()
    except Exception:
        if _alive(sub):
            jg = context.find_joint_group(sub)
            if jg is not None:
                doc.removeObject(jg.Name)
            doc.removeObject(sub.Name)
        if owns:
            doc.abortTransaction()
        raise
    if owns:
        doc.commitTransaction()
    log("new sub-assembly %s in %s" % (sub.Label, container.Label))
    return sub


def _validate_conversion(components, parent, policy):
    if policy not in JOINT_POLICIES:
        raise HDError("Unknown joint policy %r" % (policy,),
                      "One of: %s" % ", ".join(JOINT_POLICIES))
    comps = list(components or [])
    if not comps:
        raise HDError("Nothing to move into a sub-assembly",
                      "Select the components to group into one sub-assembly")
    seen = set()
    for c in comps:
        if c is None or not hasattr(c, "TypeId"):
            raise HDError("Only document objects can be moved into a sub-assembly")
        if not can_be_part(c):
            raise HDError("%s cannot be moved into a sub-assembly" % c.Label,
                          "Only components (App::Part), bodies, links to parts, solids and sub-assemblies "
                          "can be grouped")
        if c.Name in seen:
            raise HDError("%s was selected twice" % c.Label)
        seen.add(c.Name)
    hosts = [context.parent_container(c) for c in comps]
    if any(h is None for h in hosts):
        loose = [c.Label for c, h in zip(comps, hosts) if h is None]
        raise HDError("%s is not inside a component or an assembly" % ", ".join(loose),
                      "Move it into the assembly first")
    if len(set(h.Name for h in hosts)) > 1:
        raise HDError("%s do not share one parent" % ", ".join(c.Label for c in comps),
                      "Select components that sit in the same component or assembly")
    host = hosts[0]
    if parent is not None and not _is(parent, host):
        raise HDError("%s does not hold %s" % (parent.Label, ", ".join(c.Label for c in comps)),
                      "Leave parent out: the sub-assembly is created where the components already are")
    _refuse_bad_parent(host)
    order = [o.Name for o in getattr(host, "Group", [])]
    comps.sort(key=lambda c: order.index(c.Name) if c.Name in order else len(order))
    return comps, host


def staying(comps):
    names = set(c.Name for c in comps)

    def held_outside(comp):
        return sum(1 for j in component.joints_of(comp) if hasattr(j, "JointType")
                   and any(other.Name not in names for _attr, other, _subs in _refs_of(j)))
    return max(comps, key=held_outside)


def keep_anchored(assembly):
    if grounded_components(assembly):
        return None
    joined = [c for c in joint_ops.components(assembly)
              if any(context.parent_container(j) is assembly for j in component.joints_of(c))]
    if not joined:
        return None
    part = staying(joined)
    joint_ops.ground(part, assembly=assembly)
    log("%s is grounded in %s: the part that was has left it" % (part.Label, assembly.Label))
    return part


def _reaching_joints(comps, outers):
    keep = set(a.Name for a in outers)
    found = set()
    for c in comps:
        for j in component.joints_of(c):
            owner = context.nearest_assembly(j)
            if owner is not None and owner.Name in keep:
                found.add(j.Name)
    return found


def _classify_joints(assembly, reaching, moved, host):
    inside, crossing, grounds = [], [], []
    for j in _joints(assembly):
        if j.Name not in reaching:
            continue
        target = _ground_target(j)
        if target is not None:
            if target.Name in moved:
                grounds.append(j)
            continue
        if not hasattr(j, "JointType"):
            continue
        pairs = _refs_of(j)
        if not pairs:
            continue
        if _is(assembly, host) and all(c.Name in moved for _attr, c, _s in pairs):
            inside.append(j)
        else:
            crossing.append(j)
    return inside, crossing, grounds


def _move_to_group(group, obj):
    group.addObject(obj)


def _retarget_joints(crossing, comps):
    wanted = set(j.Name for _asm, j in crossing)
    if not wanted:
        return
    owners = dict((j.Name, asm) for asm, j in crossing)
    for c in comps:
        changes, broken = component.joint_changes(context.nearest_assembly(c), c, None)
        lost = [j for j in broken if j.Name in wanted]
        if lost:
            raise HDError("%s cannot be retargeted: it could no longer name %s from %s"
                          % (", ".join(sorted(set(j.Label for j in lost))), c.Label,
                             ", ".join(sorted(set(getattr(owners.get(j.Name), "Label", "?")
                                                  for j in lost)))),
                          "Delete the joint and create it again inside the sub-assembly")

        todo = [(j, wants, owner) for j, wants, owner in changes
                if j.Name in wanted and "ObjectToGround" not in wants]
        if todo:
            component.apply_joint_changes(todo, c, confirmed=True)


def _release_joints(crossing, comps):
    _retarget_joints(crossing, comps)
    released = []
    for asm, j in crossing:
        faults = _reference_faults(asm, j)
        if faults:
            raise HDError("%s cannot be suppressed safely: it still names %s, which now sits in %s"
                          % (j.Label, ", ".join(o.Label for o, _p in faults),
                             ", ".join((p.Label if p is not None else "the document")
                                       for _o, p in faults)),
                          "Delete %s first. Suppressing it as it stands leaves a reference naming the "
                          "place the part has left, which moves the part by the sub-assembly's "
                          "placement the moment the checkbox is cleared again" % j.Label)
        if hasattr(j, "Suppressed"):
            if not j.Suppressed:
                j.Suppressed = True
            released.append(j.Label)
    if released:
        warn("suppressed %s: they crossed the new sub-assembly boundary. Their references were "
             "re-pointed at the sub-assembly first, so switching one back on in the tree solves it"
             % ", ".join(released))


def _preserve_parent_anchor(sub, outer, had_ground, undo):
    if outer is not None and had_ground and not grounded_components(outer):
        top = component.top_component(sub, outer) or sub
        g = joint_ops.ground(top, assembly=outer)
        if g is not None:
            undo["created"].append(g)
            log("retained the existing world anchor in %s on %s: its grounded part moved inside"
                % (outer.Label, top.Label))


def _wants_relink(binder):
    body = refs.host_body(binder)
    obj, subs = refs.target_of(binder)
    if body is None or obj is None:
        return False
    try:
        link_obj, _paths = refs.link_for(body, obj, subs)
    except Exception:
        return False
    current = [o.Name for o, _p in (binder.Support or []) if o is not None]
    return link_obj is not None and current != [link_obj.Name]


def _unrepairable_binders(doc):
    return [b for b in refs.all_auto_binders(doc) if refs.blocked_by(b) and _wants_relink(b)]


def _report_references(doc, broken_before, blocked_before, sub):
    named = set()
    for bad in refs.broken_references(doc):
        if bad.binder.Name in broken_before:
            continue
        named.add(bad.binder.Name)
        warn(bad.message)
    for b in _unrepairable_binders(doc):
        if b.Name in blocked_before or b.Name in named:
            continue
        err = refs.reference_error(b)
        host = refs.host_body(b)
        owner = context.component_of(host) if host is not None else None
        warn("%s in %s could not be re-pointed at %s: that would make a circular reference with %s. "
             "It is %.6f mm out now and grows to %s's placement as soon as %s is moved. Freeze that "
             "reference (it then stops following its own source), or move %s into %s as well."
             % (b.Label, host.Label if host is not None else "the document", sub.Label,
                ", ".join(x.Label for x in refs.blocked_by(b)),
                err if err is not None else float("nan"), sub.Label, sub.Label,
                (owner or host or sub).Label, sub.Label))


def _snapshot(doc, comps, host, outers, sub_joints):
    groups = [host]
    for asm in outers:
        jg = context.find_joint_group(asm)
        if jg is not None and not any(_is(jg, g) for g in groups):
            groups.append(jg)
    return {
        "moved": [(c, context.parent_container(c), App.Placement(c.Placement)) for c in comps],
        "globals": [(c, move.global_placement(c)) for c in comps],
        "joints": [(j, dict((a, list(getattr(j, a) or [])) for a in ("Reference1", "Reference2")
                            if getattr(j, a, None)),
                    _joint_group_of(j), _suppressed(j)) for j in sub_joints],
        "groups": [(g, [o.Name for o in g.Group]) for g in groups],

        "binders": [(b, refs.state_of(b))
                    for b in doc.Objects if refs.is_auto_binder(b) and not refs.is_static(b)],
        "created": [],
    }


def _joint_group_of(joint):
    for g in joint.Document.Objects:
        if context.is_type(g, context.JOINT_GROUP_TYPE) and any(_is(o, joint) for o in g.Group):
            return g
    return None


def _rollback(doc, sub, outer, undo):
    for j, values, group, was_suppressed in undo["joints"]:
        if not _alive(j):
            continue
        for attr, value in values.items():
            try:
                setattr(j, attr, value)
            except Exception as exc:
                log("could not restore %s.%s: %s" % (j.Name, attr, exc))
        try:
            j.Suppressed = was_suppressed
        except Exception:
            pass
        if group is not None and _alive(group) and not _is(_joint_group_of(j), group):
            _move_to_group(group, j)
    for obj in undo["created"]:
        if _alive(obj):
            doc.removeObject(obj.Name)
    for c, old_parent, local in reversed(undo["moved"]):
        if not _alive(c):
            continue
        if old_parent is not None and not _is(context.parent_container(c), old_parent):
            old_parent.addObject(c)
        c.Placement = local
    if _alive(sub):
        jg = context.find_joint_group(sub)
        if jg is not None:
            doc.removeObject(jg.Name)
        doc.removeObject(sub.Name)
    for group, names in undo["groups"]:
        if not _alive(group):
            continue
        try:
            group.Group = [doc.getObject(n) for n in names if doc.getObject(n) is not None]
        except Exception as exc:
            log("could not restore the order of %s: %s" % (group.Name, exc))
    for b, state in undo["binders"]:
        if not _alive(b):
            continue
        try:
            refs.put_state(b, state)
        except Exception as exc:
            log("could not restore the reference of %s: %s" % (b.Name, exc))
    doc.recompute()
    if outer is not None and _alive(outer):
        try:
            outer.solve()
        except Exception as exc:
            log("solve() after rollback failed: %s" % exc)
    for c, _old_parent, local in undo["moved"]:
        if _alive(c):
            c.Placement = local
    doc.recompute()


def convert_to_subassembly(components, *, name=None, parent=None, joints="retarget",
                           transaction=True, anchor=False):
    comps, host = _validate_conversion(components, parent, joints)
    doc = host.Document
    outers = context.enclosing_assemblies(host)
    outer = outers[0] if outers else None
    moved = set(c.Name for c in comps)
    reaching = _reaching_joints(comps, outers)
    inside, crossing, grounds = [], [], []
    for asm in outers:
        asm_inside, asm_crossing, asm_grounds = _classify_joints(asm, reaching, moved, host)
        inside.extend(asm_inside)
        crossing.extend((asm, j) for j in asm_crossing)
        grounds.extend(asm_grounds)
    if crossing and joints == "refuse":
        raise HDError("%s cross the new sub-assembly boundary" % ", ".join(j.Label for _a, j in crossing),
                      "Convert with joints='retarget' to point them at the sub-assembly, "
                      "with joints='release' to suppress them, or select the parts they join too")
    had_ground = bool(grounded_components(outer)) if outer is not None else False
    detached_before = set((j.Name, c.Name) for asm in outers for j, c, _p in detached_joints(asm))
    stuck_before = _stuck(doc)
    blocked_before = set(b.Name for b in _unrepairable_binders(doc))
    broken_before = set(bad.binder.Name for bad in refs.broken_references(doc))
    undo = _snapshot(doc, comps, host, outers, inside + [j for _a, j in crossing] + grounds)
    labels = ", ".join(c.Label for c in comps)
    stays = staying(comps) if anchor else None

    owns = _own_transaction(doc, "Convert to Sub-assembly", transaction)
    sub = None
    try:
        sub = _create_subassembly(doc, host, name, activate=False)
        gs = move.global_placement(sub)
        exact = _is(context.parent_container(sub), host) and sub.Placement.isIdentity()
        for c in comps:
            gc = move.global_placement(c)
            local = App.Placement(c.Placement)
            sub.addObject(c)

            c.Placement = local if exact else gs.inverse().multiply(gc)
        sjg = context.joint_group(sub)
        for j in inside + grounds:
            _move_to_group(sjg, j)
        if joints == "retarget":
            _retarget_joints(crossing, comps)
        elif joints == "release":
            _release_joints(crossing, comps)
        _preserve_parent_anchor(sub, outer, had_ground, undo)
        if stays is not None and not grounded_components(sub):
            undo["created"].append(joint_ops.ground(stays, assembly=sub))
        refs.rebind_all(doc)
        doc.recompute()
        joint_chains.solve(sub)
        for asm in outers:
            joint_chains.solve(asm)
        doc.recompute()
        new_stuck = newly_stuck(doc, _stuck(doc), stuck_before)
        if new_stuck:
            raise HDError("%s cannot be recomputed inside %s: %s"
                          % (labels, sub.Label, ", ".join(sorted(new_stuck))),
                          "A reference between the components would become circular; "
                          "clean the references first (Clean References)")
        broken = [(j, c, p) for asm in outers for j, c, p in detached_joints(asm)
                  if (j.Name, c.Name) not in detached_before] + detached_joints(sub)
        if broken:
            raise HDError("%s would be left behind by %s"
                          % (", ".join(sorted(set(j.Label for j, _c, _p in broken))), labels),
                          "Convert with joints='release', or select the parts those joints hold as well")
        for c, wanted in undo["globals"]:
            got = move.global_placement(c)
            if not _same_placement(got, wanted):
                held = sorted(set(j.Label for j in component.joints_of(c)))
                raise HDError("%s did not stay where it was: the assembly solver moved it %.6f mm (%s)"
                              % (c.Label, (got.Base - wanted.Base).Length,
                                 ", ".join(held) if held else "no joint names it"),
                              "Convert with joints='release', or ground a different part first")
        _report_references(doc, broken_before, blocked_before, sub)
    except Exception:
        _rollback(doc, sub, outer, undo)
        if owns:
            doc.abortTransaction()
        raise
    if owns:
        doc.commitTransaction()
    log("converted %s into sub-assembly %s (joints=%s, %d moved in, %d retargeted)"
        % (labels, sub.Label, joints, len(inside) + len(grounds), len(crossing)))
    return sub


def holder_members(holder):
    return [o for o in (getattr(holder, "Group", []) or [])
            if o.TypeId not in (context.ORIGIN_TYPE, context.JOINT_GROUP_TYPE)]


def holder_refusal(holder, inside=True):
    if holder is None or not context.is_type(holder, context.PART_TYPE):
        return "%s is not a plain component" % getattr(holder, "Label", holder)
    if inside and context.nearest_assembly(holder) is None:
        return "%s is not inside an assembly" % holder.Label
    members = holder_members(holder)
    bad = [o for o in members if not can_be_part(o)]
    if bad:
        return ("%s holds %s, which a sub-assembly cannot take as a part"
                % (holder.Label, ", ".join("%s (%s)" % (o.Label, o.TypeId) for o in bad)))
    if len(members) < 2:
        return "%s holds only %s" % (holder.Label, ", ".join(o.Label for o in members) or "nothing")
    return ""


def _link_entries(value):
    if value is None or isinstance(value, str):
        return
    if hasattr(value, "TypeId"):
        return
    if isinstance(value, (tuple, list)):
        if (len(value) == 2 and hasattr(value[0], "TypeId") and not hasattr(value[1], "TypeId")
                and isinstance(value[1], (str, tuple, list))):
            subs = [value[1]] if isinstance(value[1], str) else [x for x in value[1] if isinstance(x, str)]
            if subs:
                yield value[0], subs
            return
        for v in value:
            for entry in _link_entries(v):
                yield entry


def _goes_through(target, sub, holder, names):
    parts = [p for p in (sub or "").split(".") if p and not p.startswith(";")]
    if not parts:
        return False
    if _is(target, holder):
        return parts[0] in names
    for i in range(len(parts) - 1):
        if parts[i] == holder.Name and parts[i + 1] in names:
            try:
                found = target.getSubObject(".".join(parts[:i + 1]) + ".", retType=1)
            except Exception:
                found = None
            if _is(found, holder):
                return True
    return False


_NO_SUBNAMES = ("Group", "Origin", "OriginFeatures", "Tip", "BaseFeature", "ExpressionEngine", "InList", "OutList")


def _repaired_by_conversion(obj, prop, doc, above):
    if obj.Document is not doc:
        return False
    if prop in ("Reference1", "Reference2", "ObjectToGround") and \
            (hasattr(obj, "JointType") or hasattr(obj, "ObjectToGround")):
        owner = context.nearest_assembly(obj)
        return owner is not None and owner.Name in above
    if prop in ("Support", refs.CONTEXT_PROP):
        return refs.is_auto_binder(obj)
    return False


def paths_through(holder, members=None):
    members = holder_members(holder) if members is None else members
    names = set(o.Name for o in members)
    if not names:
        return []
    doc = holder.Document
    above = set(a.Name for a in context.enclosing_assemblies(holder))
    spelled = ["%s.%s" % (holder.Name, n) for n in names] + ["<<%s>>.%s" % (holder.Label, n) for n in names]
    hits = []
    for d in App.listDocuments().values():
        for obj in d.Objects:
            where = "" if obj.Document is doc else " (%s)" % d.Label
            try:
                props = obj.PropertiesList
            except Exception:
                continue
            for prop in props:
                if prop in _NO_SUBNAMES:
                    continue
                try:
                    kind = obj.getTypeIdOfProperty(prop)
                except Exception:
                    continue
                if "Link" not in kind or _repaired_by_conversion(obj, prop, doc, above):
                    continue
                try:
                    value = getattr(obj, prop)
                except Exception:
                    continue
                if any(getattr(target, "Document", None) is doc
                       and any(_goes_through(target, s, holder, names) for s in subs)
                       for target, subs in _link_entries(value)):
                    hits.append("%s.%s%s" % (obj.Label, prop, where))
            try:
                expressions = obj.ExpressionEngine or []
            except Exception:
                expressions = []
            for path, text in expressions:
                if any(word in (text or "") for word in spelled):
                    hits.append("%s.%s = %s%s" % (obj.Label, path, text, where))
    return hits


def convert_holder(holder, *, name=None, transaction=True):
    why = holder_refusal(holder)
    if why:
        raise HDError("%s cannot become a sub-assembly: %s" % (getattr(holder, "Label", holder), why),
                      "Drag the two components out of it onto the assembly in the tree instead")
    members = holder_members(holder)
    hits = paths_through(holder, members)
    if hits:
        raise HDError("%s cannot become a sub-assembly: %s %s into it by a path that would no longer exist: %s"
                      % (holder.Label, "these references" if len(hits) > 1 else "a reference",
                         "reach" if len(hits) > 1 else "reaches",
                         "; ".join(hits[:6]) + ("; ..." if len(hits) > 6 else "")),
                      "Delete or re-pick them first, or drag the two components out of %s onto the assembly"
                      % holder.Label)
    label = name or "%s assembly" % holder.Label
    sub = convert_to_subassembly(members, name=label, parent=holder, joints="retarget", transaction=transaction)
    log("%s holds its parts in the sub-assembly %s now: %s" % (holder.Label, sub.Label,
                                                            ", ".join(o.Label for o in members)))
    return sub


def _refuse_detached(assembly):
    det = detached_joints(assembly)
    if det:
        raise HDError("%s cannot be solved: %s"
                      % (assembly.Label,
                         "; ".join("%s names %s, which now sits in %s"
                                   % (j.Label, c.Label, p.Label if p is not None else "the document")
                                   for j, c, p in det)),
                      "Retarget the joint at the sub-assembly (Convert to Sub-assembly does that) or "
                      "delete it: a recompute would otherwise move the part by the sub-assembly's placement")
    same = self_referential_joints(assembly)
    if same:
        raise HDError("%s cannot be solved: %s joins a part to itself"
                      % (assembly.Label, ", ".join(j.Label for j in same)),
                      "Both parts sit in the same sub-assembly: delete the joint and create it inside "
                      "that sub-assembly instead")


def solve(assembly, *, deep=True):
    if not is_assembly(assembly):
        raise HDError("%s is not an assembly" % getattr(assembly, "Label", assembly),
                      "Select the assembly or one of its sub-assemblies")
    order = (inner_assemblies(assembly) if deep else []) + [assembly]
    for a in order:
        _refuse_detached(a)
    for a in order:
        if not grounded_components(a) and any(_ground_target(j) is None and not _suppressed(j)
                                              for j in _joints(a)):
            warn("%s has joints but no grounded part: solving it moves nothing" % a.Label)
    code = 0
    with riding.following(assembly.Document):
        for a in order:
            code = joint_chains.solve(a)
    return code


def solve_all(doc):
    root = context.find_root(doc)
    if root is None:
        raise HDError("%s holds no assembly" % doc.Name, "Create one first")
    return solve(root, deep=True)
