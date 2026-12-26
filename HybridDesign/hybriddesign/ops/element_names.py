# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Stable names for the faces, edges and vertices of the features HybridDesign builds itself."""
import bisect
import math

import FreeCAD as App

from hybriddesign.ops import geometry


TOL = 1e-6


def _unit(v):
    v = App.Vector(v)
    return v.normalize() if v.Length > 0 else v


def _axis_line(point, axis):
    axis = _unit(axis)
    for c in axis:
        if abs(c) > 1e-9:
            if c < 0:
                axis = axis * -1.0
            break
    point = App.Vector(point)
    return axis, point - axis * point.dot(axis)


def surface_key(face):
    surface = face.Surface
    kind = surface.TypeId[10:]
    turned = -1.0 if face.Orientation == "Reversed" else 1.0
    try:
        if kind == "Plane":
            n = _unit(surface.normal(0.0, 0.0)) * turned
            return "Plane", 1, (n.x, n.y, n.z, n.dot(App.Vector(surface.Position)))
        if kind not in ("Cylinder", "Cone", "Sphere", "Toroid"):
            return None
        u0, u1, v0, v1 = face.ParameterRange
        u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
        point, normal = surface.value(u, v), face.normalAt(u, v)
        if kind == "Sphere":
            c = App.Vector(surface.Center)
            return kind, 1 if normal.dot(point - c) > 0 else -1, (c.x, c.y, c.z, surface.Radius)
        axis, foot = _axis_line(surface.Center, surface.Axis)
        if kind == "Cylinder":
            side = 1 if normal.dot(point - foot - axis * (point - foot).dot(axis)) > 0 else -1
            return kind, side, tuple(axis) + tuple(foot) + (surface.Radius,)
        if kind == "Toroid":
            c = App.Vector(surface.Center)
            radial = point - c - axis * (point - c).dot(axis)
            side = 1 if normal.dot(point - c - _unit(radial) * surface.MajorRadius) > 0 else -1
            return kind, side, tuple(axis) + tuple(c) + (surface.MajorRadius, surface.MinorRadius)
        apex = App.Vector(surface.Apex)
        way = _unit(point - apex)
        axis = axis if way.dot(axis) > 0 else axis * -1.0
        side = 1 if normal.dot(way.cross(axis).cross(way) * -1.0) > 0 else -1
        return kind, side, tuple(axis) + tuple(apex) + (abs(surface.SemiAngle),)
    except Exception:
        return None


def moved_key(key, distance):
    if key is None:
        return None
    kind, side, n = key
    if kind == "Plane":
        return kind, side, n[:3] + (n[3] + distance,)
    if kind == "Cone":
        apex = App.Vector(*n[3:6]) - App.Vector(*n[:3]) * (side * distance / math.sin(n[6]))
        return kind, side, n[:3] + tuple(apex) + (n[6],)
    radius = n[-1] + side * distance
    return (kind, side, n[:-1] + (radius,)) if radius > TOL else None


WEIGHTS = (0.731, 0.577, 0.413, 0.297, 0.193, 0.127, 0.089, 0.061)


def _weight(numbers):
    return sum(w * n for w, n in zip(WEIGHTS, numbers))


class _Numbers(object):
    def __init__(self, shapes):
        self.rows = {}
        for i, shape in enumerate(shapes):
            self.rows.setdefault(shape.hashCode(), []).append((shape, i))

    def of(self, shape):
        rows = self.rows.get(shape.hashCode(), ())
        if len(rows) == 1:
            return rows[0][1]
        return next((i for other, i in rows if other.isSame(shape)), None)


