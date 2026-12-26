# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What a feature reads from the others stays the same when a feature under it is deleted, unless the thing itself has moved."""
import contextlib
import functools
import math
import re
import types

import FreeCAD as App
import Part

from hybriddesign import log, main_thread
from hybriddesign.ops import edge_id, face_follow, face_moves, geometry, group_hooks, joint_frames, new_base, refs

TOL = 1e-6

TURNS = {"NeutralPlane": "Reversed", "PullDirection": "Reversed", "Direction": "Reversed", "Direction2": "Reversed2",
         "Axis": "Reversed", "ReferenceAxis": "Reversed"}

BY_SHAPE = ("InertialCS", "AxisOfInertia1", "AxisOfInertia2", "AxisOfInertia3", "CenterOfMass", "ProximityLine",
            "ProximityPoint1", "ProximityPoint2")
NAME = re.compile(r"^(Face|Edge|Vertex)\d+$")


EXACT = "as it is"
LYING = "its plane or line"
PIECES = "all that is left of it"

PICKS = {"EdgeLinks": ("EdgeNames", "EdgeRadii", "EdgeSigs", "EdgeIds", "EdgeMakers"), "Faces": (),
         "FaceLinks": ("Faces", "FaceDistances", "FaceRadii", "FaceSigs", "FaceIds")}


def element(obj, sub):
    if "?" in sub:
        return None
    try:
        shape = Part.getShape(obj, sub, needSubElement=True)
    except Exception:
        return None
    if not sub:
        shape = next((few[0] for few in (shape.Faces, shape.Edges, shape.Vertexes) if few and len(few) == 1), shape)
    return None if shape.isNull() else shape


class Measured(object):
    def __init__(self, shape):
        self.shape = shape

    @functools.cached_property
    def sort(self):
        kind = self.shape.ShapeType
        try:
            return kind, "" if kind == "Vertex" else (self.shape.Curve if kind == "Edge" else self.shape.Surface).TypeId
        except Exception:
            return kind, "?"

    @functools.cached_property
    def size(self):
        if self.sort[0] == "Vertex":
            return 0.0, App.Vector(self.shape.Point)
        return self.shape.Length if self.sort[0] == "Edge" else self.shape.Area, App.Vector(self.shape.CenterOfGravity)

    @functools.cached_property
    def box(self):
        return self._box(self.shape)

    @staticmethod
    def _box(shape):
        box = shape.optimalBoundingBox(False, False)
        return box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax

    @functools.cached_property
    def outline(self):
        wire = self.shape.OuterWire
        return (wire.Length,) + self._box(wire)

    @functools.cached_property
    def line(self):
        if self.sort[0] == "Face":
            plane = self.shape.Surface
            if isinstance(plane, Part.Plane):
                return App.Vector(plane.Position), plane.normal(0, 0) * (-1 if self.shape.Orientation == "Reversed" else 1)
        elif self.sort[0] == "Edge" and isinstance(self.shape.Curve, Part.Line):
            return App.Vector(self.shape.Curve.Location), App.Vector(self.shape.Curve.Direction).normalize()
        return None

    def same(self, other):
        return self.sort == other.sort and abs(self.size[0] - other.size[0]) <= TOL and (
            self.size[1] - other.size[1]).Length <= TOL and (
            self.sort[0] == "Vertex" or all(abs(a - b) <= TOL for a, b in zip(self.box, other.box)))

    def in_line(self, other):
        if self.line is None or other.line is None or self.sort[0] != other.sort[0]:
            return False
        away, turn = other.line[0] - self.line[0], self.line[1].dot(other.line[1])
        if self.sort[0] == "Face":
            return turn > 1 - 1e-10 and abs(away.dot(self.line[1])) <= TOL
        return abs(turn) > 1 - 1e-10 and away.cross(self.line[1]).Length <= TOL

    def on_it(self, other):
        if self.sort[0] == "Face":
            return all(abs(a - b) <= TOL for a, b in zip(self.outline, other.outline))
        point, way = self.line
        one, two = ([(vertex.Point - point).dot(way) for vertex in edge.shape.Vertexes] for edge in (self, other))
        return min(max(one), max(two)) - max(min(one), min(two)) > TOL


