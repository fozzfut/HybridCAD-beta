# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sketch regions: every closed area a sketch's curves enclose, to be picked as a profile."""
import math
import time

import FreeCAD as App
from hybriddesign import main_thread
import Part

from hybriddesign import HDError, log
from hybriddesign.ops import refusal

KIND = "HDRegionProfile"
OBJECT_TYPE = "Part::Part2DObjectPython"
SKETCH_TYPE = "Sketcher::SketchObject"
FUZZY = 1e-7
TOL = 1e-6

_cache = {}
_CACHE_SIZE = 32


_content = {}
_CONTENT_DECIMALS = 9


class Region(object):
    __slots__ = ("face", "signature", "seed", "outer", "pieces", "bbox")

    def __init__(self, face, signature, seed, outer, pieces, bbox=None):
        self.face = face
        self.signature = signature
        self.seed = seed
        self.outer = outer
        self.pieces = pieces

        if bbox is None:
            try:
                b = face.BoundBox
                bbox = (b.XMin, b.YMin, b.XMax, b.YMax)
            except Exception:
                bbox = None
        self.bbox = bbox

    @property
    def area(self):
        return self.face.Area

    def contains(self, point, tol=FUZZY):
        box = self.bbox
        if box is not None and (point.x < box[0] - tol or point.x > box[2] + tol
                                or point.y < box[1] - tol or point.y > box[3] + tol):
            return False
        try:
            return self.face.isInside(App.Vector(point.x, point.y, 0.0), tol, True)
        except Exception:
            return False

    def curves(self):
        return set(s.split(":")[0] for s in self.signature)

    def __repr__(self):
        return "Region(%.4f mm2, %s)" % (self.area, ", ".join(self.signature))


def _curve_names(shape):
    names = []
    for i in range(1, len(shape.Edges) + 1):
        name = ""
        try:
            name = shape.getElementMappedName("Edge%d" % i) or ""
        except Exception:
            name = ""
        token = str(name).split(";")[0].lstrip(";")
        names.append(token if token else "Edge%d" % i)
    return names


def _clean(face):
    counts = {}
    for wire in face.Wires:
        for edge in wire.Edges:
            counts[edge.hashCode()] = counts.get(edge.hashCode(), 0) + 1
    keep, seen = [], set()
    for wire in face.Wires:
        for edge in wire.Edges:
            key = edge.hashCode()
            if counts[key] > 1 or edge.Orientation in ("Internal", "External") or key in seen:
                continue
            seen.add(key)
            keep.append(edge)
    if len(keep) == sum(counts.values()):
        return face
    wires = [Part.Wire(group) for group in Part.sortEdges(keep)]
    wires = [w for w in wires if w.isClosed()]
    if not wires:
        return None
    made = Part.makeFace(wires, "Part::FaceMakerBullseye")
    return made.Faces[0] if made.Faces else None


def _drain(steps):
    while True:
        try:
            next(steps)
        except StopIteration as stop:
            return stop.value


def inner_point(face):
    return _drain(_inner_point_steps(face))


INNER_STEPS = 16


BOUND_MARGIN = 1e-7
BOUND_SAMPLES = 400


def _distance_bounds(face, points):
    try:
        import numpy
    except Exception:
        return None
    try:
        bb = face.BoundBox
        spacing = max(bb.DiagonalLength / BOUND_SAMPLES, 1e-6)
        samples = []
        for edge in face.Edges:
            samples.extend((v.Point.x, v.Point.y) for v in edge.Vertexes)
            if edge.Length > spacing:
                samples.extend((p.x, p.y) for p in edge.discretize(Distance=spacing))
        if not samples:
            return None
        s = numpy.array(samples, dtype=float)
        q = numpy.array([(p.x, p.y) for p in points], dtype=float)

        centre = numpy.array([(bb.XMin + bb.XMax) / 2.0, (bb.YMin + bb.YMax) / 2.0])
        s -= centre
        q -= centre
        d2 = (q * q).sum(axis=1)[:, None] + (s * s).sum(axis=1)[None, :] - 2.0 * (q @ s.T)
        return [float(v) for v in numpy.sqrt(numpy.maximum(d2.min(axis=1), 0.0))]
    except Exception:
        return None


