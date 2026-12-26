# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What is joined stays where it was when a part is changed: the places a joint takes from its faces."""
import contextlib

import FreeCAD as App
import Part

from hybriddesign import log
from hybriddesign.ops import context

CENTRES = ("HD_Centre1", "HD_Centre2")
ANCHORS = ("HD_Anchor1", "HD_Anchor2")
AXES = ("HD_Axes1", "HD_Axes2")
UNSUPPORTED = "HD_Unsupported"
BUILT, BUILT_ON = "HD_AsBuilt", "HD_AsBuiltOn"


MEET = ("Fixed", "Revolute", "Cylindrical", "Slider", "Ball")

AXIAL = ("Part::GeomCylinder", "Part::GeomCone", "Part::GeomTorus", "Part::GeomCircle", "Part::GeomLine")
CENTRED = ("Part::GeomSphere", "Part::GeomTorus", "Part::GeomCircle")

SAME_MM, SAME_TURN, SAME_WAY = 1e-7, 1e-10, 1e-7
Z = App.Vector(0, 0, 1)

_state = {"held": 0, "writing": 0}


def prepare(joint):
    for name in CENTRES:
        _add(joint, "App::PropertyMatrix", name, "The way from FreeCAD's point on the face to its middle")
    for name in ANCHORS:
        _add(joint, "App::PropertyString", name, "The operation whose face the joint is measured on, and where on it")
    for name in AXES:
        _add(joint, "App::PropertyString", name, "The axes of the plane of the face the joint is on, and which way it looks")


def _add(joint, kind, name, why):
    if not hasattr(joint, name):
        joint.addProperty(kind, name, "HybridDesign", why)
        joint.setPropertyStatus(name, ["Hidden", "Output"])


def anchored(joint):
    return getattr(joint, "JointType", "") in MEET and hasattr(joint, ANCHORS[0]) and not hasattr(joint, BUILT)


def writing():
    return _state["writing"] > 0


def _write(joint, values):
    _state["writing"] += 1
    try:
        for prop, value in values.items():
            setattr(joint, prop, value)
    finally:
        _state["writing"] -= 1


@contextlib.contextmanager
def exchanged(joint):
    before = _reference(joint, 0)
    _state["held"] += 1
    try:
        yield
    finally:
        _state["held"] -= 1
    if hasattr(joint, CENTRES[0]) and _path(_reference(joint, 0)) != _path(before):
        _write(joint, dict((pair[i], getattr(joint, pair[1 - i])) for pair in (CENTRES, ANCHORS, AXES) for i in (0, 1)
                           if hasattr(joint, pair[0])))


def settle(joint):
    values = settled(joint)
    if any(name in values and not hasattr(joint, name) for name in CENTRES + ANCHORS + AXES):
        prepare(joint)
    _write(joint, values)


def settled(joint):
    if _state["held"] or joint.Document.Transacting:
        return {}
    out, offsets = {}, [App.Placement(joint.Offset1), App.Placement(joint.Offset2)]
    picked = _picked_side(joint)
    for index, name in enumerate(CENTRES):
        if index == picked or picked is None and hasattr(joint, BUILT):
            continue
        was, (now, anchor) = App.Placement(getattr(joint, name, App.Matrix())), _to_the_middle(joint, index)
        if now is not None:
            turn, axes = _kept_axes(joint, index)
            now = now * turn
            if axes and axes != getattr(joint, AXES[index], None):
                out[AXES[index]] = axes
        if now is not None and not _same(was, now):
            offsets[index] = now * was.inverse() * offsets[index]
            out[name], out["Offset%d" % (index + 1)] = now.toMatrix(), offsets[index]
        if anchor is not None and anchor != getattr(joint, ANCHORS[index], None):
            out[ANCHORS[index]] = anchor
    if picked is not None:
        out.update(_as_it_was_built(joint, picked, offsets))
    return out


def offset(joint, index):
    name = "Offset%d" % (index + 1)
    return App.Placement(settled(joint).get(name, getattr(joint, name)))


def with_centre(joint, slot, placement):
    centre = getattr(joint, CENTRES[slot - 1], None)
    return placement if centre is None else App.Placement(centre) * placement


def typed(joint, index):
    if hasattr(joint, BUILT) and index != _picked_side(joint):
        return None
    centre = getattr(joint, CENTRES[index], None)
    own = App.Placement(getattr(joint, "Offset%d" % (index + 1)))
    return own if centre is None else App.Placement(centre).inverse() * own


