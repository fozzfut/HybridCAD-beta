# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HybridDesign's operations as a registry: a name, what it does, a JSON schema of its arguments, one call."""
import FreeCAD as App

from hybriddesign import HDError

REF = {"type": "object", "properties": {"object": {"type": "string"},
                                        "element": {"type": "string", "description": "'FaceN', 'EdgeN', 'VertexN' or ''"}},
       "required": ["object"]}
ELEMENTS = {"type": "array", "items": {"type": "string"}, "description": "element names: 'Face7', 'Edge3'"}
NUMBER = {"type": "number"}


def _obj(doc, name, what="object"):
    obj = doc.getObject(str(name))
    if obj is None:
        found = doc.getObjectsByLabel(str(name))
        obj = found[0] if len(found) == 1 else None
    if obj is None:
        raise HDError("no %s %r in %s" % (what, name, doc.Label))
    return obj


def _body(doc, name):
    obj = _obj(doc, name, "body")
    if obj.TypeId != "PartDesign::Body":
        from hybriddesign.ops import context
        body = context.body_of(obj) if hasattr(context, "body_of") else None
        if body is None:
            raise HDError("%s is not a body" % obj.Label)
        obj = body
    return obj


def _ref(doc, ref):
    return _obj(doc, ref["object"]), str(ref.get("element") or "")


def _names(objs):
    out = []
    for o in objs if isinstance(objs, (list, tuple)) else [objs]:
        if hasattr(o, "Name"):
            out.append({"name": o.Name, "label": o.Label, "type": o.TypeId})
    return out


def _extrude(doc, a):
    from hybriddesign.ops import extrude
    prof = a["profile"]
    obj = _obj(doc, prof["object"])
    elements = list(prof.get("elements") or [])
    profile = (obj, elements) if elements else obj
    kw = {"operation": a.get("operation", "join"), "direction": a.get("direction", "one"),
          "flip": bool(a.get("flip", False))}
    if "distance2" in a:
        kw["distance2"] = float(a["distance2"])
    if "taper" in a:
        kw["taper"] = float(a["taper"])
    if a.get("body"):
        kw["body"] = _body(doc, a["body"])
    return extrude.extrude(profile, float(a["distance"]), **kw)


def _fillet(doc, a, chamfer=False):
    from hybriddesign.ops import fillet
    body = _body(doc, a["body"])
    size = float(a["size"] if chamfer else a["radius"])
    if not a.get("tangent"):
        _say_what_runs_on(body, list(a["elements"]), "chamfer" if chamfer else "fillet")
    return fillet.create(body, list(a["elements"]), size, name="Chamfer" if chamfer else "Fillet", chamfer=chamfer)


def _say_what_runs_on(body, elements, word):
    from hybriddesign.ops import fillet
    named = fillet.elements_to_edges(body, elements)
    more = [name for name in fillet.tangent_chain(body.Shape, named) if name not in named]
    if more:
        shown = ", ".join(more[:8]) + (" and %d more" % (len(more) - 8) if len(more) > 8 else "")
        raise HDError("%s run%s on smoothly into %s: a %s cannot stop there, all of them would be taken"
                      % (", ".join(named[:8]), "s" if len(named) == 1 else "", shown, word),
                      "If the user means the whole contour, give tangent: true. If they marked this edge only, ask them "
                      "first - or cut just that edge another way (a sketch across it and an extruded cut along it)")


def _delete_faces(doc, a):
    from hybriddesign.ops import delete_face
    obj = _obj(doc, a["object"])
    return delete_face.delete([(obj, f) for f in a["faces"]]).features


def _press_pull(doc, a):
    from hybriddesign.ops import press_pull
    out = press_pull.press_pull(_body(doc, a["body"]), str(a["face"]), float(a["delta"]))
    return out[0] if isinstance(out, tuple) else out


def _shell(doc, a):
    from hybriddesign.ops import shell
    return shell.create(_body(doc, a["body"]), list(a.get("faces") or []), float(a.get("inside", 1.0)),
                        float(a.get("outside", 0.0)), str(a.get("corners", "Sharp")))


