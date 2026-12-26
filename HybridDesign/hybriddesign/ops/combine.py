# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Combine, on top of PartDesign::Boolean."""
import FreeCAD as App

from hybriddesign import HDError, log, warn
from hybriddesign.ops import broken, context, external, extrude, geometry, pcurve_repair, refs, retry, solids

OPS = {"join": "Fuse", "cut": "Cut", "intersect": "Common"}
TOL = 1e-6


LEGACY_TOOL_FRAME = "UseLegacyBodyPlacement"


def _legacy_tool_frame(bo):
    if LEGACY_TOOL_FRAME in bo.PropertiesList and not getattr(bo, LEGACY_TOOL_FRAME):
        setattr(bo, LEGACY_TOOL_FRAME, True)


def _world_tool_frame(bo):
    return LEGACY_TOOL_FRAME in bo.PropertiesList and not getattr(bo, LEGACY_TOOL_FRAME)


def _take_out_of(body, parent, bo):
    if parent is None or parent is bo or body.getParentGeoFeatureGroup() is bo:
        return
    if body in (getattr(parent, "Group", None) or []):
        parent.removeObject(body)


def _shape_objects(container):
    out = []
    for o in getattr(container, "Group", []) or []:
        if context.is_container(o):
            out.extend(_shape_objects(o))
        elif external.convertible(o):
            out.append(o)
    return out


def target_body(obj, convert=False):
    if obj is None:
        raise HDError("Pick a target body")
    body = context.body_of(obj)
    if body is not None:
        return body
    if external.convertible(obj):
        return external.to_body(obj) if convert else obj
    if context.is_container(obj):
        bodies = context.bodies_in(obj, True)
        if len(bodies) == 1:
            return bodies[0]
        loose = _shape_objects(obj) if not bodies else []
        if len(loose) == 1:
            return target_body(loose[0], convert)
        if not bodies:
            raise HDError("%s holds no body to change" % obj.Label, "Pick a body, or one of its faces")
        raise HDError("%s holds %d bodies (%s): Combine changes one body"
                      % (obj.Label, len(bodies), ", ".join(b.Label for b in bodies)),
                      "Pick the body to change, or one of its faces")
    raise HDError("%s is not part of a body" % obj.Label, "Pick a face, an edge or a body")


def tool_bodies(tools, target=None):
    out = []
    for obj in tools or []:
        if obj is None:
            continue
        body = context.body_of(obj)
        if body is not None:
            found = [body]
        elif external.convertible(obj):
            found = [obj]
        elif context.is_container(obj):
            found = [b for b in context.bodies_in(obj, True) if b is not target]
            if not context.bodies_in(obj, True):
                found = [o for o in _shape_objects(obj) if o is not target]
            if not found:
                raise HDError("%s holds no body%s to combine with" % (
                    obj.Label, " other than %s" % target.Label if target is not None else ""),
                    "Pick a body, or one of its faces")
        else:
            raise HDError("%s is not a body" % obj.Label, "Pick a face, an edge or a body")
        for b in found:
            if all(b is not x for x in out):
                out.append(b)
    return out


def kernel_culprits(target, tools):
    shape = getattr(target, "Shape", None)
    if shape is None or shape.isNull() or not shape.Solids:
        return []
    base = geometry.global_shape(target)
    out = []
    for tool in tools:
        body = context.body_of(tool)
        if body is None or body.Shape.isNull() or not body.Shape.Solids:
            continue
        error = external.disagreement(base, geometry.global_shape(body))
        if error is not None:
            out.append((body, error))
    return out


def _verb(operation, target, tools):
    names = ", ".join(tools)
    return {"join": "join %s to %s" % (names, target),
            "cut": "cut %s from %s" % (names, target),
            "intersect": "intersect %s with %s" % (target, names)}[operation]


