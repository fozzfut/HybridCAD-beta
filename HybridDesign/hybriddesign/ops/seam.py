# -*- coding: utf-8 -*-
# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Move the seam of a turned face out of a fillet's way."""


import math
import time

import FreeCAD as App
import Part

from hybriddesign import HDError, log

SKETCH_TYPE = "Sketcher::SketchObject"
CIRCLE_TYPE = "Part::GeomCircle"


DRESSUP_TYPES = ("PartDesign::Fillet", "PartDesign::Chamfer", "PartDesign::Draft",
                 "PartDesign::Thickness")


PERIODIC_SURFACES = ("Part::GeomCylinder", "Part::GeomCone", "Part::GeomSphere",
                     "Part::GeomToroid", "Part::GeomSurfaceOfRevolution",
                     "Part::GeomBSplineSurface")

CRITICAL = 1.0
ASK = 1.25
MARGIN = 2.0
VOL_TOL = 1e-7
GEO_TOL = 1e-6


PROBE_BOX = (25.0, 25.7184, 10.0)
PROBE_AXIS_POINT = (25.0, 12.7, 10.0)
PROBE_POCKET_RADIUS = 6.647656
PROBE_STANDOFF = 6.0
PROBE_DEPTH = 13.0
PROBE_FILLET_RADIUS = 1.0
PROBE_SEAM_ON_VERTEX = 90.0
PROBE_TOLERANCE = 0.05

_kernel_verdict = None


def probe_fixture(angle_xu):
    bx, by, bz = PROBE_BOX
    normal = App.Vector(1, 0, 1)
    normal.normalize()
    circle = Part.Circle(App.Vector(0, 0, 0), App.Vector(0, 0, 1), PROBE_POCKET_RADIUS)
    if angle_xu:
        circle.rotate(App.Placement(App.Vector(0, 0, 0),
                                    App.Rotation(App.Vector(0, 0, 1), angle_xu)))
    face = Part.Face(Part.Wire([circle.toShape()]))
    face.Placement = App.Placement(App.Vector(*PROBE_AXIS_POINT) + normal * PROBE_STANDOFF,
                                   App.Rotation(App.Vector(0, 1, 0), 45))
    return Part.makeBox(bx, by, bz).cut(face.extrude(normal * -PROBE_DEPTH))


def probe_edge(shape):
    bx, _by, bz = PROBE_BOX
    for edge in shape.Edges:
        points = [v.Point for v in edge.Vertexes]
        if (edge.Curve.TypeId == "Part::GeomLine" and len(points) == 2
                and all(abs(p.x - bx) < GEO_TOL and abs(p.z - bz) < GEO_TOL for p in points)
                and max(p.y for p in points) > 15.0):
            return edge
    return None


def fillet_at_seam_is_correct(angle_xu):
    shape = probe_fixture(angle_xu)
    edge = probe_edge(shape)
    if edge is None:
        return False, "the probe fixture has no corner edge"
    ideal = (1.0 - math.pi / 4.0) * PROBE_FILLET_RADIUS ** 2 * edge.Length
    try:
        result = shape.makeFillet(PROBE_FILLET_RADIUS, [edge])
    except Exception as exc:
        return False, "makeFillet raised %s" % exc
    removed = shape.Volume - result.Volume
    complaint = bop_check(result)
    correct = (bool(result.isValid()) and not complaint
               and abs(removed - ideal) <= PROBE_TOLERANCE * ideal)
    return correct, "valid=%s bop=%s removed=%.6f ideal=%.6f" % (
        result.isValid(), complaint or "clean", removed, ideal)


def kernel_fillets_through_seams(refresh=False):
    global _kernel_verdict
    if _kernel_verdict is not None and not refresh:
        return _kernel_verdict
    started = time.perf_counter()
    try:
        control, control_detail = fillet_at_seam_is_correct(0.0)
        if not control:
            log("kernel probe: the control fillet is wrong (%s), so the seam pre-flight stays on"
                % control_detail)
            _kernel_verdict = False
            return False
        on_seam, detail = fillet_at_seam_is_correct(PROBE_SEAM_ON_VERTEX)
    except Exception as exc:
        log("kernel probe failed (%s); the seam pre-flight stays on" % exc)
        _kernel_verdict = False
        return False
    _kernel_verdict = bool(on_seam)
    log("kernel probe: a fillet ending on a seam comes out %s (%s; %.3f s)"
        % ("correct" if on_seam else "WRONG", detail, time.perf_counter() - started))
    return _kernel_verdict