def moves(feature):
    return feature.TypeId == "PartDesign::Draft" and not getattr(feature, "Suppressed", False) or face_moves._is_step(feature)


def _apart(a, b, tol=1e-7):
    return refs._placement_differs(a, b, tol)


class Parts(object):
    def __init__(self, feature):
        self.built = feature.Shape
        self.shape, self._all = geometry.unnamed(self.built), {}

    def all(self, kind):
        if kind not in self._all:
            shapes = {"Face": "Faces", "Edge": "Edges", "Vertex": "Vertexes"}[kind]
            self._all[kind] = [Measured(shape) for shape in getattr(self.shape, shapes)]
        return self._all[kind]


class Element(object):
    def __init__(self, owner, name, moved=False, parts=None):
        self.owner, self.name, self.whole, self.parts = owner, name, owner.Shape, {} if parts is None else parts
        self.its = Measured(self.whole.getElement(name))
        mapped = str(self.whole.getElementMappedName(name))
        self.mapped = "" if mapped == name else mapped
        self.lasting = bool(edge_id.lasting_name(self.whole, name))
        self._place = self._look(moved) if moved else None
        self._elsewhere = bool(moved and (self._place or {}).get("moves"))
        self._now = None, {}

    def _look(self, moved=False):
        there = self.owner if self.owner.Shape.isSame(self.whole) else types.SimpleNamespace(
            Shape=self.whole, Name=self.owner.Name, Document=self.owner.Document)
        row, frame = face_follow.describe(there, self.name), self.whole.Placement
        if row is None:
            return None
        row["samples"] = [[list(frame.multVec(App.Vector(*point))), list(frame.Rotation.multVec(App.Vector(*way)))]
                          for point, way in row["samples"]]
        row["local"] = False
        if there is self.owner:
            face_moves.remember(there, row)
        else:
            row["state"] = face_moves.state(self.owner)
        if moved:
            face_follow.origin_of(there, self.name, row)
        return row

    def _parts_of(self, feature):
        parts = self.parts.get(_key(feature))
        if parts is None or not parts.built.isSame(feature.Shape):
            parts = self.parts[_key(feature)] = Parts(feature)
        return parts

    def on(self, feature, count):
        kind, lying = self.its.sort[0], count == LYING and self.its.line is not None
        parts, found = self._parts_of(feature), []
        if not self._elsewhere:
            near = list(enumerate(parts.all(kind), 1))
            if self.its.line is not None:
                near = [(i, other) for i, other in near if self.its.in_line(other)]
            only = lying and len(near) == 1 and self.its.on_it(near[0][1])
            found = [i for i, other in near if only or self.its.same(other)]
            if len(found) != 1 and (count == EXACT or lying and not near):
                return []
        if len(found) != 1:
            self._place = self._place or self._look()
            names = face_follow.find(feature, self._place, pieces=True)[0] if self._place else None

            found = [int(name.strip()[len(kind):]) for name in names.split(",")] if names else \
                face_follow.lying_on(self.its.shape, parts.shape) if kind == "Face" and not self._elsewhere else []
            if count != PIECES:
                found = found[:1] if lying or len(found) == 1 else []
        return ["%s%d" % (kind, i) for i in found]

    def now(self, count):
        parts, names = self._parts_of(self.owner), self._now[1]
        if self._now[0] is not parts:
            self._now = parts, names = parts, {}
        if count not in names:
            name = str(parts.built.getElementName(self.mapped)) if self.mapped else ""
            by_name = [name] if NAME.match(name) else []
            names[count] = by_name if by_name and self.lasting else self.on(self.owner, count) or by_name
        return names[count]


def keeps_picks(user, prop):
    return prop in PICKS and prop == new_base.prop_of(user)