def kernel_refusal(target, culprits, operation, repaired=False):
    errors = [err for _, err in culprits if err is not None]
    worst = max(errors) if errors else float("inf")
    amount = ("fail on these shapes" if worst == float("inf") else
              "contradict each other by %.3f mm3" % worst)
    notes = []
    for body in [b for b, _ in culprits] + [target]:
        found = external.defects(body.Shape)
        if found:
            notes.append("%s has %s" % (external.describe(body), found))
    names = ", ".join(b.Label for b, _ in culprits)
    tried = (" An exact repair of %s was made and did not help." % names) if repaired else ""
    return external.KernelFailure(
        "FreeCAD's geometry kernel cannot %s exactly: Cut, Intersect and Join of these shapes %s, so the "
        "result would be wrong%s.%s" % (_verb(operation, target.Label, [b.Label for b, _ in culprits]), amount,
                                        (" (%s)" % "; ".join(notes)) if notes else "", tried),
        "Export %s again from the CAD it came from, or use an approximate copy of %s made of flat facets within "
        "%.2f mm of its surface - the Combine panel offers it, and the result is not exact" % (
            names, names, external.DEFLECTION),
        tools=[b for b, _ in culprits])


def _is_joint(obj):
    try:
        group = obj.getParentGroup()
    except Exception:
        group = None
    if group is not None and group.TypeId == context.JOINT_GROUP_TYPE:
        return True
    proxy = getattr(obj, "Proxy", None)
    return proxy is not None and type(proxy).__name__.endswith("Joint")


def _empty_result(bo):
    return extrude.empty_result(bo)


def _gap(bo, pairs):
    base = getattr(bo, "BaseFeature", None)
    base_shape = getattr(base, "Shape", None) if base is not None else None
    if base_shape is None or base_shape.isNull():
        return None

    world = _world_tool_frame(bo)
    if world:
        base_shape = geometry.global_shape(base)
    best = None
    for member, tool_body in pairs:
        sh = getattr(member, "Shape", None)
        if sh is None or sh.isNull():
            continue
        if world:
            sh = geometry.global_shape(member)
        try:
            d = base_shape.distToShape(sh)[0]
        except Exception:
            continue
        if best is None or d < best[1]:
            best = (tool_body, d)
    return best


def _mark_absorbs(binder, takes):
    from hybriddesign.ops import absorbed
    try:
        if absorbed.ABSORBS_PROP not in binder.PropertiesList:
            binder.addProperty("App::PropertyBool", absorbed.ABSORBS_PROP, "HybridDesign",
                               "True: the Boolean took this body (a Join): it is material of the target now", 8)
            binder.setEditorMode(absorbed.ABSORBS_PROP, 2)
        setattr(binder, absorbed.ABSORBS_PROP, bool(takes))
    except Exception as exc:
        log("%s: HD_Absorbs not written (%s)" % (getattr(binder, "Label", "?"), exc))


def _static_tools(pairs):
    return [tool for member, tool in pairs if refs.is_static(member)]


def _failure(bo, target, operation, pairs, exc):
    try:
        if not _empty_result(bo):
            return exc
        names = ", ".join(t.Label for _, t in pairs)
        note = extrude.reference_note(target, *[t for _, t in pairs])
        if operation == "cut":
            return HDError("%s removes all of %s: %s covers every bit of it.%s"
                           % (bo.Label, target.Label, names, note),
                           "Cut with a smaller tool, or delete %s instead of cutting it away"
                           % target.Label)
        if operation == "intersect":
            gap = _gap(bo, pairs)
            where = (" - the nearest point of %s is %.6f mm away" % (gap[0].Label, gap[1])) if gap else ""
            return HDError("%s and %s do not overlap, so Intersect leaves nothing%s.%s"
                           % (target.Label, names, where, note),
                           "Move the bodies so that they overlap, or use Join or Cut")
        return exc
    except Exception as diag:
        log("combine diagnosis: %s" % diag)
        return exc


