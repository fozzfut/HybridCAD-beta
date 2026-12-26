# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Helpers of sketches: Project (outer geometry from any body), and a sketch on any face."""
import FreeCAD as App
import Part

from hybriddesign import HDError, log, warn
from hybriddesign.ops import context, geometry, refs

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PROJECT_FACE_EDGES = "ProjectFaceEdges"
FOLLOW_OTHER_FILES = "FollowOtherFiles"


def follow_other_files():
    return App.ParamGet(PREF).GetBool(FOLLOW_OTHER_FILES, False)


def set_follow_other_files(on):
    App.ParamGet(PREF).SetBool(FOLLOW_OTHER_FILES, bool(on))


def project_face_edges_enabled():
    return App.ParamGet(PREF).GetBool(PROJECT_FACE_EDGES, True)


def set_project_face_edges(on):
    App.ParamGet(PREF).SetBool(PROJECT_FACE_EDGES, bool(on))


def is_flat(face):
    surface = face.Surface
    if isinstance(surface, Part.Plane):
        return True
    try:
        return bool(surface.isPlanar())
    except Exception:
        return False


def reference_edges(face):
    edges = list(face.Edges)
    if isinstance(face.Surface, Part.Plane):
        return edges
    ordered = [e for w in face.Wires for e in w.OrderedEdges]
    return [e for e in edges if not e.Degenerated and sum(1 for x in ordered if x.isSame(e)) < 2]


def _face_of(obj, sub):
    face = obj.Shape.getElement(sub) if sub else None
    if face is None or face.isNull() or face.ShapeType != "Face":
        raise HDError("%s is not a face of %s" % (sub, obj.Label))
    return face


def _project_link(sketch, link_obj, face_name, defining=False):
    face = _face_of(link_obj, face_name)
    keep = reference_edges(face)
    if not keep:
        return 0
    doc = sketch.Document
    defining = bool(defining)
    before = len(sketch.ExternalGeo)
    try:
        if len(keep) == len(face.Edges):
            sketch.addExternal(link_obj.Name, face_name, defining)
        else:
            for i, edge in enumerate(link_obj.Shape.Edges, 1):
                if any(edge.isSame(k) for k in keep):
                    sketch.addExternal(link_obj.Name, "Edge%d" % i, defining)
    except Exception as exc:
        raise HDError("Could not project the edges of %s: %s" % (face_name, exc))
    doc.recompute([sketch])
    added = len(sketch.ExternalGeo) - before
    log("projected %d edge(s) of %s %s into %s%s" % (added, link_obj.Label, face_name, sketch.Label,
                                                       " as sketch curves" if defining else ""))
    return added


def project_face(sketch, obj, sub):
    body = context.body_of(sketch)
    if body is None:
        raise HDError("The sketch must belong to a body")
    obj_n, subs_n = refs.normalize(obj, [sub])
    _face_of(obj_n, subs_n[0] if subs_n else "")
    sketch.Document.recompute([sketch])
    r = refs.resolve(body, obj, [sub])
    return _project_link(sketch, r.obj, r.sub)


PLANE_TYPES = refs.PLANE_TYPES


def project_attached_face(sketch, defining=False):
    support = getattr(sketch, "AttachmentSupport", None) or []
    if not support or support[0][0] is None:
        return 0
    link, subs = support[0]
    if link.TypeId in PLANE_TYPES:
        return 0
    subs = [subs] if isinstance(subs, str) else list(subs or [])
    face_name = next((s for s in subs if s.startswith("Face")), None)
    if face_name is None:
        return 0
    return _project_link(sketch, link, face_name, defining)


FACE_EDGES_DEFINING = True


