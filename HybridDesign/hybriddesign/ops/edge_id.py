# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Stable identity for a picked sub-element, so a row never silently points at another edge."""
import hashlib
import math
import re

import FreeCAD as App
import Part

VERSION = "e1"

FACE_VERSION = "f1"


POINT_TOL = 1e-6

LENGTH_REL_TOL = 1e-9
LENGTH_ABS_TOL = 1e-6

AREA_REL_TOL = 1e-6


def _kind(shape_element):
    try:
        text = shape_element.Curve.TypeId
    except Exception:
        try:
            text = shape_element.Surface.TypeId
        except Exception:
            return "?"
    return str(text).rsplit("::", 1)[-1].replace("Geom", "", 1) or "?"


def _point(vector):
    return (float(vector.x), float(vector.y), float(vector.z))


def _mid(edge):
    return _point(edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0))


def _ends(edge):
    a = _point(edge.valueAt(edge.FirstParameter))
    b = _point(edge.valueAt(edge.LastParameter))
    return tuple(sorted((a, b)))


def _faces_of(shape, edge):
    try:
        faces = shape.ancestorsOfType(edge, Part.Face)
    except Exception:
        return ()
    out = []
    for face in faces:
        try:
            out.append((_kind(face), float(face.Area)))
        except Exception:
            continue
    return tuple(sorted(out))


class Signature(tuple):
    __slots__ = ()

    def __new__(cls, kind, length, mid, ends, faces=()):
        return tuple.__new__(cls, (str(kind), float(length), tuple(mid), tuple(ends), tuple(faces)))

    kind = property(lambda self: self[0])
    length = property(lambda self: self[1])
    mid = property(lambda self: self[2])
    ends = property(lambda self: self[3])
    faces = property(lambda self: self[4])


def of_edge(shape, edge):
    return Signature(_kind(edge), edge.Length, _mid(edge), _ends(edge), _faces_of(shape, edge))


def of_name(shape, name):
    try:
        edge = shape.getElement(str(name))
    except Exception:
        return None
    if getattr(edge, "ShapeType", "") != "Edge":
        return None
    return of_edge(shape, edge)


class Reader(object):
    def __init__(self, shape):
        self.shape = shape
        self._faces = {}

    def _face_row(self, face):
        bucket = self._faces.setdefault(face.hashCode(), [])
        for held, row in bucket:
            if held.isSame(face):
                return row
        row = (_kind(face), float(face.Area))
        bucket.append((face, row))
        return row

    def _faces_of(self, edge):
        try:
            faces = self.shape.ancestorsOfType(edge, Part.Face)
        except Exception:
            return ()
        out = []
        for face in faces:
            try:
                out.append(self._face_row(face))
            except Exception:
                continue
        return tuple(sorted(out))

    def of_name(self, name):
        try:
            edge = self.shape.getElement(str(name))
        except Exception:
            return None
        if getattr(edge, "ShapeType", "") != "Edge":
            return None
        return Signature(_kind(edge), edge.Length, _mid(edge), _ends(edge), self._faces_of(edge))


def _f(value):
    return repr(float(value))


def _triple(point):
    return ",".join(_f(c) for c in point)


def encode(sig, version=VERSION):
    if sig is None:
        return ""
    ends = ";".join(_triple(p) for p in sig.ends)
    faces = ";".join("%s:%s" % (kind, _f(area)) for kind, area in sig.faces)
    return "|".join([version, sig.kind, _f(sig.length), _triple(sig.mid), ends, faces])


def decode(text):
    text = str(text or "")
    if not text:
        return None
    parts = text.split("|")
    if len(parts) != 6 or parts[0] not in (VERSION, FACE_VERSION):
        return None
    try:
        kind, length, mid, ends, faces = parts[1], float(parts[2]), parts[3], parts[4], parts[5]
        mid = tuple(float(v) for v in mid.split(","))
        ends = tuple(tuple(float(v) for v in p.split(",")) for p in ends.split(";")) if ends else ()
        out = []
        for item in faces.split(";") if faces else []:
            kind_name, area = item.rsplit(":", 1)
            out.append((kind_name, float(area)))
        if len(mid) != 3:
            return None
        return Signature(kind, length, mid, ends, tuple(out))
    except Exception:
        return None


