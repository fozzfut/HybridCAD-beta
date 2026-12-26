# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Which feature made a face: the answer the Objects field of a FEATURE pattern needs."""
from collections import OrderedDict

import FreeCAD as App
import Part

from hybriddesign.ops import context, geometry, group_hooks

TRANSFORMED_TYPE = "PartDesign::Transformed"
MULTI_TYPE = group_hooks.MULTI_TYPE
ADDSUB_TYPE = "PartDesign::FeatureAddSub"
DRESSUP_TYPE = "PartDesign::DressUp"
FEATURE_TYPE = "PartDesign::Feature"
BASE_TYPE = "PartDesign::FeatureBase"
GROUP_SOURCE = group_hooks.GROUP_SOURCE
FOREIGN = "foreign"
TOL = 1e-6
TOOL_MARGIN = 1e-3
MAX_HOPS = 100000
EPS = 1e-7

NEAR = 1e-4
INDEX_SIZE = 8
ON_BAND = 1e-9
INNER_TOL = 1e-3


STEP_COMPARE = {"PartDesign::LinearPattern": ("Direction", "Mode", "Length", "Offset", "Occurrences", "Reversed",
                                              "Spacings", "Direction2", "Mode2", "Length2", "Offset2",
                                              "Occurrences2", "Reversed2", "Spacings2"),
                "PartDesign::PolarPattern": ("Axis", "Mode", "Angle", "Offset", "Occurrences", "Reversed",
                                             "Spacings"),
                "PartDesign::Mirrored": ("MirrorPlane",)}


def _derived(obj, type_id):
    try:
        return obj.isDerivedFrom(type_id)
    except Exception:
        return False


def is_transformed(obj):
    return _derived(obj, TRANSFORMED_TYPE)


def is_group(obj):
    return is_transformed(obj) and bool(list(getattr(obj, "Originals", []) or []))


def step_owner(obj):
    for parent in getattr(obj, "InList", []) or []:
        if getattr(parent, "TypeId", "") == MULTI_TYPE and obj in list(parent.Transformations):
            return parent
    return None


def group_steps(group):
    return list(group.Transformations) if group.TypeId == MULTI_TYPE else [group]


def group_count(group):
    n = 1
    for step in group_steps(group):
        if step.TypeId == "PartDesign::Mirrored":
            n *= 2
        elif step.TypeId == "PartDesign::LinearPattern":
            n *= max(1, int(step.Occurrences)) * max(1, int(getattr(step, "Occurrences2", 1)))
        else:
            n *= max(1, int(getattr(step, "Occurrences", 1)))
    return n


def root_step(step):
    hops = 0
    while step is not None and GROUP_SOURCE in getattr(step, "PropertiesList", []) and hops < 64:
        source = getattr(step, GROUP_SOURCE, None)
        if source is None:
            break
        step, hops = source, hops + 1
    return step


def _value(obj, prop):
    v = getattr(obj, prop, None)
    if hasattr(v, "Value"):
        return round(float(v.Value), 9)
    if isinstance(v, (list, tuple)):
        out = []
        for x in v:
            if hasattr(x, "Name"):
                out.append(x.Name)
            elif isinstance(x, (list, tuple)):
                out.append(tuple(x))
            elif isinstance(x, float):
                out.append(round(x, 9))
            else:
                out.append(x)
        return tuple(out)
    if hasattr(v, "Name"):
        return v.Name
    return v


def _same_step(a, b):
    if a.TypeId != b.TypeId:
        return False
    props = STEP_COMPARE.get(a.TypeId, ())
    if "Occurrences2" in props and all(int(getattr(s, "Occurrences2", 1) or 1) <= 1 for s in (a, b)):
        props = tuple(p for p in props if not p.endswith("2") or p == "Occurrences2")
    return all(_value(a, p) == _value(b, p) for p in props if p in a.PropertiesList)


