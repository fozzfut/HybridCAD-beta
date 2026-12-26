# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Fillets found by their geometry, and faces moved next to them: the rolling ball."""
import math
import time

import FreeCAD as App
import Part

from hybriddesign.ops import offset_face as OF

BLEND_KINDS = ("Cylinder", "Toroid", "Sphere", "BSplineSurface", "BezierSurface", "SurfaceOfRevolution",
               "SurfaceOfExtrusion", "OffsetSurface")
ANALYTIC = ("Cylinder", "Toroid", "Sphere")
FULL_ROUND_DEG = 179.0
ON_SURFACE = 1e-6
RADIUS_SPREAD = 0.15
SAMPLE_COUNT = 12
KEEP = 4


class BlendRefused(OF.OffsetRefused):
    pass


class NotApplicable(Exception):
    pass


def kind(face):
    return face.Surface.__class__.__name__


def _distance(surface, point):
    try:
        u, v = surface.parameter(point)
        return (surface.value(u, v) - point).Length
    except Exception:
        return float("inf")


def _curvature_radius(face):
    surface = face.Surface
    values = []
    for point, _normal in OF.samples(face, SAMPLE_COUNT):
        try:
            u, v = surface.parameter(point)
            c = max(abs(surface.curvature(u, v, "Max")), abs(surface.curvature(u, v, "Min")))
        except Exception:
            continue
        if c > 1e-9:
            values.append(1.0 / c)
    if not values:
        return None, None
    mean = sum(values) / len(values)
    return mean, (max(values) - min(values)) / mean


def _tangent_neighbours(shape, index):
    face = OF.face_at(shape, index)
    out = {}
    for j, edges in OF.shared_edges(shape, index):
        if OF.tangent(face, OF.face_at(shape, j), edges[0]):
            out[j] = edges[0]
    return out


def beside_a_blend(shape, indices):
    for index in indices:
        flat = kind(OF.face_at(shape, index)) == "Plane"
        if any(not flat or kind(OF.face_at(shape, j)) != "Plane" for j in _tangent_neighbours(shape, index)):
            return True
    return False


def _supports_for(shape, points, candidates, radius, sign, tol):
    common = None
    for point, normal in points:
        centre = point - normal * (sign * radius)
        near = set(j for j in candidates if abs(_distance(OF.face_at(shape, j).Surface, centre) - radius) <= tol)
        common = near if common is None else (common & near)
        if len(common) < 2:
            return []
    return sorted(common or [])


def _fit_radius(shape, points, supports, sign, start):
    surfaces = [OF.face_at(shape, j).Surface for j in supports[:2]]

    def cost(r):
        total = 0.0
        for point, normal in points:
            centre = point - normal * (sign * r)
            for surface in surfaces:
                total += (_distance(surface, centre) - r) ** 2
        return total
    low, high = 0.8 * start, 1.2 * start
    ratio = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = high - ratio * (high - low), low + ratio * (high - low)
    fa, fb = cost(a), cost(b)
    for _ in range(40):
        if high - low <= 1e-9 * start:
            break
        if fa < fb:
            high, b, fb = b, a, fa
            a = high - ratio * (high - low)
            fa = cost(a)
        else:
            low, a, fa = a, b, fb
            b = low + ratio * (high - low)
            fb = cost(b)
    return (low + high) / 2.0, cost


SNAP_STEPS = (0.5, 0.1, 0.05, 0.01)
SNAP_TOL = 1e-3
SNAP_LIKELY = 2.2


def _snapped(radius, cost):
    best = cost(radius)
    for step in SNAP_STEPS:
        near = round(radius / step) * step
        if near > 0 and (cost(near) <= SNAP_LIKELY * best or step == SNAP_STEPS[-1] and abs(radius - near) <= SNAP_TOL):
            return near
    return radius


