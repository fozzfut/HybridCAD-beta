# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Move/Copy in an assembly: what to move, what holds it, and how to copy it."""
import FreeCAD as App

from hybriddesign import HDError, log, warn
from hybriddesign.ops import context, geometry, joint_chains, refs, riding

TARGETS = ("component", "body", "auto")

TOL = 1e-6

LINK_TYPE = "App::Link"
COMPONENT_TYPES = (context.PART_TYPE, LINK_TYPE)


def _parent_global(obj):
    chain = []
    below, node = obj, context.parent_container(obj)
    while node is not None:
        if node is not context.absorber(below):
            chain.append(node)
        below, node = node, context.parent_container(node)
    plc = App.Placement()
    for node in reversed(chain):
        plc = plc.multiply(node.Placement)
    return plc


def global_placement(obj):
    plc = getattr(obj, "Placement", None)
    if plc is None:
        raise HDError("%s cannot be placed" % getattr(obj, "Label", obj),
                      "Select a component, a body or a feature")
    return _parent_global(obj).multiply(plc)


def _to_local(obj, global_plc):
    return _parent_global(obj).inverse().multiply(global_plc)


def _vector(value):
    if value is None:
        return App.Vector(0, 0, 0)
    if isinstance(value, App.Vector):
        return App.Vector(value)
    return App.Vector(*[float(v) for v in value])


def _rotation(rotation):
    if rotation is None:
        return App.Rotation(), None
    if isinstance(rotation, App.Rotation):
        return App.Rotation(rotation), None
    if isinstance(rotation, App.Placement):
        return App.Rotation(rotation.Rotation), None
    if isinstance(rotation, (tuple, list)) and len(rotation) in (2, 3):
        axis = _vector(rotation[0])
        if axis.Length < TOL:
            raise HDError("Rotation axis must not be zero length")
        rot = App.Rotation(axis, float(rotation[1]))
        centre = _vector(rotation[2]) if len(rotation) == 3 else None
        return rot, centre
    raise HDError("rotation must be (axis, angle_degrees), (axis, angle, centre) or an App.Rotation")


ORIGIN = App.Vector(0, 0, 0)


def free_rotation(x=0.0, y=0.0, z=0.0):
    rot = App.Rotation()
    for axis, angle in ((App.Vector(1, 0, 0), x), (App.Vector(0, 1, 0), y), (App.Vector(0, 0, 1), z)):
        if abs(float(angle)) > 0.0:
            rot = App.Rotation(axis, float(angle)).multiply(rot)
    return rot


def delta_placement(offset=(0, 0, 0), rotation=None, pivot=None, frame=None):
    rot, centre = _rotation(rotation)
    if centre is None:
        centre = ORIGIN if pivot is None else _vector(pivot)
    local = App.Placement(_vector(offset), App.Rotation()).multiply(App.Placement(App.Vector(), rot, centre))
    if frame is None:
        return local
    frame = App.Placement(frame)
    return frame.multiply(local).multiply(frame.inverse())


POINT_HINT = "a vertex, a point, an edge (its midpoint) or a circular edge (its centre)"


def shape_point(shape):
    if shape is None or shape.isNull():
        raise HDError("Nothing to read a point from", "Pick " + POINT_HINT)
    kind = shape.ShapeType
    if kind == "Vertex":
        return App.Vector(shape.Point)
    if kind == "Edge":
        curve = getattr(shape, "Curve", None)
        if curve is not None and hasattr(curve, "Radius") and hasattr(curve, "Center"):
            return App.Vector(curve.Center)
        return edge_midpoint(shape)
    if len(shape.Vertexes) == 1 and not shape.Edges:
        return App.Vector(shape.Vertexes[0].Point)
    raise HDError("A %s is not a point" % kind.lower(), "Pick " + POINT_HINT)


def edge_midpoint(edge):
    try:
        first, last = edge.FirstParameter, edge.LastParameter
        if first == first and last == last and abs(last - first) > 1e-12:
            return App.Vector(edge.valueAt(0.5 * (first + last)))
    except Exception as exc:
        App.Console.PrintLog("[HD] edge midpoint from the parameter range failed: %s\n" % exc)
    points = [App.Vector(v.Point) for v in edge.Vertexes]
    if len(points) == 2:
        return (points[0] + points[1]) * 0.5
    raise HDError("This edge has no midpoint", "Pick " + POINT_HINT)


