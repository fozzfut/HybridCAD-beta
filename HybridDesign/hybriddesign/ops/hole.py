# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Hole, on top of PartDesign::Hole: pick a face and a point, no sketch needed."""
import collections
import math
import re

import FreeCAD as App
import Part
import Sketcher

from hybriddesign import HDError, log
from hybriddesign.ops import context, refs, retry, geometry, solids

THREAD_TYPES = ("ISOMetricProfile", "ISOMetricFineProfile", "UNC", "UNF", "UNEF", "NPT", "BSP", "BSW", "BSF", "ISOTyre")


DRILL_POINTS = ("flat", "angled")
DEFAULT_DRILL_POINT = "angled"
DRILL_POINT_ANGLE = 118.0

TOL = 1e-6
ON_FACE_TOL = 1e-3


def _owner_feature_of_face(obj):
    if context.is_body(obj):
        if obj.Tip is None:
            raise HDError("Body %s has no geometry yet" % obj.Label)
        return obj.Tip
    return obj


def _points(point):
    if point is None:
        return []
    if isinstance(point, (list, tuple)) and point and isinstance(point[0], (list, tuple, App.Vector)):
        return [App.Vector(p) for p in point]
    return [App.Vector(point)]


def _fmt(v):
    return "(%s)" % ", ".join("%g" % round(c, 4) for c in (v.x, v.y, v.z))


_METRIC_TEXT = re.compile(r"M\s*(\d+(?:[.,]\d+)?)(?:\s*[xX\u0445\u0425\u00d7*]\s*(\d+(?:[.,]\d+)?))?$", re.I)
COARSE = {1: .25, 1.2: .25, 1.4: .3, 1.6: .35, 1.8: .35, 2: .4, 2.5: .45, 3: .5, 3.5: .6, 4: .7, 5: .8, 6: 1, 7: 1, 8: 1.25,
          10: 1.5, 12: 1.75, 14: 2, 16: 2, 18: 2.5, 20: 2.5, 22: 2.5, 24: 3, 27: 3, 30: 3.5, 33: 3.5, 36: 4, 39: 4, 42: 4.5,
          45: 4.5, 48: 5, 52: 5, 56: 5.5, 60: 5.5, 64: 6}


COUNTERBORE = {1.6: (3.5, 1.7), 2: (4.3, 2.1), 2.5: (5, 3), 3: (6, 3.4), 3.5: (6.5, 3.9), 4: (8, 4.4), 5: (10, 5.4), 6: (11, 6.4),
               8: (15, 8.6), 10: (18, 10.6), 12: (20, 12.6), 14: (24, 14.6), 16: (26, 16.6), 18: (30, 18.6), 20: (33, 20.6),
               22: (36, 22.8), 24: (40, 24.8), 30: (50, 31), 33: (54, 34), 36: (58, 37), 42: (69, 43), 48: (78, 49),
               56: (90, 57), 64: (103, 65)}
COUNTERSINK = {3: 6, 4: 8, 5: 10, 6: 12, 8: 16, 10: 20, 12: 24, 14: 27, 16: 30, 18: 33, 20: 36, 24: 39}
COUNTERSINK_SMALL = {2: 4.7, 2.5: 5.9}


def seat(kind, thread):
    metric = _metric(thread[1]) if thread and thread[0].startswith("ISOMetric") else None
    if metric is None:
        return None
    d = metric[0]
    if kind == "counterbore":
        found = COUNTERBORE.get(d)
        return (float(found[0]), float(found[1]), "ISO 4762") if found else None
    if d in COUNTERSINK:
        return float(COUNTERSINK[d]), 60.0 if d > 20 else 90.0, "DIN 7991"
    return (COUNTERSINK_SMALL[d], 90.0, "ISO 10642") if d in COUNTERSINK_SMALL else None


def _metric(size):
    m = _METRIC_TEXT.match(str(size).strip())
    return (float(m.group(1).replace(",", ".")),
            float(m.group(2).replace(",", ".")) if m.group(2) else None) if m else None


