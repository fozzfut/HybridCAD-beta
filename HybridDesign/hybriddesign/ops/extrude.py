# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Extrude, on top of PartDesign's Pad and Pocket."""
import math

import FreeCAD as App
import Part

from hybriddesign import HDError, log, warn
from hybriddesign.ops import context, refs, retry, component, geometry, regions, material_query, mesh_box, placed
from hybriddesign.ops import progress

DIRECTIONS = ("one", "two", "symmetric")
EXTENTS = ("distance", "to_object", "all")
OPERATIONS = ("join", "cut", "intersect", "new_body", "new_component")
PRISM_LENGTH = 1.0e4
TOL = 1e-6


def _is_point(value):
    return isinstance(value, App.Vector)


def _profile_parts(profile):
    if isinstance(profile, (tuple, list)) and len(profile) == 2 and hasattr(profile[0], "TypeId"):
        obj, subs = profile
        if isinstance(subs, (list, tuple)) and subs and all(_is_point(s) for s in subs):
            return obj, [App.Vector(s) for s in subs]
        if isinstance(subs, (str, list, tuple)):
            return obj, refs._normalize_subs(subs)
    if hasattr(profile, "TypeId"):
        return profile, []
    raise HDError("Profile must be a sketch, a binder, (object, faces), (sketch, wires) or (sketch, points)")


def _seed_subs(obj, subs):
    return bool(subs) and getattr(obj, "TypeId", "") == SKETCH_TYPE and all(_is_point(s) for s in subs)


class Drawn(object):
    __slots__ = ("edges", "seeds", "problem")

    def __init__(self, edges=None, seeds=None, problem=None):
        self.edges, self.seeds, self.problem = edges, seeds, problem

    def __repr__(self):
        return "Drawn(edges=%s, seeds=%s, problem=%s)" % (self.edges, self.seeds, self.problem)


def face_projected(obj):
    return getattr(obj, "TypeId", "") == SKETCH_TYPE and bool(regions.face_edges(obj))


def drawn_profile(obj):
    return regions.memo(obj, "drawn", lambda: _drawn_profile(obj))


def _drawn_profile(obj):
    shape = obj.Shape
    if shape is None or shape.isNull():
        return Drawn(problem=("%s has no closed region" % obj.Label, "Close the sketch outline or pick faces"))
    local = shape.copy()
    local.Placement = App.Placement()
    flags = regions.face_edge_flags(obj, list(local.Edges))
    mine = [k for k, face in enumerate(flags) if not face]
    plain = None
    native = None
    if mine:
        world = [shape.Edges[k] for k in mine]
        try:
            wires = [Part.Wire(group) for group in Part.sortEdges(world)]
            native = _native_problem(obj, wires)
        except Exception as exc:
            native = ("%s: its curves do not join into outlines (%s)" % (obj.Label, exc), REGIONS_HINT)
        if native is None and all(w.isClosed() for w in wires):
            return Drawn(edges=["Edge%d" % (k + 1) for k in mine])
        own = regions.own_regions(obj)
        if len(own) == 1:
            plain = regions.regions(obj)
            seeds = [r.seed for r in plain if own[0].contains(r.seed)]
            if seeds:
                return Drawn(seeds=seeds)
        elif len(own) > 1:
            return Drawn(problem=("%s: its curves close %d regions" % (native[0] if native else obj.Label, len(own)),
                                  REGIONS_HINT))
    plain = regions.regions(obj) if plain is None else plain
    if len(plain) == 1:
        return Drawn(seeds=[plain[0].seed])
    drawn = "%s; " % native[0] if native else "%s: nothing drawn in it closes a region; " % obj.Label
    if not plain:
        return Drawn(problem=("%sthe edges of its face close none either" % drawn,
                              native[1] if native else "Close the sketch outline or pick faces"))
    return Drawn(problem=("%swith the edges of its face it has %d regions" % (drawn, len(plain)), REGIONS_HINT))


def _whole_sketch_seeds(obj, subs):
    if subs or getattr(obj, "TypeId", "") != SKETCH_TYPE:
        return None
    if face_projected(obj):
        seeds = drawn_profile(obj).seeds
        return list(seeds) if seeds else None
    try:
        if _native_problem(obj) is None:
            return None
    except Exception:
        return None
    found = regions.regions(obj)
    return [found[0].seed] if len(found) == 1 else None


def region_seeds(obj, subs):
    if _seed_subs(obj, subs):
        return list(subs)
    return _whole_sketch_seeds(obj, subs)


def profile_face(obj, subs):
    seeds = region_seeds(obj, subs)
    if seeds:
        return regions.world_shape(obj, seeds, _seed_subs(obj, subs))

    if subs and not _wire_subs(obj, subs):
        shape = geometry.global_unnamed(obj, exact=False)
        parts = []
        for s in subs:
            el = shape.getElement(s)
            if el is None or el.isNull():
                raise HDError("Profile element %s not found on %s" % (s, obj.Label))
            if el.ShapeType == "Face":
                parts.append(geometry.bare(el))
            elif el.ShapeType == "Wire":
                parts.append(Part.Face(geometry.bare(el)))
            else:
                raise HDError("Profile element %s must be a face or a closed wire" % s)
        return Part.makeCompound(parts) if len(parts) > 1 else parts[0]
    shape = geometry.global_shape(obj)
    from hybriddesign.ops import scratch
    bare = scratch.mapless(shape, copy_geometry=False)
    if bare is not None:
        shape = bare
    if _wire_subs(obj, subs):
        problem = _wire_problem(obj, subs, list(obj.Shape.Wires))
        if problem:
            raise HDError(*problem)
        wires = [shape.getElement(name) for name in region_wires(obj, subs)]
        return Part.makeFace(wires, "Part::FaceMakerBullseye")
    if not subs and face_projected(obj):
        drawn = drawn_profile(obj)
        if not drawn.edges:
            raise HDError(*(drawn.problem or ("%s has no closed region" % obj.Label,
                                              "Close the sketch outline or pick faces")))
        edges = [shape.getElement(name) for name in drawn.edges]
        return Part.makeFace([Part.Wire(group) for group in Part.sortEdges(edges)], "Part::FaceMakerBullseye")
    if shape.Faces:
        return Part.makeCompound(shape.Faces) if len(shape.Faces) > 1 else shape.Faces[0]
    wires = [w for w in shape.Wires if w.isClosed()]
    if not wires:
        raise HDError("Profile has no closed region", "Close the sketch outline or pick faces")
    try:
        return Part.makeFace(wires, "Part::FaceMakerBullseye")
    except Exception:
        return Part.makeCompound([Part.Face(w) for w in wires])


def profile_plane(obj, subs):
    if obj.TypeId == "Sketcher::SketchObject" or regions.is_region_profile(obj):
        plc = geometry.global_placement(obj)
        return plc.Base, plc.Rotation.multVec(App.Vector(0, 0, 1)).normalize()
    face = profile_face(obj, subs)
    f = face.Faces[0] if face.ShapeType == "Compound" else face
    return geometry.face_plane(f)


def feature_normal(prof, obj=None, subs=None):
    pobj = prof.obj
    try:
        if pobj.isDerivedFrom("Part::Part2DObject"):
            return geometry.global_placement(pobj).Rotation.multVec(App.Vector(0, 0, 1)).normalize()
        if pobj.Shape.isNull():
            pobj.Document.recompute([pobj])
        shape = geometry.global_shape(pobj)
        faces = ([shape.getElement(s) for s in prof.subs if str(s).startswith("Face")] if prof.subs
                 else list(shape.Faces))
        if faces:
            u0, u1, v0, v1 = faces[0].ParameterRange
            normal = faces[0].normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
            if normal.Length > 1e-12:
                return normal.normalize()
    except Exception as exc:
        log("feature normal of %s: %s" % (getattr(pobj, "Label", "?"), exc))
    return profile_plane(obj, subs)[1] if obj is not None else App.Vector(0, 0, 1)


def profile_prism(obj, subs, length=PRISM_LENGTH):
    face = profile_face(obj, subs)
    _, normal = profile_plane(obj, subs)
    solids = []
    for f in (face.Faces if face.ShapeType == "Compound" else [face]):
        moved = f.copy()
        moved.translate(normal * -length)
        solids.append(moved.extrude(normal * (2 * length)))
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


SKETCH_TYPE = "Sketcher::SketchObject"


def _wire_subs(obj, subs):
    return bool(subs) and getattr(obj, "TypeId", "") == SKETCH_TYPE and all(str(s).startswith("Wire") for s in subs)


def _wire_index(name):
    tail = str(name)[4:]
    return int(tail) - 1 if tail.isdigit() else -1


def _probe_point(wire):
    edge = wire.Edges[0]
    return edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)


def _containers(wires):
    faces = [Part.Face(w) for w in wires]
    areas = [abs(f.Area) for f in faces]
    parents = []
    for i, wire in enumerate(wires):
        probe = _probe_point(wire)
        best = None
        for j, face in enumerate(faces):
            if j == i or areas[j] <= areas[i] + TOL:
                continue
            if face.isInside(probe, 1e-6, True) and (best is None or areas[j] < areas[best]):
                best = j
        parents.append(best)
    return parents


def region_wires(obj, subs):
    wires = list(obj.Shape.Wires)
    closed = [i for i, w in enumerate(wires) if w.isClosed()]
    picked = set(_wire_index(s) for s in subs)
    parents = _containers([wires[i] for i in closed])
    out = []
    for k, i in enumerate(closed):
        parent = parents[k]
        parent_picked = parent is not None and closed[parent] in picked
        if (i in picked) != parent_picked:
            out.append("Wire%d" % (i + 1))
    return out


def _wire_edges(obj, wire_names):
    shape = obj.Shape
    names = []
    for name in wire_names:
        for edge in shape.Wires[_wire_index(name)].Edges:
            for k, other in enumerate(shape.Edges, 1):
                if other.isSame(edge):
                    names.append("Edge%d" % k)
                    break
    return names


def _mm(value):
    value = 0.0 if abs(value) < 5e-4 else float(value)
    return ("%.3f" % value).rstrip("0").rstrip(".")


def _crossing(closed):
    for i in range(len(closed)):
        for j in range(i + 1, len(closed)):
            try:
                if closed[i].distToShape(closed[j])[0] <= 1e-7:
                    return True
            except Exception:
                return True
    return False


def _builds_union(closed):
    try:
        union = Part.Face(closed[0])
        for wire in closed[1:]:
            union = union.fuse(Part.Face(wire))
        bullseye = Part.makeFace(closed, "Part::FaceMakerBullseye")
        faces = bullseye.Faces
        if not faces:
            return False
        fused = faces[0]
        for face in faces[1:]:
            fused = fused.fuse(face)
        return abs(fused.Area - union.Area) <= 1e-5 * max(union.Area, 1.0)
    except Exception:
        return False


def _describe_curve(obj, wire):
    edges = list(getattr(wire, "OrderedEdges", None) or wire.Edges)
    first, last = edges[0], edges[-1]
    back = obj.Placement.inverse()
    a = back.multVec(first.valueAt(first.FirstParameter))
    b = back.multVec(last.valueAt(last.LastParameter))
    kind = "the open curve"
    if len(edges) == 1:
        curve = type(first.Curve).__name__
        kind = {"Line": "the line", "Circle": "the arc", "Ellipse": "the arc"}.get(curve, kind)
    return "%s from (%s, %s) to (%s, %s)" % (kind, _mm(a.x), _mm(a.y), _mm(b.x), _mm(b.y))


def _stray_curve(obj, wire, closed):
    what = _describe_curve(obj, wire)
    meets = 0
    for outline in closed:
        try:
            if wire.distToShape(outline)[0] <= 1e-7:
                meets += len(wire.section(outline).Vertexes)
        except Exception:
            continue
    if meets >= 2:
        return ("%s: %s splits a closed outline into regions, so the sketch has no single profile"
                % (obj.Label, what), "Delete the line or turn it into construction geometry")
    return ("%s has an open curve: %s bounds no region, and a solid extrude takes closed outlines only"
            % (obj.Label, what), "Delete it or turn it into construction geometry")


CROSSING_HINT = "Click inside the regions to extrude instead of picking outlines"
REGIONS_HINT = "Click inside the regions to extrude"


def _wire_problem(obj, subs, wires):
    for name in subs:
        index = _wire_index(name)
        if not 0 <= index < len(wires):
            return ("Profile element %s not found on %s" % (name, obj.Label),
                    "Pick the profile again: %s has %d outlines" % (obj.Label, len(wires)))
        if not wires[index].isClosed():
            return ("%s of %s is open, so it bounds no region" % (name, obj.Label),
                    "Pick a closed outline, or close this one so its ends meet")
    if _crossing([w for w in wires if w.isClosed()]):
        return ("%s has closed outlines that cross each other, so %s bounds no single region"
                % (obj.Label, ", ".join(subs)), CROSSING_HINT)
    return None


def _unsolved_sketch(obj):
    def listed(name):
        try:
            return [int(i) for i in getattr(obj, name)]
        except Exception:
            return []

    def numbers(ids, one, many):
        return one % ids[0] if len(ids) == 1 else many % ", ".join(str(i) for i in ids)

    malformed, conflicting, redundant = (listed("MalformedConstraints"), listed("ConflictingConstraints"),
                                         listed("RedundantConstraints"))
    parts = []
    if malformed:
        parts.append(numbers(malformed, "constraint %d is malformed", "constraints %s are malformed"))
    if conflicting:
        parts.append(numbers(conflicting, "constraint %d conflicts with the others", "constraints %s conflict"))
    if redundant:
        parts.append(numbers(redundant, "constraint %d is redundant", "constraints %s are redundant"))
    if not parts:
        return ("%s is in error, so it has no profile to extrude" % obj.Label,
                "Open %s to see what is wrong with it" % obj.Label)
    if conflicting:
        hint = "Open %s and delete one of the conflicting constraints" % obj.Label
    elif malformed:
        hint = "Open %s and delete the malformed constraints" % obj.Label
    else:
        hint = "Open %s and delete %s" % (obj.Label, numbers(redundant, "constraint %d", "constraints %s"))
    return ("%s cannot be solved: %s, so it has no profile to extrude" % (obj.Label, "; ".join(parts)), hint)


def profile_problem(obj, subs):
    if getattr(obj, "TypeId", "") != SKETCH_TYPE:
        return None
    try:
        state = list(obj.State)
    except Exception:
        state = []
    if "Invalid" in state or "Error" in state:
        return _unsolved_sketch(obj)
    if _seed_subs(obj, subs):
        return regions.seeds_problem(obj, subs, True)
    if subs and not _wire_subs(obj, subs):
        return None
    try:
        shape = obj.Shape
        wires = [] if shape.isNull() else list(shape.Wires)
    except Exception:
        return None
    if subs:
        return _wire_problem(obj, subs, wires)
    if face_projected(obj):
        return drawn_profile(obj).problem
    native = _native_problem(obj, wires)
    if native is None:
        return None
    found = regions.regions(obj)
    if len(found) == 1:
        return None
    if not found:
        return native
    return ("%s: its curves close %d regions" % (native[0], len(found)), REGIONS_HINT)