def _check_effect(bo, target, operation, pairs, base_volume):
    if operation != "cut":
        return
    try:
        volume = bo.Shape.Volume
    except Exception:
        return
    if volume <= base_volume - TOL:
        return
    names = ", ".join(t.Label for _, t in pairs)
    note = extrude.reference_note(target, *[t for _, t in pairs])
    statics = _static_tools(pairs)
    gap = _gap(bo, pairs)

    if gap is not None and gap[1] > TOL:
        how = "%s does not touch it - the nearest point of %s is %.6f mm away" % (names, gap[0].Label, gap[1])
    elif gap is not None:
        how = "%s only meets the surface of %s and removes no material" % (names, target.Label)
    else:
        how = "%s removes no material from it" % names
    if statics:
        raise HDError("%s removes nothing from %s: it cuts with a one-time copy of %s, and %s.%s"
                      % (bo.Label, target.Label, ", ".join(b.Label for b in statics), how, note),
                      "The copy holds %s as it was when the copy was made; move the bodies so that "
                      "they overlap and repeat the command" % ", ".join(b.Label for b in statics))
    raise HDError("%s removes nothing from %s: %s.%s" % (bo.Label, target.Label, how, note),
                  "Move the bodies so that they overlap, or use Join")


def _faceted_tool(target, tool_body, before_names):
    from hybriddesign.ops import progress
    doc = target.Document
    progress.report("Building a faceted copy of %s (facets within %.2f mm)" % (tool_body.Label, external.DEFLECTION))
    copy = external.faceted_copy(tool_body)

    found = external.defects(target.Shape)
    left = external.disagreement(geometry.global_shape(target), geometry.global_shape(copy)) if found else None
    if left is not None:
        if copy.Name not in before_names:
            doc.removeObject(copy.Name)
        raise HDError("Even a faceted copy of %s cannot be combined with %s exactly%s"
                      % (tool_body.Label, target.Label,
                         (": %s has %s" % (external.describe(target), found)) if found else ""),
                      "The problem is in %s itself: export it again from the CAD it came from" % target.Label)
    warn("%s is used as a faceted copy (%s, facets within %.2f mm): FreeCAD's kernel cannot combine its exact "
         "shape with %s" % (tool_body.Label, copy.Label, copy.Deflection, target.Label))
    return refs.tool_binder(target, copy, refine=False)


def _repaired_tool(target, tool_body, before_names):
    from hybriddesign.ops import pcurve_repair, progress
    doc = target.Document
    progress.report("Repairing %s exactly: faces a hair wider than a full turn (no facets)" % tool_body.Label)
    try:
        copy = external.repaired_copy(tool_body)
    except pcurve_repair.RepairError as exc:
        log("exact repair of %s refused: %s" % (tool_body.Label, exc.message))
        return None
    progress.report("Checking that FreeCAD's kernel agrees with itself on the repaired %s" % tool_body.Label)
    left = external.disagreement(geometry.global_shape(target), geometry.global_shape(copy))
    if left is not None:
        log("the repaired %s still contradicts itself with %s by %.3f mm3" % (tool_body.Label, target.Label, left))
        if copy.Name not in before_names:
            doc.removeObject(copy.Name)
        return None
    progress.report("%s repaired exactly (%s): cutting with the repaired copy" % (tool_body.Label, copy.Repair))
    warn("%s was repaired exactly before the Boolean (%s, %s): FreeCAD's kernel gets the imported shape wrong "
         "otherwise. The surfaces are unchanged; nothing is faceted" % (tool_body.Label, copy.Label, copy.Repair))

    return refs.tool_binder(target, copy, refine=False)


def _remove_new(doc, before_names):
    for created in reversed([o.Name for o in doc.Objects if o.Name not in before_names]):
        try:
            if doc.getObject(created) is not None:
                doc.removeObject(created)
        except Exception:
            pass
    doc.recompute()