def _inner_point_steps(face):
    com = App.Vector(face.CenterOfMass)
    try:
        if face.isInside(com, FUZZY, False):
            return com
    except Exception:
        pass
    yield
    bb = face.BoundBox
    boundary = Part.makeCompound(face.Wires)
    steps = INNER_STEPS
    grid = []
    for i in range(1, steps):
        for j in range(1, steps):
            grid.append(App.Vector(bb.XMin + bb.XLength * i / steps, bb.YMin + bb.YLength * j / steps, 0.0))
    bounds = _distance_bounds(face, grid)
    if bounds is None:
        order = range(len(grid))
        margin = None
    else:
        order = sorted(range(len(grid)), key=lambda k: (-bounds[k], k))
        margin = BOUND_MARGIN * max(1.0, bb.DiagonalLength)
    best, best_d, best_k = None, -1.0, -1
    for k in order:
        if margin is not None and best is not None and bounds[k] < best_d - margin:
            break
        p = grid[k]
        try:
            d = boundary.distToShape(Part.Vertex(p))[0] if face.isInside(p, FUZZY, False) else None
        except Exception:
            d = None
        yield
        if d is None:
            continue
        if d > best_d or (d == best_d and k < best_k):
            best, best_d, best_k = p, d, k
    return best if best is not None else com


def _shape_key(sketch):
    try:
        shape = sketch.Shape
        return (shape.hashCode(), len(shape.Edges), round(shape.BoundBox.DiagonalLength, 9))
    except Exception:
        return None


def content_key(sketch, shape=None):
    try:
        if shape is None:
            shape = sketch.Shape
        if shape is None or shape.isNull():
            return None
        edges = shape.Edges
        if not edges:
            return None
        inverse = shape.Placement.inverse()
        names = _curve_names(shape)
        key = []
        for name, edge in zip(names, edges):
            first, last = edge.FirstParameter, edge.LastParameter
            points = []
            for step in (0.0, 0.25, 0.5, 0.75, 1.0):
                p = inverse.multVec(edge.valueAt(first + (last - first) * step))
                points.append((round(p.x, _CONTENT_DECIMALS), round(p.y, _CONTENT_DECIMALS),
                               round(p.z, _CONTENT_DECIMALS)))
            try:
                kind = edge.Curve.TypeId
            except Exception:
                kind = "?"
            key.append((name, kind, round(edge.Length, _CONTENT_DECIMALS), tuple(points)))
        return tuple(key)
    except Exception:
        return None


def forget(obj=None, doc_name=None, content=False):
    if obj is None and doc_name is None:
        _cache.clear()
        _content.clear()
        _jobs.clear()
        return True
    name = getattr(obj, "Name", None)
    document = doc_name or (getattr(getattr(obj, "Document", None), "Name", None))
    dropped = False
    for key in [k for k in _cache
                if (document is None or k[0] == document) and (name is None or k[1] == name)]:
        _cache.pop(key, None)
        dropped = True
    for key in [k for k in _jobs
                if (document is None or k[0] == document) and (name is None or k[1] == name)]:
        _jobs.pop(key, None)
        dropped = True
    if content:
        for key in [k for k in _content
                    if (document is None or k[0] == document) and (name is None or k[1] == name)]:
            _content.pop(key, None)
    return dropped


class _CacheObserver(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP}

    def copy_restored(self, doc):
        for obj in doc.Objects:
            self._drop(obj)

    def _drop(self, obj):
        try:
            if getattr(obj, "TypeId", "") == SKETCH_TYPE:
                forget(obj)
        except Exception:
            pass

    def slotChangedObject(self, obj, prop):
        self._drop(obj)

    def slotRecomputedObject(self, obj):
        self._drop(obj)

    def slotDeletedObject(self, obj):
        try:
            if getattr(obj, "TypeId", "") == SKETCH_TYPE:
                forget(obj, content=True)
        except Exception:
            pass

    def slotDeletedDocument(self, doc):
        try:
            forget(doc_name=doc.Name, content=True)
        except Exception:
            pass

    def slotUndoDocument(self, doc):
        try:
            forget(doc_name=doc.Name)
        except Exception:
            pass

    def slotRedoDocument(self, doc):
        self.slotUndoDocument(doc)


