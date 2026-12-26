# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sketch patterns held together by constraints: Rectangular Pattern, Circular Pattern and Pattern on Path."""
import bisect
import contextlib
import json
import math

import FreeCAD as App
import Part
import Sketcher

from hybriddesign import HDError, log
from hybriddesign.ops import geometry, patterns
from hybriddesign.ops import sketch_tools as st

PROP = "HDSketchPatterns"
KINDS = ("rectangular", "circular", "path")
UNDEF = -2000
EDGE, START, END, MID = st.EDGE, st.START, st.END, st.MID
H_AXIS, V_AXIS = st.H_AXIS, st.V_AXIS
TOL = 1e-9
V = App.Vector
SUPPORTED = (Part.LineSegment, Part.Circle, Part.ArcOfCircle, Part.Point)
KIND_WORDS = {"LineSegment": "Line", "Circle": "Circle", "ArcOfCircle": "Arc", "Point": "Point",
              "Ellipse": "Ellipse", "ArcOfEllipse": "Arc of ellipse", "BSplineCurve": "Spline",
              "ArcOfHyperbola": "Hyperbola", "ArcOfParabola": "Parabola"}
POINT_WORDS = {START: "Start", END: "End", MID: "Centre"}


def records(sketch):
    if PROP not in sketch.PropertiesList:
        return []
    try:
        data = json.loads(getattr(sketch, PROP) or "[]")
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    return [r for r in data if isinstance(r, dict) and r.get("kind") in KINDS and r.get("id")]


def _save(sketch, recs):
    if PROP not in sketch.PropertiesList:
        sketch.addProperty("App::PropertyString", PROP, "HybridDesign",
                           "HybridDesign sketch patterns: source, copies and values by GeometryId (JSON)")
        sketch.setEditorMode(PROP, 2)
    setattr(sketch, PROP, json.dumps(recs, sort_keys=True, ensure_ascii=False))


def _next_id(sketch):
    used = {r["id"] for r in records(sketch)}
    n = 1
    while "P%d" % n in used:
        n += 1
    return "P%d" % n


def gid_map(sketch):
    return {sketch.getGeometryId(i): i for i in range(sketch.GeometryCount)}


def _signature(geo):
    if isinstance(geo, Part.Point):
        return [round(geo.X, 6), round(geo.Y, 6)]
    out = []
    for attr in ("StartPoint", "EndPoint", "Center"):
        p = getattr(geo, attr, None)
        if isinstance(p, App.Vector):
            out += [round(p.x, 6), round(p.y, 6)]
    return out


def ref_of(sketch, name):
    geo, pos = st.element_ref(sketch, name)
    if geo == H_AXIS and pos == START:
        return {"root": True}
    if geo == H_AXIS:
        return {"axis": "H"}
    if geo == V_AXIS:
        return {"axis": "V"}
    if geo <= -3:
        return {"external": -geo - 3, "pos": pos, "sig": _signature(st.geometry(sketch, geo))}
    return {"geo": sketch.getGeometryId(geo), "pos": pos}


def resolve_ref(sketch, ref, ids=None):
    if not ref:
        return None
    if ref.get("root"):
        return H_AXIS, START
    if ref.get("axis") == "H":
        return H_AXIS, EDGE
    if ref.get("axis") == "V":
        return V_AXIS, EDGE
    if "external" in ref:
        geo = -3 - int(ref["external"])
        try:
            g = st.geometry(sketch, geo)
        except (IndexError, HDError):
            return None
        if ref.get("sig") is not None and _signature(g) != list(ref["sig"]):
            return None
        return geo, int(ref.get("pos", EDGE))
    ids = gid_map(sketch) if ids is None else ids
    index = ids.get(ref.get("geo"))
    return None if index is None else (index, int(ref.get("pos", EDGE)))


def name_of(sketch, ref):
    r = resolve_ref(sketch, ref)
    if r is None:
        return None
    geo, pos = r
    if ref.get("root"):
        return "RootPoint"
    if geo == H_AXIS:
        return "H_Axis"
    if geo == V_AXIS:
        return "V_Axis"
    if pos == EDGE:
        return ("ExternalEdge%d" % (-geo - 2)) if geo <= -3 else ("Edge%d" % (geo + 1))

    for k in range(4 * (sketch.GeometryCount + len(sketch.ExternalGeo)) + 8):
        g, p = sketch.getGeoVertexIndex(k)
        if g == UNDEF:
            return None
        if (g, p) == (geo, pos):
            return "Vertex%d" % (k + 1)
    return None


def describe(sketch, ref):
    if ref.get("root"):
        return "Origin"
    if ref.get("axis"):
        return "%s axis" % ref["axis"]
    r = resolve_ref(sketch, ref)
    if r is None:
        return "deleted"
    geo, pos = r
    word = KIND_WORDS.get(type(st.geometry(sketch, geo)).__name__, "Element")
    number = (-geo - 2) if geo <= -3 else geo + 1
    text = ("External %s %d" % (word.lower(), number)) if geo <= -3 else "%s %d" % (word, number)
    if pos == EDGE or isinstance(st.geometry(sketch, geo), Part.Point):
        return text
    return "%s: %s" % (POINT_WORDS.get(pos, "Point"), text[0].lower() + text[1:])


def _int(value, what):
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        raise HDError("%s is a whole number, not %r" % (what, value))
    if n < 1 or float(value) != n:
        raise HDError("%s is a whole number of 1 or more, not %r" % (what, value))
    return n


def _num(value, what, default=0.0):
    if value is None:
        return default
    try:
        x = float(value)
    except (TypeError, ValueError):
        raise HDError("%s is a number, not %r" % (what, value))
    if not math.isfinite(x):
        raise HDError("%s is a finite number, not %r" % (what, value))
    return x


def members(sketch, exclude=None):
    out = {}
    for r in records(sketch):
        if r["id"] == exclude:
            continue
        for gid in [g for c in r.get("copies", []) for g in c] + list(r.get("helpers", [])):
            out[gid] = r["id"]
    return out


def normalize(sketch, spec, exclude=None):
    kind = spec.get("kind")
    if kind not in KINDS:
        raise HDError("Unknown kind of pattern: %r" % (kind,))
    out = dict(spec)
    source = list(spec.get("source") or [])
    if not source:
        raise HDError("Select the sketch curves or points to pattern")
    ids = gid_map(sketch)
    taken = members(sketch, exclude)
    for gid in source:
        index = ids.get(gid)
        if index is None:
            raise HDError("The pattern's source was deleted from the sketch", "Select the objects again")
        geo = sketch.Geometry[index]
        if not isinstance(geo, SUPPORTED):
            raise HDError("%s cannot be in a sketch pattern yet: lines, arcs, circles and points can"
                          % KIND_WORDS.get(type(geo).__name__, type(geo).__name__), "Take it out of the selection")
        if gid in taken:
            raise HDError("%s is a copy or a helper line of the pattern %s: pattern the source"
                          % (describe(sketch, {"geo": gid, "pos": EDGE}), taken[gid]),
                          "Or change that pattern with Edit Pattern")
    out["source"] = source
    if kind == "rectangular":
        n1, n2 = _int(spec.get("count", 3), "Quantity"), _int(spec.get("count2", 1), "Quantity 2")
        if n1 * n2 < 2:
            raise HDError("The quantity must be 2 or more")
        if not spec.get("direction"):
            raise HDError("Pick a direction")
        d1, d2 = _num(spec.get("distance"), "Distance"), _num(spec.get("distance2"), "Distance 2")
        if n1 > 1 and abs(d1) < TOL:
            raise HDError("The distance cannot be zero")
        if n2 > 1 and abs(d2) < TOL:
            raise HDError("Distance 2 cannot be zero")
        out.update(count=n1, count2=n2, mode=spec.get("mode", "spacing"), distance=d1, distance2=d2,
                   symmetric=bool(spec.get("symmetric")), symmetric2=bool(spec.get("symmetric2")),
                   direction2=spec.get("direction2") or None)
    elif kind == "circular":
        n = _int(spec.get("count", 3), "Quantity")
        if n < 2:
            raise HDError("The quantity must be 2 or more")
        angle = _num(spec.get("angle"), "Angle", 360.0)
        if abs(angle) < TOL or abs(angle) > 360.0 + 1e-6:
            raise HDError("The angle is from 0 to 360°")
        if not spec.get("center"):
            raise HDError("Pick a centre")
        out.update(count=n, angle=angle, symmetric=bool(spec.get("symmetric")))
    else:
        n = _int(spec.get("count", 3), "Quantity")
        if n < 2:
            raise HDError("The quantity must be 2 or more")
        if not spec.get("path"):
            raise HDError("Pick a path")
        distance = _num(spec.get("distance"), "Distance")
        if abs(distance) < TOL:
            raise HDError("The distance cannot be zero")
        for ref in (spec["path"] if isinstance(spec["path"], list) else [spec["path"]]):
            if ref.get("root") or ref.get("axis"):
                raise HDError("A path is a sketch curve, not an axis or the origin",
                              "Pick lines, arcs or splines of the sketch")
            r = resolve_ref(sketch, ref, ids)
            if r is None:
                raise HDError("The path was deleted from the sketch", "Pick the path again")
            if r[1] != EDGE or isinstance(st.geometry(sketch, r[0]), Part.Point):
                raise HDError("A path is a sketch curve, not a point", "Pick lines, arcs or splines of the sketch")
            if ref.get("geo") in source:
                raise HDError("The path cannot be part of the source", "Take the path's curve out of the objects")
        out.update(count=n, mode=spec.get("mode", "spacing"), distance=abs(distance),
                   orientation=spec.get("orientation", "identical"), flip=bool(spec.get("flip")))
    if out.get("mode", "spacing") not in ("spacing", "extent"):
        raise HDError("The distance type is spacing or extent")
    return out


def direction_of(sketch, ref, what="Direction"):
    r = resolve_ref(sketch, ref)
    if r is None:
        raise HDError("%s was deleted from the sketch" % what, "Pick %s again" % what.lower())
    geo, pos = r
    if pos != EDGE:
        raise HDError("%s is a line or an axis of the sketch, not a point" % what, "Pick a line, the H axis or the V axis")
    if geo == H_AXIS:
        return V(1, 0, 0)
    if geo == V_AXIS:
        return V(0, 1, 0)
    g = st.geometry(sketch, geo)
    if not isinstance(g, Part.LineSegment):
        raise HDError("%s is a line or an axis of the sketch" % what, "Pick a line, the H axis or the V axis")
    d = g.EndPoint.sub(g.StartPoint)
    if d.Length < TOL:
        raise HDError("%s is a line of zero length" % what)
    d.normalize()
    return d


def center_of(sketch, ref):
    r = resolve_ref(sketch, ref)
    if r is None:
        raise HDError("The centre was deleted from the sketch", "Pick the centre again")
    geo, pos = r
    if ref.get("root"):
        return V(0, 0, 0)
    g = st.geometry(sketch, geo)
    if pos == EDGE:
        if isinstance(g, (Part.Circle, Part.ArcOfCircle)):
            return V(g.Center.x, g.Center.y, 0)
        if isinstance(g, Part.Point):
            return V(g.X, g.Y, 0)
        raise HDError("A centre is a point, a circle or an arc", "Pick a point, a circle, an arc or the origin")
    p = sketch.getPoint(geo, pos)
    return V(p.x, p.y, 0)


def _cross(a, b):
    return a.x * b.y - a.y * b.x


def _rect_offsets(spec):
    mode = spec.get("mode", "spacing")
    o1 = patterns.linear_offsets(spec["count"], spec["distance"], mode, spec.get("symmetric", False))
    n2 = spec.get("count2", 1)
    o2 = patterns.linear_offsets(n2, spec.get("distance2", 0.0), mode, spec.get("symmetric2", False)) if n2 > 1 else [0.0]
    return o1, o2


def _rect_directions(sketch, spec):
    u1 = direction_of(sketch, spec["direction"])
    u2 = direction_of(sketch, spec["direction2"], "Direction 2") if spec.get("direction2") else V(-u1.y, u1.x, 0)

    if spec.get("count2", 1) > 1 and abs(_cross(u1, u2)) < patterns.PARALLEL_SINE:
        raise HDError(patterns.PARALLEL_MESSAGE, "Pick a direction 2 across the first, or leave it empty")
    return u1, u2


def transforms(sketch, spec):
    spec = normalize(sketch, spec, exclude=spec.get("id"))
    kind = spec["kind"]
    if kind == "rectangular":
        u1, u2 = _rect_directions(sketch, spec)
        o1, o2 = _rect_offsets(spec)
        return [((i, j), App.Placement(u1 * a + u2 * b, App.Rotation()))
                for i, a in enumerate(o1) for j, b in enumerate(o2) if abs(a) > TOL or abs(b) > TOL]
    if kind == "circular":
        c = center_of(sketch, spec["center"])
        angles = patterns.circular_angles(spec["count"], spec["angle"], spec["symmetric"])
        return [(k, App.Placement(V(0, 0, 0), App.Rotation(V(0, 0, 1), a), c))
                for k, a in enumerate(angles) if abs(a) > TOL]
    stations, _start = path_stations(sketch, spec)
    return [(k, plc) for k, plc, _info in stations[1:]]


TOPOLOGY = ("Coincident", "Tangent", "Perpendicular", "Parallel", "Equal", "PointOnObject", "Symmetric")
DIMENSIONAL = ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle")
VIA_POINT = {"Tangent": "TangentViaPoint", "Perpendicular": "PerpendicularViaPoint", "Angle": "AngleViaPoint"}


PLACEMENT = ("Coincident", "PointOnObject", "DistanceX", "DistanceY", "Distance", "Block", "Horizontal", "Vertical")


OFFSETS = ("OffsetX", "OffsetY", "OffsetAlong", "OffsetAcross")
AIM = frozenset(("Aim",))
BOTH = ("OffsetAlong", "OffsetAcross")
TILT = 1.0