class Picks(object):
    def __init__(self, user, prop, base=None, found=()):
        self.user, self.prop, self.links = user, prop, face_follow.link(user, prop)[1]
        self.base, self.found = base, found
        self.kept = [(name, getattr(user, name)) for name in PICKS[prop] if name in user.PropertiesList]

    def go_ahead(self):
        if self._together():
            setattr(self.user, self.prop, link_value(self.user.getTypeIdOfProperty(self.prop), [(self.base, [])]))

    def take(self, found=None):
        from hybriddesign.ops import fillet_feature, offset_face
        if not self._together():
            return
        found = self.found if found is None else found
        for name, value in self.kept:
            setattr(self.user, name, value)
        if self.prop == "EdgeLinks":
            fillet_feature.take_names(self.user, dict(zip(self.links, found)), self.links)
        elif self.prop == "FaceLinks":
            offset_face.take_names(self.user, found, self.links)
        else:
            self.user.Faces = (self.user.BaseFeature, list(dict.fromkeys(
                to for name, names in zip(self.links, found) for to in names or ["?" + name.lstrip("?")])))

    def _together(self):
        return not self.kept or len(self.kept[0][1]) == len(self.links)


def link_value(kind, rows):
    if "SubList" in kind:
        return [(obj, tuple(subs)) for obj, subs in rows]
    if "List" in kind:
        return [obj for obj, _subs in rows]
    if not rows:
        return None
    return (rows[0][0], list(rows[0][1])) if "Sub" in kind else rows[0][0]


class _Names(object):
    def __init__(self, user, prop, element_of):
        self.user, self.prop, self.element_of = user, prop, element_of
        self.begin()

    def _link(self):
        return [(obj, str(sub)) for obj, subs in face_follow._pairs(self.user, self.prop) for sub in subs or [""]]

    def begin(self):
        self.links = [(obj, sub, self.element_of(face_follow._leaf(obj, sub), sub.rpartition(".")[2]))
                      for obj, sub in self._link()]
        self.elements = [element for _obj, _sub, element in self.links if element is not None]
        self.picks = Picks(self.user, self.prop) if keeps_picks(self.user, self.prop) else None

    def put_back(self, lose, counts):
        found = [[sub] if element is None else [sub[:len(sub) - len(element.name)] + name for name in element.now(
            counts(self.user, self.prop, element.its))] for _obj, sub, element in self.links]
        gone = [(element.owner, element.name) for (_obj, _sub, element), names in zip(self.links, found) if not names]
        rows = []
        for (obj, sub, element), names in zip(self.links, found):
            for name in names or ["%s?%s" % (sub[:len(sub) - len(element.name)], element.name)]:
                if not rows or rows[-1][0] is not obj:
                    rows.append((obj, []))
                if name not in rows[-1][1]:
                    rows[-1][1].append(name)
        if gone and lose(self, gone, [(obj, [x for x in subs if "?" not in x]) for obj, subs in rows]):
            return
        if [(obj, sub) for obj, subs in rows for sub in subs] != self._link():
            log("%s: its %s name %s now" % (self.user.Label, self.prop, ", ".join(sub for _obj, subs in rows for sub in subs)))
            if self.picks is not None:
                self.picks.take(found)
            else:
                setattr(self.user, self.prop, link_value(self.user.getTypeIdOfProperty(self.prop), rows))