def rolling_ball(shape, index):
    face = OF.face_at(shape, index)
    k = kind(face)
    if k not in BLEND_KINDS:
        return None
    tangents = _tangent_neighbours(shape, index)
    if len(tangents) < 2:
        return None
    points = OF.samples(face, SAMPLE_COUNT)
    if not points:
        return None
    surface = face.Surface
    if k in ANALYTIC:
        radius = surface.MinorRadius if k == "Toroid" else surface.Radius
        convex = OF._radial_sign(surface, points[0][0], points[0][1]) > 0
        signs = ((1.0 if convex else -1.0, convex),)
        tol = max(5e-5, 1e-4 * radius)
    else:
        radius, spread = _curvature_radius(face)
        if radius is None or radius <= 1e-9 or spread > RADIUS_SPREAD:
            return None
        signs = ((1.0, True), (-1.0, False))
        tol = max(5e-5, 2e-2 * radius)
    for sign, convex in signs:
        touch = _supports_for(shape, points, tangents, radius, sign, tol)
        if len(touch) < 2:
            continue
        if k not in ANALYTIC:
            radius = _snapped(*_fit_radius(shape, points, touch, sign, radius))
        normals = []
        for j in touch[:2]:
            edge = tangents[j]
            middle = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
            normals.append(OF._normal_at(face, middle))
        full = math.degrees(normals[0].getAngle(normals[1])) > FULL_ROUND_DEG
        return {"index": index, "kind": k, "radius": radius, "convex": convex, "touch": touch, "full_round": full}
    return None


_RECOGNISED = []


def recognise(shape, near=None):
    shape = OF.plain(shape)
    wanted = None if near is None else frozenset(near)
    box = OF.exact_box(shape)
    for cached, cached_box, cached_near, result in reversed(_RECOGNISED):
        try:
            if not cached.isSame(shape) or not (cached_box.isInside(box) and box.isInside(cached_box)):
                continue
        except Exception:
            continue
        if cached_near is None or (wanted is not None and wanted <= cached_near):
            return result
    if wanted is None:
        indices = range(1, len(shape.Faces) + 1)
    else:
        indices = _curved_network(shape, wanted)
    candidates = {}
    for i in indices:
        info = rolling_ball(shape, i)
        if info is not None and not info["full_round"]:
            candidates[i] = info
    blends, corners = {}, set()
    for i, info in candidates.items():
        supports = _distinct(shape, [j for j in info["touch"] if j not in candidates])
        if len(supports) >= 2:
            info["supports"] = supports[:2]
            blends[i] = info
        else:
            corners.add(i)
    for i in indices:
        if i in blends or i in corners or kind(OF.face_at(shape, i)) not in BLEND_KINDS:
            continue
        tangents = _tangent_neighbours(shape, i)
        others = [j for j, _e in OF.neighbours(shape, i) if j not in tangents]

        if len(_distinct(shape, list(tangents))) >= 3 and all(j in blends for j in tangents) and not others:
            corners.add(i)
    result = (blends, corners)
    _RECOGNISED.append((shape, box, wanted if wanted is None else frozenset(indices), result))
    del _RECOGNISED[:-KEEP]
    return result


def _curved_network(shape, seeds):
    found = set()
    queue = []
    for i in seeds:
        found.add(i)
        queue.append(i)
        for j, _e in OF.neighbours(shape, i):
            if j not in found:
                found.add(j)
                queue.append(j)
    while queue:
        i = queue.pop()
        if kind(OF.face_at(shape, i)) not in BLEND_KINDS and i not in seeds:
            continue
        for j in _tangent_neighbours(shape, i):
            if j not in found:
                found.add(j)
                queue.append(j)
    return sorted(found)


def _same_surface(shape, i, j):
    a, b = OF.face_at(shape, i), OF.face_at(shape, j)
    return kind(a) == kind(b) and _lies_on(b, a.Surface) and _lies_on(a, b.Surface)


def _distinct(shape, indices):
    out = []
    for i in indices:
        if not any(_same_surface(shape, i, j) for j in out):
            out.append(i)
    return out