QUARTER = math.pi / 2


def _weight(follow):
    return 1


def _geos(c):
    return [g for g in (c.First, c.Second, c.Third) if g != UNDEF]


def _classify(sketch, c):
    t, two = c.Type, c.Second != UNDEF
    if t == "Block":
        return "skip"
    if t in TOPOLOGY:
        return "topo"
    if t in DIMENSIONAL and not c.Driving:
        return "skip"
    if t in ("Radius", "Diameter"):
        return "size"
    if t == "Distance" and not two:
        if c.FirstPos != EDGE:
            return "skip"
        if isinstance(sketch.Geometry[c.First], Part.LineSegment):
            return "size"
        return "dim"
    if t in ("Distance", "Angle") and two:
        return "dim"
    if t in ("Horizontal", "Vertical"):
        return "orient_pts" if two else "orient"
    if t == "Angle" and not isinstance(sketch.Geometry[c.First], Part.LineSegment):
        return "dim"
    if t == "Angle":
        return "orient_angle"
    if t in ("DistanceX", "DistanceY"):
        return "orient_dim" if (two or c.FirstPos == EDGE) else "skip"
    return "unknown"


def _pins(sketch, c):
    return _classify(sketch, c) == "skip" and (c.Type == "Block" or c.Driving)


def _mixed(c, new, rotated, orig=None):
    o = (lambda g: g) if orig is None else orig.__getitem__
    geos = _geos(c)
    picked = [g for g in geos if g in new]
    if (c.Type in ("Equal", "Parallel", "Perpendicular", "Angle") and len(geos) == 2 and len(picked) == 1
            and c.FirstPos == EDGE and c.SecondPos == EDGE and (c.Type != "Angle" or c.Driving)):
        g = picked[0]
        if c.Type == "Equal":
            return Sketcher.Constraint("Equal", new[g], o(g))
        if not rotated:
            return _same_sense(o(g), new[g])
        return None
    if c.Type in PLACEMENT:
        return "place"
    return None


def _same_sense(orig_line, copy_line, quiet=None):
    c = Sketcher.Constraint("Angle", orig_line, copy_line, 0.0)
    if quiet is not None:
        quiet.add(id(c))
    return c


def _remapped(c, new):
    m = lambda g: new.get(g, g)
    t = c.Type
    a, pa, b, pb, d, pd = c.First, c.FirstPos, c.Second, c.SecondPos, c.Third, c.ThirdPos
    if d != UNDEF and t in VIA_POINT:
        args, t = [m(a), m(b), m(d), pd], VIA_POINT[t]
    elif b == UNDEF:
        args = [m(a)] + ([pa] if pa != EDGE else [])
    elif d == UNDEF:
        if pa == EDGE and pb == EDGE:
            args = [m(a), m(b)]
        elif pb == EDGE:
            args = [m(a), pa, m(b)]
        elif pa == EDGE:
            args = [m(b), pb, m(a)]
        else:
            args = [m(a), pa, m(b), pb]
    else:
        args = [m(a), pa, m(b), pb, m(d)] + ([pd] if pd != EDGE else [])
    if t in DIMENSIONAL or t == "AngleViaPoint":
        args.append(c.Value)
    return Sketcher.Constraint(t, *args)


def _line_angle(sketch, geo):
    g = sketch.Geometry[geo]
    d = g.EndPoint.sub(g.StartPoint)
    return math.atan2(d.y, d.x)


def _of_source(originals, src):
    src = set(src)
    return [(ci, c) for ci, c in originals if any(g in src for g in _geos(c))]


def _mapped(sketch, originals, new, rotated, key, orig=None, quiet=None):
    o = (lambda g: g) if orig is None else orig.__getitem__
    out, exprs, unmapped = [], [], 0
    tied = set()

    def _tie(con):
        sig = (con.Type, con.First, con.FirstPos, con.Second, con.SecondPos)
        if sig not in tied:
            tied.add(sig)
            out.append(con)
            if quiet is not None and con.Type == "Angle":
                quiet.add(id(con))
    for ci, c in originals:
        geos = _geos(c)
        if not geos or not any(g in new for g in geos):
            continue
        if any(g not in new for g in geos):
            carried = _mixed(c, new, rotated, orig)
            if carried == "place":
                continue
            if carried is None:
                unmapped += 1
            else:
                _tie(carried)
            continue
        kind = _classify(sketch, c)
        if kind == "skip":
            continue
        if kind == "topo" or (kind in ("orient", "orient_pts") and not rotated):
            out.append(_remapped(c, new))
            continue
        if kind == "size":
            _tie(Sketcher.Constraint("Equal", new[c.First], o(c.First)))
            continue
        if kind == "dim" or (kind in ("orient_dim", "orient_angle") and not rotated):
            out.append(_remapped(c, new))
            exprs.append((len(out) - 1, "Constraints[%d]" % ci))
            continue
        if rotated and kind in ("orient", "orient_angle") and key is not None and key[1] is not None:
            line = c.First
            if line == key[0]:
                continue
            absolute = {"Horizontal": "0 deg", "Vertical": "90 deg"}.get(c.Type, "Constraints[%d]" % ci)
            if absolute in ("0 deg", "90 deg") and key[1] in ("0 deg", "90 deg"):
                kind_word = "Parallel" if absolute == key[1] else "Perpendicular"
                out.append(Sketcher.Constraint(kind_word, new[line], new[key[0]]))
                continue
            now = _line_angle(sketch, line) - _line_angle(sketch, key[0])
            out.append(Sketcher.Constraint("Angle", new[key[0]], new[line], now))
            exprs.append((len(out) - 1, "(%s) - (%s)" % (absolute, key[1])))
            continue
        unmapped += 1
    return out, exprs, unmapped


def _key_line(sketch, src, originals):
    found = {}
    for ci, c in originals:
        if c.First in src and c.Second == UNDEF and isinstance(sketch.Geometry[c.First], Part.LineSegment):
            if c.Type == "Horizontal":
                found.setdefault(c.First, "0 deg")
            elif c.Type == "Vertical":
                found.setdefault(c.First, "90 deg")
            elif c.Type == "Angle" and c.Driving:
                found.setdefault(c.First, "Constraints[%d]" % ci)
    for g in src:
        if g in found:
            return g, found[g]
    for g in src:
        if isinstance(sketch.Geometry[g], Part.LineSegment):
            return g, None
    return None


def _anchor(sketch, src, key):
    if key is not None:
        return key[0], START
    for g in src:
        if isinstance(sketch.Geometry[g], (Part.Circle, Part.ArcOfCircle)):
            return g, MID
    for g in src:
        if isinstance(sketch.Geometry[g], Part.Point):
            return g, START
    return src[0], START


def _point(sketch, geo, pos):
    p = sketch.getPoint(geo, pos)
    return V(p.x, p.y, 0)


def _geo_point(g, pos):
    if isinstance(g, Part.Point):
        return V(g.X, g.Y, 0)
    if pos == MID:
        return V(g.Center.x, g.Center.y, 0)
    p = g.StartPoint if pos == START else g.EndPoint
    return V(p.x, p.y, 0)


def _reflect(p, at, direction):
    u = V(direction.x, direction.y, 0)
    u.normalize()
    d = V(p.x - at.x, p.y - at.y, 0)
    return at + u * (2.0 * d.dot(u)) - d


def _write_geometry(sketch, geos, construction):
    sketch.addGeometry(geos, construction)


def _write_constraints(sketch, constraints):
    sketch.addConstraint(constraints)


