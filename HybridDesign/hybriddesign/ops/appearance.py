# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Put a colour on a part: the half that works on the document, with no Qt in it."""
import math

import FreeCAD as App

from hybriddesign import log, palette
from hybriddesign.ops import context, edge_id

BODY_TYPE = "PartDesign::Body"


def _view_of(obj):
    try:
        return obj.ViewObject
    except Exception:
        return None


def _occurrence_of_other_file(obj):
    try:
        return obj.TypeId == "App::Link" and obj.getLinkedObject(True).Document is not obj.Document
    except Exception:
        return False


class ElementTarget(object):
    __slots__ = ("link", "sub", "body")

    def __init__(self, link, sub, body):
        self.link, self.sub, self.body = link, sub, body

    @property
    def key(self):
        return self.sub + "Face"

    @property
    def Document(self):
        return self.link.Document

    @property
    def Label(self):
        return "%s / %s" % (self.link.Label, self.body.Label)

    @property
    def Name(self):
        return "%s.%s" % (self.link.Name, self.sub)

    def same(self, other):
        return isinstance(other, ElementTarget) and other.link is self.link and other.sub == self.sub

    def colours(self):
        try:
            return dict(self.link.ViewObject.getElementColors() or {})
        except Exception:
            return {}

    def __repr__(self):
        return "ElementTarget(%s)" % self.Label


def _bodies_shown(obj, limit=2, depth=0):
    if obj is None or depth > 8:
        return 0
    try:
        target = obj.getLinkedObject(True) if obj.TypeId == "App::Link" else obj
    except Exception:
        target = obj
    if getattr(target, "TypeId", "") == BODY_TYPE:
        return 1
    count = 0
    for child in (getattr(target, "Group", None) or []):
        count += _bodies_shown(child, limit, depth + 1)
        if count >= limit:
            break
    return count


def element_target(occurrence, rest, body):
    if occurrence is None or body is None or _bodies_shown(occurrence) < 2:
        return None
    parts = [p for p in (rest or "").split(".") if p and not p.startswith(";")]
    for k in range(1, len(parts) + 1):
        sub = ".".join(parts[:k]) + "."
        try:
            obj = occurrence.getSubObject(sub, retType=1)
        except Exception:
            obj = None
        if obj is None:
            return None
        try:
            shown = obj.getLinkedObject(True) if obj.TypeId == "App::Link" else obj
        except Exception:
            shown = obj
        if shown is body:
            return ElementTarget(occurrence, sub, body)
    return None


def bodies_under(obj):
    if obj is None:
        return []
    if isinstance(obj, ElementTarget):
        return [obj]
    if getattr(obj, "TypeId", "") == BODY_TYPE:
        return [obj]
    if _occurrence_of_other_file(obj):
        return [obj]
    own = context.body_of(obj)
    if own is not None:
        return [own]
    found = []
    for child in (getattr(obj, "Group", None) or []):
        for body in bodies_under(child):
            if all(body is not b for b in found):
                found.append(body)
    return found


def targets(objects):
    out = []
    for obj in objects or []:
        for body in bodies_under(obj):
            if all(body is not b and not (isinstance(b, ElementTarget) and b.same(body)) for b in out):
                out.append(body)
    return out


def colour_of(obj):
    if isinstance(obj, ElementTarget):
        own = obj.colours().get(obj.key)
        if own is not None:
            return (own[0], own[1], own[2])
        view = _view_of(obj.link)
        if view is not None and getattr(view, "OverrideMaterial", False):
            return colour_of(obj.link)
        return colour_of(obj.body)
    view = _view_of(obj)
    if view is None:
        return None
    appearance = getattr(view, "ShapeAppearance", None)
    try:
        if appearance:
            diffuse = appearance[0].DiffuseColor
            return (diffuse[0], diffuse[1], diffuse[2])
    except Exception:
        pass
    try:
        colour = view.ShapeColor
        return (colour[0], colour[1], colour[2])
    except Exception:
        return None


def _oklab(rgb):
    lightness, chroma, hue = palette.rgb_to_oklch(rgb)
    radians = math.radians(hue)
    return lightness, chroma * math.cos(radians), chroma * math.sin(radians)


def _distance(a, b):
    first, second = _oklab(a), _oklab(b)
    return sum((first[i] - second[i]) ** 2 for i in range(3)) ** 0.5


def nearest(rgb, dark=None):
    if dark is None:
        dark = _dark()
    colours = palette.colours(dark)
    best, best_d = 0, None
    for index, candidate in enumerate(colours):
        d = _distance(rgb, candidate)
        if best_d is None or d < best_d:
            best, best_d = index, d
    return best, palette.names()[best]


def _dark():
    try:
        from hybriddesign.gui import theme
        return bool(theme.is_dark())
    except Exception:
        return False


