# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Automatic cross-body references (the 'auto-binder' layer)."""
import FreeCAD as App
import Part

from hybriddesign import HDError, log, warn
from hybriddesign.ops import context, geometry

BINDER_TYPE = "PartDesign::SubShapeBinder"
AUTO_PROP = "HD_Auto"
KEY_PROP = "HD_Key"


class Resolved:
    __slots__ = ("obj", "subs", "binder", "created")

    def __init__(self, obj, subs, binder=None, created=False):
        self.obj = obj
        self.subs = list(subs)
        self.binder = binder
        self.created = created

    @property
    def sub(self):
        return self.subs[0] if self.subs else ""

    def as_link(self):
        return (self.obj, self.subs)

    def __repr__(self):
        return "Resolved(%s, %s, binder=%s)" % (self.obj.Label, self.subs, self.binder.Label if self.binder else None)


def _normalize_subs(subs):
    if subs is None:
        return []
    if isinstance(subs, str):
        return [subs] if subs else []
    return [s for s in subs if s]


def make_key(obj, subs, make_face):
    return "%s|%s|%s|%d" % (obj.Document.Name, obj.Name, ",".join(sorted(_normalize_subs(subs))), 1 if make_face else 0)


def is_auto_binder(obj):
    return obj is not None and obj.TypeId == BINDER_TYPE and getattr(obj, AUTO_PROP, False)


PLANE_REF_TYPE = "PartDesign::ShapeBinder"


def is_plane_reference(obj):
    return obj is not None and getattr(obj, "TypeId", "") == PLANE_REF_TYPE and bool(getattr(obj, AUTO_PROP, False))


def is_auto_reference(obj):
    return is_auto_binder(obj) or is_plane_reference(obj)


def auto_binders(body):
    return [o for o in body.Group if is_auto_reference(o)]


def find_binder(body, key):
    for b in auto_binders(body):
        if has_key(b, key):
            return b
    return None


def has_key(binder, key):
    was = str(getattr(binder, KEY_PROP, "") or "")
    if was == key:
        return True
    made_in, _bar, what = was.partition("|")
    here, _bar, wanted = key.partition("|")
    if not what or what != wanted or made_in in App.listDocuments():
        return False
    return any(obj is not None and obj.Document.Name == here for obj, _subs in getattr(binder, "Support", None) or [])


def _needs_face(obj, subs):
    subs = _normalize_subs(subs)
    if not subs:
        return obj.TypeId == "Sketcher::SketchObject" or obj.isDerivedFrom("Part::Part2DObject")
    return any(s.startswith("Face") for s in subs)


PLANE_TYPES = ("App::Plane", "PartDesign::Plane", "Part::DatumPlane")


def _bound_elsewhere(binder, obj, subs):
    got, got_subs = target_of(binder)
    want_subs = sorted(_normalize_subs(subs))
    if (got is not None and got.Document.Name == obj.Document.Name and got.Name == obj.Name
            and sorted(got_subs) == want_subs):
        return ""
    support = [(getattr(o, "Name", None), list(s or ())) for o, s in (binder.Support or [])]
    if got is None:
        return "nothing it can name (Support %s)" % support
    return "%s %s (Support %s)" % (got.Label, got_subs, support)


def _not_one_flat_face(shape):
    solids, faces = len(shape.Solids), shape.Faces
    if solids or len(faces) != 1:
        return "%d solid(s) and %d face(s)" % (solids, len(faces))
    surface = faces[0].Surface
    if isinstance(surface, Part.Plane):
        return ""
    try:
        return "" if surface.isPlanar() else "a curved face"
    except Exception as exc:
        return "a face whose flatness cannot be read (%s)" % exc


def _check_external(body, obj):
    if obj.Document is not body.Document:
        if obj.Document.FileName == "" or body.Document.FileName == "":
            raise HDError(
                "Both files must be saved before referencing %s from another file" % obj.Label,
                "Save both documents, then repeat the command",
            )


def _object_key(obj):
    return (obj.Document.Name, obj.Name)


def _ancestors(obj):
    chain = [obj]
    node = obj
    seen = {obj.Name}
    while True:
        parent = context.parent_container(node)
        if parent is None:
            parent = context.body_of(node) if node.TypeId not in (context.BODY_TYPE,) and context.body_of(node) is not node else None
            if parent is None or parent.Name in seen:
                break
        if parent.Name in seen:
            break
        chain.append(parent)
        seen.add(parent.Name)
        node = parent
    return chain


def _link_index(target, obj):
    chain = _ancestors(obj)

    target_chain = set(_object_key(o) for o in _ancestors(target)) if target is not None else set()
    link_index = len(chain) - 1
    for i, node in enumerate(chain):
        if _object_key(node) in target_chain:
            link_index = i - 1
            break
    if link_index < 0:
        link_index = 0
    return chain, link_index


def _link_at(chain, index, subs):
    link_obj = chain[index]
    inner = [n.Name for n in reversed(chain[:index])]
    prefix = "".join(n + "." for n in inner)
    if not subs:
        return link_obj, [prefix] if prefix else []
    return link_obj, [prefix + s for s in subs]


def link_for(target, obj, subs):
    subs = _normalize_subs(subs)
    chain, index = _link_index(target, obj)
    return _link_at(chain, index, subs)


def acyclic_link_for(target, obj, subs):
    subs = _normalize_subs(subs)
    chain, index = _link_index(target, obj)
    for i in range(index, -1, -1):
        link_obj, paths = _link_at(chain, i, subs)
        if not would_cycle(target, link_obj):
            return link_obj, paths, i < index
    return None, [], False


def framed_link_for(target, obj, subs):
    subs = _normalize_subs(subs)
    if not would_cycle(target, obj):
        return obj, list(subs), False
    return acyclic_link_for(target, obj, subs)


def _loop_closers(body, link_obj):
    if link_obj is None:
        return []
    return [o for o in link_obj.OutListRecursive
            if is_auto_binder(o) and not is_static(o) and (body is o or body in o.OutListRecursive)]


def _deepen(binder, avoid):
    host = host_body(binder)
    obj, subs = target_of(binder)
    if host is None or obj is None:
        return False
    chain, index = _link_index(host, obj)
    for i in range(index, -1, -1):
        link_obj, paths = _link_at(chain, i, subs)
        if would_cycle(host, link_obj):
            continue
        if link_obj is avoid or avoid in link_obj.OutListRecursive:
            continue
        if _same_support(binder, link_obj, paths, binder.MakeFace):
            return False
        binder.Support = [(link_obj, tuple(paths))]
        if i < index:
            _mark_deep(binder, link_obj, host)
        elif is_deep(binder):
            _unmark_deep(binder)
        log("re-pointed %s deeper (%s) so %s can keep its own reference live"
            % (binder.Label, link_obj.Label, avoid.Label))
        return True
    return False


def free_the_loop(body, obj, subs):
    doc = body.Document
    changed = []
    for _round in range(3):
        try:
            link_obj, _paths = link_for(body, obj, subs)
        except Exception:
            break
        step, held = [], []
        for binder in _loop_closers(body, link_obj):
            drawings = [(d, geometry.global_placement(d)) for d in drawings_on(binder)]
            if _deepen(binder, body):
                step.append(binder)
                held.extend(drawings)
        if not step:
            break
        changed.extend(step)
        doc.recompute(step)
        if held:
            for drawing, _was in held:
                drawing.enforceRecompute()
            doc.recompute([d for d, _was in held])
        moved = [d for d, was in held if hold_world(d, was)]
        if moved:
            doc.recompute(moved)
        if acyclic_link_for(body, obj, subs)[0] is not None:
            break
    return changed


def _bullseye(binder):
    try:
        if int(getattr(binder, "_Version", 0)) >= 3:
            binder._Version = 2
    except Exception as exc:
        log("binder face maker left as is: %s" % exc)


def _new_binder(doc, label, obj, subs, make_face, key, target=None, link=None, deep=False, host=None, refine=None):
    b = doc.addObject(BINDER_TYPE, "HDRef")
    _bullseye(b)
    b.Label = label
    if refine is not None:
        b.Refine = bool(refine)
    link_obj, paths = link if link is not None else link_for(target, obj, subs)
    b.Support = [(link_obj, tuple(paths))]
    b.Relative = True
    b.BindMode = "Synchronized"
    b.Fuse = False
    b.MakeFace = bool(make_face)
    b.addProperty("App::PropertyBool", AUTO_PROP, "HybridDesign", "Created automatically by HybridDesign")
    b.addProperty("App::PropertyString", KEY_PROP, "HybridDesign", "Reference key")
    setattr(b, AUTO_PROP, True)
    setattr(b, KEY_PROP, key)
    if deep:
        _mark_deep(b, link_obj, host if host is not None else target)
    b.Visibility = False
    if App.GuiUp and b.ViewObject is not None:
        b.ViewObject.Visibility = False
        hide_in_tree(b)
    return b


def hide_in_tree(binder):
    vo = getattr(binder, "ViewObject", None)
    if vo is None or not hasattr(vo, "ShowInTree"):
        return False
    try:
        vo.ShowInTree = False
        return True
    except Exception:
        return False


def hide_all_in_tree(doc):
    return sum(1 for b in all_auto_binders(doc, static=True) if hide_in_tree(b))


def _label_for(obj, subs):
    subs = _normalize_subs(subs)
    owner = context.body_of(obj) or obj
    if not subs:
        return "ref: %s" % owner.Label
    if len(subs) <= 3:
        return "ref: %s %s" % (owner.Label, ", ".join(subs))
    return "ref: %s (%d elements)" % (owner.Label, len(subs))


def normalize(obj, subs):
    subs = _normalize_subs(subs)
    if context.is_body(obj) and subs and obj.Tip is not None:
        return obj.Tip, subs
    return obj, subs


