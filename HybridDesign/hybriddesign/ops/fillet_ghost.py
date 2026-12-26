# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The Fillet panel's ghost - the material a fillet adds and removes - computed around each blend."""
import time

import FreeCAD as App


MARGIN_FACTORS = (2.0, 8.0)

LOCAL_MIN_FACES = 30
SURFACE_TOL = 1e-7
ON_TOL = 1e-6
TOUCH = 1e-4
COMPACT = 2.0
LAST = {}


def differences(after, before, edges, margins=None):
    from hybriddesign.ops import press_pull
    LAST.clear()
    started = time.perf_counter()
    local = None
    try:
        faces = len(before.Faces)
    except Exception:
        faces = 0
    if faces < LOCAL_MIN_FACES:
        LAST["why"] = "a part of %d faces: the general fuse is the cheaper way" % faces
    else:
        try:
            local = local_differences(after, before, edges, margins=margins)
        except Exception as exc:
            LAST["why"] = "the local method failed: %s" % exc
    LAST["local_s"] = time.perf_counter() - started
    if local is not None:
        LAST["method"] = "local"
        return local
    LAST["method"] = "full"
    return press_pull.differences(after, before)


def local_differences(after, before, edges, margins=None):
    from hybriddesign.ops import offset_face
    after, before = offset_face.plain(after), offset_face.plain(before)
    LAST.pop("why", None)
    radius = max(float(r) for _i, r in edges)
    if margins is None:
        margins = tuple(factor * radius for factor in MARGIN_FACTORS)
    phases = LAST.setdefault("phases", {})
    started = time.perf_counter()
    blends = blend_faces(after, before)
    phases["blend_faces_s"] = time.perf_counter() - started
    if not blends:
        LAST["why"] = "no blend face"
        return None
    all_edges = before.Edges
    rounded = [all_edges[int(index) - 1] for index, _radius in edges]
    for margin in margins:
        answer = _within(after, before, blends + rounded, margin)
        if answer is not None:
            LAST["margin"] = margin
            return answer
    return None


def blend_faces(after, before):
    candidates = [(face, _grown(face.BoundBox, 1e-3)) for face in before.Faces]
    out = []
    for face in after.Faces:
        box = face.BoundBox
        if not any(other_box.intersect(box) and _same_surface(face, other)
                   for other, other_box in candidates):
            out.append(face)
    return out


def _grown(box, by):
    box = App.BoundBox(box)
    box.enlarge(by)
    return box


def _same_surface(face, other):
    try:
        mine, theirs = face.Surface, other.Surface
    except Exception:
        return False
    if type(mine) is not type(theirs):
        return False
    try:
        u0, u1, v0, v1 = face.ParameterRange
        for a in (0.1, 0.5, 0.9):
            for b in (0.1, 0.5, 0.9):
                point = mine.value(u0 + a * (u1 - u0), v0 + b * (v1 - v0))
                if (theirs.value(*theirs.parameter(point)) - point).Length > SURFACE_TOL:
                    return False
    except Exception:
        return False
    return True


def _boxes(shapes, margin):
    boxes = [_grown(shape.BoundBox, margin) for shape in shapes]
    boxes.sort(key=lambda b: -(b.XLength * b.YLength * b.ZLength))
    kept = []
    for box in boxes:
        if not any(big.isInside(box) for big in kept):
            kept.append(box)
    return kept


