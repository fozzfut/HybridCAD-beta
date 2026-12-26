# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Filleting edges that join edges already filleted: one feature, not a second one on top."""
import math

import FreeCAD as App
import Part

from hybriddesign import HDError
from hybriddesign.ops import broken, fillet_feature
from hybriddesign.ops.fillet_feature import is_hd_fillet

FILLET_TYPE = "PartDesign::Fillet"
BODY_TYPE = "PartDesign::Body"


TANGENT_DEG = 0.1
SAME_RADIUS = 1e-9


def is_fillet(obj):
    try:
        return obj is not None and (obj.TypeId == FILLET_TYPE or is_hd_fillet(obj))
    except Exception:
        return False


def tip_fillet(body):
    tip = getattr(body, "Tip", None)
    return tip if is_fillet(tip) else None


def base_of(feature):
    if is_hd_fillet(feature):
        return feature.BaseFeature, [row.current for row in fillet_feature.rows(feature) if not row.broken]
    base = getattr(feature, "Base", None)
    if not base:
        return None, []
    support, names = base[0], list(base[1] or [])
    return support, names


def _face(shape, face_name):
    try:
        index = int(str(face_name).replace("Face", ""))
        if index < 1:
            raise IndexError
        return shape.Faces[index - 1]
    except (ValueError, IndexError):
        raise HDError("%s is not a face of this body" % face_name)


def _face_edge_positions(shape, face):
    buckets = {}
    for other in face.Edges:
        buckets.setdefault(other.hashCode(), []).append(other)
    out = []
    for position, edge in enumerate(shape.Edges, 1):
        candidates = buckets.get(edge.hashCode())
        if candidates and any(other.isSame(edge) for other in candidates):
            out.append((position, edge))
    return out


def edges_of_face(shape, face_name):
    face = _face(shape, face_name)
    return ["Edge%d" % position for position, _edge in _face_edge_positions(shape, face)]


def edge_names(feature):
    support, names = base_of(feature)
    out = []
    shape = None
    for name in names:
        if str(name).startswith("Face"):
            if support is None:
                continue
            if shape is None:
                shape = support.Shape
            try:
                expanded = edges_of_face(shape, name)
            except HDError:
                continue
        else:
            expanded = [str(name)]
        for edge in expanded:
            if edge not in out:
                out.append(edge)
    return out


def _normal(face, point):
    u, v = face.Surface.parameter(point)
    return face.normalAt(u, v)


def edge_kind(shape, edge):
    try:
        if getattr(edge, "Degenerated", False) or edge.Length < 1e-9:
            return "degenerate"
    except Exception:
        return "degenerate"
    faces = shape.ancestorsOfType(edge, Part.Face)
    if len(faces) == 1:
        return "seam" if shape.Solids else "open"
    if len(faces) != 2:
        return "open" if not faces else "sharp"
    if faces[0].isSame(faces[1]):
        return "seam"
    first, last = edge.FirstParameter, edge.LastParameter
    for fraction in (0.25, 0.5, 0.75):
        point = edge.valueAt(first + (last - first) * fraction)
        try:
            angle = math.degrees(_normal(faces[0], point).getAngle(_normal(faces[1], point)))
        except Exception:
            return "sharp"
        if angle >= TANGENT_DEG:
            return "sharp"
    return "smooth"


def sharp_edges_of_face(shape, face_name):
    face = _face(shape, face_name)
    keep, left = [], []
    for position, edge in _face_edge_positions(shape, face):
        name = "Edge%d" % position
        kind = edge_kind(shape, edge)
        if kind == "sharp":
            keep.append(name)
        else:
            left.append((name, kind))
    return keep, left


def _expand(shape, elements):
    out = []
    for name in elements:
        names = sharp_edges_of_face(shape, name)[0] if str(name).startswith("Face") else [str(name)]
        for edge in names:
            if edge not in out:
                out.append(edge)
    return out


def elements_to_edges(body, elements):
    return _expand(body.Shape, elements)


_INDEX = [None]


