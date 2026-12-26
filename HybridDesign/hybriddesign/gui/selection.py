# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Selection helpers: turn FreeCAD's selection into tuples."""
import FreeCAD as App
import FreeCADGui as Gui

ELEMENT_PREFIXES = ("Face", "Edge", "Vertex", "Wire")


class Pick:
    __slots__ = ("root", "owner", "element", "path", "point")

    def __init__(self, root, owner, element, path, point=None):
        self.root = root
        self.owner = owner
        self.element = element
        self.path = path
        self.point = point

    @property
    def ref(self):
        return (self.owner, self.element)

    def __repr__(self):
        return "Pick(%s, %s)" % (getattr(self.owner, "Label", None), self.element)


_EXPORT_ELEMENTS = (("edge", "Edge"), ("vertex", "Vertex"))


def element_name(last):
    if last.startswith(ELEMENT_PREFIXES):
        return last
    for low, name in _EXPORT_ELEMENTS:
        if last.startswith(low) and last[len(low):].isdigit():
            return name + last[len(low):]
    return None


_SKETCH_NAMES = ("H_Axis", "V_Axis", "RootPoint")


def sketch_element(path):
    last = (path or "").split(".")[-1]
    if last in _SKETCH_NAMES or (last.startswith("ExternalEdge") and last[len("ExternalEdge"):].isdigit()):
        return last
    return ""


def _split(path):
    if not path:
        return "", ""
    parts = path.split(".")
    last = element_name(parts[-1])
    if last is not None:
        return ".".join(parts[:-1]) + ("." if len(parts) > 1 else ""), last
    return path if path.endswith(".") else path + ".", ""


def pick_of(root, sub, point=None):
    prefix, element = _split(sub or "")
    owner = root
    if prefix:
        try:
            owner = root.getSubObject(prefix, retType=1) or root
        except Exception:
            owner = root
    return Pick(root, owner, element, sub or "", point)


def through_body_links(picks):
    from hybriddesign.ops import context
    out = []
    for pick in picks or []:
        body = context.linked_body(pick.owner)
        if body is None:
            out.append(pick)
            continue
        tip = getattr(body, "Tip", None)
        if pick.element and tip is not None:
            prefix, _element = _split(pick.path or "")
            prefix = "".join(part + "." for part in prefix.split(".") if part and not part.startswith(";"))
            out.append(Pick(pick.root, tip, pick.element, prefix + tip.Name + "." + pick.element, pick.point))
        else:
            out.append(Pick(pick.root, body, pick.element, pick.path, pick.point))
    return out


def picks(doc=None, body_links=False):
    out = []
    for sel in Gui.Selection.getSelectionEx("", 0):
        root = sel.Object
        rooted_here = doc is None or root.Document is doc
        subs = list(sel.SubElementNames) or [""]
        points = list(sel.PickedPoints) if sel.PickedPoints else []
        for i, sub in enumerate(subs):
            point = points[i] if i < len(points) else (points[0] if points else None)
            pick = pick_of(root, sub, point)
            if body_links:
                pick = through_body_links([pick])[0]
            if not rooted_here and pick.owner.Document is not doc:
                continue
            out.append(pick)
    return out


def objects(doc=None):
    seen, out = set(), []
    for p in picks(doc):
        if p.owner.Name not in seen:
            seen.add(p.owner.Name)
            out.append(p.owner)
    return out


def _alive_and_gone():
    alive, gone = [], []
    for row in Gui.Selection.getSelectionEx("*", 0):
        root, points = row.Object, row.PickedPoints
        for k, sub in enumerate(row.SubElementNames or ("",)):
            try:
                there = root is not None and (not sub or root.getSubObject(sub, retType=1) is not None)
            except Exception:
                there = False
            point = points[k] if len(points) == len(row.SubElementNames) > 0 else App.Vector()
            (alive if there else gone).append((row.DocumentName, row.ObjectName, sub, point))
    return alive, gone


def forget_what_is_gone():
    alive, gone = _alive_and_gone()
    if gone:
        Gui.Selection.clearSelection()
        for doc, obj, sub, point in alive:
            Gui.Selection.addSelection(doc, obj, sub, point.x, point.y, point.z)


def replace(doc, obj, sub=""):
    from hybriddesign.gui import linked
    with linked.quiet():
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, obj.Name, sub)


def faces(doc=None):
    return [p for p in picks(doc) if p.element.startswith("Face")]


def edges(doc=None):
    return [p for p in picks(doc) if p.element.startswith("Edge")]


def sketches(doc=None):
    return [p.owner for p in picks(doc) if p.owner.TypeId == "Sketcher::SketchObject"]


def signatures(picks):
    from hybriddesign.ops import edge_id
    out = []
    for pick in picks or []:
        sig = None
        try:
            shape = pick.owner.Shape
            if pick.element.startswith("Face"):
                sig = edge_id.of_face_name(shape, pick.element)
            elif pick.element.startswith("Edge"):
                sig = edge_id.of_name(shape, pick.element)
        except Exception:
            sig = None
        out.append((pick, sig))
    return out


def refreshed(frozen):
    from hybriddesign.ops import edge_id
    out, lost = [], 0
    for pick, sig in frozen or []:
        if sig is None:
            out.append(pick)
            continue
        try:
            shape = pick.owner.Shape
            if pick.element.startswith("Face"):
                index = edge_id.resolve_face(shape, sig)
                name = None if index is None else "Face%d" % index
            else:
                index = edge_id.resolve(shape, sig)
                name = None if index is None else "Edge%d" % index
        except Exception:
            name = None
        if name is None:
            lost += 1
            App.Console.PrintLog("[HD] the pick %s of %s did not survive the recompute\n"
                                 % (pick.element, getattr(pick.owner, "Label", "?")))
            continue
        if name != pick.element:
            path = pick.path
            if path and path.endswith(pick.element):
                path = path[:-len(pick.element)] + name
            pick = Pick(pick.root, pick.owner, name, path, pick.point)
        out.append(pick)
    return out, lost