def thread_spec(text):
    text = " ".join(str(text).split())
    metric = _metric(text)
    if metric:
        d, pitch = metric
        coarse = pitch is None or abs(COARSE.get(d, 0) - pitch) < 1e-6
        return "ISOMetricProfile" if coarse else "ISOMetricFineProfile", "M%g" % d + ("" if coarse else "x%g" % pitch)
    for kind in THREAD_TYPES:
        if text.lower().startswith(kind.lower() + " "):
            return kind, text[len(kind) + 1:]
    raise HDError("Unknown thread %r" % text, "Write M6, M8x1 or a type and its size: UNC 1/4 (types: %s)"
                  % ", ".join(THREAD_TYPES))


def pick_thread_size(feature, size):
    options = list(feature.getEnumerationsOfProperty("ThreadSize"))
    if size in options:
        return size
    for o in options:
        if o.startswith(size + "x") or o == size.replace(" ", ""):
            return o
    wanted = _metric(size)
    for o in options if wanted else ():
        if _metric(o) == wanted:
            return o
    raise HDError("Thread size %s is not available for %s" % (size, feature.ThreadType),
                  "Available: %s" % ", ".join(options[:12]))


TAP_TYPES = ("simple", "clearance", "tapped")
FITS = {"normal": "Normal", "close": "Close", "loose": "Loose"}


def _element(ref, kind, what):
    try:
        obj, sub = ref
    except (TypeError, ValueError):
        raise HDError("%s needs a reference like (object, '%sN')" % (what, kind))
    if not isinstance(sub, str) or not sub.startswith(kind):
        raise HDError("%s needs a reference like (object, '%sN')" % (what, kind))
    return _owner_feature_of_face(obj), sub


def _edge_index(owner, edge):
    for i, e in enumerate(owner.Shape.Edges, 1):
        if e.isSame(edge):
            return "Edge%d" % i
    return None


def circle_edge(ref):
    obj, sub = ref
    owner = _owner_feature_of_face(obj)
    if sub.startswith("Edge"):
        edge = geometry.global_shape(owner, sub)
        if not isinstance(edge.Curve, Part.Circle):
            raise HDError("%s is not a circular edge" % sub,
                          "A concentric hole follows a circular edge or a cylindrical face")
        return owner, sub, edge
    if sub.startswith("Face"):
        local = owner.Shape.getElement(sub)
        if not isinstance(local.Surface, Part.Cylinder):
            raise HDError("%s is not a cylindrical face" % sub,
                          "A concentric hole follows a circular edge or a cylindrical face")
        for e in local.Edges:
            if isinstance(e.Curve, Part.Circle):
                name = _edge_index(owner, e)
                if name:
                    return owner, name, geometry.global_shape(owner, name)
        raise HDError("%s has no circular edge to be concentric to" % sub, "Pick a circular edge instead")
    raise HDError("A concentric hole needs a circular edge or a cylindrical face")


def planar_face_of_edge(owner, edge_name):
    edge = owner.Shape.getElement(edge_name)
    for i, f in enumerate(owner.Shape.Faces, 1):
        if geometry.is_planar(f) and any(e.isSame(edge) for e in f.Edges):
            return "Face%d" % i
    return None


def straight_edge(ref):
    owner, sub = _element(ref, "Edge", "An offset")
    edge = geometry.global_shape(owner, sub)
    if not isinstance(edge.Curve, Part.Line):
        raise HDError("%s is not a straight edge" % sub, "Offsets are measured from straight edges")
    a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
    direction = b - a
    if direction.Length < TOL:
        raise HDError("%s has no length" % sub)
    direction.normalize()
    return owner, sub, a, direction