def _native_problem(obj, wires=None):
    if wires is None:
        shape = obj.Shape
        wires = [] if shape.isNull() else list(shape.Wires)
    closed = [w for w in wires if w.isClosed()]
    opened = [w for w in wires if not w.isClosed()]
    if opened and not closed:
        hint = "Close the outline so its ends meet, or draw it as one closed shape"
        if len(opened) == 1:
            ends = opened[0].OrderedVertexes
            gap = (ends[0].Point - ends[-1].Point).Length if len(ends) > 1 else 0.0
            return ("%s is not closed: the ends of its outline are %s mm apart, so it bounds no region"
                    % (obj.Label, _mm(gap)), hint)
        return ("%s is not closed: its %d open curves do not join into an outline, so they bound no region"
                % (obj.Label, len(opened)), hint)
    if opened:
        return _stray_curve(obj, opened[0], closed)
    if _crossing(closed) and not _builds_union(closed):
        return ("%s has closed outlines that cross each other, so it has no single profile to extrude"
                % obj.Label, CROSSING_HINT)
    return None


def _span_prism(obj, subs, forward, ahead, behind):
    ahead = PRISM_LENGTH if ahead is None else float(ahead)
    behind = PRISM_LENGTH if behind is None else float(behind)
    if ahead + behind <= TOL:
        return None
    solids = []
    for f in profile_face(obj, subs).Faces:
        start = f.copy()
        if abs(behind) > TOL:
            start.translate(forward * -behind)
        solids.append(start.extrude(forward * (ahead + behind)))
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


_HIT_MEMO = [None]
_HIT_STABLE = [False]


class hit_memo(object):
    def __init__(self, store=None, stable=False):
        self.store = store
        self.stable = bool(stable)

    def __enter__(self):
        self.outer = _HIT_MEMO[0]
        self.outer_stable = _HIT_STABLE[0]
        if self.outer is None:
            _HIT_MEMO[0] = self.store if self.store is not None else {}

            _HIT_STABLE[0] = self.stable
        return self

    def __exit__(self, *exc):
        if self.outer is None:
            _HIT_MEMO[0] = None
            _HIT_STABLE[0] = self.outer_stable
        return False


def _hit_key(obj, subs, candidates, reach, span):
    def vec(v):
        return tuple(round(float(x), 12) for x in v) if hasattr(v, "x") else v
    return (id(obj), tuple(vec(s) for s in (subs or ())), None if candidates is None else tuple(id(c) for c in candidates), reach,
            None if span is None else tuple(vec(v) for v in span))


def _shape_id(obj):
    try:
        sh = obj.Shape
        plc = geometry.global_placement(obj)
        return (sh.hashCode(), tuple(round(v, 12) for v in tuple(plc.Base) + tuple(plc.Rotation.Q)))
    except Exception:
        return (id(obj),)


class StillLooking(Exception):
    def __init__(self, bodies, found=()):
        super().__init__("%d bodies still to be looked at" % len(bodies))
        self.bodies, self.found = list(bodies), list(found)


class Elsewhere(object):
    __slots__ = ("cand", "lo", "hi")

    def __init__(self, cand, lo, hi):
        self.cand, self.lo, self.hi = cand, lo, hi


def _slab(face, normal, lo, hi):
    solids = []
    for f in (face.Faces if face.ShapeType == "Compound" else [face]):
        start = f.copy()
        start.translate(normal * lo)
        solids.append(start.extrude(normal * (hi - lo)))
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


def column_rows(face, point, normal, body, lo, hi):
    hit = _slab(face, normal, lo, hi).common(body)
    if hit.Volume <= TOL:
        return []
    rows = []
    for part in (list(hit.Solids) or [hit]):
        near, far = _along_range(part, point, normal)
        rows.append((part, near, far, part.Volume))
    return rows


class ColumnHits(object):
    LENGTH = None
    SURE = 0.1

    def __init__(self, obj, subs):
        self.obj, self.subs = obj, subs
        self.point, self.normal = profile_plane(obj, subs)
        self.face = profile_face(obj, subs)
        self.prism = profile_prism(obj, subs, PRISM_LENGTH)
        self.prism_bounds = material_query.bounds_of(self.prism)
        self.prism_box = App.BoundBox(*self.prism_bounds) if self.prism_bounds else self.prism.BoundBox
        self.pieces = {}
        self.allow = None
        self._roughs = {}
        self._extents = {}
        self._bounds = {}
        self.stats = {"commons": 0, "slabs": 0}
        self._bands = {}
        self._within_memo = {}

    def _key(self, cand):
        if _HIT_STABLE[0]:
            return ("object", id(cand))
        return (id(placed_body(cand)),) + _shape_id(cand)

    def of(self, candidates):
        keys = [self._key(c) for c in candidates]
        todo = [(c, k) for c, k in zip(candidates, keys) if k not in self.pieces]
        if todo and self.allow is not None:
            todo = [(c, k) for c, k in todo if self.extent(c) is not None]
            if len(todo) > self.allow:
                raise StillLooking([c for c, _k in todo])
        for c, k in todo:
            if k not in self.pieces:
                self.pieces[k] = (c, self._cut(c))
                if self.allow is not None:
                    self.allow -= 1
        return [self.pieces[k][1] for k in keys]

    def known(self, cand):
        return self._key(cand) in self.pieces

    def missed(self, cand):
        return self._rough(cand) is None

    def _rough(self, cand):
        key = self._key(cand)
        found = self._roughs.get(key)
        if found is None:
            box = material_query.rough_world_box(cand, margin=0.25)
            if box is None:
                along = (-PRISM_LENGTH, PRISM_LENGTH)
            elif not box.intersect(self.prism_box):
                along = None
                self.pieces.setdefault(key, (cand, []))
            else:
                along = self._along((box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax))
            found = self._roughs[key] = (cand, along)
        return found[1]

    def extent(self, cand):
        key = self._key(cand)
        found = self._extents.get(key)
        if found is None:
            found = self._extents[key] = (cand, self._extent_now(cand))
            if found[1] is None:
                self.pieces.setdefault(key, (cand, []))
        return found[1]

    def _extent_now(self, cand):
        shape = getattr(cand, "Shape", None)
        if shape is None or shape.isNull() or not geometry.has_solid(shape) or self._rough(cand) is None:
            return None
        key = (id(placed_body(cand)), shape.hashCode())
        if key not in self._bounds:
            self._bounds[key] = (shape, material_query.local_bounds(shape))
        world = material_query.world_bounds(cand, shape, self._bounds[key][1])
        if world is None:
            return (-PRISM_LENGTH, PRISM_LENGTH)
        return None if material_query.disjoint(self.prism_bounds, world) else self._along(world)

    def _apart(self, cand, lo, hi):
        if self._key(cand) not in self._extents:
            rough = self._rough(cand)
            if rough is None or rough[0] >= hi or rough[1] <= lo:
                return True
        found = self.extent(cand)
        return found is None or min(found[1], hi) - max(found[0], lo) <= 0.0

    def _span_of(self, cand):
        found = self.extent(cand)
        if found is None:
            return None
        margin = 1.0 + 1e-6 * max(abs(found[0]), abs(found[1]))
        lo, hi = max(found[0] - margin, -PRISM_LENGTH), min(found[1] + margin, PRISM_LENGTH)
        return (lo, hi) if hi - lo > TOL else None

    def _cut(self, cand):
        try:
            span = self._span_of(cand)
            if span is None:
                return []
            self.stats["commons"] += 1

            return column_rows(self.face, self.point, self.normal,
                               geometry.unnamed(material_query.located(cand, cand.Shape)), *span)
        except Exception as exc:
            log("column through %s: %s" % (getattr(cand, "Label", "?"), exc))
            return []

    def _along(self, world):
        from itertools import product
        values = [(App.Vector(x, y, z) - self.point).dot(self.normal)
                  for x, y, z in product((world[0], world[3]), (world[1], world[4]), (world[2], world[5]))]
        return min(values), max(values)

    def job(self, candidates):
        shapes, names, rows = {"profile": self.face}, {}, []
        for cand in candidates:
            shape = cand.Shape
            key = (id(placed_body(cand)), shape.hashCode())
            if key not in names:
                names[key] = "b%d" % len(names)
                shapes[names[key]] = shape
            place = geometry.global_placement(cand).multiply(shape.Placement.inverse())
            lo, hi = self._span_of(cand) or (0.0, 0.0)
            rows.append([names[key], list(place.toMatrix().A), lo, hi])
        return shapes, {"point": list(self.point), "normal": list(self.normal), "bodies": rows}

    def take(self, key, cand, rows):
        self.pieces.setdefault(key, (cand, [(Elsewhere(cand, lo, hi), lo, hi, volume) for lo, hi, volume in rows]))

    def _solid(self, part):
        key = self._key(part.cand)
        rows = self.pieces.get(key, (None, []))[1]
        if not rows or any(isinstance(r[0], Elsewhere) for r in rows):
            rows = self._cut(part.cand)
            self.pieces[key] = (part.cand, rows)
        return min(rows, key=lambda r: abs(r[1] - part.lo) + abs(r[2] - part.hi))[0] if rows else None

    def away(self, cand, exact=False):
        box = self.extent(cand) if exact else self._rough(cand)
        return max(box[0], -box[1], 0.0) if box is not None else float("inf")

    def crossed(self, candidates):
        return [c for c in candidates if self.pieces.get(self._key(c), (None, None))[1]]

    def unasked(self, candidates):
        return [c for c in candidates if not self.known(c) and self._rough(c) is not None]

    def _band(self, lo, hi):
        band = self._bands.get((lo, hi))
        if band is None:
            if len(self._bands) > 16:
                self._bands.clear()
            box = self.face.BoundBox
            half = (box.Center - self.point).Length + box.DiagonalLength + 1.0
            square = Part.makePlane(2.0 * half, 2.0 * half, App.Vector(-half, -half, 0.0))
            square.Placement = App.Placement(self.point, App.Rotation(App.Vector(0, 0, 1), self.normal))
            square.translate(self.normal * lo)
            band = self._bands[(lo, hi)] = square.extrude(self.normal * (hi - lo))
        return band

    def _within(self, part, vol, lo, hi):
        if isinstance(part, Elsewhere):
            part = self._solid(part)
            if part is None:
                return vol
        key = (id(part), lo, hi)
        found = self._within_memo.get(key)
        if found is None:
            if len(self._within_memo) > 1024:
                self._within_memo.clear()
            self.stats["slabs"] += 1
            try:
                found = part.common(self._band(lo, hi)).Volume
            except Exception as exc:
                log("slab of a column piece: %s" % exc)
                found = vol
            self._within_memo[key] = found
        return found

    @staticmethod
    def _split(rows, lo, hi):
        whole, cut = 0.0, []
        for part, plo, phi, vol in rows:
            if min(phi, hi) - max(plo, lo) <= 0.0:
                continue
            if plo >= lo and phi <= hi:
                whole += vol
            else:
                cut.append((part, plo, phi, vol))
        return whole, cut

    def volume_in(self, rows, lo, hi):
        whole, cut = self._split(rows, lo, hi)
        return whole + sum(self._within(part, vol, lo, hi) for part, _plo, _phi, vol in cut)

    def reaches(self, rows, lo, hi):
        total, cut = self._split(rows, lo, hi)
        if total > TOL or any(min(phi, hi) - max(plo, lo) >= self.SURE for _part, plo, phi, _vol in cut):
            return True
        for part, _plo, _phi, vol in cut:
            total += self._within(part, vol, lo, hi)
            if total > TOL:
                return True
        return False

    def holds(self, rows, lo, hi, need):
        whole, cut = self._split(rows, lo, hi)
        if whole + sum(vol for _part, _plo, _phi, vol in cut) < need:
            return False
        if any(max(lo - plo, phi - hi) >= max(self.SURE, 0.01 * (phi - plo)) for _part, plo, phi, _vol in cut):
            return False
        return whole + sum(self._within(part, vol, lo, hi) for part, _plo, _phi, vol in cut) >= need

    def interval(self, forward, ahead, behind):
        along = App.Vector(forward).normalize().dot(self.normal)
        if abs(abs(along) - 1.0) > 1e-9:
            return None
        ahead = PRISM_LENGTH if ahead is None else float(ahead)
        behind = PRISM_LENGTH if behind is None else float(behind)
        return (-behind, ahead) if along > 0 else (-ahead, behind)

    def hit(self, candidates, lo, hi):
        near = [c for c in candidates if self.known(c) or not self._apart(c, lo, hi)]
        if self.allow is not None:
            todo = [c for c in near if not self.known(c)]
            if len(todo) > self.allow:
                raise StillLooking(todo, [c for c in near if self.known(c) and self.reaches(self.of([c])[0], lo, hi)])
        return [c for c, rows in zip(near, self.of(near)) if self.reaches(rows, lo, hi)]

    NEXT = 8

    def _one(self, cand, rest):
        if self.allow is not None and self.allow < 1 and not self.known(cand):
            raise StillLooking([cand] + [c for c in rest if not self.known(c) and c is not cand][:self.NEXT - 1])
        return self.of([cand])[0]

    def far(self, candidates, point, forward):
        import heapq
        along = App.Vector(forward).normalize().dot(self.normal)
        if abs(abs(along) - 1.0) > 1e-9:
            return None, False
        shift = (App.Vector(point) - self.point).dot(self.normal)
        lo, hi = (shift, shift + PRISM_LENGTH) if along > 0 else (shift - PRISM_LENGTH, shift)

        def end(span):
            return (span[1] - shift) if along > 0 else (shift - span[0])
        order = []
        for n, c in enumerate(candidates):
            rough = self._rough(c)
            if rough is not None and end(rough) > 0.0:
                order.append((-end(rough), n, 0, c))
        heapq.heapify(order)
        far = None
        while order:
            reach, n, exact, c = heapq.heappop(order)
            if far is not None and -reach <= far:
                break
            if not exact:
                box = self.extent(c)
                if box is not None and end(box) > 0.0:
                    heapq.heappush(order, (-end(box), n, 1, c))
                continue
            rows = self._one(c, [r[3] for r in sorted(order)])
            if not self.reaches(rows, lo, hi):
                continue
            for _part, plo, phi, _vol in rows:
                if min(phi, hi) - max(plo, lo) <= 0.0:
                    continue
                far = end((plo, phi)) if far is None else max(far, end((plo, phi)))
        return far, True

    def all_in_front(self, candidates, first=None):
        near = []
        for n, c in enumerate(candidates):
            rough = self._rough(c)
            if rough is not None:
                near.append((0 if first is not None and placed_body(c) is first else 1,
                             max(rough[0], -rough[1], 0.0), rough[0] - rough[1], n, c))
        near = [row[-1] for row in sorted(near)]
        front, others = [], []
        for c in near:
            box = self.extent(c)
            if box is not None:
                ahead = box[0] >= -TOL or (box[1] > 0.0 and _side_of(c, self.point, self.normal) > 0)
                (front if ahead else others).append(c)
        if any(self._one(c, others[i + 1:]) for i, c in enumerate(others)):
            return False
        return any(self._one(c, front[i + 1:]) for i, c in enumerate(front))


