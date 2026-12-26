# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Stable references: a face, an edge or a vertex a feature is built on, found again by its geometry when FreeCAD has lost its name."""
import collections
import contextlib
import json
import math
import time

import FreeCAD as App

from hybriddesign import log
from hybriddesign.ops import edge_id
from hybriddesign.ops.geometry import LINK_KINDS, curve_kind

PROP = "HD_FaceRefs"
LINK_TYPES = ("App::PropertyLinkSub", "App::PropertyLinkSubList", "App::PropertyLinkSubHidden",
              "App::PropertyLinkSubListHidden", "App::PropertyLinkSubChild", "App::PropertyLinkSubListChild",

              "App::PropertyXLinkSub", "App::PropertyXLinkSubHidden", "App::PropertyXLinkSubList")

MULTI_PROPS = ("Base",)
MULTI_TYPES = ("PartDesign::Fillet", "PartDesign::Chamfer", "PartDesign::Thickness", "PartDesign::Draft")

ON_TOL = 1e-6
ANGLE_TOL = 1e-4
SAMPLE_LIMIT = 24
EDGE_SAMPLES = 9
BINDER_TYPES = ("PartDesign::SubShapeBinder", "PartDesign::ShapeBinder")
ELEMENTS = ("Face", "Edge", "Vertex")

WITHIN = "/"


_LOOK = None


@contextlib.contextmanager
def one_look():
    global _LOOK
    if _LOOK is not None:
        yield
        return
    _LOOK = {}
    try:
        yield
    finally:
        _LOOK = None


def _once(what, owner, row, work, *more):
    if _LOOK is None:
        return work()
    key = (what, owner.Document.Name, owner.Name, row if isinstance(row, str) else
           repr([row.get(k) for k in ("elem", "sub", "samples", "moves", "state")])) + more
    if key not in _LOOK:
        _LOOK[key] = work()
    return _LOOK[key]


def _vec(v):
    return [float(v.x), float(v.y), float(v.z)]


def _element(sub):
    tail = str(sub).split(".")[-1].lstrip("?")
    for kind in ELEMENTS:
        i = tail.rfind(kind)
        if i >= 0 and tail[i + len(kind):].isdigit():
            return kind, tail[i:]
    return None, None


def _pairs(feature, prop):
    try:
        value = getattr(feature, prop)
    except Exception:
        return []
    if not value:
        return []
    if hasattr(value, "Name"):
        return [(value, [])]
    if isinstance(value, tuple) and len(value) == 2 and hasattr(value[0], "Name"):
        value = [value]
    out = []
    for item in value:
        if isinstance(item, tuple) and len(item) == 2 and hasattr(item[0], "Name"):
            obj, subs = item
            subs = [subs] if isinstance(subs, str) else list(subs or [])
            out.append((obj, [str(x) for x in subs]))
        elif hasattr(item, "Name"):
            out.append((item, []))
    return out


def link(feature, prop):
    pairs = _pairs(feature, prop)
    return pairs[0] if pairs else (None, [])


def ref_props(feature):
    out = []
    try:
        names = feature.PropertiesList
    except Exception:
        return out
    for prop in names:
        if prop == "ExpressionEngine":
            continue
        try:
            kind = feature.getTypeIdOfProperty(prop)
        except Exception:
            continue
        if kind in LINK_TYPES:
            out.append(prop)
    return out


def _leaf(holder, sub):
    sub = str(sub)
    cut = sub.rfind(".")
    if cut < 0:
        return holder
    try:
        leaf = holder.getSubObject(sub[:cut + 1], 1)
    except Exception:
        return None
    if isinstance(leaf, (tuple, list)):
        leaf = leaf[0] if leaf else None
    return leaf if hasattr(leaf, "Shape") else None


def pair_names(subs):
    names = [_element(sub) for sub in subs]
    if len(names) == 2 and names[0][0] == "Face" and names[1][0] == "Edge":
        return [names[0][1], names[0][1] + WITHIN + names[1][1]]
    return [name for _kind, name in names]


def _refs(feature):
    out = []
    for prop in ref_props(feature):
        for holder, subs in _pairs(feature, prop):
            if holder is None or getattr(holder, "TypeId", "") in BINDER_TYPES:
                continue
            names = pair_names(subs) if hasattr(feature, "JointType") else [None] * len(subs)
            for sub, paired in zip(subs, names):
                kind, name = _element(sub)
                if kind is None:
                    continue
                name = paired or name
                owner = _leaf(holder, sub)
                if owner is None or getattr(owner, "TypeId", "") in BINDER_TYPES:
                    continue
                out.append((prop, owner, sub, kind, name))
    return out


def _frame(obj):
    try:
        return obj.Shape.Placement
    except Exception:
        return App.Placement()


def _sub_geometry(obj, sub):
    from hybriddesign.ops import geometry
    shape = geometry.unnamed(obj.Shape)
    for name in sub.split(WITHIN):
        shape = shape.getElement(name)
    return shape


def describe_face(obj, sub):
    from hybriddesign.ops import offset_face
    try:
        face = _sub_geometry(obj, sub)
    except Exception:
        return None
    if getattr(face, "ShapeType", "") != "Face":
        return None
    inv = _frame(obj).inverse()
    rows = [[_vec(inv.multVec(point)), _vec(inv.Rotation.multVec(normal))]
            for point, normal in offset_face.samples(face, SAMPLE_LIMIT)]
    if not rows:
        return None
    return {"object": obj.Name, "sub": sub, "elem": "Face",
            "kind": face.Surface.__class__.__name__, "samples": rows, "local": True}