def covers(big, small):
    if big is small or not (is_group(big) and is_group(small)):
        return False
    if list(big.Originals) != list(small.Originals):
        return False
    body = context.body_of(big)
    if body is None or body is not context.body_of(small):
        return False
    order = [o.Name for o in body.Group]
    if big.Name not in order or small.Name not in order or order.index(big.Name) < order.index(small.Name):
        return False
    mine = [root_step(s) for s in group_steps(big)]
    theirs = [root_step(s) for s in group_steps(small)]
    if all(any(t is m for m in mine) for t in theirs):
        return True
    lead = group_steps(big)[:len(theirs)]
    return (big.TypeId == MULTI_TYPE and len(lead) == len(theirs)
            and all(_same_step(a, b) for a, b in zip(lead, group_steps(small))))


def _index(name, prefix):
    try:
        return int(name[len(prefix):]) if name.startswith(prefix) else 0
    except ValueError:
        return 0


def _box_rows(parts):
    inf = float("inf")
    optimal = Part.Shape.optimalBoundingBox
    rows = []
    for part in parts:
        try:
            b = optimal(part, False, True)
            rows.append((b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax))
        except Exception:
            rows.append((-inf, -inf, -inf, inf, inf, inf))
    return rows


def _free_parts(shape):
    out, stack, seen = [], [shape], 0
    while stack and seen < 100000:
        s, seen = stack.pop(), seen + 1
        kind = s.ShapeType
        if kind == "Compound":
            stack.extend(s.SubShapes)
        elif kind in ("Wire", "Edge"):
            out.extend(s.Edges)
        elif kind == "Vertex":
            out.append(s)
    return out


def _meeting(rows, lo, hi, margin):
    x0, y0, z0 = lo.x - margin, lo.y - margin, lo.z - margin
    x1, y1, z1 = hi.x + margin, hi.y + margin, hi.z + margin
    return [k for k, (a, b, c, d, e, f) in enumerate(rows)
            if a <= x1 and d >= x0 and b <= y1 and e >= y0 and c <= z1 and f >= z0]


class FaceIndex(object):
    def __init__(self, shape):
        self.shape = shape
        self.faces = shape.Faces
        self.rows = _box_rows(self.faces)
        self._free = None
        try:
            self.solid = shape.ShapeType in ("Solid", "CompSolid")
        except Exception:
            self.solid = False
        self._dist = {}
        self._counts = {}
        self._probes = {}

    def near(self, lo, hi=None, margin=NEAR):
        return _meeting(self.rows, lo, lo if hi is None else hi, margin)

    def free_rows(self):
        if self._free is None:
            try:
                parts = _free_parts(self.shape) if self.shape.ShapeType == "Compound" else []
            except Exception:
                parts = []
            self._free = (parts, _box_rows(parts))
        return self._free

    def distance(self, k, point):
        key = (k, round(point.x, 9), round(point.y, 9), round(point.z, 9))
        if key not in self._dist:
            if len(self._dist) > 4096:
                self._dist.clear()
            try:
                self._dist[key] = self.faces[k].distToShape(Part.Vertex(point))[0]
            except Exception:
                self._dist[key] = None
        return self._dist[key]

    def count(self, prefix):
        if prefix not in self._counts:
            try:
                self._counts[prefix] = int(self.shape.countElement(prefix))
            except Exception:
                self._counts[prefix] = len(getattr(self.shape, prefix + ("es" if prefix == "Vertex" else "s")))
        return self._counts[prefix]

    def nearest(self, point):
        found = []
        for k in self.near(point):
            d = self.distance(k, point)
            if d is not None:
                found.append((k, d))
        if not found:
            return []
        least = min(d for _k, d in found)
        if least > 10 * TOL:
            return []
        parts, rows = self.free_rows()
        for j in _meeting(rows, point, point, NEAR):
            try:
                least = min(least, parts[j].distToShape(Part.Vertex(point))[0])
            except Exception:
                continue
        if self.solid and least > ON_BAND and self._inside(point):
            return self._last_vertex_faces(point)
        return [(self.faces[k], d) for k, d in found if d <= least + EPS]

    def _inside(self, point):
        try:
            return bool(self.shape.isInside(point, INNER_TOL, False))
        except Exception:
            return False

    def _last_vertex_faces(self, point):
        try:
            last = self.shape.getElement("Vertex%d" % self.count("Vertex"))
            out = []
            for f in self.shape.ancestorsOfType(last, Part.Face):
                if not any(f.isSame(g) for g, _d in out):
                    out.append((f, f.distToShape(Part.Vertex(point))[0]))
            return out
        except Exception:
            return []


