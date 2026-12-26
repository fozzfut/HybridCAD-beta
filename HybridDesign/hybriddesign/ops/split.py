# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Split Body: a body cut by a plane, a face or another body becomes one body per piece."""
import json

import FreeCAD as App
import Part

from hybriddesign import HDError, log
from hybriddesign.ops import body_ways, broken, context, geometry, refs, refusal as refusing, retry, solids

FEATURE_TYPE = "PartDesign::FeaturePython"
KIND = "HDSplitBody"
PLANE_TYPES = refs.PLANE_TYPES
TOL = 1e-6


def plane_frame(face):
    surface = face.Surface
    return App.Vector(surface.Position), App.Vector(surface.Axis)


class FrozenTool(object):
    __slots__ = ("kind", "shape", "label", "serial")
    _made = [0]

    def __init__(self, kind, shape, label):
        if kind not in ("plane", "face", "body"):
            raise ValueError("a frozen splitting tool is a plane, a face or a body, not %r" % (kind,))
        self.kind = kind

        self.shape = shape.copy(False, False, noElementMap=True)
        self.label = label
        FrozenTool._made[0] += 1
        self.serial = FrozenTool._made[0]

    def face(self):
        faces = getattr(self.shape, "Faces", None)
        if not faces:
            raise SplitRefused("the splitting %s from another file has no face" % self.kind)
        return faces[0]

    def plane(self):
        face = self.face()
        if not geometry.is_planar(face):
            raise SplitRefused("%s is not flat" % self.label)
        return plane_frame(face)


class SplitResult(object):
    __slots__ = ("feature", "bodies")

    def __init__(self, feature, bodies):
        self.feature = feature
        self.bodies = list(bodies)

    def __iter__(self):
        yield self.feature
        yield self.bodies


class SplitRefused(ValueError):
    pass


def _ref_parts(ref):
    if isinstance(ref, (tuple, list)):
        obj = ref[0] if ref else None
        sub = ref[1] if len(ref) > 1 else ""
        if isinstance(sub, (list, tuple)):
            sub = sub[0] if sub else ""
        return obj, sub or ""
    return ref, ""


def plane_face(point, normal, around):
    n = App.Vector(normal)
    if n.Length < TOL:
        raise SplitRefused("the splitting plane has no direction")
    n.normalize()
    bb = around.BoundBox
    centre = App.Vector(bb.Center)
    foot = centre.sub(App.Vector(n).multiply(centre.sub(App.Vector(point)).dot(n)))
    half = bb.DiagonalLength + 1.0
    return Part.Plane(foot, n).toShape(-half, half, -half, half)


def extended_face(face, around):
    surface = face.Surface
    if geometry.is_planar(face):
        return plane_face(*plane_frame(face), around)
    reach = around.BoundBox.DiagonalLength + face.BoundBox.DiagonalLength + 1.0
    u0, u1, v0, v1 = face.ParameterRange
    try:
        if surface.isUPeriodic():
            u0, u1 = u0, u0 + surface.UPeriod()
        else:
            u0, u1 = u0 - reach, u1 + reach
        if surface.isVPeriodic():
            v0, v1 = v0, v0 + surface.VPeriod()
        else:
            v0, v1 = v0 - reach, v1 + reach
        wide = surface.toShape(u0, u1, v0, v1)
        if wide.isNull() or not wide.isValid():
            return face
        return wide
    except Exception:
        return face


def tool_shape(kind, link, sub, plane_base, plane_normal, extend, base, frozen=None):
    if kind == "static":
        return plane_face(plane_base, plane_normal, base)
    if kind == "frozen":
        if frozen is None or frozen.isNull():
            raise SplitRefused("the splitting tool from another file is empty")
        if frozen.Solids:
            return frozen
        if not frozen.Faces:
            raise SplitRefused("the splitting tool from another file is not a face or a solid")
        face = frozen.Faces[0]
        return extended_face(face, base) if extend else face
    if link is None:
        raise SplitRefused("the splitting tool is gone")
    if kind == "plane":
        if link.TypeId == "PartDesign::Plane" and not link.Shape.isNull() and link.Shape.Faces:
            return plane_face(*plane_frame(link.Shape.Faces[0]), base)
        plc = link.Placement
        return plane_face(plc.Base, plc.Rotation.multVec(App.Vector(0, 0, 1)), base)
    if kind == "face":
        face = link.Shape.getElement(sub)
        if face is None or face.isNull():
            raise SplitRefused("%s of %s no longer exists" % (sub, link.Label))
        return extended_face(face, base) if extend else face
    if kind == "body":
        shape = link.Shape
        if shape.isNull() or not shape.Solids:
            raise SplitRefused("%s holds no solid" % link.Label)
        return shape
    raise SplitRefused("unknown splitting tool %r" % kind)


