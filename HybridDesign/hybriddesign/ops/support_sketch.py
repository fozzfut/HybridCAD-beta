# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a SUPPORT PROJECT tool builds: a donation QR code and its caption as closed sketch geometry (create), and from it a tile that scans off the screen - a light plate with the code padded dark on it (create_tile)."""
import os

import FreeCAD as App
import Part

from hybriddesign import HDError, support_decal, support_methods

HD_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FONT = os.path.join(HD_DIR, "Resources", "fonts", "DejaVuSans-Bold.ttf")

QR_WIDTH = 40.0
CAPTION_GAP = 4.0
LINE_GAP = 2.0
LINE_HEIGHTS = (5.0, 3.5)
SKETCH_PREFIX = "Support_"
PLATE_THICKNESS = 1.0
CODE_HEIGHT = 0.6
QUIET_MODULES = 4
PLATE_COLOUR = (0.96, 0.96, 0.96)
CODE_COLOUR = (0.08, 0.08, 0.08)


def _font():
    if os.path.isfile(FONT):
        return FONT
    raise HDError("The caption font is missing", "Reinstall HybridDesign: %s is not there" % FONT)


def qr_geometry(matrix, width=QR_WIDTH):
    n = len(matrix)
    module = width / float(n)
    left = -width / 2.0
    bottom = -width
    out = []
    for loop in support_decal.outline_loops(matrix):
        pts = [App.Vector(left + x * module, bottom + y * module, 0) for x, y in loop]
        for i, p in enumerate(pts):
            out.append(Part.LineSegment(p, pts[(i + 1) % len(pts)]))
    return out


def _edge_geometry(edge):
    curve = edge.Curve
    if isinstance(curve, (Part.Line, Part.LineSegment)):
        return Part.LineSegment(edge.Vertexes[0].Point, edge.Vertexes[-1].Point)
    if isinstance(curve, Part.BSplineCurve):
        geo = curve.copy()
        first, last = edge.FirstParameter, edge.LastParameter
        if abs(first - geo.FirstParameter) > 1e-12 or abs(last - geo.LastParameter) > 1e-12:
            geo.segment(first, last)
        return geo
    return edge.toNurbs().Edges[0].Curve


def _joined(edges):
    curves = []
    for edge in edges:
        geo = _edge_geometry(edge)
        if not isinstance(geo, Part.BSplineCurve):
            geo = geo.toBSpline()
        if edge.Orientation == "Reversed":
            geo.reverse()
        curves.append(geo)
    degree = max(c.Degree for c in curves)
    poles, knots, mults = [], [], []
    for curve in curves:
        if curve.Degree < degree:
            curve.increaseDegree(degree)
        p, k, m = curve.getPoles(), curve.getKnots(), curve.getMultiplicities()
        if not poles:
            poles, knots, mults = list(p), list(k), list(m)
            continue
        offset = knots[-1] - k[0]
        mults[-1] = degree
        poles += p[1:]
        knots += [x + offset for x in k[1:]]
        mults += m[1:]
    poles[-1] = poles[0]
    out = Part.BSplineCurve()
    out.buildFromPolesMultsKnots(poles, mults, knots, False, degree)
    return out


def text_geometry(text, cap_height, max_width):
    size = 10.0
    wires = [w for glyph in Part.makeWireString(text, _font(), size, 0) for w in glyph]
    if not wires:
        raise HDError("The caption %r made no outline" % text, "Check the font at %s" % FONT)
    box = Part.makeCompound(wires).BoundBox

    cap = Part.makeCompound([w for g in Part.makeWireString("H", _font(), size, 0) for w in g]).BoundBox.YLength
    scale = cap_height / cap
    if box.XLength * scale > max_width:
        scale = max_width / box.XLength
    out = []
    shift = App.Vector(-box.XMin, -box.YMax, 0)
    origin = App.Vector(0, 0, 0)
    for wire in wires:
        geo = _joined(wire.OrderedEdges)
        geo.translate(shift)
        geo.scale(origin, scale)
        out.append(geo)
    return out, box.XLength * scale, box.YLength * scale


def decal_geometry(method):
    geos = qr_geometry(method["qr"])
    top = -QR_WIDTH - CAPTION_GAP
    for index, line in enumerate(method["caption"]):
        height = LINE_HEIGHTS[min(index, len(LINE_HEIGHTS) - 1)]
        line_geos, width, tall = text_geometry(line, height, QR_WIDTH)
        shift = App.Vector(-width / 2.0, top, 0)
        for geo in line_geos:
            geo.translate(shift)
        geos.extend(line_geos)
        top -= tall + LINE_GAP
    bottom = top + LINE_GAP
    centre = App.Vector(0, -(0.0 + bottom) / 2.0, 0)
    for geo in geos:
        geo.translate(centre)
    return geos


def _fill(sketch, geos):
    import Sketcher
    if hasattr(sketch, "MakeInternals"):
        sketch.MakeInternals = False
    first = sketch.addGeometry(geos, False)
    first = first[0] if isinstance(first, (list, tuple)) else first
    sketch.addConstraint([Sketcher.Constraint("Block", first + i) for i in range(len(geos))])


def _method(method_id):
    method = support_methods.by_id(method_id)
    if method is None:
        raise HDError("No donation method %r" % method_id)
    return method