_observer = None


def watch():
    global _observer
    if _observer is None:
        candidate = _CacheObserver()
        try:
            main_thread.add_app_observer(candidate)
        except Exception as exc:
            log("region cache not watched: %s" % exc)
            return None
        _observer = candidate
    return _observer


def unwatch():
    global _observer
    if _observer is not None:
        try:
            main_thread.remove_app_observer(_observer)
        except Exception:
            pass
        _observer = None
    return True


EXTERNAL_EXTENSION = "Sketcher::ExternalGeometryExtension"


def reference_edges(sketch):
    out = []
    try:
        geos = list(sketch.ExternalGeo)
    except Exception:
        return out
    for index, geo in enumerate(geos):
        if index < 2:
            continue
        try:
            if geo.hasExtensionOfType(EXTERNAL_EXTENSION) and \
                    geo.getExtensionOfType(EXTERNAL_EXTENSION).testFlag("Defining"):
                continue
        except Exception:
            pass
        if getattr(geo, "TypeId", "") == "Part::GeomPoint":
            continue
        try:
            edge = geo.toShape()
        except Exception:
            continue
        if edge.ShapeType != "Edge" or edge.Length <= TOL:
            continue
        out.append(("x%d" % (index - 1), edge))
    return out


_MISS = object()


def memo(sketch, tag, compute):
    try:
        key = (sketch.Document.Name, sketch.Name, _shape_key(sketch), "memo:" + tag)
    except Exception:
        return compute()
    watch()
    hit = _cache.get(key, _MISS)
    if hit is not _MISS:
        return hit
    value = compute()
    if len(_cache) >= _CACHE_SIZE:
        _cache.clear()
    _cache[key] = value
    return value


def _support_name(sketch):
    try:
        support = list(getattr(sketch, "AttachmentSupport", None) or [])
        link = support[0][0] if support else None
        return link.Name if link is not None else None
    except Exception:
        return None


def face_edges(sketch):
    def compute():
        name = _support_name(sketch)
        if not name:
            return []
        prefix = name + "."
        try:
            geos = list(sketch.ExternalGeo)
        except Exception:
            return []
        out = []
        for index, geo in enumerate(geos):
            if index < 2 or getattr(geo, "TypeId", "") == "Part::GeomPoint":
                continue
            try:
                if not geo.hasExtensionOfType(EXTERNAL_EXTENSION):
                    continue
                ext = geo.getExtensionOfType(EXTERNAL_EXTENSION)
                if not ext.testFlag("Defining") or not str(ext.Ref).startswith(prefix):
                    continue
                edge = geo.toShape()
            except Exception:
                continue
            if edge.ShapeType == "Edge" and edge.Length > TOL:
                out.append(edge)
        return out
    if getattr(sketch, "TypeId", "") != SKETCH_TYPE:
        return []
    return memo(sketch, "face", compute)


MATCH_TOL = 1e-6
_BUCKET = 1e-3


def _probe(edge):
    a, b = edge.FirstParameter, edge.LastParameter
    return edge.Length, edge.valueAt(a), edge.valueAt(0.5 * (a + b)), edge.valueAt(b)


def face_edge_flags(sketch, edges):
    face = face_edges(sketch)
    if not face:
        return [False] * len(edges)
    buckets = {}
    for edge in face:
        try:
            probe = _probe(edge)
        except Exception:
            continue
        buckets.setdefault(int(round(probe[0] / _BUCKET)), []).append([probe, False])
    flags = []
    for edge in edges:
        try:
            length, start, mid, end = _probe(edge)
        except Exception:
            flags.append(False)
            continue
        key = int(round(length / _BUCKET))
        hit = False
        for b in (key, key - 1, key + 1):
            for cand in buckets.get(b, ()):
                (c_len, c_start, c_mid, c_end), used = cand
                if used or abs(c_len - length) > MATCH_TOL or (c_mid - mid).Length > MATCH_TOL:
                    continue
                if ((c_start - start).Length <= MATCH_TOL and (c_end - end).Length <= MATCH_TOL) or \
                        ((c_start - end).Length <= MATCH_TOL and (c_end - start).Length <= MATCH_TOL):
                    cand[1] = True
                    hit = True
                    break
            if hit:
                break
        flags.append(hit)
    return flags