def _close(a, b, tol=POINT_TOL):
    return (abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol and abs(a[2] - b[2]) <= tol)


def _same_length(a, b):
    return abs(a - b) <= max(LENGTH_ABS_TOL, LENGTH_REL_TOL * max(abs(a), abs(b)))


def _same_faces(a, b):
    if len(a) != len(b):
        return False
    for (kind_a, area_a), (kind_b, area_b) in zip(a, b):
        if kind_a != kind_b:
            return False
        if abs(area_a - area_b) > max(LENGTH_ABS_TOL, AREA_REL_TOL * max(abs(area_a), abs(area_b))):
            return False
    return True


_INDEXES = []
_INDEX_KEEP = 4


def index(shape):
    for held, items in _INDEXES:
        try:
            if held.isSame(shape):
                return items
        except Exception:
            continue
    out = _read_index(shape)
    _INDEXES.append((shape, out))
    del _INDEXES[:-_INDEX_KEEP]
    return out


def forget_indexes():
    del _INDEXES[:], _FACE_INDEXES[:]


def _read_index(shape):
    out = []
    for position, edge in enumerate(shape.Edges, 1):
        try:
            box = edge.optimalBoundingBox(False, False)
        except Exception:
            box = edge.BoundBox
        box.enlarge(POINT_TOL)
        try:
            out.append((position, edge, _kind(edge), box, float(edge.Length), _mid(edge), _ends(edge)))
        except Exception:
            continue
    return out


def resolve(shape, sig, shape_index=None):
    if sig is None:
        return None
    items = index(shape) if shape_index is None else shape_index

    exact = [it for it in items
             if it[2] == sig.kind and it[3].isInside(_vec(sig.mid))
             and _close(it[5], sig.mid) and _same_length(it[4], sig.length)]
    if len(exact) == 1:
        return exact[0][0]
    if len(exact) > 1:
        narrowed = [it for it in exact if _same_faces(_faces_of(shape, it[1]), sig.faces)]
        return narrowed[0][0] if len(narrowed) == 1 else None

    if not sig.ends:
        return None
    ends = [it for it in items if it[2] == sig.kind and _same_length(it[4], sig.length)
            and len(it[6]) == len(sig.ends)
            and all(_close(a, b) for a, b in zip(it[6], sig.ends))]
    if len(ends) == 1:
        return ends[0][0]
    if len(ends) > 1:
        narrowed = [it for it in ends if _same_faces(_faces_of(shape, it[1]), sig.faces)]
        return narrowed[0][0] if len(narrowed) == 1 else None
    return None


def _vec(point):
    return App.Vector(point[0], point[1], point[2])


def _on_line(point, origin, direction):
    d = _vec(point) - origin
    return (d - direction * d.dot(direction)).Length <= POINT_TOL


def resolve_stretched(shape, sig, shape_index=None):
    if sig is None or sig.kind != "Line" or len(sig.ends) != 2:
        return None
    a, b = _vec(sig.ends[0]), _vec(sig.ends[1])
    direction = b - a
    if direction.Length <= POINT_TOL:
        return None
    direction.normalize()
    items = index(shape) if shape_index is None else shape_index
    hits = []
    for it in items:
        if it[2] != "Line" or len(it[6]) != 2:
            continue
        p, q = it[6]
        if not (_on_line(p, a, direction) and _on_line(q, a, direction)):
            continue
        if not any(_close(end, stored) for end in (p, q) for stored in sig.ends):
            continue
        hits.append(it)
    if len(hits) == 1:
        return hits[0][0]
    if len(hits) > 1:
        kinds = tuple(kind for kind, _area in sig.faces)
        narrowed = [it for it in hits
                    if tuple(kind for kind, _area in _faces_of(shape, it[1])) == kinds]
        return narrowed[0][0] if len(narrowed) == 1 else None
    return None