def offset_centre(plane_point, normal, lines, distances, hint):
    (p1, u1), (p2, u2) = [(geometry.project_to_plane(p, plane_point, normal), u) for p, u in lines]
    n1 = normal.cross(u1)
    n2 = normal.cross(u2)
    n1.normalize()
    n2.normalize()
    denom = u1.dot(n2)
    if abs(denom) < 1e-9:
        raise HDError("The two offset edges are parallel",
                      "Pick two edges that meet at an angle, such as two sides of the face")
    s1 = -1.0 if (hint - p1).dot(n1) < 0 else 1.0
    s2 = -1.0 if (hint - p2).dot(n2) < 0 else 1.0
    y = s1 * distances[0]
    x = (s2 * distances[1] - (p1 - p2).dot(n2) - y * n1.dot(n2)) / denom
    return p1 + u1 * x + n1 * y


def _check_numbers(depth, through, diameter, thread, tap, fit, drill_point, counterbore, countersink):
    if not through and (depth is None or float(depth) <= 0):
        raise HDError("Hole needs a depth or through=True")
    if thread is None and (diameter is None or float(diameter) <= 0):
        raise HDError("Hole needs a diameter or a thread size")
    if tap not in TAP_TYPES:
        raise HDError("tap must be one of %s" % (TAP_TYPES,))
    if tap != "simple" and thread is None:
        raise HDError("Clearance and tapped holes need a thread=(type, size)")
    if fit not in FITS:
        raise HDError("fit must be normal, close or loose")
    if thread and thread[0] not in THREAD_TYPES:
        raise HDError("Unknown thread type %s" % thread[0], "One of: %s" % ", ".join(THREAD_TYPES))
    drill = str(drill_point).strip().lower()
    if drill not in DRILL_POINTS:
        raise HDError("Drill point must be 'flat' or 'angled', not %r" % (drill_point,))
    if counterbore and countersink:
        raise HDError("A hole takes a counterbore or a countersink, not both")
    if counterbore:
        cb_d, cb_depth = (float(v) for v in counterbore)
        if cb_d <= 0:
            raise HDError("Counterbore diameter must be larger than 0 mm")
        if cb_depth < 0:
            raise HDError("Counterbore depth cannot be negative (%g mm)" % cb_depth)
        if not through:
            if cb_depth > float(depth) + TOL:
                raise HDError("The counterbore (%g mm deep) is deeper than the hole (%g mm)" % (cb_depth, float(depth)),
                              "Make the counterbore at most as deep as the hole, or drill through")
            if abs(cb_depth - float(depth)) <= TOL and drill == "angled":
                raise HDError("A counterbore as deep as the hole needs a flat drill point",
                              "With a flat drill point the hole is the counterbore alone, as Fusion builds it; "
                              "or make the counterbore shallower than the hole")
    if countersink:
        cs_d, cs_angle = (float(v) for v in countersink)
        if cs_d <= 0:
            raise HDError("Countersink diameter must be larger than 0 mm")
        if not 0.0 < cs_angle < 180.0:
            raise HDError("Countersink angle must lie between 0 and 180 degrees, not %g" % cs_angle)
    return drill


def _check_cut_against_hole(h, depth, through, counterbore, countersink, equal_depth):
    hole_d = h.Diameter.Value
    if counterbore and not equal_depth:
        cb_d = float(counterbore[0])
        if cb_d <= hole_d + TOL:
            raise HDError("The counterbore (%g mm) must be wider than the hole (%g mm)" % (cb_d, hole_d))
    if countersink:
        cs_d, cs_angle = (float(v) for v in countersink)
        if cs_d <= hole_d + TOL:
            raise HDError("The countersink (%g mm) must be wider than the hole (%g mm)" % (cs_d, hole_d))
        if not through:
            reach = (cs_d - hole_d) / 2.0 / math.tan(math.radians(cs_angle / 2.0))
            if reach >= float(depth) - TOL:
                raise HDError("The countersink reaches %.4g mm deep, the hole only %g mm" % (reach, float(depth)),
                              "Make the hole deeper, the countersink narrower or its angle wider")