def describe_edge(obj, sub):
    try:
        edge = _sub_geometry(obj, sub)
    except Exception:
        return None
    if getattr(edge, "ShapeType", "") != "Edge" or getattr(edge, "Degenerated", False):
        return None
    inv = _frame(obj).inverse()
    rows = []
    a, b = edge.FirstParameter, edge.LastParameter
    for i in range(EDGE_SAMPLES):
        t = a + (b - a) * (i + 0.5) / EDGE_SAMPLES
        try:
            point = edge.valueAt(t)
            tangent = edge.tangentAt(t)
        except Exception:
            continue
        rows.append([_vec(inv.multVec(point)), _vec(inv.Rotation.multVec(tangent))])
    if not rows:
        return None
    try:
        kind = edge.Curve.__class__.__name__
    except Exception:
        kind = "?"
    row = {"object": obj.Name, "sub": sub, "elem": "Edge", "kind": kind,
           "samples": rows, "local": True}
    if WITHIN in sub:
        row["edges"], row["named"] = _face_of(obj, sub).countElement("Edge"), _named(obj, sub)
    return row


def _face_of(obj, sub):
    return _sub_geometry(obj, sub.split(WITHIN)[0])


def _named(obj, sub):
    if getattr(obj, "TypeId", "").startswith("App::Link") or not obj.Shape.ElementMapSize:
        return ""
    face, edge = sub.split(WITHIN)
    shape = obj.Shape
    return str(shape.getElementMappedName("%s%d" % tuple(shape.findSubShape(shape.getElement(face).getElement(edge)))))


def describe_vertex(obj, sub):
    try:
        vertex = _sub_geometry(obj, sub)
    except Exception:
        return None
    if getattr(vertex, "ShapeType", "") != "Vertex":
        return None
    inv = _frame(obj).inverse()
    return {"object": obj.Name, "sub": sub, "elem": "Vertex", "kind": "Vertex",
            "samples": [[_vec(inv.multVec(vertex.Point)), [0.0, 0.0, 0.0]]], "local": True}


def describe(obj, sub):
    kind, name = _element(sub)
    if kind == "Face":
        return describe_face(obj, name)
    if kind == "Edge":
        return describe_edge(obj, sub if WITHIN in sub else name)
    if kind == "Vertex":
        return describe_vertex(obj, name)
    return None


_MEMORY = {}


def _keys(refs):
    return sorted("%s|%s|%s" % (prop, owner.Name, name) for prop, owner, sub, _kind, name in refs
                  if not str(sub).split(".")[-1].startswith("?"))


def _owner_of(refs, row):
    def its(ref):
        return ref[0] == row.get("prop") and ref[1].Name == row.get("object")
    n = row.get("n")
    if n is not None and n < len(refs) and its(refs[n]):
        return refs[n][1]
    return next((ref[1] for ref in refs if its(ref)), None)


def described(owner, name):
    from hybriddesign.ops import face_moves
    row = describe(owner, name)
    if row is not None:
        try:
            face_moves.remember(owner, row)
        except Exception as exc:
            log("the steps %s of %s was moved by were not read (%s)" % (name, owner.Label, exc))
        if row["elem"] == "Face":
            row["made"], row["box"] = _maker(owner, row), _extent(_sub_geometry(owner, name), _frame(owner))
        origin_of(owner, name, row)
    return row


def origin_of(owner, name, row):
    if row["elem"] != "Vertex" and name.startswith(row["elem"]) and WITHIN not in name:
        row["root"], row["of"] = _origin(owner, row["elem"], name)
        loose, of = _origin(owner, row["elem"], name, loose=True)
        if of == 1:
            row["loose"] = loose
        elif loose:
            row["like"] = loose
        beside = _beside(owner).get(int(name[4:])) if row["elem"] == "Edge" else None
        if beside and list(_beside(owner).values()).count(beside) == 1:
            row["beside"] = list(beside)
        around = _around(owner).get(int(name[4:]), []) if row["elem"] == "Edge" else []
        if around:
            row["around"] = [list(each) for each in around]


def _meeting(owner):
    def read():
        roots = dict((i, root) for root, faces in _origins(owner, "Face", True).items() if len(faces) == 1 for i in faces)
        if not roots:
            return {}, {}
        from hybriddesign.ops.geometry import unnamed
        shape = unnamed(owner.Shape)
        edges, faces = {}, {}
        for i, edge in enumerate(shape.Edges, 1):
            edges.setdefault(edge.hashCode(), []).append((i, edge))
        for i, face in enumerate(shape.Faces, 1):
            for edge in face.Edges:
                n = next((n for n, one in edges.get(edge.hashCode(), ()) if one.isSame(edge)), None)
                if n is not None and i not in faces.setdefault(n, []):
                    faces[n].append(i)
        return roots, faces
    return _once("meeting", owner, "Edge", read)


def _beside(owner):
    def read():
        roots, faces = _meeting(owner)
        return dict((n, tuple(sorted(roots[i] for i in between))) for n, between in faces.items()
                    if len(between) == 2 and all(i in roots for i in between))
    return _once("beside", owner, "Edge", read)


def _around(owner):
    def read():
        roots, faces = _meeting(owner)
        next_to = {}
        for between in faces.values():
            for i in between:
                next_to.setdefault(i, set()).update(roots[j] for j in between if j != i and j in roots)
        out = {}
        for n, between in faces.items():
            for one, other in (between, between[::-1]) if len(between) == 2 else ():
                if one in roots and len(next_to[other] - {roots[one]}) > 1:
                    out.setdefault(n, []).append((roots[one],) + tuple(sorted(next_to[other])))
        many = collections.Counter(each for those in out.values() for each in set(those))
        return dict((n, [each for each in those if many[each] == 1]) for n, those in out.items())
    return _once("around", owner, "Edge", read)