def point_of(obj, element=""):
    if not element and "Point" in getattr(obj, "TypeId", "") and hasattr(obj, "Placement"):
        return global_placement(obj).Base
    placed = _placed(obj)
    if placed is None:
        raise HDError("%s has no shape to read a point from" % getattr(obj, "Label", obj),
                      "Pick a vertex, a point or a circular edge")
    try:
        shape = placed.getElement(element) if element else placed
    except Exception:
        raise HDError("%s has no %s" % (obj.Label, element), "Pick the point again")
    return shape_point(shape)


def point_of_pick(root, path, owner, element):
    if root is not None and path and element:
        try:
            shape = root.getSubObject(path)
        except Exception:
            shape = None
        if shape is not None and hasattr(shape, "ShapeType") and not shape.isNull():
            placement = _parent_global(root).multiply(shape.Placement)
            shape = geometry.bare(shape)
            shape.Placement = placement
            return shape_point(shape)
    return point_of(owner, element)


PIVOT_HINT = ("a vertex or point, an edge (straight: its midpoint and direction; circular: its centre and axis), "
              "a face (flat: its centre and normal; cylindrical or conical: its axis), a datum plane or axis")


def element_of_pick(root, path, owner, element):
    if root is not None and path and element:
        try:
            shape = root.getSubObject(path)
        except Exception:
            shape = None
        if shape is not None and hasattr(shape, "ShapeType") and not shape.isNull():
            placement = _parent_global(root).multiply(shape.Placement)
            shape = geometry.bare(shape)
            shape.Placement = placement
            return shape
    if not element:
        return None
    placed = _placed(owner)
    if placed is None:
        raise HDError("%s has no shape to read a pivot from" % getattr(owner, "Label", owner), "Pick " + PIVOT_HINT)
    try:
        return placed.getElement(element)
    except Exception:
        raise HDError("%s has no %s" % (owner.Label, element), "Pick the pivot again")


def _unit_or_none(vector):
    v = App.Vector(vector)
    return v.normalize() if v.Length > 1e-12 else None


def pivot_of_pick(root, path, owner, element):
    import Part
    shape = element_of_pick(root, path, owner, element)
    if shape is None:
        kind = getattr(owner, "TypeId", "")
        plc = global_placement(owner)
        if "Point" in kind:
            return App.Vector(plc.Base), None
        if "Plane" in kind:
            return App.Vector(plc.Base), _unit_or_none(plc.Rotation.multVec(App.Vector(0, 0, 1)))
        if kind == "App::Line":
            return App.Vector(plc.Base), _unit_or_none(plc.Rotation.multVec(App.Vector(1, 0, 0)))
        if "Line" in kind:
            return App.Vector(plc.Base), _unit_or_none(plc.Rotation.multVec(App.Vector(0, 0, 1)))
        return shape_point(_placed(owner)), None
    kind = shape.ShapeType
    if kind == "Vertex":
        return App.Vector(shape.Point), None
    if kind == "Edge":
        curve = getattr(shape, "Curve", None)
        if curve is not None and hasattr(curve, "Axis") and hasattr(curve, "Center"):
            return App.Vector(curve.Center), _unit_or_none(curve.Axis)
        middle = edge_midpoint(shape)
        first, last = shape.FirstParameter, shape.LastParameter
        if isinstance(curve, (Part.Line, Part.LineSegment)):
            direction = shape.valueAt(last) - shape.valueAt(first)
        else:
            direction = shape.tangentAt(0.5 * (first + last))
        return middle, _unit_or_none(direction)
    if kind == "Face":
        surface = shape.Surface
        u0, u1, v0, v1 = shape.ParameterRange
        middle = App.Vector(shape.CenterOfMass)
        if isinstance(surface, Part.Plane):
            return middle, _unit_or_none(shape.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1)))
        axis = getattr(surface, "Axis", None)
        centre = getattr(surface, "Center", None) or getattr(surface, "Apex", None)
        if axis is not None and centre is not None:
            a = _unit_or_none(axis)
            if a is not None:
                c = App.Vector(centre)
                return c + a * (middle - c).dot(a), a
        return middle, _unit_or_none(shape.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1)))
    return shape_point(shape), None


def _placed(obj):
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return None
    sh = shape.copy()
    sh.Placement = _parent_global(obj).multiply(shape.Placement)
    return sh


def _world_shapes(obj):
    if context.is_container(obj):
        out = []
        for body in context.bodies_in(obj):
            sh = _placed(body)
            if sh is not None:
                out.append(sh)
        return out
    sh = _placed(obj)
    return [sh] if sh is not None else []