def _into_new_component(target, tools, operation, keep_tools, name, faceted=False):
    from hybriddesign.ops import component
    doc = target.Document
    parent = context.component_of(target) or context.ensure_root(doc)
    prev_active = solids.active_state(doc)
    before = set(o.Name for o in doc.Objects)
    try:
        part, _ = component.new_component(doc, parent=parent, with_body=False, activate=False)
        result = context.new_body(doc, part)
        result.Placement = geometry.global_placement(part).inverse().multiply(geometry.global_placement(target))
        copy = doc.addObject("PartDesign::FeatureBase", "Clone")
        copy.BaseFeature = target
        result.Group = list(result.Group) + [copy]
        result.Tip = copy
        copy.Label = "Copy of %s" % target.Label

        part_inverse = geometry.global_placement(part).inverse()
        clones = []
        for tool in tools:
            tool_body = context.body_of(tool)
            clone = part.newObject(context.BODY_TYPE, "Body")
            clone.Label = "%s (copy)" % tool_body.Label
            base = doc.addObject("PartDesign::FeatureBase", "Clone")
            base.BaseFeature = tool_body
            clone.Group = list(clone.Group) + [base]
            clone.Tip = base
            base.Label = "Copy of %s" % tool_body.Label
            clone.Placement = part_inverse.multiply(geometry.global_placement(tool_body))
            clones.append(clone)
        doc.recompute()
        if not retry.feature_ok(copy):
            raise HDError("The copy of %s for the new component could not be built" % target.Label)
        bo = combine(result, clones, operation=operation, keep_tools=False, name=name, faceted=faceted)
    except Exception:
        for created in reversed([o.Name for o in doc.Objects if o.Name not in before]):
            try:
                if doc.getObject(created) is not None:
                    doc.removeObject(created)
            except Exception:
                pass
        doc.recompute()
        solids.restore_active(doc, prev_active)
        raise
    if not keep_tools and App.GuiUp:
        for tool in tools:
            try:
                (context.body_of(tool) or tool).ViewObject.Visibility = False
            except Exception:
                pass
    solids.restore_active(doc, prev_active)
    log("combine %s into new component %s" % (target.Label, part.Label))
    return bo