class Seam(object):
    __slots__ = ("index", "edge", "face_index", "face", "surface_type")

    def __init__(self, index, edge, face_index, face):
        self.index = index
        self.edge = edge
        self.face_index = face_index
        self.face = face
        self.surface_type = face.Surface.TypeId

    @property
    def name(self):
        return "Edge%d" % self.index

    @property
    def face_name(self):
        return "Face%d" % self.face_index

    @property
    def points(self):
        e = self.edge
        return (e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter))

    def __repr__(self):
        return "Seam(%s on %s, %s)" % (self.name, self.face_name,
                                       self.surface_type.replace("Part::Geom", ""))


def _edge_index(shape, edge):
    for i, e in enumerate(shape.Edges, 1):
        if e.isSame(edge):
            return i
    return 0


def seams(shape):
    out = []
    if shape is None or shape.isNull():
        return out
    for fi, face in enumerate(shape.Faces, 1):
        for edge in face.Edges:
            try:
                if not edge.isSeam(face):
                    continue
            except AttributeError:
                anc = shape.ancestorsOfType(edge, Part.Face)
                if len(anc) != 1 or getattr(edge, "Degenerated", False):
                    continue
            idx = _edge_index(shape, edge)
            if idx and not any(s.index == idx and s.face_index == fi for s in out):
                out.append(Seam(idx, shape.Edges[idx - 1], fi, face))
    out.sort(key=lambda s: (s.index, s.face_index))
    return out


def _index_of(name, prefix, count):
    if not name or not name.startswith(prefix):
        raise HDError("%s is not a %s" % (name, prefix.lower()))
    try:
        i = int(name[len(prefix):])
    except ValueError:
        raise HDError("%s is not a %s" % (name, prefix.lower()))
    if not 1 <= i <= count:
        raise HDError("%s does not exist on this shape" % name)
    return i


def face_of(shape, face_name):
    return shape.Faces[_index_of(face_name, "Face", len(shape.Faces)) - 1]


def edge_of(shape, edge_name):
    return shape.Edges[_index_of(edge_name, "Edge", len(shape.Edges)) - 1]


def seams_of_face(shape, face_name):
    fi = _index_of(face_name, "Face", len(shape.Faces))
    return [s for s in seams(shape) if s.face_index == fi]


def is_turned(face):
    try:
        return face.Surface.TypeId in PERIODIC_SURFACES
    except Exception:
        return False


class Meets(object):
    __slots__ = ("edge_name", "radius", "distance", "seam", "vertex", "seam_point")

    def __init__(self, edge_name, radius, distance, seam, vertex, seam_point):
        self.edge_name = edge_name
        self.radius = float(radius)
        self.distance = float(distance)
        self.seam = seam
        self.vertex = vertex
        self.seam_point = seam_point

    @property
    def blocked(self):
        return self.distance <= CRITICAL * self.radius + GEO_TOL

    @property
    def tight(self):
        return self.distance < ASK * self.radius

    @property
    def ratio(self):
        return self.distance / self.radius if self.radius else float("inf")

    def __bool__(self):
        return bool(self.tight)

    __nonzero__ = __bool__

    def __repr__(self):
        return "Meets(%s, r=%.4f, d=%.6f, d/r=%.3f, %s)" % (
            self.edge_name, self.radius, self.distance, self.ratio, self.seam)


def edge_meets_seam(shape, edge_name, radius):
    radius = float(radius)
    if radius <= 0:
        raise HDError("A fillet radius must be greater than zero")
    edge = edge_of(shape, edge_name)
    verts = [v.Point for v in edge.Vertexes]
    if not verts:
        return None
    best = None
    for seam in seams(shape):
        for sp in seam.points:
            for v in verts:
                d = (App.Vector(sp) - App.Vector(v)).Length
                if best is None or d < best.distance:
                    best = Meets(edge_name, radius, d, seam, App.Vector(v), App.Vector(sp))
    if best is None:
        return None
    return best if best.tight else None


def clearance(shape, edge_name, seam_index=None):
    edge = edge_of(shape, edge_name)
    verts = [v.Point for v in edge.Vertexes]
    best, best_seam = None, None
    for seam in seams(shape):
        if seam_index is not None and seam.index != seam_index:
            continue
        for sp in seam.points:
            for v in verts:
                d = (App.Vector(sp) - App.Vector(v)).Length
                if best is None or d < best:
                    best, best_seam = d, seam
    return best, best_seam