def _between(owner, row):
    beside, around = tuple(row.get("beside") or ()), set(tuple(each) for each in row.get("around") or ())
    found = [i for i, faces in _beside(owner).items() if faces == beside] if beside else []
    if not found and around:
        found = [i for i, each in _around(owner).items() if around & set(each)]
    if len(found) != 1:
        return []
    from hybriddesign.ops.geometry import unnamed
    kinds = curve_kind(unnamed(owner.Shape).getElement("Edge%d" % found[0])), row.get("kind")
    return found if kinds[0] == kinds[1] or "Line" not in kinds else []


def _strings(hasher):
    if _LOOK is None:
        return {}
    kept = _LOOK.setdefault("strings", [])
    known = next((known for other, known in kept if other.isSame(hasher)), None)
    if known is None:
        known = {}
        kept.append((hasher, known))
    return known


def _origins(owner, elem, loose=False):
    names = _with_names(owner)
    return {} if names is None or names.Hasher is None else _once(
        "loose origins" if loose else "origins", owner, elem,
        lambda: edge_id.origins(names, elem, _strings(names.Hasher), loose))


def _origin(owner, elem, name, loose=False):
    names = _with_names(owner)
    if names is None or names.Hasher is None:
        return "", 0
    root, shared = edge_id.origin(names, name, _strings(names.Hasher), loose)
    return root, (len(_origins(owner, elem, loose).get(root, ())) if shared else 1) if root else 0


def _cut_since(owner, row):
    if "of" not in row:
        return False
    return _once("origin", owner, row["sub"], lambda: _origin(owner, row["elem"], row["sub"])) != (row.get("root"), row["of"])


def _with_names(owner):
    shape = owner.Shape
    if not getattr(owner, "TypeId", "").startswith("App::Link"):
        return shape
    part = owner.getLinkedObject(True)
    own = getattr(part, "Shape", None) if part is not None and part is not owner else None
    return own if own is not None and all(own.countElement(k) == shape.countElement(k) for k in ("Face", "Edge")) else None


def _heirs(owner, row, any_piece=False):
    from hybriddesign.ops.geometry import unnamed
    elem = row.get("elem", "Face")
    if not row.get("root"):
        return []
    found = _origins(owner, elem).get(row["root"], []) if any_piece or row.get("whole", row.get("of") == 1) else []
    if not found and row.get("loose"):
        found = _origins(owner, elem, True).get(row["loose"], [])
        found = found if len(found) == 1 else []
    if not found and any_piece:
        found = _origins(owner, elem, True).get(row.get("loose") or row.get("like"), [])
    if not found:
        return []
    shape = unnamed(owner.Shape)
    items = [getattr(shape.getElement("%s%d" % (elem, i)), "Curve" if elem == "Edge" else "Surface") for i in found]
    if any(item.__class__.__name__ != row.get("kind") for item in items):
        return []
    return found if len(items) < 2 or all(_one_carrier(items[0], item) for item in items[1:]) else []


def _one_carrier(a, b):
    kind = a.__class__.__name__
    if kind not in ("Line", "Circle", "Plane", "Cylinder"):
        return False
    way, other = (a.Direction, b.Direction) if kind == "Line" else (a.Axis, b.Axis)
    if way.cross(other).Length > ANGLE_TOL:
        return False
    if kind in ("Circle", "Cylinder") and abs(a.Radius - b.Radius) > ON_TOL * 10:
        return False
    here, there = (a.Location, b.Location) if kind == "Line" else (a.Position, b.Position) if kind == "Plane" \
        else (a.Center, b.Center)
    off = there - here
    return (off.Length if kind == "Circle" else abs(off.dot(way)) if kind == "Plane" else off.cross(way).Length) <= ON_TOL * 10


def _extent(face, frame):
    from hybriddesign.ops import offset_face
    face.Placement = frame.inverse().multiply(face.Placement)
    box = offset_face.exact_box(face)
    return [round(v, 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)]


def _step(owner):
    if owner.TypeId.startswith("App::Link"):
        owner = owner.getLinkedObject(True) or owner
    step = getattr(owner, "Tip", None) if owner.TypeId == "PartDesign::Body" else owner
    return step if step is not None and hasattr(step, "BaseFeature") and not step.Shape.isNull() else None


def _moves(step):
    from hybriddesign.ops import offset_face, scale
    return getattr(step, "HDKind", "") in (offset_face.KIND, scale.KIND)


def _maker(owner, row):
    try:
        step = _step(owner)
        if step is None:
            return ""
        point, normal = [App.Vector(*v) for v in row["samples"][0]]
        maker = step
        if not _moves(step):
            for obj, mapped, _between in edge_id.history(step, row["sub"]):
                if not hasattr(obj, "BaseFeature"):
                    continue
                found = str(obj.Shape.getElementName(mapped))
                if not found.startswith("Face"):
                    continue
                if not on_face(_sub_geometry(obj, found), point, normal):
                    break
                maker = obj
                if _moves(obj):
                    break
        return maker.Name
    except Exception as exc:
        log("%s of %s: what made it was not read (%s: %s)" % (row.get("sub"), owner.Label, type(exc).__name__, exc))
        return ""