def own_regions(sketch):
    if getattr(sketch, "TypeId", "") != SKETCH_TYPE:
        return []
    return memo(sketch, "own", lambda: _compute(sketch, own=True))


def covering_seeds(sketch, found):
    out = []
    for piece in regions(sketch, True):
        if any(r.contains(piece.seed) for r in found):
            out.append(piece.seed)
    return out or [r.seed for r in found]


def regions(sketch, references=False, deadline=None):
    if getattr(sketch, "TypeId", "") != SKETCH_TYPE:
        return []
    watch()
    who = (sketch.Document.Name, sketch.Name)
    if references:
        key = who + (_shape_key(sketch), "references")
        hit = _cache.get(key)
        if hit is None:
            hit = _run(key, sketch, True, deadline)
            if hit is None:
                return None
            if len(_cache) >= _CACHE_SIZE:
                _cache.clear()
            _cache[key] = hit
        return hit
    key = who + (_shape_key(sketch),)
    hit = _cache.get(key)
    if hit is not None:
        return hit

    content = content_key(sketch)
    kept = _content.get(who) if content is not None else None
    if kept is not None and kept[0] == content:
        _jobs.pop(key, None)
        found = kept[1]
    else:
        found = _run(key, sketch, False, deadline)
        if found is None:
            return None
        if content is not None:
            if len(_content) >= _CACHE_SIZE:
                _content.clear()
            _content[who] = (content, found)
    if len(_cache) >= _CACHE_SIZE:
        _cache.clear()
    _cache[key] = found
    return found


class _Job(object):
    __slots__ = ("steps", "result", "done")

    def __init__(self, sketch, references):
        self.steps = _compute_steps(sketch, references)
        self.result = None
        self.done = False

    def run(self, deadline=None):
        if self.done:
            return True
        while True:
            try:
                next(self.steps)
            except StopIteration as stop:
                self.result, self.done = stop.value, True
                return True
            if deadline is not None and time.perf_counter() >= deadline:
                return False


_jobs = {}


def _run(key, sketch, references, deadline):
    job = _jobs.get(key)
    if job is None and deadline is None:
        return _compute(sketch, references=True) if references else _compute(sketch)
    if job is None:
        if len(_jobs) >= _CACHE_SIZE:
            _jobs.clear()
        job = _jobs[key] = _Job(sketch, references)
    try:
        finished = job.run(deadline)
    except Exception:
        _jobs.pop(key, None)
        raise
    if not finished:
        return None
    _jobs.pop(key, None)
    return job.result


def pending():
    return bool(_jobs)


def advance(deadline):
    for key in list(_jobs):
        job = _jobs.get(key)
        if job is None:
            continue
        try:
            finished = job.run(deadline)
        except Exception as exc:
            _jobs.pop(key, None)
            log("regions of %s not computed: %s" % (key[1], exc))
            continue
        if not finished:
            return len(_jobs)
        _jobs.pop(key, None)
        _store(key, job.result)
        if time.perf_counter() >= deadline:
            break
    return len(_jobs)


def _store(key, found):
    if len(_cache) >= _CACHE_SIZE:
        _cache.clear()
    _cache[key] = found
    if len(key) == 3:
        try:
            doc = App.getDocument(key[0])
            sketch = doc.getObject(key[1]) if doc is not None else None
        except Exception:
            sketch = None
        if sketch is not None and _shape_key(sketch) == key[2]:
            content = content_key(sketch)
            if content is not None:
                if len(_content) >= _CACHE_SIZE:
                    _content.clear()
                _content[key[:2]] = (content, found)


def _compute(sketch, references=False, own=False):
    return _drain(_compute_steps(sketch, references, own))


