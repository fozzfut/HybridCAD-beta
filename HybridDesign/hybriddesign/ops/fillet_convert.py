# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A stock PartDesign::Fillet becomes an HD fillet in place, so its edges can each have a radius."""
import re

import FreeCAD as App

from hybriddesign import HDError
from hybriddesign.ops import fillet_feature

FILLET_TYPE = "PartDesign::Fillet"
VOLUME_REL = 1e-6
GEOMETRY_TOL = 1e-6
NOTICE = "Fillet was converted so each edge can have its own radius"


KEPT_PROPERTIES = ("Radius", "Shape", "Label", "Label2", "Placement", "Visibility", "BaseFeature",
                   "Suppressed", "ShapeMaterial", "PreviewShape", "SuppressedShape")


VIEW_PROPERTIES = ("ShapeAppearance", "LineColor", "LineColorArray", "PointColor", "PointColorArray",
                   "Transparency", "LineWidth", "PointSize", "DrawStyle", "Lighting", "Deviation",
                   "AngularDeflection", "BoundingBox", "Selectable")

_ELEMENT = re.compile(r"^(Face|Edge|Vertex)(\d+)$")


class NotConvertible(HDError):
    pass


def is_stock_fillet(obj):
    try:
        return obj is not None and obj.TypeId == FILLET_TYPE
    except Exception:
        return False


def _same(a, b):
    try:
        return a is b or (a is not None and b is not None and a.Name == b.Name
                          and a.Document.Name == b.Document.Name)
    except Exception:
        return False


def _is_object(value):
    return isinstance(value, App.DocumentObject)


def _edges(feature, support):
    from hybriddesign.ops import fillet
    if getattr(feature, "UseAllEdges", False):
        return ["Edge%d" % index for index in range(1, len(support.Shape.Edges) + 1)]
    names = fillet.edge_names(feature)
    for name in names:
        try:
            fillet_feature.edge_index(name)
        except ValueError:
            raise NotConvertible("%s stores %s, which is not an edge or a face" % (feature.Label, name))
    if not names:
        raise NotConvertible("%s names no edge" % feature.Label)
    return names


def _compare(feature, built):
    reference = feature.Shape
    if reference.isNull() or not reference.Solids:
        return "%s has no solid to compare with" % feature.Label
    if not built.isValid():
        return "the per-edge fillet is not a valid solid"
    if len(built.Solids) != len(reference.Solids):
        return "the per-edge fillet has %d solids, %s %d" % (len(built.Solids), feature.Label,
                                                           len(reference.Solids))
    if len(built.Faces) != len(reference.Faces):
        return "the per-edge fillet has %d faces, %s %d" % (len(built.Faces), feature.Label,
                                                          len(reference.Faces))
    volume = reference.Volume
    if abs(built.Volume - volume) > VOLUME_REL * max(abs(volume), 1e-12):
        return "the per-edge fillet has %.6f mm3, %s %.6f mm3" % (built.Volume, feature.Label, volume)
    return ""


def _items(shape, kind):
    return {"Face": shape.Faces, "Edge": shape.Edges, "Vertex": shape.Vertexes}[kind]


def _type(item, kind):
    try:
        if kind == "Face":
            return item.Surface.TypeId
        if kind == "Edge":
            return item.Curve.TypeId
    except Exception:
        return None
    return "Vertex"


def _alike(a, b, kind):
    if kind == "Vertex":
        return (a.Point - b.Point).Length <= GEOMETRY_TOL
    if _type(a, kind) != _type(b, kind):
        return False
    size = (lambda s: s.Area) if kind == "Face" else (lambda s: s.Length)
    return (abs(size(a) - size(b)) <= GEOMETRY_TOL * max(1.0, abs(size(a)))
            and (a.CenterOfMass - b.CenterOfMass).Length <= GEOMETRY_TOL)