_INDEXES = OrderedDict()


def face_index(shape):
    try:
        key = shape.hashCode()
    except Exception:
        key = None
    bucket = _INDEXES.get(key)
    if bucket is not None:
        for idx in bucket:
            try:
                if idx.shape.isEqual(shape):
                    _INDEXES.move_to_end(key)
                    return idx
            except Exception:
                continue
    idx = FaceIndex(shape)
    _INDEXES.setdefault(key, []).append(idx)
    _INDEXES.move_to_end(key)
    while sum(len(b) for b in _INDEXES.values()) > INDEX_SIZE:
        _k, oldest = next(iter(_INDEXES.items()))
        oldest.pop(0)
        if not oldest:
            del _INDEXES[_k]
    return idx


def clear_index():
    _INDEXES.clear()


def adjacent_faces(shape, element):
    element = element or ""
    idx = face_index(shape)
    if element.startswith("Face"):
        return [element] if 0 < _index(element, "Face") <= len(idx.faces) else []
    for prefix in ("Edge", "Vertex"):
        i = _index(element, prefix)
        if i and i <= idx.count(prefix):
            sub = shape.getElement("%s%d" % (prefix, i))
            try:
                b = sub.optimalBoundingBox(False, True)
                near = idx.near(App.Vector(b.XMin, b.YMin, b.ZMin), App.Vector(b.XMax, b.YMax, b.ZMax))
            except Exception:
                near = range(len(idx.faces))
            out = []
            for k in sorted(k for k in near if k < len(idx.faces)):
                if _holds(idx.faces[k], sub, prefix):
                    out.append("Face%d" % (k + 1))
            return out
    return []


def _holds(face, sub, prefix):
    try:
        return face.findSubShape(sub)[1] > 0
    except Exception:
        children = face.Edges if prefix == "Edge" else face.Vertexes
        return any(c.isSame(sub) for c in children)


def _probe(face, point=None, index=None, k=None):
    if point is not None:
        try:
            d = index.distance(k, point) if index is not None else face.distToShape(Part.Vertex(point))[0]
            if d is not None and d < 1e-4:
                return App.Vector(point)
        except Exception:
            pass
    if index is not None and k in index._probes:
        p = index._probes[k]
        return App.Vector(p) if p is not None else None
    found = _grid_probe(face, index, k)
    if index is not None:
        index._probes[k] = App.Vector(found) if found is not None else None
    return found


def _grid_probe(face, index, k):
    u0, u1, v0, v1 = face.ParameterRange
    for fu, fv in [(0.5, 0.5)] + [(a / 6.0, b / 6.0) for a in range(1, 6) for b in range(1, 6)]:
        p = face.valueAt(u0 + fu * (u1 - u0), v0 + fv * (v1 - v0))
        if index is not None:
            d = index.distance(k, p)
            if d is not None and d <= TOL:
                return p
            continue
        try:
            if face.isInside(p, TOL, True):
                return p
        except Exception:
            continue
    return App.Vector(face.Vertexes[0].Point) if face.Vertexes else None


def _normal(face, point):
    u, v = face.Surface.parameter(point)
    return App.Vector(face.normalAt(u, v))


def _frame(obj):
    return obj.Shape.Placement.multiply(geometry.global_placement(obj).inverse())


def faces_near(shape, point):
    return [face for face, _d in face_index(shape).nearest(point)]


def has_face_at(obj, kind, point, normal):
    shape = getattr(obj, "Shape", None)
    if shape is None or point is None:
        return False
    try:
        if shape.isNull():
            return False
    except Exception:
        return False
    frame = _frame(obj)
    probe = frame.multVec(point)

    want = frame.Rotation.multVec(normal)
    idx = face_index(shape)
    for other, d in idx.nearest(probe):
        if type(other.Surface).__name__ != kind:
            continue
        if d > 10 * TOL:
            continue
        try:
            if abs(abs(_normal(other, probe).dot(want)) - 1.0) < 1e-6:
                return True
        except Exception:
            continue
    return False