def _draft(doc, a):
    from hybriddesign.ops import draft
    plane = _ref(doc, a["plane"])
    return draft.create(_body(doc, a["body"]), list(a["faces"]), plane, float(a.get("angle", 1.5)),
                        bool(a.get("flip", False)))


def _hole(doc, a):
    from hybriddesign.ops import hole
    face = _ref(doc, a["face"])
    pts = [App.Vector(*p) for p in ([a["point"]] if a.get("point") else []) + list(a.get("points") or [])]
    if not pts:
        raise HDError("Hole: give `point` (one hole) or `points` (several) on the face, in the document's coordinates")
    kw = {}
    for key in ("diameter", "depth"):
        if key in a:
            kw[key] = float(a[key])
    if "thread" in a:
        kw["thread"] = hole.thread_spec(a["thread"])
        kw["tap"] = "clearance" if a.get("clearance") or "fit" in a else "tapped"
    elif a.get("clearance") or "fit" in a:
        raise HDError("Hole: a clearance hole needs the screw it is for: `thread`")
    if "fit" in a:
        kw["fit"] = str(a["fit"])
    for key in ("counterbore", "countersink"):
        if key in a:
            kw[key] = tuple(float(v) for v in a[key])
    if "through" in a:
        kw["through"] = bool(a["through"])
    if a.get("body"):
        kw["body"] = _body(doc, a["body"])
    return hole.hole(face, pts, **kw)


def _combine(doc, a):
    from hybriddesign.ops import combine
    return combine.combine(_obj(doc, a["target"]), [_obj(doc, t) for t in a["tools"]],
                           operation=a.get("operation", "join"), keep_tools=bool(a.get("keep_tools", False)))


def _offset_plane(doc, a):
    from hybriddesign.ops import construct
    return construct.offset_plane(_body(doc, a["body"]), _ref(doc, a["reference"]), float(a["distance"]))


def _create_sketch(doc, a):
    from hybriddesign.ops import sketch
    kw = {"project_edges": bool(a.get("project_edges", False))}
    if a.get("body"):
        kw["body"] = _body(doc, a["body"])
    return sketch.create_sketch(_ref(doc, a["face"]), **kw)


def _move(doc, a):
    from hybriddesign.ops import move
    obj = _obj(doc, a["object"])
    offset = a.get("offset") or [0, 0, 0]
    rot = a.get("rotation_deg")
    rotation = move.free_rotation(*rot) if rot else None
    delta = move.delta_placement(offset=tuple(float(x) for x in offset), rotation=rotation)
    obj.Placement = delta.multiply(obj.Placement)
    return obj


def _joint(doc, a):
    from hybriddesign.ops import joints
    kw = dict((k, a[k]) for k in ("offset", "angle", "distance") if k in a)
    if a.get("as_built"):
        if kw or "limits" in a or a.get("flip"):
            raise HDError("An as-built joint keeps the two as they stand: no offset, angle, distance, limits or flip")
        return joints.as_built(a["kind"], _ref(doc, a["a"]), _ref(doc, a["b"]), name=a.get("label"))
    if "limits" in a:
        kw["limits"] = tuple(a["limits"])
    return joints.joint(a["kind"], _ref(doc, a["a"]), _ref(doc, a["b"]), flip=bool(a.get("flip", False)),
                        name=a.get("label"), **kw)


def _ground(doc, a):
    from hybriddesign.ops import joints
    obj, want = _obj(doc, a["object"]), bool(a.get("grounded", True))
    if joints.is_grounded(obj) == want:
        raise HDError("%s is %s already" % (obj.Label, "grounded" if want else "free"))
    return joints.ground(obj) or []


def _delete_joint(doc, a):
    from hybriddesign.ops import joints
    j = _obj(doc, a["joint"], "joint")
    held = getattr(j, "ObjectToGround", None)
    if held is not None:
        joints.ground(held)
    elif hasattr(j, "JointType"):
        doc.removeObject(j.Name)
    else:
        raise HDError("%s is not a joint" % j.Label)
    return []