def _vertex_index(shape):
    held = _INDEX[0]
    if held is not None and held[0] is shape:
        return held[1], held[2]
    edges = shape.Edges
    by_vertex = {}
    for position, edge in enumerate(edges, 1):
        for vertex in edge.Vertexes:
            by_vertex.setdefault(vertex.hashCode(), []).append((position, vertex))
    _INDEX[0] = (shape, edges, by_vertex)
    return edges, by_vertex


def tangent_chain(shape, names):
    edges, by_vertex = _vertex_index(shape)
    limit = math.radians(TANGENT_DEG)
    out, queue, kinds = [], [], {}

    def add(position):
        name = "Edge%d" % position
        if name not in out:
            out.append(name)
            queue.append(position)

    def tangent(edge, vertex):
        return edge.tangentAt(edge.parameterAt(vertex))

    for name in names:
        try:
            index = int(str(name).replace("Edge", ""))
        except ValueError:
            continue
        if 1 <= index <= len(edges):
            add(index)
    while queue:
        index = queue.pop(0)
        edge = edges[index - 1]
        for vertex in edge.Vertexes:
            try:
                mine = tangent(edge, vertex)
            except Exception:
                continue
            for position, theirs_at in by_vertex.get(vertex.hashCode(), ()):
                if position == index or "Edge%d" % position in out or not theirs_at.isSame(vertex):
                    continue
                other = edges[position - 1]
                try:
                    angle = mine.getAngle(tangent(other, theirs_at))
                except Exception:
                    continue
                if min(angle, math.pi - angle) >= limit:
                    continue
                if position not in kinds:
                    kinds[position] = edge_kind(shape, other)
                if kinds[position] == "sharp":
                    add(position)
    return out


def _curve_type(edge):
    try:
        return edge.Curve.TypeId
    except Exception:
        return None


def _frame(source):
    if getattr(source, "TypeId", "") == BODY_TYPE:
        return source.Shape.Placement.inverse()
    return None


MATCH_TOL = 1e-6


def edge_box(edge):
    return edge.optimalBoundingBox(False, False)


def _support_index(support_shape):
    out = []
    for position, other in enumerate(support_shape.Edges, 1):
        box = edge_box(other)
        box.enlarge(MATCH_TOL)
        out.append((position, other, _curve_type(other), box, other.Length))
    return out


def _match_each(source_shape, support_shape, names, frame=None):
    out = []
    source_edges = source_shape.Edges
    support = _support_index(support_shape)
    for name in names:
        try:
            index = int(str(name).replace("Edge", ""))
            if index < 1:
                continue
            edge = source_edges[index - 1]
        except (ValueError, IndexError):
            continue
        middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        if frame is not None:
            middle = frame.multVec(middle)
        probe = Part.Vertex(middle)
        kind = _curve_type(edge)
        length = edge.Length
        best, best_score = None, None
        for position, other, other_kind, box, other_length in support:
            if other_kind != kind or not box.isInside(middle):
                continue
            try:
                distance = other.distToShape(probe)[0]
            except Exception:
                continue
            if distance > MATCH_TOL:
                continue
            score = abs(other_length - length)
            if best_score is None or score < best_score:
                best, best_score = position, score
        out.append((str(name), None if best is None else "Edge%d" % best))
    return out


def _match(source_shape, support_shape, names, frame=None):
    out, skipped = [], []
    for name, label in _match_each(source_shape, support_shape, names, frame):
        if label is None:
            skipped.append(name)
        elif label not in out:
            out.append(label)
    return out, skipped


def in_support(body, support, elements):
    return _match(body.Shape, support.Shape, elements_to_edges(body, elements), _frame(body))


def onto_base(base, owner, elements):
    shape = owner.Shape
    wanted = _expand(shape, list(elements))
    if not wanted:
        notes = _nothing_sharp(shape, list(elements))
        if notes:
            raise HDError("; ".join(notes))
        return [], []
    if owner is base:
        return wanted, []
    return _match(shape, base.Shape, wanted, _frame(owner))