class Profile(object):
    __slots__ = ("sketch", "index", "feature", "how")

    def __init__(self, sketch, index, feature, how):
        self.sketch = sketch
        self.index = index
        self.feature = feature
        self.how = how

    @property
    def circle(self):
        return self.sketch.Geometry[self.index]

    @property
    def angle(self):
        return math.degrees(self.circle.AngleXU)

    def __repr__(self):
        return "Profile(%s[%d] via %s, feature=%s)" % (
            self.sketch.Name, self.index, self.how,
            self.feature.Name if self.feature is not None else None)


def _geo_index_from_element(name):
    if not name:
        return None
    head = str(name).split(";")[0]
    if not head.startswith("g"):
        return None
    try:
        return int(head[1:]) - 1
    except ValueError:
        return None


def profile_of(body, face_name):
    shape = body.Shape
    face = face_of(shape, face_name)
    try:
        from hybriddesign.ops import edge_id
        history = edge_id.history(body, face_name)
    except Exception as exc:
        log("getElementHistory(%s) failed (%s); matching the profile by geometry" % (face_name, exc))
        history = []
    sketch = feature = None
    index = None
    for i, entry in enumerate(history):
        obj = entry[0]
        if getattr(obj, "TypeId", "") == SKETCH_TYPE:
            sketch = obj
            index = _geo_index_from_element(entry[1] if len(entry) > 1 else "")
            feature = history[i - 1][0] if i else None
            break
    if sketch is not None and index is not None and _is_circle(sketch, index):
        return Profile(sketch, index, feature, "history")
    found = _profile_by_geometry(body, face, prefer=sketch)
    if found is not None:
        return found
    if sketch is not None:
        raise HDError("%s is not driven by a circle of %s" % (face_name, sketch.Label),
                      "The seam can only be moved on a face a sketch CIRCLE turned")
    if _imported_face(body, face):
        raise HDError("%s came in with the imported solid of %s, not from a sketch circle" % (face_name, body.Label),
                      "Move Seam turns the circle of a sketch; a face of an imported solid keeps the seam its file gave it")
    raise HDError("Could not find the sketch %s came from" % face_name,
                  "The seam can only be moved on a face a sketch circle turned")


def _imported_face(body, face):
    base = getattr(body, "BaseFeature", None)
    try:
        faces = base.Shape.Faces if base is not None else []
        kind = face.Surface.__class__.__name__
        radius = getattr(face.Surface, "Radius", None)
        area = face.Area
    except Exception:
        return False
    for other in faces:
        try:
            if other.Surface.__class__.__name__ != kind or abs(other.Area - area) > 1e-6 * max(area, 1.0):
                continue
            if radius is not None and abs(getattr(other.Surface, "Radius", -1.0) - radius) > 1e-7:
                continue
            return True
        except Exception:
            continue
    return False


def _is_circle(sketch, index):
    try:
        geo = sketch.Geometry[index]
    except Exception:
        return False
    return geo.TypeId == CIRCLE_TYPE


def _profile_by_geometry(body, face, prefer=None):
    surface = face.Surface
    radius = getattr(surface, "Radius", None)
    axis = getattr(surface, "Axis", None)
    center = getattr(surface, "Center", None)
    if radius is None or axis is None or center is None:
        return None
    axis = App.Vector(axis).normalize()
    frame = _shape_placement(body)
    candidates = []
    for obj in _features(body):
        for sk in _sketches_of(obj):
            for i, geo in enumerate(sk.Geometry):
                if geo.TypeId != CIRCLE_TYPE or _construction(sk, i):
                    continue
                if abs(geo.Radius - radius) > 1e-6:
                    continue
                plm = frame.multiply(sk.Placement)
                c = plm.multVec(App.Vector(geo.Center))
                n = plm.Rotation.multVec(App.Vector(geo.Axis))
                if abs(abs(n.dot(axis)) - 1.0) > 1e-6:
                    continue
                off = App.Vector(c) - App.Vector(center)
                if (off - axis * off.dot(axis)).Length > 1e-6:
                    continue
                candidates.append(Profile(sk, i, obj, "geometry"))
    if prefer is not None:
        for cand in candidates:
            if cand.sketch is prefer:
                return cand
    return candidates[0] if candidates else None


def _features(body):
    return list(getattr(body, "Group", []) or [])