def blend_of(shape, index):
    blends, _corners = recognise(shape, [index])
    return blends.get(index)


def removal_set(shape, seeds, blends, corners):
    remove = set(seeds)
    network = set(blends) | set(corners)
    grew = True
    while grew:
        grew = False
        for i in sorted(network - remove):
            face = OF.face_at(shape, i)
            for j, edge in OF.neighbours(shape, i):
                if j in remove and OF.tangent(face, OF.face_at(shape, j), edge):
                    remove.add(i)
                    grew = True
                    break
    return remove


def _with_corner_mates(shape, remove, blends, corners):
    remove, blends = set(remove), dict(blends)
    grew = True
    while grew:
        grew = False
        for i in sorted(remove):
            if i not in blends:
                continue
            for j, _edge in OF.neighbours(shape, i):
                if j in remove or kind(OF.face_at(shape, j)) not in BLEND_KINDS:
                    continue
                if j not in blends:
                    info = recognise(shape, [j])[0].get(j)
                    if info is None:
                        continue
                    blends[j] = info
                if set(blends[j]["supports"]) & set(blends[i]["supports"]):
                    remove.add(j)
                    grew = True
        if grew:
            remove = removal_set(shape, remove, blends, corners)
    return remove, blends


def signed_radius(info, distance):
    return info["radius"] - distance if info["convex"] else info["radius"] + distance


def offset_radius(info, distance):
    return info["radius"] + distance if info["convex"] else info["radius"] - distance


def _lies_on(face, surface):
    return _all_on(OF.samples(face, 3), surface)


def _all_on(points, surface):
    return bool(points) and all(_distance(surface, p) <= ON_SURFACE for p, _n in points)


class _Edges(object):
    def __init__(self, shape):
        self.faces, self.pairs, self._points = shape.Faces, [], {}
        for k, edge in enumerate(shape.Edges, 1):
            faces = []
            for face in shape.ancestorsOfType(edge, Part.Face):
                index = OF._index_of(shape, face)
                if index is not None and index not in faces:
                    faces.append(index)
            if len(faces) == 2:
                self.pairs.append((k, faces[0], faces[1]))

    def _on(self, surface):
        out = set()
        for index, face in enumerate(self.faces, 1):
            if index not in self._points:
                self._points[index] = OF.samples(face, 3)
            if _all_on(self._points[index], surface):
                out.add(index)
        return out

    def between(self, surface_a, surface_b):
        on_a, on_b = self._on(surface_a), self._on(surface_b)
        return [k for k, a, b in self.pairs if (a in on_a and b in on_b) or (b in on_a and a in on_b)]


def edges_between(shape, surface_a, surface_b):
    return _Edges(shape).between(surface_a, surface_b)


def _target_surface(shape, index, distance):
    face = OF.face_at(shape, index)
    if not distance:
        return face.Surface
    where = OF.samples(face, 1)
    if not where:
        raise NotApplicable("Face%d has no sample point" % index)
    surface = OF.offset_surface(face, distance, where[0], 3.0 * abs(distance) + 1.0)
    if surface is None:
        raise NotApplicable("Face%d vanishes at that distance" % index)
    return surface


def _heal(shape, remove):
    try:
        healed = shape.defeaturing([OF.face_at(shape, i) for i in sorted(remove)])
    except Exception as exc:
        raise NotApplicable("the fillets could not be taken off: %s" % OF._kernel_text(exc))
    if healed.isNull() or not healed.isValid() or len(healed.Solids) != len(shape.Solids):
        raise NotApplicable("the fillets could not be taken off: not a valid solid")
    if len(healed.Faces) >= len(shape.Faces) and abs(healed.Volume - shape.Volume) < 1e-9:
        raise NotApplicable("the fillets could not be taken off: the body did not change")
    return healed


def _names(indices):
    return OF._named(sorted(indices))