def touches(shape, names, others):
    edges = shape.Edges

    def points(name):
        try:
            edge = edges[int(str(name).replace("Edge", "")) - 1]
        except (ValueError, IndexError):
            return set()
        return set((round(v.X, 6), round(v.Y, 6), round(v.Z, 6)) for v in edge.Vertexes)
    mine = set()
    for name in names:
        mine |= points(name)
    for name in others:
        if points(name) & mine:
            return True
    return False


def _support(feature):
    if is_hd_fillet(feature):
        return feature.BaseFeature
    base = getattr(feature, "Base", None)
    return base[0] if base else None


def chain(feature):
    out = [feature]
    seen = set([feature.Name])
    while True:
        support = _support(out[-1])
        if support is None or not is_fillet(support) or support.Name in seen:
            return out
        out.append(support)
        seen.add(support.Name)


def _rows(feature):
    if is_hd_fillet(feature):
        return [(name, radius) for name, radius, _common in fillet_feature.pairs(feature)]
    radius = float(feature.Radius.Value)
    return [(name, radius) for name in edge_names(feature)]


def folded(feature):
    fillets = chain(feature)
    bottom = _support(fillets[-1])
    rows, lost, have = [], [], set()
    for item in reversed(fillets):
        support = _support(item)
        pairs = _rows(item)
        lost += [(item.Label, name) for name, _radius in pairs if name.startswith(fillet_feature.LOST)]
        pairs = [pair for pair in pairs if not pair[0].startswith(fillet_feature.LOST)]
        if support is bottom:
            mapped = [(name, name) for name, _radius in pairs]
        else:
            mapped = _match_each(support.Shape, bottom.Shape, [name for name, _r in pairs])
        radius_of = dict(pairs)
        for name, label in mapped:
            if label is None:
                lost.append((item.Label, name))
                continue
            if label in have:
                rows = [(n, radius_of[name]) if n == label else (n, r) for n, r in rows]
                continue
            have.add(label)
            rows.append((label, radius_of[name]))
    return bottom, rows, lost


def plan(body, elements, tip=None, source=None):
    source = body if source is None else source
    shape = source.Shape
    edges = _expand(shape, elements)
    feature = tip_fillet(body) if tip is None else (tip if is_fillet(tip) else None)
    if feature is None:
        return "new", None, edges, "the body does not end with a fillet"
    fillets = chain(feature) if is_hd_fillet(feature) else [feature]
    bottom = _support(fillets[-1])
    if bottom is None:
        return "new", None, edges, "the fillet at the tip has no base feature"
    if len(fillets) > 1:
        _bottom, rows, _lost = folded(feature)
        already = [name for name, _radius in rows]
    else:
        already = edge_names(feature)
    if not already:
        return "new", None, edges, "the fillet at the tip names no edge"

    mine, skipped = _match(shape, bottom.Shape, edges, _frame(source))
    if not mine:
        if not edges:
            return "new", None, edges, "no sharp edge was picked"
        return ("new", None, edges,
                "these edges were made by %s itself - they are already rounded" % feature.Label
                if skipped else "these edges are not edges of %s" % bottom.Label)
    if not touches(bottom.Shape, mine, already):
        return "new", None, edges, "these edges do not meet the edges %s already fillets" % feature.Label
    why = ("these edges meet the ones %s already fillets, and the kernel can only build that "
           "corner in one operation" % feature.Label)
    if len(fillets) > 1:
        why += " (%s sits on %s: their edges go into %s as well)" % (
            feature.Label, ", ".join(item.Label for item in fillets[1:]), feature.Label)
    return "extend", feature, edges, why