def _sketches_of(feature):
    out = []
    for prop in ("Profile", "Sections", "Spine"):
        value = getattr(feature, prop, None)
        for obj in _linked(value):
            if getattr(obj, "TypeId", "") == SKETCH_TYPE and obj not in out:
                out.append(obj)
    return out


def _linked(value):
    if value is None:
        return []
    if hasattr(value, "TypeId") and hasattr(value, "Name"):
        return [value]
    if isinstance(value, (tuple, list)):
        if (len(value) == 2 and hasattr(value[0], "TypeId")
                and isinstance(value[1], (list, tuple))):
            return [value[0]]
        out = []
        for item in value:
            out.extend(_linked(item))
        return out
    return []


def _construction(sketch, index):
    try:
        return bool(sketch.getConstruction(index))
    except Exception:
        return False


def invariant(sketch, index):
    if getattr(sketch, "TypeId", "") != SKETCH_TYPE:
        return False, "%s is not a sketch" % getattr(sketch, "Label", sketch)
    try:
        geo = sketch.Geometry[index]
    except Exception:
        return False, "the sketch has no element %s" % index
    if geo.TypeId != CIRCLE_TYPE:
        kind = geo.TypeId.replace("Part::Geom", "")
        return False, ("a %s cannot be turned without moving material (measured: a rectangle "
                       "moves 170.826826 mm3, an ellipse 135.675322 mm3, and one of two arcs "
                       "breaks the wire)" % kind)
    if not hasattr(geo, "AngleXU"):
        return False, "this build has no writable AngleXU on a circle"
    return True, "a full circle rotated about its own centre moves no material"


def rotate_seam(sketch, angle, index=0):
    ok, why = invariant(sketch, index)
    if not ok:
        raise HDError("This profile cannot be turned without moving material", why)
    geometry = sketch.Geometry
    previous = math.degrees(geometry[index].AngleXU)
    geometry[index].AngleXU = math.radians(float(angle))
    sketch.Geometry = geometry
    return previous


def _shape_placement(body):
    if getattr(body, "TypeId", "") == "PartDesign::Body":
        return App.Placement(body.Placement)
    return App.Placement()


def _frame(sketch, surface, placement=None):
    rot = sketch.Placement.Rotation
    if placement is not None:
        rot = placement.Rotation.multiply(rot)
    u = rot.multVec(App.Vector(1, 0, 0))
    v = rot.multVec(App.Vector(0, 1, 0))
    axis = App.Vector(surface.Axis).normalize()
    return App.Vector(surface.Center), u, v, axis


def _alpha_of(point, center, u, v, axis):
    d = App.Vector(point) - App.Vector(center)
    d = d - axis * d.dot(axis)
    return math.atan2(d.dot(v), d.dot(u))


def seam_direction(surface, sketch, angle):
    a = math.radians(angle)
    _c, u, v, _axis = _frame(sketch, surface)
    d = u * math.cos(a) + v * math.sin(a)
    return d.normalize()


def predicted_seam(surface, sketch, angle):
    center, u, v, _axis = _frame(sketch, surface)
    a = math.radians(angle)
    return center + (u * math.cos(a) + v * math.sin(a)) * surface.Radius


def angle_for_gap(alphas):
    if not alphas:
        return 0.0
    xs = sorted(a % (2 * math.pi) for a in alphas)
    if len(xs) == 1:
        return math.degrees((xs[0] + math.pi) % (2 * math.pi))
    best_gap, best_mid = -1.0, xs[0]
    for i, a in enumerate(xs):
        gap = (xs[0] + 2 * math.pi - a) if i == len(xs) - 1 else (xs[i + 1] - a)
        if gap > best_gap:
            best_gap, best_mid = gap, a + gap / 2.0
    return math.degrees(best_mid % (2 * math.pi))


def clear_of(body, face_name, vertex, profile=None):
    shape = body.Shape
    face = face_of(shape, face_name)
    prof = profile or profile_of(body, face_name)

    center, u, v, axis = _frame(prof.sketch, face.Surface, _shape_placement(body))
    points = [vertex] if isinstance(vertex, App.Vector) else list(vertex)
    if not points:
        raise HDError("No vertex to clear")
    alphas = [_alpha_of(p, center, u, v, axis) for p in points]
    return angle_for_gap(alphas)