def _place(doc, a):
    from hybriddesign.ops import context, joints, move
    obj = _obj(doc, a["object"])
    if joints.is_grounded(obj):
        raise HDError("%s is grounded: release it first (ground, grounded: false)" % obj.Label)
    if not hasattr(obj, "Placement") or context.is_assembly(obj) and context.parent_container(obj) is None:
        raise HDError("%s cannot be placed" % obj.Label)
    rotation = move.free_rotation(*a["rotation_deg"]) if "rotation_deg" in a else obj.Placement.Rotation
    base = App.Vector(*a["at"]) if "at" in a else obj.Placement.Base
    obj.Placement = App.Placement(base, rotation)
    return obj


def _solve(doc, a):
    from hybriddesign.ops import assembly_report, subassembly
    subassembly.solve_all(doc)
    doc.recompute()
    said = assembly_report.describe(doc)
    return {"components": [dict((k, c[k]) for k in ("name", "label", "at_mm", "turned") if k in c)
                           for c in said["components"]], "problems": said["problems"]}


def _configuration(doc, a):
    from hybriddesign.ops import configurations
    if a.get("save"):
        configurations.capture(doc, a["name"])
        return []
    configurations.apply(doc, a["name"])
    return []


OPERATIONS = {
    "configuration": (_configuration, "Apply a configuration of the design (a named set of its parameter values: "
                      "HG15 / HG20), or save the current values as one (save: true).",
                      {"type": "object", "required": ["name"], "properties": {
                          "name": {"type": "string"}, "save": {"type": "boolean"}}}),
    "extrude": (_extrude, "Extrude a sketch (its closed regions) or a face: join / cut / new body / intersect, one side, "
                "symmetric or two sides, with taper - HD's Extrude (E).",
                {"type": "object", "required": ["profile", "distance"], "properties": {
                    "profile": {"type": "object", "required": ["object"], "properties": {
                        "object": {"type": "string"}, "elements": ELEMENTS}},
                    "distance": NUMBER, "distance2": NUMBER, "taper": NUMBER, "flip": {"type": "boolean"},
                    "operation": {"enum": ["join", "cut", "new", "intersect"]},
                    "direction": {"enum": ["one", "symmetric", "two"]}, "body": {"type": "string"}}}),
    "fillet": (lambda d, a: _fillet(d, a), "Round edges (or the sharp edges of faces) of a body's tip - HD's Fillet. "
               "Edges that run on smoothly are taken with them: refused until tangent: true says that this is meant.",
               {"type": "object", "required": ["body", "elements", "radius"], "properties": {
                   "body": {"type": "string"}, "elements": ELEMENTS, "radius": NUMBER, "tangent": {"type": "boolean"}}}),
    "chamfer": (lambda d, a: _fillet(d, a, chamfer=True), "Chamfer edges of a body's tip at an equal distance - HD's "
                "Chamfer. Edges that run on smoothly are taken with them: refused until tangent: true says so.", {"type": "object", "required": ["body", "elements", "size"], "properties": {
                    "body": {"type": "string"}, "elements": ELEMENTS, "size": NUMBER, "tangent": {"type": "boolean"}}}),
    "delete_faces": (_delete_faces, "Delete faces and heal the body (a Delete Face feature at the end of the body, the "
                     "faces around extended) - Fusion's Delete on faces.",
                     {"type": "object", "required": ["object", "faces"], "properties": {
                         "object": {"type": "string"}, "faces": ELEMENTS}}),
    "press_pull": (_press_pull, "Move a face of a body along its normal by delta mm (+ adds material); edits the "
                   "feature that made it when only that face moves, else an Offset Face - HD's Press Pull.",
                   {"type": "object", "required": ["body", "face", "delta"], "properties": {
                       "body": {"type": "string"}, "face": {"type": "string"}, "delta": NUMBER}}),
    "shell": (_shell, "Hollow a body: walls `inside` mm thick, the faces given are opened - HD's Shell.",
              {"type": "object", "required": ["body"], "properties": {
                  "body": {"type": "string"}, "faces": ELEMENTS, "inside": NUMBER, "outside": NUMBER,
                  "corners": {"enum": ["Sharp", "Rounded"]}}}),
    "draft": (_draft, "Tilt faces of a body by `angle` degrees about a neutral plane - HD's Draft.",
              {"type": "object", "required": ["body", "faces", "plane"], "properties": {
                  "body": {"type": "string"}, "faces": ELEMENTS, "plane": REF, "angle": NUMBER,
                  "flip": {"type": "boolean"}}}),
    "hole": (_hole, "A hole on a face at `point`, or one feature of several at `points` (in the document's coordinates): "
             "plain (diameter); threaded (thread: 'M6', 'M8x1', 'UNC 1/4'); for a screw to pass through (thread and "
             "clearance: true, fit normal by default); a depth or through; a counterbore [diameter, depth] or a "
             "countersink [diameter, angle in degrees] - HD's Hole.",
             {"type": "object", "required": ["face"], "properties": {
                 "face": REF, "point": {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3},
                 "points": {"type": "array", "items": {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3}},
                 "diameter": NUMBER, "thread": {"type": "string"}, "clearance": {"type": "boolean"},
                 "fit": {"enum": ["normal", "close", "loose"]}, "depth": NUMBER, "through": {"type": "boolean"},
                 "counterbore": {"type": "array", "items": NUMBER, "minItems": 2, "maxItems": 2},
                 "countersink": {"type": "array", "items": NUMBER, "minItems": 2, "maxItems": 2},
                 "body": {"type": "string"}}}),
    "combine": (_combine, "Join / cut / intersect bodies with a target body - HD's Combine.",
                {"type": "object", "required": ["target", "tools"], "properties": {
                    "target": {"type": "string"}, "tools": {"type": "array", "items": {"type": "string"}},
                    "operation": {"enum": ["join", "cut", "intersect"]}, "keep_tools": {"type": "boolean"}}}),
    "offset_plane": (_offset_plane, "A datum plane parallel to a planar face / plane at a distance - HD's Offset Plane.",
                     {"type": "object", "required": ["body", "reference", "distance"], "properties": {
                         "body": {"type": "string"}, "reference": REF, "distance": NUMBER}}),
    "create_sketch": (_create_sketch, "A sketch on a planar face (its edges projected when asked) - HD's Create Sketch.",
                      {"type": "object", "required": ["face"], "properties": {
                          "face": REF, "body": {"type": "string"}, "project_edges": {"type": "boolean"}}}),
    "joint": (_joint, "Join two components of the assembly by an element of each - HD's Joint (J). The components come "
              "together so that the connectors at the centres of the two elements meet (a face: at its centre, Z along its "
              "outward normal, the two normals opposite; a circular edge or a hole's face: its centre, Z its axis); "
              "flip turns b over. The free one of the two moves, ground one first. `offset` (mm) along the joint's Z, `angle` "
              "(degrees) about it. `limits`: [min, max] degrees (revolute, cylindrical, ball) or mm (slider); `distance`: "
              "of a distance joint. as_built: true keeps both where they stand now (no offset, angle, flip then). A joint the "
              "solver refuses is not made.",
              {"type": "object", "required": ["kind", "a", "b"], "properties": {
                  "kind": {"enum": ["rigid", "revolute", "slider", "cylindrical", "ball", "distance", "parallel",
                                    "perpendicular", "angle"]},
                  "a": REF, "b": REF, "offset": NUMBER, "angle": NUMBER, "distance": NUMBER,
                  "flip": {"type": "boolean"}, "as_built": {"type": "boolean"}, "label": {"type": "string"},
                  "limits": {"type": "array", "items": NUMBER, "minItems": 2, "maxItems": 2}}}),
    "ground": (_ground, "Ground a component (it stays where it is, the others are solved to it) or release it "
               "(grounded: false) - HD's Ground.",
               {"type": "object", "required": ["object"], "properties": {
                   "object": {"type": "string"}, "grounded": {"type": "boolean"}}}),
    "delete_joint": (_delete_joint, "Delete a joint or a ground by its name (the tool assembly lists the joints).",
                     {"type": "object", "required": ["joint"], "properties": {"joint": {"type": "string"}}}),
    "place": (_place, "Put a component at a place of the assembly: its origin `at` [x, y, z], turned by rotation_deg "
              "(about x, then y, then z of the assembly; not given: as it is turned now). For a component no joint holds.",
              {"type": "object", "required": ["object"], "properties": {
                  "object": {"type": "string"}, "at": {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3},
                  "rotation_deg": {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3}}}),
    "solve": (_solve, "Solve every assembly of the document, the inner ones first: where the components stand after it and "
              "what is not satisfied - HD's Solve.", {"type": "object", "properties": {}}),
    "move": (_move, "Move an object (body, component, link) by an offset (mm) and a rotation (degrees about x, y, z, "
             "about the origin) - its Placement; joints and expressions are the caller's to respect.",
             {"type": "object", "required": ["object"], "properties": {
                 "object": {"type": "string"}, "offset": {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3},
                 "rotation_deg": {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3}}}),
}