def _kept_axes(joint, index):
    none = App.Placement(), ""
    try:
        import UtilsAssembly
        ref, name = _reference(joint, index), "Offset%d" % (index + 1)
        if not ref or ref[0] is None or joint.JointType not in MEET or _lost(ref) or getattr(joint, "Detach%d" % (index + 1), False):
            return none
        if any(str(path).lstrip(".").startswith(name) for path, _text in joint.ExpressionEngine or []):
            return none
        element = UtilsAssembly.getElementName(ref[1][0])
        if not element.startswith("Face"):
            return none
        face = UtilsAssembly.get_element(UtilsAssembly.getObject(ref).Shape, element)
        if face.Surface.TypeId != "Part::GeomPlane":
            return none
        now, looks = App.Rotation(face.Surface.Rotation), face.normalAt(0, 0)
        kept = [float(v) for v in getattr(joint, AXES[index], "").split()]
        z = App.Vector(0, 0, 1)
        if len(kept) == 7:
            was, same = App.Rotation(*kept[:4]), (looks - App.Vector(*kept[4:])).Length < SAME_WAY
        else:
            last = App.Placement(getattr(joint, "Placement%d" % (index + 1))) * App.Placement(getattr(joint, name)).inverse()
            was, same = last.Rotation, abs((last.Base - face.Surface.Position).dot(looks)) < 1e-6
        if same and (now.multVec(z) + was.multVec(z)).Length < SAME_WAY:
            return App.Placement(App.Vector(), now.inverted() * was), " ".join(
                "%.12g" % (round(v, 12) + 0.0) for v in list(was.Q) + list(looks))
        return App.Placement(), " ".join("%.12g" % (round(v, 12) + 0.0) for v in list(now.Q) + list(looks))
    except Exception as exc:
        log("which way %s stands on its face was not read (%s)" % (joint.Label, exc))
        return none


def _same(a, b):
    if (a.Base - b.Base).Length > SAME_MM:
        return False
    qa, qb = a.Rotation.Q, b.Rotation.Q
    return min(max(abs(x - y) for x, y in zip(qa, qb)), max(abs(x + y) for x, y in zip(qa, qb))) <= SAME_TURN


def _reference(joint, index):
    return getattr(joint, "Reference%d" % (index + 1), None)


def _path(ref):
    return (ref[0].Name, list(ref[1])) if ref and ref[0] is not None else None


def _lost(ref):
    import UtilsAssembly
    return any("?" in str(sub) for sub in ref[1]) or UtilsAssembly.getObject(ref) is None


def component_path(ref):
    top, sub, path = ref[0], str(ref[1][0]), ""
    for at in [0] + [i + 1 for i, letter in enumerate(sub) if letter == "."]:
        obj = top.getSubObject(sub[:at], retType=1) if at else top
        if obj is None:
            break
        if obj.TypeId in context.LINK_TYPES:
            return sub[:at]
        if context.is_container(obj):
            path = sub[:at]
    return path


def whole(ref):
    sub = str(ref[1][0])
    if not sub:
        return True
    obj = ref[0].getSubObject(sub, retType=1) if sub.endswith(".") else None
    return obj is not None and (obj.TypeId in context.LINK_TYPES or context.is_container(obj) or context.is_body(obj))


def whole_frame(ref):
    if not ref or ref[0] is None or not whole(ref):
        return None
    import UtilsAssembly
    return UtilsAssembly.getGlobalPlacement(ref)


def _picked_side(joint):
    if not hasattr(joint, BUILT):
        return None
    refs = [_reference(joint, index) for index in (0, 1)]
    if not all(ref and ref[0] is not None and len(ref) == 2 and ref[1] for ref in refs):
        return None
    sides = [index for index, ref in enumerate(refs) if not whole(ref)]
    return sides[0] if len(sides) == 1 else None


def point_again(joint, prop, ref):
    _write(joint, {prop: [ref[0], ["", ""]]})
    _write(joint, {prop: ref})


def _to_the_middle(joint, index):
    ref = _reference(joint, index)
    if not ref or ref[0] is None or joint.JointType not in MEET:
        return App.Placement(), None
    if _lost(ref) or getattr(joint, "Detach%d" % (index + 1), False):
        return None, None
    middle, anchor = _anchored(joint, index, ref)
    if middle is None:
        return None, None

    name, paths = "Offset%d" % (index + 1), [str(path).lstrip(".") for path, _text in joint.ExpressionEngine or []]
    if any(path in (name, name + ".Base", name + ".Base.x", name + ".Base.y") for path in paths):
        return App.Placement(), None
    return App.Placement(App.Vector(middle.x, middle.y, 0 if name + ".Base.z" in paths else middle.z), App.Rotation()), anchor