def _same_support(binder, link_obj, paths, make_face):
    if bool(binder.MakeFace) != bool(make_face):
        return False
    support = binder.Support
    if not support or len(support) != 1:
        return False
    obj, subs = support[0]
    if obj is None or obj.Name != link_obj.Name or obj.Document.Name != link_obj.Document.Name:
        return False
    return sorted(s for s in subs if s) == sorted(p for p in paths if p)


def would_cycle(body, link_obj):
    try:
        return link_obj is body or body in link_obj.OutListRecursive
    except Exception:
        return False


def _check_cycle(body, link_obj):
    if would_cycle(body, link_obj):
        raise HDError(
            "Circular reference: %s already depends on %s" % (link_obj.Label, body.Label),
            "Reference a feature instead of the whole body, or use a Frozen copy",
        )


STATIC_PROP = "HD_Static"
DEEP_PROP = "HD_Deep"


def is_static(obj):
    return obj is not None and getattr(obj, STATIC_PROP, False)


def is_deep(obj):
    return obj is not None and bool(getattr(obj, DEEP_PROP, False))


def _source_frame(link_obj):
    parent = context.parent_container(link_obj) if link_obj is not None else None
    return geometry.global_placement(parent) if parent is not None else App.Placement()


def deep_placement(body, link_obj):
    g_host = geometry.global_placement(body) if body is not None else App.Placement()
    return g_host.inverse().multiply(_source_frame(link_obj)).multiply(g_host)


FRAME_PROP = "HD_Frame"


def frame_of(binder):
    if binder is None or not hasattr(binder, FRAME_PROP):
        return None
    try:
        return App.Placement(getattr(binder, FRAME_PROP))
    except Exception:
        return None


def is_framed(binder):
    return frame_of(binder) is not None


def _support_frame(binder, link_obj):
    above = context.parent_container(link_obj) if link_obj is not None else None
    base = geometry.global_placement(above) if above is not None else App.Placement()
    paths = []
    for _obj, subs in (binder.Support or []):
        paths.extend(s for s in (subs or ()) if s)
    if len(paths) > 1 or link_obj is None:
        return base
    path = paths[0] if paths else ""

    try:
        import Part
        element = Part.getShape(link_obj, path, needSubElement=True, transform=True, noElementMap=True)
        if element is not None and not element.isNull():
            return base.multiply(App.Placement(element.Placement))
    except Exception as exc:
        log("support frame of %s.%s by its element: %s" % (getattr(link_obj, "Name", "?"), path, exc))
    owner_path = path[:path.rfind(".") + 1] if "." in path else ""
    return base.multiply(App.Placement(geometry.shown_matrix(link_obj, owner_path)))


OFFSET_PROP = "HD_Offset"


OWN_WAY = "HD_SourceFrame."


BODY_PROP = "HD_BodyAt"
PLACE_PROP = "HD_Place"
SAME_MM, SAME_RAD = 1e-7, 1e-10


def same_place(a, b):
    return (a.Base - b.Base).Length <= SAME_MM and abs((a.Rotation.inverted() * b.Rotation).Angle) <= SAME_RAD


def rides(binder):
    return binder is not None and hasattr(binder, BODY_PROP) and hasattr(binder, PLACE_PROP)


def held(host):
    while host is not None:
        for user in getattr(host, "InList", None) or []:
            if hasattr(user, "ObjectToGround") or (hasattr(user, "JointType") and not getattr(user, "Suppressed", False)):
                return True
        host = context.parent_container(host)
    return False


def _written_offset(binder):
    try:
        return App.Placement(getattr(binder, OFFSET_PROP))
    except Exception:
        return App.Placement()


def offset_now(binder):
    written = _written_offset(binder)
    if not rides(binder):
        return written
    host, frame = host_body(binder), offset_frame(binder)
    if host is None or frame is None:
        return written
    stands = geometry.global_placement(host)
    put = stands.multiply(getattr(binder, PLACE_PROP))
    if same_place(frame.multiply(written), put):
        return written
    if same_place(stands, getattr(binder, BODY_PROP)) and not held(host):
        return written
    return frame.inverse().multiply(put)


def _write(binder, prop, value, why):
    if not hasattr(binder, prop):
        binder.addProperty("App::PropertyPlacement", prop, "HybridDesign", why)
        if prop != OFFSET_PROP:
            binder.setPropertyStatus(prop, "Hidden")
    if "Output" not in binder.getPropertyStatus(prop):
        binder.setPropertyStatus(prop, "Output")
    if not same_place(getattr(binder, prop), value):
        setattr(binder, prop, value)


def ride_from(binder, offset):
    host, frame = host_body(binder), offset_frame(binder)
    if hasattr(binder, OFFSET_PROP) or not same_place(offset, App.Placement()):
        _write(binder, OFFSET_PROP, offset,
               "Moved with its body: the reference stands this far from its source (in the source's frame)")
    if host is None or frame is None:
        return
    stands = geometry.global_placement(host)
    _write(binder, BODY_PROP, stands, "Where its body stood when the offset was written")
    _write(binder, PLACE_PROP, stands.inverse().multiply(frame).multiply(offset), "Its place in its body")


def in_source_frame(binder):
    if binder is None or not getattr(binder, "Relative", False):
        return False
    ctx = _context_value(binder)
    return isinstance(ctx, (tuple, list)) and len(ctx) == 2 and ctx[0] is not None and _one(ctx[1]) == OWN_WAY


def _one(sub):
    return str(sub[0]) if isinstance(sub, (tuple, list)) and sub else str(sub or "")


def read_in_source_frame(binder):
    support = binder.Support or []
    if support and support[0][0] is not None and not is_framed(binder):
        setattr(binder, CONTEXT_PROP, (support[0][0], OWN_WAY))


def is_compensated(binder):
    return is_deep(binder) or is_framed(binder) or rides(binder) or has_offset(binder) or in_source_frame(binder)


def offset_of(binder):
    if binder is None or is_static(binder) or not (hasattr(binder, OFFSET_PROP) or rides(binder)):
        return None
    plc = offset_now(binder)
    return None if same_place(plc, App.Placement()) else plc


def has_offset(binder):
    return offset_of(binder) is not None


def _raw_source_frame(binder):
    obj, _subs = target_of(binder)
    if obj is None:
        return None
    if context.is_body(obj) or context.is_container(obj):
        return geometry.global_placement(obj)
    parent = context.parent_container(obj)
    return geometry.global_placement(parent if parent is not None else obj)


def offset_frame(binder):
    frame = _raw_source_frame(binder)
    placed = frame_of(binder)
    if frame is None or placed is None:
        return frame
    return placed.multiply(frame)


def offset_world(binder):
    offset = offset_of(binder)
    if offset is None:
        return None
    frame = offset_frame(binder)
    if frame is None:
        return None
    return frame.multiply(offset).multiply(frame.inverse())


def give_offset(binder, motion):
    frame = offset_frame(binder)
    if frame is None:
        raise HDError("%s: the geometry it refers to cannot be read" % binder.Label)
    before = (_written_offset(binder), _context_value(binder),
              [(p, App.Placement(getattr(binder, p))) for p in (BODY_PROP, PLACE_PROP) if hasattr(binder, p)])
    if rides(binder):
        put_offset(binder, offset_now(binder))
    else:
        put_offset(binder, frame.inverse().multiply(motion).multiply(frame).multiply(before[0]))
    binder.enforceRecompute()
    return before


def put_offset(binder, offset):
    ride_from(binder, offset)
    support = binder.Support or []
    link_obj, host = support[0][0] if support else None, host_body(binder)
    want, now = compensation(binder, host, link_obj), App.Rotation(binder.Placement.Rotation)
    makes_faces = _makes_faces(binder)
    if not in_source_frame(binder) and not is_framed(binder):
        own = _compensation(binder, host, link_obj, True)
        if not makes_faces or not _same_turn(want.Rotation, now) or _same_turn(own.Rotation, now):
            read_in_source_frame(binder)
            want = own
    if not same_place(binder.Placement, want):
        binder.Placement = want
    return makes_faces and not _same_turn(want.Rotation, now)


def let_ride(binder, in_source=True):
    offset = offset_now(binder)
    if in_source and not is_framed(binder):
        read_in_source_frame(binder)
    ride_from(binder, offset)
    refresh_deep(binder)


def _makes_faces(binder):
    obj, subs = target_of(binder)
    if obj is None or not getattr(binder, "MakeFace", False):
        return False
    return obj.isDerivedFrom("Part::Part2DObject") or any(not s.split(".")[-1].startswith("Face") for s in subs)


def take_offset(binder, before, added):
    offset, way, stood = before
    if added and hasattr(binder, OFFSET_PROP):
        binder.removeProperty(OFFSET_PROP)
    elif hasattr(binder, OFFSET_PROP):
        setattr(binder, OFFSET_PROP, App.Placement(offset))
    for prop in (BODY_PROP, PLACE_PROP):
        if hasattr(binder, prop):
            if stood:
                setattr(binder, prop, dict(stood)[prop])
            else:
                binder.removeProperty(prop)
    if in_source_frame(binder):
        setattr(binder, CONTEXT_PROP, way)


def _same_turn(a, b):
    return abs((a.inverted() * b).Angle) <= 1e-9


def compensation(binder, host, link_obj):
    return _compensation(binder, host, link_obj, in_source_frame(binder))


def _compensation(binder, host, link_obj, in_source):
    frame = frame_of(binder)
    g = geometry.global_placement(host) if host is not None else App.Placement()
    if frame is not None:
        base = g.inverse().multiply(frame).multiply(_support_frame(binder, link_obj))
    elif in_source:
        above = context.parent_container(link_obj) if link_obj is not None else None
        base = g.inverse().multiply(geometry.global_placement(above) if above is not None else App.Placement())
    else:
        base = deep_placement(host, link_obj) if is_deep(binder) else App.Placement()
    moved = offset_world(binder)
    if moved is None:
        return base
    return g.inverse().multiply(moved).multiply(g).multiply(base)