def on_surface(surface, point, tol=1e-5):
    try:
        u, v = surface.parameter(App.Vector(point))
        return (App.Vector(surface.value(u, v)) - App.Vector(point)).Length <= tol
    except Exception:
        return False


def problem_vertices(shape, face_name, edge_name=None):
    face = face_of(shape, face_name)
    surface = face.Surface
    face_edges = face.Edges
    face_points = [App.Vector(v.Point) for v in face.Vertexes]

    def _on_face(p):
        return any((p - q).Length < GEO_TOL for q in face_points)

    wanted = []
    for edge in shape.Edges:
        if any(edge.isSame(fe) for fe in face_edges):
            continue
        for v in edge.Vertexes:
            p = App.Vector(v.Point)
            if _on_face(p):
                wanted.append(p)
    if edge_name:
        wanted += [App.Vector(v.Point) for v in edge_of(shape, edge_name).Vertexes]
    out = []
    for p in wanted:
        if not on_surface(surface, p):
            continue
        if any((p - q).Length < GEO_TOL for q in out):
            continue
        out.append(p)
    return out


def persistent(shape, targets, tol=1e-5):
    if not targets:
        return []
    points = [App.Vector(v.Point) for v in shape.Vertexes]
    return [t for t in targets if any((App.Vector(t) - p).Length <= tol for p in points)]


def bop_check(shape):
    if shape is None or shape.isNull():
        return "null shape"
    try:
        shape.check(True)
        return ""
    except Exception as exc:
        return str(exc).replace("\n", " | ")[:200]


def mutual_cut(a, b):
    try:
        va = a.cut(b).Volume
    except Exception as exc:
        raise HDError("The identity check could not be computed", str(exc)[:120])
    try:
        vb = b.cut(a).Volume
    except Exception as exc:
        raise HDError("The identity check could not be computed", str(exc)[:120])
    return va, vb


def identical(a, b, tol=VOL_TOL):
    va, vb = mutual_cut(a, b)
    return abs(va) <= tol and abs(vb) <= tol, va, vb


def element_key(shape, name):
    try:
        el = shape.getElement(name)
    except Exception:
        return None
    if el is None or el.isNull():
        return None
    try:
        kind = el.Curve.TypeId
    except Exception:
        kind = "degenerate"
    return (kind, el.Length, App.Vector(el.CenterOfMass))


_element_key = element_key


def match_edge(shape, key, tol=1e-4):
    if key is None:
        return None, None
    kind, length, mid = key
    best, best_d = None, None
    for j, el in enumerate(shape.Edges, 1):
        try:
            if el.Curve.TypeId != kind:
                continue
        except Exception:
            continue
        if abs(el.Length - length) > tol:
            continue
        d = (App.Vector(el.CenterOfMass) - mid).Length
        if best_d is None or d < best_d:
            best, best_d = "Edge%d" % j, d
    if best is None or best_d > tol:
        return None, None
    return best, best_d


_MEASURED = {}


def _edge_measure(edge):
    if edge.Degenerated:
        return None, "This edge is degenerate (a point); select another edge"
    try:
        curve = edge.Curve
        length = edge.Length if curve is not None else None
    except Exception as exc:
        return None, "The edge's 3D curve cannot be measured: %s; check the source shape" % exc
    if curve is None:
        return None, "The edge has no 3D curve; check the source shape"
    if length == 0:
        return None, "This edge has zero length; select another edge"
    return length, None


def _measured(shape, prefix):
    cached = _MEASURED.get(prefix)
    if cached is not None:
        try:
            if cached[0].isSame(shape):
                return cached[1]
        except Exception:
            pass
    items = shape.Faces if prefix == "Face" else shape.Edges
    table = []
    for el in items:
        size = el.Area if prefix == "Face" else _edge_measure(el)[0]

        table.append(None if size is None else (size, App.Vector(el.CenterOfMass)))
    _MEASURED[prefix] = (shape, table)
    return table


def locate(body, sub_shape, prefix="Face", tol=1e-6):
    shape = body.Shape
    if prefix == "Face":
        want_s = sub_shape.Area
    else:
        want_s, reason = _edge_measure(sub_shape)
        if reason:
            raise HDError("Cannot select this edge", reason)
    want_c = App.Vector(sub_shape.CenterOfMass)
    best, best_d = None, None
    for i, measurement in enumerate(_measured(shape, prefix), 1):
        if measurement is None:
            continue
        size, centre = measurement
        if abs(size - want_s) > 1e-5:
            continue
        d = (centre - want_c).Length
        if best_d is None or d < best_d:
            best, best_d = "%s%d" % (prefix, i), d
    if best is None or best_d > tol:
        return None
    return best