class _Face(object):
    def __init__(self, face):
        self.face, surface = face, face.Surface
        self.flat, self.axes = surface.TypeId == "Part::GeomPlane", App.Rotation(surface.Rotation)
        self.point, self.middle = App.Vector(face.CenterOfGravity), self._middle(face)
        self.by, self.made, self.made_middle = "", face, self.middle

    def _middle(self, face):
        outline = Part.Shape(face.OuterWire)
        outline.Placement = App.Placement(App.Vector(), self.axes.inverted()) * outline.Placement

        return self.axes.multVec(outline.optimalBoundingBox(False, False).Center)

    def way(self, to):
        way = self.axes.inverted().multVec(to - self.point)
        way = App.Vector(way.x, way.y, 0) if self.flat else App.Vector(0, 0, way.z)
        return way if way.Length > SAME_MM else App.Vector()

    def look_back(self, step, name, prefer):
        from hybriddesign.ops import edge_id, face_follow, geometry, offset_face
        spots = offset_face.samples(self.face, 6)
        for obj, called, _before in edge_id.traced(step, name, "Face", pieces=True):
            made = geometry.unnamed(obj.Shape).getElement(called)
            if made.Surface.TypeId != self.face.Surface.TypeId or not any(face_follow.on_face(made, p, n) for p, n in spots):
                continue
            self.by, self.made = obj.Name, made
            if obj.Name == prefer or face_follow._moves(obj):
                break
        if self.by:
            self.made_middle = self._middle(self.made)


_FACES = []
FACES_KEEP = 128


def _face_of(ref, prefer=""):
    import UtilsAssembly
    from hybriddesign.ops import face_follow
    names = [UtilsAssembly.getElementName(sub) for sub in ref[1]]
    if len(names) < 2 or not names[0].startswith("Face") or names[0] != names[1]:
        return None
    owner = UtilsAssembly.getObject(ref)
    step = face_follow._step(owner) if hasattr(owner, "TypeId") else None
    if step is not None and step.Shape.countElement("Face") != owner.Shape.countElement("Face"):
        step = None
    shape = owner.Shape if step is None else step.Shape
    for known in _FACES:
        if known[0].isSame(shape) and known[1:3] == (names[0], prefer):
            return known[3]
    face = UtilsAssembly.get_element(shape, names[0])
    found = None
    if face.Surface.TypeId in ("Part::GeomPlane", "Part::GeomCylinder"):
        found = _Face(face)
        if step is not None:
            try:
                found.look_back(step, names[0], prefer)
            except Exception as exc:
                log("where %s of %s was made was not read (%s)" % (names[0], step.Label, exc))
    _FACES.append((shape, names[0], prefer, found))
    del _FACES[:-FACES_KEEP]
    return found


def _say(by, off, at):
    return " ".join([by or "-"] + ["%.9g" % (round(v, 9) + 0.0) for v in list(off) + list(at)])


def _said(text):
    parts = (text or "").split(" ")
    if len(parts) != 7:
        return None
    numbers = [float(p) for p in parts[1:]]
    return "" if parts[0] == "-" else parts[0], App.Vector(*numbers[:3]), App.Vector(*numbers[3:])


def _anchored(joint, index, ref):
    text = getattr(joint, ANCHORS[index], None)
    try:
        was = _said(text)
        found = _face_of(ref, was[0] if was else "")
        if found is None:
            return App.Vector(), ""
        if was:
            to = found.made_middle + was[1] if was[0] == found.by else was[2]
        else:
            ours = hasattr(joint, CENTRES[index])
            to, whole_ = (found.middle, found.made_middle) if ours else (found.point, App.Vector(found.made.CenterOfGravity))
            if text is None:
                last = App.Placement(getattr(joint, "Placement%d" % (index + 1))) * typed(joint, index).inverse()
                if found.way(last.Base).sub(found.way(whole_)).Length <= 1e-6:
                    to = whole_
        return found.way(to), _say(found.by, to - found.made_middle, to)
    except Exception as exc:
        log("where %s stands on %s was not read (%s)" % (joint.Label, ref[0].Label, exc))
        return None, None