class _Renamer(object):
    def __init__(self, shape, healed, mapped):
        self.shape, self.healed = shape, healed
        self.back = dict((new, old) for old, new in mapped.items())

    def name(self, healed_index):
        if healed_index in self.back:
            return "Face%d" % self.back[healed_index]
        try:
            twin = OF.matching_face(self.shape, OF.face_at(self.healed, healed_index))
        except Exception:
            twin = None
        return twin or "a face next to the fillets"

    def text(self, message):
        import re
        return re.sub(r"Face(\d+)", lambda m: self.name(int(m.group(1))), message or "")


def _move_healed(shape, healed, offsets, picks_named):
    mapped = {}
    for index, distance in offsets.items():
        name = OF.matching_face(healed, OF.face_at(shape, index))
        if name is None:
            raise NotApplicable("Face%d was not found on the body with its fillets taken off" % index)
        mapped[index] = OF.face_index(name)
    renamer = _Renamer(shape, healed, mapped)
    if not mapped:
        return healed, renamer
    moved_offsets = {}
    for index, distance in offsets.items():
        target = mapped[index]
        if target in moved_offsets and abs(moved_offsets[target] - distance) > OF.TOL:
            raise NotApplicable("two faces merge into one when the fillets are taken off")
        moved_offsets[target] = distance
    try:
        return OF.offset(healed, moved_offsets, OF.MODE_CHAIN), renamer
    except OF.OffsetRefused as exc:
        raise BlendRefused(renamer.text(exc.message) or "Moving %s that far does not build" % picks_named,
                           renamer.text(exc.hint), limit=exc.limit)


def _solid_again(shape):
    try:
        solids = []
        for solid in shape.Solids:
            if len(solid.Shells) != 1:
                return None
            solids.append(Part.Solid(solid.Shells[0]))
        if not solids:
            return None
        again = OF.read_back(solids[0] if len(solids) == 1 else Part.Compound(solids))
        if not again.isValid() or abs(again.Volume - shape.Volume) > 1e-9 * max(1.0, abs(shape.Volume)):
            return None
        return again
    except Exception:
        return None


def _round_again(moved, targets, renamer, picks_named):
    from hybriddesign.ops import fillet_feature
    body, work, why = moved, [], ""
    for attempt in range(2):
        if attempt:
            body = _solid_again(moved)
            if body is None:
                break
        work, seen, dropped, edges = [], set(), [], _Edges(body)
        for index, surface_a, surface_b, radius in targets:
            if radius <= OF.TOL:
                dropped.append(index)
                continue
            found = edges.between(surface_a, surface_b)
            if not found:
                raise BlendRefused("Moving %s that far leaves no edge where the fillet Face%d was" % (picks_named, index),
                                   "Use a smaller distance")
            for k in found:
                if k not in seen:
                    seen.add(k)
                    work.append((k, radius))
        if not work:
            return body, work, dropped, body
        built, why = fillet_feature.try_build(body, work)
        if built is not None:
            return without_names(OF.canonical_edges(built)), work, dropped, body
    radii = sorted(set("%g" % round(r, 6) for _k, r in work))
    raise BlendRefused("Moving %s that far leaves no room for the fillets (R%s) around it" % (picks_named, ", R".join(radii)),
                       "Use a smaller distance")


def without_names(shape):
    return OF.read_back(shape)


FILLET_SHARE = 0.5


def _check(shape, moved, result, rounded, picks_named):
    if result.isNull() or not result.isValid():
        raise BlendRefused("Moving %s that far would make a solid that is not valid" % picks_named)
    if len(result.Solids) > len(shape.Solids):
        raise BlendRefused("Moving %s that far would cut the body into %d pieces" % (picks_named, len(result.Solids)))
    if result is moved:
        return
    most = sum(FILLET_SHARE * radius * radius * moved.Edges[k - 1].Length for k, radius in rounded)
    change = abs(result.Volume - moved.Volume)
    if change > most + 1e-6 * max(abs(moved.Volume), 1.0):
        raise BlendRefused("Moving %s that far rounds the wrong edges: the fillets change the body by %.3f mm3, fillets of "
                           "those radii along those edges at most %.3f mm3" % (picks_named, change, most))


