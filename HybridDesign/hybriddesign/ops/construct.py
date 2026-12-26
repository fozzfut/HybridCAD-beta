# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Construct: planes, axes and points on top of PartDesign's datums."""
import FreeCAD as App
import Part

from hybriddesign import HDError, log
from hybriddesign.ops import context, refs, geometry

NOTE_PROP = "HD_Note"
ORIGIN_TYPES = ("App::Plane", "App::Line", "App::Point")


INFINITE = 1e9


def _split(ref):
    if isinstance(ref, (tuple, list)):
        obj, sub = ref[0], ref[1] if len(ref) > 1 else ""
        if isinstance(sub, (tuple, list)):
            sub = sub[0] if sub else ""
        return obj, sub or ""
    return ref, ""


def _ref_text(ref):
    obj, sub = _split(ref)
    return "%s %s" % (obj.Label, sub) if sub else obj.Label


def _target(body, ref):
    if body is not None:
        return body
    obj, _ = _split(ref)
    return context.active_body(obj.Document) or context.body_of(obj) or context.ensure_body(obj.Document)


def _resolve(body, ref, created):
    obj, sub = _split(ref)
    if obj is None:
        raise HDError("Missing reference")
    if obj.TypeId in ORIGIN_TYPES and not context.is_inside(body, obj):
        raise HDError("Origin elements of another body cannot be referenced (%s)" % obj.Label,
                      "Pick a face, an edge, a vertex or a datum of that body instead")
    before = set(b.Name for b in refs.auto_binders(body))
    try:
        return refs.resolve(body, obj, [sub] if sub else [], make_face=False)
    finally:
        created.extend(b for b in refs.auto_binders(body) if b.Name not in before)


def _discard(doc, created):
    for b in created:
        try:
            doc.removeObject(b.Name)
        except Exception as exc:
            log("could not remove %s: %s" % (b.Name, exc))
    del created[:]


def _support(r):
    if r.subs:
        return (r.obj, r.subs[0])
    if r.binder is not None:
        shape = r.obj.Shape
        if len(shape.Faces) == 1:
            return (r.obj, "Face1")
        if len(shape.Edges) == 1:
            return (r.obj, "Edge1")
        if len(shape.Vertexes) == 1:
            return (r.obj, "Vertex1")
    return (r.obj, "")


def _sub_kind(r):
    _, sub = _support(r)
    for kind in ("Face", "Edge", "Vertex"):
        if sub.startswith(kind):
            return kind
    return ""


def _element(obj, sub):
    try:
        return geometry.global_shape(obj, sub)
    except HDError:
        raise HDError("Element %s not found on %s" % (sub, obj.Label), "Pick the element again")


def _is_circular(edge):
    return isinstance(edge.Curve, Part.Circle)


def circular_edge_of_face(obj, face_sub):
    obj, subs = refs.normalize(obj, [face_sub])
    shape = geometry.global_shape(obj)
    face = shape.getElement(subs[0])
    if face is None or face.isNull():
        raise HDError("Face %s not found on %s" % (face_sub, obj.Label))
    for fe in face.Edges:
        if not _is_circular(fe):
            continue
        for i, e in enumerate(shape.Edges, 1):
            if _is_circular(e) and abs(e.Length - fe.Length) < 1e-6 \
                    and (e.CenterOfMass - fe.CenterOfMass).Length < 1e-6:
                return "Edge%d" % i
    raise HDError("No circular edge on that face", "Pick a cylindrical face with a round edge")


def _datum(body, kind, prefix, name, support, mode, offset=None, placement=None):
    doc = body.Document
    label = name or context.next_label(doc, prefix)
    d = body.newObject("PartDesign::%s" % kind, kind)
    d.Label = label
    if support:
        d.AttachmentSupport = list(support)
        d.MapMode = mode
        if offset is not None:
            d.AttachmentOffset = offset
    else:
        d.MapMode = "Deactivated"
        d.Placement = placement if placement is not None else App.Placement()
    try:
        doc.recompute([d])
        bad = "Invalid" in d.State
    except Exception as exc:
        log("datum %s recompute failed: %s" % (label, exc))
        bad = True
    if bad:
        doc.removeObject(d.Name)
        raise HDError("%s could not be attached (%s)" % (label, mode),
                      "Check the picked references: %s" % ", ".join(
                          "%s %s" % (o.Label, s) for o, s in support))
    log("construct %s (%s)" % (label, mode if support else "static"))
    return d