class _Lines(_Names):
    kinds = None

    def _lines(self):
        import Sketcher
        return [Sketcher.ExternalGeometryFacade(line) for line in self.user.ExternalGeo]

    @staticmethod
    def _ref(obj, sub):
        mapped = str(obj.Shape.getElementMappedName(sub))
        return "%s.%s" % (obj.Name, "" if obj.isDerivedFrom("Part::Datum") else sub if mapped in ("", sub) else ";" + mapped)

    def begin(self):
        super().begin()
        refs, lines = [self._ref(obj, sub) for obj, sub, _element in self.links], self._lines()
        elements = {ref: element for ref, (_obj, _sub, element) in zip(refs, self.links) if element is not None}
        self.of = {line.Id: (line.Ref, elements[line.Ref]) for line in lines if line.Ref in elements}
        if self.kinds is None:
            kinds = dict(zip(refs, self.user.ExternalTypes))
            self.kinds = {line.Id: kinds.get(line.Ref, 0) for line in lines}
        else:
            self._keep_kinds()

    def _keep_kinds(self, anew=()):
        kinds, now = {line.Ref: self.kinds.get(line.Id, 0) for line in self._lines()}, list(self.user.ExternalTypes)
        kinds = [kinds.get(ref, 0) for ref in [self._ref(obj, sub) for obj, sub in self._link()] + list(anew)]
        if kinds != now and any(kinds + now):
            self.user.ExternalTypes = kinds

    def _worked_with(self):
        held = {-geo - 1 for c in self.user.Constraints for geo in (c.First, c.Second, c.Third) if -2000 < geo < -2}
        return {line.Id for i, line in enumerate(self._lines()) if i in held}

    def _on_face(self, element, count, lines):
        names = element.now(LYING) if count == EXACT and element.its.sort[0] == "Face" and element.its.line else []
        if len(names) == 1:
            edges = Part.Compound(element.owner.Shape.getElement(names[0]).Edges)
            place = self.user.Placement
            for line in lines:
                curve = line.Geometry
                middle = place.multVec(curve.value((curve.FirstParameter + curve.LastParameter) / 2.0))
                if edges.distToShape(Part.Vertex(middle))[0] > 1e-5:
                    return []
        return names

    def put_back(self, lose, counts):
        right, gone, held, faces = {}, [], None, {}
        for number, (_ref, element) in self.of.items():
            count = counts(self.user, self.prop, element.its)
            names = element.now(count)
            if not names and count == EXACT and element.its.sort[0] == "Face":
                if held is None:
                    held = self._worked_with()
                if element not in faces:
                    faces[element] = self._on_face(element, count, [
                        line for line in self._lines() if line.Id in held and self.of.get(line.Id, (None, None))[1] is element])
                names = faces[element]
            right[number] = self._ref(element.owner, names[0]) if names else None
            if not names:
                gone.append((element.owner, element.name))
        if gone:
            lose(self, gone)
        lines = self._lines()
        wrong = {line.Id for line in lines if line.Ref != right.get(line.Id, line.Ref)}
        if not wrong:
            return
        log("%s: %d of the lines it projects put back" % (self.user.Label, len(wrong)))
        for line in lines:
            line.setFlag("Detached", line.Id in wrong)
        self.user.ExternalGeo = [line.Geometry for line in lines]
        lines, anew = self._lines(), []
        for line in lines:
            if line.Id in wrong:
                line.Ref = right[line.Id] or self.of[line.Id][0]
                line.setFlag("Missing", line.Ref not in anew)
                anew.append(line.Ref)
        self.user.ExternalGeo = [line.Geometry for line in lines]
        self._keep_kinds([ref for ref in dict.fromkeys(anew) if ref in right.values()])


class _Under(object):
    prop = "BaseFeature"

    def __init__(self, user):
        self.user = user

    def back(self, _rows=None):
        base = self.user.BaseFeature
        return [("Placement", App.Placement(base.Placement))] if base is not None else []


def _laid_in(user):
    whole = next((o for o in user.InList if o.TypeId == "PartDesign::MultiTransform" and user in o.Transformations), user)
    return App.Placement((whole.BaseFeature or whole).Placement)


class _Way(object):
    def __init__(self, user, prop):
        self.user, self.prop, self.switch = user, prop, TURNS[prop]
        self.set = getattr(user, self.switch, None)
        self.was = self._read(face_follow._pairs(user, prop))
        self.rings = user.TypeId == "PartDesign::CircularPattern"
        self.frame = _laid_in(user) if self.rings else None

    def _read(self, rows):
        shape = element(rows[0][0], (rows[0][1] or [""])[0]) if rows else None
        of = getattr(shape, "Surface", None) or getattr(shape, "Curve", None)
        way = getattr(of, "Axis", None) or getattr(of, "Direction", None)
        return None if way is None else (App.Vector(way), getattr(of, "Location", None))

    def back(self, rows=None):
        now = self._read(rows or face_follow._pairs(self.user, self.prop))
        if self.was is None or now is None:
            return []
        if "Helix" in self.user.TypeId and (self.user.Angle.Value or self.user.Growth.Value):
            along = now[1] - self.was[1]
            if along.Length > TOL and along.cross(self.was[0]).Length <= TOL:
                return None
        turned = self.was[0].dot(now[0]) < 0
        if self.rings:
            return None if turned or not self._begin_alike(_laid_in(self.user)) else []
        if turned and any(path == self.switch for path, _expression in self.user.ExpressionEngine):
            return None
        return [(self.switch, self.set != turned)]

    def _begin_alike(self, frame):
        user, begins = self.user, []
        for laid in (self.frame, frame):
            axis = laid.Rotation.inverted().multVec(App.Vector(self.was[0]).normalize())
            lead = App.Vector(1, 0, 0) if max(abs(axis.x), abs(axis.z)) <= 1e-7 else App.Vector(0, 1, 0)
            begins.append(laid.Rotation.multVec(axis.cross(lead).normalize()))
        turn = math.atan2(begins[0].cross(begins[1]).Length, begins[0].dot(begins[1])) / (2 * math.pi)
        counts = [int(2 * math.pi * ring * user.RadialDistance.Value / user.TangentialDistance.Value) // user.Symmetry
                  * user.Symmetry for ring in range(1, user.NumberCircles)]
        return all(abs(turn * count - round(turn * count)) < 1e-6 for count in counts)