def combine(target, tools, *, operation="join", keep_tools=False, new_component=False, name=None, faceted=False,
            before=None):
    if operation not in OPS:
        raise HDError("operation must be join, cut or intersect")
    if target is None or not (context.is_body(target) or context.is_container(target)
                              or context.body_of(target) is not None or external.convertible(target)):
        raise HDError("Combine target must be a body")
    tools = [t for t in (tools or []) if t is not None]
    if not tools:
        raise HDError("Combine needs at least one tool body")
    resolved = target_body(target)
    for tool in tools:
        if tool is resolved or context.body_of(tool) is resolved:
            raise HDError("A body cannot be combined with itself")
    tools = tool_bodies(tools, resolved)
    if not tools:
        raise HDError("Combine needs at least one tool body")
    from hybriddesign.ops import absorbed as used_up
    if context.is_body(resolved):
        used_up.refuse_used_up(resolved, used_up.absorbed_into(resolved))
    for body in [resolved] + list(tools):
        if context.is_body(body):
            broken.require(body, "Combine")

    target = external.to_body(resolved) if external.convertible(resolved) else resolved
    converted = []
    for tool in tools:
        converted.extend(external.to_bodies(tool, target.Document) if external.convertible(tool) else [tool])
    tools = converted
    from hybriddesign.ops import progress

    for body in [target] + list(tools):
        external.exact_base(context.body_of(body) or body)

    known = [] if isinstance(faceted, bool) or not faceted else list(faceted)
    culprits = [(b, None) for b in tools if any(b is k or b.Name == getattr(k, "Name", None) for k in known)]
    unchecked = [b for b in tools if all(b is not c for c, _err in culprits)]
    found = []
    if unchecked:
        progress.report("Checking that FreeCAD's kernel can %s exactly"
                        % _verb(operation, target.Label, [t.Label for t in unchecked]))
        found = kernel_culprits(target, unchecked)
    culprits += found

    to_repair = set(b.Name for b, _err in found if pcurve_repair.wide_faces(b.Shape))
    stuck = [(b, err) for b, err in culprits if b.Name not in to_repair]
    if stuck and not faceted:
        target_problem = external.defects(target.Shape)
        if target_problem and not any(external.defects(b.Shape) for b, _err in stuck):
            source = external.origin(target)
            raise HDError("FreeCAD's geometry kernel cannot %s exactly: %s has %s, and no exact repair fixes it"
                          % (_verb(operation, target.Label, [b.Label for b, _err in stuck]), external.describe(target),
                             target_problem),
                          "Export %s again from the CAD it came from" % (source.Label if source is not None else target.Label))
        raise kernel_refusal(target, stuck, operation)
    if new_component:
        return _into_new_component(target, tools, operation, keep_tools, name, faceted)
    doc = target.Document
    before_names = set(o.Name for o in doc.Objects)
    to_facet = set(b.Name for b, _err in stuck)
    errors = dict((b.Name, err) for b, err in culprits)
    group = []
    absorbed = []
    pairs = []
    for tool in tools:
        tool_body = context.body_of(tool)
        if tool_body is None:
            raise HDError("%s is not a body" % tool.Label)
        if tool_body is target:
            raise HDError("A body cannot be combined with itself")
        if tool_body.Name in to_repair:
            binder = _repaired_tool(target, tool_body, before_names)
            if binder is not None:
                group.append(binder)
                pairs.append((binder, tool_body))
                continue
            if not faceted:
                _remove_new(doc, before_names)
                raise kernel_refusal(target, [(tool_body, errors.get(tool_body.Name))], operation, repaired=True)
            to_facet.add(tool_body.Name)
        if tool_body.Name in to_facet:
            group.append(_faceted_tool(target, tool_body, before_names))
            pairs.append((group[-1], tool_body))
            continue
        same_component = context.component_of(tool_body) is context.component_of(target)

        referenced = any(_is_joint(u) or refs.is_auto_reference(u) for u in tool_body.InList)

        referenced = referenced or target in tool_body.OutListRecursive

        referenced = referenced or context.absorber(tool_body) is not None
        if keep_tools or not same_component or referenced:
            imported = external.origin(tool_body) is not None
            group.append(refs.tool_binder(target, tool_body, refine=False if imported else None))

            _mark_absorbs(group[-1], same_component and not keep_tools)
        else:
            group.append(tool_body)

            absorbed.append((tool_body, tool_body.getParentGeoFeatureGroup(),
                             App.Placement(tool_body.Placement), App.Placement(geometry.global_placement(tool_body))))
        pairs.append((group[-1], tool_body))
    base_volume = target.Shape.Volume if (target.Shape and not target.Shape.isNull()) else 0.0
    base_tip = target.Tip
    base_shape = base_tip.Shape.copy() if base_tip is not None and not base_tip.Shape.isNull() else None
    bo = context.new_feature(target, "PartDesign::Boolean", "Combine", before)
    bo.Label = name or context.next_label(doc, "Combine")
    bo.Type = OPS[operation]
    _legacy_tool_frame(bo)
    try:
        target_world = geometry.global_placement(target)
        for b, _parent, _old, world in absorbed:
            b.Placement = target_world.inverse().multiply(world)
        bo.addObjects(group)
        for b, parent, _old, _world in absorbed:
            _take_out_of(b, parent, bo)
        for tool in group:
            refs.settle_context(tool)

        if to_facet:
            bo.Refine = False
        progress.report("%s: %s" % (bo.Label, _verb(operation, target.Label, [t.Label for _m, t in pairs])))
        try:
            retry.run(doc, bo, objects=None if before is None else lambda: (bo.recompute(True), target.recompute()))
        except HDError as exc:
            raise _failure(bo, target, operation, pairs, exc)
        _check_effect(bo, target, operation, pairs, base_volume)
        context.reveal(bo)

        solids.separate_solids(target, previous=base_shape, inside=operation in ("cut", "intersect"))
    except Exception:
        bo.Group = []
        for b, parent, old, _world in absorbed:
            try:
                (parent or context.component_of(target)).addObject(b)
            except Exception:
                pass
            try:
                b.Placement = old
            except Exception:
                pass
        context.remove_feature(bo)

        for created in reversed([o.Name for o in doc.Objects if o.Name not in before_names]):
            try:
                if doc.getObject(created) is not None:
                    doc.removeObject(created)
            except Exception:
                pass
        doc.recompute()
        raise
    absorbed = [b for b, _parent, _old, _world in absorbed]
    if App.GuiUp:
        for b in absorbed:
            try:
                b.ViewObject.Visibility = False
            except Exception:
                pass
    statics = _static_tools(pairs)
    if statics:
        warn("%s uses a one-time copy of %s: %s and %s would otherwise depend on each other, so later "
             "edits of %s will not change %s (repeat the Combine to cut with the new shape)"
             % (bo.Label, ", ".join(b.Label for b in statics), target.Label,
                ", ".join(b.Label for b in statics), ", ".join(b.Label for b in statics), bo.Label))
    log("combine %s %s <- %s" % (bo.Label, operation, ", ".join(t.Label for t in tools)))
    return bo