class _Plan:
    def __init__(self, sketch, normal_total, follow=()):
        self.sketch = sketch
        self.g0 = sketch.GeometryCount
        self.c0 = sketch.ConstraintCount
        self.normal_total = normal_total
        self.follow = list(follow)

        self.normal, self.construction = [], []
        self.cons, self.exprs, self.names = [], [], []
        self.copies, self.helpers = [], []
        self.planned = {}
        self.offsets = {}
        self.hold = None
        self.hold_moves = False
        self.aims = {}
        self.quiet = set()
        for kind, gp in self.follow:
            if kind in OFFSETS:
                self.offsets.setdefault(gp, set()).add(kind)

    def _put(self, geo, construction):
        if construction:
            index = self.g0 + self.normal_total + len(self.construction)
            self.construction.append(geo)
        else:
            index = self.g0 + len(self.normal)
            self.normal.append(geo)
        self.planned[index] = geo
        return index

    def copy(self, src, placement):
        matrix = placement.toMatrix()
        new = {}
        for g in src:
            c = self.sketch.Geometry[g].copy()
            c.transform(matrix)
            new[g] = self._put(c, self.sketch.getConstruction(g))
        self.copies.append([new[g] for g in src])
        self.cons.extend(_same_sense(g, new[g], self.quiet) if kind == "Parallel" else Sketcher.Constraint(kind, new[g], g)
                         for kind, g in self.follow if kind not in OFFSETS)
        return new

    def hold_turn(self, anchor, b, key, moves=True):
        self.hold = (anchor, b, key if key is not None and anchor[0] == key == b[0] else None)
        self.hold_moves = moves

    def aim(self, inst):
        anchor, b, key = self.hold
        if key is not None:
            return inst[key]
        a, pb = (inst[anchor[0]], anchor[1]), (inst[b[0]], b[1])
        line = self.aims.get((a, pb))
        if line is None:
            line = self.aims[(a, pb)] = self._joining(a, self.point(*a), pb, self.point(*pb))
        return line

    def dot(self, p):
        index = self._put(Part.Point(V(p.x, p.y, 0)), True)
        self.helpers.append(index)
        return index

    def _pairs(self, new, prev, held=False):
        out = [(gp, (prev[gp[0]], gp[1]), (new[gp[0]], gp[1]), kinds) for gp, kinds in self.offsets.items()]
        if held and self.hold_moves:
            b = self.hold[1]
            out.append((b, (prev[b[0]], b[1]), (new[b[0]], b[1]), AIM))
        return out

    def _joining(self, a, pa, b, pb):
        h = self.line(pa, pb)
        self.cons += [Sketcher.Constraint("Coincident", h, START, a[0], a[1]),
                      Sketcher.Constraint("Coincident", h, END, b[0], b[1])]
        return h

    def shift(self, new, prev, seg, delta, anchor=None):
        pairs = self._pairs(new, prev)
        if anchor is not None:
            pairs.insert(0, (anchor, (prev[anchor[0]], anchor[1]), (new[anchor[0]], anchor[1]), BOTH))
        for _gp, here, there, kinds in pairs:
            start = self.point(*here)
            z = self.line(start, start + delta)
            self.cons += [Sketcher.Constraint("Coincident", z, START, here[0], here[1]),
                          self.tie(seg, z), Sketcher.Constraint("Equal", z, seg)]
            if len(kinds) == 2:
                self.cons.append(Sketcher.Constraint("Coincident", z, END, there[0], there[1]))
            else:
                self.cons.append(Sketcher.Constraint("Vertical" if "OffsetX" in kinds else "Horizontal",
                                                     z, END, there[0], there[1]))
        if self.hold_moves:
            self.cons.append(self.tie(self.aim(prev), self.aim(new)))

    def ray(self, centre_gp, centre, anchor, spoke):
        u = self.point(*anchor) - centre
        c, s = math.cos(TILT), math.sin(TILT)
        tip = centre + V(u.x * c - u.y * s, u.x * s + u.y * c, 0)
        ray = self.line(centre, tip)
        angle = Sketcher.Constraint("Angle", spoke, ray, TILT)
        self.quiet.add(id(angle))
        self.cons += [Sketcher.Constraint("Coincident", ray, START, centre_gp[0], centre_gp[1]), angle,
                      Sketcher.Constraint("Equal", ray, spoke)]
        return ray, tip

    def start_rotate(self, centre_gp, centre, anchor, spoke):
        if not self.offsets and not self.hold_moves:
            return None
        return self.ray(centre_gp, centre, anchor, spoke)

    def rotate(self, new, prev, before, centre_gp, centre, anchor_k, spoke_k):
        if before is None:
            return None
        ray_prev, tip_prev = before
        ray_k, tip_k = self.ray(centre_gp, centre, anchor_k, spoke_k)
        e_prev, e_k = tip_prev - centre, tip_k - centre
        if e_prev.dot(e_k) < 0.5 * e_prev.Length * e_k.Length:
            d1, d2 = V(-e_prev.y, e_prev.x, 0), e_k - e_prev
            l1 = self.line(centre, centre + d1)
            v = self.line(tip_k, tip_k - e_prev)
            self.cons += [Sketcher.Constraint("Coincident", l1, START, centre_gp[0], centre_gp[1]),
                          Sketcher.Constraint("Perpendicular", l1, ray_prev), Sketcher.Constraint("Equal", l1, ray_prev),
                          Sketcher.Constraint("Coincident", v, START, ray_k, END)]
        else:
            d1, d2 = e_prev, e_prev + e_k
            l1 = ray_prev
            v = self.line(tip_prev, tip_prev + e_k)
            self.cons.append(Sketcher.Constraint("Coincident", v, START, ray_prev, END))
        l2 = self.line(centre, centre + d2)
        self.cons += [self.tie(ray_prev if l1 is not ray_prev else ray_k, v),
                      Sketcher.Constraint("Equal", v, ray_k),
                      Sketcher.Constraint("Coincident", l2, START, centre_gp[0], centre_gp[1]),
                      Sketcher.Constraint("Coincident", l2, END, v, END)]
        f_k = self.point(*anchor_k) - centre
        for _gp, here, there, kinds in self._pairs(new, prev, True):
            q1p = _reflect(self.point(*here), centre, d1)
            q1 = self.dot(q1p)
            self.cons.append(Sketcher.Constraint("Symmetric", here[0], here[1], q1, START, l1))
            self._land(q1, q1p, there, kinds, l2, centre, d2, spoke_k, f_k, new, anchor_k)
        return ray_k, tip_k

    def _land(self, q1, q1p, there, kinds, l2, at, d2, line_k, f_k, new, anchor_k):
        if kinds is AIM:
            rp = _reflect(q1p, at, d2)
            h = self.line(self.point(*anchor_k), rp)
            self.cons += [Sketcher.Constraint("Coincident", h, START, anchor_k[0], anchor_k[1]),
                          Sketcher.Constraint("Symmetric", q1, START, h, END, l2),
                          self.tie(self.aim(new), h)]
            return
        if len(kinds) == 2:
            self.cons.append(Sketcher.Constraint("Symmetric", q1, START, there[0], there[1], l2))
            return
        rp = _reflect(q1p, at, d2)
        r = self.dot(rp)
        across = "OffsetAcross" in kinds
        m = self.line(rp, rp + (f_k if across else V(-f_k.y, f_k.x, 0)))
        self.cons += [Sketcher.Constraint("Symmetric", q1, START, r, START, l2),
                      Sketcher.Constraint("Coincident", m, START, r, START),
                      self.turned(line_k, m), Sketcher.Constraint("Equal", m, line_k),
                      Sketcher.Constraint("PointOnObject", there[0], there[1], m)]

    def frame(self, anchor, line, far):
        pa, pf = self.point(*anchor), self.point(*far)
        f = pf - pa
        gv = V(-f.y, f.x, 0)
        r2, r3 = math.sqrt(2.0), math.sqrt(3.0)
        g = self.line(pa, pa + gv)
        diag = self.line(pf, pa + gv)
        e1 = pf + gv * r2
        ext = self.line(pf, e1)
        e = self.line(pa, e1)
        a1 = pa + f * r2
        h1 = self.line(pa, a1)
        pivot = a1 + gv * r3
        h2 = self.line(a1, pivot)
        self.cons += [Sketcher.Constraint("Coincident", g, START, anchor[0], anchor[1]),
                      self.tie(line, g), Sketcher.Constraint("Equal", g, line),
                      Sketcher.Constraint("Coincident", diag, START, far[0], far[1]),
                      Sketcher.Constraint("Coincident", diag, END, g, END),
                      Sketcher.Constraint("Coincident", ext, START, far[0], far[1]),
                      self.tie(g, ext), Sketcher.Constraint("Equal", ext, diag),
                      Sketcher.Constraint("Coincident", e, START, anchor[0], anchor[1]),
                      Sketcher.Constraint("Coincident", e, END, ext, END),
                      Sketcher.Constraint("Coincident", h1, START, anchor[0], anchor[1]),
                      self.tie(line, h1), Sketcher.Constraint("Equal", h1, diag),
                      Sketcher.Constraint("Coincident", h2, START, h1, END),
                      self.tie(g, h2), Sketcher.Constraint("Equal", h2, e)]
        return (h2, END), pivot

    def start_turn(self, anchor, line, far):
        if not self.offsets and not self.hold_moves:
            return None
        return line, self.point(*far) - self.point(*anchor), self.frame(anchor, line, far)

    def turn(self, new, prev, before, anchor_k, line_k, far_k):
        if before is None:
            return None
        line_prev, f_prev, (pivot_prev, xp) = before
        pk, fk = self.point(*anchor_k), self.point(*far_k)
        f_k = fk - pk
        pivot_k, xk = self.frame(anchor_k, line_k, far_k)
        disp = self._joining(pivot_prev, xp, pivot_k, xk)
        wide = f_prev.dot(f_k) < 0.5 * f_prev.Length * f_k.Length
        if wide:
            d1, d2 = V(-f_prev.y, f_prev.x, 0), f_k - f_prev
            l1 = self.line(xk, xk + d1)
            w = self.line(xk, xk - f_prev)
            v = self.line(xk - f_prev, xk + d2)
            self.cons += [Sketcher.Constraint("Coincident", l1, START, pivot_k[0], pivot_k[1]),
                          Sketcher.Constraint("Perpendicular", l1, line_prev), Sketcher.Constraint("Equal", l1, line_prev),
                          Sketcher.Constraint("Coincident", w, START, pivot_k[0], pivot_k[1]),
                          self.tie(line_prev, w), Sketcher.Constraint("Equal", w, line_prev)]
            start_v = (w, END)
        else:
            d1, d2 = f_prev, f_prev + f_k
            l1 = self.line(xk, xk + d1)
            v = self.line(xk + f_prev, xk + d2)
            self.cons += [Sketcher.Constraint("Coincident", l1, START, pivot_k[0], pivot_k[1]),
                          self.tie(line_prev, l1), Sketcher.Constraint("Equal", l1, line_prev)]
            start_v = (l1, END)
        l2 = self.line(xk, xk + d2)
        self.cons += [Sketcher.Constraint("Coincident", v, START, start_v[0], start_v[1]),
                      self.tie(line_k, v), Sketcher.Constraint("Equal", v, line_k),
                      Sketcher.Constraint("Coincident", l2, START, pivot_k[0], pivot_k[1]),
                      Sketcher.Constraint("Coincident", l2, END, v, END)]
        for _gp, here, there, kinds in self._pairs(new, prev, True):
            h = self.point(*here)
            qp = h + (xk - xp)
            q = self.line(h, qp)
            q1p = _reflect(qp, xk, d1)
            q1 = self.dot(q1p)
            self.cons += [Sketcher.Constraint("Coincident", q, START, here[0], here[1]),
                          self.tie(disp, q), Sketcher.Constraint("Equal", q, disp),
                          Sketcher.Constraint("Symmetric", q, END, q1, START, l1)]
            self._land(q1, q1p, there, kinds, l2, xk, d2, line_k, f_k, new, anchor_k)
        return line_k, f_k, (pivot_k, xk)

    def tie(self, a, b):
        da, db = self._direction(a), self._direction(b)
        turn = math.atan2(da.x * db.y - da.y * db.x, da.x * db.x + da.y * db.y)
        c = Sketcher.Constraint("Angle", a, b, round(turn / QUARTER) * QUARTER)
        self.quiet.add(id(c))
        return c

    def turned(self, a, b):
        da, db = self._direction(a), self._direction(b)
        c = Sketcher.Constraint("Angle", a, b, math.atan2(da.x * db.y - da.y * db.x, da.x * db.x + da.y * db.y))
        self.quiet.add(id(c))
        return c

    def _direction(self, geo):
        return self.point(geo, END) - self.point(geo, START)

    def on_path(self, g, p, direction):
        line = self.line(p, p + direction)
        tc = _param_tangent(st.geometry(self.sketch, g), p)
        value = math.atan2(tc.x * direction.y - tc.y * direction.x, tc.x * direction.x + tc.y * direction.y)
        angle = Sketcher.Constraint("AngleViaPoint", g, line, line, START, value)
        self.quiet.add(id(angle))
        if not _tangent_holds_point(self.sketch, g):
            self.cons.append(Sketcher.Constraint("PointOnObject", line, START, g))
        self.cons.append(angle)
        return line

    def foot_ray(self, g, p, t, side, length):
        a = side * TILT
        d = V(t.x * math.cos(a) - t.y * math.sin(a), t.x * math.sin(a) + t.y * math.cos(a), 0) * length
        return self.on_path(g, p, d), p + d

    def glide(self, new, prev, before, anchor, ray_k, tip_k, chord, t):
        ray_prev, tip_prev = before
        fp, fk = self.point(ray_prev, START), self.point(ray_k, START)
        span = tip_k - tip_prev
        if span.Length < 1e-7:
            raise HDError("A copy's reference point falls on its neighbour's: the copies would lie on each other",
                          "Make the distance or the angle larger")
        size = self._direction(ray_k).Length
        n1 = V(-span.y, span.x, 0)
        n1.normalize()
        mid = (tip_prev + tip_k) * 0.5
        c = fk - fp
        c.normalize()
        cross = n1.x * c.y - n1.y * c.x
        if abs(cross) < 0.05:
            carrier, x = self._joining((ray_prev, END), tip_prev, (ray_k, END), tip_k), mid
        else:
            w = fk - mid
            carrier, x = chord, mid + n1 * ((w.x * c.y - w.y * c.x) / cross)
        m1 = self.line(x, x + n1 * size)
        f2p = _reflect(fp, mid, n1)
        f2 = self.dot(f2p)
        across = fk - f2p
        n2 = V(-across.y, across.x, 0)
        n2.normalize()
        l2 = self.line(tip_k, tip_k + n2 * size)
        self.cons += [Sketcher.Constraint("Symmetric", ray_prev, END, ray_k, END, m1),
                      Sketcher.Constraint("PointOnObject", m1, START, carrier),
                      Sketcher.Constraint("Equal", m1, ray_k),
                      Sketcher.Constraint("Symmetric", ray_prev, START, f2, START, m1),
                      Sketcher.Constraint("Symmetric", f2, START, ray_k, START, l2),
                      Sketcher.Constraint("PointOnObject", l2, START, ray_k),
                      Sketcher.Constraint("Equal", l2, ray_k)]
        anchor_k = (new[anchor[0]], anchor[1])
        pairs = [(anchor, (prev[anchor[0]], anchor[1]), anchor_k, BOTH)] + self._pairs(new, prev, True)
        for _gp, here, there, kinds in pairs:
            q1p = _reflect(self.point(*here), mid, n1)
            q1 = self.dot(q1p)
            self.cons.append(Sketcher.Constraint("Symmetric", here[0], here[1], q1, START, m1))
            self._land(q1, q1p, there, kinds, l2, tip_k, n2, ray_k, t, new, anchor_k)
        return ray_k, tip_k

    def line(self, a, b):
        if (b - a).Length < 1e-7:
            raise HDError("A copy's reference point falls on its neighbour's: the copies would lie on each other",
                          "Make the distance or the angle larger")
        index = self._put(Part.LineSegment(V(a.x, a.y, 0), V(b.x, b.y, 0)), True)
        self.helpers.append(index)
        return index

    def point(self, geo, pos):
        g = self.planned.get(geo)
        return _point(self.sketch, geo, pos) if g is None else _geo_point(g, pos)

    def add(self, constraints, exprs=()):
        first = self.c0 + len(self.cons)
        self.cons.extend(constraints)
        self.exprs.extend((first + position, expression) for position, expression in exprs)
        return first

    def rename(self, index, name):
        self.names.append((index, name))

    def flush(self):
        sk = self.sketch
        if len(self.normal) != self.normal_total:
            raise HDError("Sketch pattern: %d copies of curves planned, %d made"
                          % (self.normal_total, len(self.normal)))
        if self.normal:
            _write_geometry(sk, self.normal, False)
        if self.construction:
            _write_geometry(sk, self.construction, True)
        if sk.GeometryCount != self.g0 + len(self.normal) + len(self.construction):
            raise HDError("Sketch pattern: the Sketcher added another number of curves than asked")
        if self.cons:
            _write_constraints(sk, self.cons)
            quiet = [self.c0 + i for i, c in enumerate(self.cons) if id(c) in self.quiet]
            if quiet:
                sk.setVirtualSpace(quiet, True)
        for index, name in self.names:
            sk.renameConstraint(index, name)
        for index, expression in self.exprs:
            sk.setExpression("Constraints[%d]" % index, expression)


def _pitch_direction(plan, seg, ref_geo):
    if ref_geo not in (H_AXIS, V_AXIS):
        return plan.tie(ref_geo, seg)
    d = plan._direction(seg)
    c = Sketcher.Constraint("Angle", seg, round(math.atan2(d.y, d.x) / QUARTER) * QUARTER)
    plan.quiet.add(id(c))
    return c


def _grid_order(o1, o2):
    i0 = min(range(len(o1)), key=lambda i: abs(o1[i]))
    j0 = min(range(len(o2)), key=lambda j: abs(o2[j]))
    out = [(i, j0, ((i - 1) if i > i0 else (i + 1), j0))
           for i in sorted(range(len(o1)), key=lambda i: abs(i - i0)) if i != i0]
    for i in range(len(o1)):
        out += [(i, j, (i, (j - 1) if j > j0 else (j + 1)))
                for j in sorted(range(len(o2)), key=lambda j: abs(j - j0)) if j != j0]
    return out


def _build_rectangular(sketch, spec, src, originals, rec, plan):
    mine = _of_source(originals, src)
    u1, u2 = _rect_directions(sketch, spec)
    o1, o2 = _rect_offsets(spec)
    d1 = resolve_ref(sketch, spec["direction"])[0]
    d2 = resolve_ref(sketch, spec["direction2"])[0] if spec.get("direction2") else None
    step = {1: abs(o1[1] - o1[0]) if len(o1) > 1 else 0.0, 2: abs(o2[1] - o2[0]) if len(o2) > 1 else 0.0}
    key = _key_line(sketch, src, originals)
    anchor = _anchor(sketch, src, key)
    i0 = min(range(len(o1)), key=lambda i: abs(o1[i]))
    j0 = min(range(len(o2)), key=lambda j: abs(o2[j]))
    anchors = {(i0, j0): anchor}
    instances = {(i0, j0): {g: g for g in src}}
    first = {}
    for i, j, (pi, pj) in _grid_order(o1, o2):
        new = plan.copy(src, App.Placement(u1 * o1[i] + u2 * o2[j], App.Rotation()))
        instances[(i, j)] = new
        cons, exprs, unmapped = _mapped(sketch, mine, new, False, None)
        rec["unmapped"] += unmapped
        frm, to = anchors[(pi, pj)], (new[anchor[0]], anchor[1])
        seg = plan.line(plan.point(*frm), plan.point(*to))
        plan.shift(new, instances[(pi, pj)], seg, plan.point(*to) - plan.point(*frm))
        direction = 2 if pj != j else 1
        cons += [Sketcher.Constraint("Coincident", seg, START, frm[0], frm[1]),
                 Sketcher.Constraint("Coincident", seg, END, to[0], to[1])]
        cons.append(_pitch_direction(plan, seg, d1 if direction == 1 or d2 is None else d2))
        pitch = None
        if direction in first:
            cons.append(Sketcher.Constraint("Equal", seg, first[direction]))
        else:
            first[direction] = seg
            pitch = len(cons)
            cons.append(Sketcher.Constraint("Distance", seg, step[direction]))
        base = plan.add(cons, exprs)
        if pitch is not None:
            name = "HD_%s_pitch%d" % (rec["id"], direction)
            plan.rename(base + pitch, name)
            rec["names"].append(name)
        anchors[(i, j)] = to
    rec["names"].sort()