class Start(collections.namedtuple("Start", "mode points owner face face_sub plane_point normal circle c_owner c_edge "
                                            "lines sources")):
    __slots__ = ()

    def centres(self):
        if self.sources:
            return [p for _owner, _sub, p in self.sources]
        if self.mode == "concentric":
            return [geometry.project_to_plane(self.circle.Curve.Center, self.plane_point, self.normal)]
        if self.mode == "offsets":
            hint = self.points[0] if self.points else self.face.CenterOfMass
            return [offset_centre(self.plane_point, self.normal, [(l[2], l[3]) for l in self.lines],
                                  [l[4] for l in self.lines], hint)]
        return list(self.points)


def _start(face_ref, point, concentric, offsets, sketch_points):
    modes = [m for m, v in (("concentric", concentric), ("offsets", offsets), ("sketch_points", sketch_points)) if v]
    if len(modes) > 1:
        raise HDError("Place the hole one way: %s were all given" % " and ".join(modes))
    mode = modes[0] if modes else "point"
    points = _points(point)

    circle = c_owner = c_edge = lines = sources = plane_point = normal = None
    if mode == "sketch_points":
        if face_ref is not None or points:
            raise HDError("Holes at sketch points start on the sketch's plane", "Leave face_ref and point out")
        sources = []
        for ref in sketch_points:
            owner, sub = _element(ref, "Vertex", "A sketch point")
            if not owner.isDerivedFrom("Part::Part2DObject"):
                raise HDError("%s is not a sketch" % owner.Label, "Pick points of a sketch")
            sources.append((owner, sub, geometry.global_shape(owner, sub).Point))
        plc = geometry.global_placement(sources[0][0])
        plane_point, normal = plc.Base, plc.Rotation.multVec(App.Vector(0, 0, 1))
        for owner, sub, p in sources:
            if abs((p - plane_point).dot(normal)) > ON_FACE_TOL:
                raise HDError("%s of %s is not in the plane of %s" % (sub, owner.Label, sources[0][0].Label),
                              "Pick points of one sketch, or of sketches in one plane")
        owner = sources[0][0]
        face = face_sub = None
    else:
        if mode == "concentric":
            c_owner, c_edge, circle = circle_edge(concentric)
            if face_ref is None:
                face_name = planar_face_of_edge(c_owner, c_edge)
                if face_name is None:
                    raise HDError("%s does not bound a flat face" % c_edge, "Pick the face to drill into as well")
                face_ref = (c_owner, face_name)
        if face_ref is None:
            raise HDError("Hole needs a face reference like (object, 'FaceN')")
        owner, face_sub = _element(face_ref, "Face", "Hole")
        face = geometry.global_shape(owner, face_sub)
        planar = geometry.is_planar(face)
        if not planar and not geometry.is_cylindrical(face):
            raise HDError("Hole needs a flat or a cylindrical face",
                          "Pick a flat face, or a cylindrical face and a point on it")
        if not planar and mode != "point":
            raise HDError("A %s hole needs a flat face" % ("concentric" if mode == "concentric" else "offset"),
                          "Pick the flat face the hole starts on")
        if planar:
            plane_point, normal = geometry.face_plane(face)
            plane_point = face.CenterOfMass
        if mode == "point":
            if not points:
                raise HDError("Hole needs a point on %s" % face_sub)
            if not planar:
                if len(points) != 1:
                    raise HDError("A hole on a curved face takes one point", "Make one hole per point")
                if face.distToShape(Part.Vertex(points[0]))[0] > ON_FACE_TOL:
                    raise HDError("The point %s is not on %s" % (_fmt(points[0]), face_sub),
                                  "Pick a point on the cylindrical face")
                plane_point = points[0]
        elif mode == "concentric":
            if abs(abs(circle.Curve.Axis.dot(normal)) - 1.0) > 1e-6:
                raise HDError("The circle of %s is not parallel to %s" % (c_edge, face_sub),
                              "A concentric hole needs a circle lying parallel to the face")
            if len(points) > 1:
                raise HDError("A concentric hole is one hole")
        elif mode == "offsets":
            if len(offsets) != 2:
                raise HDError("Offsets need two edges, each with a distance")
            if len(points) > 1:
                raise HDError("A hole placed by offsets is one hole")
            lines = []
            for ref, distance in offsets:
                if float(distance) < 0:
                    raise HDError("An offset cannot be negative (%g mm)" % float(distance))
                e_owner, e_sub, start, direction = straight_edge(ref)
                if abs(direction.dot(normal)) > 1e-6:
                    raise HDError("%s is not parallel to %s" % (e_sub, face_sub),
                                  "Offsets are measured from edges lying parallel to the face")
                lines.append((e_owner, e_sub, start, direction, float(distance)))
    return Start(mode, points, owner, face, face_sub, plane_point, normal, circle, c_owner, c_edge, lines, sources)