class _Walk(object):
    prop = "Path"

    def __init__(self, user):
        self.user, self.set = user, user.ReversePath
        self.was = self._go(*self._read(face_follow._pairs(user, "Path"))[1:], self.set)
        self.frame, self.copies = _laid_in(user), self._copies() if self.was else []

    @staticmethod
    def _read(rows):
        obj, names, runs = rows[0][0], [n for n in rows[0][1] if n], {}
        edges = [element(obj, n) for n in names] if names else [e for w in obj.Shape.Wires[:1] for e in w.OrderedEdges]
        if None in edges:
            edges = []
        for name, edge in zip(names or range(len(edges)), edges):
            first, last, near, far = [edge.valueAt(u) for u in (edge.FirstParameter, edge.LastParameter)] + [
                edge.valueAt(edge.getParameterByLength(edge.Length * part)) for part in (1 / 3, 2 / 3)]
            run, back = (first, near, edge, False), (last, far, edge, True)
            runs[name] = (back, run) if edge.Orientation == "Reversed" else (run, back)
        return obj, runs, list(runs)

    @staticmethod
    def _go(runs, names, backwards):
        left, walk = names[1:], [(name, 0) for name in names[:1]]
        while left:
            begin, end = runs[walk[0][0]][walk[0][1]][0], runs[walk[-1][0]][1 - walk[-1][1]][0]
            for name in left:
                first, last = (run[0] for run in runs[name])
                if end.isEqual(first, TOL) or end.isEqual(last, TOL):
                    walk.append((name, 0 if end.isEqual(first, TOL) else 1))
                elif begin.isEqual(last, TOL) or begin.isEqual(first, TOL):
                    walk.insert(0, (name, 0 if begin.isEqual(last, TOL) else 1))
                else:
                    continue
                left.remove(name)
                break
            else:
                return []
        return [runs[name][1 - side if backwards else side] for name, side in (walk[::-1] if backwards else walk)]

    @staticmethod
    def _alike(step, other):
        return all(a.isEqual(b, TOL) for a, b in zip(step[:2], other))

    def _as_before(self, steps):
        return len(steps) == len(self.was) and all(map(self._alike, steps, self.was))

    def _copies(self):
        user, last = self.user, self.was[-1]
        begin, step, number = user.StartOffset.Value, user.Spacing.Value, user.Count
        free = sum(run[2].Length for run in self.was) - begin - user.EndOffset.Value
        if user.SpacingMode == "Fixed count":
            end = last[2].valueAt(last[2].FirstParameter if last[3] else last[2].LastParameter)
            closed = end.isEqual(self.was[0][0], TOL) and not begin and not user.EndOffset.Value
            step = free / max(1, number if closed else number - 1)
        else:
            most = int((free + TOL) / step) + 1
            number = most if user.SpacingMode == "Fixed spacing" else min(most, number)
        out = []
        for i in range(number):
            at = begin + i * step
            for _begin, _third, edge, against in self.was:
                if at <= edge.Length + TOL:
                    break
                at -= edge.Length
            at = min(at, edge.Length)
            u = edge.getParameterByLength(edge.Length - at if against else at)
            out.append((edge.valueAt(u), edge.tangentAt(u) * (-1 if against else 1)))
        return out

    def _laid_alike(self, frame):
        if not _apart(self.frame, frame):
            return True
        moves, first = [], None
        for point, way in self.copies:
            turn = App.Rotation()
            if self.user.Align:
                way, up = App.Vector(way).normalize(), App.Vector(self.user.VerticalVector)
                flat = up - way * up.dot(way)
                if flat.Length <= 1e-7:
                    up = App.Vector(0, 0, 1) if abs(way.z) < 0.9 else App.Vector(0, 1, 0)
                    flat = up - way * up.dot(way)
                turn = App.Rotation(way, flat.normalize().cross(way), flat, "XZY")
            first = first or (point, turn)
            moves.append(App.Placement(point - first[0], turn.multiply(first[1].inverted())))
        return not any(_apart(*(laid.multiply(move).multiply(laid.inverse()) for laid in (self.frame, frame)), TOL)
                       for move in moves)

    def back(self, rows=None):
        if not self._laid_alike(_laid_in(self.user)):
            return None
        rows = rows or face_follow._pairs(self.user, "Path")
        obj, runs, names = self._read(rows)
        steps = self._go(runs, names, self.set)
        if not steps or not self.was:
            return []
        if self._as_before(steps):
            return [("ReversePath", self.set)]
        if self._as_before(self._go(runs, names, not self.set)):
            return [("ReversePath", not self.set)]
        order = [next((n for n in names for run in runs[n] if self._alike(run, step)), None) for step in self.was]
        if None in order:
            there, here = (run[1] - run[0] for run in (self.was[0], steps[0]))
            return [("ReversePath", self.set != (there.dot(here) < 0))]

        for line, backwards in ((order, False), (order[::-1], True)) if any(rows[0][1]) else ():
            for i in range(len(line) - 1):
                named = line[i:-1] + line[:i][::-1] + line[-1:]
                if self._as_before(self._go(runs, named, backwards)):
                    return [("Path", (obj, named)), ("ReversePath", backwards)]
        return None