def remember(feature, write=True, moved_only=False):
    rows = []
    kept = {(r.get("n"), r.get("prop"), r.get("object"), r.get("sub")): r
            for r in (remembered(feature) if moved_only else [])}
    for n, (prop, owner, sub, _kind, name) in enumerate(_refs(feature)):
        if str(sub).split(".")[-1].startswith("?"):
            continue
        row = kept.get((n, prop, owner.Name, name))
        if row is not None and not _elsewhere(owner, row) and not _cut_since(owner, row):
            rows.append(row)
            continue
        row = _once("described", owner, name, lambda: described(owner, name))
        if row is not None:
            row = dict(row)
            row["prop"] = prop
            row["sub"] = name
            row["n"] = n
            rows.append(row)
    if not rows:
        return False
    for row in rows:
        if row.get("root"):
            same = [r["sub"] for r in rows if all(r.get(k) == row.get(k) for k in ("root", "prop", "object"))]
            row["whole"] = len(set(same)) == row["of"]
    try:
        key = (feature.Document.Name, feature.Name)
    except Exception:
        return False
    if not write:
        _MEMORY[key] = rows
        _note(feature)
        return True
    try:
        if PROP not in feature.PropertiesList:
            feature.addProperty("App::PropertyStringList", PROP, "HybridDesign",
                                "The elements this feature is built on, by their geometry: found again if their "
                                "names go", 8)
            feature.setEditorMode(PROP, 2)
        setattr(feature, PROP, [json.dumps(r, sort_keys=True) for r in rows])
        _MEMORY.pop(key, None)
        _note(feature)
        return True
    except Exception as exc:
        log("%s: its elements were not remembered (%s)" % (getattr(feature, "Label", "?"), exc))
        return False


def remembered(feature):
    try:
        values = list(getattr(feature, PROP, None) or [])
    except Exception:
        values = []
    out = []
    for text in values:
        try:
            out.append(json.loads(text))
        except Exception:
            continue
    if out:
        return out
    try:
        return list(_MEMORY.get((feature.Document.Name, feature.Name), []))
    except Exception:
        return []


def stale(feature):
    rows = remembered(feature)
    have = sorted("%s|%s|%s" % (r.get("prop"), r.get("object"), r.get("sub")) for r in rows)
    refs = _refs(feature)
    now = _keys(refs)
    if not now or have != now:
        return bool(now)
    owners = [(_owner_of(refs, row), row) for row in rows]
    return any(_elsewhere(owner, row) or owner is not None and _cut_since(owner, row) for owner, row in owners)


def _elsewhere(owner, row):
    from hybriddesign.ops import face_moves
    if owner is None:
        return False

    def look():
        try:
            if face_moves.state(owner) != row.get("state", []):
                return True
            if WITHIN in row["sub"] and _named(owner, row["sub"]) != row.get("named"):
                return True
            return not _hits(_sub_geometry(owner, row["sub"]), row.get("elem"), *_points(owner, row)[0])
        except Exception:
            return False
    return _once("elsewhere", owner, row, look)


def _hits(item, elem, point, direction):
    if elem == "Face":
        return on_face(item, point, direction)
    if elem == "Edge":
        return _hits_edge(item, point, direction)
    return (item.Point - point).Length <= ON_TOL


def _mistaken(owner, row, name):
    from hybriddesign.ops import face_moves

    def look():
        try:
            moved = face_moves.carried(owner, row)
            if moved is None or not moved[1]:
                return False
            point, direction = _points(owner, row, moved[0])[0]
            if _hits(_sub_geometry(owner, name), row.get("elem"), point, direction):
                return False
            found, _why = find(owner, row)
            return found is not None and found != name
        except Exception as exc:
            log("%s: %s was not checked (%s)" % (getattr(owner, "Label", "?"), name, exc))
            return False
    return _once("mistaken", owner, row, look, name)


def before_change(obj):
    if obj.Document.Restoring or obj.Document.Transacting:
        return
    shape = obj.Shape
    if shape.isNull() or shape.ElementMapSize:
        return
    owners = _shown_by(obj)
    for feature in dict.fromkeys(o for owner in owners for o in owner.InList):
        if not _candidate(feature):
            continue
        if stale(feature):
            remember(feature, write=PROP in feature.PropertiesList, moved_only=True)
        else:
            register(feature)
    if readers_of(obj):
        _NAMELESS.update((o.Document.Name, o.Name) for o in owners)


_NAMELESS = set()


def _renumbered(owner, row, name, pieces):
    if (owner.Document.Name, owner.Name) not in _NAMELESS or row.get("sub") != name:
        return False

    def look():
        try:
            if _hits(_sub_geometry(owner, name), row.get("elem"), *_points(owner, row)[0]):
                return False
            found, _why = find(owner, row, pieces=pieces)
            return found is not None and found != name
        except Exception as exc:
            log("%s: the number of %s was not checked (%s)" % (getattr(owner, "Label", "?"), name, exc))
            return False
    return _once("renumbered", owner, row, look, name, pieces)


def _in_pieces(feature, prop):
    from hybriddesign.ops import fillet_feature
    if prop == "EdgeLinks":
        return fillet_feature.is_hd_blend(feature)
    return prop in MULTI_PROPS and getattr(feature, "TypeId", "") in MULTI_TYPES


class Answer(object):
    def __init__(self, feature, prop, owner, lost, face=None, why="", searched=True, faces=None):
        self.feature, self.prop, self.owner, self.lost, self.face, self.why = feature, prop, owner, lost, face, why
        self.faces = faces or ([face] if face else [])
        self.searched = searched

    @property
    def ok(self):
        return self.face is not None

    def _what(self):
        kind, _n = _element(self.lost)
        return {"Edge": "edge", "Vertex": "vertex"}.get(kind, "face")

    def sentence(self):
        label = getattr(self.feature, "Label", "?")
        owner = getattr(self.owner, "Label", "?")
        what = self._what()
        if self.ok:
            if len(self.faces) > 1:
                return ("%s: the %s it was built on (%s %s) lost its name; it is %s of %s now - the pieces it split "
                        "into" % (label, what, owner, self.lost, ", ".join(self.faces), owner))
            if what == "face":
                return ("%s: the face it was built on (%s %s) lost its name; it is %s of %s now - the same surface, "
                        "facing the same way, the only face under it" % (label, owner, self.lost, self.face, owner))
            return ("%s: the %s it was built on (%s %s) lost its name; it is %s of %s now - the same geometry, the only "
                    "%s there" % (label, what, owner, self.lost, self.face, owner, what))
        return "%s lost the %s it was built on (%s %s): %s" % (label, what, owner, self.lost, self.why)

    def hint(self):
        return "Edit %s and pick its %s again, or delete %s" % (getattr(self.feature, "Label", "?"), self._what(),
                                                                getattr(self.feature, "Label", "?"))