def cut_into_pieces(base, tool):
    import BOPTools.SplitAPI as SplitAPI
    return list(SplitAPI.slice(base, [tool], "Split").Solids)


def refusal(kind, extend, body_label, tool_label, base, tool):
    try:
        gap = base.distToShape(tool)[0]
    except Exception:
        gap = 0.0
    if kind == "frozen":
        kind = "body" if getattr(tool, "Solids", None) else "face"
    if kind == "face" and not extend:
        if gap > TOL:
            return ("The splitting face does not reach across %s: it does not even touch it - the nearest "
                    "point is %.6f mm away" % (body_label, gap),
                    "Tick Extend splitting tool, or pick a face or plane that crosses the whole body")
        return ("The splitting face does not reach across %s, so nothing is split" % body_label,
                "Tick Extend splitting tool, or pick a face or plane that crosses the whole body")
    if kind in ("plane", "static", "face"):
        if gap > TOL:
            return ("The splitting %s does not cross %s: it passes %.6f mm from it"
                    % ("face" if kind == "face" else "plane", body_label, gap),
                    "Pick a plane or a face that passes through the body")
        return ("The splitting %s only touches %s, so nothing is split"
                % ("face" if kind == "face" else "plane", body_label),
                "Pick a plane or a face that passes through the body")
    if gap > TOL:
        return ("%s does not touch %s - the nearest point is %.6f mm away, so nothing is split"
                % (tool_label, body_label, gap), "Move the bodies so that they overlap")
    return ("%s does not cut %s into pieces" % (tool_label, body_label),
            "Pick a tool that passes through the body")


class SplitFeature(object):
    def __init__(self, obj):
        self.ensure_properties(obj)
        obj.Proxy = self

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        if "ToolKind" not in have:
            obj.addProperty("App::PropertyString", "ToolKind", "Split", "plane, static, face or body")
        if "Tool" not in have:
            obj.addProperty("App::PropertyLinkSub", "Tool", "Split", "The splitting plane, face or body")
        if "PlaneBase" not in have:
            obj.addProperty("App::PropertyVector", "PlaneBase", "Split", "A point of a captured plane")
        if "PlaneNormal" not in have:
            obj.addProperty("App::PropertyVector", "PlaneNormal", "Split", "The normal of a captured plane")
        body_ways.properties(obj, "Split", body_ways.WAYS["split"])
        if "Extend" not in have:
            obj.addProperty("App::PropertyBool", "Extend", "Split", "Extend the splitting face across the body")
        if "ToolShape" not in have:
            obj.addProperty("Part::PropertyPartShape", "ToolShape", "Split",
                            "A splitting face or body from another file, frozen in the body's coordinates")
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Split", "Marks a HybridDesign split")
        if obj.HDKind != KIND:
            obj.HDKind = KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        self.ensure_properties(obj)

    @refusing.one_line(SplitRefused)
    def execute(self, obj):
        base_feature = obj.BaseFeature
        base = getattr(base_feature, "Shape", None)
        if base is None or base.isNull() or not base.Solids:
            raise SplitRefused("there is nothing to split")
        link, sub = _ref_parts(obj.Tool) if obj.Tool else (None, "")
        recipe = json.loads(obj.Recipe) if obj.Recipe else {}
        if obj.ToolKind == "static" and body_ways.follow(obj, recipe):
            _go_by(obj, recipe)
        frozen = obj.ToolShape if obj.ToolKind == "frozen" else None
        tool = tool_shape(obj.ToolKind, link, sub, obj.PlaneBase, obj.PlaneNormal, obj.Extend, base, frozen)
        pieces = cut_into_pieces(base, tool)
        if len(pieces) < 2:
            body = context.body_of(obj)
            raise SplitRefused(refusal(obj.ToolKind, obj.Extend, getattr(body, "Label", "the body"),
                                       getattr(link, "Label", "the tool"), base, tool)[0])
        obj.Shape = Part.makeCompound(pieces)

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_split(obj):
    return getattr(obj, "HDKind", "") == KIND


def classify(body, tool):
    if isinstance(tool, FrozenTool):
        return ("static" if tool.kind == "plane" else "frozen"), tool, "", tool.label
    obj, sub = _ref_parts(tool)
    if obj is None or not hasattr(obj, "TypeId"):
        raise HDError("Pick a splitting tool", "A plane, a face or a body")
    if obj.TypeId in PLANE_TYPES:
        return ("plane" if context.is_inside(body, obj) else "static"), obj, "", obj.Label
    if sub:
        if not sub.startswith("Face"):
            raise HDError("A splitting tool is a plane, a face or a body, not %s" % sub,
                          "Pick a face, a plane or a whole body")
        return "face", obj, sub, "%s %s" % (obj.Label, sub)
    tool_body = context.body_of(obj)
    if tool_body is not None and (context.is_body(obj) or solids.solids_of(getattr(obj, "Shape", None))):
        if tool_body is body:
            raise HDError("%s cannot split itself" % body.Label,
                          "Pick another body, a plane, or one of its faces")
        return "body", tool_body, "", tool_body.Label
    raise HDError("%s cannot split a body" % obj.Label, "Pick a plane, a face or a body")