class Elements(object):
    def __init__(self, shape):
        self.shape = shape
        self.faces, self.edges, self.vertices = shape.Faces, shape.Edges, shape.Vertexes
        self.keys = [surface_key(f) for f in self.faces]
        self.by_kind = {}
        for i, key in enumerate(self.keys):
            if key is not None:
                self.by_kind.setdefault(key[:2], []).append((_weight(key[2]), i))
        for rows in self.by_kind.values():
            rows.sort()
        self._around = None
        self._boxes = {}
        self._points = {}

    def on(self, key):
        if key is None:
            return []
        n, rows = key[2], self.by_kind.get(key[:2], [])
        near, reach = _weight(n), sum(WEIGHTS) * TOL
        found = rows[bisect.bisect_left(rows, (near - reach, -1)):bisect.bisect_right(rows, (near + reach, len(self.keys)))]
        return sorted(i for _w, i in found if all(abs(a - b) <= TOL for a, b in zip(self.keys[i][2], n)))

    def box(self, i):
        if i not in self._boxes:
            face = self.faces[i]
            self._boxes[i] = face.BoundBox if self.keys[i] is None else face.optimalBoundingBox(False, False)
        return self._boxes[i]

    def points(self, i):
        if i not in self._points:
            from hybriddesign.ops import offset_face
            self._points[i] = offset_face.samples(self.faces[i], 4)
        return self._points[i]

    def holds(self, i, point):
        import Part
        try:
            return self.faces[i].distToShape(Part.Vertex(point))[0] <= TOL
        except Exception:
            return False

    def _look_around(self):
        if self._around is None:
            edges, vertices = _Numbers(self.edges), _Numbers(self.vertices)
            of_face = [set(edges.of(e) for e in face.Edges) for face in self.faces]
            at_edge = [set() for _e in self.edges]
            for i, mine in enumerate(of_face):
                for e in mine:
                    at_edge[e].add(i)
            at_vertex = [set() for _v in self.vertices]
            for e, edge in enumerate(self.edges):
                for vertex in edge.Vertexes:
                    at_vertex[vertices.of(vertex)] |= at_edge[e]
            self._around = of_face, at_edge, at_vertex
        return self._around

    @property
    def at_edge(self):
        return self._look_around()[1]

    @property
    def at_vertex(self):
        return self._look_around()[2]

    def neighbours(self, i):
        of_face, at_edge, _at_vertex = self._look_around()
        return set(j for e in of_face[i] for j in at_edge[e] if j != i)


_READ = []
READ_KEEP = 6


def elements_of(shape):
    from hybriddesign.ops import offset_face
    for known, elements in _READ:
        if known.isSame(shape):
            return elements
    elements = Elements(offset_face.plain(shape))
    _READ.append((shape, elements))
    del _READ[:-READ_KEEP]
    return elements


def _as_it_was(result, j, base, candidates, shift=0.0):
    box = result.box(j)
    low, high = [box.getPoint(k) for k in (4, 2)]
    if shift:
        n = App.Vector(*result.keys[j][2][:3]) * shift if result.keys[j][0] == "Plane" else None
        if n is None:
            return None
        low, high = low - n, high - n
    same = []
    for i in candidates:
        other = base.box(i)
        if (other.getPoint(4) - low).Length <= TOL and (other.getPoint(2) - high).Length <= TOL:
            same.append(i)
    return same[0] if len(same) == 1 else None


def _nearest(result, j, base, candidates, shift=0.0):
    if len(candidates) < 2:
        return candidates[0] if candidates else None
    known = _as_it_was(result, j, base, candidates, shift)
    if known is not None:
        return known
    points = [(p - n * shift) for p, n in result.points(j)]
    for i in candidates:
        if any(base.holds(i, p) for p in points):
            return i
    for i in candidates:
        if any(result.holds(j, p + n * shift) for p, n in base.points(i)):
            return i
    centre = result.box(j).Center
    return min(candidates, key=lambda i: (base.box(i).Center - centre).Length)