def _mark_deep(binder, link_obj, body):
    if not hasattr(binder, DEEP_PROP):
        binder.addProperty("App::PropertyBool", DEEP_PROP, "HybridDesign",
                           "Links below the source's container: Placement compensates for it")
    setattr(binder, DEEP_PROP, True)
    binder.Placement = compensation(binder, body, link_obj)


def _unmark_deep(binder):
    if hasattr(binder, DEEP_PROP):
        setattr(binder, DEEP_PROP, False)
    if is_compensated(binder):
        support = binder.Support or []
        binder.Placement = compensation(binder, host_body(binder), support[0][0] if support else None)
    else:
        binder.Placement = App.Placement()


def _placement_differs(a, b, tol=1e-9):
    if (a.Base - b.Base).Length > tol:
        return True
    qa, qb = a.Rotation.Q, b.Rotation.Q
    return min(sum((x - y) ** 2 for x, y in zip(qa, qb)),
               sum((x + y) ** 2 for x, y in zip(qa, qb))) ** 0.5 > tol


def refresh_deep(binder, body=None):
    if not is_compensated(binder):
        return False
    support = binder.Support or []
    if not support or support[0][0] is None:
        return False
    if rides(binder):
        was = App.Placement(binder.Placement)
        put_offset(binder, offset_now(binder))
        if same_place(was, binder.Placement):
            return False
        binder.enforceRecompute()
        return True
    host = body if body is not None else host_body(binder)
    want = compensation(binder, host, support[0][0])
    if not _placement_differs(binder.Placement, want):
        return False
    binder.Placement = want
    binder.enforceRecompute()
    return True


def refresh_riding(doc):
    for binder in all_auto_binders(doc):
        if rides(binder):
            try:
                refresh_deep(binder)
            except Exception as exc:
                log("%s: its place in its body was not worked out: %s" % (binder.Label, exc))


def refresh_deep_all(doc):
    return [b for b in all_auto_binders(doc, static=True)
            if is_compensated(b) and refresh_deep(b)]


PIN_PROP = "HD_Pin"
PIN_OFFSET_PROP = "HD_PinOffset"
PIN_REF_PROP = "HD_PinRef"
PIN_SRC_PROP = "HD_PinSource"


def attached_to_reference(obj):
    if obj is None or is_auto_binder(obj):
        return None
    support = getattr(obj, "AttachmentSupport", None)
    if not support or getattr(obj, "MapMode", "Deactivated") in ("", "Deactivated"):
        return None
    link = support[0][0]
    if not is_auto_binder(link) or is_static(link):
        return None
    return link


def source_frame(binder):
    frame = _raw_source_frame(binder)
    offset = offset_of(binder)
    if frame is None or offset is None:
        return frame
    return frame.multiply(offset)


def _attachment_key(obj):
    parts = []
    for link, subs in (getattr(obj, "AttachmentSupport", None) or []):
        if isinstance(subs, str):
            subs = [subs]
        parts.append("%s:%s" % (getattr(link, "Name", "?"), ",".join(x for x in (subs or []) if x)))
    return "|".join(parts) + "#" + str(getattr(obj, "MapMode", ""))


def _ensure_pin_props(obj):
    if not hasattr(obj, PIN_PROP):
        obj.addProperty("App::PropertyPlacement", PIN_PROP, "HybridDesign",
                        "Where this drawing sits in the frame of the geometry it was drawn on")
        obj.addProperty("App::PropertyPlacement", PIN_OFFSET_PROP, "HybridDesign",
                        "The attachment offset HybridDesign wrote to hold the pin")
        obj.addProperty("App::PropertyString", PIN_REF_PROP, "HybridDesign",
                        "The attachment the pin was taken against")


def is_pinned(obj):
    return obj is not None and hasattr(obj, PIN_PROP) and bool(getattr(obj, PIN_REF_PROP, ""))


def pin(obj):
    binder = attached_to_reference(obj)
    if binder is None:
        return False
    src = source_frame(binder)
    if src is None:
        return False
    if context_stale(binder) or (reference_error(binder) or 0.0) > 1e-6:
        return False
    _ensure_pin_props(obj)
    touched = "Touched" in obj.State
    setattr(obj, PIN_PROP, src.inverse().multiply(geometry.global_placement(obj)))
    setattr(obj, PIN_OFFSET_PROP, App.Placement(obj.AttachmentOffset))
    setattr(obj, PIN_REF_PROP, _attachment_key(obj))
    _record_source(obj, src)
    if not touched:
        obj.purgeTouched()
    return True


def _record_source(obj, src):
    if not hasattr(obj, PIN_SRC_PROP):
        obj.addProperty("App::PropertyPlacement", PIN_SRC_PROP, "HybridDesign",
                        "The source's frame when this drawing last took its place on it")
    if _placement_differs(getattr(obj, PIN_SRC_PROP), src):
        setattr(obj, PIN_SRC_PROP, App.Placement(src))


def _attached_frame(obj):
    import Part
    engine = Part.AttachEngine(getattr(obj, "AttacherType", "Attacher::AttachEngine3D"))
    engine.readParametersFromFeature(obj)
    engine.AttachmentOffset = App.Placement()
    return engine.calculateAttachedPlacement(obj.Placement)


def follow(binder):
    src = source_frame(binder)
    if src is None:
        return []
    moved = []
    for obj in drawings_on(binder):
        try:
            if not is_pinned(obj):
                continue
            then = App.Placement(getattr(obj, PIN_SRC_PROP)) if hasattr(obj, PIN_SRC_PROP) else src
            if _attachment_key(obj) != getattr(obj, PIN_REF_PROP) \
                    or _placement_differs(obj.AttachmentOffset, getattr(obj, PIN_OFFSET_PROP)):
                setattr(obj, PIN_PROP, then.inverse().multiply(geometry.global_placement(obj)))
                setattr(obj, PIN_OFFSET_PROP, App.Placement(obj.AttachmentOffset))
                setattr(obj, PIN_REF_PROP, _attachment_key(obj))
            attached = _attached_frame(obj)
            if attached is None:
                continue
            g_host = geometry.global_placement(obj).multiply(obj.Placement.inverse())
            want = _on_its_face(obj, g_host.multiply(attached), src.multiply(getattr(obj, PIN_PROP)))
            offset = attached.inverse().multiply(g_host.inverse()).multiply(want)
            _record_source(obj, src)
            if _placement_differs(offset, obj.AttachmentOffset):
                obj.AttachmentOffset = offset
                setattr(obj, PIN_OFFSET_PROP, App.Placement(offset))
                moved.append(obj)
        except Exception as exc:
            log("follow(%s): %s" % (getattr(obj, "Name", "?"), exc))
    return moved


class _PinFollow(object):
    def slotRecomputedObject(self, obj):
        try:
            if is_auto_binder(obj) and not is_static(obj) and any(is_pinned(d) for d in drawings_on(obj)):
                follow(obj)
        except Exception as exc:
            log("pin follow: %s" % exc)


_pin_follow = [None]


def install_pin_follow():
    if _pin_follow[0] is not None:
        return
    from hybriddesign import main_thread
    obs = _PinFollow()
    main_thread.add_app_observer(obs)
    _pin_follow[0] = obs


TOOL_KEY_SUFFIX = "|tool"


def crosses_files(binder):
    try:
        own = binder.Document.Name
        support = binder.Support or []
    except Exception:
        return False
    for entry in support:
        obj = entry[0] if isinstance(entry, (tuple, list)) else entry
        try:
            if obj is not None and obj.Document.Name != own:
                return True
        except Exception:
            continue
    return False


def used_whole(binder):
    return is_framed(binder) or str(getattr(binder, KEY_PROP, "")).endswith(TOOL_KEY_SUFFIX)


def carries_foreign_names(binder):
    if not is_auto_binder(binder) or is_static(binder) or not used_whole(binder) or not crosses_files(binder):
        return False
    try:
        shape = binder.Shape
        return not shape.isNull() and (shape.ElementMapSize > 0 or shape.Hasher is not None)
    except Exception:
        return False


def drop_foreign_names(binder, purge=False):
    if not carries_foreign_names(binder):
        return False
    from hybriddesign.ops import scratch
    shape = binder.Shape
    bare = scratch.mapless(shape, copy_geometry=False)
    if bare is None:
        return False
    try:
        bare.Tag = 0
    except Exception:
        pass
    touched = "Touched" in binder.State
    binder.Shape = bare
    if purge and not touched:
        binder.purgeTouched()
    return True


def _follow_frame(binder):
    if not is_auto_binder(binder) or is_static(binder) or not is_framed(binder):
        return False
    support = binder.Support or []
    if not support or support[0][0] is None:
        return False
    want = compensation(binder, host_body(binder), support[0][0])
    if not _placement_differs(binder.Placement, want):
        return False
    binder.Placement = want
    return True


class _ForeignNames(object):
    def slotRecomputedObject(self, obj):
        try:
            if _follow_frame(obj):
                log("%s follows its source: compensation of now (%s)" % (obj.Label, obj.Document.Name))
        except Exception as exc:
            log("frame of %s: %s" % (getattr(obj, "Name", "?"), exc))
        try:
            if drop_foreign_names(obj):
                log("names of another file taken off %s (%s)" % (obj.Label, obj.Document.Name))
        except Exception as exc:
            log("foreign names of %s: %s" % (getattr(obj, "Name", "?"), exc))


_foreign_names = [None]


def install_foreign_names():
    if _foreign_names[0] is not None:
        return
    from hybriddesign import main_thread
    obs = _ForeignNames()
    main_thread.add_app_observer(obs)
    _foreign_names[0] = obs


