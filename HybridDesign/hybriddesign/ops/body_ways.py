# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a pattern of a body with its copies combined into it (patterns.BodyPattern) and the mirror image of a body (patterns.BodyMirror) go by - an edge, an axis, a face, a plane -, and that they follow it."""
import FreeCAD as App

from hybriddesign import log
from hybriddesign.ops import component, context, geometry, patterns, refs, refusal

WAYS = {"rectangular": ("Direction", "Direction2"), "circular": ("Axis",), "mirror": ("MirrorPlane",), "split": ("Plane",)}
PLANES = ("MirrorPlane", "Plane")

ACROSS = {"X_Axis": "YZ_Plane", "Y_Axis": "XZ_Plane", "Z_Axis": "XY_Plane"}
SAME = 1e-9


def properties(obj, group, names):
    for name in names:
        if name not in obj.PropertiesList:
            obj.addProperty("App::PropertyLinkSub", name, group, "What it goes along or about")
    if "Recipe" not in obj.PropertiesList:
        obj.addProperty("App::PropertyString", "Recipe", group, "The numbers it was made with (JSON)", 4)


def across(obj):
    role = dict(ACROSS, **{plane: axis for axis, plane in ACROSS.items()}).get(getattr(obj, "Role", None))
    origin = next((o for o in obj.InList if o.TypeId == "App::Origin"), None) if role is not None else None
    return next((o for o in origin.OriginFeatures if o.Role == role), None) if origin is not None else None


def _brought_in(body, prop, obj, sub):
    if not sub and not context.is_inside(body, obj):
        plane = obj if obj.TypeId in refs.PLANE_TYPES else across(obj) if obj.TypeId == "App::Line" else None
        if plane is not None:
            return refs.resolve_plane(body, plane).obj, [""]
    if prop == "Axis":
        return patterns._axis(body, (obj, sub))
    link = patterns._link_sub(patterns._resolve(body, (obj, sub), make_face=False))
    if not link[1][0] and refs.is_auto_binder(link[0]):
        link = link[0], ["Face1" if link[0].Shape.Faces else "Edge1"]
    return link


def _own(link):
    obj, sub = patterns._ref_parts(link)
    if sub in patterns.SKETCH_AXES or not sub:
        axis = patterns.SKETCH_AXES[sub] if sub else App.Vector(1, 0, 0) if obj.TypeId == "App::Line" else App.Vector(0, 0, 1)
        return App.Vector(obj.Placement.Base), patterns._unit(obj.Placement.Rotation.multVec(axis))
    element = obj.Shape.getElement(sub)
    if element.ShapeType == "Face":
        surface = element.Surface
        if geometry.is_planar(element):
            return App.Vector(surface.Position), patterns._outward_normal(element)
        return App.Vector(surface.Center), patterns._unit(surface.Axis)
    if geometry.is_straight(element):
        a, b = element.valueAt(element.FirstParameter), element.valueAt(element.LastParameter)
        return App.Vector(a), patterns._unit(b - a)
    return App.Vector(element.Curve.Center), patterns._unit(element.Curve.Axis)


def _stands(body, link):
    other = refs.target_of(link[0])[0] if refs.is_plane_reference(link[0]) else None
    if other is None:
        return None, ""
    theirs = set(o.Name for o in component.container_chain(other))
    within = next((o for o in component.container_chain(body)[1:] if o.Name in theirs), None)
    frame = geometry.global_placement(within) if within is not None else App.Placement()
    return frame.inverse().multiply(geometry.global_placement(body)), within.Name if within is not None else ""


def _in_the_world(prop, ref):
    if prop in PLANES:
        return patterns._plane_world(ref)
    return patterns.world_axis(ref) if prop == "Axis" else (App.Vector(), patterns.world_direction(ref))


def take(feature, prop, ref):
    body = context.body_of(feature)
    inverse = geometry.global_placement(body).inverse()
    point, along = _in_the_world(prop, ref)
    way = dict(point=list(inverse.multVec(point)), along=list(inverse.Rotation.multVec(along)), sign=1, stood=None, within="")
    link = None
    if not isinstance(ref, (App.Vector, patterns.Held)):
        obj, sub = patterns._ref_parts(ref)
        sub = sub or (patterns._whole_direction_sub(obj) if prop.startswith("Direction") else "")
        if obj.Document is feature.Document and not (sub in patterns.SKETCH_AXES and not context.is_inside(body, obj)):
            try:
                link = _brought_in(body, prop, obj, sub)
                point, own = _own(link)
                sign = -1 if own.dot(App.Vector(*way["along"])) < 0 else 1
                stood, within = _stands(body, link)
                way = dict(point=list(point), along=list(own * sign), sign=sign, within=within,
                           stood=list(stood.toMatrix().A) if stood is not None else None)
            except Exception as exc:
                log("%s does not follow %s: %s" % (feature.Label, obj.Label, exc))
                link = None
    setattr(feature, prop, link)
    return way


def _now(feature, prop, way):
    link = getattr(feature, prop, None)
    if way is None or not link or link[0] is None:
        return way
    obj, sub = patterns._ref_parts(link)
    try:
        point, along = _own(link)
    except Exception:
        raise refusal.Refused("%s%s, which it goes by, is gone" % (sub + " of " if sub else "", obj.Label))
    if way["stood"] is not None:
        stands, within = _stands(context.body_of(feature), link)
        if stands is not None and within == way["within"]:
            back = App.Placement(App.Matrix(*way["stood"])).inverse().multiply(stands)
            point, along = back.multVec(point), back.Rotation.multVec(along)
    along = along * way["sign"]
    if max(abs(a - b) for one, two in ((point, way["point"]), (along, way["along"])) for a, b in zip(one, two)) < SAME:
        return way
    return dict(way, point=list(point), along=list(along))


def follow(feature, recipe):
    props = WAYS.get(recipe.get("kind"), ())
    ways = [_now(feature, prop, way) for prop, way in zip(props, recipe.get("ways", ()))]
    moved = any(a is not b for a, b in zip(ways, recipe.get("ways", ())))
    recipe["ways"] = ways
    return moved


def held(feature, way):
    world = geometry.global_placement(context.body_of(feature))
    return patterns.Held(world.multVec(App.Vector(*way["point"])), world.Rotation.multVec(App.Vector(*way["along"])))


def picked(feature, prop):
    link = getattr(feature, prop, None)
    if not link or link[0] is None:
        return None
    obj, sub = patterns._ref_parts(link)
    if refs.is_auto_reference(obj):
        target, subs = refs.target_of(obj)
        if target is not None and prop not in PLANES and target.TypeId == "App::Plane":
            target = across(target)
        return (target, subs[0] if subs else "") if target is not None else (obj, sub)
    return obj, sub


def drop_unused(feature, used):
    unused = refs.collect_unused(context.body_of(feature))
    for old in used:
        if any(b is old for b in unused):
            feature.Document.removeObject(old.Name)