def _center_point(sketch, ref):
    r = resolve_ref(sketch, ref)
    if r is None:
        raise HDError("The centre was deleted from the sketch", "Pick the centre again")
    geo, pos = r
    if ref.get("root"):
        return H_AXIS, START
    g = st.geometry(sketch, geo)
    if pos == EDGE and isinstance(g, (Part.Circle, Part.ArcOfCircle)):
        return geo, MID
    if pos == EDGE and isinstance(g, Part.Point):
        return geo, START
    if pos == EDGE:
        raise HDError("A centre is a point, a circle or an arc", "Pick a point, a circle, an arc or the origin")
    return geo, pos


def _points_of(sketch, src):
    out = []
    for g in src:
        geo = sketch.Geometry[g]
        if isinstance(geo, Part.LineSegment):
            out += [(g, START), (g, END)]
        elif isinstance(geo, Part.ArcOfCircle):
            out += [(g, START), (g, END), (g, MID)]
        elif isinstance(geo, Part.Circle):
            out += [(g, MID)]
        elif isinstance(geo, Part.Point):
            out += [(g, START)]
    return out


def _off_centre(sketch, gp, centre):
    return (_point(sketch, *gp) - centre).Length >= 1e-6


def _circular_anchor(sketch, spec, src, key):
    centre = center_of(sketch, spec["center"])
    first = _anchor(sketch, src, key)
    if _off_centre(sketch, first, centre):
        return first
    if key is not None and _off_centre(sketch, (key[0], END), centre):
        return key[0], END
    return next((gp for gp in _points_of(sketch, src) if _off_centre(sketch, gp, centre)), first)


def _turn_point(sketch, src, key, anchor, avoid=None):
    a0 = _point(sketch, *anchor)
    tol = 1e-6 * max(1.0, a0.Length)
    at_avoid = lambda p: avoid is not None and (p - avoid).Length < 1e-6 * max(1.0, avoid.Length)
    if key is not None and anchor[0] == key[0]:
        b = key[0], (START if anchor[1] == END else END)
        if not at_avoid(_point(sketch, *b)):
            return b
    best, rank = None, None
    for gp in _points_of(sketch, src):
        p = _point(sketch, *gp)
        d = (p - a0).Length
        if gp == anchor or d <= tol:
            continue
        r = (not at_avoid(p), d)
        if rank is None or r > rank:
            best, rank = gp, r
    return best


def _circular_turn(sketch, spec, src, key, anchor):
    return _turn_point(sketch, src, key, anchor, center_of(sketch, spec["center"]))


def _build_circular(sketch, spec, src, originals, rec, plan):
    mine = _of_source(originals, src)
    centre_gp = _center_point(sketch, spec["center"])
    centre = center_of(sketch, spec["center"])
    key = _key_line(sketch, src, originals)
    anchor = _circular_anchor(sketch, spec, src, key)
    a0 = _point(sketch, *anchor)
    if (a0 - centre).Length < 1e-6:
        raise HDError("The source's reference point is at the pattern's centre: the copies would lie on the source",
                      "Pick another centre")
    b = _circular_turn(sketch, spec, _anchor_group(sketch, src, originals, True, key, anchor), key, anchor)
    if b is not None:
        plan.hold_turn(anchor, b, key[0] if key is not None else None, moves=bool(plan.offsets))
    spoke0 = plan.line(centre, a0)
    plan.add([Sketcher.Constraint("Coincident", spoke0, START, *centre_gp),
              Sketcher.Constraint("Coincident", spoke0, END, *anchor)])
    angles = patterns.circular_angles(spec["count"], spec["angle"], spec["symmetric"])
    step = min(abs(x) for x in angles if abs(x) > TOL)
    prev = {1: spoke0, -1: spoke0}

    rays = not any((plan.point(*gp) - centre).Length < 1e-6 * max(1.0, centre.Length)
                   for gp in list(plan.offsets) + ([b] if b is not None else []))
    motion0 = (plan.start_rotate(centre_gp, centre, anchor, spoke0) if rays
               else plan.start_turn(anchor, spoke0, (spoke0, START)))
    before = {1: ({g: g for g in src}, motion0), -1: ({g: g for g in src}, motion0)}
    step_index = None
    for a in sorted((x for x in angles if abs(x) > TOL), key=abs):
        plc = App.Placement(V(0, 0, 0), App.Rotation(V(0, 0, 1), a), centre)
        new = plan.copy(src, plc)
        cons, exprs, unmapped = _mapped(sketch, mine, new, True, key)
        rec["unmapped"] += unmapped
        sp_ = plan.line(centre, plc.multVec(a0))
        cons += [Sketcher.Constraint("Coincident", sp_, START, *centre_gp),
                 Sketcher.Constraint("Coincident", sp_, END, new[anchor[0]], anchor[1]),
                 Sketcher.Constraint("Equal", sp_, spoke0)]
        side = 1 if a > 0 else -1
        angle_pos = len(cons)
        if side > 0:
            cons.append(Sketcher.Constraint("Angle", prev[side], START, sp_, START, math.radians(step)))
        else:
            cons.append(Sketcher.Constraint("Angle", sp_, START, prev[side], START, math.radians(step)))
        if step_index is not None:
            exprs.append((angle_pos, "Constraints[%d]" % step_index))
        inst, motion = before[side]
        aim_pos = None
        if b is not None and not plan.hold_moves:
            aim_pos = len(cons)
            aims = (plan.aim(inst), plan.aim(new)) if side > 0 else (plan.aim(new), plan.aim(inst))
            cons.append(Sketcher.Constraint("Angle", aims[0], aims[1], math.radians(step)))
        base = plan.add(cons, exprs)
        if step_index is None:
            step_index = base + angle_pos
            name = "HD_%s_step" % rec["id"]
            plan.rename(step_index, name)
            rec["names"].append(name)
        if aim_pos is not None:
            plan.exprs.append((base + aim_pos, "Constraints[%d]" % step_index))
        prev[side] = sp_
        anchor_k = (new[anchor[0]], anchor[1])
        before[side] = (new, plan.rotate(new, inst, motion, centre_gp, centre, anchor_k, sp_) if rays
                        else plan.turn(new, inst, motion, anchor_k, sp_, (sp_, START)))


def _chain(pieces):
    ends = lambda e: (V(e.Vertexes[0].Point), V(e.Vertexes[-1].Point))
    touches = lambda p, q: (p - q).Length < 1e-6
    if len(pieces) == 1:
        return [(pieces[0][0], pieces[0][1], False)]
    start = None
    for geo, e in pieces:
        a, b = ends(e)
        others = [ends(x) for g, x in pieces if g != geo]
        free_a = not any(touches(a, o[0]) or touches(a, o[1]) for o in others)
        free_b = not any(touches(b, o[0]) or touches(b, o[1]) for o in others)
        if free_a or free_b:
            start = (geo, e, free_b and not free_a)
            break
    if start is None:
        start = (pieces[0][0], pieces[0][1], False)
    out = [start]
    left = [p for p in pieces if p[0] != start[0]]
    tip = ends(start[1])[0 if start[2] else 1]
    while left:
        for k, (geo, e) in enumerate(left):
            a, b = ends(e)
            if touches(tip, a):
                out.append((geo, e, False))
                tip = b
                break
            if touches(tip, b):
                out.append((geo, e, True))
                tip = a
                break
        else:
            raise HDError("The path's curves do not form a chain", "Pick curves that follow one another")
        del left[k]
    return out


def _path_samples(sketch, spec):
    pieces = []
    for ref in spec["path"]:
        r = resolve_ref(sketch, ref)
        if r is None:
            raise HDError("The path was deleted from the sketch", "Pick the path again")
        pieces.append((r[0], st.geometry(sketch, r[0]).toShape()))
    chain = _chain(pieces)
    total = sum(e.Length for _g, e, _r in chain)
    pts, geos = [], []
    for geo, edge, rev in chain:
        sample = [V(p.x, p.y, 0) for p in edge.discretize(Number=max(9, int(round(4000 * edge.Length / total))) + 1)]
        if rev:
            sample.reverse()
        if pts:
            sample = sample[1:]
        pts.extend(sample)
        geos.extend([geo] * len(sample))
    lengths = [0.0]
    for k in range(1, len(pts)):
        lengths.append(lengths[-1] + (pts[k] - pts[k - 1]).Length)
    closed = (pts[0] - pts[-1]).Length < 1e-6
    return pts, lengths, geos, lengths[-1], closed, {geo: edge for geo, edge, _r in chain}


def _project(pts, lengths, point):
    px, py = point.x, point.y
    best_s, best_d2 = 0.0, float("inf")
    ax, ay = pts[0].x, pts[0].y
    for k in range(1, len(pts)):
        bx, by = pts[k].x, pts[k].y
        dx, dy = bx - ax, by - ay
        span2 = dx * dx + dy * dy
        t = 0.0 if span2 < TOL * TOL else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / span2))
        qx, qy = ax + dx * t - px, ay + dy * t - py
        d2 = qx * qx + qy * qy
        if d2 < best_d2:
            best_s, best_d2 = lengths[k - 1] + t * math.sqrt(span2), d2
        ax, ay = bx, by
    return best_s, math.sqrt(best_d2)


def _projector(edge):
    curve = edge.Curve
    if isinstance(curve, Part.Line):
        return lambda p: p
    if isinstance(curve, Part.Circle):
        cx, cy, r = curve.Center.x, curve.Center.y, curve.Radius

        def on_circle(p):
            dx, dy = p.x - cx, p.y - cy
            d = math.hypot(dx, dy)
            return p if d < TOL else V(cx + dx * r / d, cy + dy * r / d, 0)
        return on_circle

    def on_curve(p):
        try:
            q = curve.value(curve.parameter(p))
        except Exception:
            return p
        return V(q.x, q.y, 0)
    return on_curve


def _foot(edge, point):
    curve = edge.Curve
    if isinstance(curve, Part.Line):
        b, d = V(curve.Location.x, curve.Location.y, 0), V(curve.Direction.x, curve.Direction.y, 0)
        d.normalize()
        return b + d * (point - b).dot(d)
    return _projector(edge)(point)


def _curve_tangent(edge, point, approx):
    try:
        t = edge.tangentAt(edge.Curve.parameter(point))
    except Exception:
        return approx
    t = V(t.x, t.y, 0)
    if t.Length < TOL:
        return approx
    t.normalize()
    return t * -1.0 if t.dot(approx) < 0 else t


def _param_tangent(curve, p):
    if isinstance(curve, Part.LineSegment):
        d = curve.EndPoint - curve.StartPoint
    elif isinstance(curve, (Part.Circle, Part.ArcOfCircle)):
        c = curve.Center
        d = V(c.y - p.y, p.x - c.x, 0) * (1.0 if curve.Axis.z >= 0 else -1.0)
    else:
        d = curve.tangent(curve.parameter(V(p.x, p.y, 0)))[0]
    d = V(d.x, d.y, 0)
    d.normalize()
    return d


def _exit_t(dx, dy, ex, ey, cc):
    a = ex * ex + ey * ey
    if a < TOL * TOL:
        return 1.0
    b = dx * ex + dy * ey
    c = dx * dx + dy * dy - cc
    return max(0.0, min(1.0, (-b + math.sqrt(max(0.0, b * b - a * c))) / a))


def _root(f, lo, flo, hi, fhi, xtol, ftol=1e-12, limit=200):
    side = 0
    for _ in range(limit):
        if hi - lo <= xtol:
            break
        if math.isinf(fhi) or math.isinf(flo) or fhi == flo:
            x = 0.5 * (lo + hi)
        else:
            x = hi - fhi * (hi - lo) / (fhi - flo)
            if not lo < x < hi:
                x = 0.5 * (lo + hi)
        fx = f(x)
        if abs(fx) <= ftol:
            return x
        if fx < 0:
            lo, flo = x, fx
            if side == -1 and not math.isinf(fhi):
                fhi *= 0.5
            side = -1
        else:
            hi, fhi = x, fx
            if side == 1 and not math.isinf(flo):
                flo *= 0.5
            side = 1
    return lo if math.isinf(fhi) or abs(flo) <= abs(fhi) else hi


def _lead(pts, geos, edges, a0, s0, total, back):
    tiny = 1e-9 * max(1.0, total)
    if (s0 > tiny) if not back else (s0 < total - tiny):
        return None
    k0, k1 = (len(pts) - 1, len(pts) - 2) if back else (0, 1)
    edge = edges.get(geos[k0] if back else geos[1])
    if edge is None:
        return None
    end, inward = pts[k0], pts[k1] - pts[k0]
    curve = edge.Curve
    if isinstance(curve, Part.Line):
        u = V(curve.Direction.x, curve.Direction.y, 0)
        u.normalize()
        if u.dot(inward) < 0:
            u = u * -1.0
        run = (end - a0).dot(u)
        if run <= 1e-7:
            return None
        foot = end - u * run
        ext = [foot, end]
    elif isinstance(curve, Part.Circle):
        c, r = V(curve.Center.x, curve.Center.y, 0), curve.Radius
        d = V(a0.x - c.x, a0.y - c.y, 0)
        if d.Length < 1e-6 or r < TOL:
            return None
        foot = c + d * (r / d.Length)
        e = end - c
        sense = 1.0 if _cross(e, inward) > 0 else -1.0
        f = foot - c
        phi = sense * math.atan2(_cross(f, e), f.dot(e))
        span = edge.Length / r
        if phi * r <= 1e-7 or phi >= 0.5 * (2.0 * math.pi - span):
            return None
        own = max(9, int(round(4000.0 * edge.Length / total)))
        m = max(9, min(4000, int(math.ceil(own * phi / span))))
        a = math.atan2(f.y, f.x)
        ext = [c + V(math.cos(a + sense * phi * j / m), math.sin(a + sense * phi * j / m), 0) * r
               for j in range(m + 1)]
    else:
        return None
    ext[0], ext[-1] = foot, end
    if back:
        ext.reverse()
    return ext, foot