class _Elements(object):
    def __init__(self, old_shape, new_shape):
        self.old, self.new = old_shape, new_shape
        self.cache = {}

    def twin(self, name):
        if name in self.cache:
            return self.cache[name]
        found = None
        match = _ELEMENT.match(name)
        if match:
            kind, index = match.group(1), int(match.group(2))
            olds, news = _items(self.old, kind), _items(self.new, kind)
            if 1 <= index <= len(olds):
                item = olds[index - 1]
                if index <= len(news) and _alike(item, news[index - 1], kind):
                    found = name
                else:
                    hits = [i for i, other in enumerate(news, 1) if _alike(item, other, kind)]
                    if len(hits) == 1:
                        found = "%s%d" % (kind, hits[0])
        self.cache[name] = found
        return found


def _split(sub):
    text = str(sub)
    parts = text.split(".")
    element = parts[-1] if _ELEMENT.match(parts[-1]) else ""
    path = parts[:-1] if element or text.endswith(".") else parts
    if element and path and path[-1].startswith(";"):
        path = path[:-1]
    return [p for p in path if p != ""], element


class _Rename(object):
    def __init__(self, stock, elements):
        self.stock = stock
        self.elements = elements
        self.problems = []
        self.hd = None

    def _sub(self, sub, direct, where):
        path, element = _split(sub)
        through = self.stock.Name in path
        if not direct and not through:
            return sub
        if element and (direct and not path or through and path[-1] == self.stock.Name):
            twin = self.elements.twin(element)
            if twin is None:
                self.problems.append("%s uses %s of %s, which the per-edge fillet does not have"
                                     % (where, element, self.stock.Label))
                twin = element
        else:
            twin = element
        if direct and not path:
            return twin
        name = self.hd.Name if self.hd is not None else self.stock.Name
        path = [name if p == self.stock.Name else p for p in path]
        return ".".join(path) + "." + twin if twin else ".".join(path) + "."

    def value(self, value, where, depth=0):
        if _is_object(value):
            if _same(value, self.stock):
                return (self.hd if self.hd is not None else value), True
            return value, False
        if isinstance(value, (list, tuple)) and depth < 3:
            if (len(value) == 2 and _is_object(value[0])
                    and (isinstance(value[1], str) or (isinstance(value[1], (list, tuple))
                                                       and all(isinstance(s, str) for s in value[1])))):
                direct = _same(value[0], self.stock)
                obj = (self.hd if self.hd is not None else value[0]) if direct else value[0]
                if isinstance(value[1], str):
                    subs = self._sub(value[1], direct, where)
                    changed = direct or subs != value[1]
                else:
                    subs = [self._sub(s, direct, where) for s in value[1]]
                    changed = direct or list(subs) != list(value[1])
                    subs = type(value[1])(subs)
                return type(value)((obj, subs)), changed
            out, changed = [], False
            for item in value:
                new, moved = self.value(item, where, depth + 1)
                out.append(new)
                changed = changed or moved
            return type(value)(out), changed
        return value, False


def _expression_pattern(stock):
    return re.compile(r"(?<![\w.$<])((?:\w+#)?)(%s|<<%s>>)(\s*\.\s*)(\w+)"
                      % (re.escape(stock.Name), re.escape(stock.Label)))


def _link_properties(obj):
    for prop in obj.PropertiesList:
        try:
            kind = obj.getTypeIdOfProperty(prop)
        except Exception:
            continue
        if "Link" in kind and prop not in ("_Body",):
            yield prop


def _dependents(stock, body, rename):
    doc = stock.Document
    links, expressions, cells = [], [], []
    pattern = _expression_pattern(stock)
    for obj in doc.Objects:
        if _same(obj, stock):
            continue
        for prop in _link_properties(obj):
            if _same(obj, body) and prop in ("Group", "Tip"):
                continue
            try:
                value = getattr(obj, prop)
            except Exception:
                continue
            _new, changed = rename.value(value, "%s.%s" % (obj.Label, prop))
            if changed:
                links.append((obj, prop, value))
        try:
            engine = list(obj.ExpressionEngine)
        except Exception:
            engine = []
        for path, text in engine:
            if pattern.search(text or ""):
                expressions.append((obj, path, text))
        if obj.TypeId == "Spreadsheet::Sheet":
            try:
                used = obj.getUsedCells()
            except Exception:
                used = []
            for cell in used:
                try:
                    content = obj.getContents(cell)
                except Exception:
                    continue
                if content and pattern.search(content):
                    cells.append((obj, cell, content))
    return links, expressions, cells