def _compute_steps(sketch, references=False, own=False):
    try:
        shape = sketch.Shape
    except Exception:
        return []
    edges, names = [], []
    if shape is not None and not shape.isNull() and shape.Edges:
        names = _curve_names(shape)
        local = shape.copy()
        local.Placement = App.Placement()
        edges = list(local.Edges)
    if own and edges:
        flags = face_edge_flags(sketch, edges)
        names = [n for n, f in zip(names, flags) if not f]
        edges = [e for e, f in zip(edges, flags) if not f]
    if references and not own:
        for name, edge in reference_edges(sketch):
            names.append(name)
            edges.append(edge)
    if not edges:
        return []
    bb = Part.makeCompound(edges).BoundBox
    margin = max(bb.DiagonalLength, 1.0)
    frame = Part.makePlane(bb.XLength + 2 * margin, bb.YLength + 2 * margin,
                           App.Vector(bb.XMin - margin, bb.YMin - margin, 0.0))
    fb = frame.BoundBox
    try:
        pieces, gmap = frame.generalFuse(edges, FUZZY)
    except Exception as exc:
        log("regions of %s: general fuse failed: %s" % (sketch.Label, exc))
        return []
    yield
    owner = {}
    for k, images in enumerate(gmap[1:]):
        for image in images:
            owner[image.hashCode()] = k
    found = []
    for piece in pieces.Faces:
        b = piece.BoundBox
        if abs(b.XMin - fb.XMin) < TOL and abs(b.XMax - fb.XMax) < TOL and abs(b.YMin - fb.YMin) < TOL \
                and abs(b.YMax - fb.YMax) < TOL:
            continue
        counts = {}
        for wire in piece.Wires:
            for edge in wire.Edges:
                counts[edge.hashCode()] = counts.get(edge.hashCode(), 0) + 1
        signature, boundary = set(), []
        outer_hashes = set(e.hashCode() for e in piece.OuterWire.Edges)
        outer = set()
        for wire in piece.Wires:
            for edge in wire.Edges:
                key = edge.hashCode()
                if counts[key] > 1 or edge.Orientation in ("Internal", "External"):
                    continue
                k = owner.get(key)
                name = names[k] if k is not None and k < len(names) else "?"
                side = "F" if edge.Orientation == "Forward" else "R"
                signature.add("%s:%s" % (name, side))
                boundary.append((name, side, edge))
                if key in outer_hashes:
                    outer.add(name)
        face = _clean(piece)
        yield
        if face is None or face.Area <= TOL:
            continue
        seed = yield from _inner_point_steps(face)
        found.append(Region(face, tuple(sorted(signature)), seed, outer, boundary))
    found.sort(key=lambda r: (-round(r.area, 6), round(r.seed.x, 6), round(r.seed.y, 6)))
    return found


def to_local(sketch, point):
    from hybriddesign.ops import geometry
    return geometry.global_placement(sketch).inverse().multVec(App.Vector(point))


def to_world(sketch, point):
    from hybriddesign.ops import geometry
    return geometry.global_placement(sketch).multVec(App.Vector(point.x, point.y, 0.0))


def region_at(sketch, point, found=None, references=False):
    found = regions(sketch, references) if found is None else found
    inside = [r for r in found if r.contains(point)]
    if not inside:
        return None
    return min(inside, key=lambda r: r.area)


def curve_name(sketch, sub):
    try:
        index = int(str(sub)[4:]) - 1
    except ValueError:
        return None
    names = _curve_names(sketch.Shape)
    return names[index] if 0 <= index < len(names) else None


def regions_of_edge(sketch, sub, point=None, references=False):
    name = curve_name(sketch, sub)
    if name is None:
        return []
    found = regions(sketch, references)
    touching = []
    if point is not None:
        vertex = Part.Vertex(App.Vector(point.x, point.y, 0.0))
        best = None
        for region in found:
            for piece_name, _side, edge in region.pieces:
                if piece_name != name:
                    continue
                d = edge.distToShape(vertex)[0]
                if best is None or d < best - TOL:
                    best, touching = d, [(region, edge)]
                elif abs(d - best) <= TOL:
                    touching.append((region, edge))
        hits = []
        for region, _edge in touching:
            if region not in hits:
                hits.append(region)
    else:
        hits = [r for r in found if name in r.curves()]
    outside = [r for r in hits if name in r.outer]
    return outside or hits