def centre_of_mass(obj):
    total = 0.0
    acc = App.Vector(0, 0, 0)
    for sh in _world_shapes(obj):
        try:
            solids = sh.Solids
        except Exception:
            solids = []
        for solid in solids:
            vol = solid.Volume
            if vol > 1e-12:
                acc += solid.CenterOfMass * vol
                total += vol
    if total > 1e-12:
        return acc * (1.0 / total)
    return global_placement(obj).Base


def movable(obj, *, mode="auto"):
    if mode not in TARGETS:
        raise HDError("Unknown move target %r" % (mode,), "One of: %s" % ", ".join(TARGETS))
    if obj is None or not hasattr(obj, "TypeId"):
        raise HDError("Move needs a document object")
    if mode in ("component", "auto"):
        comp = _component_of(obj)
        if comp is not None:
            return comp
    body = context.body_of(obj)
    if body is not None:
        return body
    return obj


def _component_of(obj):
    node = obj
    while node is not None:
        if node.TypeId in COMPONENT_TYPES:
            return node
        node = context.parent_container(node)
    return None


def _assembly_of(obj):
    node = obj
    while node is not None:
        if context.is_type(node, context.ASSEMBLY_TYPE):
            return node
        node = context.parent_container(node)
    return None


def _assemblies_of(obj):
    out = []
    node = obj
    while node is not None:
        if context.is_type(node, context.ASSEMBLY_TYPE):
            out.append(node)
        node = context.parent_container(node)
    return out


def _placement_expressions(obj):
    try:
        return [path for path, _expr in getattr(obj, "ExpressionEngine", []) or []
                if path.lstrip(".").split(".")[0] == "Placement"]
    except Exception:
        return []


def _expressions_the_move_breaks(obj, wanted):
    out = []
    for path in _placement_expressions(obj):
        names = path.lstrip(".").split(".")[1:]
        try:
            now, then = obj.Placement, wanted
            for name in names:
                now, then = getattr(now, name), getattr(then, name)
            if isinstance(now, App.Placement):
                same = _same(now, then)
            elif isinstance(now, App.Rotation):
                same = _same(App.Placement(App.Vector(), now), App.Placement(App.Vector(), then))
            elif isinstance(now, App.Vector):
                same = (now - then).Length <= TOL
            else:
                same = abs(float(now) - float(then)) <= TOL
        except Exception:
            same = False
        if not same:
            out.append(path)
    return out


def _chain(obj):
    out = []
    node = obj
    while node is not None:
        out.append(node)
        node = context.parent_container(node)
    return out


def _within(obj, targets):
    targets = targets if isinstance(targets, (list, tuple)) else (targets,)
    return any(node in targets for node in _chain(obj))


def _labels(targets):
    return ", ".join(t.Label for t in targets)


def _joint_objects(joint):
    doc = joint.Document
    out = []
    for attr in ("Reference1", "Reference2"):
        ref = getattr(joint, attr, None)
        if not ref:
            continue
        comp = ref[0]
        if comp is not None:
            out.append(comp)
        subs = ref[1] if len(ref) > 1 else []
        for sub in subs or []:
            for part in str(sub).split("."):
                node = doc.getObject(part)
                if node is not None:
                    out.append(node)
    return out


def _names(joint, target):
    up = _chain(target)
    for obj in _joint_objects(joint):
        if obj in up or target in _chain(obj):
            return True
    return False


def _holds(joint, target):
    if not _names(joint, target):
        return False
    parts = [ref[0] for ref in (joint.Reference1, joint.Reference2) if ref and ref[0] is not None]
    if any(target in _chain(part) for part in parts):
        return True
    if context.is_container(target) or target.TypeId == LINK_TYPE or target not in _joint_objects(joint):
        return False
    around = next((part for part in parts if part in _chain(target)), None)
    from hybriddesign.ops import joints
    return around is None or not joints.is_grounded(around)


def _joint_among(joint, targets):
    for attr in ("Reference1", "Reference2"):
        ref = getattr(joint, attr, None)
        part = ref[0] if ref else None
        if part is None:
            return False
        path = str(ref[1][0]) if len(ref) > 1 and ref[1] else ""
        ends = [part]
        for at in [i + 1 for i, letter in enumerate(path) if letter == "."]:
            ends.append(part.getSubObject(path[:at], retType=1))
        if not any(end is not None and _within(end, targets) for end in ends):
            return False
    return True


def _joint_group(asm):
    for o in getattr(asm, "Group", []):
        if context.is_type(o, context.JOINT_GROUP_TYPE):
            return o
    return None


def constraints(obj):
    return _constraints_of(movable(obj), _names)