def _points(owner, row, local=None):
    pl = _frame(owner) if row.get("local") else App.Placement()
    if local is None:
        local = [(App.Vector(*p), App.Vector(*n)) for p, n in row.get("samples") or []]
    return [(pl.multVec(p), pl.Rotation.multVec(n)) for p, n in local]


def on_face(face, point, normal):
    import Part
    from hybriddesign.ops import offset_face
    if face.distToShape(Part.Vertex(point))[0] > ON_TOL:
        return False
    return offset_face._normal_at(face, point).getAngle(normal) <= ANGLE_TOL


def _hits_edge(edge, point, tangent):
    import Part
    if edge.distToShape(Part.Vertex(point))[0] > ON_TOL:
        return False
    try:
        t = edge.tangentAt(edge.Curve.parameter(point))
    except Exception:
        return True
    if t.Length < 1e-12 or tangent.Length < 1e-12:
        return True
    angle = t.getAngle(tangent)
    return angle <= ANGLE_TOL or abs(angle - math.pi) <= ANGLE_TOL


def find(owner, row, pieces=False, face=None, prop=""):
    if WITHIN in str(row.get("sub")):
        return _once("found within", owner, row, lambda: _find_within(owner, row, face), face)
    return _once("found", owner, row, lambda: _find(owner, row, pieces, prop), pieces, prop)


def find_pair(owner, rows):
    names = []
    for row in rows:
        names.append(find(owner, row, face=names[0] if names else None, prop=PLACES[0])[0])
        if names[-1] is None:
            return None
    return names


def _find_within(owner, row, face):
    if not face:
        return None, "the face it is on is gone"
    from hybriddesign.ops import face_moves
    number = int(_element(row["sub"])[1][4:])
    try:
        if row.get("named"):
            shape = owner.Shape
            found = str(shape.getElementName(row["named"]))
            if found.startswith("Edge") and found[4:].isdigit():
                edge = shape.getElement(found)
                for i, one in enumerate(shape.getElement(face).Edges, 1):
                    if one.isSame(edge):
                        return "Edge%d" % i, ""
        edges = _sub_geometry(owner, face).Edges
        moved = face_moves.carried(owner, row)
    except Exception as exc:
        return None, "its place was not worked out (%s)" % exc
    points = _points(owner, row, moved[0] if moved is not None else None)
    same = [i for i, edge in enumerate(edges, 1) if any(_hits_edge(edge, p, t) for p, t in points)]
    if not same and row.get("kind") == "Circle" and len(points) >= 4:
        centre = _circle([p for p, _t in points]).Center
        same = [i for i, edge in enumerate(edges, 1) if curve_kind(edge) == "Circle"
                and (edge.Curve.Center - centre).Length <= ON_TOL * 10]
    if not same and len(edges) == row.get("edges") and curve_kind(edges[number - 1]) == row.get("kind"):
        same = [number]
    return ("Edge%d" % (number if number in same else same[0]), "") if same else (
        None, "no round edge of %s of %s lies there any more" % (face, owner.Label))


WAYS, PLACES = ("Axis", "ReferenceAxis", "Direction"), ("Reference1", "Reference2")

ANCHORED = "Anchored"


def _as_good(shape, elem, numbers, prop):
    if prop not in WAYS + PLACES + (ANCHORED,) or not numbers:
        return None
    items = [shape.getElement("%s%d" % (elem, i)) for i in numbers]
    carriers = [item.Curve if elem == "Edge" else item.Surface for item in items]
    kind = carriers[0].__class__.__name__
    if any(c.__class__.__name__ != kind or not _one_carrier(carriers[0], c) for c in carriers[1:]):
        return None
    if prop in PLACES and kind in ("Line", "Plane"):
        return None
    if prop in PLACES and kind == "Cylinder":
        reach = [[v.Point.dot(carriers[0].Axis) for v in item.Vertexes] for item in items]
        if not all(reach) or any(abs(f(r) - f(reach[0])) > ON_TOL * 10 for r in reach[1:] for f in (min, max)):
            return None
    return max((item.Length if elem == "Edge" else item.Area, i) for i, item in zip(numbers, items))[1]