class _PathFrame:
    def __init__(self, sketch, spec):
        pts, lengths, geos, total, closed, self.edges = _path_samples(sketch, spec)
        self.onto = {geo: _projector(edge) for geo, edge in self.edges.items()}
        ids = gid_map(sketch)
        src = [ids[g] for g in spec["source"]]
        anchor = _anchor(sketch, src, _key_line(sketch, src, list(enumerate(sketch.Constraints))))
        a0 = _point(sketch, *anchor)
        s0, _dist = _project(pts, lengths, a0)

        back = not closed and s0 > 0.5 * total + 1e-9
        if spec.get("flip"):
            back = not back
        lead = None if closed else _lead(pts, geos, self.edges, a0, s0, total, back)
        self.start = 0.0
        if lead is not None:
            ext, foot = lead
            self.start = sum((ext[j + 1] - ext[j]).Length for j in range(len(ext) - 1))
            if back:
                pts, geos = pts + ext[1:], geos + [geos[-1]] * (len(ext) - 1)
            else:
                pts, geos = ext[:-1] + pts, [geos[0]] * (len(ext) - 1) + geos
            lengths = [0.0]
            for k in range(1, len(pts)):
                lengths.append(lengths[-1] + (pts[k] - pts[k - 1]).Length)
            total = lengths[-1]
            s0 = total if back else 0.0
        if back:
            pts = pts[::-1]
            lengths = [total - x for x in reversed(lengths)]
            geos = [geos[-1]] + [geos[len(geos) - j] for j in range(1, len(geos))]
            s0 = total - s0
        self.X, self.Y, self.S, self.G = [p.x for p in pts], [p.y for p in pts], lengths, geos
        self.total, self.closed, self.s0 = total, closed, s0
        self.back = back
        self.g0 = self.geo(s0)
        near = self.exact(s0)

        edge = self.edges[self.g0]
        foot = _foot(edge, a0)
        self.p0, self.square = near, False
        if lead is not None:
            self.p0 = lead[1]
        elif (foot - near).Length < 16.0 * total / len(lengths) + 1e-6 and edge.distToShape(Part.Vertex(foot))[0] < 1e-7:
            self.p0 = foot
        self.t0 = self.tangent(s0, self.p0)
        self.offset = (a0 - self.p0).Length
        if self.offset >= 1e-6:
            off = (a0 - self.p0) * (1.0 / self.offset)
            self.square = abs(off.dot(self.t0)) < 1e-7
        self.room = total if closed else total - s0

    def _segment(self, s):
        S = self.S
        s = s % self.total if self.closed else min(max(s, 0.0), self.total)
        k = max(0, min(len(S) - 2, bisect.bisect_right(S, s) - 1))
        span = S[k + 1] - S[k]
        return k, ((s - S[k]) / span if span > TOL else 0.0)

    def poly(self, s):
        k, t = self._segment(s)
        X, Y = self.X, self.Y
        return X[k] + (X[k + 1] - X[k]) * t, Y[k] + (Y[k + 1] - Y[k]) * t, k

    def geo(self, s):
        return self.G[self._segment(s)[0] + 1]

    def exact(self, s):
        x, y, k = self.poly(s)
        return self.onto[self.G[k + 1]](V(x, y, 0))

    def tangent(self, s, point):
        k, _t = self._segment(s)
        approx = V(self.X[k + 1] - self.X[k], self.Y[k + 1] - self.Y[k], 0)
        if approx.Length > TOL:
            approx.normalize()
        return _curve_tangent(self.edges[self.G[k + 1]], point, approx)

    def end(self, s_prev):
        return s_prev + self.total if self.closed else self.total

    def _vertices(self, s, s_max):
        S, N, total = self.S, len(self.S), self.total
        lap = math.floor(s / total) if self.closed else 0
        k = bisect.bisect_right(S, s - lap * total)
        while True:
            if k >= N:
                if not self.closed:
                    return
                lap, k = lap + 1, 1
            sv = S[k] + lap * total
            if sv > s_max:
                return
            yield sv, self.X[k], self.Y[k]
            k += 1

    def _next_on_samples(self, s_prev, px, py, c, s_max):
        s = s_prev + c
        if s > s_max + 1e-7:
            return None
        s = min(s, s_max)
        ax, ay, _k = self.poly(s)
        cc = c * c
        reach = (c - 1e-7) ** 2 if c > 1e-7 else 0.0
        if (ax - px) ** 2 + (ay - py) ** 2 >= cc:
            return s
        sa = s
        for sv, bx, by in self._vertices(s, s_max):
            if (bx - px) ** 2 + (by - py) ** 2 >= reach:
                return sa + (sv - sa) * _exit_t(ax - px, ay - py, bx - ax, by - ay, cc)
            sa, ax, ay = sv, bx, by
        if s_max > sa:
            bx, by, _k = self.poly(s_max)
            if (bx - px) ** 2 + (by - py) ** 2 >= reach:
                return sa + (s_max - sa) * _exit_t(ax - px, ay - py, bx - ax, by - ay, cc)
        return None

    def next_station(self, s_prev, p_prev, c, exact=True):
        s_max = self.end(s_prev)
        s = self._next_on_samples(s_prev, p_prev.x, p_prev.y, c, s_max)
        if s is None:
            return None
        if not exact:
            x, y, _k = self.poly(s)
            return s, V(x, y, 0)
        f = lambda x: (self.exact(x) - p_prev).Length - c
        h = 4.0 * self.total / len(self.S)
        lo, hi = max(s - h, s_prev + 0.5 * c), min(s + h, s_max)
        if lo < hi:
            flo, fhi = f(lo), f(hi)
            if flo < 0 <= fhi:
                s = _root(f, lo, flo, hi, fhi, 1e-13 * max(1.0, self.total))
        return s, self.exact(s)

    def walk(self, c, count, first=None, exact=True):
        out = [(self.s0, self.p0)]
        if first is not None:
            out.append(first)
        while len(out) < count:
            s_prev, p_prev = out[-1]
            nxt = self.next_station(s_prev, p_prev, c, exact)
            if nxt is None:
                return out, len(out)
            out.append(nxt)
        return out, None


def _no_room(k, frame):
    return HDError("Copy %d does not fit on the path: make the distance or the quantity smaller" % (k + 1),
                   ("The closed path is %.3f mm long" % frame.total) if frame.closed
                   else "From the source to the end of the path: %.3f mm" % frame.room)


def _before_start(k, frame):
    return HDError("Copy %d does not fit on the path: it would lie before its start - make the distance larger" % (k + 1),
                   "From the source to the start of the path: %.3f mm" % frame.start)


def _overshoot(frame, c, count, target, exact):
    out, stop = frame.walk(c, count, exact=exact)
    return float("inf") if stop is not None else out[-1][0] - target


def _extent_chord(frame, count, target):
    s0 = frame.s0
    hi = (target - s0) / (count - 1)
    f = lambda c: _overshoot(frame, c, count, target, False)
    f_hi = f(hi)
    c = hi if abs(f_hi) <= 1e-12 else _root(f, 0.0, s0 - target, hi, f_hi, 1e-13 * max(1.0, hi))
    g = lambda x: _overshoot(frame, x, count, target, True)
    lo, hi = c * (1 - 1e-4), c * (1 + 1e-4)
    g_lo, g_hi = g(lo), g(hi)
    if g_lo < 0 <= g_hi:
        c = _root(g, lo, g_lo, hi, g_hi, 1e-15 * max(1.0, c))
    return c


def _station_points(frame, spec):
    n, d, total, s0 = spec["count"], spec["distance"], frame.total, frame.s0
    if spec["mode"] == "spacing":
        if not frame.closed and s0 + d > total + 1e-7:
            raise _no_room(1, frame)
        s1 = min(s0 + d, total) if not frame.closed else s0 + d
        p1 = frame.exact(s1)
        c = (p1 - frame.p0).Length
        if c < 1e-7:
            return [(s0, frame.p0)] + [(s1, p1)] * (n - 1)
        out, stop = frame.walk(c, n, first=(s1, p1))
    else:
        whole = frame.closed and d >= total - max(1e-6, 1e-9 * total)
        count, target = (n + 1, s0 + total) if whole else (n, s0 + d)
        if not frame.closed and target > total + 1e-7:
            raise _no_room(n - 1, frame)
        out, stop = frame.walk(_extent_chord(frame, count, min(target, total) if not frame.closed else target), count)
    for k in range(1, min(n, len(out))):
        if out[k][0] < frame.start - 1e-7:
            raise _before_start(k, frame)
    if stop is not None:
        raise _no_room(stop, frame)
    return out[:n]


def _check_apart(points):
    tol = max(1e-6, 1e-4 * (points[1] - points[0]).Length) if len(points) > 1 else 1e-6
    order = sorted(range(len(points)), key=lambda k: points[k].x)
    for i, a in enumerate(order):
        for b in order[i + 1:]:
            if points[b].x - points[a].x > tol:
                break
            if (points[b] - points[a]).Length < tol:
                k, j = max(a, b), min(a, b)
                raise HDError(("Copy %d falls on the source" % (k + 1) if j == 0 else
                               "Copy %d falls on copy %d" % (k + 1, j + 1)) + ": the copies would lie on each other",
                              "Change the quantity or the distance")


def _frame(sketch, spec):
    return _PathFrame(sketch, normalize(sketch, spec, exclude=spec.get("id")))


def path_stations(sketch, spec, frame=None):
    spec = normalize(sketch, spec, exclude=spec.get("id"))
    frame = _PathFrame(sketch, spec) if frame is None else frame
    if frame.offset >= 1e-6 and not frame.square:
        raise HDError("The source does not stand across from the path: no perpendicular from it meets the path",
                      "Put the source on the path or across from it - not past the path's end and not at an inner corner")
    points = _station_points(frame, spec)
    _check_apart([p for _s, p in points])
    p0, t0 = frame.p0, frame.t0
    out = []
    for k, (s, p) in enumerate(points):
        t = t0 if k == 0 else frame.tangent(s, p)
        rot = App.Rotation()
        if spec["orientation"] == "path":
            rot = App.Rotation(V(0, 0, 1), math.degrees(math.atan2(t.y, t.x) - math.atan2(t0.y, t0.x)))
        out.append((k, App.Placement(p - p0, rot, p0), (p, t, frame.g0 if k == 0 else frame.geo(s))))
    return out, (p0, t0, frame.g0, frame.offset, frame.back)


def path_room(sketch, spec):
    spec = dict(spec, count=max(2, int(spec.get("count", 2))), distance=spec.get("distance") or 1.0)
    return _frame(sketch, spec).room


def _distance_for_chord(sketch, spec, chord, frame=None):
    frame = _frame(sketch, spec) if frame is None else frame
    n, s0 = int(spec["count"]), frame.s0
    if spec.get("mode", "spacing") == "spacing":
        first = frame.next_station(s0, frame.p0, chord)
        return None if first is None else first[0] - s0
    out, stop = frame.walk(chord, n + 1 if frame.closed else n)
    if frame.closed and stop is None and (out[-1][1] - frame.p0).Length < 1e-6:
        return frame.total
    return None if stop is not None and stop < n else out[n - 1][0] - s0


def _is_line(sketch, geo):
    return isinstance(st.geometry(sketch, geo), Part.LineSegment)


def _tangent_holds_point(sketch, geo):
    return isinstance(st.geometry(sketch, geo), Part.BSplineCurve)


def _path_turn(sketch, spec, src, key, anchor):
    if spec.get("orientation") != "path":
        return None
    return _turn_point(sketch, src, key, anchor)


def _straight_path(sketch, spec):
    return len(spec["path"]) == 1 and _is_line(sketch, resolve_ref(sketch, spec["path"][0])[0])


def _convex_side(stations):
    for (_k, _plc, (_p, ta, _g)), (_k1, _plc1, (_p1, tb, _g1)) in zip(stations, stations[1:]):
        turn = ta.x * tb.y - ta.y * tb.x
        if abs(turn) > 1e-9:
            return -1 if turn > 0 else 1
    return 1