def pin_drawings(body):
    done = []
    for obj in (getattr(body, "Group", None) or body.OutList):
        try:
            if not is_pinned(obj) and pin(obj):
                done.append(obj)
        except Exception as exc:
            log("pin(%s): %s" % (getattr(obj, "Name", "?"), exc))
    return done


def drawings_on(binder):
    return [o for o in binder.InList if attached_to_reference(o) is binder]


def _on_its_face(obj, attached, want):
    if getattr(obj, "MapMode", "") != "FlatFace":
        return want
    held = getattr(obj, PIN_OFFSET_PROP)
    offset = attached.inverse().multiply(want)
    up = App.Vector(0, 0, 1)
    was, now = held.Rotation.multVec(up), offset.Rotation.multVec(up)
    if was.dot(now) <= 0:
        return want
    turn = App.Rotation(now, was).multiply(offset.Rotation)
    place = App.Placement(App.Vector(offset.Base.x, offset.Base.y, held.Base.z), turn)
    return attached.multiply(place) if _placement_differs(place, offset) else want


def pinned_placement(obj):
    if not is_pinned(obj):
        return None
    binder = attached_to_reference(obj)
    if binder is None:
        return None
    src = source_frame(binder)
    if src is None:
        return None
    attached = geometry.global_placement(obj).multiply(obj.AttachmentOffset.inverse())
    return _on_its_face(obj, attached, src.multiply(getattr(obj, PIN_PROP)))


def _probe_points(obj):
    pts = [App.Vector(0, 0, 0), App.Vector(10, 0, 0), App.Vector(0, 10, 0)]
    try:
        sh = obj.Shape.copy()
        sh.Placement = App.Placement()
        box = sh.BoundBox
        if box.XLength + box.YLength + box.ZLength > 1e-9:
            pts = [App.Vector(x, y, z) for x in (box.XMin, box.XMax)
                   for y in (box.YMin, box.YMax) for z in (box.ZMin, box.ZMax)]
    except Exception:
        pass
    return pts


def pin_error(obj):
    want = pinned_placement(obj)
    if want is None:
        return None
    try:
        got = geometry.global_placement(obj)
        return max((want.multVec(p) - got.multVec(p)).Length for p in _probe_points(obj))
    except Exception as exc:
        log("pin_error(%s): %s" % (getattr(obj, "Name", "?"), exc))
        return None


def refresh_pin(obj):
    if not is_pinned(obj):
        return False
    binder = attached_to_reference(obj)
    if binder is None:
        return False
    if _attachment_key(obj) != getattr(obj, PIN_REF_PROP) \
            or _placement_differs(obj.AttachmentOffset, getattr(obj, PIN_OFFSET_PROP)):
        pin(obj)
        return False
    want = pinned_placement(obj)
    return False if want is None else hold_world(obj, want)


def hold_world(obj, want):
    g_host = geometry.global_placement(obj).multiply(obj.Placement.inverse())
    attached = obj.Placement.multiply(obj.AttachmentOffset.inverse())
    offset = attached.inverse().multiply(g_host.inverse()).multiply(want)
    if not _placement_differs(offset, obj.AttachmentOffset):
        return False
    obj.AttachmentOffset = offset
    if hasattr(obj, PIN_OFFSET_PROP):
        setattr(obj, PIN_OFFSET_PROP, App.Placement(offset))
    obj.enforceRecompute()
    return True


def refresh_pins(doc):
    return [o for o in doc.Objects if is_pinned(o) and refresh_pin(o)]


def slipped_drawings(doc, tol=1e-6):
    out = []
    for obj in doc.Objects:
        if not is_pinned(obj):
            continue
        err = pin_error(obj)
        if err is not None and err > tol:
            out.append(Slipped(obj, err, []))
    return out


def _snapshot_placement(body, binder):
    return geometry.global_placement(body).inverse().multiply(binder.Placement)


def _snapshot_binder(body, obj, subs, make_face, key, label, into_body=True):
    doc = body.Document
    link_obj, paths = link_for(body, obj, subs)
    b = doc.addObject(BINDER_TYPE, "HDRef")
    _bullseye(b)
    b.Label = label.replace("ref:", "ref (static):", 1)
    b.Support = [(link_obj, tuple(paths))]
    b.Relative = True
    b.BindMode = "Synchronized"
    b.Fuse = False
    b.MakeFace = bool(make_face)
    doc.recompute([b])
    if "Invalid" in b.State or b.Shape.isNull():
        doc.removeObject(b.Name)
        raise HDError("Reference to %s produced no geometry" % obj.Label)
    b.BindMode = "Detached"
    doc.recompute([b])
    if b.Support:
        b.Support = []
    b.addProperty("App::PropertyBool", AUTO_PROP, "HybridDesign", "Created automatically by HybridDesign")
    b.addProperty("App::PropertyString", KEY_PROP, "HybridDesign", "Reference key")
    b.addProperty("App::PropertyBool", STATIC_PROP, "HybridDesign", "One-time copy: does not follow the source")
    setattr(b, AUTO_PROP, True)
    setattr(b, KEY_PROP, key)
    setattr(b, STATIC_PROP, True)
    b.Placement = _snapshot_placement(body, b)
    if into_body:
        body.addObject(b)
    b.Visibility = False
    if App.GuiUp and b.ViewObject is not None:
        b.ViewObject.Visibility = False
    doc.recompute([b])
    warn("%s: the shape of %s is already built from %s, so this reference cannot follow it - it is a one-time "
         "copy of %s as it is now. Reference an earlier feature or sketch of %s instead and it stays live."
         % (b.Label, obj.Label, body.Label, obj.Label, link_obj.Label))
    return b


def split_path(path):
    steps = [s for s in path.split(".") if not s.startswith((";", "?"))]
    return ".".join(steps[:-1] + [""]), steps[-1]


def as_shown(body, root, paths, place=None):
    from hybriddesign.ops import scratch
    prefix = split_path(paths[0])[0]
    source = root.getSubObject(prefix, retType=1) if prefix else root
    elements = [element for element in (split_path(path)[1] for path in paths) if element]
    copies = [scratch.planted(root.getSubObject(path)) for path in paths]
    shape = copies[0] if len(copies) == 1 else Part.makeCompound(copies)
    names = [_name_in(shape, copy) for copy in copies] if elements else []
    b = body.Document.addObject(BINDER_TYPE, "HDRef")
    b.Label = _label_for(source, elements).replace("ref:", "ref (static):", 1)
    b.BindMode = "Detached"
    b.Shape = shape
    if place is not None:
        b.Placement = place.multiply(b.Placement)
    b.addProperty("App::PropertyBool", AUTO_PROP, "HybridDesign", "Created automatically by HybridDesign")
    b.addProperty("App::PropertyString", KEY_PROP, "HybridDesign", "Reference key")
    b.addProperty("App::PropertyBool", STATIC_PROP, "HybridDesign", "One-time copy: does not follow the source")
    setattr(b, AUTO_PROP, True)
    setattr(b, KEY_PROP, make_key(source, elements, False))
    setattr(b, STATIC_PROP, True)
    b.Placement = _snapshot_placement(body, b)
    body.addObject(b)
    b.Visibility = False
    if App.GuiUp and b.ViewObject is not None:
        b.ViewObject.Visibility = False
        hide_in_tree(b)
    body.Document.recompute([b])
    return b, names


FOLLOWS_PROP, STOOD_PROP = "HD_FollowsFile", "HD_StoodAt"


def follows_file(obj):
    return obj is not None and bool(getattr(obj, FOLLOWS_PROP, ""))


def followed_trouble(binder):
    import os
    path = getattr(binder, FOLLOWS_PROP, "")
    if not path:
        return ""
    support = [(obj, subs) for obj, subs in (binder.Support or []) if obj is not None]
    if not support:
        return "%s is not there: the face taken from it stays as it was last seen" % os.path.basename(path)
    lost = any(not sub or "?" in sub for _obj, subs in support for sub in subs or ("",))
    if lost and any("Invalid" in user.State for user in binder.InList if not context.is_container(user)) or "Invalid" in binder.State or binder.Shape.isNull():
        return "the face taken from %s is gone there: pick another one for what is built on it" % os.path.basename(path)
    return ""


def stop_following(binder):
    if not follows_file(binder):
        raise HDError("%s follows no other file" % getattr(binder, "Label", binder))
    stood = App.Placement(binder.Placement)
    freeze(binder)
    if not binder.Placement.isSame(stood, 1e-12):
        binder.Placement = stood
    setattr(binder, FOLLOWS_PROP, "")
    return binder


def closes_a_circle(body, source):
    if source.Document is body.Document:
        return False
    seen, left = set(), [source.Document]
    while left:
        doc = left.pop()
        if doc.Name in seen:
            continue
        seen.add(doc.Name)
        if doc is body.Document:
            return True
        left.extend(d for d in doc.getDependentDocuments(False) if d.Name not in seen)
    return False