class _Stand(object):
    prop = "AttachmentSupport"

    def __init__(self, user, frames):
        self.user, self.mode, self.along, self.frames = user, user.MapMode, user.MapPathParameter, frames
        self.at, self.offset = App.Placement(user.Placement), App.Placement(user.AttachmentOffset)
        self.things = self._read(face_follow._pairs(user, self.prop))
        self.frame = self._freecads(self.things, self.along)
        if _apart(self.frame.multiply(self.offset), self.at):
            raise ValueError("it does not stand where its attachment puts it")

    @staticmethod
    def _read(rows):
        return [(obj, sub, element(obj, sub), App.Placement(obj.Placement)) for obj, subs in rows for sub in subs or [""]]

    def _freecads(self, things, along):
        key = (self.user.AttacherType, self.mode, self.user.MapReversed, along, self.at.Rotation.Q) + tuple(
            (obj.Document.Name, obj.Name, sub, shape.hashCode(), shape.Orientation, tuple(at.toMatrix().A))
            for obj, sub, shape, at in things)
        if key not in self.frames:
            engine = Part.AttachEngine(self.user.AttacherType)
            engine.readParametersFromFeature(self.user)
            engine.AttachmentOffset, engine.Parameter = App.Placement(), along
            engine.References = [(obj, (sub,)) for obj, sub, _shape, _at in things]

            self.frames[key] = engine.calculateAttachedPlacement(self.at), things
        return App.Placement(self.frames[key][0])

    def _carried(self, was, now):
        return now[0] is was[0] and now[0].hasExtension("Part::AttachExtension") and _apart(was[3], now[3])

    def _still(self, was, now):
        if self._carried(was, now):
            return False
        if now[2].ShapeType not in face_follow.ELEMENTS and self.mode not in BY_SHAPE:
            return True
        return Measured(was[2]).same(Measured(now[2]))

    def _now(self, things):
        first, now = self.things[0], things[0]
        if self.mode == "TangentPlane" and first[2].ShapeType == "Vertex":
            first, now = self.things[1], things[1]
        there, here = Measured(first[2]).line, Measured(now[2]).line
        if there is None or here is None or self.mode not in ("FlatFace", "TangentPlane", "NormalToEdge") \
                or first[2].ShapeType != now[2].ShapeType or self._carried(first, now):
            still = all(self._still(*pair) for pair in zip(self.things, things))
            return self.frame if still else self._freecads(things, self.along), self.along

        along, way = self.along, here[1]
        if self.mode == "NormalToEdge":
            if there[1].dot(way) < 0:
                along, way = 1 - along, way * -1
            origin = self._freecads(things, along).Base
        elif there[1].dot(way) < 1e-6 - 1:
            return self._freecads(things, along), along
        else:
            vertex = next((x[2] for x in things if x[2].ShapeType == "Vertex"), None) if self.mode == "TangentPlane" else None
            origin = first[3].Base if vertex is None else vertex.Point
            if vertex is None or things[0][2] is not vertex:
                origin = origin + way * (here[0] - origin).dot(way)
        return App.Placement(origin, App.Rotation(there[1], way).multiply(self.frame.Rotation)), along

    def back(self, rows=None):
        things = self._read(rows or face_follow._pairs(self.user, self.prop))
        if len(things) != len(self.things) or any(thing[2] is None for thing in things):
            return []
        frame, along = self._now(things)
        offset = self._freecads(things, along).inverse().multiply(frame).multiply(self.offset)
        if not _apart(offset, self.offset, 1e-9):
            offset = self.offset
        if self._driven(offset, along):
            return None
        return [("MapPathParameter", along), ("AttachmentOffset", offset)]

    def _driven(self, offset, along):
        paths = [str(path).lstrip(".") for path, _expression in self.user.ExpressionEngine or []]
        if along != self.along and "MapPathParameter" in paths:
            return True
        paths = [path for path in paths if path.startswith("AttachmentOffset")] if offset is not self.offset else []
        return any(path != "AttachmentOffset.Base.z" for path in paths) \
            or bool(paths) and abs(offset.Base.z - self.offset.Base.z) > TOL