def _build_path(sketch, spec, src, originals, rec, plan):
    mine = _of_source(originals, src)
    stations, (p0, t0, g0, _offset, rec["back"]) = path_stations(sketch, spec)
    key = _key_line(sketch, src, originals)
    anchor = _anchor(sketch, src, key)
    along = spec["orientation"] == "path"
    b = _path_turn(sketch, spec, _anchor_group(sketch, src, originals, along, key, anchor), key, anchor)
    if b is not None:
        plan.hold_turn(anchor, b, key[0] if key is not None else None)
    before = {g: g for g in src}
    first = {}

    def chord_length(chord, cons, value):
        if "chord" in first:
            cons.append(Sketcher.Constraint("Equal", chord, first["chord"]))
            return None
        first["chord"] = chord
        cons.append(Sketcher.Constraint("Distance", chord, value))
        return len(cons) - 1

    def name(base, pos):
        if pos is not None:
            n = "HD_%s_chord" % rec["id"]
            plan.rename(base + pos, n)
            rec["names"].append(n)

    if _straight_path(sketch, spec):
        prev = anchor
        for _k, plc, _station in stations[1:]:
            new = plan.copy(src, plc)
            cons, exprs, unmapped = _mapped(sketch, mine, new, along, key)
            rec["unmapped"] += unmapped
            anchor_k = (new[anchor[0]], anchor[1])
            pa, pk = plan.point(*prev), plan.point(*anchor_k)
            chord = plan.line(pa, pk)
            cons += [Sketcher.Constraint("Coincident", chord, START, prev[0], prev[1]),
                     Sketcher.Constraint("Coincident", chord, END, anchor_k[0], anchor_k[1]),
                     plan.tie(g0, chord)]
            pos = chord_length(chord, cons, (pk - pa).Length)
            plan.shift(new, before, chord, pk - pa)
            name(plan.add(cons, exprs), pos)
            before, prev = new, anchor_k
        return

    reach = (stations[1][2][0] - p0).Length
    normal = V(-t0.y, t0.x, 0) * reach
    if along:
        side = _convex_side(stations)
        ray0, tip0 = plan.foot_ray(g0, p0, t0, side, reach)
        n0 = plan.line(p0, p0 + normal)
        plan.add([Sketcher.Constraint("Coincident", n0, START, ray0, START), plan.turned(ray0, n0),
                  Sketcher.Constraint("Equal", n0, ray0)])
        first_line, motion = ray0, (ray0, tip0)
    else:
        n0 = plan.on_path(g0, p0, normal)
        first_line = n0
    plan.add([Sketcher.Constraint("PointOnObject", anchor[0], anchor[1], n0)])
    prev_foot = (n0, START)
    for _k, plc, (p, t, g) in stations[1:]:
        new = plan.copy(src, plc)
        cons, exprs, unmapped = _mapped(sketch, mine, new, along, key)
        rec["unmapped"] += unmapped
        pf = plan.point(*prev_foot)
        chord = plan.line(pf, p)
        cons.append(Sketcher.Constraint("Coincident", chord, START, prev_foot[0], prev_foot[1]))
        if along:
            ray_k, tip_k = plan.foot_ray(g, p, t, side, reach)
            foot = (ray_k, START)
            cons += [Sketcher.Constraint("Equal", ray_k, ray0),
                     Sketcher.Constraint("Coincident", chord, END, ray_k, START)]
        else:
            foot = (chord, END)
            cons.append(Sketcher.Constraint("PointOnObject", chord, END, g))
        pos = chord_length(chord, cons, (p - pf).Length)
        if along:
            motion = plan.glide(new, before, motion, anchor, ray_k, tip_k, chord, t)
        else:
            plan.shift(new, before, chord, p - pf, anchor)
        name(plan.add(cons, exprs), pos)
        before, prev_foot = new, foot
    plan.add([Sketcher.Constraint("Equal", first_line, first["chord"])])


def _check_solved(sketch, partial0=()):
    for _state in ("as written", "after a solve"):
        code = sketch.solve()
        bad = sorted(set(list(sketch.ConflictingConstraints) + list(sketch.RedundantConstraints))
                     | (set(sketch.PartiallyRedundantConstraints) - set(partial0)))
        if code != 0 or bad:
            raise HDError("The pattern's constraints do not agree with the sketch's (conflicting or redundant: %s)" % bad,
                          "No pattern was made; check the source's constraints")


def _check_sketch(sketch, code=0, going=()):
    bad = sorted(set(sketch.ConflictingConstraints) | set(sketch.RedundantConstraints))
    if bad and going:
        going, cons = set(going), sketch.Constraints
        bad = [i for i in bad if not (0 < i <= len(cons) and set(_geos(cons[i - 1])) & going)]
    if bad:
        raise HDError("The sketch already has redundant or conflicting constraints (%s) - no pattern can be added to it"
                      % ", ".join(str(i) for i in bad),
                      "Delete or fix those constraints of the sketch (the Sketcher highlights them), then make the pattern")
    if code != 0:
        raise HDError("The sketch does not solve (Sketcher: code %s) - no pattern can be added to it" % code,
                      "Fix the sketch's constraints, then make the pattern")


SCRATCH_DOC = "HDSketchPatternScratch"


TURN_HOLDS = {"circular": _circular_turn, "path": _path_turn}


ANCHORS = {"circular": _circular_anchor}


def _anchor_of(sketch, spec, src, key):
    choose = ANCHORS.get(spec["kind"])
    return _anchor(sketch, src, key) if choose is None else choose(sketch, spec, src, key)


class _Isolation:
    def __init__(self):
        self.follows = []
        self.candidates = []
        self.setup = None
        self.frame = None
        self.places = []
        self.rest = 0

    @property
    def sizes(self):
        return [g for kind, g in self.follows if kind == "Equal"]

    @property
    def directions(self):
        return [g for kind, g in self.follows if kind == "Parallel"]


def _anchor_only(sketch, c, src, a0):
    scale = max(1.0, a0.Length)
    for g, pos in ((c.First, c.FirstPos), (c.Second, c.SecondPos), (c.Third, c.ThirdPos)):
        if g == UNDEF or g not in src:
            continue
        if pos == EDGE:
            if not isinstance(sketch.Geometry[g], Part.Point):
                return False
            pos = START
        if (_point(sketch, g, pos) - a0).Length > 1e-7 * scale:
            return False
    return True


def _isolate(sketch, spec, src, originals, rotated):
    iso = _Isolation()
    key = _key_line(sketch, src, originals)
    anchor = _anchor_of(sketch, spec, src, key)
    a0 = _point(sketch, *anchor)
    same = {g: g for g in src}
    carried, _e, lost = _mapped(sketch, originals, same, rotated, key)
    places = [(ci, c) for ci, c in originals
              if any(g in same for g in _geos(c)) and any(g not in same for g in _geos(c))
              and (c.Type not in DIMENSIONAL or c.Driving)
              and _mixed(c, same, rotated) == "place" and not _anchor_only(sketch, c, src, a0)]
    pinned = any(_pins(sketch, c) for _ci, c in originals if _geos(c) and all(g in same for g in _geos(c)))
    if sketch.DoF == 0 and not lost and not places and not pinned and _one_group(src, originals):
        return iso
    root = _positional_root(carried)
    group = [g for g in src if root(g) == root(anchor[0])]
    turn = (TURN_HOLDS[spec["kind"]](sketch, spec, group, key, anchor) if rotated and spec["kind"] in TURN_HOLDS
            else None)
    iso.setup = (key, anchor, turn, places)
    with _scratch_sketch() as scratch:
        _on_scratch(scratch, sketch, spec, src, originals, rotated, key, anchor, turn, places, iso, root)
    return iso


def _positional_root(carried):
    return _roots(carried, lambda c: _live(c) and c.Type not in ("Parallel", "Perpendicular", "Angle", "Equal"))


def _anchor_group(sketch, src, originals, rotated, key, anchor):
    root = _positional_root(_mapped(sketch, originals, {g: g for g in src}, rotated, key)[0])
    return [g for g in src if root(g) == root(anchor[0])]


def _one_group(src, originals):
    if len(src) < 2:
        return True
    picked = set(src)
    root = _roots([c for _ci, c in originals if _geos(c) and all(g in picked for g in _geos(c))], _live)
    return len({root(g) for g in src}) == 1


def _moved(sketch, spec, rotated):
    return not rotated or (spec["kind"] == "path" and _straight_path(sketch, spec))


def _offset_along(sketch, spec, anchor):
    if spec["kind"] == "circular":
        return _point(sketch, *anchor) - center_of(sketch, spec["center"])
    frame = _frame(sketch, spec)
    return frame.t0 * (1.0 / max(frame.t0.Length, TOL))


def _offset_tries(sketch, spec, src, anchor, rotated):
    kinds = ("OffsetX", "OffsetY") if _moved(sketch, spec, rotated) else ("OffsetAlong", "OffsetAcross")
    return [(kind, gp) for gp in _points_of(sketch, src) if gp != anchor for kind in kinds]


def _representatives(offsets, root, anchor):
    first, out = {}, []
    for f in offsets:
        r = root(f[1][0])
        if r != root(anchor[0]) and first.setdefault(r, f[1]) == f[1]:
            out.append(f)
    return out


@contextlib.contextmanager
def _scratch_sketch():
    active = App.ActiveDocument.Name if App.ActiveDocument is not None else None
    doc = App.newDocument(SCRATCH_DOC, hidden=True, temp=True)
    try:
        if active is not None and (App.ActiveDocument is None or App.ActiveDocument.Name != active):
            App.setActiveDocument(active)
        doc.UndoMode = 0
        yield doc.addObject("Sketcher::SketchObject", "Scratch")
    finally:
        App.closeDocument(doc.Name)
        if active is not None and (App.ActiveDocument is None or App.ActiveDocument.Name != active):
            App.setActiveDocument(active)


def _diagnose(scratch, cons):
    scratch.Constraints = cons
    return (scratch.DoF, sorted(scratch.RedundantConstraints), sorted(scratch.PartiallyRedundantConstraints),
            sorted(scratch.ConflictingConstraints))


def _freeze(k, geo):
    X = lambda pos, v: Sketcher.Constraint("DistanceX", k, pos, v)
    Y = lambda pos, v: Sketcher.Constraint("DistanceY", k, pos, v)
    if isinstance(geo, Part.Point):
        return [X(START, geo.X), Y(START, geo.Y)]
    if isinstance(geo, Part.LineSegment):
        s, e = geo.StartPoint, geo.EndPoint
        return [X(START, s.x), Y(START, s.y), X(END, e.x), Y(END, e.y)]
    if isinstance(geo, Part.ArcOfCircle):
        c, s, e = geo.Center, geo.StartPoint, geo.EndPoint
        t = math.atan2(e.y - c.y, e.x - c.x)
        last = X(END, e.x) if abs(math.sin(t)) >= abs(math.cos(t)) else Y(END, e.y)
        return [X(MID, c.x), Y(MID, c.y), X(START, s.x), Y(START, s.y), last]
    if isinstance(geo, Part.Circle):
        c = geo.Center
        return [X(MID, c.x), Y(MID, c.y), Sketcher.Constraint("Radius", k, geo.Radius)]
    return None


def _held_fast(scratch, geos, indices):
    out, blocks = [], []
    for k in indices:
        f = _freeze(k, geos[k])
        if f is None:
            blocks.append(Sketcher.Constraint("Block", k))
        else:
            out += f
    if blocks:
        scratch.addConstraint(blocks)
    return blocks + out


class _OneCopy:
    def __init__(self, scratch, sketch, src, originals, rotated, key, anchor, turn, places):
        self.scratch = scratch
        n = len(src)
        self.orig = {g: k for k, g in enumerate(src)}
        self.new = {g: n + k for k, g in enumerate(src)}
        geos = [sketch.Geometry[g].copy() for g in src]
        extra, self.stand = [], {}
        for _ci, c in places:
            for g in _geos(c):
                if g not in self.orig and g not in (H_AXIS, V_AXIS) and g not in self.stand:
                    self.stand[g] = 2 * n + len(extra)
                    extra.append(st.geometry(sketch, g).copy())
        if turn is not None:
            held = 2 * n + len(extra)
            extra.append(Part.LineSegment(_point(sketch, *anchor), _point(sketch, *turn)))
        every = geos + [g.copy() for g in geos] + extra
        scratch.addGeometry(every, False)
        fast = _held_fast(scratch, every, list(range(n)) + list(range(2 * n, 2 * n + len(extra))))
        copy_cons, _exprs, _lost = _mapped(sketch, originals, self.new, rotated, key, self.orig)
        hold = [Sketcher.Constraint("Coincident", self.new[anchor[0]], anchor[1], self.orig[anchor[0]], anchor[1])]
        if turn is not None:
            hold.append(Sketcher.Constraint("PointOnObject", self.new[turn[0]], turn[1], held))
        self.cons = fast + copy_cons + hold
        self.base = _diagnose(scratch, self.cons)
        self.sketch, self.anchor = sketch, anchor
        self.offsets = {}

    def add_offsets(self, tries, spec):
        sk, scratch = self.sketch, self.scratch
        scale = max(1.0, _point(sk, *self.anchor).Length)
        start = scratch.GeometryCount
        extra, along = [], None

        def frozen(g):
            extra.append(g)
            return start + len(extra) - 1
        for kind, gp in tries:
            if (kind, gp) in self.offsets:
                continue
            p = (self.new[gp[0]], gp[1])
            there = _point(sk, *gp)
            if kind == "OffsetX":
                con = Sketcher.Constraint("DistanceX", p[0], p[1], there.x)
            elif kind == "OffsetY":
                con = Sketcher.Constraint("DistanceY", p[0], p[1], there.y)
            else:
                if along is None:
                    along = _offset_along(sk, spec, self.anchor)
                d = along if kind == "OffsetAcross" else V(-along.y, along.x, 0)
                con = Sketcher.Constraint("PointOnObject", p[0], p[1],
                                          frozen(Part.LineSegment(there, there + d * (scale / max(d.Length, TOL)))))
            self.offsets[(kind, gp)] = con
        if extra:
            scratch.addGeometry(extra, False)
            self.cons = self.cons + _held_fast(scratch, {start + k: g for k, g in enumerate(extra)},
                                               range(start, start + len(extra)))
            self.base = _diagnose(scratch, self.cons)

    def follow(self, kind, g):
        if kind in OFFSETS:
            return self.offsets[(kind, g)]
        return Sketcher.Constraint(kind, self.new[g], self.orig[g])

    def greedy(self, candidates, dof=None, cons=None):
        cons, dof = list(self.cons if cons is None else cons), self.base[0] if dof is None else dof
        follows = []
        for f in candidates:
            if dof == 0:
                break
            follow = self.follow(*f)
            after = _diagnose(self.scratch, cons + [follow])
            if after[0] == dof - _weight(f) and after[1:] == self.base[1:]:
                cons.append(follow)
                follows.append(f)
                dof = after[0]
        return follows, dof

    def independent(self, follows):
        after = _diagnose(self.scratch, self.cons + [self.follow(*f) for f in follows])
        return after[0] == self.base[0] - sum(_weight(f) for f in follows) and after[1:] == self.base[1:]