PRECOMPUTE_HOOK = [None]


class Job(object):
    __slots__ = ("target", "body", "base", "tool", "index")

    def __init__(self, target, body, base, tool, index):
        self.target, self.body, self.base, self.tool, self.index = target, body, base, tool, index


def _precompute_plan(targets, obj, subs, params):
    hook = PRECOMPUTE_HOOK[0]
    if hook is None:
        return {}
    jobs = {}
    try:
        prism = _span_prism(obj, subs, params["forward"], params.get("ahead"), params.get("behind"))
        if prism is None:
            return {}
        for i, t in enumerate(targets):
            body = placed.body_of(t)
            tool = prism.copy()
            if placed.is_placed(t):
                tool.transformShape(t.frame.inverse().toMatrix(), False, False)
            jobs[id(t)] = Job(t, body, geometry.global_shape(body).copy(), tool, i)
        hook.plan(list(jobs.values()))
    except Exception as exc:
        log("precompute plan: %s" % exc)
        return {}
    return jobs


def _precompute_before(job, feature):
    hook = PRECOMPUTE_HOOK[0]
    if hook is None or job is None:
        return
    try:
        hook.before_recompute(job, feature)
    except Exception as exc:
        log("precompute before %s: %s" % (feature.Label, exc))


def alias_targets(store, pairs):
    if store is None:
        return 0
    n = 0
    for entry in list(store.values()):
        column = entry[1] if isinstance(entry, tuple) and len(entry) == 2 else None
        if not isinstance(column, ColumnHits):
            continue
        for old, new in pairs:
            for key in (("object", id(old)), (id(placed_body(old)),) + _shape_id(old)):
                if key in column.pieces:
                    rows = [(Elsewhere(new, lo, hi) if isinstance(part, Elsewhere) else part, lo, hi, volume)
                            for part, lo, hi, volume in column.pieces[key][1]]
                    column.pieces[("object", id(new))] = (new, rows)
                    column.pieces[(id(placed_body(new)),) + _shape_id(new)] = (new, rows)
                    n += 1
                    break
    return n


def placed_body(obj):
    return getattr(obj, "body", None) or obj


def material_along(obj, subs, target, point, forward):
    forward = App.Vector(forward)
    column = _column(obj, subs)
    if column is not None:
        along = forward.normalize().dot(column.normal)
        if abs(abs(along) - 1.0) <= 1e-9:
            shift = (App.Vector(point) - column.point).dot(column.normal)
            return sorted(tuple(sorted(((lo - shift) * along, (hi - shift) * along)))
                          for _part, lo, hi, _vol in column.of([target])[0])
    hit = profile_prism(obj, subs, PRISM_LENGTH).common(material_query.located(target))
    if hit.Volume <= TOL:
        return []
    return sorted(_along_range(part, point, forward) for part in (list(hit.Solids) or [hit]))


def _column(obj, subs):
    memo = _HIT_MEMO[0]
    if memo is None:
        return None

    def vec(v):
        return tuple(round(float(x), 12) for x in v) if hasattr(v, "x") else v
    key = ("column", id(obj), tuple(vec(s) for s in (subs or ()))) + _shape_id(obj)
    entry = memo.get(key)
    if entry is None:
        try:
            entry = memo[key] = (obj, ColumnHits(obj, subs))
        except Exception as exc:
            log("profile column: %s" % exc)
            return None
    return entry[1]


def bodies_hit(obj, subs, candidates=None, reach=None, span=None):
    column = _column(obj, subs)
    if column is not None:
        objects = list(candidates) if candidates is not None else _target_bodies(obj.Document)
        if span is not None:
            interval = column.interval(*span)
        elif reach is None:
            interval = (-PRISM_LENGTH, PRISM_LENGTH)
        else:
            interval = (-max(float(reach), TOL), max(float(reach), TOL))
        if interval is not None:
            if interval[1] - interval[0] <= TOL:
                return []
            return column.hit(objects, *interval)
    memo = _HIT_MEMO[0]
    key = _hit_key(obj, subs, candidates, reach, span) if memo is not None else None
    if key is not None and key in memo:
        return list(memo[key][1])
    doc = obj.Document
    if span is not None:
        prism = _span_prism(obj, subs, *span)
        if prism is None:
            return []
    else:
        prism = profile_prism(obj, subs, PRISM_LENGTH if reach is None else max(float(reach), TOL))
    objects = candidates if candidates is not None else _target_bodies(doc)
    hits = [body for body, _ in material_query.intersections(prism, objects, TOL)]
    if key is not None:
        memo[key] = (candidates, list(hits))
    return hits


def _spots(faces):
    found = []
    for face in faces:
        middle = regions.inner_point(face)
        found.append(middle)
        for share in (0.98,) if len(faces) > 1 else (0.98, 0.7):
            spots = (middle + (p - middle) * share for p in face.OuterWire.discretize(6)[:-1])
            found.extend(p for p in spots if face.isInside(p, 1e-6, True))
    return found


def into_material(profile, target, frame):
    if target.Shape.isNull() or not target.Shape.Solids:
        return False
    _point, forward, ahead, behind = frame
    start = -(behind or 0.0)
    step = min(0.05, ((PRISM_LENGTH if ahead is None else ahead) - start) / 2.0)
    if step <= TOL:
        return False
    spots = [p + forward * start for p in _spots(profile_face(*_profile_parts(profile)).Faces[:3])]
    lines = Part.makeCompound([Part.makeLine(p - forward * step, p + forward * step) for p in spots])
    in_front = at_back = 0.0
    for edge in lines.common(material_query.located(target)).Edges:
        low, high = sorted((v.Point - spots[0]).dot(forward) for v in (edge.Vertexes[0], edge.Vertexes[-1]))
        in_front += max(high, 0.0) - max(low, 0.0)
        at_back += min(high, 0.0) - min(low, 0.0)
    if abs(in_front - at_back) > 0.1 * step:
        return in_front > at_back
    return 2.0 * in_front > len(spots) * step


def _side_of(body, plane_point, normal):
    normal = App.Vector(normal)

    sign = 1
    for v in (normal.x, normal.y, normal.z):
        if abs(v) > 1e-12:
            sign = 1 if v > 0 else -1
            break
    unit = normal * sign
    memo = _HIT_MEMO[0]
    key = None
    if memo is not None:
        key = ("side",) + (id(placed_body(body)),) + _shape_id(body) + (
            tuple(round(float(v), 12) for v in plane_point), tuple(round(float(v), 12) for v in unit))
        if key in memo:
            return memo[key][1] * sign
    side = _side_of_now(body, plane_point, unit)
    if key is not None:
        memo[key] = (body, side)
    return side * sign


def _side_of_now(body, plane_point, normal):
    local = material_query.located(body)
    frame = App.Placement(App.Vector(plane_point), App.Rotation(App.Vector(0, 0, 1), App.Vector(normal)))
    local.Placement = frame.inverse().multiply(local.Placement)
    try:
        box = local.optimalBoundingBox(False, False)
    except Exception:
        box = local.BoundBox
    if box.ZMax <= 1e-6:
        return -1
    if box.ZMin >= -1e-6:
        return 1
    return 0


def _cut_reach(distance, distance2, direction, extent, measurement):
    if extent != "distance":
        return None
    dist = abs(float(distance))
    if direction == "two":
        return max(dist, abs(float(distance2)))
    if direction == "symmetric":
        return dist if measurement == "half" else dist / 2.0
    return dist


def _distance_for(approach, direction, measurement):
    approach = float(approach)
    if direction == "symmetric" and measurement != "half":
        return approach * 2.0
    return approach


CLEAN_COMMAND = "HD_CleanReferences"


def _area_centre(shape):
    faces = shape.Faces
    if not faces:
        return shape.BoundBox.Center
    if len(faces) == 1:
        return faces[0].CenterOfMass
    total, acc = 0.0, App.Vector()
    for f in faces:
        w = f.Area or 1.0
        acc = acc + f.CenterOfMass * w
        total += w
    return acc * (1.0 / total) if total else shape.BoundBox.Center


class ProfileChange(tuple):
    __slots__ = ()

    def __new__(cls, drift, copy_area, area):
        return tuple.__new__(cls, (float(drift), float(copy_area), float(area)))

    @property
    def drift(self):
        return self[0]

    @property
    def copy_area(self):
        return self[1]

    @property
    def area(self):
        return self[2]

    @property
    def area_delta(self):
        return abs(self.copy_area - self.area)

    @property
    def moved(self):
        return self.drift > TOL

    @property
    def reshaped(self):
        return self.area_delta > TOL * max(self.area, 1.0)


def profile_change(obj, subs, prof):
    try:
        if prof is None or prof.obj is obj:
            return ProfileChange(0.0, 0.0, 0.0)
        src = profile_face(obj, subs)
        copy = profile_face(prof.obj, prof.subs)
        return ProfileChange((_area_centre(copy) - _area_centre(src)).Length, copy.Area, src.Area)
    except Exception as exc:
        log("profile_change(%s): %s" % (getattr(obj, "Label", "?"), exc))
        return ProfileChange(0.0, 0.0, 0.0)


def profile_drift(obj, subs, prof):
    return profile_change(obj, subs, prof).drift


def _static_copy_hint(prof, obj, feature=None, moved=True):
    users = []
    try:
        for u in prof.obj.InList:
            if u is feature or context.is_body(u) or u.TypeId == refs.BINDER_TYPE \
                    or not u.TypeId.startswith("PartDesign::"):
                continue
            users.append(u.Label)
    except Exception:
        users = []
    clean = refs.command_menu_text(CLEAN_COMMAND)
    drop = ("run %s" % clean) if clean else "clean the unused references"
    whence = ("from where %s is now" if moved else "from %s as it is now") % obj.Label
    if users:
        return ("A static copy never follows its source: delete %s, %s to drop the copy, then repeat "
                "the cut - the new copy is taken %s." % (", ".join(users), drop, whence))
    return ("A static copy never follows its source: %s to drop the copy, then repeat the cut - the "
            "new copy is taken %s." % (drop, whence))


def _built_from(obj):
    out = set()
    if obj is None:
        return out
    out.add(obj.Name)
    source = obj
    if context.is_body(obj):
        tip = getattr(obj, "Tip", None)
        if tip is None:
            return out
        source = tip
        out.add(tip.Name)
    try:
        out.update(d.Name for d in source.OutListRecursive)
    except Exception:
        pass
    return out


def reference_note(*objects):
    objects = [o for o in objects if o is not None]
    if not objects:
        return ""
    try:
        entries = refs.broken_references(objects[0].Document)
    except Exception as exc:
        log("reference check skipped: %s" % exc)
        return ""
    if not entries:
        return ""
    names = set()
    for o in objects:
        names.update(_built_from(o))
    mine = [entry for entry in entries if entry.binder.Name in names]
    if not mine:
        return ""
    worst = max(mine, key=lambda e: float(e[1]))
    host = refs.host_body(worst.binder)
    clean = refs.command_menu_text(CLEAN_COMMAND)
    where = " in %s" % host.Label if host is not None else ""
    return (" A reference this operation depends on is out of place: %s%s is %.6f mm from the geometry "
            "it names%s." % (worst.binder.Label, where, float(worst[1]),
                             " - %s re-points what it can and names what it cannot" % clean if clean else ""))


def _crosses_box(prism, body_shape):
    bb = mesh_box.geometric_box(body_shape)
    box = Part.makeBox(max(bb.XLength, TOL), max(bb.YLength, TOL), max(bb.ZLength, TOL),
                       App.Vector(bb.XMin, bb.YMin, bb.ZMin))
    return prism.common(box).Volume > TOL


def _material_span(hit, point, forward):
    ds = [(v.Point - point).dot(forward) for v in hit.Vertexes]
    return min(ds), max(ds)


def _cut_diagnosis(in_body, obj, subs, prof, params, feature=None):
    name = in_body.Label
    head = "The profile does not cut %s" % name
    generic = "Check the extrude direction and extent, or remove %s from Objects To Cut" % name
    try:
        note = reference_note(in_body, getattr(prof, "obj", None))
        pobj, psubs = (prof.obj, prof.subs) if prof is not None else (obj, subs)
        change = profile_change(obj, subs, prof)
        if prof is not None and refs.is_static(prof.obj) and change.moved:
            return ("%s: it came through a static copy of %s, and %s has moved %.6f mm since the copy "
                    "was made, so the cut ran where %s used to be.%s"
                    % (head, obj.Label, obj.Label, change.drift, obj.Label, note),
                    _static_copy_hint(prof, obj, feature))
        if prof is not None and refs.is_static(prof.obj) and change.reshaped:
            return ("%s: it came through a static copy of %s, and %s has been edited since the copy "
                    "was made - the copy outlines %.6f mm2 where %s now outlines %.6f mm2 - so the "
                    "cut ran with the old shape.%s"
                    % (head, obj.Label, obj.Label, change.copy_area, obj.Label, change.area, note),
                    _static_copy_hint(prof, obj, feature, moved=False))
        body_shape = geometry.global_shape(in_body)

        point, forward = params["point"], params["forward"]
        prism = profile_prism(pobj, psubs, PRISM_LENGTH)
        hit = prism.common(body_shape)
        if hit.Volume <= TOL:
            gap = prism.distToShape(body_shape)[0]
            if not _crosses_box(prism, body_shape):
                return ("%s: the profile misses it completely - %s is %.6f mm to the side of the "
                        "swept profile.%s" % (head, name, gap, note),
                        "Move the profile over %s, or remove %s from Objects To Cut" % (name, name))
            if gap <= TOL:
                return ("%s: the swept profile only touches the surface of %s and meets no material "
                        "to remove.%s" % (head, name, note),
                        "Move the profile over solid material of %s, or remove %s from Objects To Cut"
                        % (name, name))
            return ("%s: the swept profile passes through a hollow part of %s - the nearest material "
                    "is %.6f mm away.%s" % (head, name, gap, note),
                    "Move the profile over solid material of %s, or remove %s from Objects To Cut"
                    % (name, name))
        near, far = _material_span(hit, point, forward)
        two_sided = params["direction"] in ("two", "symmetric")
        if far <= TOL and not two_sided:
            return ("%s: every bit of %s's material lies on the other side of the profile, up to "
                    "%.6f mm behind it, and the cut runs away from it.%s"
                    % (head, name, -near, note), _away_hint(name, params))
        reach = _cut_reach(params["distance"], params["distance2"], params["direction"],
                           params["extent"], params["measurement"])

        approach = min(abs(near), abs(far)) if two_sided and near * far > 0 else near
        behind = False
        if not two_sided:
            pieces = sorted(_along_range(part, point, forward) for part in (list(hit.Solids) or [hit]))
            behind = any(p[1] <= TOL for p in pieces)
            approach = min((max(p[0], 0.0) for p in pieces if p[1] > TOL), default=approach)
        if reach is not None and approach > reach + TOL:
            raise_it = _raise_hint(approach, params, side2=params["direction"] == "two" and far < 0)
            if behind and params["extent"] == "distance":
                raise_it = "%s to cut behind the profile, or %s" % (_flip_word(params), raise_it[0].lower() + raise_it[1:])
            return ("%s: the cut reaches %.6f mm and %s's material starts %.6f mm along it.%s"
                    % (head, reach, name, approach, note), raise_it)
        return ("%s.%s" % (head, note) if note else head, generic)
    except Exception as exc:
        log("cut diagnosis for %s: %s" % (name, exc))
        return head, generic