def sources(result, base, moved=None, edges=()):
    same, made = {}, {}
    moved = {i - 1: d for i, d in (moved or {}).items() if abs(d) > TOL}
    for i, d in moved.items():
        for j in result.on(moved_key(base.keys[i], d)):
            if j not in same and (len(result.on(result.keys[j])) == 1 or _nearest(
                    result, j, base, [k for k in base.on(base.keys[i]) if moved.get(k) == d], d) == i):
                same[j] = i
    for j, key in enumerate(result.keys):
        if j in same:
            continue
        if key is not None:
            i = _nearest(result, j, base, [i for i in base.on(key) if i not in moved])
            if i is not None:
                same[j] = i
        else:
            for i in range(len(base.faces)):
                if base.keys[i] is None and base.box(i).intersect(result.box(j)) and any(
                        base.holds(i, p) for p, _n in result.points(j)):
                    same[j] = i
                    break
    left = [j for j in range(len(result.faces)) if j not in same and j not in made]
    if left:
        _between(result, base, same, made, left, edges)
    return same, made


def _between(result, base, same, made, left, edges):
    rounded = dict((number, base.at_edge[number - 1]) for number in edges if number <= len(base.at_edge))
    kept = set(same.values())
    gone = [i for i in range(len(base.faces)) if i not in kept]
    for j in left:
        near = set(same[k] for k in result.neighbours(j) if k in same)
        hits = [number for number, two in rounded.items() if len(two) == 2 and two <= near]
        if len(hits) == 1:
            made[j] = hits[0]
            continue
        kind = result.faces[j].Surface.TypeId
        hits = [i for i in gone if near and base.faces[i].Surface.TypeId == kind and base.neighbours(i) == near]
        if len(hits) == 1:
            same[j] = hits[0]


def _place(element):
    try:
        if element.ShapeType == "Vertex":
            return element.Point
        return element.valueAt((element.FirstParameter + element.LastParameter) / 2.0)
    except Exception:
        return element.BoundBox.Center


def lower(result, base, same, made, kind):
    at_here, at_there = (result.at_edge, base.at_edge) if kind == "Edge" else (result.at_vertex, base.at_vertex)
    here, there = (result.edges, base.edges) if kind == "Edge" else (result.vertices, base.vertices)
    known = {}
    for i, faces in enumerate(at_there):
        known.setdefault(frozenset(faces), []).append(i)
    pairs, new = [], []
    for j, faces in enumerate(at_here):
        if not faces or any(f not in same and f not in made for f in faces):
            continue
        candidates = known.get(frozenset(same[f] for f in faces), ()) if all(f in same for f in faces) else ()
        if len(candidates) > 1:
            place = _place(here[j])
            candidates = [min(candidates, key=lambda i: (_place(there[i]) - place).Length)]
        if candidates:
            pairs.append((candidates[0], j))
        else:
            new.append((sorted(set(("Face", same[f]) if f in same else ("Edge", made[f] - 1) for f in faces)), j))
    return pairs, new


def _names_of(obj):
    from hybriddesign.ops import fillet_feature, offset_face, scale
    return {fillet_feature.KIND: fillet_feature, fillet_feature.CHAMFER_KIND: fillet_feature, offset_face.KIND: offset_face,
            scale.KIND: scale}.get(getattr(obj, "HDKind", ""))


def _built_order(doc, names):
    order, seen = [], set()
    for name in names:
        ahead = [(name, False)]
        while ahead:
            name, built = ahead.pop()
            if built:
                order.append(doc.getObject(name))
            elif name not in seen:
                seen.add(name)
                ahead.append((name, True))
                ahead.extend((o.Name, False) for o in doc.getObject(name).OutList if o.Document is doc and o.Name in names)
    return order