def resolve_many(shape, signatures):
    items = index(shape)
    return [resolve(shape, sig, items) for sig in signatures]


CURVE_WORDS = {"Line": "line", "Circle": "circle", "Ellipse": "ellipse", "ArcOfCircle": "arc",
               "BSplineCurve": "spline", "BezierCurve": "spline", "Hyperbola": "hyperbola",
               "Parabola": "parabola", "?": "edge"}
SURFACE_WORDS = {"Plane": "flat", "Cylinder": "round", "Cone": "conical", "Sphere": "spherical",
                 "Toroid": "toroidal", "SurfaceOfRevolution": "turned",
                 "BSplineSurface": "shaped", "BezierSurface": "shaped", "?": ""}


def describe(shape, name, sig=None):
    if sig is None:
        sig = of_name(shape, name)
    if sig is None:
        return str(name)
    kind = CURVE_WORDS.get(sig.kind, sig.kind.lower())
    text = "%s %s" % (_mm(sig.length), kind)
    faces = [SURFACE_WORDS.get(face_kind, face_kind.lower()) for face_kind, _area in sig.faces]
    faces = [word for word in faces if word]
    if len(faces) == 2:
        if faces[0] == faces[1]:
            text += " between two %s faces" % faces[0]
        else:
            text += " between a %s and a %s face" % tuple(sorted(faces))
    elif len(faces) == 1:
        text += " on a %s face" % faces[0]
    return text


def _mm(value):
    value = float(value)
    if not math.isfinite(value):
        return "?"
    text = "%.3f" % value
    text = text.rstrip("0").rstrip(".")
    return "%s mm" % (text or "0")


_NUMBER = re.compile(r"(?<![A-Za-z])(?:Edge|Face|Vertex)[0-9]")
_ID = re.compile(r"#([0-9a-f]+)")


def lasting_name(shape, name):
    try:
        mapped = shape.getElementMappedName(str(name))
        hasher = shape.Hasher
    except Exception:
        return ""
    if not isinstance(mapped, str) or not mapped:
        return ""
    todo, seen = [mapped], set()
    while todo:
        text = todo.pop()
        if _NUMBER.search(text):
            return ""
        for number in _ID.findall(text):
            if number not in seen and hasher is not None:
                seen.add(number)
                part = hasher.getID(int(number, 16))
                if part is not None and not part.IsHashed and not part.IsBinary:
                    todo.append(part.Data)
    return mapped


_AT = re.compile(r"^(#[0-9a-f]+:)([0-9a-f]+)(?=;)")


def history(base, name):
    rows = base.getElementHistory(name, True, False, False) or []
    raw = right = None

    def set_right(text):
        nonlocal raw, right
        line = re.match(r"^g(\d+)(?=;)", text)
        if line is not None and raw is not None and line.group(1) == str(int(raw, 16)):
            return "g%d" % int(right, 16) + text[line.end():]
        found = _AT.match(text)
        if found is None:
            raw = right = None
            return text
        number = found.group(2)
        right = right if raw is not None and number == str(int(raw, 16)) else number
        raw = number
        return found.group(1) + right + text[found.end():]
    out = []
    for row in rows if isinstance(rows, list) else [rows]:
        called = set_right(str(row[1]))
        out.append((row[0], called, [set_right(str(x)) for x in (row[2] if len(row) > 2 else None) or []]))
    return out