def _find(owner, row, pieces, prop=""):
    from hybriddesign.ops.geometry import unnamed
    try:
        shape = unnamed(owner.Shape)
    except Exception:
        return None, "%s has no shape" % getattr(owner, "Label", "?")
    from hybriddesign.ops import face_moves
    try:
        heirs = _heirs(owner, row, any_piece=prop == ANCHORED)
    except Exception as exc:
        log("%s: what is left of an element was not read off the names (%s)" % (getattr(owner, "Label", "?"), exc))
        heirs = []
    if len(heirs) == 1 or heirs and pieces:
        return ", ".join("%s%d" % (row.get("elem", "Face"), i) for i in heirs), ""
    one = _as_good(shape, row.get("elem", "Face"), heirs, prop)
    if one:
        return "%s%d" % (row.get("elem", "Face"), one), ""
    kind, moved = row.get("kind"), None
    try:
        moved = face_moves.carried(owner, row)
    except Exception as exc:
        log("%s: where its steps put an element was not worked out (%s)" % (getattr(owner, "Label", "?"), exc))
    if moved is not None and not moved[1]:
        kind = None
    points = _points(owner, row, moved[0] if moved is not None else None)
    if not points:
        return None, "nothing was remembered of it"
    elem = row.get("elem", "Face")
    items = _once("items", owner, elem,
                  lambda: {"Face": lambda: shape.Faces, "Edge": lambda: shape.Edges}.get(elem, lambda: shape.Vertexes)())
    boxes = _once("boxes", owner, elem, dict)
    covered = {}
    for i, item in enumerate(items, 1):
        try:
            if kind and elem == "Face" and item.Surface.__class__.__name__ != kind:
                continue
            if kind and elem == "Edge" and item.Curve.__class__.__name__ != kind:
                continue
        except Exception:
            continue
        if i not in boxes:
            boxes[i] = item.BoundBox
            boxes[i].enlarge(0.1 * boxes[i].DiagonalLength + ON_TOL * 10)
        for k, (point, direction) in enumerate(points):
            if not boxes[i].isInside(point):
                continue
            try:
                if elem == "Face":
                    ok = on_face(item, point, direction)
                elif elem == "Edge":
                    ok = _hits_edge(item, point, direction)
                else:
                    ok = (item.Point - point).Length <= ON_TOL
            except Exception:
                ok = False
            if ok:
                covered.setdefault(i, set()).add(k)
                if not pieces:
                    break
    left = _left_of_edge(items, row, points) if elem == "Edge" and (pieces or not covered) else []
    if not covered and elem == "Face":
        left = _left_of_face(owner, row, points)
    if len(left) == 1 and not covered:
        return "%s%d" % (elem, left[0]), ""
    if len(left) > 1 and not pieces:
        covered = dict.fromkeys(left, ())
    elif len(left) > 1:
        return ", ".join("%s%d" % (elem, i) for i in left), ""
    if len(covered) == 1:
        return "%s%d" % (elem, next(iter(covered))), ""
    plural = {"Face": "faces", "Edge": "edges", "Vertex": "vertices"}[elem]
    if not covered and elem == "Edge":
        try:
            covered = dict.fromkeys(_between(owner, row))
        except Exception as exc:
            log("%s: the faces beside an edge were not read (%s)" % (getattr(owner, "Label", "?"), exc))
        if covered:
            return "Edge%d" % next(iter(covered)), ""
    if not covered:
        return None, "no %s of %s lies there any more" % (elem.lower(), owner.Label)
    if pieces:
        union = set().union(*covered.values())
        if union == set(range(len(points))) and sum(len(v) for v in covered.values()) == len(union):
            return ", ".join("%s%d" % (elem, i) for i in sorted(covered)), ""
    one = _as_good(shape, elem, sorted(covered), prop)
    if one:
        return "%s%d" % (elem, one), ""
    names = ", ".join("%s%d" % (elem, i) for i in sorted(covered))
    return None, ("%d %s of %s lie there now (%s): which one it was cannot be told"
                  % (len(covered), plural, owner.Label, names))


def lying_on(face, shape):
    from hybriddesign.ops import offset_face
    out, box = [], offset_face.exact_box(face)
    box.enlarge(ON_TOL * 10)
    for i, other in enumerate(shape.Faces, 1):
        if type(other.Surface) is type(face.Surface) and box.isInside(other.BoundBox.Center):
            points = offset_face.samples(other, 4)
            if points and all(on_face(face, p, n) for p, n in points):
                out.append(i)
    return out


def _left_of_face(owner, row, points):
    from hybriddesign.ops.geometry import unnamed
    top = _step(owner)
    step, maker = top, row.get("made")
    while maker and step is not None and step.Name != maker:
        step = None if _moves(step) else step.BaseFeature
    if not maker or not row.get("box") or step is None or step is top or step.Shape.isNull():
        return []
    back = _frame(owner).inverse() if top is not owner else App.Placement()
    points = [(back.multVec(p), back.Rotation.multVec(n)) for p, n in points]
    whole = [face for face in unnamed(step.Shape).Faces if any(on_face(face, p, n) for p, n in points)]
    if len(whole) != 1:
        return []
    was, now, frame = App.BoundBox(*row["box"]), unnamed(top.Shape), _frame(owner) if top is owner else App.Placement()
    was.enlarge(ON_TOL * 10)
    return [i for i in lying_on(whole[0], now)
            if was.isInside(App.BoundBox(*_extent(now.getElement("Face%d" % i), frame)))]