SWATCH_TOLERANCE = 0.02


def swatch_of(obj, tolerance=SWATCH_TOLERANCE, dark=None):
    rgb = colour_of(obj)
    if rgb is None:
        return None
    if dark is None:
        dark = _dark()
    index, name = nearest(rgb, dark)
    return (index, name) if _distance(rgb, palette.colours(dark)[index]) <= tolerance else None


def paint(objects, rgb):
    painted = []
    if rgb is None:
        red = green = blue = None
    else:
        red, green, blue = (float(c) for c in rgb)
    for body in targets(objects):
        if isinstance(body, ElementTarget):
            try:
                colours = body.colours()
                if rgb is None:
                    colours.pop(body.key, None)
                else:
                    colours[body.key] = (red, green, blue, 1.0)
                body.link.ViewObject.setElementColors(colours)
                painted.append(body)
            except Exception as exc:
                log("could not colour %s: %s" % (body.Label, exc))
            continue
        if rgb is None:
            red, green, blue = default_colour()
        view = _view_of(body)
        if view is None:
            continue
        try:
            if _occurrence_of_other_file(body):
                view.OverrideMaterial = True
                material = view.ShapeAppearance[0] if view.ShapeAppearance else App.Material()
                material.DiffuseColor = (red, green, blue, 0.0)
                view.ShapeAppearance = (material,)
                painted.append(body)
                continue
            appearance = getattr(view, "ShapeAppearance", None)
            if appearance is not None:
                material = appearance[0] if appearance else App.Material()
                material.DiffuseColor = (red, green, blue, 0.0)
                view.ShapeAppearance = (material,)
            view.ShapeColor = (red, green, blue)
            painted.append(body)
        except Exception as exc:
            log("could not colour %s: %s" % (getattr(body, "Label", "?"), exc))
    return painted


VIEW_PARAMS = "User parameter:BaseApp/Preferences/View"
DEFAULT_SHAPE_COLOUR = "DefaultShapeColor"


FALLBACK_DEFAULT = (0.8, 0.8, 0.8)


def default_colour():
    try:
        packed = App.ParamGet(VIEW_PARAMS).GetUnsigned(DEFAULT_SHAPE_COLOUR, 0)
    except Exception:
        packed = 0
    if not packed:
        return FALLBACK_DEFAULT
    return (((packed >> 24) & 0xFF) / 255.0,
            ((packed >> 16) & 0xFF) / 255.0,
            ((packed >> 8) & 0xFF) / 255.0)


def reset(objects):
    return paint(objects, None)


def paint_swatch(objects, name, dark=None):
    names = list(palette.names())
    if name not in names:
        raise KeyError("no swatch called %r (the palette has %s)" % (name, names))
    index = names.index(name)
    if dark is None:
        dark = _dark()
    return paint(objects, palette.colour(index, dark)), index


VISUAL_PROPERTIES = ("Transparency", "LineColor", "PointColor", "ShapeAppearance")
_FACE = "Face"


def looks_of_its_material(obj):
    materials = materials_of(obj)
    if not materials:
        return False
    try:
        said = obj.ShapeMaterial.AppearanceProperties.get("DiffuseColor")
        own = [float(v) for v in said.strip("() ").split(",")[:3]] if isinstance(said, str) else list(said)[:3]
        return len(own) == 3 and all(abs(a - b) < 0.005 for m in materials for a, b in zip(m.DiffuseColor, own))
    except Exception:
        return False


def _same(a, b):
    try:
        return a is b or (a is not None and b is not None and a.Name == b.Name and a.Document is b.Document)
    except Exception:
        return False


def is_feature(obj):
    try:
        return obj.isDerivedFrom("PartDesign::Feature")
    except Exception:
        return False


def worn_from(obj):
    for _ in range(64):
        beneath = getattr(obj, "Source", None) if getattr(obj, "HDKind", "") == "HDImportedShape" else None
        if getattr(obj, "TypeId", "") in context.LINK_TYPES and not getattr(_view_of(obj), "OverrideMaterial", False):
            beneath = obj.LinkedObject
        if beneath is None:
            break
        obj = beneath
    return obj


def materials_of(obj):
    view = _view_of(worn_from(obj))
    if view is None:
        return None
    try:
        return list(view.ShapeAppearance)
    except Exception:
        return None


def _key(material):
    d = material.DiffuseColor
    return (round(d[0], 4), round(d[1], 4), round(d[2], 4), round(material.Transparency, 4))


def looks_like(materials, reference):
    if not materials or reference is None:
        return False
    ref = _key(reference)
    return all(_key(m) == ref for m in materials)


def dominant(materials):
    counts, first = {}, {}
    for m in materials:
        k = _key(m)
        counts[k] = counts.get(k, 0) + 1
        first.setdefault(k, m)
    best = max(counts, key=lambda k: counts[k])
    return first[best]