def match(found, signature, seed):
    signature = tuple(signature or ())
    same = [r for r in found if r.signature == signature]
    if len(same) == 1:
        return same[0]
    if same:
        holding = [r for r in same if r.contains(seed)]
        return holding[0] if holding else min(same, key=lambda r: (r.seed - _flat(seed)).Length)
    wanted = set(signature)

    def overlap(region):
        both = wanted & set(region.signature)
        return len(both) / float(len(wanted | set(region.signature)) or 1)

    holding = [r for r in found if r.contains(seed) and overlap(r) >= 0.5]
    if holding:
        return max(holding, key=overlap)
    scored = [r for r in found if overlap(r) >= 0.5]
    if scored:
        return max(scored, key=lambda r: (overlap(r), -(r.seed - _flat(seed)).Length))
    return None


def _flat(point):
    return App.Vector(point.x, point.y, 0.0)


def union_shape(faces):
    faces = [f for f in faces if f is not None]
    if not faces:
        return None
    if len(faces) == 1:
        return faces[0]
    try:
        fused = faces[0].fuse(faces[1:]).removeSplitter()
        merged = fused.Faces
        if merged and abs(sum(f.Area for f in merged) - sum(f.Area for f in faces)) <= 1e-6 * max(1.0, fused.Area):
            return merged[0] if len(merged) == 1 else Part.makeCompound(merged)
    except Exception as exc:
        log("region union: %s" % exc)
    return Part.makeCompound(faces)


def picked(sketch, seeds, found=None, references=False):
    found = regions(sketch, references) if found is None else found
    return [region_at(sketch, s, found) for s in seeds]


def _mm(value):
    value = 0.0 if abs(value) < 5e-4 else float(value)
    return ("%.3f" % value).rstrip("0").rstrip(".")


def seeds_problem(sketch, seeds, references=False):
    if not seeds:
        return ("No region of %s is picked" % sketch.Label, "Click inside the closed areas to extrude")
    found = regions(sketch, references)
    if not found:
        return ("%s has no closed region" % sketch.Label,
                "Close the sketch's curves so they enclose an area")
    for seed in seeds:
        if region_at(sketch, seed, found) is None:
            return ("(%s, %s) of %s is not inside a closed region" % (_mm(seed.x), _mm(seed.y), sketch.Label),
                    "Click inside an area the sketch's curves close")
    return None


def local_shape(sketch, seeds, references=False):
    found = regions(sketch, references)
    faces = []
    for region in picked(sketch, seeds, found):
        if region is not None and all(region.face is not f for f in faces):
            faces.append(region.face)
    return union_shape(faces)


def world_shape(sketch, seeds, references=False):
    from hybriddesign.ops import geometry
    shape = local_shape(sketch, seeds, references)
    if shape is None:
        raise HDError("No closed region of %s is picked" % sketch.Label, "Click inside the closed areas to extrude")
    shape = shape.copy()
    shape.Placement = geometry.global_placement(sketch)
    return shape