def create_sketch(face_ref, *, body=None, name=None, project_edges=False, defining=False):
    obj, sub = face_ref
    doc = obj.Document
    obj_n, subs_n = refs.normalize(obj, [sub])
    if not is_flat(_face_of(obj_n, subs_n[0] if subs_n else "")):
        raise HDError("A sketch needs a flat face: %s of %s is curved" % (sub, obj.Label),
                      "Pick a planar face or a plane")
    owner = context.body_of(obj)
    target = body if body is not None else (context.active_body(doc) or owner or context.ensure_body(doc))
    r = refs.resolve(target, obj, [sub])
    label = name or context.next_label(doc, "Sketch")
    sk = target.newObject("Sketcher::SketchObject", "Sketch")
    sk.Label = label
    sk.AttachmentSupport = [r.as_link()]
    sk.MapMode = "FlatFace"
    doc.recompute([sk])

    refs.pin(sk)
    if project_edges:
        _project_link(sk, r.obj, r.sub, defining)
    return sk


FLAT_FACE = "FlatFace"


SKETCH_ATTACHER = "Attacher::AttachEnginePlane"


def attach_preflight(support, mode=FLAT_FACE):
    obj, sub = support
    what = "%s%s" % (obj.Label, " %s" % sub if sub else "")
    try:
        engine = Part.AttachEngine(SKETCH_ATTACHER)
        engine.Mode = mode
        engine.References = [(obj, sub)]
        placement = engine.calculateAttachedPlacement(App.Placement())
    except Exception as exc:
        raise HDError("A sketch cannot be attached (%s) to %s: %s" % (mode, what, str(exc).strip()),
                      "Pick a flat face, or a plane of the active body")
    if placement is None:
        raise HDError("A sketch cannot be attached (%s) to %s: the attacher found nothing to attach to" % (mode, what),
                      "Pick a flat face, or a plane of the active body")
    return placement


OBJECT_XY = "ObjectXY"


def plane_attachment(target, plane_obj, before=None):
    if plane_obj.TypeId in PLANE_TYPES and not context.is_inside(target, plane_obj):
        r = refs.resolve_plane(target, plane_obj, before=before)
        mode = OBJECT_XY
    else:
        r = refs.resolve(target, plane_obj, [])
        mode = FLAT_FACE
    support = (r.obj, "")
    try:
        attach_preflight(support, mode)
    except HDError:
        if r.created and r.binder is not None:
            binder_name = r.binder.Name
            try:
                target.Document.removeObject(binder_name)
            except Exception as exc:
                warn("the automatic reference %s made for %s could not be removed: %s"
                     % (binder_name, plane_obj.Label, exc))
        raise
    return support, mode


def hide_plane_reference_in_edit(sk):
    support = list(getattr(sk, "AttachmentSupport", None) or [])
    if not support or not refs.is_plane_reference(support[0][0]) or not App.GuiUp:
        return False
    vobj = getattr(sk, "ViewObject", None)
    if vobj is None or "ShowSupport" not in vobj.PropertiesList:
        warn("%s: its view has no ShowSupport, so the sketch editor will show the plane's reference %s"
             % (sk.Label, support[0][0].Label))
        return False
    vobj.ShowSupport = False
    return True


def create_sketch_on_plane(plane_obj, *, body=None, name=None):
    target = body if body is not None else (context.active_body(plane_obj.Document) or context.body_of(plane_obj)
                                            or context.ensure_body(plane_obj.Document))
    doc = target.Document
    support, mode = plane_attachment(target, plane_obj)
    label = name or context.next_label(doc, "Sketch")
    sk = target.newObject("Sketcher::SketchObject", "Sketch")
    sk.Label = label
    sk.AttachmentSupport = [support]
    sk.MapMode = mode
    hide_plane_reference_in_edit(sk)
    doc.recompute([sk])
    return sk


SKETCH_TYPE = "Sketcher::SketchObject"
REPAIR_STEP = "HD Repair sketches on planes"
BAD_STATES = ("Invalid", "Error")
DEACTIVATED = "Deactivated"