def create(doc, method_id):
    method = _method(method_id)
    geos = decal_geometry(method)
    sketch = doc.addObject("Sketcher::SketchObject", SKETCH_PREFIX + method["id"])
    sketch.Placement = App.Placement()
    _fill(sketch, geos)
    doc.recompute([sketch])
    return sketch


def _body(doc, name):
    body = doc.addObject("PartDesign::Body", name)
    body.Label = name
    return body


def regions_of(wires):
    items = []
    for wire in wires:
        pts = [(v.x, v.y) for v in wire.discretize(Deflection=0.01)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        items.append({"wire": wire, "pts": pts, "area": abs(support_decal.loop_area(pts)),
                      "box": (min(xs), min(ys), max(xs), max(ys)), "parent": None, "depth": 0})
    items.sort(key=lambda it: -it["area"])
    for i, item in enumerate(items):
        x, y = item["pts"][0]
        for j in range(i - 1, -1, -1):
            outer = items[j]
            x0, y0, x1, y1 = outer["box"]
            if x0 <= x <= x1 and y0 <= y <= y1 and _inside(outer["pts"], x, y):
                item["parent"], item["depth"] = j, outer["depth"] + 1
                break
    faces = []
    for i, item in enumerate(items):
        if item["depth"] % 2:
            continue
        holes = [it["wire"] for it in items if it["parent"] == i]
        if not holes:
            faces.append(Part.Face(item["wire"]))
            continue
        face = Part.Face([item["wire"]] + holes)
        if not face.isValid():
            face = Part.makeFace([item["wire"]] + holes, "Part::FaceMakerBullseye")
        faces.append(face)
    return Part.Compound(faces)


def _inside(pts, x, y):
    inside = False
    for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return inside


class DecalRegions(object):
    def __init__(self, obj, sketch):
        obj.addProperty("App::PropertyLink", "Sketch", "Decal", "The decal sketch these are the regions of")
        obj.Sketch = sketch
        obj.Proxy = self

    def execute(self, obj):
        sketch = obj.Sketch
        if sketch is None or sketch.Shape.isNull():
            raise HDError("%s has no sketch to take its regions from" % obj.Label)
        local = sketch.Shape.copy()
        local.Placement = App.Placement()
        obj.Shape = regions_of(local.Wires)
        obj.Placement = sketch.Placement

    def onChanged(self, obj, prop):
        pass

    def dumps(self):
        return None

    def loads(self, state):
        return None


def create_tile(doc, method_id):
    method = _method(method_id)
    geos = decal_geometry(method)
    module = QR_WIDTH / float(len(method["qr"]))
    margin = QUIET_MODULES * module
    xs = [p for g in geos for p in (g.StartPoint.x, g.EndPoint.x)]
    ys = [p for g in geos for p in (g.StartPoint.y, g.EndPoint.y)]
    for geo in geos:
        if isinstance(geo, Part.BSplineCurve):
            ys.extend(p.y for p in geo.getPoles())
    name = SKETCH_PREFIX + method["id"]
    code = _body(doc, name + "_code")
    xy = next(f for f in code.Origin.OriginFeatures if f.Role == "XY_Plane")
    sketch = code.newObject("Sketcher::SketchObject", name)
    sketch.Label = name
    sketch.AttachmentSupport = [(xy, "")]
    sketch.MapMode = "FlatFace"
    sketch.AttachmentOffset = App.Placement(App.Vector(0, 0, PLATE_THICKNESS), App.Rotation())
    _fill(sketch, geos)
    regions = doc.addObject("Part::Part2DObjectPython", name + "_regions")
    regions.Label = name + "_regions"
    DecalRegions(regions, sketch)
    code.addObject(regions)
    pad = code.newObject("PartDesign::Pad", name + "_pad")
    pad.Label = name + "_pad"
    pad.Profile = regions
    pad.Length = CODE_HEIGHT
    pad.Refine = False
    plate = _body(doc, name + "_plate")
    box = plate.newObject("PartDesign::AdditiveBox", name + "_plate_box")
    box.Label = name + "_plate_box"
    box.Length = (max(xs) - min(xs)) + 2 * margin
    box.Width = (max(ys) - min(ys)) + 2 * margin
    box.Height = PLATE_THICKNESS
    box.Placement = App.Placement(App.Vector(min(xs) - margin, min(ys) - margin, 0), App.Rotation())
    for obj in (sketch, regions):
        obj.Visibility = False

    for objs, colour in (((plate, box), PLATE_COLOUR), ((code, pad), CODE_COLOUR)):
        for obj in objs:
            _colour(obj, colour)
    doc.recompute([code, sketch, regions, pad, plate, box])
    return sketch, plate, code


def _colour(obj, rgb):
    for view in (getattr(obj, "ViewObject", None),):
        if view is None:
            continue
        appearance = getattr(view, "ShapeAppearance", None)
        if appearance is not None:
            material = appearance[0] if appearance else App.Material()
            material.DiffuseColor = tuple(rgb) + (0.0,)

            material.SpecularColor = (0.0, 0.0, 0.0, 0.0)
            view.ShapeAppearance = (material,)
        view.ShapeColor = tuple(rgb)