def catalogue():
    return [{"name": name, "summary": summary, "input_schema": schema}
            for name, (_fn, summary, schema) in sorted(OPERATIONS.items())]


def signatures():
    def named(props, keys):
        out = []
        for key in keys:
            p = props[key]
            out.append("%s={%s}" % (key, ", ".join(p["properties"])) if p.get("properties") else
                       "%s=%s" % (key, "|".join(p["enum"])) if p.get("enum") else key)
        return out
    out = []
    for name, (_fn, _summary, schema) in sorted(OPERATIONS.items()):
        props, needed = schema.get("properties", {}), schema.get("required", [])
        more = named(props, [k for k in props if k not in needed])
        out.append("%s(%s)" % (name, ", ".join(named(props, needed) + (["[%s]" % ", ".join(more)] if more else []))))
    return "; ".join(out)


def _check(schema, value, path="args"):
    errors = []
    kind = schema.get("type")
    if "enum" in schema and value not in schema["enum"]:
        errors.append("%s must be one of %s" % (path, schema["enum"]))
    if kind == "object":
        if not isinstance(value, dict):
            return ["%s must be an object" % path]
        for key in schema.get("required", []):
            if key not in value:
                errors.append("%s.%s is required" % (path, key))
        props = schema.get("properties", {})
        for key, sub in value.items():
            if key not in props:
                errors.append("%s.%s is not an argument (%s)" % (path, key, ", ".join(sorted(props))))
            else:
                errors.extend(_check(props[key], sub, "%s.%s" % (path, key)))
    elif kind == "array":
        if not isinstance(value, (list, tuple)):
            return ["%s must be a list" % path]
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append("%s needs %d items" % (path, schema["minItems"]))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append("%s takes %d items at most" % (path, schema["maxItems"]))
        for i, item in enumerate(value):
            errors.extend(_check(schema.get("items", {}), item, "%s[%d]" % (path, i)))
    elif kind == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append("%s must be a number" % path)
    elif kind == "string":
        if not isinstance(value, str):
            errors.append("%s must be a string" % path)
    elif kind == "boolean":
        if not isinstance(value, bool):
            errors.append("%s must be true or false" % path)
    return errors


def run(doc, name, args):
    if name not in OPERATIONS:
        raise HDError("no operation %r (%s)" % (name, ", ".join(sorted(OPERATIONS))))
    fn, _summary, schema = OPERATIONS[name]
    errors = _check(schema, args or {})
    if errors:
        raise HDError("%s: %s" % (name, "; ".join(errors)))
    made = fn(doc, args or {})
    try:
        doc.recompute()
    except Exception:
        pass
    if isinstance(made, dict):
        return dict(made, operation=name)
    return {"operation": name, "made": _names(made)}