class _Joint(object):
    def __init__(self, user, prop):
        self.user, self.prop, self.offset = user, prop, "Offset" + prop[-1]
        self.start, self.was = App.Placement(getattr(user, self.offset)), self._turned()
        self.centre = App.Placement(getattr(user, "HD_Centre" + prop[-1], App.Matrix()))

    def _turned(self):
        from UtilsAssembly import findPlacement
        return findPlacement(getattr(self.user, self.prop), self.user.JointType == "Distance").Rotation

    def back(self, rows=None):
        from hybriddesign.ops import joints
        now, along = self._turned(), App.Vector(0, 0, 1)
        if joints.lost_reference(self.user) or abs(now.multVec(along).dot(self.was.multVec(along))) < 1 - 1e-9:
            return []
        turn = App.Placement(App.Vector(), now.inverted().multiply(self.was))
        offset, centre = turn.multiply(self.start), turn.multiply(self.centre)
        if not getattr(self.user, "HD_Axes" + self.prop[-1], ""):
            centre = centre.multiply(turn.inverse())
        if not _apart(offset, self.start, 1e-9):
            offset, centre = self.start, self.centre
        elif any(str(path).lstrip(".").startswith(self.offset) for path, _expression in self.user.ExpressionEngine or []):
            return None
        middle = [("HD_Centre" + self.prop[-1], centre.toMatrix())] if hasattr(self.user, "HD_Centre" + self.prop[-1]) else []
        return middle + [(self.offset, offset)]


def _put(user, prop, value):
    from hybriddesign.ops import joints
    assembly = joints.assembly_of(user) if hasattr(user, "JointType") else None
    stood = [(part, App.Placement(part.Placement)) for part in joints.components(assembly)]
    setattr(user, prop, value)
    for part, placement in stood:
        if _apart(part.Placement, placement, 1e-9):
            part.Placement = placement


def _copied(user, gone):
    source = getattr(user, group_hooks.GROUP_SOURCE, None)
    return source is not None and all(source is not o for o in gone)


def _of(user, gone, frames):
    makes = []
    if user.isDerivedFrom("PartDesign::Feature"):
        if user.TypeId == "PartDesign::Draft":
            makes.append((_Under, ()))
        if not _copied(user, gone):
            unread = ["NeutralPlane"] if getattr(user, "PullDirection", None) else \
                ["ReferenceAxis"] if getattr(user, "UseCustomVector", False) else []
            makes += [(_Way, (prop,)) for prop in TURNS if prop not in unread and face_follow._pairs(user, prop)]
            if user.TypeId == "PartDesign::PathPattern" and user.Path:
                makes.append((_Walk, ()))
    if getattr(user, "MapMode", "Deactivated") != "Deactivated" and user.AttachmentSupport and not refs.is_pinned(user):
        makes.append((_Stand, (frames,)))
    if hasattr(user, "JointType") and not hasattr(user, joint_frames.BUILT):
        makes += [(_Joint, ("Reference" + side,)) for side in "12" if getattr(user, "Reference" + side, None)
                  and not getattr(user, "Detach" + side, False)]
    out = []
    for make, more in makes:
        try:
            out.append(make(user, *more))
        except Exception as exc:
            log("%s: %s not read before the delete (%s: %s)" % (user.Label, getattr(make, "prop", more[0] if more else ""),
                                                                type(exc).__name__, exc))
    return out