def constraints_of_all(targets):
    out = {"grounds": [], "joints": [], "held": [], "assembly": None}
    for target in targets:
        cons = _constraints_of(target)
        joints = [j for j in cons["joints"] if len(targets) == 1 or not _joint_among(j, targets)]
        out["assembly"] = out["assembly"] or cons["assembly"]
        out["grounds"].extend(cons["grounds"])
        out["joints"].extend(j for j in joints if j not in out["joints"])
        if cons["grounds"] or joints:
            out["held"].append(target)
    return out


def _constraints_of(target, counts=_holds):
    chain = [a for a in _assemblies_of(target) if a.Name != target.Name]
    asm = chain[0] if chain else None
    out = {"grounded": False, "grounds": [], "joints": [], "assembly": asm, "free": True}
    for each in chain:
        group = _joint_group(each)
        if group is None:
            continue
        for j in group.Group:
            ground_obj = getattr(j, "ObjectToGround", None)
            if ground_obj is not None:
                if ground_obj is target or ground_obj.Name == target.Name:
                    out["grounds"].append(j)
                continue
            if not hasattr(j, "JointType"):
                continue
            if j not in out["joints"] and counts(j, target):
                out["joints"].append(j)
    out["grounded"] = bool(out["grounds"])
    out["free"] = not out["grounded"] and not out["joints"]
    return out


def _same(a, b, tol=TOL):
    if (a.Base - b.Base).Length > tol:
        return False
    qa, qb = a.Rotation.Q, b.Rotation.Q
    direct = max(abs(qa[i] - qb[i]) for i in range(4))
    flipped = max(abs(qa[i] + qb[i]) for i in range(4))
    return min(direct, flipped) <= tol


def _snapshot(targets, asm):
    objs = list(targets)
    if asm is not None:
        for o in asm.Group:
            if o.TypeId in (context.PART_TYPE, LINK_TYPE, context.BODY_TYPE) and o not in objs:
                objs.append(o)
    return [(o, App.Placement(o.Placement)) for o in objs]


def _restore(shot, suppressed, doc, asm, carried=()):
    for obj, offset, _world in carried:
        obj.AttachmentOffset = offset
    for obj, plc in shot:
        obj.Placement = plc
    for joint, was in suppressed:
        joint.Suppressed = was
    doc.recompute()
    if asm is not None:
        try:
            asm.solve()
        except Exception as exc:
            log("solve() after rollback failed: %s" % exc)
    for obj, plc in shot:
        obj.Placement = plc
    doc.recompute()


def _settle(doc, asm):
    doc.recompute()
    if asm is not None:
        joint_chains.solve(asm)
        doc.recompute()


def _repair_references(doc, targets):
    try:
        broken = refs.broken_references(doc)
    except Exception as exc:
        log("reference check skipped: %s" % exc)
        return
    if not broken:
        return
    worst = max(float(entry[1]) for entry in broken)
    names = ", ".join(entry[0].Label for entry in broken)
    report = refs.rebind_all(doc)
    doc.recompute()
    left = refs.broken_references(doc)
    warn("moving %s left %d reference(s) out of place (worst %.6f mm: %s); repaired %d"
         % (_labels(targets), len(broken), worst, names, int(report)))
    if left:
        warn("still out of place after the repair: %s"
             % ", ".join("%s by %.6f mm" % (e[0].Label, float(e[1])) for e in left))


FOLLOW_TOL = 1e-4


def _footprints(targets):
    out = []
    for body in _bodies_of(targets):
        try:
            shape = body.Shape
            if shape is None or shape.isNull() or not shape.Solids:
                continue
            local = shape.copy()
            local.Placement = App.Placement()

            out.append((body, _placed(body).BoundBox, local.BoundBox))
        except Exception:
            continue
    return out


def _box_gap(a, b):
    return max(abs(a.XMin - b.XMin), abs(a.XMax - b.XMax), abs(a.YMin - b.YMin),
               abs(a.YMax - b.YMax), abs(a.ZMin - b.ZMin), abs(a.ZMax - b.ZMax))


def _left_behind(footprints):
    stuck = []
    for body, world, local in footprints:
        try:
            now_local = body.Shape.copy()
            now_local.Placement = App.Placement()
            if _box_gap(_placed(body).BoundBox, world) <= FOLLOW_TOL \
                    and _box_gap(now_local.BoundBox, local) > FOLLOW_TOL:
                stuck.append(body)
        except Exception:
            continue
    return stuck