def followed(body, root, path, place=None):
    prefix, element = split_path(path)
    source = root.getSubObject(prefix, retType=1) if prefix else root
    if not element or source is None:
        raise HDError("Pick a face, an edge or a corner of the part")
    _check_external(body, source)
    if closes_a_circle(body, source):
        raise HDError("%s is built on %s already: a reference back would close a circle" % (
            source.Document.Label, body.Document.Label), "Take a copy of the face instead")
    shown = root.getSubObject(path)
    b = body.Document.addObject(BINDER_TYPE, "HDRef")
    try:
        b.Label = _label_for(source, [element])
        b.Relative, b.BindMode = False, "Synchronized"
        b.Support = [(source, (element,))]
        body.Document.recompute([b])
        raw = getattr(b.Shape, {"Face": "Faces", "Edge": "Edges", "Vertex": "Vertexes"}[element.rstrip("0123456789")])[0]
        b.Placement = shown.Placement.multiply(raw.Placement.inverse())
        if place is not None:
            b.Placement = place.multiply(b.Placement)
        b.addProperty("App::PropertyBool", AUTO_PROP, "HybridDesign", "Created automatically by HybridDesign")
        b.addProperty("App::PropertyString", KEY_PROP, "HybridDesign", "Reference key")
        b.addProperty("App::PropertyString", FOLLOWS_PROP, "HybridDesign", "The file of the part this follows")
        b.addProperty("App::PropertyMatrix", STOOD_PROP, "HybridDesign", "The file of the part, seen from this file, as "
                      "the assembly showed them when the reference was made")
        setattr(b, AUTO_PROP, True)
        setattr(b, KEY_PROP, make_key(source, [element], False))
        setattr(b, FOLLOWS_PROP, source.Document.FileName)
        setattr(b, STOOD_PROP, b.Placement.multiply(raw.Placement).multiply(
            source.getSubObject(element).Placement.inverse()).multiply(source.getGlobalPlacement().inverse()).toMatrix())
        b.Placement = _snapshot_placement(body, b)
        body.addObject(b)
        b.Visibility = False
        body.Document.recompute([b])
    except Exception:
        body.Document.removeObject(b.Name)
        raise
    return b, [element.rstrip("0123456789") + "1"]


def _name_in(shape, element):
    kind, rows = {"Face": ("Face", shape.Faces), "Vertex": ("Vertex", shape.Vertexes)}.get(element.ShapeType,
                                                                                         ("Edge", shape.Edges))
    return next("%s%d" % (kind, i) for i, row in enumerate(rows, 1) if row.isSame(element))


def resolve(body, obj, subs=None, make_face=None):
    obj, subs = normalize(obj, subs)
    if body is None or not context.is_body(body):
        raise HDError("A target body is required for the reference")
    if context.is_inside(body, obj):
        return Resolved(obj, subs)
    _check_external(body, obj)

    pin_drawings(body)
    repair_quietly(body)
    if make_face is None:
        make_face = _needs_face(obj, subs)
    key = make_key(obj, subs, make_face)
    link_obj, paths, deep = acyclic_link_for(body, obj, subs)
    if link_obj is None:
        if free_the_loop(body, obj, subs):
            link_obj, paths, deep = acyclic_link_for(body, obj, subs)
    if link_obj is None:
        for b in auto_binders(body):
            if is_static(b) and has_key(b, key):
                return Resolved(b, map_subs(b, obj, subs) if subs else [], b, False)
        binder = _snapshot_binder(body, obj, subs, make_face, key, _label_for(obj, subs))
        return Resolved(binder, map_subs(binder, obj, subs) if subs else [], binder, True)
    binder = None
    for b in auto_binders(body):
        if is_static(b) or not is_auto_binder(b):
            continue
        if has_offset(b):
            continue
        if _same_support(b, link_obj, paths, make_face):
            binder = b
            break
    created = False
    if binder is None:
        binder = _new_binder(body.Document, _label_for(obj, subs), obj, subs, make_face, key,
                             target=body, link=(link_obj, paths), deep=deep, host=body)
        body.addObject(binder)
        settle_context(binder)
        created = True
        log("auto-binder %s in %s -> %s %s%s" % (binder.Name, body.Label, obj.Label, subs,
                                                 " (deep link to %s)" % link_obj.Label if deep else ""))
    def _discard():
        if created:
            name = binder.Name
            try:
                body.Document.removeObject(name)
            except Exception as exc:
                warn("the automatic reference %s made for %s could not be removed: %s" % (name, obj.Label, exc))

    try:
        body.Document.recompute([binder])
    except Exception as exc:
        _discard()
        raise HDError("Reference to %s failed: %s" % (obj.Label, exc))
    if "Invalid" in binder.State or binder.Shape.isNull():
        _discard()
        raise HDError("Reference to %s produced no geometry" % obj.Label,
                      "Check that the referenced element still exists")

    elsewhere = _bound_elsewhere(binder, obj, subs)
    if elsewhere:
        log("auto-binder %s for %s %s bound %s" % (binder.Name, obj.Label, subs, elsewhere))
        _discard()

        body_owner = context.body_of(obj)
        owner = body_owner or context.parent_container(obj) or obj
        hint = "Nothing was changed. Pick a face or an edge of %s in the view instead" % owner.Label
        if body_owner is not None:
            hint += ", or double-click %s to work in it" % owner.Label
        raise HDError("The reference to %s%s was bound to %s instead" % (obj.Label, " %s" % ", ".join(subs) if subs else "",
                                                                        elsewhere), hint)
    if obj.TypeId in PLANE_TYPES and not subs:
        held = _not_one_flat_face(binder.Shape)
        if held:
            log("auto-binder %s for the plane %s holds %s" % (binder.Name, obj.Label, held))
            _discard()
            raise HDError("The reference to the plane %s holds %s, not one flat face" % (obj.Label, held),
                          "Pick a flat face, or a plane of the active body")
    local_subs = map_subs(binder, obj, subs) if subs else []
    return Resolved(binder, local_subs, binder, created)


PLANE_KEY_SUFFIX = "|plane"
PLANE_REF_TOL = 1e-6


def _plane_ref_label(plane):
    owner = context.body_of(plane) or context.parent_container(plane)
    if owner is None or owner is plane:
        return "ref: %s" % plane.Label
    return "ref: %s %s" % (owner.Label, plane.Label)


def _leads_to(binder, obj):
    got, got_subs = target_of(binder)
    return (got is not None and got.Document.Name == obj.Document.Name and got.Name == obj.Name
            and not got_subs)


def resolve_plane(body, plane, before=None):
    if body is None or not context.is_body(body):
        raise HDError("A target body is required for the reference")
    if plane is None or getattr(plane, "TypeId", "") not in PLANE_TYPES:
        raise HDError("%s is not a plane" % getattr(plane, "Label", plane), "Pick an origin plane or a datum plane")
    if context.is_inside(body, plane):
        return Resolved(plane, [])
    if plane.Document is not body.Document:
        raise HDError("%s is in %s, another file than %s where the sketch goes (into %s)"
                      % (plane.Label, plane.Document.Label, body.Document.Label, body.Label),
                      "Pick a plane or a face of %s" % body.Document.Label)
    _check_cycle(body, plane)
    doc = body.Document
    for b in auto_binders(body):
        if not is_plane_reference(b) or not bool(getattr(b, "TraceSupport", False)) or not _leads_to(b, plane):
            continue
        err = plane_frame_error(b)
        if err is not None and err <= PLANE_REF_TOL:
            return Resolved(b, [], b, False)
        log("plane reference %s in %s is %s mm off %s: a new one is made"
            % (b.Name, body.Label, "?" if err is None else "%.9f" % err, plane.Label))
    if before is not None and any(o is before for o in body.Group):
        binder = doc.addObject(PLANE_REF_TYPE, "HDRef")
        try:
            body.insertObject(binder, before, False)
        except Exception as exc:
            name = binder.Name
            try:
                doc.removeObject(name)
            except Exception as gone:
                warn("the automatic reference %s made for %s could not be removed: %s" % (name, plane.Label, gone))
            raise HDError("Reference to %s could not be put into %s: %s" % (plane.Label, body.Label, exc))
    else:
        binder = body.newObject(PLANE_REF_TYPE, "HDRef")
    name = binder.Name

    def _discard():
        try:
            doc.removeObject(name)
        except Exception as exc:
            warn("the automatic reference %s made for %s could not be removed: %s" % (name, plane.Label, exc))

    try:
        binder.Label = _plane_ref_label(plane)
        binder.Support = [(plane, "")]
        binder.TraceSupport = True
        binder.addProperty("App::PropertyBool", AUTO_PROP, "HybridDesign", "Created automatically by HybridDesign")
        binder.addProperty("App::PropertyString", KEY_PROP, "HybridDesign", "Reference key")
        setattr(binder, AUTO_PROP, True)
        setattr(binder, KEY_PROP, make_key(plane, [], False) + PLANE_KEY_SUFFIX)
        binder.Visibility = False
        if App.GuiUp and binder.ViewObject is not None:
            binder.ViewObject.Visibility = False
            hide_in_tree(binder)
        doc.recompute([binder])
    except Exception as exc:
        _discard()
        raise HDError("Reference to %s failed: %s" % (plane.Label, exc))
    log("plane reference %s in %s -> %s" % (name, body.Label, plane.Label))
    if "Invalid" in binder.State or binder.Shape.isNull():
        _discard()
        raise HDError("Reference to %s produced no geometry" % plane.Label,
                      "Check that the referenced element still exists")
    elsewhere = _bound_elsewhere(binder, plane, [])
    held = "" if elsewhere else _not_one_flat_face(binder.Shape)
    err = None if (elsewhere or held) else plane_frame_error(binder)
    if elsewhere or held or err is None or err > PLANE_REF_TOL:
        why = ("was bound to %s instead" % elsewhere if elsewhere else
               "holds %s, not one flat face" % held if held else
               "could not be measured against the plane" if err is None else
               "stands %.6f mm off the plane" % err)
        log("plane reference %s for %s %s" % (name, plane.Label, why))
        _discard()
        raise HDError("The reference to the plane %s %s" % (plane.Label, why),
                      "Nothing was changed. Pick a flat face, or a plane of the active body")
    return Resolved(binder, [], binder, True)


def old_plane_key(binder):
    parts = str(getattr(binder, KEY_PROP, "") or "").split("|")
    if len(parts) != 4 or not parts[1] or parts[2] or parts[3] != "0":
        return ""
    return parts[1]