def _middle(ref):
    try:
        found = _face_of(ref)
        return App.Vector() if found is None else found.way(found.middle)
    except Exception as exc:
        log("the middle of a face of %s was not read (%s)" % (ref[0].Label, exc))
        return None


def look_under(joint):
    try:
        if not anchored(joint) or joint.Document.Transacting:
            return ""
        bare = next((side for side in (_bare_side(joint, index) for index in (0, 1)) if side is not None), None)
        text = "" if bare is None else ("Nothing of the face of %s is left under %s: it was cut away. %s stays where it was; "
                                        "edit %s and pick another face if it is to stand elsewhere" % (*bare, bare[1], joint.Label))
        text = text.replace('"', "'").replace("\\", "/")
        if text == getattr(joint, UNSUPPORTED, ""):
            return ""
        _add(joint, "App::PropertyString", UNSUPPORTED, "The part stands over nothing: the face under it was cut away")
        _write(joint, {UNSUPPORTED: text})
        return text
    except Exception as exc:
        log("what is under %s was not looked at (%s)" % (joint.Label, exc))
        return ""


def _bare_side(joint, index):
    refs = [_reference(joint, index), _reference(joint, 1 - index)]
    if any(not ref or ref[0] is None or len(ref) != 2 or not ref[1] or _lost(ref) for ref in refs):
        return None
    anchor = _said(getattr(joint, ANCHORS[index], ""))
    found = _face_of(refs[0], anchor[0] if anchor else "")
    other = _face_of(refs[1])
    if found is None or other is None or not found.flat or not other.flat or found.made.isSame(found.face):
        return None
    here, there = (_in_the_assembly(ref[0], str(ref[1][0])) for ref in refs)
    to_world = here.Placement * found.face.Placement.inverse()
    whole_face = found.made.copy()
    whole_face.Placement = to_world * whole_face.Placement
    level = here.Surface.Axis
    if abs((there.CenterOfGravity - here.CenterOfGravity).dot(level)) > 1e-4 or abs(level.dot(there.Surface.Axis)) < 1 - 1e-9:
        return None
    if not _overlap(whole_face, there):
        return None
    path = str(refs[0][1][0]).rpartition(".")[0]
    shape = _in_the_assembly(refs[0][0], path + "." if path else "")
    left = [f for f in shape.Faces if f.Surface.TypeId == "Part::GeomPlane" and abs(f.Surface.Axis.dot(level)) > 1 - 1e-9
            and abs((f.CenterOfGravity - here.CenterOfGravity).dot(level)) < 1e-4]
    return None if any(_overlap(f, there) for f in left) else (refs[0][0].Label, refs[1][0].Label)


def _in_the_assembly(top, path):
    return Part.getShape(top, path, needSubElement=bool(path) and not path.endswith("."), transform=True, noElementMap=True)


def _overlap(a, b):
    from hybriddesign.ops import offset_face
    if any(two.isInside(point, 1e-5, True) for one, two in ((a, b), (b, a)) for point, _n in offset_face.samples(one, 12)):
        return True
    return a.BoundBox.intersect(b.BoundBox) and a.common(b).Area > 1e-6


def _on_component(ref):
    import UtilsAssembly
    top, path = ref[0], component_path(ref)
    there = top.getPlacementOf(path).inverse() * top.getPlacementOf(str(ref[1][0]))
    return top.getSubObject(path, retType=1) if path else top, there * UtilsAssembly.findPlacement(ref)


def _as_it_was_built(joint, picked, offsets):
    ref, held = _reference(joint, picked), "Offset%d" % (2 - picked)
    middle = None if _lost(ref) else _middle(ref)
    if middle is None or any(str(path).lstrip(".").startswith(held) for path, _text in joint.ExpressionEngine or []):
        return {}
    centre, was = App.Placement(getattr(joint, CENTRES[picked])), App.Placement(getattr(joint, BUILT))
    own = centre.inverse() * offsets[picked]
    component, base = _on_component(ref)
    if component.Name != getattr(joint, BUILT_ON):
        seen = _seen_from(joint, component, was)
        was = base * centre if seen is None else seen
    now = base * App.Placement(middle, App.Rotation())
    along = was.Rotation.multVec(Z).dot(now.Rotation.multVec(Z))
    if abs(along) > 1 - 1e-12:
        now = App.Placement(now.Base, was.Rotation)
    elif along < 0:
        now = now * App.Placement(App.Vector(), App.Rotation(App.Vector(1, 0, 0), 180))
    out, centre_now = {}, base.inverse() * now
    if not _same(centre, centre_now):
        out[CENTRES[picked]], out["Offset%d" % (picked + 1)] = centre_now.toMatrix(), centre_now * own
    if not _same(was, now):
        out[held] = offsets[1 - picked] * (was * own).inverse() * now * own
    if not _same(App.Placement(getattr(joint, BUILT)), now) or component.Name != getattr(joint, BUILT_ON):
        out[BUILT], out[BUILT_ON] = now.toMatrix(), component.Name
    return out


