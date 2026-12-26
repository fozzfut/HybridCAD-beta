# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Which face a chamfer measures its distance and its angle on, read from the feature."""
import FreeCAD as App
import Part

CHAMFER_TYPE = "PartDesign::Chamfer"
EQUAL, TWO, ANGLE = "Equal distance", "Two distances", "Distance and Angle"


def is_chamfer(obj):
    try:
        return obj is not None and obj.TypeId == CHAMFER_TYPE
    except Exception:
        return False


def has_rule(obj):
    return is_chamfer(obj) and "ReferenceMode" in obj.PropertiesList


def base_object(obj):
    try:
        base = obj.Base[0] if obj.Base else None
    except Exception:
        base = None
    return base if base is not None else getattr(obj, "BaseFeature", None)


def base_shape(obj):
    base = base_object(obj)
    if base is None:
        return None
    shape = base.Shape.copy()
    shape.Placement = App.Placement()
    return shape


def _index(items, sub):
    for i, s in enumerate(items, 1):
        if s.isSame(sub):
            return i
    return 0


def chamfered_edges(obj, shape=None):
    shape = shape if shape is not None else base_shape(obj)
    if shape is None:
        return []
    subs = []
    try:
        subs = list(obj.Base[1])
    except Exception:
        pass
    if getattr(obj, "UseAllEdges", False):
        subs = ["Edge%d" % i for i in range(1, len(shape.Edges) + 1)]
    out = []
    for sub in subs:
        try:
            el = shape.getElement(sub)
        except Exception:
            continue
        edges = [el] if sub.startswith("Edge") else list(el.Edges) if sub.startswith(("Face", "Wire")) else []
        for e in edges:
            name = "Edge%d" % _index(shape.Edges, e)
            if name in out or name == "Edge0":
                continue
            faces = shape.ancestorsOfType(e, Part.Face)
            if len(faces) != 2:
                continue
            out.append(name)
    return out


def legacy_record(obj, shape=None):
    shape = shape if shape is not None else base_shape(obj)
    if shape is None:
        return []
    flip = bool(getattr(obj, "FlipDirection", False))
    rec = []
    for name in chamfered_edges(obj, shape):
        e = shape.getElement(name)
        faces = shape.ancestorsOfType(e, Part.Face)
        f = faces[-1] if flip else faces[0]
        rec.append((name, "Face%d" % _index(shape.Faces, f)))
    return rec


def record(obj):
    if not is_chamfer(obj) or getattr(obj, "ChamferType", EQUAL) == EQUAL:
        return []
    if "ReferenceFaces" in obj.PropertiesList:
        out = []
        for r in obj.ReferenceFaces:
            e, _, f = r.partition(":")
            if e and f:
                out.append((e, f))
        if out or obj.ReferenceMode != "Legacy":
            return out

    return legacy_record(obj)


def reference_face_names(obj):
    counts = {}
    for _, f in record(obj):
        counts[f] = counts.get(f, 0) + 1
    return list(counts.items())


def _on_surface(face, ref, tol=1e-7):
    try:
        if type(face.Surface) is not type(ref.Surface):
            return False
        u0, u1, v0, v1 = face.ParameterRange
        for (a, b) in ((0.25, 0.25), (0.5, 0.5), (0.75, 0.6)):
            p = face.valueAt(u0 + a * (u1 - u0), v0 + b * (v1 - v0))
            q = ref.Surface.value(*ref.Surface.parameter(p))
            if (p - q).Length > tol:
                return False
        return face.distToShape(ref)[0] < tol
    except Exception:
        return False


def highlight_faces(obj):
    names = [f for f, _ in reference_face_names(obj)]
    if not names or obj.Shape.isNull():
        return []
    shape = base_shape(obj)
    refs = [shape.getElement(n) for n in names]
    result = obj.Shape.copy()
    result.Placement = App.Placement()
    out = []
    for i, face in enumerate(result.Faces, 1):
        if any(_on_surface(face, r) for r in refs):
            out.append("Face%d" % i)
    return out


def describe(obj):
    typ = getattr(obj, "ChamferType", EQUAL)
    if typ == EQUAL:
        return "Equal distance: both faces of every edge get Size."
    faces = reference_face_names(obj)
    if not faces:
        return ""
    what = "Size and Angle are measured from" if typ == ANGLE else "Size is measured on"
    other = "" if typ == ANGLE else " Size 2 goes on the other face."
    if len(faces) == 1:
        where = "the highlighted face (%s) for every edge." % faces[0][0] if len(record(obj)) > 1 else \
            "the highlighted face (%s)." % faces[0][0]
    else:
        where = "the highlighted faces: %s." % ", ".join("%s (%d edge%s)" % (f, n, "" if n == 1 else "s") for f, n in faces)
    text = "%s %s%s Flip direction swaps the faces." % (what, where, other)
    if has_rule(obj) and obj.ReferenceMode == "Legacy":
        text += (" This chamfer keeps the face order of an older FreeCAD (Reference mode: Legacy); "
                 "'Consistent faces' puts Size on the same face for every edge.")
    elif not has_rule(obj):
        text += " This FreeCAD picks the face by topology order and cannot keep it the same for every edge."
    return text


def make_consistent(obj):
    if has_rule(obj) and obj.ReferenceMode != "Consistent":
        obj.ReferenceMode = "Consistent"
        obj.recompute()
        return True
    return False