def _followed_sources(body, targets, carried=()):
    carried_names = set(obj.Name for obj in carried)
    out = []
    for binder in refs.auto_binders(body):
        if refs.is_static(binder):
            continue
        try:
            source, _subs = refs.target_of(binder)
        except Exception:
            source = None
        if source is None or _within(source, targets):
            continue
        host = context.body_of(source) or (context.parent_container(source) if refs.is_plane_reference(binder)
                                           else None)
        text = source.Label if host is None or host == source else "%s in %s" % (source.Label, host.Label)
        if refs.is_plane_reference(binder):
            users = [o.Label for o in binder.InList if o is not body and o.Name not in carried_names]
            if not users:
                continue
            text = "the plane %s (used by %s)" % (text, ", ".join(sorted(users)))
        if text not in out:
            out.append(text)
    return out


def _left_behind_error(targets, stuck, carried=()):
    names = ", ".join(b.Label for b in stuck)
    sources = []
    for body in stuck:
        sources.extend(s for s in _followed_sources(body, targets, carried) if s not in sources)
    if sources:
        return HDError("%s cannot be moved: %s is built from %s and follows it wherever it is, so "
                       "moving %s alone leaves the shape where it was"
                       % (_labels(targets), names, ", ".join(sources), _labels(targets)),
                       "Move %s instead, or draw the profile in %s itself"
                       % (", ".join(sources), names))
    return HDError("%s cannot be moved: the shape of %s was rebuilt in its old place" % (_labels(targets), names),
                   "Check the references %s is built from" % names)


def _plane_outside(link, targets):
    if not refs.is_plane_reference(link) or not bool(getattr(link, "TraceSupport", False)):
        return False
    try:
        source, _subs = refs.target_of(link)
    except Exception as exc:
        log("the plane of %s could not be read (%s): what hangs on it is not carried by the move" % (link.Label, exc))
        return False
    return source is not None and not _within(source, targets)


def _plane_attached(targets):
    out = []
    for body in _bodies_of(targets):
        for obj in body.Group:
            support = getattr(obj, "AttachmentSupport", None)
            if not support or str(getattr(obj, "MapMode", "Deactivated")) == "Deactivated" \
                    or not hasattr(obj, "AttachmentOffset"):
                continue
            if all(_plane_outside(link, targets) for link, _subs in support):
                out.append((obj, App.Placement(obj.AttachmentOffset), App.Placement(geometry.global_placement(obj))))
    return out


def _carry(carried, delta, now=False):
    for obj, offset, world in carried:
        if now:
            frame = App.Placement(geometry.global_placement(obj)).multiply(App.Placement(obj.AttachmentOffset).inverse())
        else:
            frame = world.multiply(offset.inverse())
        obj.AttachmentOffset = frame.inverse().multiply(delta).multiply(world)


def _carried_off(carried, delta):
    return [obj for obj, _offset, world in carried
            if not _same(App.Placement(geometry.global_placement(obj)), delta.multiply(world))]


def _fresh_deep(doc):
    out = []
    for binder in refs.all_auto_binders(doc):
        try:
            if not refs.is_compensated(binder) or refs.is_framed(binder):
                continue
            support = binder.Support or []
            if not support or support[0][0] is None:
                continue
            want = refs.compensation(binder, refs.host_body(binder), support[0][0])
            if _same(App.Placement(binder.Placement), want, 1e-9) or refs.rides(binder) \
                    and refs.same_place(binder.Placement, want):
                out.append(binder)
        except Exception as exc:
            log("deep reference %s not checked before the move: %s" % (getattr(binder, "Label", "?"), exc))
    return out


def _follow_deep(fresh):
    changed = []
    for binder in fresh:
        try:
            if refs.refresh_deep(binder):
                changed.append(binder)
        except Exception as exc:
            log("deep reference %s not renewed with the move: %s" % (getattr(binder, "Label", "?"), exc))
    return changed


def _say_followers(targets, followed):
    seen = set()
    for binder in followed:
        host = refs.host_body(binder)
        if host is None or host.Name in seen or _within(host, targets):
            continue
        seen.add(host.Name)
        try:
            source, _subs = refs.target_of(binder)
        except Exception:
            source = None
        built = context.body_of(source) if source is not None else None
        built = built or source
        log("%s follows the move of %s: it is built from %s (%s)"
            % (host.Label, _labels(targets), built.Label if built is not None else "it", binder.Label))


def _ride_candidates(targets, bodies):
    out = []
    for body in bodies:
        tools = [t for f in body.Group if f.TypeId == "PartDesign::Boolean" for t in f.Group]
        for binder in refs.auto_binders(body) + [t for t in tools if refs.is_auto_binder(t)]:
            if not refs.is_auto_binder(binder) or refs.is_static(binder):
                continue
            try:
                source, _subs = refs.target_of(binder)
            except Exception:
                source = None
            if source is None or _within(source, targets):
                continue
            out.append(binder)
    return out