def check(body, feature, extra=None, radius=None):
    if not is_stock_fillet(feature):
        raise NotConvertible("%s is not a PartDesign fillet" % getattr(feature, "Label", feature))
    label = feature.Label
    if getattr(feature, "Suppressed", False):
        raise NotConvertible("%s is suppressed" % label)
    state = list(feature.State)
    if "Invalid" in state or "Error" in state:
        raise NotConvertible("%s is in error" % label)
    support = feature.BaseFeature
    if support is None or support.Shape.isNull():
        raise NotConvertible("%s has no base feature to sit on" % label)
    base = feature.Base
    if base and not _same(base[0], support):
        raise NotConvertible("%s rounds %s, not the feature it sits on" % (label, base[0].Label))
    if body is None or not body.hasObject(feature):
        raise NotConvertible("%s is not in a Body" % label)
    common = float(feature.Radius.Value)
    if common <= 0:
        raise NotConvertible("%s has no radius" % label)
    names = _edges(feature, support)
    for path, _text in feature.ExpressionEngine:
        root = str(path).lstrip(".").split(".")[0]
        if root != "Radius":
            raise NotConvertible("an expression drives %s.%s, which the per-edge fillet does not have"
                                 % (label, root))
    shape = support.Shape
    work = [(fillet_feature.edge_index(name), common) for name in names]
    if any(index > len(shape.Edges) for index, _r in work):
        raise NotConvertible("%s names an edge %s does not have" % (label, support.Label))
    built, why = fillet_feature.try_build(shape, work)
    if built is None:
        raise NotConvertible("the per-edge fillet does not build %s's edges: %s"
                             % (label, fillet_feature.refusal_text(shape, work, why)))
    differs = _compare(feature, built)
    if differs:
        raise NotConvertible(differs)
    extra = [name for name in (extra or []) if name not in names]
    if extra:
        value = common if radius is None else float(radius)
        together = [(fillet_feature.edge_index(name), value) for name in names + extra]
        grown, _why = fillet_feature.try_build(shape, together)
        if grown is None:
            raise NotConvertible("the added edges do not build together with %s's" % label)
    rename = _Rename(feature, _Elements(feature.Shape, built))
    links, expressions, cells = _dependents(feature, body, rename)
    pattern = _expression_pattern(feature)
    for obj, path, text in expressions:
        for match in pattern.finditer(text):
            if match.group(4) not in KEPT_PROPERTIES:
                rename.problems.append("%s reads %s.%s, which the per-edge fillet does not have"
                                       % (obj.Label, label, match.group(4)))
    for obj, cell, content in cells:
        for match in pattern.finditer(content):
            if match.group(4) not in KEPT_PROPERTIES:
                rename.problems.append("%s.%s reads %s.%s, which the per-edge fillet does not have"
                                       % (obj.Label, cell, label, match.group(4)))
    moved = set(o.Name for o, _p, _v in links) | set(o.Name for o, _p, _t in expressions) \
        | set(o.Name for o, _c, _t in cells)
    for obj in feature.InList:
        if _same(obj, body) or obj.Name in moved:
            continue
        rename.problems.append("%s depends on %s in a way that cannot be moved" % (obj.Label, label))
    if rename.problems:
        raise NotConvertible(rename.problems[0])
    return {"feature": feature, "body": body, "support": support, "edges": names, "radius": common,
            "shape": built, "rename": rename, "links": links, "expressions": expressions,
            "cells": cells, "volume": feature.Shape.Volume, "faces": len(feature.Shape.Faces)}