def extend(body, elements, radius=None, transaction=True):
    feature = tip_fillet(body)
    if feature is None:
        raise HDError("%s does not end with a fillet" % body.Label,
                      "Pick the edges and run Fillet: there is nothing to add to yet")
    support, stored = base_of(feature)
    if support is None:
        raise HDError("%s has no base feature" % feature.Label)
    hd = is_hd_fillet(feature)
    if hd and len(chain(feature)) > 1:
        return fold(body, elements, radius=radius, transaction=transaction)
    already = edge_names(feature)
    edges, skipped = in_support(body, support, elements)
    fresh = [name for name in edges if name not in already]
    if not fresh:
        if skipped and not edges:
            return {"added": [], "skipped": skipped, "folded": [], "feature": feature,
                    "converted": "", "kept_stock": "",
                    "message": "%s already rounds %s" % (feature.Label, ", ".join(skipped))}
        return {"added": [], "skipped": skipped, "folded": [], "feature": feature,
                "converted": "", "kept_stock": "",
                "message": "%s already fillets these edges" % feature.Label}
    document = body.Document
    before_volume = body.Shape.Volume
    before_faces = len(body.Shape.Faces)
    converted, kept_stock, conversion = "", "", None
    if not hd:
        from hybriddesign.ops import fillet_convert
        try:
            conversion = fillet_convert.check(body, feature, extra=fresh, radius=radius)
        except fillet_convert.NotConvertible as exc:
            kept_stock = exc.message
            App.Console.PrintLog("[HD] %s keeps one radius: %s\n" % (feature.Label, kept_stock))
    if transaction:
        document.openTransaction("HD Fillet: add edges")
    if conversion is not None:
        try:
            label = feature.Label
            feature = fillet_convert.convert(body, feature, transaction=False, plan=conversion)
        except Exception:
            if transaction:
                document.abortTransaction()
                document.recompute()
            raise
        converted, hd = label, True
        support, stored = base_of(feature)
    old = fillet_feature.picks(feature) if hd else None
    old_radius = feature.Radius.Value
    try:
        if hd:
            fillet_feature.edit_rows(feature, add=fresh)
        else:
            feature.Base = (support, stored + fresh)
        if radius is not None:
            feature.Radius = float(radius)
        document.recompute()

        unsound = fillet_feature.quality_problem(feature) if hd and not fillet_feature.error(feature) else ""
        if unsound or "Invalid" in feature.State or "Error" in " ".join(feature.State):
            detail = (fillet_feature.error(feature) or unsound) if hd else ""
            raise HDError("%s cannot fillet these edges together%s"
                          % (feature.Label, (": " + detail) if detail else ""),
                          "Try a smaller radius: the fillets have to meet inside the corner")
        after = body.Shape
        message = "%d edge(s) added to %s, radius %.3f mm" % (len(fresh), feature.Label,
                                                               feature.Radius.Value)
        if converted:
            message += " (converted so each edge can have its own radius)"
        elif kept_stock:
            message += "; it keeps one radius for every edge: %s" % kept_stock
        report = {"added": fresh, "skipped": skipped, "folded": [], "radius": feature.Radius.Value,
                  "faces": (before_faces, len(after.Faces)),
                  "volume": (before_volume, after.Volume),
                  "feature": feature, "converted": converted, "kept_stock": kept_stock,
                  "message": message}
        if transaction:
            document.commitTransaction()
        return report
    except Exception:
        if hd:
            fillet_feature.put_back(feature, old)
        else:
            feature.Base = (support, stored)
        feature.Radius = old_radius
        if transaction:
            document.abortTransaction()

        document.recompute()
        raise