def _runs_along(target, start, normal):
    if start.face is not None and geometry.is_planar(start.face) and context.body_of(start.owner) == target:
        return False
    shape = target.Shape
    if shape.isNull() or not shape.Solids:
        return False
    to_shape = shape.Placement.multiply(geometry.global_placement(target).inverse())
    centres = [to_shape.multVec(centre) for centre in start.centres()]
    up = to_shape.Rotation.multVec(normal)
    key = shape.hashCode(), tuple(round(v, 6) for p in centres + [up] for v in p)
    if key != _side[0]:
        _side[:] = [key, _material_ahead(shape, centres, up)]
    return _side[1]


_side = [None, False]


def _material_ahead(shape, centres, up):
    for centre in centres:
        behind, ahead = (shape.isInside(centre + up * step, 1e-7, False) for step in (-0.02, 0.02))
        if behind != ahead:
            return ahead
    middle = geometry.centre_of_mass(shape)
    return middle is not None and (middle - centres[0]).dot(up) > 1e-6


_drilled = {}


def _set_thread(h, thread, tap, fit, model_thread=False):
    ttype, size = thread
    kept = str(h.ThreadClass) if h.Threaded and str(h.ThreadType) == ttype else ""
    h.ThreadType = ttype
    h.ThreadSize = pick_thread_size(h, size)
    if tap == "tapped":
        h.Threaded = True

        classes = h.getEnumerationsOfProperty("ThreadClass") or []
        usual = next((c for c in (kept, "6H", "2B", "Normal") if c in classes), None)
        if usual is not None and str(h.ThreadClass) != usual:
            h.ThreadClass = usual
        h.ModelThread = bool(model_thread)
    else:
        h.Threaded = False

        options = list(h.getEnumerationsOfProperty("ThreadFit"))
        wanted = {"normal": ("Normal", "Medium"), "close": ("Close", "Fine"), "loose": ("Loose", "Coarse")}[fit]
        h.ThreadFit = next((o for o in wanted if o in options), options[0] if options else "Normal")


def drilled_diameter(thread, tap, fit="normal"):
    key = tuple(thread) + (tap, fit)
    if key not in _drilled:
        doc = App.newDocument("HD_HoleSizes", hidden=True, temp=True)
        try:
            h = doc.addObject("PartDesign::Hole", "Hole")
            _set_thread(h, thread, tap, fit)
            _drilled[key] = float(h.Diameter)
        finally:
            App.closeDocument(doc.Name)
    return _drilled[key]


def tool(face_ref, point=None, *, body=None, diameter=None, thread=None, depth=None, through=False, counterbore=None,
         countersink=None, model_thread=False, drill_point=DEFAULT_DRILL_POINT, tap=None, fit="normal", concentric=None,
         offsets=None, sketch_points=None):
    tap = tap or ("tapped" if thread else "simple")
    drill = _check_numbers(depth, through, diameter, thread, tap, fit, drill_point, counterbore, countersink)
    start = _start(face_ref, point, concentric, offsets, sketch_points)
    target = body or context.active_body(start.owner.Document) or context.body_of(start.owner)
    if target is None:
        raise HDError("No body to put the hole in")
    normal = App.Vector(start.normal) if start.normal is not None else \
        start.face.normalAt(*start.face.Surface.parameter(start.plane_point))
    down = normal if _runs_along(target, start, normal) else normal * -1.0
    return bore(target, start.centres(), down, diameter, thread, tap, fit, depth, through, drill, counterbore, countersink)