def _flip_word(params):
    return "Untick Flip" if params.get("flip") else "Tick Flip"


def _away_hint(name, params):
    if params["extent"] == "to_object":
        return "Remove %s from Objects To Cut, or pick a face on the side of the profile %s is on" % (name, name)
    return "%s, or use Symmetric / Two sides" % _flip_word(params)


def _raise_hint(approach, params, side2=False):
    if side2:
        return "Raise Distance (side 2) above %.3f mm, or set Extent to All" % float(approach)
    value = _distance_for(approach, params["direction"], params["measurement"])
    if float(params["distance"]) < 0:
        return "Lower Distance below -%.3f mm, or set Extent to All" % value
    return "Raise Distance above %.3f mm, or set Extent to All" % value


def _no_target_message(obj, subs, doc, params, frame, bodies=None, operation="cut"):
    memo = _HIT_MEMO[0]
    key = None
    among = context.all_bodies(doc) if bodies is None else bodies
    if memo is not None:
        def vec(v):
            return tuple(round(float(x), 12) for x in v) if hasattr(v, "x") else v
        key = ("no target", id(obj), tuple(vec(s) for s in (subs or ()))) + _shape_id(obj) + (
            doc.Name, tuple(_shape_id(b) for b in among), tuple(vec(v) for v in frame),
            tuple(sorted((k, vec(v)) for k, v in params.items() if k in (
                "distance", "distance2", "direction", "extent", "measurement", "flip"))), operation)
        if key in memo:
            return memo[key][1]
    answer = _no_target_message_now(obj, subs, among, params, frame)
    if operation == "intersect":
        answer = tuple(t.replace("the cut", "the extrude").replace("to cut behind", "to reach behind") for t in answer)
    if key is not None:
        memo[key] = (obj, answer)
    return answer


def _box_gap(a, b):
    return math.sqrt(sum(max(lo1 - hi2, lo2 - hi1, 0.0) ** 2 for lo1, hi1, lo2, hi2 in (
        (a.XMin, a.XMax, b.XMin, b.XMax), (a.YMin, a.YMax, b.YMin, b.YMax), (a.ZMin, a.ZMax, b.ZMin, b.ZMax))))


def _nearest(face, bodies, column):
    near = []
    for n, body in enumerate(bodies):
        shape = getattr(body, "Shape", None)
        if shape is None or shape.isNull() or not geometry.has_solid(shape):
            continue
        box = material_query.rough_world_box(body, margin=0.25)
        near.append((0.0 if box is None else _box_gap(face.BoundBox, box), n, body))
    best = (None, None, False)
    first = None
    for gap, n, body in sorted(near, key=lambda row: row[:2]):
        if best[0] is not None and gap > best[1]:
            break
        rows = column.of([body])[0] if column is not None and gap <= 0.0 else None
        if rows and any(lo <= TOL and hi >= -TOL for _part, lo, hi, _vol in rows):
            d = 0.0
        else:
            d = face.distToShape(material_query.located(body))[0]
        if best[0] is None or d < best[1] or (d == best[1] and n < first):
            best, first = (body, d, rows), n
    if best[0] is None:
        return best
    rows = best[2] if best[2] is not None or column is None else column.of([best[0]])[0]
    return best[0], best[1], bool(rows)


def _no_target_message_now(obj, subs, bodies, params, frame):
    head = "The profile does not cross any body"
    hint = "Move the sketch over a body, or pick Objects To Cut"
    point, forward = frame[0], frame[1]
    reach = _cut_reach(params["distance"], params["distance2"], params["direction"], params["extent"],
                       params["measurement"])
    try:
        best, best_d, hit = _nearest(profile_face(obj, subs), bodies, _column(obj, subs) or ColumnHits(obj, subs))
        if best is None:
            return (head + ": this document holds no body with material in it.",
                    "Extrude with New Body, or draw the profile over a body")

        pieces = material_along(obj, subs, best, point, forward) if hit else []
        reach_note = "" if reach is None else "the cut reaches %.6f mm and " % float(reach)
        if not pieces:
            return ("%s: %sthe nearest body, %s, is %.6f mm to the side of the profile."
                    % (head, reach_note, best.Label, best_d), hint)
        behind = [p for p in pieces if p[1] <= TOL]
        ahead = [p for p in pieces if p[1] > TOL]
        one_sided = params["direction"] == "one"
        if not ahead and one_sided:
            return ("%s: the cut runs away from %s, the nearest body, which lies up to %.6f mm behind the "
                    "profile." % (head, best.Label, max(-p[0] for p in behind)), _away_hint(best.Label, params))
        start = min(max(p[0], 0.0) for p in ahead) if ahead else None
        back = min(max(-p[1], 0.0) for p in behind) if behind else None
        side2 = params["direction"] == "two" and (start is None or (back is not None and back < start))
        if params["direction"] == "symmetric":
            approach = min(v for v in (start, back) if v is not None)
        else:
            approach = back if side2 else start
        if one_sided and behind and params["extent"] == "distance":
            raise_it = _raise_hint(approach, params)
            return ("%s: %s%s's material under the profile lies behind it, from %.6f mm behind the profile, and "
                    "the next material along the cut is %.6f mm from the profile."
                    % (head, reach_note, best.Label, back, approach),
                    "%s to cut behind the profile, or %s" % (_flip_word(params), raise_it[0].lower() + raise_it[1:]))
        return ("%s: %sthe nearest body, %s, is %.6f mm along the cut from the profile."
                % (head, reach_note, best.Label, approach), _raise_hint(approach, params, side2=side2))
    except Exception as exc:
        log("nearest-body note: %s" % exc)
        return head, hint


def bodies_box(bodies):
    steps = bodies_box_steps(bodies)
    while True:
        try:
            next(steps)
        except StopIteration as stop:
            return stop.value


def bodies_box_steps(bodies):
    memo = _HIT_MEMO[0]
    key = None
    if memo is not None and _HIT_STABLE[0]:
        key = ("bodies box", tuple(id(b) for b in bodies))
        if key in memo:
            return memo[key][1]
    box = None
    for b in bodies:
        sh = getattr(b, "Shape", None)
        if sh is None or sh.isNull() or not geometry.has_solid(sh):
            yield None
            continue
        bb = material_query.rough_world_box(b)
        if bb is None:
            yield None
            continue
        box = bb if box is None else box.united(bb)
        yield None
    if key is not None:
        memo[key] = (list(bodies), box)
    return box


def preview_shape(profile, distance=10.0, *, direction="one", distance2=0.0, extent="distance",
                  to_object=None, to_offset=0.0, flip=False, measurement="whole", operation="join",
                  bodies=None, start_offset=0.0, frame=None):
    obj, subs = _profile_parts(profile)
    face = profile_face(obj, subs)
    if frame is None:
        frame = sweep(profile, distance, direction=direction, distance2=distance2,
                      extent=extent, to_object=to_object, to_offset=to_offset, flip=flip,
                      measurement=measurement, operation=operation, bodies=bodies,
                      start_offset=start_offset)
    point, forward, ahead, behind = frame

    def far():
        box = bodies_box(bodies if bodies is not None else context.all_bodies(obj.Document))
        if box is None:
            return PRISM_LENGTH
        return max(box.DiagonalLength, 1.0) + (box.Center - point).Length

    if ahead is None:
        ahead = far()
    if behind is None:
        behind = far()
    if ahead + behind <= TOL:
        return None
    solids = []
    for f in face.Faces:
        start = f.copy()
        if abs(behind) > TOL:
            start.translate(forward * -behind)
        solids.append(start.extrude(forward * (ahead + behind)))
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


def preview_direction(profile, *, operation="join", flip=False, distance=0.0, frame=None, **kwargs):
    if frame is None:
        frame = sweep(profile, distance, operation=operation, flip=flip, **kwargs)
    point, forward, _, _ = frame
    return point, forward


def arrow_base(point, forward, shape):
    if shape is None:
        return point
    total, moment = 0.0, App.Vector()
    try:
        for solid in shape.Solids:
            volume = solid.Volume
            if volume > TOL:
                moment += solid.CenterOfMass * volume
                total += volume
    except Exception as exc:
        log("arrow base: %s" % exc)
        return point
    if total <= TOL:
        return point
    centre = moment * (1.0 / total)
    return centre - forward * (centre - point).dot(forward)


def _target_face(to_object):
    if isinstance(to_object, Part.Shape):
        el = to_object
    else:
        to_obj, to_sub = to_object if isinstance(to_object, (tuple, list)) else (to_object, "")
        norm_obj, norm_subs = refs.normalize(to_obj, [to_sub] if to_sub else [])
        el = geometry.global_shape(norm_obj, norm_subs[0]) if norm_subs else geometry.global_shape(norm_obj)
    normal = None
    if el.ShapeType == "Face" and geometry.is_planar(el):
        normal = geometry.face_plane(el)[1]
    return el, normal


def static_depth(profile, face, to_offset=0.0, start_offset=0.0):
    obj, subs = _profile_parts(profile)
    point, normal = profile_plane(obj, subs)
    _p, toward, ahead, _behind = sweep(profile, 1.0, extent="to_object", to_object=face, to_offset=to_offset,
                                       start_offset=start_offset)
    u0 = float(start_offset or 0.0) * normal.dot(toward)
    depth = (ahead or 0.0) - u0
    if depth <= TOL:
        raise HDError("The face picked for To Object lies on the profile's plane or behind its start",
                      "Pick a face the extrude can run to, or use Distance")
    return depth if toward.dot(normal) > 0 else -depth


def _material_side(obj, subs, point, normal, bodies=None):
    try:
        column = _column(obj, subs)
        if column is not None:
            return 1 if column.all_in_front(bodies if bodies is not None else _target_bodies(obj.Document),
                                            first=context.body_of(obj)) else -1
        crossed = bodies_hit(obj, subs, candidates=bodies)
    except StillLooking:
        raise
    except Exception as exc:
        log("material side: %s" % exc)
        crossed = []
    if crossed and all(_side_of(b, point, normal) > 0 for b in crossed):
        return 1
    return -1


def sweep(profile, distance=10.0, *, direction="one", distance2=0.0, extent="distance", to_object=None,
          to_offset=0.0, flip=False, measurement="whole", operation="join", bodies=None, start_offset=0.0):
    obj, subs = _profile_parts(profile)
    point, normal = profile_plane(obj, subs)
    dist = _number(distance, "Distance")
    start = _number(start_offset or 0.0, "Start offset")
    sign = -1.0 if dist < 0 else 1.0
    along = normal * (-sign if flip else sign)
    dist = abs(dist)
    adds = operation != "cut"
    if extent == "to_object":
        face, face_normal = _target_face(_face_target(to_object, obj, subs))
        centre = face.CenterOfMass
        toward = normal if (centre - point).dot(normal) >= 0 else normal * -1.0
        offset = float(to_offset or 0.0)
        if face_normal is not None:
            ahead = (centre + face_normal * offset - point).dot(toward)
        else:
            ahead = abs((centre - point).dot(toward)) + offset
        return _started(point, toward, ahead, 0.0, start, normal, relative=False)
    if direction == "symmetric":
        if extent == "all":
            if adds:
                return (point, normal, _all_reach(obj, subs, point, normal, bodies) or 0.0,
                        _all_reach(obj, subs, point, normal * -1.0, bodies) or 0.0)
            return point, normal, None, None
        half = dist if measurement == "half" else dist / 2.0
        return _started(point, normal, half, half, start, normal)
    if direction == "two":
        if extent == "all":
            if adds:
                return (point, along, _all_reach(obj, subs, point, along, bodies) or 0.0,
                        _all_reach(obj, subs, point, along * -1.0, bodies) or 0.0)
            return point, along, None, None

        end2 = -_number(distance2, "Distance (side 2)")
        return _started(point, along, max(dist, end2), -min(dist, end2), start, normal)
    if extent == "all":
        forward = normal * float(_material_side(obj, subs, point, normal, bodies))
        forward = forward * -1.0 if flip else forward
        ahead = _all_reach(obj, subs, point, forward, bodies) if adds else None
        return _started(point, forward, ahead, 0.0, start, normal, relative=False)
    return _started(point, along, dist, 0.0, start, normal)


def _started(point, forward, ahead, behind, start, normal, relative=True):
    if abs(start) <= TOL:
        return point, forward, ahead, behind
    u0 = start * normal.dot(forward)
    if relative:
        return (point, forward, None if ahead is None else ahead + u0, None if behind is None else behind - u0)
    return point, forward, ahead, -u0


def _along_range(shape, point, forward):
    local = shape.copy()
    frame = App.Placement(App.Vector(point), App.Rotation(App.Vector(0, 0, 1), App.Vector(forward)))
    local.Placement = frame.inverse().multiply(local.Placement)
    try:
        box = local.optimalBoundingBox(False, False)
    except Exception:
        box = local.BoundBox
    return box.ZMin, box.ZMax


def _has_material(body):
    sh = getattr(body, "Shape", None)
    try:
        return sh is not None and not sh.isNull() and geometry.has_solid(sh)
    except Exception:
        return False


def _all_reach(obj, subs, point, forward, bodies=None):
    cached = _column(obj, subs)
    if cached is not None:
        objects = list(bodies) if bodies is not None else context.all_bodies(obj.Document)
        far, answered = cached.far(objects, point, forward)
        if answered:
            return far if far is not None and far > TOL else None
    column = _span_prism(obj, subs, forward, PRISM_LENGTH, 0.0)
    if column is None:
        return None
    far = None
    objects = bodies if bodies is not None else context.all_bodies(obj.Document)

    def failed(body, exc):
        log("all reach %s: %s" % (getattr(body, "Label", "?"), exc))

    for body, hit in material_query.intersections(column, objects, TOL, on_error=failed):
        try:
            end = _along_range(hit, point, forward)[1]
        except Exception as exc:
            failed(body, exc)
            continue
        far = end if far is None else max(far, end)
    return far if far is not None and far > TOL else None