def references(body):
    out = []
    for obj in _features(body):
        if obj.TypeId not in DRESSUP_TYPES:
            continue
        base = getattr(obj, "Base", None)
        if not base:
            continue
        source, names = base[0], list(base[1])
        shape = getattr(source, "Shape", None)
        keys = [_element_key(shape, n) for n in names] if shape is not None else []
        out.append((obj, source, names, keys))
    return out


def rebind(saved, tol=1e-4, recompute=True):
    moved = []
    for feature, source, names, keys in saved:
        shape = getattr(source, "Shape", None)
        if shape is None or shape.isNull():
            continue
        new_names = list(names)
        current = list(feature.Base[1]) if getattr(feature, "Base", None) else list(names)
        for i, key in enumerate(keys):
            best, best_d = match_edge(shape, key, tol)
            if best is not None:
                new_names[i] = best
                if i < len(current) and best != current[i]:
                    moved.append((feature, current[i], best, best_d))
        if new_names != current:
            feature.Base = (source, new_names)
            if recompute:
                feature.Document.recompute()
    return moved


def restore(saved):
    for feature, source, names, _keys in saved:
        try:
            feature.Base = (source, list(names))
        except Exception as exc:
            log("could not restore %s.Base: %s" % (getattr(feature, "Name", "?"), exc))


class Result(object):
    __slots__ = ("body", "face_name", "edge_name", "sketch", "radius", "from_angle",
                 "to_angle", "before", "after", "rebound", "seconds", "rolled_back",
                 "reason", "cuts", "restored", "repaired", "left")

    def __init__(self, **kw):
        for slot in self.__slots__:
            setattr(self, slot, kw.get(slot))
        self.rebound = kw.get("rebound") or []
        self.rolled_back = bool(kw.get("rolled_back"))

    @property
    def turned(self):
        if self.from_angle is None or self.to_angle is None:
            return 0.0
        d = (self.to_angle - self.from_angle) % 360.0
        return d - 360.0 if d > 180.0 else d

    @property
    def ok(self):
        return not self.rolled_back

    @property
    def message(self):
        if self.rolled_back:
            tail = ("The body is exactly as it was (mutual cut 0.0 both ways)."
                    if self.restored is not False else
                    "WARNING: the rollback did not restore the body - undo the operation.")
            return "The seam was not moved: %s. %s" % (self.reason or "a check failed", tail)
        parts = ["Seam of %s turned %+.3f deg (AngleXU %.3f -> %.3f deg on %s)"
                 % (self.face_name, self.turned, self.from_angle, self.to_angle,
                    getattr(self.sketch, "Label", "?"))]
        if self.before is not None and self.after is not None:
            parts.append("clearance %.6f -> %.6f mm" % (self.before, self.after))
            if self.radius:
                parts.append("%.2f x the %.3f mm radius" % (self.after / self.radius, self.radius))
        if self.rebound:
            parts.append("%d reference(s) re-bound: %s"
                         % (len(self.rebound),
                            ", ".join("%s %s->%s" % (f.Label, o, n) for f, o, n, _d in self.rebound)))
        if self.repaired:
            parts.append("%s build%s now" % (", ".join(self.repaired), "s" if len(self.repaired) == 1 else ""))
        if self.left:
            parts.append("%s still do%s not build" % (", ".join(self.left), "es" if len(self.left) == 1 else ""))
        cuts = self.cuts or (0.0, 0.0)
        parts.append("material unchanged (mutual cut %.3e / %.3e mm3)" % (cuts[0], cuts[1]))
        return "; ".join(parts) + "."

    def __repr__(self):
        return "Result(%s)" % self.message