def _build(body, kind, prefix, name, references, mode, offset=None):
    created = []
    try:
        resolved = [_resolve(body, ref, created) for ref in references]
        if callable(mode):
            mode = mode(resolved)
        return _datum(body, kind, prefix, name, [_support(r) for r in resolved], mode, offset=offset)
    except HDError:
        _discard(body.Document, created)
        raise


DISTANCE = "AttachmentOffset.Base.z"


def offset_of(distance):
    return App.Placement(App.Vector(0, 0, float(distance)), App.Rotation())


def offset_plane(body, ref, distance, *, name=None):
    body = _target(body, ref)
    return _build(body, "Plane", "Plane", name, [ref], "FlatFace", offset=offset_of(distance))


def distance_of(plane):
    from hybriddesign.ops import driven
    if getattr(plane, "TypeId", "") != "PartDesign::Plane" or plane.MapMode != "FlatFace" or plane.MapReversed \
            or len(plane.AttachmentSupport) != 1:
        return None
    offset = plane.AttachmentOffset
    if abs(offset.Base.x) > 1e-9 or abs(offset.Base.y) > 1e-9 or not offset.Rotation.isIdentity(1e-9):
        return None
    return driven.now(plane, DISTANCE)


def set_distance(plane, distance):
    plane.setExpression(DISTANCE, None)
    plane.AttachmentOffset = offset_of(distance)


def stands_on(plane):
    support, subs = plane.AttachmentSupport[0]
    if refs.is_auto_reference(support) and support.Support:
        support, subs = support.Support[0]
    sub = next((s for s in subs or () if s), "")
    return "%s of %s" % (sub.split(".")[-1], support.Label) if sub else support.Label


def _reference_face(ref):
    obj, subs = refs.normalize(*_split(ref))
    shape = _element(obj, subs[0]) if subs else geometry.global_shape(obj)
    faces = [shape] if shape.ShapeType == "Face" else list(shape.Faces)
    if len(faces) != 1 or not geometry.is_planar(faces[0]):
        raise HDError("Plane at Angle needs a flat reference plane",
                      "Pick a planar face, a datum plane or an origin plane that holds the edge")
    return faces[0]


def _face_side(face):
    _, normal = geometry.face_plane(face)
    centre = face.CenterOfMass
    return normal, (centre if _finite(centre) else None)


def _finite(point):
    return all(abs(c) < INFINITE for c in point)


def _reference_plane(ref):
    return _face_side(_reference_face(ref))


def _straight_line(obj, sub):
    shape = _element(obj, sub) if sub else geometry.global_shape(obj)
    edges = list(getattr(shape, "Edges", []))
    if len(edges) != 1 or not geometry.is_straight(edges[0]):
        raise HDError("Plane at Angle needs a straight edge or an axis",
                      "Pick a straight edge, a datum axis or an origin axis")
    return edges[0]


def _turn_about_edge(body, datum, normal, side, angle):
    frame = geometry.global_placement(body).multiply(datum.Placement)
    wanted = _angle_placement(frame.Base, frame.Rotation.multVec(App.Vector(0, 0, 1)), normal, side, angle)
    datum.AttachmentOffset = frame.inverse().multiply(wanted)
    doc = body.Document
    try:
        doc.recompute([datum])
        bad = "Invalid" in datum.State
    except Exception as exc:
        log("datum %s recompute failed: %s" % (datum.Label, exc))
        bad = True
    if bad:
        raise HDError("%s could not be turned to %g deg" % (datum.Label, angle),
                      "Check that the reference plane contains the edge")


def plane_at_angle(body, edge_ref, plane_ref, angle, *, name=None):
    body = _target(body, edge_ref)
    angle = float(angle)
    normal, side = _reference_plane(plane_ref)
    created = []
    try:
        resolved = _resolve(body, edge_ref, created)
        obj, sub = _support(resolved)
        _straight_line(obj, sub)
        d = _datum(body, "Plane", "Plane", name, [(obj, sub)], "NormalToEdge")
    except HDError:
        _discard(body.Document, created)
        raise
    try:
        _turn_about_edge(body, d, normal, side, angle)
    except HDError:
        body.Document.removeObject(d.Name)
        _discard(body.Document, created)
        raise
    d.addProperty("App::PropertyString", NOTE_PROP, "HybridDesign",
                  "Angle baked at creation; the edge stays associative")
    setattr(d, NOTE_PROP, "angle %g deg from %s" % (angle, _ref_text(plane_ref)))
    return d