def _face_target(to_object, obj, subs):
    if to_object is None or isinstance(to_object, Part.Shape):
        return to_object
    to_obj, to_sub = to_object if isinstance(to_object, (tuple, list)) else (to_object, "")
    if isinstance(to_sub, (list, tuple)):
        to_sub = to_sub[0] if to_sub else ""
    if str(to_sub).startswith("Face") or not hasattr(to_obj, "TypeId"):
        return to_object
    target = context.body_of(to_obj) or to_obj
    if not _has_material(target):
        return to_object
    gs = geometry.global_shape(target)
    point, normal = profile_plane(obj, subs)
    toward = normal if (gs.BoundBox.Center - point).dot(normal) >= 0 else normal * -1.0
    column = _span_prism(obj, subs, toward, PRISM_LENGTH, 0.0)
    best = None
    for index, face in enumerate(gs.Faces, 1):
        try:
            common = column.common(face)
            if common.isNull() or common.Area <= TOL:
                continue
            near = _along_range(common, point, toward)[0]
        except Exception:
            continue
        if near < -TOL:
            continue
        if best is None or near < best[0] - TOL:
            best = (near, index)
    if best is None:
        raise HDError("The profile does not reach %s: none of its faces lies in the extrude's way" % target.Label,
                      "Move the profile over %s, or pick one of its faces" % target.Label)
    return (target, "Face%d" % best[1])


def _upto_offset(kind, obj, subs, to_object, to_offset, normal):
    offset = float(to_offset or 0.0)
    if abs(offset) <= TOL:
        return 0.0
    face, face_normal = _target_face(to_object)
    if face_normal is None:
        return offset
    own = normal * (1.0 if kind == "Pad" else -1.0)
    origin = _area_centre(profile_face(obj, subs))
    ray = Part.LineSegment(origin, origin + own * (2.0 * PRISM_LENGTH)).toShape()
    try:
        meets = face.distToShape(ray)[0] <= 1e-6
    except Exception:
        meets = True
    settled = own if meets else own * -1.0
    along = face_normal.dot(settled)
    if abs(along) <= 1e-9:
        return offset
    return offset / along


def _body_display_name(body):
    import re
    comp = context.component_of(body)
    if comp is not None and comp.TypeId == context.PART_TYPE and re.fullmatch(r"Body\d*", body.Label or ""):
        return comp.Label
    return body.Label


def empty_result(feature):
    sh = getattr(feature, "Shape", None)
    if sh is None or sh.isNull():
        return False
    try:
        return not geometry.has_solid(sh)
    except Exception:
        return False


def _kernel_failure(in_body, feature, kind, exc):
    try:
        if not empty_result(feature) or kind not in ("Pocket", "Groove"):
            return exc
        return _Consumed("%s removes every bit of %s: nothing of the body would be left.%s"
                       % (feature.Label, in_body.Label, reference_note(in_body)),
                       "Make the profile smaller or the cut shorter, or delete %s instead of "
                       "cutting it away" % in_body.Label)
    except Exception as diag:
        log("empty-result diagnosis for %s: %s" % (getattr(in_body, "Label", "?"), diag))
        return exc


def _sketch_owner(obj):
    support = getattr(obj, "AttachmentSupport", None)
    return context.body_of(support[0][0] if support else obj)


def _reversed_for(kind, params, normal):
    if params["direction"] == "symmetric" or params["extent"] == "to_object":
        return False
    along_normal = params["forward"].dot(normal) > 0
    return (not along_normal) if kind == "Pad" else along_normal


def _apply_extents(feature, params, resolved_to, reversed_, offset):
    is_pocket = feature.TypeId == "PartDesign::Pocket"
    direction, extent = params["direction"], params["extent"]
    feature.SideType = {"one": "One side", "two": "Two sides", "symmetric": "Symmetric"}[direction]
    dist = abs(float(params["distance"]))
    if extent == "distance":
        feature.Type = "Length"
        feature.Length = dist * 2.0 if (direction == "symmetric" and params["measurement"] == "half") else dist
        if direction == "two":
            feature.Type2 = "Length"
            feature.Length2 = float(params["distance2"])
    elif extent == "all":
        feature.Type = "ThroughAll" if is_pocket else "UpToLast"
        if direction == "two":
            feature.Type2 = "ThroughAll" if is_pocket else "UpToLast"
        elif direction == "symmetric" and is_pocket and not params["taper"]:
            feature.SideType, feature.Type2 = "Two sides", "ThroughAll"
    elif extent == "to_object":
        feature.Type = "UpToFace"
        feature.UpToFace = resolved_to.as_link()
        if offset:
            feature.Offset = float(offset)
    if params["taper"]:
        feature.TaperAngle = float(params["taper"])
    feature.Reversed = bool(reversed_)


def _new_feature(body, kind, label, before=None):
    if before is None:
        from hybriddesign.ops import broken
        broken.require(body, {"Pad": "Join", "Pocket": "Cut", "Groove": "Cut"}.get(kind, "Revolve"))
    f = context.new_feature(body, "PartDesign::%s" % kind, kind, before)
    f.Label = label
    return f


def _number(value, what):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise HDError("%s must be a number, not %r" % (what, value), "Type a number")
    if math.isnan(number) or math.isinf(number):
        raise HDError("%s must be a finite number, not %r" % (what, value), "Type a number")
    return number


def _refuse_zero_length(distance, distance2, direction, extent):
    if extent != "distance":
        return
    dist = abs(float(distance))
    zero = HDError("Distance is zero, so the extrude builds nothing", "Type a distance")
    if direction != "two":
        if dist <= TOL:
            raise zero
        return
    end2 = -float(distance2)
    if dist <= TOL and abs(end2) <= TOL:
        raise zero
    if max(dist, end2) - min(dist, end2) <= TOL:
        raise HDError("The two sides end at the same place, so the extrude builds nothing",
                      "Change Distance or Distance (side 2)")


def _object_names(*docs):
    return dict((d.Name, set(o.Name for o in d.Objects)) for d in docs if d is not None)


_DEBRIS_TYPES = (context.BODY_TYPE, context.PART_TYPE, "App::Origin", "App::Line", "App::Plane", "App::Point")


def _discard_new(before, active=None):
    for doc_name, names in before.items():
        try:
            doc = App.getDocument(doc_name)
        except Exception:
            continue
        doomed = [o.Name for o in doc.Objects
                  if o.Name not in names and (o.TypeId in _DEBRIS_TYPES or refs.is_auto_reference(o)
                                              or regions.is_region_profile(o))]
        for obj_name in reversed(doomed):
            try:
                if doc.getObject(obj_name) is not None:
                    doc.removeObject(obj_name)
            except Exception as exc:
                log("could not remove %s: %s" % (obj_name, exc))
        try:
            doc.recompute()
        except Exception:
            pass
    if active is not None:
        try:
            context.set_active_body(active)
        except Exception:
            pass


def _resolve_profile(in_body, obj, subs, profile_object=None):
    if profile_object is not None:
        return refs.resolve(in_body, profile_object, [], make_face=True)
    if not subs and face_projected(obj):
        drawn = drawn_profile(obj)
        if not drawn.edges:
            raise HDError(*(drawn.problem or ("%s has no closed region" % obj.Label,
                                              "Close the sketch outline or pick faces")))
        if context.is_inside(in_body, obj):
            return refs.Resolved(obj, list(drawn.edges))
        ref = refs.resolve(in_body, obj, list(drawn.edges), make_face=True)
        return refs.Resolved(ref.obj, [], ref.binder, ref.created)
    if _wire_subs(obj, subs):
        regions = region_wires(obj, subs)
        if context.is_inside(in_body, obj):
            return refs.Resolved(obj, regions)
        ref = refs.resolve(in_body, obj, _wire_edges(obj, regions), make_face=True)
        return refs.Resolved(ref.obj, [], ref.binder, ref.created)
    return refs.resolve(in_body, obj, subs, make_face=True if not subs else None)


def _adds_nothing(feature):
    try:
        sub = feature.AddSubShape
        return sub.isNull() or sub.Volume <= TOL
    except Exception:
        return False


GRAZE_SHARE = 1e-6


class _Consumed(HDError):
    pass


class _Skipped(HDError):
    pass


class _Grazed(HDError):
    def __init__(self, body, label, volume, body_volume):
        HDError.__init__(self, "The profile does not cut %s: it only grazes it - %.6f mm3 of its %.6f mm3 lie in the "
                               "cut's way, and FreeCAD's kernel removes none of it" % (body.Label, volume, body_volume),
                         "Move the profile onto %s, or remove %s from Objects To Cut" % (body.Label, body.Label))
        self.body, self.label, self.volume, self.body_volume = body, label, volume, body_volume


def _grazed_volume(in_body, obj, subs, params, body_volume, base_shape=None):
    try:
        frame = (params["forward"], params.get("ahead"), params.get("behind"))
        prism = _span_prism(obj, subs, *frame)
        if prism is None:
            return None
        if base_shape is not None and not base_shape.isNull():
            world = base_shape.copy(False)
            world.Placement = geometry.global_placement(in_body)
        else:
            world = geometry.global_shape(in_body)
        volume = prism.common(world).Volume
    except Exception as exc:
        log("graze test %s: %s" % (in_body.Label, exc))
        return None
    if TOL < volume <= GRAZE_SHARE * max(float(body_volume), 0.0):
        return volume
    return None


class _Prepared(object):
    __slots__ = ("f", "doc", "in_body", "kind", "obj", "subs", "params", "base_volume", "base_shape", "prof",
                 "ref", "only")

    def __init__(self, **kw):
        self.ref = None
        self.only = False
        for k, v in kw.items():
            setattr(self, k, v)


def _build(in_body, kind, obj, subs, label, params, is_primary):
    return _finish_now(_prepare(in_body, kind, obj, subs, label, params, is_primary))


def _prepare(in_body, kind, obj, subs, label, params, is_primary):
    doc = in_body.Document

    from hybriddesign.ops import external as _external
    _external.exact_base(in_body)
    prof = _resolve_profile(in_body, obj, subs, params.get("profile_object"))
    resolved_to = None
    if params["extent"] == "to_object":
        to_obj, to_sub = params["to_object"] if isinstance(params["to_object"], (tuple, list)) else (params["to_object"], "")
        resolved_to = refs.resolve(in_body, to_obj, [to_sub] if to_sub else [])
        off = _misplaced_target(resolved_to, to_obj, to_sub)
        if off is not None:
            params = _span_of_to_object(params)
            resolved_to = None
    base_shape = in_body.Shape if (in_body.Shape and not in_body.Shape.isNull()) else None
    base_volume = _shape_volume(base_shape, params.get("volume_memo")) if base_shape is not None else 0.0
    f = _new_feature(in_body, kind, label if is_primary else "%s in %s" % (label, _body_display_name(in_body)),
                     params.get("before"))

    try:
        f.Profile = prof.as_link() if prof.subs else prof.obj

        normal = feature_normal(prof, obj, subs)
        offset = (_upto_offset(kind, obj, subs, params["to_object"], params["to_offset"], normal)
                  if params["extent"] == "to_object" else 0.0)
        if not _span_extents(f, kind, params, resolved_to, normal, offset, in_body):
            _apply_extents(f, params, resolved_to, _reversed_for(kind, params, normal), offset)
        _remember_early(f, params)

        from hybriddesign.ops import face_follow
        face_follow.remember(f)
    except Exception:
        context.remove_feature(f)
        raise
    prep = _Prepared(f=f, doc=doc, in_body=in_body, kind=kind, obj=obj, subs=subs, params=params,
                     base_volume=base_volume, base_shape=base_shape, prof=prof)
    if params.get("before") is not None:
        prep.only = True
    return prep


def _finish_now(prep):
    return progress.run_steps(_finish(prep))


def _finish(prep):
    f, doc, in_body, kind, obj, subs, params = prep.f, prep.doc, prep.in_body, prep.kind, prep.obj, prep.subs, prep.params
    base_volume, base_shape, prof = prep.base_volume, prep.base_shape, prep.prof
    try:
        _precompute_before(params.get("precompute_job"), f)
        try:
            if params.get("before") is not None:
                yield from retry.run_steps(doc, f, objects=lambda: (f.recompute(True), in_body.recompute()))
            elif prep.only:
                yield from retry.run_steps(doc, f, objects=[f, in_body])
            else:
                retry.run(doc, f, objects=None)
        except HDError as exc:
            if isinstance(exc, progress.Cancelled):
                raise
            raise _kernel_failure(in_body, f, kind, exc)
        retry.check_single_solid(f, separates=f.TypeId in SEPARATED_TYPES)
        if kind == "Pad" and _adds_nothing(f):
            raise HDError("%s builds no material: the profile of %s encloses no area it can sweep"
                          % (f.Label, obj.Label), "Redraw the profile as closed outlines that do not cross each other")
        if kind == "Pocket" and f.Shape.Volume > base_volume - TOL:
            grazed = _grazed_volume(in_body, obj, subs, params, base_volume, base_shape)
            if grazed is not None:
                raise _Grazed(in_body, f.Label, grazed, base_volume)
            raise HDError(*_cut_diagnosis(in_body, obj, subs, prof, params, feature=f))
        if prep.only:
            yield progress.Pause("checked")
    except Exception:
        context.remove_feature(f)
        raise
    context.reveal(f)
    return f


def _reverse_along(kind, forward, normal):
    along_normal = forward.dot(normal) > 0
    return (not along_normal) if kind == "Pad" else along_normal


def _reaches_own_far_side(in_body, params):
    if not _has_material(in_body) or params.get("ahead") is None:
        return False
    obj, subs = params["profile_parts"]
    own = _all_reach(obj, subs, params["point"], params["forward"], [in_body])
    return own is not None and own >= float(params["ahead"]) - 1e-6


def _span_extents(feature, kind, params, resolved_to, normal, offset, in_body):
    start = float(params.get("start_offset") or 0.0)
    extent, direction = params["extent"], params["direction"]
    pad_all = extent == "all" and kind == "Pad"
    if abs(start) <= TOL and not pad_all:
        return False
    forward = App.Vector(params["forward"])
    ahead, behind = params.get("ahead"), params.get("behind")
    if pad_all and abs(start) <= TOL and direction == "one":
        feature.SideType = "One side"
        if _reaches_own_far_side(in_body, params):
            feature.Type = "UpToLast"
        else:
            feature.Type = "Length"
            feature.Length = float(ahead)
        feature.Reversed = _reverse_along(kind, forward, normal)
    else:
        feature.SideType = "Two sides"
        if extent == "to_object":
            feature.Type = "UpToFace"
            feature.UpToFace = resolved_to.as_link()
            if offset:
                feature.Offset = float(offset)
            feature.Type2 = "Length"
            feature.Length2 = float(behind or 0.0)
            feature.Reversed = False
        elif extent == "all" and kind != "Pad":
            feature.Type = "ThroughAll"
            feature.Type2 = "Length"
            feature.Length2 = float(behind or 0.0)
            feature.Reversed = _reverse_along(kind, forward, normal)
        else:
            ahead, behind = float(ahead or 0.0), float(behind or 0.0)
            if ahead <= TOL:
                forward, ahead, behind = forward * -1.0, behind, ahead
            feature.Type = "Length"
            feature.Length = ahead
            feature.Type2 = "Length"
            feature.Length2 = behind
            feature.Reversed = _reverse_along(kind, forward, normal)
    if params["taper"]:
        feature.TaperAngle = float(params["taper"])
    return True


NOTHING_IN_THE_WAY = "Extent All has nothing to extrude through: no body lies in the way of the profile of %s"