def traced(base, name, kind, pieces=False):
    from hybriddesign.ops import context, solids
    rows, bodies, between = history(base, name), [context.body_of(base)], []
    for n, row in enumerate(rows):
        obj, names, between = row[0], [row[1]] + between, row[2]
        if not hasattr(obj, "BaseFeature") or not any(context.body_of(obj) is body for body in bodies):
            continue
        if pieces and solids.is_keep_solid(obj) and getattr(obj, "Piece", False):
            source = obj.Source if obj.Source is not None else obj.BaseFeature
            if source is not None and source.TypeId == "PartDesign::FeatureBase":
                source = source.BaseFeature
            bodies.append(context.body_of(source) if source is not None else None)
        for called in names:
            found = str(obj.Shape.getElementName(called))
            if found.startswith(kind):
                yield obj, found if kind == "Face" else called, rows[n + 1][1] if n + 1 < len(rows) else ""
                break


_CHANGED = re.compile(r";:(?:M\d*;[A-Z]+|G\d*;DFT);:H[^;]*")
_TURN = re.compile(r";:G\d+(?=#)")
_LENGTH = re.compile(r"(;:H-?[0-9a-f]*):[0-9a-f]+(?=,[A-Z])")
_LEAD = re.compile(r"#([0-9a-f]+)(:[0-9a-f]+)?")
_TWIN = re.compile(r";D\d")
_LONGEST = 4000


_THROUGH = re.compile(r"(;:H-?[0-9a-f]*,[A-Z])(?:;:H-?[0-9a-f]*,[A-Z])+")
_IN = re.compile(r"(;K-?\d+);:H-?[0-9a-f]*(?=,[A-Z])")


def _told(hasher, text, known, depth=0):
    shared = False

    def one(m):
        nonlocal shared
        key = m.group(0)
        if key not in known:
            known[key] = None
            sid = hasher.getID(int(m.group(1), 16)) if depth < 60 else None
            if sid is not None and not sid.IsHashed and not sid.IsBinary:
                data, index = sid.Data, m.group(2)
                at = data.find(":;")
                if index:
                    data = data[:at + 1] + index[1:] + data[at + 1:] if at >= 0 else data + index
                known[key] = _told(hasher, data, known, depth + 1)
        if known[key] is None:
            raise ValueError(key)
        shared = shared or known[key][1]
        return known[key][0]
    if _NUMBER.search(text) or _TWIN.search(text):
        return None
    bare = _TURN.sub(";:G", _CHANGED.sub("", text))
    shared = bare != text
    try:
        out = _LEAD.sub(one, _LENGTH.sub(r"\1", bare))
    except ValueError:
        return None
    return (out, shared) if len(out) <= _LONGEST else None


def origin(shape, name, known=None, loose=False):
    hasher = shape.Hasher
    mapped = shape.getElementMappedName(str(name)) if hasher is not None else ""
    told = _told(hasher, mapped, {} if known is None else known) if isinstance(mapped, str) and mapped else None
    if told and loose:
        told = _IN.sub(r"\1", _THROUGH.sub(r"\1", told[0])), True
    return (hashlib.sha1(told[0].encode("utf-8")).hexdigest()[:20], told[1]) if told else ("", False)


def origins(shape, kind, known=None, loose=False):
    known, out = {} if known is None else known, {}
    for i in range(1, shape.countElement(kind) + 1):
        root = origin(shape, "%s%d" % (kind, i), known, loose)[0]
        if root:
            out.setdefault(root, []).append(i)
    return out


def by_name(shape, link, kept):
    link = str(link or "")
    if not kept or not link or link.startswith("?"):
        return None
    try:
        return int(link[4:]) if shape.getElementMappedName(link) == kept else None
    except Exception:
        return None


def same_edge(item, sig):
    return sig is not None and item[2] == sig.kind and _close(item[5], sig.mid) and _same_length(item[4], sig.length)


def same_face(item, sig):
    return sig is not None and item[2] == sig.kind and _same_length(item[3], sig.length) and _close(item[4], sig.mid)


def has_element_map(shape):
    try:
        return int(shape.ElementMapSize) > 0
    except Exception:
        return False