def _view_state(feature):
    vobj = getattr(feature, "ViewObject", None)
    out = []
    if vobj is None:
        return out
    for prop in VIEW_PROPERTIES:
        try:
            if prop in vobj.PropertiesList:
                out.append((prop, getattr(vobj, prop)))
        except Exception:
            continue
    return out


def _apply_view(feature, state):
    vobj = getattr(feature, "ViewObject", None)
    if vobj is None:
        return
    for prop, value in state:
        try:
            if prop in vobj.PropertiesList:
                setattr(vobj, prop, value)
        except Exception as exc:
            App.Console.PrintLog("[HD] converted fillet: view property %s not kept: %s\n" % (prop, exc))


def _broken(doc):
    return set(o.Name for o in doc.Objects if "Invalid" in o.State or "Error" in o.State)


def convert(body, feature, transaction=True, plan=None):
    plan = plan or check(body, feature)
    doc = feature.Document
    before = _broken(doc)
    if transaction:
        doc.openTransaction("HD Fillet: per-edge radii")
    try:
        hd = _swap(plan)
        doc.recompute()
        state = list(hd.State)
        if "Invalid" in state or "Error" in state:
            raise HDError("the converted fillet did not build: %s" % fillet_feature.error(hd))
        differs = _compare_after(plan, hd)
        if differs:
            raise HDError("the converted fillet differs from the stock one: %s" % differs)
        broken = sorted(_broken(doc) - before)
        if broken:
            raise HDError("converting %s broke %s" % (plan["label"], ", ".join(broken)))
        if transaction:
            doc.commitTransaction()
        return hd
    except Exception:
        if transaction:
            doc.abortTransaction()
            doc.recompute()
        raise


def _compare_after(plan, hd):
    shape = hd.Shape
    if len(shape.Faces) != plan["faces"]:
        return "%d faces instead of %d" % (len(shape.Faces), plan["faces"])
    if abs(shape.Volume - plan["volume"]) > VOLUME_REL * max(abs(plan["volume"]), 1e-12):
        return "%.6f mm3 instead of %.6f mm3" % (shape.Volume, plan["volume"])
    return ""


def _swap(plan):
    stock, body, rename = plan["feature"], plan["body"], plan["rename"]
    doc = stock.Document
    label, visible, was_tip = stock.Label, stock.Visibility, _same(body.Tip, stock)
    plan["label"] = label
    view = _view_state(stock)
    radius_expressions = [(path, text) for path, text in stock.ExpressionEngine]
    hd = doc.addObject(fillet_feature.FEATURE_TYPE, "Fillet")
    fillet_feature.HDFillet(hd, plan["radius"])
    hd.EdgeNames = list(plan["edges"])
    hd.EdgeRadii = [0.0] * len(plan["edges"])
    body.insertObject(hd, stock, True)
    hd.Shape = plan["shape"].copy()
    rename.hd = hd
    for obj, prop, original in plan["links"]:
        new, _changed = rename.value(original, "%s.%s" % (obj.Label, prop))
        setattr(obj, prop, new)
    pattern = _expression_pattern(stock)
    swap_text = lambda text: pattern.sub(lambda m: m.group(1) + hd.Name + m.group(3) + m.group(4), text)
    for obj, path, text in plan["expressions"]:
        obj.setExpression(path, swap_text(text))
    for sheet, cell, content in plan["cells"]:
        sheet.set(cell, swap_text(content))
    body.removeObject(stock)
    if not _same(hd.BaseFeature, plan["support"]):
        hd.BaseFeature = plan["support"]
    name = stock.Name
    doc.removeObject(name)
    if was_tip:
        body.Tip = hd
    hd.Label = label
    for path, text in radius_expressions:
        hd.setExpression(path, text)
    hd.Visibility = visible
    _apply_view(hd, view)
    return hd