def _nothing_in_the_way(obj, direction):
    hint = ("Choose another Extent Type, or tick Flip to run toward a body" if direction == "one"
            else "Choose another Extent Type, or draw the profile in line with a body")
    return HDError(NOTHING_IN_THE_WAY % obj.Label, hint)


def _bodies_touched(doc, shape, near=None):
    over, touch = [], []
    if shape is None:
        return over
    home = context.component_of(near) if near is not None else None
    for body in _target_bodies(doc):
        if not _has_material(body):
            continue
        if near is not None and context.component_of(body) is not home:
            continue
        try:
            gs = geometry.global_shape(body)
            if shape.distToShape(gs)[0] > 1e-6:
                continue
            (over if shape.common(gs).Volume > TOL else touch).append(body)
        except Exception as exc:
            log("touch test %s: %s" % (body.Label, exc))
    return over + touch


def _absorbed(body):
    from hybriddesign.ops import absorbed
    return absorbed.absorbed_into(body) is not None


def _target_bodies(doc):
    from hybriddesign.ops import absorbed
    return absorbed.target_bodies(doc)


def fed_bodies(bodies):
    bodies = [b for b in bodies if b is not None]
    if len(bodies) < 2:
        return {}
    keys = dict(((b.Document.Name, b.Name), b) for b in bodies)
    out = {}
    for a in bodies:
        for key in _bodies_read(a, keys):
            if key != (a.Document.Name, a.Name) and key not in out:
                out[key] = a
    return out


_PLACING = frozenset(("_Body", "Group", "Tip", "Origin", "Context", "ExpressionEngine", "Exports"))


def _bodies_read(a, keys):
    try:
        objects = [a] + list(a.OutListRecursive)
    except Exception:
        return set()
    found = set()
    for o in objects:
        try:
            props = o.PropertiesList
        except Exception:
            continue
        for prop in props:
            if prop in _PLACING:
                continue
            try:
                kind = o.getTypeIdOfProperty(prop)
            except Exception:
                continue
            if "Link" not in kind:
                continue
            try:
                value = getattr(o, prop)
            except Exception:
                continue
            for target, subs in _linked_subs(value):
                try:
                    key = (target.Document.Name, target.Name)
                except Exception:
                    continue
                if key in keys and not (subs and all(_into_a_feature(target, sub) for sub in subs)):
                    found.add(key)
    return found


def _linked_subs(value):
    if value is None:
        return []
    if hasattr(value, "TypeId"):
        return [(value, None)]
    if isinstance(value, tuple) and value and hasattr(value[0], "TypeId"):
        subs = value[1] if len(value) > 1 else None
        if isinstance(subs, str):
            subs = [subs]
        return [(value[0], [s for s in (subs or []) if isinstance(s, str)] or None)]
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            out.extend(_linked_subs(item))
        return out
    return []


def _into_a_feature(body, sub):
    head = sub.split(".", 1)[0] if "." in sub else ""
    if not head:
        return False
    try:
        child = body.Document.getObject(head)
    except Exception:
        return False
    if child is None:
        return False
    if child is getattr(body, "Origin", None):
        return True
    try:
        return child.getParentGeoFeatureGroup() is body
    except Exception:
        return False


def _linked(value):
    if value is None:
        return []
    if hasattr(value, "TypeId"):
        return [value]
    if isinstance(value, tuple) and value and hasattr(value[0], "TypeId"):
        return [value[0]]
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            out.extend(_linked(item))
        return out
    return []


def _meets_face_to_face(prism, shape):
    try:
        fused = prism.fuse(shape)
        return len(fused.Solids) < len(prism.Solids) + len(shape.Solids)
    except Exception as exc:
        log("join contact test: %s" % exc)
        return False


def _shown_by_links(body):
    from hybriddesign.ops import solids
    try:
        return bool(solids.links_showing(body, solids.documents_showing(body)))
    except Exception as exc:
        log("join participant %s: links not read (%s)" % (body.Label, exc))
        return True


def join_participants(prism, target, candidates=None):
    if prism is None or target is None:
        return []
    home = context.component_of(target)
    doc = target.Document
    box = prism.BoundBox
    box.enlarge(1e-6)
    over, touch = [], []
    from hybriddesign.ops import absorbed
    gone = absorbed.absorbed_map(doc)
    for body in (candidates if candidates is not None else _target_bodies(doc)):
        if body is target or getattr(body, "Document", None) is not doc or not context.is_body(body):
            continue
        if context.component_of(body) is not home or not _has_material(body) or body.Name in gone:
            continue
        if _shown_by_links(body):
            continue

        try:
            gs = geometry.global_shape(body)
            if not box.intersect(gs.BoundBox):
                continue
            if prism.distToShape(gs)[0] > 1e-6:
                continue
            if prism.common(gs).Volume > TOL:
                over.append(body)
            elif _meets_face_to_face(prism, gs):
                touch.append(body)
        except Exception as exc:
            log("join participant test %s: %s" % (body.Label, exc))
    return over + touch


def join_target(obj, subs, body, frame, doc):
    target = context.body_of(body) if body is not None else None
    if target is None:
        owner = _sketch_owner(obj)
        if owner is not None and not _has_material(owner):
            near = _bodies_touched(doc, _span_prism(obj, subs, frame[1], frame[2], frame[3]), owner)
            target = near[0] if near else owner
        else:
            target = owner
    if target is None:
        hits = bodies_hit(obj, subs)
        target = hits[0] if hits else None
    if target is None:
        target = context.active_body(doc)
    return target


def _join_mates(obj, subs, frame, target, join_with=None, among=None):
    if join_with is not None:
        home = context.component_of(target)
        out = []
        for b in join_with:
            b = context.body_of(b)
            if b is None or b is target or any(b is o for o in out):
                continue
            if b.Document is not target.Document or context.component_of(b) is not home:
                raise HDError("%s is in another component than %s: a Join stays inside its component"
                              % (b.Label, target.Label), "Untick %s, or use Combine" % b.Label)
            out.append(b)
        return out
    candidates = None if among is None else [b for b in _target_bodies(target.Document) if b.Name in among]
    return join_participants(_span_prism(obj, subs, frame[1], frame[2], frame[3]), target, candidates)


def _plural(n, one, many):
    return "%d %s" % (n, one if n == 1 else many)


def scale_note(operation, bodies, files=1, independent=None, gone=None, target=None):
    if operation == "join":
        if not bodies:
            return ""
        return "Joins %s into %s" % (_plural(bodies, "body", "bodies"), target) if target else \
            "Joins %s" % _plural(bodies, "body", "bodies")
    if operation not in ("cut", "intersect") or not bodies:
        return ""
    parts = ["%s %s in %s" % ("Cuts" if operation == "cut" else "Intersects", _plural(bodies, "body", "bodies"),
                              _plural(max(int(files), 1), "file", "files"))]
    if independent:
        parts.append("%s get%s copies of %s own (Make Independent)"
                     % (_plural(independent, "part", "parts"), "s" if independent == 1 else "",
                        "its" if independent == 1 else "their"))
    if gone:
        parts.append("%s %s cut away whole" % (_plural(gone, "body", "bodies"), "is" if gone == 1 else "are"))
    return "; ".join(parts)


def _join_into(target, mates, label):
    from hybriddesign.ops import combine
    bo = combine.combine(target, list(mates), operation="join", name="%s Join" % label)
    held = list(getattr(bo, "Group", None) or [])
    for m in mates:
        if any(m is h for h in held):
            continue
        try:
            if bool(getattr(m, "Visibility", False)):
                m.Visibility = False
        except Exception as exc:
            log("joined body %s not hidden: %s" % (m.Label, exc))
    log("join %s: %s merged into %s" % (label, ", ".join(m.Label for m in mates), target.Label))
    return bo


SEPARATED_TYPES = ("PartDesign::Pad", "PartDesign::Pocket", "PartDesign::Revolution", "PartDesign::Groove")


def pieces_of(features):
    from hybriddesign.ops import solids
    out = []
    for feature in features:
        if feature.TypeId not in SEPARATED_TYPES:
            continue
        body = context.body_of(feature)
        if body is None or body.Tip is not feature:
            continue
        try:
            if len(solids.solids_of(feature.Shape)) > 1:
                out.append(feature)
        except Exception:
            continue
    return out


def separate_one(feature):
    return progress.run_steps(separate_one_steps(feature))


def separate_one_steps(feature):
    try:
        if not feature.isAttachedToDocument():
            return []
    except Exception:
        return []
    return (yield from _separate_steps([feature]))


def _separate(features):
    return progress.run_steps(_separate_steps(features))


def _separate_steps(features):
    try:
        from hybriddesign.ops import solids
    except ImportError as exc:
        log("separate bodies skipped: %s" % exc)
        return []
    separate = getattr(solids, "separate_solids", None)
    if separate is None:
        log("separate bodies skipped: ops.solids has no separate_solids")
        return []
    made = []
    for feature in features:
        if feature.TypeId not in SEPARATED_TYPES:
            continue
        body = context.body_of(feature)
        if body is None or body.Tip is not feature:
            continue
        if len(solids.solids_of(feature.Shape)) > 1:
            made.extend((yield from solids.separate_steps(
                body, inside=feature.TypeId == "PartDesign::Pocket")).bodies)
    return made


def _roll_back(features):
    for done in reversed(features):
        try:
            if not done.isAttachedToDocument():
                continue
            done_body = context.body_of(done)
            context.remove_feature(done)
        except Exception as exc:
            log("roll back: %s" % exc)
            continue
        if done_body is not None:
            try:
                refs.clean(done_body)
            except Exception:
                pass


def _show_tips(features):
    if not App.GuiUp:
        return
    for f in features:
        body = context.body_of(f)
        tip = getattr(body, "Tip", None) if body is not None else None
        shown = tip if tip is not None else f
        try:
            if f is not shown and f.ViewObject.Visibility:
                f.ViewObject.Visibility = False
            shown.ViewObject.Visibility = True
        except Exception:
            pass


def _tool_body(target, label):
    return _body_beside(target, "Tool of %s" % label)


def _body_beside(body, name=None):
    parent = context.parent_container(body)
    if context.is_container(parent):
        return context.new_body(body.Document, component=parent, name=name)
    return context.new_body_beside(body, name)


def _intersect_with(target, tool, label, is_primary, before=None):
    from hybriddesign.ops import combine
    bo = combine.combine(target, [tool], operation="intersect", before=before,
                         name=label if is_primary else "%s in %s" % (label, _body_display_name(target)))
    if App.GuiUp and tool.getParentGeoFeatureGroup() is not bo:
        try:
            tool.ViewObject.Visibility = False
        except Exception:
            pass
    return bo


def _placed_source(obj, subs, params):
    if params.get("profile_object") is not None:
        return params["profile_object"], [], True
    if _wire_subs(obj, subs):
        return obj, _wire_edges(obj, region_wires(obj, subs)), True
    if not subs and face_projected(obj) and drawn_profile(obj).edges:
        return obj, list(drawn_profile(obj).edges), True
    return obj, subs, True if not subs else None


def _span_of_to_object(params):
    out = dict(params)
    ahead = float(params.get("ahead") or 0.0)
    behind = float(params.get("behind") or 0.0)
    out.update(extent="distance", direction="two", distance=ahead, distance2=behind, start_offset=0.0,
               measurement="whole")
    return out


TARGET_REF_TOL = 1e-6


def _misplaced_target(resolved, to_obj, to_sub):
    binder = getattr(resolved, "binder", None)
    if binder is None or not str(to_sub or "").startswith("Face"):
        return None
    try:
        err = refs.reference_error(binder)
    except Exception as exc:
        log("To Object reference %s not measured: %s" % (binder.Name, exc))
        return None
    if err is None or err <= TARGET_REF_TOL:
        return None
    body = context.body_of(binder) or binder.Document
    what = "%s of %s" % (to_sub, to_obj.Label) if to_sub else to_obj.Label
    if resolved.created:
        try:
            binder.Document.removeObject(binder.Name)
        except Exception as exc:
            warn("the automatic reference %s made for %s could not be removed: %s" % (binder.Name, what, exc))
    App.Console.PrintMessage(
        "[HD] To Object: the reference to %s that %s would follow stands %.6f mm off the face, so the extrude goes "
        "to where the face is now - a fixed depth that won't follow it\n" % (what, getattr(body, "Label", "?"), err))
    return err


def _shape_volume(shape, memo=None):
    if memo is None:
        return shape.Volume
    key = shape.hashCode()
    for known, volume in memo.get(key, ()):
        if known.isEqual(shape):
            return volume
    volume = shape.Volume
    memo.setdefault(key, []).append((shape, volume))
    return volume


def swallowed(obj, subs, target, params, rel=1e-9):
    try:
        volume = float(_shape_volume(target.Shape, params.get("volume_memo")))
    except Exception:
        return False
    if volume <= TOL:
        return False
    span = (params["forward"], params.get("ahead"), params.get("behind"))
    column = _column(obj, subs)
    if column is not None:
        interval = column.interval(*span)
        if interval is not None:
            rows = column.of([target])[0]
            return column.holds(rows, interval[0], interval[1], volume * (1.0 - rel) - TOL)
    try:
        prism = _span_prism(obj, subs, *span)
        if prism is None:
            return False
        return prism.common(material_query.located(target)).Volume >= volume * (1.0 - rel) - TOL
    except Exception as exc:
        log("swallow test %s: %s" % (getattr(target, "Label", "?"), exc))
        return False


def _empty_body(body):
    from hybriddesign.ops import remove
    return remove.empty(body)


def _build_placed(target, obj, subs, label, params, is_primary, kind="Pocket"):
    return _finish_placed_now(_prepare_placed(target, obj, subs, label, params, is_primary, kind))


def _prepare_placed(target, obj, subs, label, params, is_primary, kind="Pocket"):
    body = target.body
    to_target = target.frame.inverse()
    src, src_subs, make_face = _placed_source(obj, subs, params)
    ref = refs.resolve_placed(body, src, src_subs, frame=to_target, make_face=make_face)
    local = dict(params)
    local["point"] = to_target.multVec(App.Vector(params["point"]))
    local["forward"] = to_target.Rotation.multVec(App.Vector(params["forward"]))
    local["profile_parts"] = (ref.obj, [])
    local["profile_object"] = None
    if local["extent"] == "to_object":
        local = _span_of_to_object(local)
    try:
        prep = _prepare(body, kind, ref.obj, [], label, local, is_primary)
    except Exception:
        _drop_ref(body, ref)
        raise
    prep.ref = ref
    return prep


def _finish_placed_now(prep):
    return progress.run_steps(_finish_placed(prep))


def _finish_placed(prep):
    try:
        return (yield from _finish(prep))
    except Exception:
        _drop_ref(prep.in_body, prep.ref)
        raise


def _drop_ref(body, ref):
    if ref is not None and ref.created:
        try:
            body.Document.removeObject(ref.obj.Name)
        except Exception:
            pass


class Planned(object):
    def __init__(self, bodies, targets=None):
        self.bodies = list(bodies)
        self.targets = list(targets) if targets is not None else list(bodies)