def _angle_placement(origin, axis, normal, side, angle):
    if abs(normal.dot(axis)) > geometry.TOL:
        raise HDError("The reference plane does not hold the edge",
                      "Pick a plane that contains the edge, or one parallel to it")
    if side is not None:
        into = side - origin
        into = into - axis * into.dot(axis)
        if into.Length > geometry.TOL and axis.cross(into).dot(normal) < 0:
            axis = axis * -1.0
    z = App.Rotation(axis, angle).multVec(normal)
    return App.Placement(origin, App.Rotation(axis, z.cross(axis), z, "ZXY"))


GLYPH_MARGIN = 0.1
GLYPH_DEFAULT = 50.0


def _frame(normal, hint=None):
    z = App.Vector(normal).normalize()
    for x in ([hint] if hint is not None else []) + [App.Vector(1, 0, 0), App.Vector(0, 1, 0)]:
        x = App.Vector(x)
        x = x - z * x.dot(z)
        if x.Length > 1e-6:
            x.normalize()
            return App.Rotation(x, z.cross(x), z, "ZXY")
    return App.Rotation(App.Vector(0, 0, 1), z)


def _longest_line(face):
    best = None
    for e in face.Edges:
        if geometry.is_straight(e) and (best is None or e.Length > best.Length):
            best = e
    if best is None:
        return None
    return best.valueAt(best.LastParameter).sub(best.valueAt(best.FirstParameter))


def _local_extent(shape, placement):
    if shape is None:
        return None
    inverse = placement.inverse()
    us, vs = [], []
    for edge in shape.Edges:
        try:
            points = edge.discretize(16)
        except Exception:
            points = [v.Point for v in edge.Vertexes]
        for p in points:
            if not _finite(p):
                return None
            q = inverse.multVec(p)
            us.append(q.x)
            vs.append(q.y)
    if not us:
        return None
    return min(us), max(us), min(vs), max(vs)


def _union(*extents):
    real = [e for e in extents if e is not None]
    if not real:
        return None
    return (min(e[0] for e in real), max(e[1] for e in real), min(e[2] for e in real), max(e[3] for e in real))


def plane_glyph(extent):
    if extent is None:
        half = GLYPH_DEFAULT / 2.0
        extent = (-half, half, -half, half)
    umin, umax, vmin, vmax = extent
    margin = GLYPH_MARGIN * max(umax - umin, vmax - vmin, 1.0)
    return Part.makePlane(umax - umin + 2 * margin, vmax - vmin + 2 * margin,
                          App.Vector(umin - margin, vmin - margin, 0))


def _plane_frame(ref):
    obj, subs = refs.normalize(*_split(ref))
    if subs:
        face = _element(obj, subs[0])
        if face.ShapeType != "Face" or not geometry.is_planar(face):
            raise HDError("Offset Plane needs a flat face", "Pick a planar face, a datum plane or an origin plane")
        point, normal = geometry.face_plane(face)
        if _finite(point):
            return App.Placement(point, _frame(normal, _longest_line(face))), face
    plc = geometry.global_placement(obj)
    return App.Placement(plc.Base, plc.Rotation), None


def offset_plane_preview(ref, distance):
    base, face = _plane_frame(ref)
    normal = base.Rotation.multVec(App.Vector(0, 0, 1))
    placement = App.Placement(base.Base + normal * float(distance), base.Rotation)
    return placement, plane_glyph(_local_extent(face, placement))


def _midplane_world(ref_a, ref_b):
    obj_a, subs_a = refs.normalize(*_split(ref_a))
    obj_b, subs_b = refs.normalize(*_split(ref_b))
    if not subs_a or not subs_b:
        raise HDError("Midplane needs two faces", "Pick two parallel planar faces")
    fa = _element(obj_a, subs_a[0])
    fb = _element(obj_b, subs_b[0])
    if fa.ShapeType != "Face" or fb.ShapeType != "Face":
        raise HDError("Midplane needs two faces", "Pick two parallel planar faces")
    if not geometry.faces_parallel(fa, fb):
        raise HDError("Midplane needs two parallel faces", "Pick faces whose normals are parallel")
    pa, na = geometry.face_plane(fa)
    pb, _ = geometry.face_plane(fb)
    mid_world = geometry.midpoint(geometry.project_to_plane(pb, pa, na), pb)
    return App.Placement(mid_world, App.Rotation(App.Vector(0, 0, 1), na)), fa, fb