def _bodies_of(targets):
    out = []
    for target in targets if isinstance(targets, (list, tuple)) else (targets,):
        out.extend([target] if context.is_body(target) else context.bodies_in(target) if context.is_container(target)
                   else [])
    return out


def _riders(targets):
    out = []
    for body in _bodies_of(targets):
        for binder in _ride_candidates(targets, [body]):
            if binder not in out and any(user is not body and not is_holder_of(user) for user in binder.InList):
                out.append(binder)
    return out


def is_holder_of(user):
    return context.is_body(user) or context.is_container(user) or user.TypeId == "App::Origin"


def _ride_along(targets, stuck, delta, binders=None, skip=()):
    done = []
    taken = set(b.Name for b, _o, _a, _p in skip)
    try:
        for binder in (binders if binders is not None else _ride_candidates(targets, stuck)):
            if binder.Name in taken:
                continue
            added = not hasattr(binder, refs.OFFSET_PROP)
            placement = App.Placement(binder.Placement)
            before = refs.give_offset(binder, delta)
            done.append((binder, before, added, placement))
    except Exception:
        _ride_back(done)
        raise
    return done


def _ride_back(done):
    for binder, before, added, placement in reversed(done):
        refs.take_offset(binder, before, added)
        binder.Placement = placement
        binder.enforceRecompute()


def _say_riders(targets, done):
    by_host = {}
    for binder, _before, _added, _placement in done:
        host = refs.host_body(binder)
        if host is None:
            continue
        by_host.setdefault(host.Name, (host, []))[1].append(binder)
    for host, binders in by_host.values():
        sources = []
        for binder in binders:
            text = _source_text(binder)
            if text is not None and text not in sources:
                sources.append(text)
        log("%s keeps following the shape of %s, at its new place (moved with %s)"
            % (host.Label, ", ".join(sources) or "its references", _labels(targets)))


def _source_text(binder):
    try:
        source, _subs = refs.target_of(binder)
    except Exception:
        source = None
    if source is None:
        return None
    owner = context.body_of(source)
    return source.Label if owner is None or owner == source else "%s in %s" % (source.Label, owner.Label)


def riders(targets):
    out = []
    try:
        riding = _riders(targets)
    except Exception as exc:
        log("move riders: %s" % exc)
        return out
    by_host = {}
    for binder in riding:
        host = refs.host_body(binder)
        text = _source_text(binder)
        if host is None or text is None:
            continue
        entry = by_host.setdefault(host.Name, (host, []))
        if text not in entry[1]:
            entry[1].append(text)
    for body in _bodies_of(targets):
        if body.Name in by_host:
            out.append(by_host[body.Name])
    return out


def _apply(target, new_global, *, ignore_joints=False, name=None):
    with riding.following(target.Document, but=[target]):
        _write_places([(target, new_global)], ignore_joints=ignore_joints)
    if name:
        target.Label = name
    return target


def _driven(target, paths):
    texts = dict(target.ExpressionEngine)
    return HDError("%s cannot be moved: its Placement is set by an expression (%s)"
                   % (target.Label, ", ".join("%s = %s" % (path.lstrip("."), _short(texts.get(path, ""))) for path in paths)),
                   "Change the number there, or clear that expression of %s (Property view, Placement)" % target.Label)


def _short(text, most=60):
    return text if len(text) <= most else text[:most - 3] + "..."


def driven(targets, delta):
    for target in targets:
        paths = _expressions_the_move_breaks(target, _to_local(target, delta.multiply(global_placement(target))))
        if paths:
            return _driven(target, paths)
    return None