def _on_scratch(scratch, sketch, spec, src, originals, rotated, key, anchor, turn, places, iso, root):
    one = _OneCopy(scratch, sketch, src, originals, rotated, key, anchor, turn, places)
    cons, dof = list(one.cons), one.base[0]
    to = dict(one.new)
    to.update(one.stand)
    for ci, c in places:
        if dof == 0:
            break
        if _diagnose(scratch, cons + [_remapped(c, to)])[0] < dof:
            iso.places.append(ci)
    tries = []
    for g in src:
        geo = sketch.Geometry[g]
        if not isinstance(geo, (Part.Circle, Part.ArcOfCircle, Part.LineSegment)):
            continue
        tries.append(("Equal", g))
        if isinstance(geo, Part.LineSegment) and not rotated:
            tries.append(("Parallel", g))
    iso.candidates = list(tries)
    iso.follows, dof = one.greedy(tries, dof)
    if dof > 0:
        offsets = _offset_tries(sketch, spec, src, anchor, rotated)
        if offsets:
            iso.frame = offsets
            iso.candidates += offsets
            more = []
            reps = _representatives(offsets, root, anchor)
            if reps:
                one.add_offsets(reps, spec)
                kept = one.cons + [one.follow(*f) for f in iso.follows]
                after = _diagnose(scratch, kept + [one.follow(*f) for f in reps])
                if after[0] == dof - sum(_weight(f) for f in reps) and after[1:] == one.base[1:]:
                    more, dof = list(reps), after[0]
            if dof > 0:
                rest = [f for f in offsets if f not in more]
                one.add_offsets(rest, spec)
                kept = one.cons + [one.follow(*f) for f in iso.follows + more]
                extra, dof = one.greedy(rest, dof, kept)
                more += extra
            iso.follows += more
    iso.rest = dof


def _live(c):
    return getattr(c, "IsActive", True) and getattr(c, "Driving", True)


def _roots(cons, joins):
    parent = {}

    def root(g):
        while parent.get(g, g) != g:
            parent[g] = parent.get(parent[g], parent[g])
            g = parent[g]
        return g
    for c in cons:
        if c.Type == "Block" or not joins(c):
            continue
        geos = [g for g in _geos(c) if g >= 0]
        for g in geos[1:]:
            a, b = root(geos[0]), root(g)
            if a != b:
                parent[b] = a
    return root


def _block_reaches(sketch, src, cons):
    blocked = {c.First for c in cons if c.Type == "Block" and c.First >= 0 and getattr(c, "IsActive", True)}
    if not blocked:
        return False
    root = _roots(cons, _live)
    reach = {root(g) for g in src}
    return any(root(b) in reach for b in blocked)


LOOSE = {Part.Point: 2, Part.LineSegment: 4, Part.Circle: 3, Part.ArcOfCircle: 5}


def _apart(sketch, owner, root, reach):
    if (list(sketch.RedundantConstraints) or list(sketch.ConflictingConstraints)
            or list(sketch.PartiallyRedundantConstraints)):
        return False
    blocked = {c.First for c in owner if c.Type == "Block" and c.First >= 0 and getattr(c, "IsActive", True)}
    if not blocked:
        return True
    named = {g for c in owner if c.Type != "Block" and getattr(c, "Driving", True) for g in _geos(c) if g >= 0}
    return all(root(g) in reach for g in blocked & named)


class _Replica:
    def __init__(self, scratch, sketch, plan, src):
        self.scratch = scratch
        owner = list(sketch.Constraints)
        g0 = sketch.GeometryCount
        added = list(range(g0, g0 + len(plan.normal) + len(plan.construction)))
        root = _roots(owner + plan.cons, lambda c: True)
        reach = {root(g) for g in list(src) + added}
        self.part = _apart(sketch, owner, root, reach)
        keep = [g for g in range(g0) if root(g) in reach] if self.part else list(range(g0))
        self.map = {g: k for k, g in enumerate(keep + added)}
        own = [c for c in owner if any(g >= 0 for g in _geos(c))
               and all(g in self.map for g in _geos(c) if g >= 0)] if self.part else owner
        order = {}
        for c in owner + plan.cons:
            for g in _geos(c):
                if g <= -3 and g not in order:
                    order[g] = len(order)
        needed = {g for c in own + plan.cons for g in _geos(c) if g <= -3}
        count = len(self.map)
        ext = {g: count + k for k, g in enumerate(sorted(needed, key=order.get))}
        self.map.update(ext)
        every = sketch.Geometry
        geos = ([every[g] for g in keep] + [g.copy() for g in plan.normal + plan.construction]
                + [st.geometry(sketch, g).copy() for g in sorted(ext, key=ext.get)])
        scratch.addGeometry(geos, False)
        marks = sorted({self.map[c.First] for c in own if c.Type == "Block" and c.First >= 0})
        if marks:
            scratch.addConstraint([Sketcher.Constraint("Block", g) for g in marks])
        self.head = [self._renamed(c) for c in own]
        self.tail = _held_fast(scratch, geos, sorted(ext.values()))
        self.base = _diagnose(scratch, self.head + self.tail)
        self.dof0 = (self.base[0] - sum(LOOSE[type(g)] for g in plan.normal + plan.construction) if self.part
                     else sketch.DoF)
        self.geometry = scratch.Geometry

    def _renamed(self, c):
        for attr in ("First", "Second", "Third"):
            g = getattr(c, attr)
            if g != UNDEF and (g >= 0 or g <= -3):
                setattr(c, attr, self.map[g])
        return c

    def _clean(self, d):
        return not d[1] and not d[3] and set(d[2]) <= set(self.base[2])

    def check(self, pattern):
        saved = [(c, c.First, c.Second, c.Third) for c in pattern]
        try:
            return self._check(self.head + [self._renamed(c) for c in pattern] + self.tail)
        finally:
            for c, a, b, d in saved:
                c.First, c.Second, c.Third = a, b, d

    def _check(self, cons):
        first = _diagnose(self.scratch, cons)
        if not self._clean(first):
            return None
        if self.base[2]:
            return first[0]
        code = self.scratch.solve()
        second = _diagnose(self.scratch, cons)
        self.scratch.Geometry = self.geometry
        if code != 0 or not self._clean(second) or second[0] != first[0]:
            return None
        return second[0]


def _settle(sketch, spec, src, originals, rotated, iso, rec_id):
    copies = len(transforms(sketch, spec))
    normal = copies * sum(1 for g in src if not sketch.getConstruction(g))

    def planned(follows):
        plan = _Plan(sketch, normal, follows)
        BUILDERS[spec["kind"]](sketch, spec, src, originals, {"id": rec_id, "unmapped": 0, "names": []}, plan)
        return plan

    follows = list(iso.follows)
    plan = planned(follows)
    if not _block_reaches(sketch, src, list(sketch.Constraints) + plan.cons):
        return follows, iso.rest * copies
    with _scratch_sketch() as scratch:
        replica = _Replica(scratch, sketch, plan, src)
        dof = replica.check(plan.cons)
        whole = lambda d: d is not None and d - replica.dof0 == iso.rest * copies
        if not whole(dof) and iso.setup is not None and iso.candidates:
            one = _OneCopy(scratch.Document.addObject("Sketcher::SketchObject", "Copy"), sketch, src,
                           originals, rotated, *iso.setup)
            if iso.frame is not None:
                one.add_offsets(iso.frame, spec)
            curves = [g for g in src if any(g == c for _k, c in iso.candidates)]
            for start in range(1, len(curves)):
                first = set(curves[start:])
                order = [f for f in iso.candidates if f[1] in first] + [f for f in iso.candidates if f[1] not in first]
                trial, rest = one.greedy(order)
                if rest != iso.rest:
                    continue
                dof = replica.check(planned(trial).cons)
                if whole(dof):
                    follows = trial
                    break
        if not whole(dof):
            follows, dof = [], replica.check(planned([]).cons)
            if dof is None:
                raise HDError("The Sketcher does not take copies of a blocked source without redundant constraints",
                              "No pattern was made; take the Fix (Block) off the source or set it by dimensions")
            pending = list(iso.candidates) if iso.setup is not None else []
            while pending:
                refused = []
                for f in pending:
                    if not one.independent(follows + [f]):
                        continue
                    got = replica.check(planned(follows + [f]).cons)
                    if got is None or got != dof - copies * _weight(f):
                        refused.append(f)
                    else:
                        follows, dof = follows + [f], got
                if len(refused) == len(pending):
                    break
                pending = refused
        return follows, max(0, dof - replica.dof0)


def _touching(sketch, indices):
    return sum(1 for c in sketch.Constraints if set(_geos(c)) & indices)


def _rollback(sketch, geo_count, con_count, saved):
    extra = list(range(geo_count, sketch.GeometryCount))
    if extra:
        sketch.delGeometries(extra)
    while sketch.ConstraintCount > con_count:
        sketch.delConstraint(sketch.ConstraintCount - 1)
    if saved is None:
        if PROP in sketch.PropertiesList:
            sketch.removeProperty(PROP)
    else:
        setattr(sketch, PROP, saved)


BUILDERS = {"rectangular": _build_rectangular, "circular": _build_circular, "path": _build_path}


def create(sketch, spec, pattern_id=None):
    spec = normalize(sketch, spec, exclude=pattern_id)
    geo_count, con_count = sketch.GeometryCount, sketch.ConstraintCount
    saved = getattr(sketch, PROP) if PROP in sketch.PropertiesList else None
    ids = gid_map(sketch)
    src = [ids[g] for g in spec["source"]]
    originals = list(enumerate(sketch.Constraints))
    rec = {"id": pattern_id or _next_id(sketch), "kind": spec["kind"], "spec": spec, "source": list(spec["source"]),
           "copies": [], "helpers": [], "names": [], "unmapped": 0, "free": 0, "follow": 0}
    rotated = spec["kind"] == "circular" or (spec["kind"] == "path" and spec.get("orientation") == "path")
    try:
        _check_sketch(sketch, sketch.solve())
        dof0, partial0 = sketch.DoF, list(sketch.PartiallyRedundantConstraints)
        iso = _isolate(sketch, spec, src, originals, rotated)
        follows, _free = _settle(sketch, spec, src, originals, rotated, iso, rec["id"])
        rec["follow"] = sum(_weight(f) for f in follows)
        copies = len(transforms(sketch, spec))
        plan = _Plan(sketch, copies * sum(1 for g in src if not sketch.getConstruction(g)), follows)
        BUILDERS[spec["kind"]](sketch, spec, src, originals, rec, plan)
        rec["unmapped"] += len(iso.places) * copies
        plan.flush()
        _check_solved(sketch, partial0)
        rec["free"] = max(0, sketch.DoF - dof0)
    except HDError:
        _rollback(sketch, geo_count, con_count, saved)
        raise
    except Exception as exc:
        _rollback(sketch, geo_count, con_count, saved)
        raise HDError("No sketch pattern was made: %s" % exc)
    rec["copies"] = [[sketch.getGeometryId(i) for i in copy] for copy in plan.copies]
    rec["helpers"] = [sketch.getGeometryId(i) for i in plan.helpers]
    rec["own"] = _touching(sketch, set(i for copy in plan.copies for i in copy) | set(plan.helpers))
    _save(sketch, [r for r in records(sketch) if r["id"] != rec["id"]] + [rec])
    log("sketch pattern %s (%s) in %s: %d copies, %d helper lines, %d constraints not carried over (%d of them to "
        "unpicked geometry holding the original's shape), %d freedom(s) of the original followed on every copy, %d DoF "
        "the copies still add"
        % (rec["id"], rec["kind"], sketch.Label, len(rec["copies"]), len(rec["helpers"]), rec["unmapped"],
           len(iso.places) * len(rec["copies"]), rec["follow"], rec["free"]))
    return rec


def carry(sketch, spec, solve=True):
    spec = normalize(sketch, spec, exclude=spec.get("id"))
    rotated = spec["kind"] == "circular" or (spec["kind"] == "path" and spec.get("orientation") == "path")
    ids = gid_map(sketch)
    src = [ids[g] for g in spec["source"]]
    originals = list(enumerate(sketch.Constraints))

    _check_sketch(sketch, sketch.solve() if solve else 0)
    key = _key_line(sketch, src, originals) if rotated else None
    _c, _e, count = _mapped(sketch, originals, {g: g for g in src}, rotated, key)
    iso = _isolate(sketch, spec, src, originals, rotated)
    follows, free = _settle(sketch, spec, src, originals, rotated, iso, spec.get("id") or _next_id(sketch))
    copies = len(transforms(sketch, spec))
    return {"unmapped": (count + len(iso.places)) * copies, "free": free, "follow": sum(_weight(f) for f in follows)}


def unmapped(sketch, spec):
    return carry(sketch, spec)["unmapped"]


def get(sketch, pattern_id):
    return next((r for r in records(sketch) if r["id"] == pattern_id), None)


def _member_indices(sketch, rec, ids=None):
    ids = gid_map(sketch) if ids is None else ids
    gids = [g for c in rec.get("copies", []) for g in c] + list(rec.get("helpers", []))
    return sorted(ids[g] for g in gids if g in ids)


def find(sketch, index):
    try:
        gid = sketch.getGeometryId(index)
    except Exception:
        return None
    for r in records(sketch):
        if gid in r["source"] or gid in r.get("helpers", []) or any(gid in c for c in r.get("copies", [])):
            return r
    return None