def _whole_flat_face_link(sk):
    if getattr(sk, "MapMode", "") != FLAT_FACE:
        return None
    support = list(getattr(sk, "AttachmentSupport", None) or [])
    if len(support) != 1:
        return None
    link, subs = support[0]
    subs = [subs] if isinstance(subs, str) else list(subs or [])
    if link is None or any(subs):
        return None
    return link


def plane_sketches_to_repair(doc):
    cases, unknown = [], []
    for sk in doc.Objects:
        try:
            if not sk.isDerivedFrom(SKETCH_TYPE):
                continue
        except Exception:
            continue
        binder = _whole_flat_face_link(sk)
        if not refs.is_auto_binder(binder) or refs.is_static(binder):
            continue
        plane, subs, why, lost = refs.requested_object(binder)
        if plane is None:
            defect = refs.plane_reference_defect(binder, None)
            if not defect:
                continue
            if lost:
                unknown.append((sk, binder, why))
            else:
                log("%s hangs on %s, which %s (%s): not a sketch an older Create Sketch left on a plane, not repaired "
                    "here" % (sk.Label, binder.Label, defect, why))
            continue
        if plane.TypeId not in PLANE_TYPES or subs:
            defect = refs.plane_reference_defect(binder, None)
            if defect:
                log("%s hangs on %s, a reference to %s %s that %s: not a plane, not repaired here"
                    % (sk.Label, binder.Label, plane.Label, subs, defect))
            continue
        defect = refs.plane_reference_defect(binder, plane)
        if not defect:
            continue
        if context.body_of(sk) is None:
            log("%s hangs on %s, a reference to %s that %s, and is in no body: not repaired here"
                % (sk.Label, binder.Label, plane.Label, defect))
            continue
        cases.append((sk, binder, plane, defect))
    return cases, unknown


class PlaneSketchRepair(object):
    def __init__(self):
        self.repaired = []
        self.refused = []
        self.removed = []
        self.failing = []

    def __bool__(self):
        return bool(self.repaired)

    __nonzero__ = __bool__


def _unpin(sk):
    if refs.is_pinned(sk):
        setattr(sk, refs.PIN_REF_PROP, "")


def _moved(before, after):
    return max((before.multVec(p) - after.multVec(p)).Length for p in refs.PLANE_FRAME_POINTS)


def _repair(doc, cases, result):
    old = {}
    before = {}
    targets = []
    for sk, binder, plane, defect in cases:
        body = context.body_of(sk)
        try:
            support, mode = plane_attachment(body, plane, before=sk)
        except HDError as exc:
            result.refused.append((sk, plane, str(exc)))
            continue
        before[sk.Name] = geometry.global_placement(sk)

        sk.MapMode = DEACTIVATED
        sk.AttachmentSupport = [support]
        sk.MapMode = mode
        hide_plane_reference_in_edit(sk)
        _unpin(sk)
        old[binder.Name] = binder
        targets.extend([support[0], sk])
        result.repaired.append([sk, plane, None, defect])
    if not result.repaired:
        return
    for name, binder in old.items():
        users = refs.reference_users(binder)
        if users:
            log("%s stays: %s still use it" % (binder.Label, ", ".join(u.Label for u in users)))
            continue
        label = binder.Label
        try:
            doc.removeObject(name)
            result.removed.append(label)
        except Exception as exc:
            warn("the old automatic reference %s could not be removed: %s" % (label, exc))
    dependents = []
    for entry in result.repaired:
        for o in entry[0].InListRecursive:
            if o.Document is doc:
                dependents.append(o)
    seen = set()
    todo = []
    for o in targets + dependents:
        if o.Name not in seen:
            seen.add(o.Name)
            todo.append(o)
    doc.recompute(todo)
    bad = [entry[0] for entry in result.repaired if any(s in entry[0].State for s in BAD_STATES)]
    if bad:
        raise HDError("%s did not compute on the plane: %s"
                      % (", ".join(s.Label for s in bad), ", ".join("%s %s" % (s.Label, s.State) for s in bad)))
    for entry in result.repaired:
        entry[2] = _moved(before[entry[0].Name], geometry.global_placement(entry[0]))
    names = set(entry[0].Name for entry in result.repaired)
    result.failing = [o for o in dependents
                      if o.Name not in names and any(s in o.State for s in BAD_STATES)]