def feature_source(feature):
    base = getattr(feature, "BaseFeature", None)
    if base is not None:
        return base
    try:
        base = feature.getBaseObject(True)
    except Exception:
        base = None
    if base is not None and not _same(base, feature) and is_feature(base):
        return base
    return context.body_of(feature) if not context.is_body(feature) else None


def body_source(body):
    base = getattr(body, "BaseFeature", None)
    candidates = [base] if base is not None else []
    for feature in getattr(body, "Group", None) or []:
        if getattr(feature, "TypeId", "") == "PartDesign::FeatureBase":
            candidates.append(getattr(feature, "BaseFeature", None))
    for candidate in candidates:
        if candidate is None:
            continue
        owner = context.body_of(candidate)
        if owner is not None and not _same(owner, body):
            return owner
        if owner is None:
            return candidate
    return None


def _face_index(source, mapped):
    try:
        name = source.Shape.getElementName(mapped)
    except Exception:
        name = mapped
    if not isinstance(name, str) or not name.startswith(_FACE) or not name[len(_FACE):].isdigit():
        return None
    return int(name[len(_FACE):])


def _inner_point(face):
    try:
        u0, u1, v0, v1 = face.ParameterRange
    except Exception:
        return None
    for a, b in ((0.5, 0.5), (0.31, 0.37), (0.69, 0.63), (0.27, 0.71), (0.73, 0.29), (0.5, 0.15), (0.15, 0.5)):
        u, v = u0 + (u1 - u0) * a, v0 + (v1 - v0) * b
        try:
            point = face.valueAt(u, v)
            if face.isInside(point, 1e-7, True):
                return point, face.normalAt(u, v)
        except Exception:
            continue
    return None


ON_FACE = 1e-6


def _lying_on(face, source_faces):
    import Part
    inner = _inner_point(face)
    if inner is None:
        return None
    point, normal = inner
    vertex = Part.Vertex(point)
    for index, (box, other) in enumerate(source_faces, 1):
        if not box.isInside(point):
            continue
        try:
            if other.distToShape(vertex)[0] > ON_FACE:
                continue
            u, v = other.Surface.parameter(point)
            if other.normalAt(u, v).dot(normal) > 0.99:
                return index
        except Exception:
            continue
    return None


def _face_materials(obj, source, materials):
    fallback = dominant(materials)
    try:
        faces = obj.Shape.Faces
    except Exception:
        return [fallback]
    source_faces = None
    told = []
    for index, face in enumerate(faces, 1):
        number = None
        try:
            for entry in edge_id.history(obj, "%s%d" % (_FACE, index)):
                holder = entry[0]
                if isinstance(holder, str):
                    holder = obj.Document.getObject(holder)
                if _same(holder, source):
                    k = _face_index(source, entry[1])
                    if k is not None and 1 <= k <= len(materials):
                        number = k
                    break
        except Exception:
            pass
        told.append(number)
    out = []
    for face, number in zip(faces, told):
        several = number is not None and told.count(number) > 1 and _key(materials[number - 1]) != _key(fallback)
        if number is None or several:
            if source_faces is None:
                source_faces = []
                for other in source.Shape.Faces:
                    box = other.BoundBox
                    box.enlarge(ON_FACE * 10)
                    source_faces.append((box, other))
            lies = _lying_on(face, source_faces)
            if several and lies != number:
                if any(t == number and _lying_on(f, source_faces) == number for f, t in zip(faces, told) if f is not face):
                    number = None
            elif number is None:
                number = lies
        out.append(materials[number - 1] if number is not None and number <= len(materials) else fallback)
    return out


def inherit(obj, source, per_face=True):
    view, source_view = _view_of(obj), _view_of(worn_from(source))
    if view is None or source_view is None:
        return False
    materials = materials_of(source)
    if not materials:
        return False
    try:
        faces = len(source.Shape.Faces)
    except Exception:
        faces = 0
    if per_face and len(materials) > 1 and len(materials) == faces and len(set(_key(m) for m in materials)) > 1:
        wanted = _face_materials(obj, source, materials)
    else:
        wanted = [materials[0] if len(materials) == 1 else dominant(materials)]
    took = False
    for prop in VISUAL_PROPERTIES:
        try:
            if prop not in view.PropertiesList or prop not in source_view.PropertiesList:
                continue
            value = wanted if prop == "ShapeAppearance" else getattr(source_view, prop)
            if prop == "ShapeAppearance" and len(wanted) > 1 and looks_like(wanted, wanted[0]):
                value = [wanted[0]]
            setattr(view, prop, value)
            took = True
        except Exception as exc:
            log("%s did not take %s of %s: %s" % (getattr(obj, "Label", "?"), prop, getattr(source, "Label", "?"), exc))
    return took