def _recompute_inputs(feature):
    try:
        todo = [o for o in feature.OutList
                if o.Document is feature.Document and ("Touched" in o.State or "Invalid" in o.State)]
        if todo:
            feature.Document.recompute(todo)
    except Exception as exc:
        log("inputs of %s not computed first: %s" % (feature.Label, exc))


class Prepared(object):
    def __init__(self, features):
        self.features = list(features)


class Built(object):
    def __init__(self, body, feature=None, skipped=None):
        self.body, self.feature, self.skipped = body, feature, skipped


def run_job(job):
    try:
        while True:
            next(job)
    except StopIteration as stop:
        return stop.value


def extrude(profile, distance=10.0, **kwargs):
    return run_job(extrude_job(profile, distance, **kwargs))


def extrude_job(profile, distance=10.0, *, body=None, direction="one", distance2=0.0, extent="distance",
                to_object=None, to_offset=0.0, taper=0.0, operation="join", objects_to_cut=None, flip=False,
                measurement="whole", name=None, start_offset=0.0, defer_pieces=None, prepare_all=False,
                join_with=None, join_among=None, place=None, before=None, beside=None, into=None):
    if operation not in OPERATIONS:
        raise HDError("operation must be one of %s" % (OPERATIONS,))
    if direction not in DIRECTIONS:
        raise HDError("direction must be one of %s" % (DIRECTIONS,))
    if extent not in EXTENTS:
        raise HDError("extent must be one of %s" % (EXTENTS,))
    if extent == "to_object" and to_object is None:
        raise HDError("extent='to_object' needs to_object=(object, 'FaceN') or a body")
    if measurement not in ("whole", "half"):
        raise HDError("measurement must be 'whole' or 'half'")
    _number(distance, "Distance")
    if direction == "two":
        _number(distance2, "Distance (side 2)")
    if taper:
        _number(taper, "Taper angle")
    if to_offset:
        _number(to_offset, "Offset")
    start_offset = _number(start_offset or 0.0, "Start offset")
    if abs(start_offset) > TOL and taper and abs(float(taper)) > TOL:
        raise HDError("Taper Angle with a start offset is not available",
                      "Set Taper Angle to 0, or start at the profile plane")
    obj, subs = _profile_parts(profile)
    problem = profile_problem(obj, subs)
    if problem:
        raise HDError(*problem)
    _refuse_zero_length(distance, distance2, direction, extent)
    fixed_from = ""
    if extent == "to_object":
        to_object = _face_target(to_object, obj, subs)
        if isinstance(to_object, Part.Shape):
            fixed_from = "To Object"

            distance = static_depth(profile, to_object, to_offset=to_offset, start_offset=start_offset)
            extent, direction, flip, to_object, to_offset, distance2 = "distance", "one", False, None, 0.0, 0.0
    doc = obj.Document
    params = dict(distance=distance, direction=direction, distance2=distance2, extent=extent, to_object=to_object,
                  taper=taper, flip=flip, measurement=measurement, to_offset=to_offset, start_offset=start_offset,
                  profile_parts=(obj, subs), profile_object=None, volume_memo={})

    remembered = dict(distance=distance, direction=direction, distance2=distance2, extent=extent,
                      to_object=to_object, to_offset=to_offset, taper=taper, operation=operation,
                      flip=flip, measurement=measurement, start_offset=start_offset, fixed_from=fixed_from)
    early = _remember_meta(obj, subs, remembered)
    params["remember"] = (early, doc) if early is not None else None
    params["before"] = before
    label = name or context.next_label(doc, "Extrude")
    features = []
    frame_args = dict(direction=direction, distance2=distance2, extent=extent, to_object=to_object,
                      to_offset=to_offset, flip=flip, measurement=measurement, operation=operation,
                      start_offset=start_offset)
    seeds = region_seeds(obj, subs)

    other_docs = [o.body.Document for o in (objects_to_cut or []) if placed.is_placed(o)]
    before = _object_names(doc, getattr(body, "Document", None), getattr(into, "Document", None), *other_docs)
    active = context.active_body(doc)
    try:
        if operation in ("cut", "intersect"):
            explicit = None
            if objects_to_cut:
                explicit = []
                for o in objects_to_cut:
                    if placed.is_placed(o):
                        if placed.is_identity(o.frame) and o.body.Document is doc:
                            o = o.body
                        elif not any(placed.same(o, e) for e in explicit):
                            explicit.append(o)
                            continue
                        else:
                            continue
                    b = context.body_of(o)
                    if b is not None and not any(b is e for e in explicit):
                        explicit.append(b)
                if not explicit:
                    raise HDError("Nothing in Objects To Cut is a body: %s"
                                  % ", ".join(getattr(o, "Label", "?") for o in objects_to_cut),
                                  "Pick the bodies to cut, or leave the list empty to cut whatever the profile crosses")
            column = _column(obj, subs) if explicit else None
            if column is not None:
                for t in explicit:
                    if not column.known(t):
                        column.of([t])
                        yield progress.Pause("column")
            frame = sweep((obj, subs), distance, bodies=explicit, **frame_args)
            params.update(point=frame[0], forward=frame[1], ahead=frame[2], behind=frame[3])

            swallow = set()
            if operation == "cut" and not taper:
                for t in (explicit or []):
                    if swallowed(obj, subs, t, params):
                        swallow.add(id(t))
                    yield progress.Pause("swallow test")

            _HIT_STABLE[0] = False
            if operation == "intersect" and extent == "all" and (frame[2] or 0.0) + (frame[3] or 0.0) <= TOL:
                raise _nothing_in_the_way(obj, direction)
            if explicit is not None:
                targets = explicit
                fed = fed_bodies([placed.body_of(t) for t in targets])
                for t in [t for t in targets if (placed.body_of(t).Document.Name, placed.body_of(t).Name) in fed]:
                    b = placed.body_of(t)
                    warn("%s left %s as it was: %s is built from it, and the cut reaches it through %s"
                         % (label, b.Label, fed[(b.Document.Name, b.Name)].Label, fed[(b.Document.Name, b.Name)].Label))
                    targets.remove(t)
                if not targets:
                    raise HDError("Nothing to cut: every body in Objects To Cut is built into another one")
            else:
                targets = bodies_hit(obj, subs, span=frame[1:])
                fed = fed_bodies(targets)
                targets = [t for t in targets if (t.Document.Name, t.Name) not in fed]
                if body is not None and context.body_of(body) in targets:
                    targets.remove(context.body_of(body))
                    targets.insert(0, context.body_of(body))
                if not targets:
                    raise HDError(*_no_target_message(obj, subs, doc, params, frame, operation=operation))
            if seeds:
                params["profile_object"] = regions.make_profile(obj, seeds, references=_seed_subs(obj, subs))
            jobs = _precompute_plan([t for t in targets if id(t) not in swallow], obj, subs, params) \
                if operation == "cut" else {}
            yield Planned([placed.body_of(t) for t in targets], targets)
            grazed = []
            emptied = []
            skipped = []
            prepared = {}
            if prepare_all and operation == "cut":
                for tb in targets:
                    if id(tb) in swallow or (explicit is None and not taper and swallowed(obj, subs, tb, params)):
                        continue
                    build_params = dict(params, precompute_job=jobs.get(id(tb)))
                    try:
                        if placed.is_placed(tb):
                            prep = _prepare_placed(tb, obj, subs, label, build_params, not prepared)
                        else:
                            prep = _prepare(tb, "Pocket", obj, subs, label, build_params, not prepared)
                    except progress.Cancelled:
                        raise
                    except HDError as exc:
                        refs.clean(placed.body_of(tb))
                        skipped.append((placed.body_of(tb), exc))
                        continue
                    prep.only = True
                    prepared[id(tb)] = prep
                    features.append(prep.f)

                    yield progress.Pause("prepared")
                for prep in prepared.values():
                    _recompute_inputs(prep.f)
                yield Prepared([p.f for p in prepared.values()])
            for i, tb in enumerate(targets):
                target_body = placed.body_of(tb)
                where = "" if target_body.Document is doc else " in %s" % target_body.Document.Label
                progress.report("%s %s%s (%d of %d)" % ("Cutting" if operation == "cut" else "Intersecting",
                                                        target_body.Label, where, i + 1, len(targets)))
                progress.checkpoint()
                if operation == "cut":
                    if id(tb) in swallow or (explicit is None and not taper and swallowed(obj, subs, tb, params)):
                        features.append(_empty_body(target_body))
                        emptied.append(target_body)
                        yield Built(target_body, features[-1])
                        continue
                    try:
                        build_params = dict(params, precompute_job=jobs.get(id(tb)))
                        prep = prepared.pop(id(tb), None)
                        if prep is not None:
                            features.remove(prep.f)
                            features.append((yield from _finish_placed(prep)) if prep.ref is not None
                                            else (yield from _finish(prep)))
                        elif prepare_all and any(b is target_body for b, _e in skipped):
                            yield Built(target_body, None, next(e for b, e in skipped if b is target_body))
                            continue
                        elif placed.is_placed(tb):
                            features.append(_build_placed(tb, obj, subs, label, build_params, not features))
                        else:
                            features.append(_build(tb, "Pocket", obj, subs, label, build_params, not features))
                    except _Grazed as exc:
                        refs.clean(placed.body_of(tb))
                        grazed.append(exc)
                        yield Built(target_body, None, exc)
                        continue
                    except _Consumed:
                        refs.clean(target_body)
                        features.append(_empty_body(target_body))
                        emptied.append(target_body)
                    except progress.Cancelled:
                        raise
                    except HDError as exc:
                        refs.clean(target_body)
                        skipped.append((target_body, exc))
                        yield Built(target_body, None, exc)
                        continue
                    yield Built(target_body, features[-1] if features else None)
                else:
                    tool = _tool_body(target_body, label)
                    tool_args = obj, subs, "%s Tool" % label, dict(params, remember=None, before=None), True, "Pad"
                    if placed.is_placed(tb):
                        prep = _prepare_placed(placed.Placed(tool, tb.frame), *tool_args)
                    else:
                        prep = _prepare(tool, "Pad", *tool_args[:-1])
                    prep.only = params["before"] is not None
                    if prep.ref is not None:
                        _finish_placed_now(prep)
                    else:
                        _finish_now(prep)
                    features.append(_intersect_with(target_body, tool, label, i == 0, params["before"]))
                    yield Built(target_body, features[-1])
            if not features:
                if skipped:
                    raise skipped[0][1]
                if grazed:
                    raise grazed[0]
            for exc in grazed:
                warn("%s left %s as it was: the cut only grazes it - %.6f mm3 of its %.6f mm3 lie in the cut's way, "
                     "and FreeCAD's kernel removes none of it" % (label, exc.body.Label, exc.volume, exc.body_volume))
            for b in emptied:
                App.Console.PrintMessage("[HD] %s was cut away completely - it is empty now (delete its %s to bring "
                                         "it back)\n" % (b.Label, b.Tip.Label))
            for b, exc in skipped:
                warn("%s left %s as it was: %s" % (label, b.Label, exc.message))
            if features and features[0].Document is doc:
                context.set_active_body(context.body_of(features[0]))
        else:
            frame = sweep((obj, subs), distance, **frame_args)
            params.update(point=frame[0], forward=frame[1], ahead=frame[2], behind=frame[3])
            if extent == "all" and (frame[2] or 0.0) + (frame[3] or 0.0) <= TOL:
                raise _nothing_in_the_way(obj, direction)
            if operation == "new_body":
                target = component.new_body(doc) if beside is None else _body_beside(beside)
            elif operation == "new_component":
                _, target = _new_component(doc, into)
            else:
                target = join_target(obj, subs, body, frame, doc)
                if target is None:
                    target = component.new_body(doc)
                context.set_active_body(target)

            mates = []
            if operation == "join":
                mates = _join_mates(obj, subs, frame, target, join_with, join_among)
            if seeds:
                params["profile_object"] = regions.make_profile(obj, seeds, references=_seed_subs(obj, subs))
            if target.Document is not doc or (place is not None and not placed.is_identity(place)):
                features.append(_build_placed(placed.Placed(target, App.Placement(place or App.Placement()).inverse()), obj, subs, label,
                                              params, True, "Pad"))
            else:
                features.append(_build(target, "Pad", obj, subs, label, params, True))
            if mates:
                features.append(_join_into(target, mates, label))
        if defer_pieces is None:
            _separate(features)
        else:
            defer_pieces.extend(pieces_of(features))
    except Exception:
        _roll_back(features)
        _discard_new(before, active)
        raise

    _show_tips(features)
    _remember(features, obj, subs, remembered)

    from hybriddesign.ops import delete as _delete
    _delete.stamp_operation(features, label)
    log("extrude %s: %s" % (label, ", ".join("%s in %s" % (f.Name, context.body_of(f).Label) for f in features)))
    return features


def _remember(features, obj, subs, params):
    from hybriddesign.ops import extrude_edit
    meta = _remember_meta(obj, subs, params, quiet=False)
    if meta is None:
        return
    for f in features:
        if f.TypeId not in extrude_edit.KINDS or f.Document is not obj.Document:
            continue
        if f.TypeId != extrude_edit.BOOLEAN:
            extrude_edit.remember(f, meta)
        elif params["operation"] == "intersect":
            built = "Touched" not in f.State
            extrude_edit.remember(f, meta)
            if built:
                f.purgeTouched()


def _remember_early(feature, params):
    early = params.get("remember")
    if not early:
        return
    meta, profile_doc = early
    from hybriddesign.ops import extrude_edit
    if feature.TypeId in extrude_edit.KINDS and feature.Document is profile_doc:
        extrude_edit.remember(feature, meta)


def _remember_meta(obj, subs, params, quiet=True):
    from hybriddesign.ops import extrude_edit
    from hybriddesign.ops.driven import Driven
    try:
        seeds = list(subs) if _seed_subs(obj, subs) else None
        meta = dict(params, profile=extrude_edit.describe_profile(obj, [] if seeds else subs, seeds))
        to = params.get("to_object")
        if to is not None:
            to_obj, to_sub = to if isinstance(to, (tuple, list)) else (to, "")
            to_sub = (to_sub[0] if to_sub else "") if isinstance(to_sub, (tuple, list)) else to_sub
            meta["to_object"] = {"doc": to_obj.Document.Name, "object": to_obj.Name, "sub": str(to_sub or "")}
        for key in ("distance", "distance2", "to_offset", "taper", "start_offset"):
            if not isinstance(meta[key], Driven):
                meta[key] = float(meta[key] or 0.0)
        meta["flip"] = bool(meta["flip"])
    except Exception as exc:
        if not quiet:
            App.Console.PrintLog("[HD] extrude parameters not kept: %s\n" % exc)
        return None
    return meta


AXIS_ROLES = {"X_Axis": App.Vector(1, 0, 0), "Y_Axis": App.Vector(0, 1, 0), "Z_Axis": App.Vector(0, 0, 1)}