def _live_tail(binder):
    support = list(binder.Support or [])
    if len(support) != 1 or support[0][0] is None:
        return None, "its Support names %s" % ("nothing" if not support else "%d entries" % len(support))
    link_obj, paths = support[0]
    paths = [p for p in ([paths] if isinstance(paths, str) else list(paths or [])) if p] or [""]
    tail = None
    for path in paths:
        if not path:
            got = link_obj
        else:
            try:
                got = link_obj.getSubObject(path, retType=1)
            except Exception as exc:
                return None, "its Support path %s.%s cannot be followed (%s)" % (link_obj.Label, path, exc)
        if isinstance(got, tuple):
            got = got[0] if got else None
        if got is None:
            return None, "its Support path %s.%s leads to nothing" % (link_obj.Label, path)
        if tail is None:
            tail = got
        elif _object_key(got) != _object_key(tail):
            return None, "its Support leads to %s and to %s" % (tail.Label, got.Label)
    return tail, ""


def _other_open_document(name, own):
    if not name or name == own.Name:
        return None
    return App.listDocuments().get(name)


def requested_object(binder):
    if not is_auto_binder(binder):
        return None, [], "%s is not an automatic reference" % getattr(binder, "Label", binder), False
    parts = str(getattr(binder, KEY_PROP, "") or "").split("|")
    if len(parts) != 4 or not parts[1]:
        return None, [], "its key %r does not name an object" % getattr(binder, KEY_PROP, ""), False
    doc_name, name, subs_text, _face = parts
    subs = [s for s in subs_text.split(",") if s]
    old = old_plane_key(binder) == name
    tail, why = _live_tail(binder)
    if tail is None:
        support = list(binder.Support or [])
        entry = support[0][0] if len(support) == 1 else None
        foreign = entry is not None and entry.Document is not binder.Document
        if foreign:
            why = "it leads into another file (%s)" % entry.Document.Label
        return None, [], why, old and foreign
    if tail.Document is not binder.Document:
        return None, [], "it leads into another file (%s)" % tail.Document.Label, old
    other = _other_open_document(doc_name, binder.Document)
    if other is not None:
        return None, [], "it was made for %s of another file (%s)" % (name, other.Label), old
    obj = binder.Document.getObject(name)
    if obj is None:
        return None, [], "%s, which it was made for, is no longer in %s" % (name, binder.Document.Label), old
    if _object_key(tail) not in set(_object_key(o) for o in _ancestors(obj)):
        return None, [], "its Support leads to %s, which does not hold %s" % (tail.Label, obj.Label), False
    return obj, subs, "", False


def plane_reference_defect(binder, plane):
    elsewhere = _bound_elsewhere(binder, plane, []) if plane is not None else ""
    if elsewhere:
        return "it was bound to %s instead of %s" % (elsewhere, plane.Label)
    try:
        held = _not_one_flat_face(binder.Shape)
    except Exception as exc:
        return "its shape cannot be read (%s)" % exc
    return "it holds %s, not one flat face" % held if held else ""


def reference_users(binder):
    return _binder_users(binder, host_body(binder))


def _frame_key(frame):
    p = App.Placement(frame)
    return "frame:" + ",".join("%.9g" % v for v in (tuple(p.Base) + tuple(p.Rotation.Q)))


def resolve_placed(body, obj, subs=None, frame=None, make_face=None):
    from hybriddesign.ops import placed
    if frame is None:
        return resolve(body, obj, subs, make_face)
    if placed.is_identity(frame):
        try:
            same_file = obj.Document.Name == body.Document.Name
        except Exception:
            same_file = True
        if same_file:
            return resolve(body, obj, subs, make_face)
    obj, subs = normalize(obj, subs)
    if body is None or not context.is_body(body):
        raise HDError("A target body is required for the reference")
    _check_external(body, obj)
    pin_drawings(body)
    repair_quietly(body)
    if make_face is None:
        make_face = _needs_face(obj, subs)
    link_obj, paths, deep = framed_link_for(body, obj, subs)
    if link_obj is None and free_the_loop(body, obj, subs):
        link_obj, paths, deep = framed_link_for(body, obj, subs)
    if link_obj is None:
        raise HDError("%s cannot follow %s: the shape of %s is already built from %s"
                      % (body.Label, obj.Label, obj.Label, body.Label),
                      "Draw the profile on a sketch that does not depend on %s" % body.Label)
    key = "%s|%s" % (make_key(obj, subs, make_face), _frame_key(frame))
    binder = None
    for b in auto_binders(body):
        if is_auto_binder(b) and not is_static(b) and not has_offset(b) and has_key(b, key) \
                and _same_support(b, link_obj, paths, make_face):
            binder = b
            break
    created = False
    if binder is None:
        binder = _new_binder(body.Document, _label_for(obj, subs), obj, subs, make_face, key,
                             target=body, link=(link_obj, paths), deep=False, host=body)
        binder.Relative = False
        binder.addProperty("App::PropertyPlacement", FRAME_PROP, "HybridDesign",
                           "Where an assembly placed the source's file relative to this one when the reference was "
                           "made", 0, True, True)
        setattr(binder, FRAME_PROP, App.Placement(frame))
        binder.Placement = compensation(binder, body, link_obj)
        body.addObject(binder)
        created = True
        log("auto-binder %s in %s -> %s#%s %s placed by %s" % (binder.Name, body.Label, obj.Document.Name, obj.Label,
                                                                subs, App.Placement(frame)))
    else:
        refresh_deep(binder, body=body)
    try:
        body.Document.recompute([binder])
    except Exception as exc:
        if created:
            body.Document.removeObject(binder.Name)
        raise HDError("Reference to %s failed: %s" % (obj.Label, exc))
    if "Invalid" in binder.State or binder.Shape.isNull():
        if created:
            body.Document.removeObject(binder.Name)
        raise HDError("Reference to %s produced no geometry" % obj.Label,
                      "Check that the referenced element still exists")
    err = reference_error(binder)
    if err is None or err > 1e-6:
        if created:
            body.Document.removeObject(binder.Name)
        raise HDError("The reference to %s of %s could not be placed where the assembly shows it (%s mm off)"
                      % (obj.Label, obj.Document.Label, "?" if err is None else "%.6f" % err),
                      "Report this with the files: nothing was changed")

    install_foreign_names()
    drop_foreign_names(binder, purge=True)
    return Resolved(binder, [], binder, created)


def tool_binder(target_body, obj, refine=None):
    if context.is_inside(target_body, obj):
        raise HDError("%s is already part of %s" % (obj.Label, target_body.Label))
    _check_external(target_body, obj)
    link_obj, paths, deep = acyclic_link_for(target_body, obj, [])
    if link_obj is None and free_the_loop(target_body, obj, []):
        link_obj, paths, deep = acyclic_link_for(target_body, obj, [])
    key = make_key(obj, [], False) + TOOL_KEY_SUFFIX
    if link_obj is None:
        return _snapshot_binder(target_body, obj, [], False, key, "ref: %s" % obj.Label, into_body=False)

    b = _new_binder(target_body.Document, "ref: %s" % obj.Label, obj, [], False, key,
                    target=target_body, link=(link_obj, paths), deep=deep, host=target_body, refine=refine)
    if crosses_files(b):
        install_foreign_names()
    return b


CONTEXT_PROP = "Context"


def _listing_boolean(binder):
    if context.parent_container(binder) is not None:
        return None
    for user in getattr(binder, "InList", None) or []:
        if user.isDerivedFrom("PartDesign::Boolean") and binder in (user.Group or []):
            return user
    return None


def _binder_path(binder):
    boolean = _listing_boolean(binder)
    chain = [binder] + _ancestors(boolean) if boolean is not None else _ancestors(binder)
    root = chain[-1]
    inner = [n.Name for n in reversed(chain[:-1])]
    return root, "".join(n + "." for n in inner)


def context_stale(binder):
    if binder is None or is_static(binder) or in_source_frame(binder):
        return False
    try:
        ctx = getattr(binder, CONTEXT_PROP)
    except Exception:
        return False
    if ctx is None or not isinstance(ctx, (tuple, list)) or len(ctx) != 2 or ctx[0] is None:
        return False
    root, path = _binder_path(binder)
    return ctx[0].Document is not binder.Document or ctx[0].Name != root.Name or str(ctx[1]) != path


def settle_context(binder):
    if binder is None or is_static(binder) or not getattr(binder, "Relative", False) or in_source_frame(binder):
        return False
    root, path = _binder_path(binder)
    if root is binder or not path:
        return False
    ctx = _context_value(binder)
    if ctx and ctx[0] is root and str(ctx[1]) == path:
        return False
    if root.getSubObject(path, retType=1) is not binder:
        return False
    setattr(binder, CONTEXT_PROP, (root, path))
    return True


def _walk(link_obj, path):
    node = link_obj
    doc = link_obj.Document
    parts = [p for p in str(path).split(".") if p]
    for i, part in enumerate(parts):
        child = doc.getObject(part)
        if child is None:
            return (node, part) if i == len(parts) - 1 else (None, "")
        node = child
    return node, ""


def target_of(binder):
    obj = None
    subs = []
    for link_obj, paths in (binder.Support or []):
        if link_obj is None:
            return None, []
        for path in (paths or [""]):
            tail, element = _walk(link_obj, path)
            if tail is None:
                return None, []
            if obj is None:
                obj = tail
            elif tail is not obj:
                return None, []
            if element:
                subs.append(element)
    return obj, subs


def host_body(binder):
    body = context.body_of(binder)
    if body is not None:
        return body
    node = context.parent_container(binder)
    seen = set()
    while node is not None and getattr(node, "Name", None) not in seen:
        seen.add(node.Name)
        if context.is_body(node):
            return node
        node = context.parent_container(node)

    for user in getattr(binder, "InList", None) or []:
        if user.isDerivedFrom("PartDesign::Boolean") and binder in (user.Group or []):
            body = context.body_of(user)
            if body is not None:
                return body
    return None