class RegionProfile(object):
    def __init__(self, obj, sketch=None, signatures=None, seeds=None, references=False):
        self.ensure_properties(obj)
        obj.Proxy = self
        obj.References = bool(references)
        if sketch is not None:
            obj.Sketch = sketch
        if seeds is not None:
            obj.Seeds = [App.Vector(s.x, s.y, 0.0) for s in seeds]
        if signatures is not None:
            obj.Signatures = [" ".join(s) for s in signatures]

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        if "Sketch" not in have:
            obj.addProperty("App::PropertyLink", "Sketch", "Regions", "The sketch the regions come from")
        if "Signatures" not in have:
            obj.addProperty("App::PropertyStringList", "Signatures", "Regions",
                            "Each picked region's bounding curves and sides")
        if "Seeds" not in have:
            obj.addProperty("App::PropertyVectorList", "Seeds", "Regions",
                            "A point inside each picked region, in the sketch's frame")
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Regions", "Marks a HybridDesign region profile")
        if "References" not in have:
            obj.addProperty("App::PropertyBool", "References", "Regions",
                            "The sketch's projected reference curves bound the regions too (a region pick)")
        if obj.HDKind != KIND:
            obj.HDKind = KIND
        try:
            if "ReadOnly" not in obj.getEditorMode("HDKind"):
                obj.setEditorMode("HDKind", 1)
        except Exception:
            pass

    def onChanged(self, obj, prop):
        if prop != "Visibility":
            return
        try:
            if not obj.Visibility or obj.Document.Restoring:
                return
        except Exception:
            return
        if App.GuiUp:
            try:
                from hybriddesign.gui import region_profile_view
                region_profile_view.hide_later(obj)
                return
            except Exception as exc:
                App.Console.PrintLog("[HD] region profile hide not scheduled: %s\n" % exc)
        obj.Visibility = False

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)
        if App.GuiUp:
            try:
                from hybriddesign.gui import region_profile_view
                region_profile_view.hide_later(obj)
            except Exception as exc:
                App.Console.PrintLog("[HD] region profile hide not scheduled: %s\n" % exc)

    @refusal.one_line()
    def execute(self, obj):
        sketch = obj.Sketch
        if sketch is None:
            raise refusal.Refused("no sketch to take regions from")
        found = regions(sketch, bool(getattr(obj, "References", False)))
        seeds = list(obj.Seeds)
        signatures = [tuple(s.split()) for s in obj.Signatures]
        signatures += [()] * (len(seeds) - len(signatures))
        chosen = []
        for index, seed in enumerate(seeds):
            region = match(found, signatures[index], seed)
            if region is None:
                raise refusal.Refused("region %d of %s no longer exists: its curves no longer close it"
                                 % (index + 1, sketch.Label))
            chosen.append(region)
        shape = union_shape([r.face for r in chosen])
        if shape is None:
            raise refusal.Refused("no region of %s is picked" % sketch.Label)
        new_seeds = [r.seed for r in chosen]
        new_signatures = [" ".join(r.signature) for r in chosen]

        if any((a - App.Vector(b.x, b.y, 0.0)).Length > TOL for a, b in zip(new_seeds, seeds)):
            obj.Seeds = new_seeds
        if list(obj.Signatures) != new_signatures:
            obj.Signatures = new_signatures

        obj.Shape = shape
        if not _same_placement(obj.Placement, sketch.Placement):
            obj.Placement = sketch.Placement

    def dumps(self):
        return None

    def loads(self, state):
        return None


def _same_placement(a, b, tol=1e-9):
    try:
        a, b = App.Placement(a), App.Placement(b)
        if (a.Base - b.Base).Length > tol:
            return False
        qa, qb = a.Rotation.Q, b.Rotation.Q
        return (all(abs(x - y) <= tol for x, y in zip(qa, qb))
                or all(abs(x + y) <= tol for x, y in zip(qa, qb)))
    except Exception:
        return False


def is_region_profile(obj):
    try:
        return getattr(obj, "HDKind", "") == KIND
    except Exception:
        return False


def sketch_of(obj):
    return getattr(obj, "Sketch", None) if is_region_profile(obj) else None


def make_profile(sketch, seeds, name=None, references=False):
    problem = seeds_problem(sketch, seeds, references)
    if problem:
        raise HDError(*problem)
    found = regions(sketch, references)
    chosen = []
    for region in picked(sketch, seeds, found):
        if region not in chosen:
            chosen.append(region)
    doc = sketch.Document
    obj = doc.addObject(OBJECT_TYPE, "Regions")
    try:
        RegionProfile(obj, sketch, [r.signature for r in chosen], [r.seed for r in chosen], references)
        obj.Label = name or "Regions of %s" % sketch.Label
        parent = sketch.getParentGeoFeatureGroup()
        if parent is not None:
            parent.addObject(obj)
        obj.Visibility = False
        if App.GuiUp:
            from hybriddesign.ops import refs
            refs.hide_in_tree(obj)
        doc.recompute([obj])
        if "Invalid" in obj.State or obj.Shape.isNull():
            raise HDError("The regions of %s could not be built" % sketch.Label, "Pick the regions again")
    except Exception:
        try:
            doc.removeObject(obj.Name)
        except Exception:
            pass
        raise
    log("regions %s of %s: %s" % (obj.Name, sketch.Label, ", ".join("%.4f mm2" % r.area for r in chosen)))
    return obj


def describe(sketch, seeds, references=False):
    found = regions(sketch, references)
    chosen = []
    for region in picked(sketch, seeds, found):
        if region is not None and region not in chosen:
            chosen.append(region)
    area = sum(r.area for r in chosen)
    return "%d profile%s, %s mm2" % (len(chosen), "" if len(chosen) == 1 else "s", _mm(area))