def _seen_from(joint, component, place):
    from hybriddesign.ops import move
    before = joint.Document.getObject(getattr(joint, BUILT_ON))
    if before is None:
        return None
    return move.global_placement(component).inverse() * move.global_placement(before) * place


def hold_as_built(joint, second=1):
    import UtilsAssembly
    refs = [_reference(joint, index) for index in (0, 1)]
    picked = _which_side(joint.JointType, refs, second)
    prepare(joint)
    _add(joint, "App::PropertyMatrix", BUILT, "Where the picked element was, seen from its component")
    _add(joint, "App::PropertyString", BUILT_ON, "The component it was on")
    out = dict((name, App.Matrix()) for name in CENTRES)
    for index in (0, 1):
        if index != picked and not whole(refs[index]):
            path = component_path(refs[index])
            refs[index] = out["Reference%d" % (index + 1)] = [refs[index][0], [path, path]]
    world = [UtilsAssembly.getGlobalPlacement(ref) for ref in refs]
    if picked is None:
        out["Offset1"], out["Offset2"] = world[0].inverse() * world[1], App.Placement()
    else:
        centre = App.Placement(_middle(refs[picked]) or App.Vector(), App.Rotation())
        component, base = _on_component(refs[picked])
        out[BUILT], out[BUILT_ON], out[CENTRES[picked]] = (base * centre).toMatrix(), component.Name, centre.toMatrix()
        out["Offset%d" % (picked + 1)] = centre
        out["Offset%d" % (2 - picked)] = (world[1 - picked].inverse() * world[picked]
                                          * UtilsAssembly.findPlacement(refs[picked]) * centre)
    _write(joint, out)


def _which_side(kind, refs, second):
    sides = [index for index, ref in enumerate(refs) if not whole(ref)]
    if len(sides) < 2:
        return sides[0] if sides else None
    if kind == "Fixed":
        return 1
    first = 1 - second
    return first if _has_axis(refs[first], kind) and not _has_axis(refs[second], kind) else second


def typed_side(joint):
    return 0 if _picked_side(joint) == 0 else 1


def _has_axis(ref, kind):
    import UtilsAssembly
    name, obj = UtilsAssembly.getElementName(ref[1][0]), UtilsAssembly.getObject(ref)
    if obj is None:
        return False
    if not name:
        return any(word in obj.TypeId for word in (("Point",) if kind == "Ball" else ("Line", "CoordinateSystem")))
    element = UtilsAssembly.get_element(obj.Shape, name)
    if name.startswith("Vertex"):
        return kind == "Ball"
    geometry = getattr(element, "Curve" if name.startswith("Edge") else "Surface", None)
    kinds = CENTRED if kind == "Ball" else AXIAL + ("Part::GeomPlane",) if kind == "Slider" else AXIAL
    return getattr(geometry, "TypeId", "") in kinds


def let_go(joint):
    if not hasattr(joint, BUILT):
        return False
    refs = [_reference(joint, index) for index in (0, 1)]
    if not all(ref and ref[0] is not None and ref[1] for ref in refs):
        return False
    index = 0 if whole(refs[1]) else 1
    path, name = component_path(refs[index]), "Offset%d" % (index + 1)
    component = refs[index][0].getSubObject(path, retType=1) if path else refs[index][0]

    gone = any("?" in str(sub) for sub in refs[index][1]) if component.TypeId in context.LINK_TYPES else _lost(refs[index])
    if not gone or not whole(refs[1 - index]) or component.Name != getattr(joint, BUILT_ON):
        return False
    own = App.Placement(getattr(joint, CENTRES[index])).inverse() * App.Placement(getattr(joint, name))
    _write(joint, {"Reference%d" % (index + 1): [refs[index][0], [path, path]], CENTRES[index]: App.Matrix(),
                   name: App.Placement(getattr(joint, BUILT)) * own})
    log("%s: what it was made on is gone from %s; it holds the two parts on as they stand"
        % (joint.Label, component.Label))
    return True