def _write_places(places, *, ignore_joints, nearest=False):
    targets = [target for target, _place in places]
    doc = targets[0].Document
    cons = constraints_of_all(targets)
    asm = cons["assembly"]
    if cons["grounds"] and not ignore_joints:
        raise HDError("%s is grounded" % _labels([j.ObjectToGround for j in cons["grounds"]]),
                      "Toggle Ground first (the Ground command), then move it")
    for target, place in places:
        bound = _expressions_the_move_breaks(target, _to_local(target, place))
        if bound:
            raise _driven(target, bound)
    fresh = _fresh_deep(doc)

    shot = _snapshot(targets, asm) + [(b, App.Placement(b.Placement)) for b in fresh]
    footprints = _footprints(targets)
    delta = places[0][1].multiply(global_placement(targets[0]).inverse())
    carried = _plane_attached(targets)
    suppressed = []
    if ignore_joints:
        for j in cons["joints"]:
            if hasattr(j, "Suppressed") and not j.Suppressed:
                suppressed.append((j, False))
                j.Suppressed = True
        if suppressed:
            doc.recompute()
    wanted = [(target, _to_local(target, place)) for target, place in places]
    followed = []
    rode = []
    short = None

    def put_back():
        _ride_back(rode)
        _restore(shot, suppressed, doc, asm, carried)
    try:
        _carry(carried, delta)
        if asm is not None and not ignore_joints and cons["joints"]:
            from hybriddesign.ops import joint_motion
            joint_motion.go_by_steps(asm, wanted)
        for target, place in wanted:
            target.Placement = place
        followed = _follow_deep(fresh)

        rode.extend(_ride_along(targets, [], delta, binders=_riders(targets)))
        _settle(doc, asm)
        if nearest and any(not _same(t.Placement, place) for t, place in wanted):
            short = global_placement(targets[0]).multiply(places[0][1].inverse())
        again = _follow_deep(fresh)
        if again:
            followed.extend(b for b in again if b not in followed)
            _settle(doc, asm)
        missed = _carried_off(carried, delta) if all(_same(t.Placement, place) for t, place in wanted) else []
        if missed:
            log("moving %s: %s is not where the move put it - the offset is computed again from the plane's frame "
                "as it is now" % (_labels(targets), ", ".join(o.Label for o in missed)))
            _carry(carried, delta, now=True)
            _settle(doc, asm)
    except Exception:
        put_back()
        raise
    if short is not None:
        put_back()
        if _same(short.multiply(delta), App.Placement()):
            raise HDError("%s cannot go that way" % targets[0].Label, "Held by %s" % _labels(cons["joints"]))
        return _write_places([(t, short.multiply(place)) for t, place in places], ignore_joints=False)
    target = next((t for t, place in wanted if not _same(t.Placement, place)), None)
    if target is not None:
        held = [j.Label for j in _constraints_of(target)["joints"] if j in cons["joints"]]
        put_back()
        if held:
            raise HDError("%s is held by %s" % (target.Label, ", ".join(held)),
                          "Suppress or delete the joint(s) first, or move with ignore_joints=True")
        bound = _placement_expressions(target)
        if bound:
            raise _driven(target, bound)
        names = ", ".join(a.Label for a in _assemblies_of(target)) or "the assembly"
        raise HDError("%s cannot be moved: the assembly solver put it back, although no joint of %s names it"
                      % (target.Label, names),
                      "A joint may hold it through a part of another file: check the joints of %s" % names)
    off = _carried_off(carried, delta)
    if off:
        names = ", ".join(o.Label for o in off)
        put_back()
        raise HDError("%s cannot be moved: %s could not be carried along on the plane it is attached to"
                      % (_labels(targets), names),
                      "Check the attachment of %s (Attachment), or move the plane's owner with it" % names)
    stuck = _left_behind(footprints)
    if stuck:
        try:
            more = _ride_along(targets, stuck, delta, skip=rode)
            rode.extend(more)
            if more:
                _settle(doc, asm)
                stuck = _left_behind(footprints)
        except Exception:
            put_back()
            raise
    if stuck:
        error = _left_behind_error(targets, stuck, [obj for obj, _offset, _world in carried])
        put_back()
        raise error
    if carried:
        log("moved %s with %s: on %s by a new offset"
            % (_labels(targets), ", ".join(o.Label for o, _a, _w in carried),
               ", ".join(sorted(set(link.Label for o, _a, _w in carried for link, _s in o.AttachmentSupport)))))
    if suppressed:
        warn("suppressed %s to move %s; the joint(s) stay suppressed"
             % (", ".join(j.Label for j, _ in suppressed), _labels(targets)))
    for target in targets:
        log("moved %s to (%.3f, %.3f, %.3f)" % ((target.Label,) + tuple(global_placement(target).Base)))
    _say_riders(targets, rode)
    _say_followers(targets, followed)
    _repair_references(doc, targets)


def _target_global(target, offset, rotation, relative, pivot=None, frame=None):
    current = global_placement(target)
    if relative:
        return delta_placement(offset, rotation, pivot, frame).multiply(current)
    turned = delta_placement(ORIGIN, rotation, pivot, frame).multiply(current)
    off = _vector(offset)
    turned.Base = App.Placement(frame).multVec(off) if frame is not None else off
    return turned