def _key(obj):
    return obj.Document.Name, obj.Name


def _there(obj):
    try:
        return obj.isAttachedToDocument()
    except Exception:
        return False


class Readings(object):
    def __init__(self, users, gone=(), counts=None):
        frames, self.elements, self.parts, self.counts, self.lost = {}, {}, {}, counts, set()
        self.built, self.moved = {_key(user) for user in users}, any(map(moves, gone))
        self.all = {_key(user): made for user, made in ((user, _of(user, gone, frames)) for user in users) if made}
        self.said = None

        self.links = [names for user in users if not hasattr(user, "JointType") and not _copied(user, gone)
                      for names in self._links_of(user)]
        self.names = {}

    def _links_of(self, user):
        out = []
        for prop in face_follow.ref_props(user):
            if prop != "AttachmentSupport" or not refs.is_pinned(user):
                try:
                    out.append((_Lines if prop == "ExternalGeometry" else _Names)(user, prop, self.element))
                except Exception as exc:
                    log("%s: the names in its %s not read (%s: %s)" % (user.Label, prop, type(exc).__name__, exc))
        return out

    def element(self, owner, name):
        if owner is None or not NAME.match(name) or _key(owner) not in self.built:
            return None
        key = _key(owner), name
        if key not in self.elements:
            self.elements[key] = Element(owner, name, self.moved, self.parts)
        return self.elements[key]

    def of(self, user, prop):
        return next((reading for reading in self.all.get(_key(user), ()) if reading.prop == prop), None)

    def on_copy(self, copy, sub):
        alone = [(copy, [sub.rpartition(".")[2].rstrip("0123456789")])]
        return [reading for user in copy.InList for reading in self.all.get(_key(user), ()) if [
            (obj, [name.rstrip("0123456789") for name in names])
            for obj, names in face_follow._pairs(user, reading.prop)] == alone]

    def _lose(self, reading, gone=(), left=()):
        if not self.said(reading.user, reading.prop, gone, left):
            return False
        self.lost.add((_key(reading.user), reading.prop))
        return True

    def _read_by(self, reading):
        return _there(reading.user) and (_key(reading.user), reading.prop) not in self.lost

    def put_back(self, users=None):
        for key in list(self.all) if users is None else [_key(user) for user in users]:
            for reading in filter(self._read_by, self.all.get(key, ())):
                user = reading.user
                try:
                    settings = reading.back()
                except Exception as exc:
                    log("%s: its %s not compared (%s: %s)" % (user.Label, reading.prop, type(exc).__name__, exc))
                    settings = None
                if settings is None:
                    self._lose(reading)
                for prop, value in settings or ():
                    now = getattr(user, prop)
                    if _apart(now, value, 1e-9) if isinstance(value, App.Placement) else now != value:
                        _put(user, prop, value)

    def slotRecomputedObject(self, obj):
        for names in filter(self._read_by, self.names.get(_key(obj), ())):
            try:
                names.put_back(self._lose, self.counts)
            except Exception as exc:
                log("%s: the names in its %s not put back (%s: %s)" % (names.user.Label, names.prop, type(exc).__name__, exc))
        self.put_back(obj.InList)

    @contextlib.contextmanager
    def kept(self, lose):
        self.said, self.names = lose, {}
        for names in self.links:
            if _there(names.user):
                names.begin()
                for key in {_key(element.owner) for element in names.elements}:
                    self.names.setdefault(key, []).append(names)
        self.put_back()
        main_thread.add_app_observer(self)
        try:
            yield self
        finally:
            main_thread.remove_app_observer(self)
