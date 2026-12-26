# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HD Scale: scale a body about a point, uniformly or per axis, as a feature of that body."""
import FreeCAD as App

from hybriddesign import HDError
from hybriddesign.ops import broken, element_names, geometry, prepared_result, refusal

FEATURE_TYPE = "PartDesign::FeaturePython"
BODY_TYPE = "PartDesign::Body"
KIND = "HDScale"

NAMING = "HDX", {"whole": True}


class ScaleRefused(ValueError):
    pass


def is_hd_scale(obj):
    try:
        return obj is not None and obj.TypeId == FEATURE_TYPE and getattr(obj, "HDKind", "") == KIND
    except Exception:
        return False


def _num(value):
    return "%g" % round(float(value), 9)


def factors_of(factor=1.0, factors=None):
    if factors is not None:
        values = [float(v) for v in factors]
        if len(values) != 3:
            raise ScaleRefused("give three factors, X Y and Z")
        return tuple(values)
    value = float(factor)
    return (value, value, value)


def check(fx, fy, fz):
    if fx == fy == fz:
        if fx <= 0:
            raise ScaleRefused("a scale factor must be greater than zero, not %s" % _num(fx))
        return
    bad = ["%s %s" % (axis, _num(v)) for axis, v in zip("XYZ", (fx, fy, fz)) if v <= 0]
    if bad:
        raise ScaleRefused("every scale factor must be greater than zero, not %s" % ", ".join(bad))


def build(base, factors, center):
    fx, fy, fz = factors
    check(fx, fy, fz)
    if base is None or base.isNull():
        raise ScaleRefused("there is no shape to scale")
    center = App.Vector(center)
    if abs(fx - fy) < 1e-12 and abs(fy - fz) < 1e-12:
        result = base.copy()
        result.scale(fx, center)
    else:
        to_origin = App.Matrix()
        to_origin.move(center * -1)
        stretch = App.Matrix()
        stretch.scale(fx, fy, fz)
        back = App.Matrix()
        back.move(center)
        result = base.transformGeometry(back.multiply(stretch.multiply(to_origin)))
    try:
        ok = not result.isNull() and result.isValid() and (not base.Solids or bool(result.Solids))
    except Exception:
        ok = False
    if not ok:
        raise ScaleRefused("the scaled shape is not a valid solid")
    if not result.Placement.isIdentity():
        place = result.Placement.toMatrix()
        result.Placement = App.Placement()
        result.transformShape(place, True)
    return result


def _build_key(factors, center):
    return tuple(float(value) for value in factors), tuple(float(value) for value in center)


class HDScale:
    def __init__(self, obj):
        self.ensure_properties(obj)
        obj.Proxy = self

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        for name, kind, doc in (("Uniform", "App::PropertyBool", "One factor for every axis"),
                                ("Factor", "App::PropertyFloat", "Uniform scale factor"),
                                ("XFactor", "App::PropertyFloat", "Scale factor along X (non-uniform)"),
                                ("YFactor", "App::PropertyFloat", "Scale factor along Y (non-uniform)"),
                                ("ZFactor", "App::PropertyFloat", "Scale factor along Z (non-uniform)"),
                                ("Center", "App::PropertyVector", "Base point, in the body's coordinates"),
                                ("HDKind", "App::PropertyString", "Marks a HybridDesign scale")):
            if name not in have:
                obj.addProperty(kind, name, "Scale", doc)
                if name in ("Factor", "XFactor", "YFactor", "ZFactor"):
                    setattr(obj, name, 1.0)
                if name == "Uniform":
                    obj.Uniform = True
        if obj.HDKind != KIND:
            obj.HDKind = KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        prepared_result.clear(self)
        self.ensure_properties(obj)
        _attach_view(obj, later=True)

    @refusal.one_line(ScaleRefused)
    def execute(self, obj):
        base = obj.BaseFeature
        if base is None:
            raise ScaleRefused("there is no base feature to scale")
        try:
            source, factors, center = base.Shape, current_factors(obj), obj.Center
            result = prepared_result.take(self, source, _build_key(factors, center))
            if result is None:
                result = build(source, factors, center)
            if not obj.Placement.isIdentity():
                obj.Placement = App.Placement()
            element_names.give(obj, result, *NAMING)
        except ScaleRefused:
            if obj.Shape.isNull() and not base.Shape.isNull():
                obj.Shape = base.Shape.copy()
            raise

    def dumps(self):
        return None

    def loads(self, state):
        prepared_result.clear(self)
        return None