def move(obj, offset=(0, 0, 0), *, rotation=None, pivot=None, frame=None, mode="auto", relative=True,
         ignore_joints=False, name=None):
    target = movable(obj, mode=mode)
    return _apply(target, _target_global(target, offset, rotation, relative, pivot, frame),
                  ignore_joints=ignore_joints, name=name)


def together(objs, *, mode="auto"):
    targets = []
    for obj in objs:
        target = movable(obj, mode=mode)
        if target not in targets:
            targets.append(target)
    return [t for t in targets if not _within(t, [other for other in targets if other is not t])]


def move_all(objs, offset=(0, 0, 0), *, rotation=None, pivot=None, frame=None, mode="auto", ignore_joints=False):
    targets = together(objs, mode=mode)
    if len(set(t.Document.Name for t in targets)) != 1:
        raise HDError("What is moved together has to stand in one document", "Move the parts of each document alone")
    with riding.following(targets[0].Document, but=targets):
        _write_places([(t, _target_global(t, offset, rotation, True, pivot, frame)) for t in targets],
                      ignore_joints=ignore_joints)
    return targets


def move_led(lead, delta):
    target, parts = lead.parts[0], lead.parts
    before = global_placement(target)
    with riding.following(target.Document, but=parts):
        _write_places([(p, delta.multiply(global_placement(p))) for p in parts], ignore_joints=False, nearest=True)
    return global_placement(target).multiply(before.inverse())


def copy_all(objs, offset=(0, 0, 0), *, rotation=None, pivot=None, frame=None, mode="auto"):
    targets = together(objs, mode=mode)
    doc = targets[0].Document
    before = [o.Name for o in doc.Objects]
    try:
        return [copy(t, offset, rotation=rotation, pivot=pivot, frame=frame, mode=mode) for t in targets]
    except Exception:
        _remove_new(doc, before)
        raise


def move_to(obj, placement, *, mode="auto", ignore_joints=False):
    target = movable(obj, mode=mode)
    if isinstance(placement, App.Placement):
        wanted = App.Placement(placement)
    else:
        wanted = global_placement(target)
        wanted.Base = _vector(placement)
    return _apply(target, wanted, ignore_joints=ignore_joints)


def _copy_label(doc, target, name):
    return name or context.next_name(doc, target.Label)


def _link_copy(target, label, parent):
    doc = target.Document
    if parent is not None and hasattr(parent, "newObject"):
        link = parent.newObject(LINK_TYPE, "Link")
    else:
        link = doc.addObject(LINK_TYPE, "Link")

    source = target.LinkedObject if target.TypeId == LINK_TYPE else None
    plain = source is not None and not target.ElementCount and not target.LinkTransform and target.Scale == 1
    link.LinkedObject = source if plain else target
    link.Label = label
    return link


def _clone_copy(target, label, parent):
    doc = target.Document
    if parent is not None and hasattr(parent, "newObject"):
        body = parent.newObject(context.BODY_TYPE, "Body")
    else:
        body = doc.addObject(context.BODY_TYPE, "Body")
    body.Label = label
    base = doc.addObject("PartDesign::FeatureBase", "Clone")
    base.BaseFeature = target
    body.Group = list(body.Group) + [base]
    body.Tip = base
    return body


def _remove_new(doc, before):
    for name in reversed([o.Name for o in doc.Objects if o.Name not in before]):
        try:
            doc.removeObject(name)
        except Exception as exc:
            log("could not remove %s: %s" % (name, exc))
    doc.recompute()


def copy(obj, offset=(0, 0, 0), *, rotation=None, pivot=None, frame=None, mode="auto", name=None):
    target = movable(obj, mode=mode)
    if not context.is_body(target) and target.TypeId not in COMPONENT_TYPES \
            and not context.is_container(target):
        raise HDError("%s cannot be copied" % target.Label, "Select a component or a body")
    if context.is_body(target):
        from hybriddesign.ops import broken
        broken.require(target, "Copy")
    doc = target.Document
    parent = context.standing_in(target)
    label = _copy_label(doc, target, name)
    wanted = _target_global(target, offset, rotation, True, pivot, frame)
    before = [o.Name for o in doc.Objects]
    try:
        dup = _clone_copy(target, label, parent) if context.is_body(target) \
            else _link_copy(target, label, parent)
        dup.Placement = _to_local(dup, wanted)
        doc.recompute()
        if "Invalid" in (getattr(dup, "State", None) or []):
            raise HDError("The copy of %s could not be built" % target.Label)
    except Exception:
        _remove_new(doc, before)
        raise
    log("copied %s as %s" % (target.Label, dup.Label))
    return dup