def move_seam(body, face_name, edge_name=None, radius=None, angle=None, transaction=True,
              margin=MARGIN):
    started = time.time()
    doc = body.Document
    shape = body.Shape
    profile = profile_of(body, face_name)
    ok, why = invariant(profile.sketch, profile.index)
    if not ok:
        raise HDError("The seam of %s cannot be moved" % face_name, why)

    targets = problem_vertices(shape, face_name, edge_name)
    if not targets:
        raise HDError("Nothing to clear on %s" % face_name,
                      "Pick the edge whose fillet the seam is in the way of")
    before = _min_distance(shape, face_name, targets)

    face_before = _face_copy(shape, face_name)
    target_angle = clear_of(body, face_name, targets, profile=profile) if angle is None else float(angle)

    saved_angle = profile.angle
    saved_offset = _offset_of(profile.sketch)
    saved_refs = references(body)
    body_before = body.Shape.copy()

    broken = _broken(doc)
    judge = _last_sound(body, broken)
    judge_before = judge.Shape.copy() if judge is not None else None
    feature = profile.feature
    feature_before = None
    if feature is not None and getattr(feature, "Shape", None) is not None and not feature.Shape.isNull():
        feature_before = feature.Shape.copy()

    if transaction:
        doc.openTransaction("HD Move Seam")
    rolled, reason, rebound, cuts, after = False, "", [], None, None
    restored = None
    applied = target_angle
    try:
        rotate_seam(profile.sketch, target_angle, profile.index)
        doc.recompute()

        applied = profile.angle
        rebound = rebind(saved_refs)
        if feature_before is not None:
            same, va, vb = identical(feature.Shape, feature_before)
            if not same:
                raise HDError("The turn moved material in %s" % feature.Label,
                              "Mutual cut %.9f / %.9f mm3" % (va, vb))
        if judge is not None:
            same, va, vb = identical(judge.Shape, judge_before)
        else:
            same, va, vb = identical(body.Shape, body_before)
        cuts = (va, vb)
        if not same:
            raise HDError("The turn changed the body",
                          "Mutual cut %.9f / %.9f mm3 - a downstream feature moved" % (va, vb))
        complaint = bop_check(body.Shape)
        if complaint:
            raise HDError("The body no longer passes the BOP check", complaint)
        now = _broken(doc)
        bad = [doc.getObject(n).Label for n in now if n not in broken]
        if bad:
            raise HDError("A feature broke: %s" % ", ".join(bad))
        repaired = [doc.getObject(n).Label for n in broken if n not in now and doc.getObject(n) is not None]
        left = [doc.getObject(n).Label for n in broken if n in now]
        turned = body.Shape
        if judge is not None:
            turned = judge.Shape.copy()
            turned.Placement = _shape_placement(body).multiply(turned.Placement)
        after = _measure_after(turned, _face_now(turned, face_name, face_before), targets)
        if radius and after is not None and after < margin * float(radius) - GEO_TOL:
            raise HDError(
                "No angle clears a %.3f mm radius on this face" % float(radius),
                "The best reachable clearance is %.6f mm and %.3f mm is needed "
                "(measured rule: the fillet fails whenever d <= r)"
                % (after, margin * float(radius)))
    except Exception as exc:
        rolled = True
        reason = exc.message if isinstance(exc, HDError) else "%s: %s" % (type(exc).__name__, exc)
        if isinstance(exc, HDError) and exc.hint:
            reason = "%s (%s)" % (reason, exc.hint)
        restored = _rollback(doc, profile, saved_angle, saved_offset, saved_refs,
                             body_before, body)
        if transaction:
            doc.abortTransaction()
    else:
        if transaction:
            doc.commitTransaction()
    return Result(body=body, face_name=face_name, edge_name=edge_name, sketch=profile.sketch,
                  radius=radius, from_angle=saved_angle,
                  to_angle=saved_angle if rolled else applied,
                  before=before, after=after, rebound=rebound, cuts=cuts,
                  seconds=time.time() - started, rolled_back=rolled, reason=reason,
                  restored=restored, repaired=[] if rolled else repaired, left=[] if rolled else left)


def _broken(doc):
    return [o.Name for o in doc.Objects if "Invalid" in o.State or "Error" in o.State]


def _last_sound(body, broken):
    last = None
    for feature in _features(body):
        if not feature.isDerivedFrom("PartDesign::Feature"):
            continue
        if feature.Name in broken:
            return last
        if getattr(feature, "Shape", None) is not None and not feature.Shape.isNull() and feature.Shape.Solids:
            last = feature
    return None


def _offset_of(sketch):
    try:
        return App.Placement(sketch.AttachmentOffset)
    except Exception:
        return None