SLICE_BUDGET_S = 0.30


def _cutter_for(body, tool, extend, feature=None):
    if not context.is_body(body):
        raise HDError("Split Body needs a body", "Pick the body to split")
    tip = body.Tip
    if tip is None or not solids.solids_of(getattr(tip, "Shape", None)):
        raise HDError("%s has no solid to split" % body.Label)
    kind, obj, sub, label = classify(body, tool)
    base = geometry.global_shape(body if feature is None else feature.BaseFeature)
    if isinstance(obj, FrozenTool):
        if obj.kind == "plane":
            return plane_face(*obj.plane(), base), base
        return tool_shape("frozen", None, "", None, None, extend, base, obj.shape), base
    if kind in ("plane", "static"):
        plc = geometry.global_placement(obj)
        point, normal = plc.Base, plc.Rotation.multVec(App.Vector(0, 0, 1))
        if obj.TypeId == "PartDesign::Plane":
            shape = getattr(obj, "Shape", None)
            if shape is not None and not shape.isNull() and shape.Faces:
                point, normal = plane_frame(geometry.global_shape(obj).Faces[0])
        return plane_face(point, normal, base), base
    if kind == "face":
        face = geometry.global_shape(obj, sub)
        if face is None or face.isNull():
            raise HDError("%s of %s no longer exists" % (sub, obj.Label))
        return (extended_face(face, base) if extend else face), base
    shape = geometry.global_shape(obj)
    if shape.isNull() or not shape.Solids:
        raise HDError("%s holds no solid" % label)
    return shape, base


def preview_tool(body, tool, *, extend=True, feature=None):
    cutter, _base = _cutter_for(body, tool, extend, feature)
    return None if (cutter is None or cutter.isNull()) else cutter


def preview_pieces(body, tool, *, extend=True, feature=None):
    import time
    cutter, base = _cutter_for(body, tool, extend, feature)
    started = time.perf_counter()
    pieces = cut_into_pieces(base, cutter)
    return pieces, time.perf_counter() - started


def _tool(body, tool):
    kind, obj, sub, label = classify(body, tool)
    out = dict(kind=kind, link=None, sub="", base=App.Vector(), normal=App.Vector(0, 0, 1), shape=None, label=label, plane=None)
    if isinstance(obj, FrozenTool):
        inv = geometry.global_placement(body).inverse()
        if kind == "static":
            point, normal = obj.plane()
            out.update(base=inv.multVec(point), normal=inv.Rotation.multVec(normal))
        else:
            frozen = obj.shape.copy(False, False, noElementMap=True)
            frozen.Placement = inv.multiply(frozen.Placement)
            out.update(shape=frozen)
    elif kind == "plane":
        out.update(link=obj)
    elif kind == "static":
        plc = geometry.global_placement(obj)
        inv = geometry.global_placement(body).inverse()
        out.update(base=inv.multVec(plc.Base), normal=inv.Rotation.multVec(plc.Rotation.multVec(App.Vector(0, 0, 1))), plane=obj)
    elif kind == "face":
        resolved = refs.resolve(body, obj, [sub], make_face=False)
        out.update(link=resolved.obj, sub=resolved.subs[0] if resolved.subs else sub)
    else:
        out.update(link=refs.resolve(body, obj, []).obj)
    return out


def _had(feature):
    link, sub = _ref_parts(feature.Tool) if feature.Tool else (None, "")
    return dict(kind=feature.ToolKind, link=link, sub=sub, base=feature.PlaneBase, normal=feature.PlaneNormal,
                shape=feature.ToolShape if feature.ToolKind == "frozen" else None, label=getattr(link, "Label", "the tool"))


def _write(feature, cut):
    feature.ToolKind = cut["kind"]
    feature.Tool = (cut["link"], [cut["sub"]]) if cut["link"] is not None else None
    if cut["shape"] is not None:
        feature.ToolShape = cut["shape"]
    feature.PlaneBase, feature.PlaneNormal = cut["base"], cut["normal"]
    if cut["plane"] is not None:
        _go_by(feature, dict(kind="split", ways=[body_ways.take(feature, "Plane", cut["plane"])]))
    else:
        feature.Plane, feature.Recipe = None, ""


def _go_by(feature, recipe):
    way = recipe["ways"][0]
    feature.PlaneBase, feature.PlaneNormal = App.Vector(*way["point"]), App.Vector(*way["along"])
    feature.Recipe = json.dumps(recipe)