class _Split(object):
    def __init__(self, merged, to_merged):
        self.merged = merged
        self.to_merged = to_merged
        self.to_original = {}
        for old, new in sorted(to_merged.items()):
            self.to_original.setdefault(new, []).append(old)

    def indices(self, values):
        out = {}
        for index, value in values.items():
            merged = self.to_merged[index]
            if merged in out and abs(out[merged] - value) > OF.TOL:
                raise NotApplicable("%s are pieces of one face and cannot move by different distances"
                                    % _names(self.to_original[merged]))
            out[merged] = value
        return out

    def name(self, index, prefer=()):
        pieces = self.to_original.get(index) or [index]
        for piece in pieces:
            if piece in prefer:
                return "Face%d" % piece
        return "Face%d" % pieces[0]

    def text(self, message, prefer=()):
        import re
        return re.sub(r"Face(\d+)", lambda m: self.name(int(m.group(1)), prefer), message or "")

    def back(self, indices):
        return sorted(set(piece for index in indices for piece in self.to_original.get(index, [index])))

    def refused(self, exc, prefer):
        if isinstance(exc, BlendRefused):
            return BlendRefused(self.text(exc.message, prefer), self.text(exc.hint, prefer), limit=exc.limit)
        return NotApplicable(self.text(str(exc), prefer))


_SPLIT = []


def _split_of(shape):
    for cached, split in reversed(_SPLIT):
        try:
            if cached.isSame(shape):
                return split
        except Exception:
            continue
    split = None
    try:
        merged = shape.removeSplitter()
        if len(merged.Faces) < len(shape.Faces) and merged.isValid() and len(merged.Solids) == len(shape.Solids) \
                and abs(merged.Volume - shape.Volume) <= 1e-9 * max(1.0, abs(shape.Volume)):
            merged = OF.read_back(merged)
            boxes = []
            for face in merged.Faces:
                box = OF.exact_box(face)
                box.enlarge(1e-4)
                boxes.append(box)
            to_merged = {}
            for i, face in enumerate(shape.Faces, 1):
                points = OF.samples(face, 3)
                hits = [j for j, whole in enumerate(merged.Faces, 1)
                        if points and kind(whole) == kind(face) and all(boxes[j - 1].isInside(p) for p, _n in points)
                        and all(whole.distToShape(Part.Vertex(p))[0] <= ON_SURFACE for p, _n in points)]
                if len(hits) != 1:
                    raise ValueError("Face%d lies on %d merged faces" % (i, len(hits)))
                to_merged[i] = hits[0]
            split = _Split(merged, to_merged)
    except Exception as exc:
        App.Console.PrintLog("[HD] blends: the split faces were not merged: %s\n" % exc)
        split = None
    _SPLIT.append((shape, split))
    del _SPLIT[:-KEEP]
    return split


def chain(shape, full, picks):
    shape = OF.plain(shape)
    split = _split_of(shape)
    if split is None:
        return _chain(shape, full, picks)
    prefer = list(picks)
    try:
        result, info = _chain(split.merged, split.indices(dict(full)),
                              split.indices(dict((i, full.get(i, 0.0)) for i in picks)))
    except (BlendRefused, NotApplicable) as exc:
        raise split.refused(exc, prefer)
    return result, dict(info, removed=split.back(info.get("removed", ())), dropped=split.back(info.get("dropped", ())))


def roll(shape, offsets, radius_of=None):
    shape = OF.plain(shape)
    split = _split_of(shape)
    if split is None:
        return _roll(shape, offsets, radius_of)
    prefer = list(offsets) + list(radius_of or {})
    try:
        result, info = _roll(split.merged, split.indices(dict(offsets)), split.indices(dict(radius_of or {})))
    except (BlendRefused, NotApplicable) as exc:
        raise split.refused(exc, prefer)
    return result, dict(info, removed=split.back(info.get("removed", ())))