def find_by_constraint(sketch, index):
    try:
        name = sketch.Constraints[index].Name or ""
    except Exception:
        return None
    if not name.startswith("HD_P"):
        return None
    pid = name[3:].split("_", 1)[0]
    return get(sketch, pid) if name.startswith("HD_%s_" % pid) else None


def user_links(sketch, rec):
    return max(0, _touching(sketch, set(_member_indices(sketch, rec))) - int(rec.get("own", 0)))


def remove(sketch, pattern_id):
    rec = get(sketch, pattern_id)
    if rec is None:
        raise HDError("The pattern %s is not in the sketch" % pattern_id)
    doomed = _member_indices(sketch, rec)
    if doomed:
        sketch.delGeometries(doomed)
    _save(sketch, [r for r in records(sketch) if r["id"] != pattern_id])
    return len(doomed)


def _named(sketch):
    return {c.Name: i for i, c in enumerate(sketch.Constraints) if c.Name}


def _same(stored, now):
    return abs(stored - now) <= 1e-9 * max(1.0, abs(stored), abs(now))


def current_spec(sketch, rec):
    spec = dict(rec["spec"])
    named = _named(sketch)
    pid = rec["id"]

    def value(name):
        i = named.get(name)
        return None if i is None else float(sketch.Constraints[i].Value)

    kind = spec["kind"]
    if kind == "rectangular":
        for suffix, count_key, dist_key, sym_key in (("1", "count", "distance", "symmetric"),
                                                     ("2", "count2", "distance2", "symmetric2")):
            pitch, n = value("HD_%s_pitch%s" % (pid, suffix)), int(spec.get(count_key, 1))
            if pitch is None or n < 2:
                continue
            stored = float(spec.get(dist_key, 1.0))
            sign = -1.0 if stored < 0 else 1.0
            if spec.get("mode", "spacing") == "spacing":
                intervals = 1
            else:
                intervals = (n - 1 - (n - 1) // 2) if spec.get(sym_key) else (n - 1)
            if not _same(abs(stored) / intervals, pitch):
                spec[dist_key] = sign * pitch * intervals
    elif kind == "circular":
        step = value("HD_%s_step" % pid)
        if step is not None:
            deg, n = math.degrees(step), int(spec["count"])
            angles = patterns.circular_angles(n, spec["angle"], spec.get("symmetric", False))
            if not _same(min(abs(x) for x in angles if abs(x) > TOL), deg):
                sign = (-1.0 if float(spec["angle"]) < 0 else 1.0) * (-1.0 if deg < 0 else 1.0)
                deg = abs(deg)
                spec["angle"] = sign * (360.0 if abs(deg * n - 360.0) < 1e-6 else deg * (n - 1))
    else:
        try:
            if rec.get("back") is not None:
                spec["flip"] = bool(rec["back"]) != _frame(sketch, dict(spec, flip=False)).back
            chord = value("HD_%s_chord" % pid)
            distance = None if chord is None else _distance_for_chord(sketch, spec, chord)
        except HDError as exc:
            log("sketch pattern %s: current numbers not read back (%s)" % (pid, exc.message))
            distance = None
        if distance is not None and not _same(float(spec["distance"]), distance):
            spec["distance"] = distance
    return spec


def edit(sketch, pattern_id, spec):
    rec = get(sketch, pattern_id)
    if rec is None:
        raise HDError("The pattern %s is not in the sketch" % pattern_id)
    spec = dict(spec)
    spec.setdefault("source", rec["source"])

    normalize(sketch, spec)

    _check_sketch(sketch, going=_member_indices(sketch, rec))
    before = current_spec(sketch, rec)
    lost = user_links(sketch, rec)
    remove(sketch, pattern_id)
    try:
        new = create(sketch, spec, pattern_id=pattern_id)
    except HDError as err:
        try:
            create(sketch, before, pattern_id=pattern_id)
        except HDError as again:
            log("sketch pattern %s: the old copies were not made again either (%s)" % (pattern_id, again.message))
        raise err
    return new, lost


PLACE_TOL = 1e-5
PLACE_STEP = "HD: sketch pattern in place"


def _points(g):
    if isinstance(g, Part.Point):
        return [V(g.X, g.Y, 0)]
    if isinstance(g, Part.LineSegment):
        return [V(g.StartPoint.x, g.StartPoint.y, 0), V(g.EndPoint.x, g.EndPoint.y, 0)]
    out = [V(g.Center.x, g.Center.y, 0)]
    if isinstance(g, Part.ArcOfCircle):
        out += [V(g.StartPoint.x, g.StartPoint.y, 0), V(g.EndPoint.x, g.EndPoint.y, 0)]
    return out


def _numbers_now(sketch, rec, chord=None):
    if rec["kind"] != "path":
        spec = dict(current_spec(sketch, rec), id=rec["id"])
        return spec, transforms(sketch, spec)
    spec = dict(rec["spec"], id=rec["id"])
    if rec.get("back") is not None:
        spec["flip"] = False
    frame = _frame(sketch, spec)
    if rec.get("back") is not None and bool(rec["back"]) != frame.back:
        spec["flip"] = True
        frame = _frame(sketch, spec)
    i = _named(sketch).get("HD_%s_chord" % rec["id"]) if chord is None else None
    if i is not None:
        chord = float(sketch.Constraints[i].Value)
    if chord is not None:
        distance = _distance_for_chord(sketch, spec, chord, frame)
        if distance is None:
            _out, stop = frame.walk(chord, int(spec["count"]))
            raise _no_room(stop if stop is not None else int(spec["count"]) - 1, frame)
        if not _same(float(spec["distance"]), distance):
            spec["distance"] = distance
    stations, _start = path_stations(sketch, spec, frame)
    return spec, [(k, plc) for k, plc, _info in stations[1:]]


def _copy_keys(rec):
    spec, kind = rec["spec"], rec["kind"]
    if kind == "rectangular":
        o1, o2 = _rect_offsets(spec)
        return [(i, j) for i, j, _parent in _grid_order(o1, o2)]
    if kind == "circular":
        angles = patterns.circular_angles(spec["count"], spec["angle"], spec.get("symmetric", False))
        return sorted((k for k, a in enumerate(angles) if abs(a) > TOL), key=lambda k: abs(angles[k]))
    return list(range(1, int(spec["count"])))


def _deleted(ids, rec):
    out = []
    for n, copy in enumerate(rec.get("copies", []), 2):
        there = [g in ids for g in copy]
        if not all(there):
            out.append((n, not any(there)))
    return out


def _out_of_place(sketch, rec, placements):
    ids = gid_map(sketch)
    gone = _deleted(ids, rec)
    src = [ids.get(g) for g in rec["source"]]
    copies = [[ids.get(g) for g in c] for c in rec.get("copies", [])]
    keys = _copy_keys(rec)
    wanted = dict(placements)
    present = [n for n, c in enumerate(copies, 2) if any(g is not None for g in c)]
    if None in src or len(keys) != len(copies):
        return present, gone
    geometry = sketch.Geometry
    originals = list(enumerate(sketch.Constraints))
    key = _key_line(sketch, src, originals)
    anchor = _anchor_of(sketch, rec["spec"], src, key)
    at = src.index(anchor[0])
    a0 = _point(sketch, *anchor)
    whole = not rec.get("free")
    scale = max(1.0, a0.Length)
    out = []
    for n, copy, k in zip(range(2, len(copies) + 2), copies, keys):
        if all(g is None for g in copy):
            continue
        plc = wanted.get(k)
        if plc is None:
            out.append(n)
            continue
        off = 0.0 if copy[at] is None else (plc.multVec(a0) - _point(sketch, copy[at], anchor[1])).Length
        if whole:
            m = plc.toMatrix()
            for g, c in zip(src, copy):
                if c is None:
                    continue
                moved = geometry[g].copy()
                moved.transform(m)
                off = max([off] + [(p - q).Length for p, q in zip(_points(geometry[c]), _points(moved))])
        if off > PLACE_TOL * scale:
            out.append(n)
    return out, gone


def _formula_bound(sketch, rec):
    named = {name: i for name, i in _named(sketch).items() if name in rec.get("names", [])}
    out = []
    for path, _expression in sketch.ExpressionEngine:
        for name, i in named.items():
            if path.endswith("Constraints." + name) or path.endswith("Constraints[%d]" % i):
                out.append(name)
    return out


def _copies_word(numbers):
    return ("copy %d" % numbers[0]) if len(numbers) == 1 else ("copies " + ", ".join(str(n) for n in numbers))


def _gone_word(gone, deleted=False):
    whole = [n for n, all_of_it in gone if all_of_it]
    part = [n for n, all_of_it in gone if not all_of_it]
    nums = lambda ns: ", ".join(str(n) for n in ns)
    words = []
    if deleted:
        if whole:
            words.append(("you deleted copy %s" if len(whole) == 1 else "you deleted copies %s") % nums(whole))
        if part:
            words.append(("you deleted part of copy %s" if len(part) == 1 else "you deleted part of copies %s")
                         % nums(part))
        return "; ".join(words)
    if whole:
        words.append(("copy %s" if len(whole) == 1 else "copies %s") % nums(whole))
    if part:
        words.append(("part of copy %s" if len(part) == 1 else "part of copies %s") % nums(part))
    return ", ".join(words)


@contextlib.contextmanager
def _own_step(doc):
    own = bool(getattr(doc, "UndoMode", 0)) and not getattr(doc, "HasPendingTransaction", False)
    if own:
        doc.openTransaction(PLACE_STEP)
    try:
        yield own
    except Exception:
        if own:
            doc.abortTransaction()
        raise
    if own:
        doc.commitTransaction()


def keep_in_place(sketch, repair=True, requested=None):
    said = []
    requested = requested or {}
    for rec in list(records(sketch)):
        pid = rec["id"]
        asked = requested.get("HD_%s_chord" % pid) if rec["kind"] == "path" and repair else None
        try:
            spec, placements = _numbers_now(sketch, rec, asked)
        except HDError as exc:
            if "deleted" in exc.message:
                continue
            why = "%s%s" % (exc.message, (" (%s)" % exc.hint) if exc.hint else "")
            if asked is not None:
                said.append((pid, False, "Pattern %s: the Sketcher did not take the chord of %s mm, and no pattern can be made with it: %s"
                                         % (pid, _mm(asked), why)))
            else:
                said.append((pid, False, "Pattern %s: the copies are not where the pattern puts them, and it cannot be made "
                                         "again from the sketch's dimensions: %s. Put the old value back (Ctrl+Z) or "
                                         "open Edit Pattern" % (pid, why)))
            continue
        if asked is not None:
            where = "the Sketcher did not take the chord of %s mm" % _mm(asked)
            gone = _deleted(gid_map(sketch), rec)
        else:
            off, gone = _out_of_place(sketch, rec, placements)
            if not off:
                continue
            where = ("%s is not where the pattern puts it" if len(off) == 1
                     else "%s are not where the pattern puts them") % _copies_word(off)
        if not repair:
            said.append((pid, False, "Pattern %s: %s - Edit Pattern puts the copies in place%s"
                         % (pid, where, ("; it brings back what was deleted (%s)" % _gone_word(gone)) if gone else "")))
            continue
        if gone:
            text = _gone_word(gone, deleted=True)
            said.append((pid, False, "Pattern %s: %s. %s - the pattern was not made again, so as not to bring back what was "
                                     "deleted; Edit Pattern puts the copies in place and brings back what was deleted"
                         % (pid, where, text[:1].upper() + text[1:])))
            continue
        links, bound = user_links(sketch, rec), _formula_bound(sketch, rec)
        if links:
            said.append((pid, False, "Pattern %s: %s. The copies hold constraints of yours (%d) - the pattern was not made again, "
                                     "so as not to lose them; Edit Pattern puts the copies in place" % (pid, where, links)))
            continue
        if bound:
            said.append((pid, False, "Pattern %s: %s. The dimension %s is set by a formula - the pattern was not made again, so as "
                                     "not to lose it; Edit Pattern puts the copies in place"
                         % (pid, where, ", ".join(bound))))
            continue
        try:
            with _own_step(sketch.Document):
                edit(sketch, pid, spec)
                now = get(sketch, pid)
                left = _out_of_place(sketch, now, _numbers_now(sketch, now)[1])[0]
                if left:
                    raise HDError("and after that, still not in place: %s" % _copies_word(left))
        except HDError as exc:
            said.append((pid, False, "Pattern %s: %s, and making it again failed: %s. Put the old value back "
                                     "(Ctrl+Z) or open Edit Pattern" % (pid, where, exc.message)))
            continue
        if asked is not None:
            text = ("Pattern %s: %s - the copies' bases are tied to the path curves they stood on and did not reach. The "
                    "pattern was made again with a chord of %s mm" % (pid, where, _mm(asked)))
        else:
            why = (" (the Sketcher keeps a copy's base on the path curve it stood on when the pattern was made)"
                   if rec["kind"] == "path" else "")
            text = "Pattern %s: %s%s - the pattern was made again from the sketch's dimensions" % (pid, where, why)
        said.append((pid, True, text))
    for pid, _rebuilt, text in said:
        log("sketch pattern %s in %s: %s" % (pid, sketch.Label, text))
    return said


def _mm(value):
    return ("%.6f" % value).rstrip("0").rstrip(".").replace(".", ",")


def preview_parts(sketch, spec):
    spec = normalize(sketch, spec, exclude=spec.get("id"))
    ids = gid_map(sketch)
    shape = Part.makeCompound([sketch.Geometry[ids[g]].toShape() for g in spec["source"]])
    world = geometry.global_placement(sketch)
    shape.Placement = world
    placements = [world.multiply(p).multiply(world.inverse()) for _k, p in transforms(sketch, spec)]
    if not placements:
        return []
    key = ("sketch-pattern", sketch.Name, tuple(spec["source"]), sketch.Shape.hashCode())
    return [(key, shape, placements, "neutral")]