def _axis_parts(axis):
    if isinstance(axis, (tuple, list)) and len(axis) == 2 and hasattr(axis[0], "TypeId"):
        ax_obj, ax_sub = axis
        if isinstance(ax_sub, (list, tuple)):
            ax_sub = ax_sub[0] if ax_sub else ""
        return ax_obj, str(ax_sub or "")
    if hasattr(axis, "TypeId"):
        return axis, ""
    raise HDError("The axis must be a line: a sketch line, an origin axis or a straight edge", "Pick an axis")


def axis_line(axis):
    if hasattr(axis, "line"):
        return axis.line
    ax_obj, ax_sub = _axis_parts(axis)
    name = "%s%s" % (getattr(ax_obj, "Label", "?"), (" " + ax_sub) if ax_sub else "")
    if ax_obj.TypeId == SKETCH_TYPE and ax_sub in ("H_Axis", "V_Axis"):
        plc = geometry.global_placement(ax_obj)
        return plc.Base, plc.Rotation.multVec(App.Vector(1, 0, 0) if ax_sub == "H_Axis" else App.Vector(0, 1, 0))
    if not ax_sub and ax_obj.TypeId == "App::Line":
        role = getattr(ax_obj, "Role", "")
        holder = None
        for origin in ax_obj.InList:
            if origin.TypeId == "App::Origin":
                holder = next((o for o in origin.InList if getattr(o, "Origin", None) is origin), None)
                break
        plc = geometry.global_placement(holder) if holder is not None else App.Placement()
        local = AXIS_ROLES.get(role)
        if local is None:
            local = geometry.global_placement(ax_obj).Rotation.multVec(App.Vector(1, 0, 0))
            return geometry.global_placement(ax_obj).Base, local
        return plc.Base, plc.Rotation.multVec(local)
    try:
        if ax_sub:
            nobj, nsubs = refs.normalize(ax_obj, [ax_sub])
            shape = geometry.global_shape(nobj, nsubs[0])
        else:
            shape = geometry.global_shape(ax_obj)
        edges = [] if shape is None or shape.isNull() else list(shape.Edges)
    except Exception:
        edges = []
    if len(edges) != 1:
        raise HDError("%s is not a line, so it cannot be the axis" % name,
                      "Pick a sketch line, an origin axis or a straight edge")
    edge = edges[0]
    if type(edge.Curve).__name__ not in ("Line", "LineSegment"):
        raise HDError("%s is not straight, so it cannot be the axis" % name,
                      "Pick a sketch line, an origin axis or a straight edge")
    a, b = edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)
    if (b - a).Length <= TOL:
        raise HDError("%s has no length, so it has no direction" % name, "Pick a longer line")
    return a, (b - a).normalize()


def _revolve_profile(obj, subs, axis):
    if subs or getattr(obj, "TypeId", "") != SKETCH_TYPE:
        return obj, subs
    if face_projected(obj):
        return obj, subs
    try:
        ax_obj, ax_sub = _axis_parts(axis)
    except HDError:
        return obj, subs
    if ax_obj is not obj or not ax_sub.startswith("Edge"):
        return obj, subs
    shape = obj.Shape
    edge = shape.getElement(ax_sub) if not shape.isNull() else None
    if edge is None or edge.isNull():
        return obj, subs
    wires = list(shape.Wires)
    mine = [i for i, w in enumerate(wires) if any(e.isSame(edge) for e in w.Edges)]
    rest = [i for i in range(len(wires)) if i not in mine]
    if not mine or wires[mine[0]].isClosed() or not rest or any(not wires[i].isClosed() for i in rest):
        found = regions.regions(obj)
        return ((obj, regions.covering_seeds(obj, found)) if found and _native_problem(obj) is not None
                else (obj, subs))
    closed = [wires[i] for i in rest]
    if _crossing(closed) and not _builds_union(closed):
        found = regions.regions(obj)
        return (obj, regions.covering_seeds(obj, found)) if found else (obj, subs)
    parents = _containers(closed)

    def depth(k):
        d = 0
        while parents[k] is not None:
            k = parents[k]
            d += 1
        return d

    return obj, ["Wire%d" % (rest[k] + 1) for k in range(len(closed)) if depth(k) % 2 == 0]


def _angles(angle, direction, angle2):
    a = abs(float(angle))
    if direction == "symmetric":
        return -a, 2.0 * a
    if direction == "two":
        return -float(angle2), a + float(angle2)
    return 0.0, a


def revolve_preview(profile, axis, angle=360.0, *, direction="one", angle2=0.0, flip=False):
    obj, subs = _revolve_profile(*_profile_parts(profile), axis=axis)
    face = profile_face(obj, subs)
    base, d = axis_line(axis)
    angle = _number(angle, "Angle")
    if (angle < 0) != bool(flip):
        d = d * -1.0
    start, turn = _angles(angle, direction, _number(angle2 or 0.0, "Angle (side 2)") if direction == "two" else 0.0)
    if abs(turn) <= 1e-9:
        return None
    solids = []
    for f in face.Faces:
        g = f.copy()
        if abs(start) > 1e-12:
            g.rotate(base, d, start)
        solids.append(g.revolve(base, d, min(turn, 360.0)))
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


def revolve_crossed(doc, swept, among=None):
    if swept is None:
        return []

    def failed(body, exc):
        log("revolve target %s: %s" % (getattr(body, "Label", "?"), exc))

    return [body for body, _ in material_query.intersections(
        swept, [b for b in _target_bodies(doc) if among is None or b.Name in among], TOL, on_error=failed)]


def revolve_problem(profile, axis, angle=360.0, *, direction="one", angle2=0.0):
    try:
        obj, subs = _revolve_profile(*_profile_parts(profile), axis=axis)
    except HDError as exc:
        return exc.message, exc.hint
    problem = profile_problem(obj, subs)
    if problem:
        return problem
    try:
        base, d = axis_line(axis)
    except HDError as exc:
        return exc.message, exc.hint
    try:
        a, a2 = float(angle), float(angle2 or 0.0)
    except (TypeError, ValueError):
        return "Angle must be a number", "Type an angle"
    if any(math.isnan(v) or math.isinf(v) for v in (a, a2)):
        return "Angle must be a finite number", "Type an angle"
    start, turn = _angles(a, direction, a2 if direction == "two" else 0.0)
    if abs(turn) <= 1e-9:
        return "Angle is zero, so the revolve builds nothing", "Type an angle"
    if turn > 360.0 + 1e-9:
        return ("The angles add up to %s deg, more than a full turn" % _mm(turn), "Lower the angle")
    try:
        face = profile_face(obj, subs)
        point, normal = profile_plane(obj, subs)
    except HDError as exc:
        return exc.message, exc.hint
    if abs(d.dot(normal)) > 1.0 - 1e-9:
        return ("The axis is perpendicular to the profile's plane, so the profile cannot turn about it",
                "Pick an axis that lies in the plane of the profile")
    side = d.cross(normal)
    values = []
    for f in face.Faces:
        for e in f.Edges:
            try:
                points = e.discretize(Number=max(8, min(64, int(e.Length) + 8)))
            except Exception:
                points = [v.Point for v in e.Vertexes]
            values.extend((p - base).dot(side) for p in points)
    if values:
        size = max(max(abs(v) for v in values), 1.0)
        if max(values) > 1e-7 * size and min(values) < -1e-7 * size:
            return ("The axis crosses the profile: turning the profile about it would sweep the solid through itself",
                    "Pick an axis beside the profile, or pick only the regions on one side of it")
    return None


def _axis_reference(in_body, axis):
    ax_obj, ax_sub = _axis_parts(axis)
    try:
        return refs.resolve(in_body, ax_obj, [ax_sub] if ax_sub else [])
    except HDError:
        if ax_sub or ax_obj.TypeId != "App::Line":
            raise
        base, d = axis_line(axis)
        origin = getattr(in_body, "Origin", None)
        for own in (getattr(origin, "OriginFeatures", None) or []):
            if own.TypeId != "App::Line":
                continue
            try:
                own_base, own_d = axis_line(own)
            except HDError:
                continue
            offset = own_base - base
            if d.dot(own_d) > 1.0 - 1e-9 and (offset - d * offset.dot(d)).Length <= 1e-6:
                log("revolve axis %s stands in for %s" % (own.Name, ax_obj.Name))
                return refs.Resolved(own, [])
        raise


def _set_side_type(f, value):
    try:
        f.SideType = value
    except ValueError:
        pass


def _build_revolution_at(place, in_body, obj, subs, axis, label, params):
    src, src_subs, make_face = _placed_source(obj, subs, params)
    ax_obj, ax_sub = _axis_parts(axis)
    refs_made = [refs.resolve_placed(in_body, src, src_subs, frame=place, make_face=make_face)]
    refs_made.append(refs.resolve_placed(in_body, ax_obj, [ax_sub] if ax_sub else [], frame=place, make_face=False))
    return _build_revolution(in_body, "Revolution", refs_made[0].obj, [], (refs_made[1].obj, "Edge1"), label,
                             dict(params, profile_object=None), True)


def give_angles(f, angle, angle2, direction, flip):
    angle = float(angle)

    sides = "SideType" in f.PropertiesList
    if direction == "symmetric":
        f.Type = "Angle"
        if sides:
            _set_side_type(f, "Symmetric")
        f.Midplane = True
        f.Angle = 2.0 * abs(angle)
    elif direction == "two":
        try:
            f.Type = "TwoAngles"
            f.Midplane = False
        except ValueError:
            if not sides:
                raise
            _set_side_type(f, "Two sides")
            f.Type = "Angle"
            f.Type2 = "Angle"
        f.Angle = abs(angle)
        f.Angle2 = float(angle2)
    else:
        f.Type = "Angle"
        if sides:
            _set_side_type(f, "One side")
        f.Midplane = False
        f.Angle = abs(angle)
    f.Reversed = (angle < 0) != bool(flip)


def _build_revolution(in_body, kind, obj, subs, axis, label, params, is_primary):
    doc = in_body.Document
    prof = _resolve_profile(in_body, obj, subs, params.get("profile_object"))
    ax = _axis_reference(in_body, axis)
    base_volume = in_body.Shape.Volume if _has_material(in_body) else 0.0
    f = _new_feature(in_body, kind, label if is_primary else "%s in %s" % (label, _body_display_name(in_body)))
    try:
        f.Profile = prof.as_link() if prof.subs else prof.obj
        f.ReferenceAxis = ax.as_link() if ax.subs else (ax.obj, [""])
        give_angles(f, params["angle"], params["angle2"], params["direction"], params["flip"])
        try:
            retry.run(doc, f)
        except HDError as exc:
            raise _kernel_failure(in_body, f, kind, exc)
        retry.check_single_solid(f, separates=f.TypeId in SEPARATED_TYPES)
        if kind == "Revolution" and _adds_nothing(f):
            raise HDError("%s builds no material: the profile of %s encloses no area it can turn" % (f.Label, obj.Label),
                          "Redraw the profile as closed outlines that do not cross each other")
        if kind == "Groove" and f.Shape.Volume > base_volume - TOL:
            raise HDError("The revolved profile does not cut %s" % in_body.Label,
                          "Move the profile or the axis over %s" % in_body.Label)
    except Exception:
        context.remove_feature(f)
        raise
    context.reveal(f)
    return f


def _new_component(doc, into):
    return component.new_component(doc if into is None else into.Document, parent=into)


def revolve(profile, axis, angle=360.0, *, body=None, operation="join", direction="one", angle2=0.0, flip=False,
            objects_to_cut=None, name=None, place=None, into=None):
    if operation not in OPERATIONS:
        raise HDError("revolve operation must be one of %s" % (OPERATIONS,))
    if direction not in DIRECTIONS:
        raise HDError("direction must be one of %s" % (DIRECTIONS,))
    angle = _number(angle, "Angle")
    angle2 = _number(angle2, "Angle (side 2)") if direction == "two" else 0.0
    obj, subs = _revolve_profile(*_profile_parts(profile), axis=axis)
    problem = revolve_problem((obj, subs), axis, angle, direction=direction, angle2=angle2)
    if problem:
        raise HDError(*problem)
    doc = obj.Document
    label = name or context.next_label(doc, "Revolve")
    params = dict(angle=angle, angle2=angle2, direction=direction, flip=flip, profile_object=None)
    seeds = region_seeds(obj, subs)
    swept = revolve_preview((obj, subs), axis, angle, direction=direction, angle2=angle2, flip=flip)
    ax_doc = getattr(_axis_parts(axis)[0], "Document", None)
    before = _object_names(doc, getattr(body, "Document", None), ax_doc, getattr(into, "Document", None))
    active = context.active_body(doc)
    features = []
    try:
        if operation in ("cut", "intersect"):
            if objects_to_cut:
                targets = []
                for o in objects_to_cut:
                    b = context.body_of(o)
                    if b is not None and b not in targets:
                        targets.append(b)
            else:
                targets = revolve_crossed(doc, swept)
            first = next((b for b in (context.body_of(body) if body is not None else None, active) if b in targets),
                         None)
            if first is not None:
                targets.remove(first)
                targets.insert(0, first)
            if not targets:
                raise HDError("The revolved profile does not cross any body to %s"
                              % ("cut" if operation == "cut" else "intersect with"),
                              "Move the profile or the axis over a body, or use New Body")
            if seeds:
                params["profile_object"] = regions.make_profile(obj, seeds, references=_seed_subs(obj, subs))
            for i, tb in enumerate(targets):
                if operation == "cut":
                    features.append(_build_revolution(tb, "Groove", obj, subs, axis, label, params, i == 0))
                else:
                    tool = _tool_body(tb, label)
                    _build_revolution(tool, "Revolution", obj, subs, axis, "%s Tool" % label, params, True)
                    features.append(_intersect_with(tb, tool, label, i == 0))
            context.set_active_body(context.body_of(features[0]))
        else:
            if operation == "new_body":
                target = component.new_body(doc)
            elif operation == "new_component":
                _, target = _new_component(doc, into)
            else:
                target = context.body_of(body) if body is not None else None
                if target is None:
                    owner = _sketch_owner(obj) or context.body_of(obj)
                    if owner is not None and _has_material(owner):
                        target = owner
                    else:
                        near = _bodies_touched(doc, swept, owner or obj)
                        target = near[0] if near else owner
                if target is None:
                    target = context.active_body(doc) or context.ensure_body(doc)
                context.set_active_body(target)
            if seeds:
                params["profile_object"] = regions.make_profile(obj, seeds, references=_seed_subs(obj, subs))
            if target.Document is not doc or (operation in ("new_body", "new_component") and place is not None
                                              and not placed.is_identity(place)):
                features.append(_build_revolution_at(place or App.Placement(), target, obj, subs, axis, label, params))
            else:
                features.append(_build_revolution(target, "Revolution", obj, subs, axis, label, params, True))
        _separate(features)
    except Exception:
        _roll_back(features)
        _discard_new(before, active)
        raise
    _show_tips(features)
    log("revolve %s: %s" % (label, ", ".join("%s in %s" % (f.Name, context.body_of(f).Label) for f in features)))
    return features