def repair_plane_sketches(doc, transaction=True, said=None, steps_since_open=0):
    result = PlaneSketchRepair()
    cases, unknown = plane_sketches_to_repair(doc)
    for sk, binder, why in unknown:
        result.refused.append((sk, None, "the plane it was made for cannot be determined: %s" % why))
    if cases:
        opened = bool(transaction) and not doc.HasPendingTransaction
        if opened:
            doc.openTransaction(REPAIR_STEP)
        try:
            _repair(doc, cases, result)
        except HDError as exc:
            if not opened:
                raise
            doc.abortTransaction()
            result.refused.extend((entry[0], entry[1], "%s - nothing was changed" % exc) for entry in result.repaired)
            result.repaired, result.removed, result.failing = [], [], []
        except Exception:
            if opened:
                doc.abortTransaction()
            raise
        else:
            if opened:
                if result.repaired:
                    doc.commitTransaction()
                else:
                    doc.abortTransaction()
    _say_repair(doc, result, said, steps_since_open)
    return result


def _say_repair(doc, result, said=None, steps_since_open=0):
    if result.repaired:
        App.Console.PrintMessage(
            "[HD] %s: %d sketch(es) put back on the plane they were made on - %s. An older HybridDesign attached them "
            "to a reference that had lost its plane ('No planar face')%s; the document is changed - save it to keep "
            "this (Undo takes it back%s)\n"
            % (doc.Label, len(result.repaired),
               "; ".join("%s on %s%s (moved %.3f mm)" % (sk.Label, plane.Label,
                                                         " of %s" % _owner_label(plane) if _owner_label(plane) else "",
                                                         mm)
                         for sk, plane, mm, _defect in result.repaired),
               ", old reference(s) %s removed" % ", ".join(result.removed) if result.removed else "",
               "; it came after the %d step(s) made since the file was opened, so the first Undo takes back this "
               "repair" % steps_since_open if steps_since_open > 0 else ""))
    for sk, plane, why in result.refused:
        text = ("%s: %s was not repaired%s: %s. It stays on its old reference and has no planar face - attach it again "
                "(Attachment) or delete it" % (doc.Label, sk.Label, " onto %s" % plane.Label if plane is not None else "",
                                               why))
        key = (sk.Name, why)
        if said is not None and key in said:
            log("%s (warned already when this file was opened before in this session)" % text)
            continue
        if said is not None:
            said.add(key)
        warn(text)
    if result.failing:
        warn("%s: after the repair of its sketches %s fail - edit them for the sketch's place on its plane"
             % (doc.Label, ", ".join(o.Label for o in result.failing)))


def _owner_label(plane):
    owner = context.body_of(plane) or context.parent_container(plane)
    return owner.Label if owner is not None and owner is not plane else ""


def _along(point, first, last, place=None):
    points = [point(first + (last - first) * k / 4.0) for k in range(5)]
    return [v for p in points for v in (place.multVec(p) if place is not None else p)]


def _same_rows(rows, others, tol):
    if len(rows) != len(others):
        return False
    if not rows:
        return True
    import numpy
    others = numpy.array(others)
    free = numpy.ones(len(others), bool)
    for row in rows:
        near = numpy.flatnonzero(free & (numpy.abs(others - row).max(axis=1) < tol))
        if not len(near):
            return False
        free[near[0]] = False
    return True