def bore(target, centres, down, diameter, thread, tap, fit, depth, through, drill, counterbore, countersink):
    r = (drilled_diameter(thread, tap, fit) if thread else float(diameter)) / 2.0
    if through:
        box = target.Shape.BoundBox
        to_world = geometry.global_placement(target).multiply(target.Shape.Placement.inverse())
        far = max((to_world.multVec(box.getPoint(i)) - c).dot(down) for i in range(8) for c in centres)
        deep = tip = max(far, 0.0) + 2.0
    else:
        deep = float(depth)
        tip = deep + (r / math.tan(math.radians(DRILL_POINT_ANGLE / 2.0)) if drill == "angled" else 0.0)
    line = [(0.0, 0.0)]
    if counterbore and float(counterbore[0]) / 2.0 > r:
        wide, seat = float(counterbore[0]) / 2.0, min(float(counterbore[1]), deep)
        line += [(wide, 0.0), (wide, -seat)] + ([(r, -seat)] if seat < deep - TOL else [(0.0, -seat)])
        tip = tip if seat < deep - TOL else None
    elif countersink and float(countersink[0]) / 2.0 > r:
        wide = float(countersink[0]) / 2.0
        line += [(wide, 0.0), (r, -(wide - r) / math.tan(math.radians(float(countersink[1]) / 2.0)))]
    else:
        line.append((r, 0.0))
    if tip is not None:
        line += [(r, -deep), (0.0, -tip)]
    key = tuple((round(x, 6), round(z, 6)) for x, z in line)
    outline = Part.makePolygon([App.Vector(x, 0, z) for x, z in line + line[:1]])
    solid = Part.Face(outline).revolve(App.Vector(), App.Vector(0, 0, 1), 360)
    turn = App.Rotation(App.Vector(0, 0, -1), down)
    return key, solid, [App.Placement(c, turn) for c in centres]