def read(bo):
    from hybriddesign.ops import absorbed
    if getattr(bo, "TypeId", "") != "PartDesign::Boolean" or context.body_of(bo) is None or bo.BaseFeature is None:
        return None
    operation = next((name for name, kind in OPS.items() if kind == str(bo.Type)), None)
    members = [m for m in bo.Group if m.isDerivedFrom("Part::Feature")]
    return dict(operation=operation, tools=[absorbed.tool_source(m) or m for m in members]) if operation and members else None


def change(bo, operation, tools, keep_tools=False):
    from hybriddesign.ops import absorbed
    target, doc = context.body_of(bo), bo.Document
    if operation not in OPS:
        raise HDError("operation must be join, cut or intersect")
    held = [(m, absorbed.tool_source(m) or m) for m in bo.Group if m.isDerivedFrom("Part::Feature")]
    wanted = tool_bodies(list(tools), target)
    if not wanted:
        raise HDError("Combine needs at least one tool body")
    fresh = [t for t in wanted if all(t is not source for _m, source in held)]
    for tool in fresh:
        if tool is target or bo in tool.OutListRecursive:
            raise HDError("%s is made of %s" % (tool.Label, bo.Label), "Pick a body that is there before it")
        if external.convertible(tool):
            raise HDError("%s is no body yet" % tool.Label, "Convert it with Convert Imports to Bodies first")
        broken.require(tool, "Combine")
    loose = solids.loose_pieces(bo)
    for member, source in held:
        if all(source is not t for t in wanted):
            _give_back(bo, member, target)
    pairs = [(m, source) for m, source in held if any(source is t for t in wanted)]
    for tool in fresh:
        member = refs.tool_binder(target, tool, refine=False if external.origin(tool) is not None else None)
        takes = not keep_tools and context.component_of(tool) is context.component_of(target)
        _mark_absorbs(member, takes)
        bo.addObjects([member])
        refs.settle_context(member)
        if takes:
            tool.Visibility = False
        pairs.append((member, tool))
    bo.Type = OPS[operation]
    try:
        retry.run(doc, bo)
    except HDError as exc:
        raise _failure(bo, target, operation, pairs, exc)
    _check_effect(bo, target, operation, pairs, bo.BaseFeature.Shape.Volume)
    solids.settle(bo, loose)
    log("combine %s changed: %s %s" % (bo.Label, operation, ", ".join(t.Label for _m, t in pairs)))
    return bo


def _give_back(bo, member, target):
    from hybriddesign.ops import absorbed
    source = absorbed.tool_source(member)
    bo.removeObject(member)
    if source is not None:
        if getattr(member, absorbed.ABSORBS_PROP, False):
            source.Visibility = True
        if all(u.TypeId == "App::Origin" for u in member.InList):
            member.Document.removeObject(member.Name)
        return
    world = geometry.global_placement(target).multiply(member.Placement)
    beside = context.component_of(target)
    if beside is not None:
        beside.addObject(member)
        world = geometry.global_placement(beside).inverse().multiply(world)
    member.Placement = world
    member.Visibility = True