def _groups(boxes):
    order = sorted(range(len(boxes)), key=lambda i: boxes[i].XMin)
    parent = list(range(len(boxes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    grown = [_grown(box, TOUCH) for box in boxes]
    for position, i in enumerate(order):
        for j in order[position + 1:]:
            if grown[j].XMin > grown[i].XMax:
                break
            if grown[i].intersect(grown[j]):
                parent[find(j)] = find(i)
    groups = {}
    for i in range(len(boxes)):
        groups.setdefault(find(i), []).append(boxes[i])
    return list(groups.values())


def _volume(box):
    return box.XLength * box.YLength * box.ZLength


def _compact(boxes):
    while True:
        groups = _groups(boxes)
        out, changed = [], False
        for group in groups:
            if len(group) > 1:
                whole = App.BoundBox(group[0])
                for box in group[1:]:
                    whole.add(box)
                if _volume(whole) <= COMPACT * sum(_volume(box) for box in group):
                    out.append(whole)
                    changed = True
                    continue
            out.extend(group)
        boxes = out
        if not changed:
            return groups


def _solid_of(boxes):
    import Part
    solids = [Part.makeBox(b.XLength, b.YLength, b.ZLength, App.Vector(b.XMin, b.YMin, b.ZMin)) for b in boxes]
    return solids[0] if len(solids) == 1 else solids[0].fuse(solids[1:])


def _within(after, before, shapes, margin):
    import Part
    phases = LAST.setdefault("phases", {})
    started = time.perf_counter()
    boxes = _boxes(shapes, margin)
    regions = []
    for group in _compact(boxes):
        walls = set()
        for b in group:
            walls.update(((0, b.XMin), (0, b.XMax), (1, b.YMin), (1, b.YMax), (2, b.ZMin), (2, b.ZMax)))
        for solid in _solid_of(group).Solids:
            regions.append((solid, walls))
    tool = Part.Compound([solid for solid, _walls in regions])
    phases["boxes_s"] = phases.get("boxes_s", 0.0) + time.perf_counter() - started
    started = time.perf_counter()
    near_before, near_after = before.common(tool), after.common(tool)
    phases["common_s"] = phases.get("common_s", 0.0) + time.perf_counter() - started
    started = time.perf_counter()
    owners = _Owners(regions)
    sides = {}
    for side, shape in ((0, near_before), (1, near_after)):
        for solid in shape.Solids:
            sides.setdefault(owners.of(solid), ([], []))[side].append(solid)
    join, cut = [], []
    merged = {}
    for key, (mine_before, mine_after) in sides.items():
        merged.setdefault(owners.find(key), ([], []))
        merged[owners.find(key)][0].extend(mine_before)
        merged[owners.find(key)][1].extend(mine_after)
    phases["owners_s"] = phases.get("owners_s", 0.0) + time.perf_counter() - started
    LAST["groups"] = len(merged)
    for key, (mine_before, mine_after) in merged.items():
        members = owners.members(key)
        began = time.perf_counter()
        added, removed = _sorted(mine_after, mine_before)
        phases["fuse_sort_s"] = phases.get("fuse_sort_s", 0.0) + time.perf_counter() - began
        began = time.perf_counter()
        touches = any(_touches_wall(piece, members) for piece in added + removed)
        phases["walls_s"] = phases.get("walls_s", 0.0) + time.perf_counter() - began
        if touches:
            LAST["why"] = "a region reaches the boundary of its box (margin %g mm)" % margin
            return None
        join.extend(added)
        cut.extend(removed)
    parts = []
    for pieces in (join, cut):
        shape = Part.Compound(pieces) if pieces else None
        parts.append(shape if shape is not None and shape.Volume > 1e-9 else None)
    return parts[0], parts[1]


class _Owners(object):
    def __init__(self, regions):
        self.regions = regions
        self.boxes = [_grown(solid.BoundBox, ON_TOL) for solid, _walls in regions]
        self.parent = list(range(len(regions)))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def of(self, solid):
        box = solid.BoundBox
        candidates = [i for i, b in enumerate(self.boxes) if b.isInside(box)]
        if len(candidates) != 1:
            point = solid.Vertexes[0].Point
            candidates = [i for i in (candidates or range(len(self.regions)))
                          if self.regions[i][0].isInside(point, ON_TOL, True)]
        if not candidates:
            raise ValueError("a local solid outside every box")
        for other in candidates[1:]:
            self.parent[self.find(other)] = self.find(candidates[0])
        return candidates[0]

    def members(self, key):
        return [self.regions[i] for i in range(len(self.regions)) if self.find(i) == key]


def _sorted(after_solids, before_solids):
    import Part
    from hybriddesign.ops import press_pull
    if not after_solids or not before_solids:
        return list(after_solids), list(before_solids)
    after = after_solids[0] if len(after_solids) == 1 else Part.Compound(after_solids)
    before = before_solids[0] if len(before_solids) == 1 else Part.Compound(before_solids)
    fused, _map = before.generalFuse([after])
    added, removed = [], []
    for piece in fused.Solids:
        point = press_pull._inside_point(piece)
        if point is None:
            raise ValueError("a fragment with no inside point")
        in_after, in_before = after.isInside(point, 1e-9, False), before.isInside(point, 1e-9, False)
        if in_after and not in_before:
            added.append(piece)
        elif in_before and not in_after:
            removed.append(piece)
    return added, removed


def _on_boundary(point, regions):
    return any(solid.isInside(point, ON_TOL, True) and not solid.isInside(point, ON_TOL, False)
               for solid, _walls in regions)


def _touches_wall(piece, regions):
    from hybriddesign.ops import offset_face
    walls = set()
    for _solid, region_walls in regions:
        walls.update(region_walls)
    for vertex in piece.Vertexes:
        point = vertex.Point
        coordinates = (point.x, point.y, point.z)
        if any(abs(coordinates[i] - c) <= ON_TOL for i, c in walls) and _on_boundary(point, regions):
            return True
    for face in piece.Faces:
        axis = _axis_plane(face)
        if axis is None:
            continue
        index, coordinate = axis
        if not any(i == index and abs(c - coordinate) <= ON_TOL for i, c in walls):
            continue
        samples = offset_face.samples(face, 1)
        if not samples:
            return True
        if _on_boundary(samples[0][0], regions):
            return True
    return False


def _axis_plane(face):
    import Part
    surface = face.Surface
    if not isinstance(surface, Part.Plane):
        return None
    normal, position = surface.Axis, surface.Position
    for index, component in enumerate((normal.x, normal.y, normal.z)):
        if abs(abs(component) - 1.0) <= 1e-12:
            return index, (position.x, position.y, position.z)[index]
    return None