def hole(face_ref, point=None, *, body=None, diameter=None, thread=None, depth=None, through=False,
         counterbore=None, countersink=None, model_thread=False, drill_point=DEFAULT_DRILL_POINT, tap=None,
         fit="normal", name=None, concentric=None, offsets=None, sketch_points=None):
    if tap is None:
        tap = "tapped" if thread else "simple"
    drill = _check_numbers(depth, through, diameter, thread, tap, fit, drill_point, counterbore, countersink)

    start = _start(face_ref, point, concentric, offsets, sketch_points)
    mode, points, owner, face, face_sub, plane_point, normal, circle, c_owner, c_edge, lines, sources = start

    face_body = context.body_of(owner)
    doc = owner.Document
    target = body if body is not None else (context.active_body(doc) if context.active_body(doc) is not None else face_body)
    from hybriddesign.ops import broken
    broken.require(target, "Hole")
    if target is None:
        raise HDError("No body to put the hole in")
    if face_body is None:
        raise HDError("The picked %s does not belong to a body" % ("sketch" if sources else "face"))

    label = name or context.next_label(doc, "Hole")

    tdoc = target.Document
    to_body = geometry.global_placement(target).inverse()

    sk = h = datum = None
    made = []

    def resolve(obj, subs, make_face=None):
        r = refs.resolve(target, obj, subs, make_face=make_face)
        made.append(r)
        return r

    def _rollback():
        if h is not None:
            context.remove_feature(h)
        for obj in (sk, datum):
            if obj is not None:
                try:
                    tdoc.removeObject(obj.Name)
                except Exception:
                    pass
        for r in made:
            binder = r.binder
            if r.created and binder is not None:
                try:
                    if not [u for u in binder.InList if u is not target]:
                        binder.Document.removeObject(binder.Name)
                except Exception:
                    pass
        tdoc.recompute()

    def external(obj, sub):
        r = resolve(obj, [sub], make_face=False)
        index = -3 - sum(len(s) for _, s in sk.ExternalGeometry)

        sk.addExternal(r.obj.Name, r.sub)
        return index

    try:
        radius = (float(thread_diameter(thread)) if thread else float(diameter)) / 2.0
        sk = target.newObject("Sketcher::SketchObject", "HoleSketch")
        sk.Label = label + " Sketch"

        def circle_at(world):
            local = geometry.global_placement(sk).inverse().multVec(App.Vector(world))
            gi = sk.addGeometry(Part.Circle(App.Vector(local.x, local.y, 0), App.Vector(0, 0, 1), radius), False)
            sk.addConstraint(Sketcher.Constraint("Radius", gi, radius))
            return gi, local

        if mode == "sketch_points":
            source = sources[0][0]
            if context.is_inside(target, source):
                sk.AttachmentSupport = [(source, "")]
                sk.MapMode = "ObjectXY"
            else:
                sk.MapMode = "Deactivated"
                sk.Placement = to_body.multiply(geometry.global_placement(source))
            tdoc.recompute([sk])
            for src, sub, p in sources:
                gi, _ = circle_at(p)
                sk.addConstraint(Sketcher.Constraint("Coincident", gi, 3, external(src, sub), 1))
        elif not geometry.is_planar(face):
            ref = resolve(owner, [face_sub])
            datum = target.newObject("PartDesign::Point", "HolePoint")
            datum.Label = label + " Point"
            datum.MapMode = "Deactivated"
            datum.Placement = App.Placement(to_body.multVec(points[0]), App.Rotation())
            tdoc.recompute([datum])
            sk.AttachmentSupport = [(ref.obj, ref.sub), (datum, "")]
            sk.MapMode = "TangentPlane"
            tdoc.recompute([sk])
            gi = sk.addGeometry(Part.Circle(App.Vector(0, 0, 0), App.Vector(0, 0, 1), radius), False)
            sk.addConstraint(Sketcher.Constraint("Radius", gi, radius))
            sk.addConstraint(Sketcher.Constraint("Coincident", gi, 3, -1, 1))
            normal = geometry.global_placement(sk).Rotation.multVec(App.Vector(0, 0, 1))
        else:
            ref = resolve(owner, [face_sub])
            sk.AttachmentSupport = [ref.as_link()]
            sk.MapMode = "FlatFace"
            tdoc.recompute([sk])
            if mode == "concentric":
                gi, _ = circle_at(start.centres()[0])
                sk.addConstraint(Sketcher.Constraint("Coincident", gi, 3, external(c_owner, c_edge), 3))
            elif mode == "offsets":
                gi, _ = circle_at(start.centres()[0])
                for e_owner, e_sub, _, _, distance in lines:
                    index = external(e_owner, e_sub)
                    if distance > TOL:
                        sk.addConstraint(Sketcher.Constraint("Distance", gi, 3, index, distance))
                    else:
                        sk.addConstraint(Sketcher.Constraint("PointOnObject", gi, 3, index))
            else:
                for p in points:
                    gi, local = circle_at(p)
                    sk.addConstraint(Sketcher.Constraint("DistanceX", -1, 1, gi, 3, local.x))
                    sk.addConstraint(Sketcher.Constraint("DistanceY", -1, 1, gi, 3, local.y))
        if App.GuiUp:
            for obj in (sk, datum):
                if obj is not None and obj.ViewObject is not None:
                    obj.ViewObject.Visibility = False

        h = target.newObject("PartDesign::Hole", "Hole")
        h.Label = label
        h.Profile = sk
        give(h, diameter, thread, tap, fit, model_thread, depth, through, drill, counterbore, countersink)
        base_volume = target.Shape.Volume if (target.Shape and not target.Shape.isNull()) else 0.0
        h.Reversed = _runs_along(target, start, normal)

        retry.run(tdoc, h)
        retry.check_single_solid(h, separates=True)
        if h.Shape.Volume > base_volume - 1e-9 and base_volume > 0:
            h.Reversed = not h.Reversed
            retry.run(tdoc, h)
            retry.check_single_solid(h, separates=True)
            if h.Shape.Volume > base_volume - 1e-9:
                off = [p for p in points if face is not None and geometry.is_planar(face)
                       and face.distToShape(Part.Vertex(p))[0] > ON_FACE_TOL]
                if mode == "point" and off:
                    raise HDError("The point %s is not on %s" % (_fmt(off[0]), face_sub),
                                  "Pick a point on the face")
                raise HDError("The hole does not reach %s" % target.Label,
                              "Use through=True, increase the depth, or pick a face of the body itself")
        if len(solids.solids_of(h.Shape)) > 1:
            solids.separate_solids(target, inside=True)
    except Exception:
        _rollback()
        raise
    count = len(sources) if sources else (len(points) if mode == "point" else 1)
    log("hole %s in %s (%d hole(s), %s)" % (label, target.Label, count, mode))
    return h