def all_auto_binders(doc, static=False):
    return [o for o in doc.Objects if is_auto_reference(o) and (static or not is_static(o))]


def _centre(shape):
    parts = shape.Faces or shape.Edges or shape.Vertexes
    if not parts:
        try:
            return shape.CenterOfMass
        except Exception:
            return shape.BoundBox.Center
    if len(parts) == 1:
        return _element_centre(parts[0])[0]
    total, acc = 0.0, App.Vector()
    for p in parts:
        c, w = _element_centre(p)
        acc = acc + c * w
        total += w
    return acc * (1.0 / total) if total else shape.BoundBox.Center


_ANALYTIC_SURFACES = ("Plane", "Cylinder", "Cone", "Sphere", "Toroid")


def _element_centre(p):
    kind = p.ShapeType
    if kind == "Vertex":
        return p.Point, 1.0
    if kind == "Face":
        try:
            surface = type(p.Surface).__name__
        except Exception:
            surface = ""
        if surface not in _ANALYTIC_SURFACES:
            try:
                u0, u1, v0, v1 = p.ParameterRange
                return p.valueAt(0.5 * (u0 + u1), 0.5 * (v0 + v1)), 1.0
            except Exception:
                pass
        return p.CenterOfMass, (p.Area or 1.0)
    return p.CenterOfMass, (getattr(p, "Length", 0.0) or 1.0)


def reference_error(binder):
    if is_plane_reference(binder):
        return plane_frame_error(binder)
    if binder is None or not is_auto_binder(binder) or is_static(binder):
        return None
    body = host_body(binder)
    obj, subs = target_of(binder)
    if body is None or obj is None:
        return None
    try:
        parts = [geometry.global_shape(obj, s) for s in subs] if subs else [geometry.global_shape(obj)]
        want = _centre(parts[0]) if len(parts) == 1 else _centre(Part.Compound(parts))
        frame = frame_of(binder)
        if frame is not None:
            want = frame.multVec(want)
        moved = offset_world(binder)
        if moved is not None:
            want = moved.multVec(want)
        shape = binder.Shape.copy()
        shape.Placement = geometry.global_placement(body).multiply(binder.Placement)
        return (want - _centre(shape)).Length
    except Exception as exc:
        log("reference_error(%s): %s" % (getattr(binder, "Name", "?"), exc))
        return None


PLANE_FRAME_POINTS = (App.Vector(0, 0, 0), App.Vector(10, 0, 0), App.Vector(0, 10, 0))


def plane_frame_error(binder):
    if not is_plane_reference(binder):
        return None
    obj, subs = target_of(binder)
    if obj is None or subs:
        return None
    try:
        want = geometry.global_placement(obj)
        got = geometry.global_placement(binder)
        return max((want.multVec(p) - got.multVec(p)).Length for p in PLANE_FRAME_POINTS)
    except Exception as exc:
        log("plane_frame_error(%s): %s" % (getattr(binder, "Name", "?"), exc))
        return None


def blocked_by(binder):
    body = host_body(binder)
    obj, subs = target_of(binder)
    if body is None or obj is None:
        return []
    try:
        if acyclic_link_for(body, obj, subs)[0] is not None:
            return []
        link_obj, _paths = link_for(body, obj, subs)
    except Exception:
        return []
    if link_obj is None or not would_cycle(body, link_obj):
        return []
    return [o for o in link_obj.OutListRecursive
            if is_auto_binder(o) and not is_static(o) and o is not binder
            and (body is o or body in o.OutListRecursive)]


FREEZE_COMMAND = "HD_FreezeReference"
MOVE_COMMAND = "HD_MoveToComponent"
COMPUTE_COMMAND = "HD_ComputeAll"


def command_menu_text(name):
    if not App.GuiUp:
        return None
    try:
        import FreeCADGui as Gui
        if name not in Gui.listCommands():
            return None
        info = Gui.Command.get(name).getInfo()
    except Exception:
        return None
    text = info.get("menuText") if isinstance(info, dict) else None
    return (text or name).replace("&", "")


class Broken(tuple):
    __slots__ = ()

    def __new__(cls, binder, error, blockers):
        return tuple.__new__(cls, (binder, float(error), list(blockers)))

    @property
    def binder(self):
        return self[0]

    @property
    def error(self):
        return self[1]

    @property
    def blocked_by(self):
        return self[2]

    @property
    def message(self):
        try:
            body = host_body(self.binder)
            where = " in %s" % body.Label if body is not None else ""
            if is_plane_reference(self.binder):
                target, _subs = target_of(self.binder)
                return ("%s%s stands %.6f mm off the plane %s it brings in. Recompute the document (%s); if it stays "
                        "off, check that plane" % (self.binder.Label, where, self.error,
                                                   target.Label if target is not None else "(not found)",
                                                   command_menu_text(COMPUTE_COMMAND) or "Compute All"))
            head = "%s%s is %.6f mm out of place" % (self.binder.Label, where, self.error)
            if not self.blocked_by:
                return ("%s and could not be re-pointed automatically. Check that its source still exists."
                        % head)
            names = ", ".join("%s%s" % (b.Label, (" in %s" % host_body(b).Label) if host_body(b) else "")
                              for b in self.blocked_by)
            obj, subs = target_of(self.binder)
            link_obj, _paths = link_for(body, obj, subs)
            owner = context.component_of(body)
            move_cmd = command_menu_text(MOVE_COMMAND)
            move = "move %s into %s as well%s" % (
                owner.Label if owner is not None else (body.Label if body is not None else "it"),
                link_obj.Label, (" (%s)" % move_cmd) if move_cmd else "")
            lead = ("%s: re-pointing it at %s would make a circular reference, because %s points back the "
                    "other way. " % (head, link_obj.Label, names))
            freeze_cmd = command_menu_text(FREEZE_COMMAND)
            if freeze_cmd:
                return ("%sEither %s on %s - it then stops following its own source - or %s."
                        % (lead, freeze_cmd, names, move))
            return "%s%s%s: the reference then follows it again." % (lead, move[0].upper(), move[1:])
        except Exception as exc:
            return "a reference is %.6f mm out of place (%s)" % (self.error, exc)

    def __repr__(self):
        return "Broken(%s, %.6f mm, blocked_by=%s)" % (
            getattr(self.binder, "Label", "?"), self.error, [getattr(b, "Label", "?") for b in self.blocked_by])


class Slipped(Broken):
    __slots__ = ()

    @property
    def message(self):
        try:
            body = context.body_of(self.binder)
            where = " in %s" % body.Label if body is not None else ""
            binder = attached_to_reference(self.binder)
            on = " (%s)" % binder.Label if binder is not None else ""
            clean = command_menu_text(CLEAN_COMMAND)
            return ("%s%s has slid %.6f mm across the face it was drawn on%s - the reference itself is "
                    "right, the drawing is not. %s puts it back where you drew it."
                    % (self.binder.Label, where, self.error, on, clean or "Clean References"))
        except Exception as exc:
            return "a drawing is %.6f mm off the face it was drawn on (%s)" % (self.error, exc)


def broken_references(doc, tol=1e-6):
    out = []
    for b in all_auto_binders(doc):
        err = reference_error(b)
        if err is not None and err > tol:
            out.append(Broken(b, err, blocked_by(b)))
    out.extend(slipped_drawings(doc, tol))
    return out


def rebind(binder, *, body=None):
    if binder is None or not is_auto_binder(binder) or is_static(binder):
        return False
    target = body if body is not None else host_body(binder)
    changed = False
    if target is not None and is_framed(binder):
        changed = refresh_deep(binder, body=target)
    elif target is not None:
        obj, subs = target_of(binder)
        if obj is not None:
            try:
                link_obj, paths, deep = acyclic_link_for(target, obj, subs)
            except Exception as exc:
                log("rebind %s: %s" % (binder.Name, exc))
                link_obj = None
            if link_obj is not None:
                if not _same_support(binder, link_obj, paths, binder.MakeFace):
                    binder.Support = [(link_obj, tuple(paths))]
                    if in_source_frame(binder):
                        read_in_source_frame(binder)
                    changed = True
                if deep:
                    if not is_deep(binder):
                        _mark_deep(binder, link_obj, target)
                        changed = True
                    elif refresh_deep(binder, body=target):
                        changed = True
                elif is_deep(binder):
                    _unmark_deep(binder)
                    changed = True
                elif is_compensated(binder) and refresh_deep(binder, body=target):
                    changed = True
    if context_stale(binder):
        if not settle_context(binder):
            setattr(binder, CONTEXT_PROP, None)
        changed = True
    if changed:
        binder.enforceRecompute()
        log("rebind %s in %s" % (binder.Label, target.Label if target is not None else "?"))
    return changed


def rebind_body(body):
    return [b for b in auto_binders(body) if rebind(b, body=body)]


CLEAN_COMMAND = "HD_CleanReferences"
REPAIR_MOVE_TOL = 1e-6


def _binder_users(binder, body):
    return [u for u in binder.InList if u is not body and u.TypeId != "App::Origin"]


def _context_value(binder):
    try:
        return getattr(binder, CONTEXT_PROP)
    except Exception:
        return None


def _world_centre(binder):
    try:
        shape = binder.Shape
        if shape is None or shape.isNull():
            return None
        sh = shape.copy()
        sh.Placement = geometry.global_placement(binder)
        return _centre(sh)
    except Exception:
        return None


def _world_points(obj):
    try:
        shape = obj.Shape
        if shape is None or shape.isNull():
            return []
        sh = shape.copy()
        sh.Placement = geometry.global_placement(obj)
        box = sh.BoundBox
        return [App.Vector(x, y, z) for x in (box.XMin, box.XMax)
                for y in (box.YMin, box.YMax) for z in (box.ZMin, box.ZMax)]
    except Exception:
        return []