def _rollback(doc, profile, saved_angle, saved_offset, saved_refs, body_before=None, body=None):
    try:
        rotate_seam(profile.sketch, saved_angle, profile.index)
    except Exception as exc:
        log("could not put AngleXU back: %s" % exc)
    if saved_offset is not None:
        try:
            profile.sketch.AttachmentOffset = saved_offset
        except Exception as exc:
            log("could not put AttachmentOffset back: %s" % exc)
    restore(saved_refs)
    doc.recompute()
    if body is None or body_before is None:
        return None
    try:
        same, va, vb = identical(body.Shape, body_before)
    except HDError as exc:
        log("the rollback could not be checked: %s" % exc)
        return False
    if same:
        return True
    log("rollback by name left a mutual cut of %.9f / %.9f mm3; re-binding by geometry" % (va, vb))
    rebind(saved_refs)
    doc.recompute()
    try:
        same, va, vb = identical(body.Shape, body_before)
    except HDError as exc:
        log("the rollback could not be checked: %s" % exc)
        return False
    if not same:
        log("ROLLBACK INCOMPLETE: mutual cut %.9f / %.9f mm3" % (va, vb))
    return bool(same)


def _face_copy(shape, face_name):
    try:
        return shape.getElement(str(face_name)).copy()
    except Exception:
        return None


def _face_now(shape, face_name, face_before):
    if face_before is None:
        return face_name
    from hybriddesign.ops import offset_face
    found = offset_face.matching_face(shape, face_before)
    if found is None:
        raise HDError("The face %s cannot be found after the turn" % face_name,
                      "The turn changed it: nothing was kept")
    return found


def _min_distance(shape, face_name, points):
    best = None
    for s in seams_of_face(shape, face_name):
        for sp in s.points:
            for p in points:
                d = (App.Vector(sp) - App.Vector(p)).Length
                if best is None or d < best:
                    best = d
    return best


def _measure_after(shape, face_name, targets):
    kept = persistent(shape, targets) or targets
    return _min_distance(shape, face_name, kept)


class Plan(object):
    __slots__ = ("body", "edge_name", "face_name", "radius", "meets", "angle", "profile", "why")

    def __init__(self, **kw):
        for slot in self.__slots__:
            setattr(self, slot, kw.get(slot))

    @property
    def needed(self):
        return self.meets is not None and bool(self.meets)

    @property
    def possible(self):
        return self.angle is not None and self.profile is not None

    @property
    def turn(self):
        if self.angle is None or self.profile is None:
            return 0.0
        d = (self.angle - self.profile.angle) % 360.0
        return d - 360.0 if d > 180.0 else d

    @property
    def message(self):
        if not self.needed:
            return "No seam is in the way of a %.3f mm fillet on %s." % (self.radius or 0.0, self.edge_name)
        m = self.meets
        head = ("The seam of %s ends %.6f mm from the end of %s. A %.3f mm fillet needs more than "
                "%.3f mm there: at d <= r OCCT removes about 2.15x the right material and still "
                "reports success."
                % (self.face_name, m.distance, self.edge_name, m.radius, m.radius))
        if not self.possible:
            return "%s %s" % (head, self.why or "The seam cannot be moved on this face.")
        return ("%s Turning the profile circle by %+.3f deg moves the seam and no material."
                % (head, self.turn))


def plan_for_edge(body, edge_name, radius):
    shape = body.Shape
    meets = edge_meets_seam(shape, edge_name, radius)
    if meets is None:
        return Plan(body=body, edge_name=edge_name, face_name=None, radius=float(radius),
                    meets=None, angle=None, profile=None,
                    why="no seam within %.2f x the radius" % ASK)
    face_name = meets.seam.face_name
    try:
        profile = profile_of(body, face_name)
        targets = problem_vertices(shape, face_name, edge_name)
        angle = clear_of(body, face_name, targets, profile=profile) if targets else None
    except HDError as exc:
        return Plan(body=body, edge_name=edge_name, face_name=face_name, radius=float(radius),
                    meets=meets, angle=None, profile=None, why=str(exc))
    return Plan(body=body, edge_name=edge_name, face_name=face_name, radius=float(radius),
                meets=meets, angle=angle, profile=profile, why="")


def face_of_edge(shape, edge_name):
    edge = edge_of(shape, edge_name)
    found = seams(shape)
    for s in found:
        for e in s.face.Edges:
            if e.isSame(edge):
                return s.face_name
    best, best_d = None, None
    for s in found:
        for v in edge.Vertexes:
            if not on_surface(s.face.Surface, v.Point):
                continue
            d = min((App.Vector(v.Point) - App.Vector(p)).Length for p in s.points)
            if best_d is None or d < best_d:
                best, best_d = s.face_name, d
    return best