def _circle(points):
    import Part
    return Part.Arc(points[0], points[len(points) // 3], points[2 * len(points) // 3]).toShape().Curve


def _left_of_edge(edges, row, points):
    if len(points) < 4 or row.get("kind") not in ("Line", "Circle"):
        return []
    at = [point for point, _tangent in points]
    if row["kind"] == "Line":
        way = at[-1] - at[0]
        step = way.Length / (len(at) - 1)
        way.normalize()

        def place(p):
            along = (p - at[0]).dot(way)
            return along if (at[0] + way * along - p).Length <= ON_TOL * 10 else None
    else:
        circle = _circle(at)
        step = circle.parameter(at[1]) - circle.parameter(at[0])
        step = step if step > 0 else step + 2 * math.pi

        def place(p):
            off = p - circle.Center
            high = off.dot(circle.Axis)
            if abs(high) > ON_TOL * 10 or abs((off - circle.Axis * high).Length - circle.Radius) > ON_TOL * 10:
                return None
            turn = circle.parameter(p) - circle.parameter(at[0])
            return turn if turn > -step / 2 - ANGLE_TOL else turn + 2 * math.pi
    first, last = -step / 2 - 1e-5, step * (len(at) - 0.5) + 1e-5
    out = []
    for i, edge in enumerate(edges, 1):
        try:
            if curve_kind(edge) != row["kind"]:
                continue
            a, b = edge.ParameterRange
            spots = [place(edge.valueAt(a + (b - a) * k / 4.0)) for k in range(5)]
        except Exception:
            continue
        if all(spot is not None and first <= spot <= last for spot in spots):
            out.append(i)
    return out


def counterparts(obj, subs, other):
    from hybriddesign.ops import context, geometry

    def world(o):
        parent = context.parent_container(o)
        return _frame(o) if parent is None else geometry.global_placement(parent).multiply(_frame(o))
    way = world(other).inverse().multiply(world(obj))
    rows = []
    for name in pair_names(subs):
        row = describe(obj, name)
        if row is None:
            return None
        rows.append(dict(row, object=other.Name, named="", samples=[
            [_vec(way.multVec(App.Vector(*p))), _vec(way.Rotation.multVec(App.Vector(*n)))] for p, n in row["samples"]]))
    return find_pair(other, rows)


def lies_in(shape, row):
    elem = row.get("elem", "Face")
    items = {"Face": shape.Faces, "Edge": shape.Edges, "Vertex": shape.Vertexes}[elem]
    points = [(App.Vector(*p), App.Vector(*n)) for p, n in row.get("samples") or []]
    return any(_hits(item, elem, point, direction) for item in items for point, direction in points)


def _lost(feature):
    from hybriddesign.ops import broken
    rows = remembered(feature)
    said = broken.lost_element(feature)
    out = []
    for n, (prop, owner, sub, _kind, name) in enumerate(_refs(feature)):
        element = str(sub).split(".")[-1]
        if any(o[0] == prop and o[1] is owner and o[4] == sub for o in out):
            continue
        if WITHIN in name:
            row = next((r for r in rows if r.get("n") == n and r.get("prop") == prop and r.get("object") == owner.Name
                        and WITHIN in str(r.get("sub"))), None)
            if element.startswith("?") or row is not None and find(
                    owner, row, face=_face_now(name, prop, owner, out))[0] != name.split(WITHIN)[1]:
                out.append((prop, owner, name, row, sub))
            continue
        row = next((r for r in rows if r.get("prop") == prop and r.get("sub") == name
                    and r.get("object") == owner.Name), None)
        if not element.startswith("?") and not (said is not None and said[1] == owner.Name and said[2] == name):
            row = next((r for r in rows if r.get("n") == n and r.get("prop") == prop and r.get("object") == owner.Name), None)
            if row is None or not (_mistaken(owner, row, name)
                                   or _renumbered(owner, row, name, _in_pieces(feature, prop))):
                continue
        if row is None:
            row = _by_place(feature, rows, n, prop, owner)
        out.append((prop, owner, name, row, sub))
    return out


def _face_now(name, prop, owner, lost):
    for p, o, face, row, _sub in lost:
        if p == prop and o is owner and WITHIN not in face:
            return find(owner, row)[0] if row is not None else None
    return name.split(WITHIN)[0]


def _by_place(feature, rows, n, prop, owner):
    refs = _refs(feature)
    if len(refs) != len(rows):
        return None
    row = next((r for r in rows if r.get("n") == n and r.get("prop") == prop and r.get("object") == owner.Name), None)
    if row is None or any(p == prop and o is owner and name == row.get("sub") and not str(sub).split(".")[-1].startswith("?")
                          for p, o, sub, _kind, name in refs):
        return None
    return row


def lost_links(feature):
    return [item[:4] for item in _lost(feature)]


def _look_for(item, lost, pieces=False, feature=None):
    prop, owner, name, row, _sub = item
    face = _face_now(name, prop, owner, lost) if WITHIN in name else None
    if prop in PLACES and feature is not None and name.startswith("Face"):
        from hybriddesign.ops import joint_frames
        prop = ANCHORED if joint_frames.anchored(feature) else prop
    return find(owner, row, pieces=pieces, face=face, prop=prop)


def can_follow(feature):
    lost = _lost(feature)
    return bool(lost) and all(item[3] is not None and _look_for(item, lost, feature=feature)[0] for item in lost)


def _replace(feature, prop, swaps):
    try:
        kind = feature.getTypeIdOfProperty(prop)
    except Exception:
        kind = ""

    def full(old):
        cut = str(old).rfind(".")
        return [str(old)[:cut + 1] + x for x in swaps[old]] if old in swaps else [old]

    pair = kind.startswith("App::PropertyXLinkSub") and "List" not in kind and all(len(x) == 1 for x in swaps.values())
    new = []
    for obj, subs in _pairs(feature, prop):
        names = [x for sub in subs for x in full(sub)]
        if not pair and any(sub in swaps for sub in subs):
            names = list(dict.fromkeys(names))
        new.append((obj, names))
    if "List" in kind:
        setattr(feature, prop, [(obj, tuple(subs)) for obj, subs in new])
    else:
        setattr(feature, prop, (new[0][0], list(new[0][1])))


def follow(feature):
    from hybriddesign.ops import fillet_feature
    answers = []
    swaps, lost = {}, _lost(feature)
    for item in lost:
        prop, owner, name, row, sub = item
        if row is None:
            answers.append(Answer(feature, prop, owner, name, why="HybridDesign did not keep what it was (%s was "
                                  "built before HybridDesign kept the elements of features, or its file was not looked "
                                  "at yet)" % feature.Label, searched=False))
            continue
        found, why = _look_for(item, lost, pieces=_in_pieces(feature, prop), feature=feature)
        if found is None:
            answers.append(Answer(feature, prop, owner, name, why=why))
            continue
        names = [x.strip() for x in found.split(",")]
        swaps.setdefault(prop, {})[sub] = names
        answers.append(Answer(feature, prop, owner, name, face=found, faces=names))
    for prop, names in swaps.items():
        try:
            if not (prop == "EdgeLinks" and fillet_feature.is_hd_blend(feature)
                    and fillet_feature.take_names(feature, names)):
                _replace(feature, prop, names)
        except Exception as exc:
            answers = [Answer(feature, prop, a.owner, a.lost, why="the link could not be set (%s)" % exc)
                       if a.ok and a.prop == prop else a for a in answers]
    for answer in answers:
        if not answer.ok:
            continue
        try:
            from hybriddesign.ops import naming
            what = naming.describe(answer.owner, answer.faces[0]) if answer.faces[0].startswith("Face") else None
        except Exception:
            what = None
        log(answer.sentence() + (" (%s)" % what if what else ""))
    if any(a.ok for a in answers):
        remember(feature, write=PROP in getattr(feature, "PropertiesList", ()))
    return answers


def follow_all(objects):
    found, missing = [], []
    docs = []
    for obj in objects:
        try:
            if not lost_links(obj):
                continue
        except Exception:
            continue
        for answer in follow(obj):
            (found if answer.ok else missing).append(answer)
            if answer.ok and all(obj.Document is not d for d in docs):
                docs.append(obj.Document)
    for d in docs:
        try:
            d.recompute()
        except Exception as exc:
            log("recompute after an element was followed: %s" % exc)
    return found, missing


_REGISTRY = set()

_READERS = {}

_PENDING = []


def _note(feature):
    me = (feature.Document.Name, feature.Name)
    _REGISTRY.add(me)
    for _prop, owner, _sub, _kind, _name in _refs(feature):
        _READERS.setdefault((owner.Document.Name, owner.Name), set()).add(me)


def _shown_by(obj):
    out, todo = [], [obj]
    while todo:
        one = todo.pop()
        if one in out:
            continue
        out.append(one)
        todo.extend(o for o in one.InList if getattr(o, "TypeId", "") in LINK_KINDS and o.LinkedObject is one)
    return out


def readers_of(obj):
    if not _READERS:
        return []
    names = set()
    try:
        for owner in _shown_by(obj):
            names |= _READERS.get((owner.Document.Name, owner.Name), set())
    except Exception:
        return []
    if not names:
        return []
    out = []
    docs = App.listDocuments()
    for item in list(names):
        doc = docs.get(item[0])
        feature = doc.getObject(item[1]) if doc is not None else None
        if feature is None:
            for kept in _READERS.values():
                kept.discard(item)
            continue
        out.append(feature)
    return out


def follow_now(obj):
    answers = []
    try:
        with one_look():
            for feature in readers_of(obj):
                answers.extend(follow_lost(feature))
    finally:
        _NAMELESS.clear()
    return answers


def follow_lost(feature):
    try:
        return follow(feature) if lost_links(feature) else []
    except Exception as exc:
        log("%s: its element was not looked for at once (%s)" % (getattr(feature, "Label", "?"), exc))
        return []


def _candidate(obj):
    t = getattr(obj, "TypeId", "")
    if t in BINDER_TYPES or t.startswith("Assembly::") or t.startswith("Spreadsheet::"):
        return False
    if t.startswith("App::") and t != "App::FeaturePython":
        return False
    try:
        return bool(ref_props(obj))
    except Exception:
        return False


def register_document(doc):
    try:
        for obj in doc.Objects:
            if hasattr(obj, PROP):
                _note(obj)
            elif _candidate(obj):
                _PENDING.append((doc.Name, obj.Name))
    except Exception as exc:
        log("%s: features keeping their elements not listed (%s)" % (getattr(doc, "Label", "?"), exc))


def pending():
    return len(_PENDING)


def remember_some(budget_ms=15.0):
    t0 = time.perf_counter()
    docs = App.listDocuments()
    while _PENDING and (time.perf_counter() - t0) * 1000.0 < budget_ms:
        dname, oname = _PENDING.pop(0)
        doc = docs.get(dname)
        obj = doc.getObject(oname) if doc is not None else None
        if obj is None or remembered(obj):
            continue
        try:
            state = obj.State
            if "Invalid" in state or "Error" in state:
                continue
            remember(obj, write=False)
        except Exception as exc:
            log("%s: its elements were not remembered (%s)" % (getattr(obj, "Label", "?"), exc))
    return len(_PENDING)


def after_recompute(obj):
    if not _candidate(obj):
        return False
    try:
        state = obj.State
        if "Invalid" in state or "Error" in state:
            return False
    except Exception:
        return False
    if any(str(sub).split(".")[-1].startswith("?") for _p, _o, sub, _k, _n in _refs(obj)):
        return False
    if not stale(obj):
        return False
    return remember(obj, write=True, moved_only=True)


def register(obj):
    if remembered(obj):
        _note(obj)


def registered(doc):
    out = []
    for name in [n for d, n in _REGISTRY if d == doc.Name]:
        obj = doc.getObject(name)
        if obj is None:
            _REGISTRY.discard((doc.Name, name))
            continue
        out.append(obj)
    return out


def forget_document(name):
    for key in [k for k in _REGISTRY if k[0] == name]:
        _REGISTRY.discard(key)
    for key in [k for k in _READERS if k[0] == name]:
        _READERS.pop(key, None)
    for key in [k for k in _MEMORY if k[0] == name]:
        _MEMORY.pop(key, None)
    _PENDING[:] = [k for k in _PENDING if k[0] != name]