def give(h, diameter, thread, tap, fit, model_thread, depth, through, drill, counterbore, countersink):
    equal_depth = bool(counterbore) and not through and abs(float(counterbore[1]) - float(depth)) <= TOL
    if thread:
        _set_thread(h, thread, tap, fit, model_thread)
    else:
        h.Threaded = False
        h.ThreadType = "None"
        h.Diameter = float(diameter)
    _check_cut_against_hole(h, depth, through, counterbore, countersink, equal_depth)
    if through:
        h.DepthType = "ThroughAll"
    else:
        h.DepthType = "Dimension"
        h.Depth = float(depth)
    h.DrillPoint = "Angled" if drill == "angled" else "Flat"
    if drill == "angled":
        h.DrillPointAngle = DRILL_POINT_ANGLE
    if counterbore and equal_depth:
        h.Threaded = False
        h.ThreadType = "None"
        h.Diameter = float(counterbore[0])
        h.HoleCutType = "None"
        log("%s: the counterbore is as deep as the hole, so the hole is the counterbore alone" % h.Label)
    elif counterbore:
        cb_d, cb_depth = counterbore
        h.HoleCutType = "Counterbore"
        h.HoleCutCustomValues = True
        h.HoleCutDiameter = float(cb_d)
        h.HoleCutDepth = float(cb_depth)
    elif countersink:
        cs_d, cs_angle = countersink
        h.HoleCutType = "Countersink"
        h.HoleCutCustomValues = True
        h.HoleCutDiameter = float(cs_d)
        h.HoleCutCountersinkAngle = float(cs_angle)
    else:
        h.HoleCutType = "None"


_METRIC = {"M2": 2.0, "M2.5": 2.5, "M3": 3.0, "M4": 4.0, "M5": 5.0, "M6": 6.0, "M8": 8.0, "M10": 10.0, "M12": 12.0,
           "M14": 14.0, "M16": 16.0, "M20": 20.0}


def thread_diameter(thread):
    if not thread:
        return 0.0
    _, size = thread
    if size in _METRIC:
        return _METRIC[size]
    digits = "".join(ch for ch in size if ch.isdigit() or ch == ".")
    try:
        return float(digits)
    except ValueError:
        return 5.0


def follows_only(sketch):
    return (sketch.TypeId == "Sketcher::SketchObject" and sketch.ConstraintCount > 0
            and all(c.Type in ("Radius", "Coincident") for c in sketch.Constraints)
            and any(user.TypeId == "PartDesign::Hole" and user.Profile[0] == sketch
                    and user.Label + " Sketch" == sketch.Label for user in sketch.InList))


def hole_centers(feature):
    sk = feature.Profile[0] if isinstance(feature.Profile, tuple) else feature.Profile
    plc = geometry.global_placement(sk)
    out = []
    for g in sk.Geometry:
        if isinstance(g, Part.Circle):
            out.append(plc.multVec(g.Center))
    return out