def _apart(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    return max((p - q).Length for p, q in zip(a, b))


def _furthest_mover(before, after):
    worst, worst_obj = 0.0, None
    for name, (obj, pts) in before.items():
        if name not in after:
            continue
        moved = _apart(pts, after[name][1])
        if moved > worst:
            worst, worst_obj = moved, obj
    return worst_obj, worst


def _watch(objs):
    return dict((o.Name, (o, _world_points(o))) for o in objs)


def state_of(binder):
    return list(binder.Support), _context_value(binder), App.Placement(binder.Placement), is_deep(binder)


def put_state(binder, state):
    _restore(binder, *state)


def _restore(binder, support, ctx, placement, deep):
    binder.Support = support
    try:
        setattr(binder, CONTEXT_PROP, ctx)
    except Exception:
        pass
    binder.Placement = placement
    if hasattr(binder, DEEP_PROP):
        setattr(binder, DEEP_PROP, deep)
    binder.enforceRecompute()


def repair_quietly(body):
    doc = body.Document
    snapshot = {}
    for b in auto_binders(body):
        if not is_auto_binder(b):
            continue
        snapshot[b.Name] = (list(b.Support), _context_value(b), App.Placement(b.Placement),
                            is_deep(b), _world_centre(b), _binder_users(b, body))
    repaired = rebind_body(body)
    if not repaired:
        return []

    drawn = _watch([body] + [u for _n, snap in snapshot.items() for u in snap[5]])
    doc.recompute()
    kept, refused = [], []
    for b in repaired:
        support, ctx, plc, deep, was, users = snapshot.get(b.Name, (None, None, None, False, None, []))
        now = _world_centre(b)
        moved = (now - was).Length if (now is not None and was is not None) else 0.0
        if users and moved > REPAIR_MOVE_TOL:
            _restore(b, support, ctx, plc, deep)
            refused.append((b, moved))
        else:
            kept.append(b)
    if refused:
        repaired_state = _watch([obj for obj, _pts in drawn.values()])
        doc.recompute()
        back = _watch([obj for obj, _pts in drawn.values()])
        settled = _furthest_mover(drawn, back)[1]
        if settled > REPAIR_MOVE_TOL:
            warn("%s did not go back exactly where it was: %.6f mm" % (body.Label, settled))
        mover, part_moves = _furthest_mover(repaired_state, back)
        clean = command_menu_text(CLEAN_COMMAND)
        what = body.Label if (mover is None or mover is body) else "%s (and %s with it)" % (body.Label, mover.Label)
        for b, moved in refused:
            warn("%s in %s is %.6f mm out of date, and repairing it would move %s by %.6f mm - so it was left "
                 "exactly as you drew it and the command carried on. Repair it when you mean to%s: the part "
                 "moves then."
                 % (b.Label, body.Label, moved, what, part_moves,
                    (" (%s)" % clean) if clean else " (Clean References)"))
    return kept


class RebindReport(int):
    def __new__(cls, repaired, blocked=()):
        self = int.__new__(cls, repaired)
        self.blocked = list(blocked)
        return self

    @property
    def repaired(self):
        return int(self)

    @property
    def unrepaired(self):
        return len(self.blocked)

    def __repr__(self):
        return "RebindReport(repaired=%d, unrepaired=%d)" % (int(self), len(self.blocked))


def rebind_all(doc):
    before = _watch(context.all_bodies(doc))
    fixed = []
    for binder in all_auto_binders(doc):
        if host_body(binder) is None:
            continue
        if rebind(binder):
            fixed.append(binder)
    if fixed:
        doc.recompute()

    put_back = refresh_pins(doc)
    if put_back:
        doc.recompute()
        for obj in put_back:
            warn("%s was put back on the face it was drawn on" % obj.Label)
    after = _watch([obj for obj, _pts in before.values()])
    for name, (body, pts) in before.items():
        moved = _apart(pts, after[name][1]) if name in after else 0.0
        if moved > REPAIR_MOVE_TOL:
            warn("%s moved %.6f mm: it is built on a reference that was repaired. Undo puts it back."
                 % (body.Label, moved))
    blocked = broken_references(doc)
    for entry in blocked:
        log(entry.message)
    return RebindReport(len(fixed), blocked)


def freeze(binder):
    if binder is None or not is_auto_binder(binder):
        raise HDError("%s is not an automatic reference" % getattr(binder, "Label", binder),
                      "Freezing works on the hidden 'ref:' objects HybridDesign creates")
    if is_static(binder):
        return binder
    doc = binder.Document
    was = binder.BindMode
    binder.BindMode = "Detached"
    doc.recompute([binder])
    try:
        empty = binder.Shape.isNull()
    except Exception:
        empty = True
    if empty:
        binder.BindMode = was
        doc.recompute([binder])
        raise HDError("%s holds no geometry to freeze" % binder.Label,
                      "Repair the reference first, then freeze it")
    if binder.Support:
        binder.Support = []
    if not hasattr(binder, STATIC_PROP):
        binder.addProperty("App::PropertyBool", STATIC_PROP, "HybridDesign",
                           "One-time copy: does not follow the source")
    setattr(binder, STATIC_PROP, True)
    if hasattr(binder, DEEP_PROP):
        setattr(binder, DEEP_PROP, False)
    if binder.Label.startswith("ref:"):
        binder.Label = binder.Label.replace("ref:", "ref (static):", 1)
    doc.recompute([binder])
    warn("%s is now a static copy: it keeps the geometry it has and will not follow its source any more "
         "(measured 40.000000 mm behind after the source moved 40 mm)" % binder.Label)
    return binder


def _element_key(shape):
    t = shape.ShapeType
    c = shape.CenterOfMass if t in ("Face", "Edge", "Solid", "Shell", "Wire") else shape.Point
    size = shape.Area if t == "Face" else (shape.Length if t == "Edge" else (shape.Volume if t == "Solid" else 0.0))
    return t, round(size, 3), tuple(round(v, 3) for v in c)


global_shape = geometry.global_shape


def _mapped_name(shape, name):
    try:
        return shape.getElementName(name, 2)
    except Exception:
        return ""


def _element_names(shape):
    for kind, prefix in (("Faces", "Face"), ("Edges", "Edge"), ("Vertexes", "Vertex")):
        for i in range(1, len(getattr(shape, kind)) + 1):
            yield "%s%d" % (prefix, i)


def _binder_names(binder):
    table, plain = [], {}
    try:
        shape = binder.Shape
    except Exception:
        return table, plain
    for name in _element_names(shape):
        mapped = _mapped_name(shape, name)
        if not mapped:
            continue
        table.append((mapped, name))
        head = mapped.split(";", 1)[0]
        if head[:1] != "#":
            plain.setdefault(head, []).append(name)
    return table, plain


def _element_from(binder, local_name, obj):
    try:
        history = binder.getElementHistory(local_name, True, False, False)
    except Exception as exc:
        log("getElementHistory(%s, %s) failed: %s" % (binder.Label, local_name, exc))
        return False
    for entry in (history or ()):
        source = entry[0] if isinstance(entry, (tuple, list)) else entry
        if source is obj:
            return True
    return False


def _name_route(binder, table, plain, obj, sub):
    key = _mapped_name(getattr(obj, "Shape", None), sub) if hasattr(obj, "Shape") else ""
    if key:
        for mapped, name in table:
            if mapped == key:
                return name
        prefix = key + ";"
        for mapped, name in table:
            if mapped.startswith(prefix):
                return name
    carried = plain.get(sub) or ()
    if len(carried) == 1:
        return carried[0]
    for name in carried:
        if _element_from(binder, name, obj):
            return name
    return None


def _geometric_candidates(binder):
    bshape = binder.Shape.copy()
    bshape.Placement = geometry.global_placement(binder)
    candidates = {}
    for kind, prefix in (("Faces", "Face"), ("Edges", "Edge"), ("Vertexes", "Vertex")):
        for i, el in enumerate(getattr(bshape, kind), 1):
            candidates.setdefault(_element_key(el), "%s%d" % (prefix, i))
    return candidates


def map_subs(binder, obj, subs):
    subs = _normalize_subs(subs)
    if not subs:
        return []
    table, plain = _binder_names(binder)
    out = [_name_route(binder, table, plain, obj, s) for s in subs]
    if None not in out:
        return out
    candidates = _geometric_candidates(binder)
    for i, s in enumerate(subs):
        if out[i] is not None:
            continue
        key = _element_key(global_shape(obj, s))
        name = candidates.get(key)
        if name is None:
            name = _closest(candidates, key)
        if name is None:
            raise HDError("Could not map %s of %s onto its reference" % (s, obj.Label))
        out[i] = name
    return out


def _closest(candidates, key, tol=1e-2):
    t, size, c = key
    best, best_d = None, None
    for (kt, ksize, kc), name in candidates.items():
        if kt != t or abs(ksize - size) > tol * max(1.0, size):
            continue
        d = sum((a - b) ** 2 for a, b in zip(kc, c)) ** 0.5
        if best_d is None or d < best_d:
            best, best_d = name, d
    return best if best_d is not None and best_d < 0.05 else None


def collect_unused(body):
    out = []
    for b in auto_binders(body):
        users = [u for u in b.InList if u is not body and u.TypeId != "App::Origin"]
        if not users:
            out.append(b)
    return out


def clean(body):
    doc = body.Document
    victims = collect_unused(body)
    for b in victims:
        try:
            doc.removeObject(b.Name)
        except Exception as exc:
            log("could not remove %s: %s" % (b.Name, exc))
    return len(victims)


def clean_all(doc):
    return sum(clean(b) for b in context.all_bodies(doc))