def midplane_preview(ref_a, ref_b):
    placement, fa, fb = _midplane_world(ref_a, ref_b)
    return placement, plane_glyph(_union(_local_extent(fa, placement), _local_extent(fb, placement)))


def _default_reference(obj, sub, axis):
    if sub.startswith("Edge"):
        shape = geometry.global_shape(obj)
        edge = shape.getElement(sub)
        try:
            faces = shape.ancestorsOfType(edge, Part.Face)
        except Exception:
            faces = []
        for face in faces:
            if geometry.is_planar(face):
                normal, side = _face_side(face)
                if abs(normal.dot(axis)) <= geometry.TOL:
                    return normal, side, face
    for n in (App.Vector(0, 0, 1), App.Vector(0, 1, 0), App.Vector(1, 0, 0)):
        m = n - axis * n.dot(axis)
        if m.Length > 1e-6:
            return m.normalize(), None, None
    raise HDError("Plane at Angle needs a straight edge or an axis")


def plane_at_angle_preview(edge_ref, plane_ref, angle):
    obj, subs = refs.normalize(*_split(edge_ref))
    sub = subs[0] if subs else ""
    edge = _straight_line(obj, sub)
    first, last = edge.FirstParameter, edge.LastParameter
    infinite = abs(first) >= INFINITE or abs(last) >= INFINITE
    origin = App.Vector(edge.valueAt(0.0 if infinite else first))
    axis = App.Vector(edge.derivative1At(0.0 if infinite else first)) * -1.0
    if axis.Length < geometry.TOL:
        raise HDError("Plane at Angle needs a straight edge or an axis",
                      "Pick a straight edge, a datum axis or an origin axis")
    axis.normalize()
    end = App.Vector(edge.valueAt(last)) if not infinite else origin
    length = (end - origin).Length if not infinite else INFINITE * 2
    if plane_ref is not None:
        face = _reference_face(plane_ref)
        normal, side = _face_side(face)
    else:
        normal, side, face = _default_reference(obj, sub, axis)
    placement = _angle_placement(origin, axis, normal, side, float(angle))
    if not _finite(origin) or not _finite(end) or length > INFINITE:
        return placement, plane_glyph(None)
    x = placement.Rotation.multVec(App.Vector(1, 0, 0))
    u = sorted([0.0, (end - origin).dot(x)])
    depth = length / 2.0
    reach = _local_extent(face, App.Placement(origin, _angle_placement(origin, axis, normal, side, 0.0).Rotation))
    if reach is not None:
        depth = max(abs(reach[2]), abs(reach[3]))
    depth = min(max(depth, 0.25 * length), 1.5 * length)
    return placement, plane_glyph((u[0], u[1], -depth, depth))


def _midplane_label(doc, name):
    if name:
        return name
    base = context.next_label(doc, "Midplane")
    n = int(base[len("Midplane"):])
    labels = set(o.Label for o in doc.Objects)
    while "Midplane%d (static)" % n in labels:
        n += 1
    return "Midplane%d (static)" % n


def midplane(body, ref_a, ref_b, *, name=None):
    body = _target(body, ref_a)
    world, _, _ = _midplane_world(ref_a, ref_b)
    local = geometry.global_placement(body).inverse() * world
    d = _datum(body, "Plane", "Midplane", _midplane_label(body.Document, name), [], "Deactivated", placement=local)
    d.addProperty("App::PropertyString", NOTE_PROP, "HybridDesign", "Static placement, not associative")
    setattr(d, NOTE_PROP, "static")
    return d


TANGENT_ON_AXIS = 1e-7


def tangent_frame(face, point):
    if not geometry.is_cylindrical(face):
        raise HDError("Tangent Plane needs a cylindrical face", "Pick the round side of the pipe")
    centre, axis = geometry.cylinder_axis(face)
    point = App.Vector(point)
    foot = centre + axis * (point - centre).dot(axis)
    radial = point - foot
    if radial.Length <= TANGENT_ON_AXIS:
        raise HDError("The reference point is on the axis of the cylinder",
                      "A point on the axis has no direction to be tangent in: pick a point off it")
    radial.normalize()
    touch = foot + radial * face.Surface.Radius
    return App.Placement(touch, _frame(radial, axis)), touch