def _pieces(body, base, cut, extend):
    try:
        cutter = tool_shape(cut["kind"], cut["link"], cut["sub"], cut["base"], cut["normal"], extend, base, cut["shape"])
        return cut_into_pieces(base, cutter), cutter
    except SplitRefused as exc:
        raise HDError("%s cannot split %s: %s" % (cut["label"], body.Label, exc))


def tool_of(feature):
    had, body = _had(feature), context.body_of(feature)
    plane = body_ways.picked(feature, "Plane") if had["kind"] == "static" else None
    if plane is not None:
        return plane[0]
    if had["kind"] in ("static", "frozen"):
        shape = had["shape"].copy() if had["kind"] == "frozen" else plane_face(had["base"], had["normal"],
                                                                              feature.BaseFeature.Shape)
        shape.Placement = geometry.global_placement(body).multiply(shape.Placement)
        kind = "plane" if had["kind"] == "static" else "body" if shape.Solids else "face"
        return FrozenTool(kind, shape, "the %s it was split with" % kind)
    link, sub = had["link"], had["sub"]
    if refs.is_auto_reference(link):
        target, subs = refs.target_of(link)
        link, sub = (target, subs[0] if subs else "") if target is not None else (link, sub)
    return (link, sub) if had["kind"] == "face" else link


def change(feature, tool=None, *, extend=True):
    body, doc = context.body_of(feature), feature.Document
    base, had = feature.BaseFeature.Shape, _had(feature)
    if tool is not None and not isinstance(tool, FrozenTool):
        obj = _ref_parts(tool)[0]
        if obj is feature or feature in obj.OutListRecursive:
            raise HDError("%s is made of what %s splits" % (obj.Label, feature.Label),
                          "Pick a plane, a face or a body that is there before it")
    cut = had if tool is None else _tool(body, tool)
    pieces, cutter = _pieces(body, base, cut, extend)
    if len(pieces) < 2:
        message, hint = refusal(cut["kind"], extend, body.Label, cut["label"], base, cutter)
        raise HDError(message, hint)
    loose = solids.loose_pieces(feature)
    used = [link[0] for link in (feature.Tool, feature.Plane) if link and refs.is_auto_reference(link[0])]
    if tool is not None:
        _write(feature, cut)
    feature.Extend = bool(extend)
    doc.recompute([feature])
    if not retry.feature_ok(feature) or len(feature.Shape.Solids) < 2:
        raise HDError("%s could not split %s (state: %s)" % (feature.Label, body.Label, ", ".join(feature.State) or "unknown"))
    made, gone = solids.settle(feature, loose)
    body_ways.drop_unused(feature, used)
    log("split %s changed: %s" % (feature.Label, ", ".join([b.Label for b in made] + ["no more " + x for x in gone]) or "same bodies"))
    return made, gone


def split_body(body, tool, *, extend=True, name=None):
    if not context.is_body(body):
        raise HDError("Split Body needs a body", "Pick the body to split")
    tip = body.Tip
    if tip is None or not solids.solids_of(getattr(tip, "Shape", None)):
        raise HDError("%s has no solid to split" % body.Label)
    broken.require(body, "Split Body")
    classify(body, tool)
    doc = body.Document
    base = tip.Shape.copy()
    before = set(o.Name for o in doc.Objects)
    feature = None
    try:
        cut = _tool(body, tool)
        pieces, cutter = _pieces(body, base, cut, extend)
        if len(pieces) < 2:
            message, hint = refusal(cut["kind"], extend, body.Label, cut["label"], base, cutter)
            raise HDError(message, hint)
        feature = body.newObject(FEATURE_TYPE, "Split")
        SplitFeature(feature)
        solids.attach_view(feature)
        _write(feature, cut)
        feature.Extend = bool(extend)
        feature.Label = name or context.next_label(doc, "Split")
        if body.Tip is not feature:
            body.Tip = feature

        doc.recompute([feature, body])
        if not retry.feature_ok(feature) or len(feature.Shape.Solids) < 2:
            raise HDError("%s could not split %s (state: %s)" % (feature.Label, body.Label,
                                                                ", ".join(feature.State) or "unknown"))
        try:
            tip.Visibility = False
            feature.Visibility = True
        except Exception:
            pass
        separated = solids.separate_solids(body, previous=base)
    except Exception:
        for created in reversed([o.Name for o in doc.Objects if o.Name not in before]):
            try:
                if doc.getObject(created) is not None:
                    doc.removeObject(created)
            except Exception:
                pass
        try:
            if body.Tip is not tip:
                body.Tip = tip
            tip.Visibility = True
        except Exception:
            pass
        doc.recompute()
        raise
    log("split %s with %s: %s" % (body.Label, cut["label"],
                                  ", ".join("%s %.6f mm3" % (b.Label, b.Shape.Volume)
                                            for b in [body] + separated.bodies)))
    return SplitResult(feature, separated.bodies)