def fold(body, elements=(), radius=None, transaction=True):
    feature = tip_fillet(body)
    if feature is None or not is_hd_fillet(feature):
        raise HDError("%s does not end with a HybridDesign fillet" % body.Label)
    fillets = chain(feature)
    bottom, rows, lost = folded(feature)
    if bottom is None:
        raise HDError("%s has no base feature" % fillets[-1].Label)
    if lost:
        raise HDError("%s cannot take in the edges of %s" % (feature.Label, fillets[-1].Label),
                      "%s no longer exist under the stack of fillets - delete %s and pick them again"
                      % (", ".join("%s.%s" % pair for pair in lost[:4]), fillets[1].Label))
    picked = elements_to_edges(body, list(elements or []))
    mine, skipped = _match(body.Shape, bottom.Shape, picked, _frame(body))
    common = float(radius) if radius is not None else float(feature.Radius.Value)
    names = [name for name, _radius in rows]
    fresh = [name for name in mine if name not in names]
    rows = rows + [(name, common) for name in fresh]
    shape = bottom.Shape
    try:
        work = [(fillet_feature.edge_index(name), value) for name, value in rows]
    except ValueError as exc:
        raise HDError(str(exc))
    built, why = fillet_feature.try_build(shape, work)
    if built is None:
        raise HDError("%s cannot round these edges together with %s: %s"
                      % (feature.Label, ", ".join(item.Label for item in fillets[1:]),
                         fillet_feature.refusal_text(shape, work, why)),
                      "Try a smaller radius: the fillets have to meet inside the corner")
    document = body.Document
    before_volume = body.Shape.Volume
    before_faces = len(body.Shape.Faces)
    if transaction:
        document.openTransaction("HD Fillet: fold fillets")
    taken = []
    try:
        for item in fillets[1:]:
            taken.append(item.Label)
            body.removeObject(item)
            document.removeObject(item.Name)
        if feature.BaseFeature is not bottom:
            raise HDError("%s did not come to sit on %s" % (feature.Label, bottom.Label))
        feature.EdgeNames = [name for name, _radius in rows]
        feature.EdgeRadii = [0.0 if abs(value - common) < SAME_RADIUS else value
                             for _name, value in rows]

        fillet_feature.adopt_refs(feature)
        feature.Radius = common
        document.recompute()
        if "Invalid" in feature.State or "Error" in " ".join(feature.State):
            raise HDError("%s cannot round the folded edges: %s"
                          % (feature.Label, fillet_feature.error(feature)))
        after = body.Shape
        report = {"added": fresh, "skipped": skipped, "folded": taken, "radius": common,
                  "faces": (before_faces, len(after.Faces)),
                  "volume": (before_volume, after.Volume),
                  "message": "%s now rounds %d edge(s) in one operation: %s taken in, %d edge(s) "
                             "added" % (feature.Label, len(rows), ", ".join(taken), len(fresh))}
        if transaction:
            document.commitTransaction()
        return report
    except Exception:
        if transaction:
            document.abortTransaction()
            document.recompute()
        raise


def _require(feature):
    if not is_hd_fillet(feature):
        raise HDError("%s is not a HybridDesign fillet" % getattr(feature, "Label", feature),
                      "Per-edge radii live in the fillet made by HybridDesign's Fillet command")
    return feature


def _aligned_radii(feature):
    count = len(feature.EdgeNames)
    radii = [max(0.0, float(value)) for value in list(feature.EdgeRadii)[:count]]
    return radii + [0.0] * (count - len(radii))


def _length(value):
    try:
        if isinstance(value, str):
            return float(App.Units.Quantity(value).Value)
        return float(getattr(value, "Value", value))
    except Exception:
        raise HDError("%r is not a length" % (value,))


def _position(feature, edge_name, now=False):
    name = str(edge_name)
    names = [] if now else [str(n) for n in feature.EdgeNames]
    stored = names.index(name) if name in names else None
    current = None
    try:
        for position, row in enumerate(fillet_feature.rows(feature)):
            if row.name == name:
                current = position if current is None else current
    except Exception:
        current = None
    if stored is not None and current is not None and stored != current:
        raise HDError("%s means two different edges of %s: it is stored on row %d and shown on row %d"
                      % (edge_name, feature.Label, stored + 1, current + 1),
                      "The base was renumbered - reopen the fillet and pick the row again")
    if stored is not None:
        return stored
    if current is not None:
        return current
    shown = [row.current or ("%s (lost)" % row.stored) for row in fillet_feature.rows(feature)]
    raise HDError("%s does not round %s" % (feature.Label, edge_name),
                  "It rounds %s" % (", ".join(shown) or "no edge yet"))


def _recompute(feature):
    feature.Document.recompute()


def _nothing_sharp(shape, elements):
    notes = []
    for name in elements:
        if str(name).startswith("Face"):
            try:
                left = sharp_edges_of_face(shape, name)[1]
            except HDError:
                continue
            kinds = sorted(set(kind for _edge, kind in left))
            notes.append("%s has no sharp edge (%s)" % (name, ", ".join(kinds) or "no edges"))
    return notes