def _tangent_point(body, point_ref, face=None):
    if point_ref is None:
        origin = geometry.global_placement(body).Base
        if face is None:
            return origin, "the origin of %s" % body.Label
        centre, axis = geometry.cylinder_axis(face)
        radial = (origin - centre) - axis * (origin - centre).dot(axis)
        if radial.Length > TANGENT_ON_AXIS:
            return origin, "the origin of %s" % body.Label
        for candidate in (App.Vector(1, 0, 0), App.Vector(0, 1, 0), App.Vector(0, 0, 1)):
            across = candidate - axis * candidate.dot(axis)
            if across.Length > 1e-6:
                across.normalize()
                where = {0: "+X", 1: "+Y", 2: "+Z"}[max(range(3), key=lambda i: abs(across[i]))]
                return (centre + across * (face.Surface.Radius * 2.0),
                        "%s (the origin of %s is on the axis)" % (where, body.Label))
        raise HDError("The cylinder's axis could not be framed")
    obj, sub = _split(point_ref)
    obj, subs = refs.normalize(obj, [sub] if sub else [])
    shape = _element(obj, subs[0]) if subs else geometry.global_shape(obj)
    if shape.ShapeType == "Vertex":
        return shape.Point, _ref_text(point_ref)
    if shape.ShapeType in ("Edge", "Face") and _is_circular_or_round(shape):
        return shape.CenterOfMass, _ref_text(point_ref)
    raise HDError("Tangent Plane needs a point for its reference", "Pick a vertex")


def _is_circular_or_round(shape):
    try:
        return shape.ShapeType == "Edge" and _is_circular(shape)
    except Exception:
        return False


def _tangent_face(cyl_ref):
    obj, sub = _split(cyl_ref)
    obj, subs = refs.normalize(obj, [sub] if sub else [])
    if not subs:
        raise HDError("Tangent Plane needs a cylindrical face", "Pick the round side of the pipe")
    face = _element(obj, subs[0])
    if face.ShapeType != "Face":
        raise HDError("Tangent Plane needs a cylindrical face", "Pick the round side of the pipe")
    return face


def tangent_plane_preview(cyl_ref, point_ref, body=None):
    face = _tangent_face(cyl_ref)
    if point_ref is None and body is None:
        return None
    point, _text = _tangent_point(body, point_ref, face)
    placement, _touch = tangent_frame(face, point)
    return placement, plane_glyph(_local_extent(face, placement))


def tangent_plane(body, cyl_ref, point_ref=None, *, name=None):
    body = _target(body, cyl_ref)
    if point_ref is not None:
        return _build(body, "Plane", "Plane", name, [cyl_ref, point_ref], "TangentPlane")
    face = _tangent_face(cyl_ref)
    point, text = _tangent_point(body, None, face)
    world, _touch = tangent_frame(face, point)
    local = geometry.global_placement(body).inverse() * world
    d = _datum(body, "Plane", "Plane", name, [], "Deactivated", placement=local)
    d.addProperty("App::PropertyString", NOTE_PROP, "HybridDesign", "Static placement, not associative")
    setattr(d, NOTE_PROP, "tangent, facing %s (static: pick a point to make it follow)" % text)
    return d


def three_point_plane(body, r1, r2, r3, *, name=None):
    body = _target(body, r1)
    return _build(body, "Plane", "Plane", name, [r1, r2, r3], "ThreePointsPlane")