def current_factors(obj):
    if obj.Uniform:
        return (obj.Factor, obj.Factor, obj.Factor)
    return (obj.XFactor, obj.YFactor, obj.ZFactor)


def _attach_view(obj, later=False):
    if not App.GuiUp:
        return False
    try:
        import importlib
        view = importlib.import_module("hybriddesign.gui.modify_view")
        return view.attach_later(obj) if later else view.attach(obj)
    except Exception as exc:
        App.Console.PrintLog("[HD] scale view provider not attached: %s\n" % exc)
        return False


def _to_body(body, point):
    return geometry.global_placement(body).inverse().multVec(App.Vector(*point) if not isinstance(point, App.Vector)
                                                       else point)


def world_center(feature):
    from hybriddesign.ops import context
    body = context.body_of(feature)
    center = App.Vector(feature.Center)
    return geometry.global_placement(body).multVec(center) if body is not None else center


def _sentence(text):
    return text[:1].upper() + text[1:] if text else text


def create(body, factor=1.0, factors=None, center=(0.0, 0.0, 0.0), name="Scale"):
    if body is None or getattr(body, "TypeId", "") != BODY_TYPE:
        raise HDError("Scale works on a body", "Pick a body, or a face or a vertex of one")
    tip = body.Tip
    if tip is None or tip.Shape.isNull():
        raise HDError("%s has nothing to scale yet" % body.Label, "Make a solid first")
    broken.require(body, "Scale")
    local = _to_body(body, center)
    try:
        values = factors_of(factor, factors)
        source = tip.Shape
        result = build(source, values, local)
        prepared = prepared_result.PreparedResult(source, _build_key(values, local), result)
    except ScaleRefused as exc:
        raise HDError(_sentence(str(exc)), "Fusion refuses it as well: 'Some input argument is invalid'")
    feature = body.newObject(FEATURE_TYPE, name)
    HDScale(feature)
    uniform = factors is None
    feature.Uniform = uniform
    feature.Factor = values[0]
    feature.XFactor, feature.YFactor, feature.ZFactor = values
    feature.Center = local
    _attach_view(feature)
    for obj, shown in ((tip, False), (feature, True)):
        try:
            obj.Visibility = shown
        except Exception:
            pass
    with prepared_result.during_recompute(feature.Proxy, prepared):
        body.Document.recompute()
    return feature


def update(feature, factor=None, factors=None, center=None):
    if not is_hd_scale(feature):
        raise HDError("%s is not a HybridDesign scale" % getattr(feature, "Label", feature))
    from hybriddesign.ops import context
    body = context.body_of(feature)
    base = feature.BaseFeature
    if factors is not None:
        uniform, values = False, factors_of(factors=factors)
    elif factor is not None:
        uniform, values = True, factors_of(factor)
    else:
        uniform, values = feature.Uniform, current_factors(feature)
    local = App.Vector(feature.Center) if center is None else _to_body(body, center)
    try:
        source = base.Shape if base is not None else None
        result = build(source, values, local)
        prepared = prepared_result.PreparedResult(source, _build_key(values, local), result)
    except ScaleRefused as exc:
        raise HDError(_sentence(str(exc)), "Fusion refuses it as well: 'Some input argument is invalid'")
    feature.Uniform = uniform
    if uniform:
        feature.Factor = values[0]
    feature.XFactor, feature.YFactor, feature.ZFactor = values
    feature.Center = local
    with prepared_result.during_recompute(feature.Proxy, prepared):
        feature.Document.recompute()
    return feature