def creating_feature(holder, element, point=None):
    body = holder if context.is_body(holder) else context.body_of(holder)
    if body is None:
        return None, None
    source = body.Tip if holder is body else holder
    if source is None or not hasattr(source, "Shape"):
        return None, None
    if holder is not body and not _derived(holder, FEATURE_TYPE):
        return None, None
    if not element:
        if is_group(holder):
            return holder, "group"
        if holder is not body and _derived(holder, ADDSUB_TYPE):
            return holder, "feature"
        return None, None
    shape = source.Shape
    idx = face_index(shape)
    names = adjacent_faces(shape, element)
    to_world = _frame(source).inverse()
    local = _frame(source).multVec(App.Vector(point)) if point is not None else None
    order = {o.Name: i for i, o in enumerate(body.Group)}
    best, best_rank = (None, None), -2
    for name in names:
        k = _index(name, "Face") - 1
        face = idx.faces[k]
        probe = _probe(face, local if name == element else None, idx, k)
        if probe is None:
            continue
        found = _face_creator(body, source, type(face.Surface).__name__, to_world.multVec(probe),
                              to_world.Rotation.multVec(_normal(face, probe)))
        rank = order.get(found[0].Name, -1) if found[0] is not None else (-1 if found[1] == FOREIGN else -2)
        if rank > best_rank:
            best, best_rank = found, rank
    return best


def _up_to_date(obj):
    try:
        return list(obj.State) == ["Up-to-date"]
    except Exception:
        return False


def tool_misses(body, feature, point):
    if not _derived(feature, ADDSUB_TYPE) or is_transformed(feature) or _derived(feature, DRESSUP_TYPE):
        return False
    if str(getattr(feature, "TypeId", "")).endswith("Python") or context.body_of(feature) is not body:
        return False
    base = getattr(feature, "BaseFeature", None)
    if base is None or not _up_to_date(feature) or not _up_to_date(base):
        return False
    try:
        tool = feature.AddSubShape
        if tool is None or tool.isNull() or not tool.Faces or not tool.Placement.isIdentity():
            return False

        probe = geometry.global_placement(feature).inverse().multVec(point)
        margin = TOOL_MARGIN + 10 * max(tool.getTolerance(1), feature.Shape.getTolerance(1))

        return Part.Compound(tool.Faces).distToShape(Part.Vertex(probe))[0] > margin
    except Exception:
        return False


def _face_creator(body, source, kind, point, normal):
    if not has_face_at(source, kind, point, normal):
        return None, None
    feature, hops = source, 0
    while hops < MAX_HOPS:
        if _derived(feature, BASE_TYPE):
            return None, FOREIGN
        base = getattr(feature, "BaseFeature", None)
        if base is None:
            break
        if not tool_misses(body, feature, point) and not has_face_at(base, kind, point, normal):
            break
        feature, hops = base, hops + 1
    members = set(o.Name for o in body.Group)
    if feature.Name not in members or not _derived(feature, FEATURE_TYPE) or context.body_of(feature) is not body:
        return None, FOREIGN
    return feature, ("group" if is_group(feature) else "feature")


def refusal(holder, kind):
    body = holder if context.is_body(holder) else context.body_of(holder)
    label = body.Label if body is not None else getattr(holder, "Label", "?")
    if kind == FOREIGN:
        return ("This face of the body '%s' was made by no feature of it but by an imported base, a copy of the body "
                "or another body: a pattern of features will not repeat it. Pick a face of a cut or a boss, or "
                "Pattern Type: Bodies" % label)
    if holder is not body and not _derived(holder, FEATURE_TYPE):
        return ("'%s' is reference geometry or a sketch, not material of the body '%s': pick a face of a cut or a boss"
                % (getattr(holder, "Label", "?"), label))
    return "No feature of the body '%s' made this face: pick a face of a cut or a boss" % label