def shows_what_it_holds(sketch, tol=1e-7):
    place, shape = sketch.Placement, sketch.Shape
    held = [g for i, g in enumerate(sketch.Geometry) if not sketch.getConstruction(i)]
    held += [g for g in list(sketch.ExternalGeo)[2:] if _external_info(g)[0]]
    curves = [_along(g.value, g.FirstParameter, g.LastParameter, place) for g in held if g.TypeId != "Part::GeomPoint"]
    points = [list(place.multVec(App.Vector(g.X, g.Y, g.Z))) for g in held if g.TypeId == "Part::GeomPoint"]
    if shape.isNull():
        return not held
    alone = [shape] if shape.ShapeType == "Vertex" else shape.SubShapes
    return (_same_rows(curves, [_along(e.valueAt, e.FirstParameter, e.LastParameter) for e in shape.Edges], tol)
            and _same_rows(points, [list(v.Point) for v in alone if v.ShapeType == "Vertex"], tol))


EXTERNAL_EXTENSION = "Sketcher::ExternalGeometryExtension"
DUPLICATE_TOL = 1e-6


def _external_info(geo):
    try:
        ext = geo.getExtensionOfType(EXTERNAL_EXTENSION)
        return bool(ext.testFlag("Defining")), ext.Ref or ""
    except Exception:
        return False, ""


def _same_curve(a, b, tol=DUPLICATE_TOL):
    if type(a) is not type(b):
        return False
    try:
        return _same_edge(a.toShape(), b.toShape(), tol)
    except Exception:
        return False


def _same_edge(ea, eb, tol=DUPLICATE_TOL):
    if abs(ea.Length - eb.Length) > tol:
        return False
    va = [v.Point for v in ea.Vertexes]
    vb = [v.Point for v in eb.Vertexes]
    if len(va) != len(vb) or any(min((p - q).Length for q in vb) > tol for p in va):
        return False
    mid = ea.valueAt(0.5 * (ea.FirstParameter + ea.LastParameter))
    return eb.distToShape(Part.Vertex(mid))[0] <= tol


def _has_outline(sketch, obj, name):
    if not name.startswith("Face"):
        return False
    face, place = obj.Shape.getElement(name), sketch.Placement
    if not is_flat(face) or face.normalAt(0, 0).cross(place.Rotation.multVec(App.Vector(0, 0, 1))).Length > 1e-7:
        return False
    if abs((face.CenterOfMass - place.Base).dot(face.normalAt(0, 0))) > DUPLICATE_TOL:
        return False
    there = [geo.toShape() for geo in list(sketch.ExternalGeo)[2:] if _external_info(geo)[0] and hasattr(geo, "toShape")]
    border = [edge.transformed(place.inverse().toMatrix()) for edge in face.Edges]
    return all(any(type(e.Curve) is type(t.Curve) and _same_edge(e, t) for t in there if t.ShapeType == "Edge")
               for e in border)


def external_groups(sketch):
    groups = []
    for index, geo in enumerate(list(sketch.ExternalGeo)[2:]):
        defining, ref = _external_info(geo)
        if groups and ref and groups[-1][3] == ref and groups[-1][2] == defining:
            groups[-1][1].append(geo)
        else:
            groups.append((index, [geo], defining, ref))
    return groups


def _constrained_externals(sketch):
    return {g for c in sketch.Constraints for g in (c.First, c.Second, c.Third) if g is not None and g <= -3}


def remove_duplicate_externals(sketch):
    groups = external_groups(sketch)
    constrained = _constrained_externals(sketch)

    def uses_constraint(group):
        start, geos, _d, _r = group
        return any(-3 - (start + k) in constrained for k in range(len(geos)))

    candidates = [g for g in groups if g[2] and g[3]]
    order = sorted(candidates, key=lambda g: (not uses_constraint(g), -len(g[1]), g[0]))
    kept, doomed = [], []
    for group in order:
        start, geos, _d, _r = group
        if not uses_constraint(group) and all(any(_same_curve(g, k) for k in kept) for g in geos):
            doomed.append(group)
        else:
            kept.extend(geos)
    removed = 0
    for start, geos, _d, _r in sorted(doomed, key=lambda g: -g[0]):
        before = len(sketch.ExternalGeo)
        try:
            sketch.delExternal(start)
        except Exception as exc:
            log("could not remove a duplicate external of %s: %s" % (sketch.Label, exc))
            continue
        removed += before - len(sketch.ExternalGeo)
    if removed:
        sketch.Document.recompute([sketch])
        log("removed %d duplicate external curve(s) from %s" % (removed, sketch.Label))
    return removed