def create(body, elements, radius, name="Fillet", recompute=True, through=None, chamfer=False):
    word = "Chamfer" if chamfer else "Fillet"
    if body is None or getattr(body, "TypeId", "") != BODY_TYPE:
        raise HDError("%s needs a PartDesign Body" % word, "Activate the body whose edges to %s"
                      % ("chamfer" if chamfer else "round"))
    tip = body.Tip
    if tip is None or tip.Shape.isNull():
        raise HDError("%s has nothing to round yet" % body.Label, "Make a solid first")
    broken.require(body, word)
    value = _length(radius)
    if value <= 0:
        raise HDError("The chamfer size must be greater than zero" if chamfer
                      else "The fillet radius must be greater than zero")
    elements = list(elements or [])
    edges, _skipped = in_support(body, tip, elements) if elements else ([], [])
    if elements and not edges:
        notes = _nothing_sharp(body.Shape, elements)
        if notes:
            raise HDError("Nothing to round on %s: %s" % (body.Label, "; ".join(notes)),
                          "Pick the edges, or a face that has sharp edges")
        raise HDError("None of %s is an edge of %s" % (", ".join(map(str, elements)), body.Label))
    feature = body.newObject(fillet_feature.FEATURE_TYPE, name)
    fillet_feature.HDFillet(feature, value)
    if chamfer:
        feature.HDKind = fillet_feature.CHAMFER_KIND
        feature.RoundThroughHoles = False
        feature.setEditorMode("RoundThroughHoles", 2)
    elif through is not None:
        feature.RoundThroughHoles = bool(through)
    feature.EdgeNames = edges
    feature.EdgeRadii = [0.0] * len(edges)
    fillet_feature.adopt_refs(feature, tip.Shape)
    for obj, shown in ((tip, False), (feature, True)):
        try:
            obj.Visibility = shown
        except Exception:
            pass
    if recompute:
        body.Document.recompute()
    return feature


def radii(feature):
    return fillet_feature.pairs(_require(feature))


def set_edge_radius(feature, edge_name, radius):
    _require(feature)
    position = _position(feature, edge_name)
    value = 0.0 if radius is None else _length(radius)
    if value < 0:
        raise HDError("The radius of %s cannot be negative" % edge_name)
    values = _aligned_radii(feature)
    values[position] = value
    feature.EdgeRadii = values
    _recompute(feature)
    return radii(feature)


def set_common_radius(feature, radius):
    _require(feature)
    value = _length(radius)
    if value <= 0:
        raise HDError("The fillet radius must be greater than zero")
    feature.Radius = value
    _recompute(feature)
    return radii(feature)


def add_edges(feature, elements, source=None):
    _require(feature)
    support = feature.BaseFeature
    if support is None:
        raise HDError("%s has no base feature" % feature.Label)
    if source is None:
        source = feature if not feature.Shape.isNull() else support
    shape = source.Shape
    elements = list(elements or [])
    wanted = _expand(shape, elements)
    edges, skipped = _match(shape, support.Shape, wanted, _frame(source))
    already = [row.current for row in fillet_feature.rows(feature)]
    fresh = [name for name in edges if name not in already]
    if fresh:
        fillet_feature.edit_rows(feature, add=fresh)
        _recompute(feature)
        message = "%d edge(s) added to %s" % (len(fresh), feature.Label)
    elif not wanted and elements:
        message = "; ".join(_nothing_sharp(shape, elements)) or "nothing to round"
    elif skipped and not edges:
        message = "%s already rounds %s" % (feature.Label, ", ".join(map(str, skipped)))
    else:
        message = "%s already rounds these edges" % feature.Label
    return {"added": fresh, "skipped": skipped, "message": message}


def remove_edge(feature, edge_name):
    _require(feature)
    position = _position(feature, edge_name)
    fillet_feature.edit_rows(feature, drop=position)
    _recompute(feature)
    return radii(feature)