def resolve_row(shape, link_name, sig, mapped=None):
    if mapped is None:
        mapped = has_element_map(shape)
    index = resolve(shape, sig)
    if index is not None:
        return "Edge%d" % index, "geometry"
    name = str(link_name or "")
    if name and not name.startswith("?") and mapped:
        try:
            element = shape.getElement(name)
        except Exception:
            element = None
        if element is not None and getattr(element, "ShapeType", "") == "Edge":
            return name, "element map"
    index = resolve_stretched(shape, sig)
    if index is not None:
        return "Edge%d" % index, STRETCHED
    if name.startswith("?"):
        return None, "the edge %s is gone" % name[1:]
    return None, "no edge of the base matches this row any more"


STRETCHED = "geometry (the same line, one end moved)"


def _normal_of(face):
    try:
        u0, u1, v0, v1 = face.ParameterRange
        normal = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        if str(getattr(face, "Orientation", "")) == "Reversed":
            normal = normal * -1.0
        return _point(normal)
    except Exception:
        return None


def _edges_of(face):
    out = []
    for edge in face.Edges:
        try:
            out.append((_kind(edge), float(edge.Length)))
        except Exception:
            continue
    return tuple(sorted(out))


def of_face(face):
    normal = _normal_of(face)
    return Signature(_kind(face), face.Area, _point(face.CenterOfMass),
                     (normal,) if normal is not None else (), _edges_of(face))


def of_face_name(shape, name):
    try:
        face = shape.getElement(str(name))
    except Exception:
        return None
    if getattr(face, "ShapeType", "") != "Face":
        return None
    return of_face(face)


def encode_face(sig):
    return encode(sig, FACE_VERSION)


_FACE_INDEXES = []


def face_index_of(shape):
    for held, items in _FACE_INDEXES:
        try:
            if held.isSame(shape):
                return items
        except Exception:
            continue
    out = []
    for position, face in enumerate(shape.Faces, 1):
        try:
            normal = _normal_of(face)
            out.append((position, face, _kind(face), float(face.Area),
                        _point(face.CenterOfMass), (normal,) if normal is not None else ()))
        except Exception:
            continue
    _FACE_INDEXES.append((shape, out))
    del _FACE_INDEXES[:-_INDEX_KEEP]
    return out


def resolve_face(shape, sig, shape_index=None):
    if sig is None:
        return None
    items = face_index_of(shape) if shape_index is None else shape_index
    hits = [it for it in items
            if it[2] == sig.kind and _same_length(it[3], sig.length) and _close(it[4], sig.mid)]
    if len(hits) == 1:
        return hits[0][0]
    if not hits:
        return None

    narrowed = [it for it in hits if sig.ends and it[5] and _close(it[5][0], sig.ends[0])]
    if len(narrowed) == 1:
        return narrowed[0][0]
    for pool in ((narrowed or hits), hits):
        by_edges = [it for it in pool if _same_faces(_edges_of(it[1]), sig.faces)]
        if len(by_edges) == 1:
            return by_edges[0][0]
    return None


def resolve_faces(shape, signatures):
    items = face_index_of(shape)
    return [resolve_face(shape, sig, items) for sig in signatures]


def resolve_face_row(shape, link_name, sig, mapped=None, shape_index=None):
    if mapped is None:
        mapped = has_element_map(shape)
    index = resolve_face(shape, sig, shape_index)
    if index is not None:
        return "Face%d" % index, "geometry"
    name = str(link_name or "")
    if name and not name.startswith("?") and mapped:
        try:
            element = shape.getElement(name)
        except Exception:
            element = None
        if element is not None and getattr(element, "ShapeType", "") == "Face":
            return name, "element map"
    if name.startswith("?"):
        return None, "the face %s is gone" % name[1:]
    return None, "no face of the base matches this pick any more"


def describe_face(shape, name, sig=None):
    if sig is None:
        sig = of_face_name(shape, name)
    if sig is None:
        return str(name)
    word = SURFACE_WORDS.get(sig.kind, sig.kind.lower()) or "shaped"
    area = "%.3f" % float(sig.length)
    area = area.rstrip("0").rstrip(".") or "0"
    return "%s face of %s mm2" % (word, area)