def _solid_before(sketch, body):
    group = list(body.Group)
    upto = group.index(sketch) if sketch in group else len(group)
    for obj in reversed(group[:upto]):
        try:
            if obj.isDerivedFrom("PartDesign::Feature") and obj.Shape.Solids:
                return obj
        except Exception:
            continue
    base = getattr(body, "BaseFeature", None)
    if base is not None and getattr(base, "Shape", None) is not None and base.Shape.Solids:
        return base
    return None


class Intersection(int):
    def __new__(cls, added, removed=0, missed=()):
        self = int.__new__(cls, added)
        self.removed = removed
        self.missed = list(missed)
        return self


def intersect(sketch, obj, subs=None):
    body = context.body_of(sketch)
    if body is None:
        raise HDError("The sketch must belong to a body")
    subs = [subs] if isinstance(subs, str) else [s for s in (subs or []) if s]
    created_binder = None
    if context.is_inside(body, obj):
        target = obj
        if context.is_body(obj):
            target = _solid_before(sketch, body)
            if target is None:
                raise HDError("%s has no solid before %s to intersect" % (body.Label, sketch.Label),
                              "Intersect a body that already has a solid")
            subs = refs.normalize(obj, subs)[1] if subs else []
        if target is sketch or sketch in getattr(target, "OutListRecursive", []):
            raise HDError("%s is built from %s, so the sketch cannot intersect it" % (target.Label, sketch.Label),
                          "Pick a body or a feature that comes before the sketch")
    else:
        r = refs.resolve(body, obj, subs, make_face=False)
        target, subs = r.obj, list(r.subs)
        created_binder = r.binder if r.created else None
    names = subs or ["Face%d" % i for i in range(1, len(target.Shape.Faces) + 1)]
    before = len(sketch.ExternalGeo)
    missed, there = [], 0
    for name in names:
        if _has_outline(sketch, target, name):
            there += len(target.Shape.getElement(name).Edges)
            continue
        try:
            sketch.addExternal(target.Name, name, True, True)
        except Exception:
            missed.append(name)
    sketch.Document.recompute([sketch])
    removed = remove_duplicate_externals(sketch) + there
    added = len(sketch.ExternalGeo) - before
    if added == 0 and created_binder is not None:
        name = created_binder.Name
        try:
            if not [o for o in created_binder.InList if o is not body]:
                sketch.Document.removeObject(name)
        except Exception as exc:
            warn("the automatic reference %s made for %s could not be removed: %s" % (name, obj.Label, exc))
    log("intersect %s with %s: %d curve(s), %d duplicate(s) removed, %d element(s) not cut"
        % (sketch.Label, obj.Label, added, removed, len(missed)))
    return Intersection(added, removed, missed)


def project(sketch, obj, subs, *, construction=False):
    body = context.body_of(sketch)
    if body is None:
        raise HDError("The sketch must belong to a body")
    subs = [subs] if isinstance(subs, str) else list(subs)
    r = refs.resolve(body, obj, subs, make_face=False)

    base = sum(len(s) for _, s in sketch.ExternalGeometry)
    indices = []
    for i, s in enumerate(r.subs):
        try:
            try:
                sketch.addExternal(r.obj.Name, s, not construction)
            except TypeError:
                sketch.addExternal(r.obj.Name, s)
        except Exception as exc:
            raise HDError("Could not project %s of %s: %s" % (s, obj.Label, exc))
        indices.append(-(3 + base + i))
    sketch.Document.recompute([sketch])
    log("project %d element(s) of %s into %s" % (len(r.subs), obj.Label, sketch.Label))
    return indices