def datum_preview(kind, references):
    modes = {"three_point_plane": ("Plane", "ThreePointsPlane"),
             "axis_cylinder": ("Line", "AxisOfCurvature"),
             "axis_edge": ("Line", "TwoPointLine"),
             "axis_two_points": ("Line", "TwoPointLine"),
             "point_vertex": ("Point", "Vertex"),
             "point_center": ("Point", "CenterOfCurvature")}
    family, mode = modes[kind]
    supports, shapes = [], []
    for reference in references:
        obj, sub = _split(reference)
        obj, subs = refs.normalize(obj, [sub])
        if kind in ("axis_cylinder", "point_center") and subs[0].startswith("Face"):
            subs = [circular_edge_of_face(obj, subs[0])]
        if kind == "axis_edge" and _is_circular(_element(obj, subs[0])):
            mode = "AxisOfCurvature"
        entry, paths = refs.link_for(None, obj, subs)
        supports.append((entry, paths[0]))
        shapes.append(geometry.global_shape(obj))
    engine = Part.AttachEngine("Attacher::AttachEngine" + family)
    engine.Mode = mode
    engine.References = supports
    placement = engine.calculateAttachedPlacement(App.Placement())
    if placement is None:
        raise HDError("The datum preview could not be attached", "Check the selected references")
    if family == "Plane":
        glyph = plane_glyph(_union(*(_local_extent(shape, placement) for shape in shapes)))
    else:
        sizes = [shape.BoundBox.DiagonalLength for shape in shapes
                 if 0 < shape.BoundBox.DiagonalLength < INFINITE]
        size = max(sizes, default=GLYPH_DEFAULT)
        if family == "Line":
            inverse = placement.inverse()
            parameters = [inverse.multVec(vertex.Point).z for shape in shapes for vertex in shape.Vertexes
                          if _finite(vertex.Point)]
            lo, hi = (min(parameters), max(parameters)) if parameters else (-size / 2, size / 2)
            margin = max(hi - lo, size) * GLYPH_MARGIN
            glyph = Part.makeLine(App.Vector(0, 0, lo - margin), App.Vector(0, 0, hi + margin))
        else:
            radius = size * 0.015
            glyph = Part.makeCompound([Part.makeLine(axis * -radius, axis * radius)
                                      for axis in (App.Vector(1, 0, 0), App.Vector(0, 1, 0), App.Vector(0, 0, 1))])
    return placement, glyph


def axis_cylinder(body, face_ref, *, name=None):
    body = _target(body, face_ref)
    obj, sub = _split(face_ref)
    obj, subs = refs.normalize(obj, [sub])
    if not subs:
        raise HDError("Axis Through Cylinder needs a cylindrical face", "Pick a cylindrical face")
    edge = circular_edge_of_face(obj, subs[0])
    return _build(body, "Line", "Axis", name, [(obj, edge)], "AxisOfCurvature")


def axis_edge(body, edge_ref, *, name=None):
    body = _target(body, edge_ref)
    obj, sub = _split(edge_ref)
    obj, subs = refs.normalize(obj, [sub])
    if not subs or not subs[0].startswith("Edge"):
        raise HDError("Axis Through Edge needs an edge", "Pick a straight edge")
    edge = _element(obj, subs[0])
    if geometry.is_straight(edge):
        mode = "TwoPointLine"
    elif _is_circular(edge):
        mode = "AxisOfCurvature"
    else:
        raise HDError("Edge %s is neither straight nor circular" % subs[0], "Pick a straight or circular edge")
    return _build(body, "Line", "Axis", name, [(obj, subs[0])], mode)


def axis_two_points(body, r1, r2, *, name=None):
    body = _target(body, r1)
    return _build(body, "Line", "Axis", name, [r1, r2], "TwoPointLine")


def point_vertex(body, ref, *, name=None):
    body = _target(body, ref)
    return _build(body, "Point", "Point", name, [ref], "Vertex")


def point_center(body, edge_ref, *, name=None):
    body = _target(body, edge_ref)
    obj, sub = _split(edge_ref)
    obj, subs = refs.normalize(obj, [sub])
    if subs and subs[0].startswith("Face"):
        subs = [circular_edge_of_face(obj, subs[0])]
    if not subs or not subs[0].startswith("Edge"):
        raise HDError("Point at Center needs a circular edge", "Pick a round edge or a cylindrical face")
    return _build(body, "Point", "Point", name, [(obj, subs[0])], "CenterOfCurvature")


def _joint_mode(resolved):
    r = resolved[0]
    kind = _sub_kind(r)
    if kind == "Face":
        return "FlatFace"
    if kind == "Vertex":
        return "Translate"
    if kind == "Edge":
        obj, sub = _support(r)
        if not _is_circular(_element(obj, sub)):
            raise HDError("Joint Origin on an edge needs a circular edge",
                          "Pick a face, a vertex or a round edge")
        return "Concentric"
    if r.binder is not None:
        raise HDError("Joint Origin on another body needs an element of it",
                      "Pick a face, a vertex, a round edge or a datum of that body")
    return "ObjectXY"


def joint_origin(body, ref=None, *, name=None):
    if ref is None:
        if body is None:
            raise HDError("Joint Origin needs a body or a reference")
        return _datum(body, "CoordinateSystem", "JointOrigin", name, [], "Deactivated", placement=App.Placement())
    body = _target(body, ref)
    return _build(body, "CoordinateSystem", "JointOrigin", name, [ref], _joint_mode)