def _chain(shape, full, picks):
    started = time.perf_counter()
    blends, corners = recognise(shape, list(full))
    network = set(blends) | set(corners)
    inside = [i for i in full if i in network]
    if not inside:
        raise NotApplicable("no fillet in the tangent chain")
    remove = removal_set(shape, set(i for i in inside if i in blends) or set(inside), blends, corners)
    if any(i not in full for i in remove):
        raise NotApplicable("a fillet tangent to the chain is not in it")
    picks_named = _names(picks)
    targets = []
    for i in sorted(remove):
        if i not in blends:
            continue
        a, b = blends[i]["supports"]
        if a not in full or b not in full or abs(full[a] - full[b]) > OF.TOL:
            raise NotApplicable("the faces of fillet Face%d move by different distances" % i)
        distance = full[a]
        radius = offset_radius(blends[i], distance)
        if i in picks and radius <= OF.TOL:
            raise BlendRefused("Moving Face%d that far would make its radius %s" % (i, OF._mm(radius)),
                               "Face%d can move less than %s that way: use a smaller distance" % (i, OF._mm(blends[i]["radius"])),
                               limit=blends[i]["radius"])
        targets.append((i, _target_surface(shape, a, distance), _target_surface(shape, b, distance), radius))
    healed = _heal(shape, remove)
    faces = dict((i, d) for i, d in full.items() if i not in remove)
    moved, renamer = _move_healed(shape, healed, faces, picks_named)
    result, rounded, dropped, moved = _round_again(moved, targets, renamer, picks_named)
    _check(shape, moved, result, rounded, picks_named)
    return result, {"removed": sorted(remove), "dropped": dropped, "ms": (time.perf_counter() - started) * 1000.0}


def _roll(shape, offsets, radius_of=None):
    started = time.perf_counter()
    radius_of = dict(radius_of or {})
    near = list(offsets) + list(radius_of)
    blends, corners = recognise(shape, near)
    picked = [i for i in offsets if i in blends or i in corners]
    if picked:
        raise BlendRefused("%s %s a fillet: keeping the fillets' radius moves the faces next to it"
                           % (_names(picked), "is" if len(picked) == 1 else "are"),
                           "Pick the faces next to it, or change its radius alone")
    missing = [i for i in radius_of if i not in blends]
    if missing:
        raise NotApplicable("%s is not a fillet" % _names(missing))
    seeds = set(i for i, b in blends.items() if any(s in offsets for s in b["supports"])) | set(radius_of)
    if not seeds:
        raise NotApplicable("no fillet next to the picked faces")
    remove, blends = _with_corner_mates(shape, removal_set(shape, seeds, blends, corners), blends, corners)
    picks_named = _names(list(offsets) or list(radius_of))
    targets = []
    for i in sorted(remove):
        if i not in blends:
            continue
        a, b = blends[i]["supports"]
        targets.append((i, _target_surface(shape, a, offsets.get(a, 0.0)), _target_surface(shape, b, offsets.get(b, 0.0)),
                        radius_of.get(i, blends[i]["radius"])))
    healed = _heal(shape, remove)
    moved, renamer = _move_healed(shape, healed, dict(offsets), picks_named)
    result, rounded, _dropped, moved = _round_again(moved, targets, renamer, picks_named)
    _check(shape, moved, result, rounded, picks_named)
    return result, {"removed": sorted(remove), "ms": (time.perf_counter() - started) * 1000.0}


def refil(shape, index, radius):
    if radius <= OF.TOL:
        raise BlendRefused("the radius of Face%d would be %s mm" % (index, OF._mm(radius)), "Use a smaller distance")
    return roll(shape, {}, {index: radius})