def name_saved(doc):
    from hybriddesign.ops import face_follow
    objects = doc.Objects
    if not any(o.TypeId == "PartDesign::FeaturePython" and _names_of(o) and not o.Shape.isNull()
               and not o.Shape.ElementMapSize for o in objects):
        return
    touched = set(o.Name for o in objects if "Touched" in o.State)
    above = set(o.Name for name in touched for o in [doc.getObject(name)] + doc.getObject(name).InListRecursive
                if o.Document is doc)
    order = _built_order(doc, above)
    held = set()
    for obj in reversed(order):
        if obj.Name in held or any(o.Name in held for o in obj.InList if o.Document is doc) or any(
                ref[1] is obj for o in dict.fromkeys(obj.InList) for ref in face_follow._refs(o)):
            held.add(obj.Name)
    changed = set()
    for obj in order:
        if obj.Name in held and hasattr(obj, "Shape") and not obj.Shape.isNull() and "Invalid" not in obj.State:
            try:
                if _name_one(obj, any(o.Name in changed for o in obj.OutList if o.Document is doc)):
                    changed.add(obj.Name)
            except Exception as exc:
                App.Console.PrintLog("[HD] %s: its saved shape got no names: %s: %s\n" % (obj.Label, type(exc).__name__, exc))


def _name_one(obj, base_changed):
    module = _names_of(obj)
    if module is None:
        return base_changed and obj.TypeId.startswith(("PartDesign::", "Part::")) and obj.recompute()
    if obj.Shape.ElementMapSize and not base_changed:
        return False
    how = getattr(module, "NAMING", None)
    if how is None:
        found = module.rows(obj)
        if any(row.current is None for row in found):
            return False
        module.settle(obj, found)
        how = module.naming(obj, found)
    named = carry(obj, obj.Shape, *how)
    if not named.ElementMapSize:
        return False
    obj.Shape = named
    return True


def give(obj, result, code, how):
    named = carry(obj, result, code, how)
    obj.Shape = named
    for known, elements in _READ:
        if known.isSame(named):
            _READ.append((obj.Shape, elements))
            del _READ[:-READ_KEEP]
            return


def carry(obj, result, code, how):
    import Part
    kinds = (("Face", "Faces"), ("Edge", "Edges"), ("Vertex", "Vertexes"))
    try:
        source = obj.BaseFeature.Shape
        if result is None or result.isNull() or source.isNull():
            return result
        if result.ElementMapSize or result.Hasher is not None:
            result = geometry.unnamed_same(result)
        if not source.ElementMapSize:
            return result
        out = Part.Shape(result)
        out.Tag, out.Hasher = obj.ID, source.Hasher
        named = dict((kind, getattr(source, many)) for kind, many in kinds)
        if how.get("whole"):
            mine = dict((kind, getattr(out, many)) for kind, many in kinds)
            if any(len(named[kind]) != len(mine[kind]) for kind, _many in kinds):
                return result
            out.mapShapes([], [(a, b) for kind, _many in kinds for a, b in zip(named[kind], mine[kind])], code)
            return out
        here, there = elements_of(result), elements_of(source)
        mine = {"Face": here.faces, "Edge": here.edges, "Vertex": here.vertices}
        moved = how.get("moved")
        same, made = sources(here, there, moved() if callable(moved) else moved, how.get("edges", ()))
        kept = [("Face", i, j) for j, i in sorted(same.items())]
        new = {}
        for j, number in sorted(made.items()):
            new.setdefault(("Edge", number - 1), []).append(mine["Face"][j])
        for kind in ("Edge", "Vertex"):
            pairs, born = lower(here, there, same, made, kind)
            kept.extend((kind, i, j) for i, j in pairs)
            for parents, j in born:
                for parent in parents:
                    new.setdefault(parent, []).append(mine[kind][j])
        out.mapShapes([(named[kind][i], shapes) for (kind, i), shapes in new.items()],
                      [(named[kind][i], mine[kind][j]) for kind, i, j in kept], code)
        return out
    except Exception as exc:
        App.Console.PrintLog("[HD] %s: its elements got no names: %s: %s\n"
                             % (getattr(obj, "Label", "?"), type(exc).__name__, exc))
        return result
