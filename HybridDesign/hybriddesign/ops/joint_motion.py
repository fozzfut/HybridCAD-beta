# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What the joints leave of a wished motion, and which parts make it: Move of a part an assembly's joints hold."""
import math

import FreeCAD as App
import numpy as np

from hybriddesign.ops import context, joint_chains, joints

GROUND = ""
SMALL = 1e-6

PASS_ON = joints.TRANSMISSION_JOINTS


def _skew(p):
    return np.array([[0.0, -p[2], p[1]], [p[2], 0.0, -p[0]], [-p[1], p[0], 0.0]])


def _array(vector):
    return np.array([vector.x, vector.y, vector.z])


def _free(rows, size, tol=SMALL):
    if not len(rows):
        return np.eye(size)
    _u, s, vt = np.linalg.svd(np.asarray(rows), full_matrices=True)
    return vt[int((s > tol).sum()):]


def _span(vectors, tol=SMALL):
    if not len(vectors):
        return np.zeros((0, vectors.shape[1]))
    _u, s, vt = np.linalg.svd(vectors, full_matrices=False)
    return vt[s > tol]


class _Joint(object):
    def __init__(self, joint, ends):
        self.joint, self.ends = joint, ends
        self.kind = joint.JointType
        self.at = [joints.jcs_global(joint, i) for i in (0, 1)]
        self.known = self.kind in joint_chains.ASKS or self.kind == "Parallel" or self.kind in PASS_ON

    def rows(self, origin, scale):
        x, y, z = (_array(self.at[0].Rotation.multVec(a)) for a in (App.Vector(1, 0, 0), App.Vector(0, 1, 0),
                                                                     App.Vector(0, 0, 1)))
        place, turn = joint_chains.ASKS.get(self.kind, (None, "z" if self.kind == "Parallel" else None))
        arm = _skew((_array(self.at[0].Base) - origin) / scale)
        held = {"point": (x, y, z), "axis": (x, y), "plane": (z,)}.get(place, ())
        level = {"all": (x, y, z), "z": (x, y)}.get(turn, ())
        return ([np.concatenate((arm.dot(a), a)) for a in held] + [np.concatenate((a, np.zeros(3))) for a in level])

    def name(self):
        return self.joint.Label


class Lead(object):
    def __init__(self, assembly, targets):
        self.assembly, self.targets = assembly, targets
        self.parts = list(targets)
        self.joints = []
        self.grounded = None
        self.fast = []
        self.exact = True
        self.origin = np.zeros(3)
        self.turns = self.shifts = np.eye(3)
        self._moment = None

    @property
    def moves(self):
        if self.grounded is not None:
            return False
        return bool(len(self.turns) or len(self.shifts)) if self._moment is None else bool(len(self._moment))

    def shifts_along(self, direction, at=None):
        return self._left(1, direction, at)

    def turns_about(self, direction):
        return self._left(0, direction, None)

    def _left(self, shift, direction, at):
        way = _array(App.Vector(direction).normalize())
        if self.grounded is not None:
            return False
        if self._moment is None:
            free = self.shifts if shift else self.turns
        else:
            free = self._moment[:, 3 * shift:3 * shift + 3]
            if shift and at is not None:
                free = free + self._moment[:, :3].dot(_skew((_array(at) - self.origin) / self._scale))
        return bool(len(free)) and float(np.abs(free.dot(way)).max()) > 1e-3

    def axis(self):
        if self._moment is None:
            return (App.Vector(*self.origin), App.Vector(*self.turns[0])) if len(self.turns) == 1 else None
        if len(self._moment) != 1:
            return None
        turn, shift = self._moment[0, :3], self._moment[0, 3:]
        size = float(turn.dot(turn))
        if size < SMALL:
            return None
        at = self.origin + np.cross(turn, shift) * (self._scale / size)
        return App.Vector(*at), App.Vector(*(turn / math.sqrt(size)))

    def way(self):
        return App.Vector(*self.shifts[0]) if self._moment is None and len(self.shifts) == 1 else None

    def project(self, delta, pivot):
        if self._moment is not None or not self.joints:
            return App.Placement(delta), None
        axis, angle = delta.Rotation.Axis, delta.Rotation.Angle
        wished = _array(axis) * (angle - 2.0 * math.pi if angle > math.pi else angle)
        turn = self.turns.T.dot(self.turns.dot(wished)) if len(self.turns) else np.zeros(3)
        origin = App.Vector(*self.origin)
        by = origin if np.abs(turn - wished).max() < 1e-9 else pivot
        shift = _array(delta.multVec(by) - by)
        shift = self.shifts.T.dot(self.shifts.dot(shift)) if len(self.shifts) else np.zeros(3)
        shift, turn, stopped = self._stopped(shift, turn)
        size = float(np.linalg.norm(turn))
        rotation = App.Rotation(App.Vector(*turn), math.degrees(size)) if size > 1e-12 else App.Rotation()
        return (App.Placement(origin + App.Vector(*shift), rotation).multiply(App.Placement(-origin, App.Rotation())),
                stopped)

    def _stopped(self, shift, turn):
        stopped = None
        mine = set(p.Name for p in self.parts)
        for link in self.joints:
            side = 1 if link.ends[1] in mine else 0
            sign = 1.0 if side else -1.0
            z = _array(link.at[0].Rotation.multVec(App.Vector(0, 0, 1)))
            between = link.at[0].inverse().multiply(link.at[1])
            if link.kind in ("Slider", "Cylindrical"):
                by = sign * float(shift.dot(z))
                got = _kept(link.joint, "Length", between.Base.z, by)
                if abs(got - by) > 1e-9:
                    shift, stopped = shift * (got / by), link.joint
            if link.kind in ("Revolute", "Cylindrical"):
                by = sign * math.degrees(float(turn.dot(z)))
                x = between.Rotation.multVec(App.Vector(1, 0, 0))
                got = _kept(link.joint, "Angle", math.degrees(math.atan2(x.y, x.x)), by, 360.0)
                if abs((got - by + 180.0) % 360.0 - 180.0) > 1e-9:
                    turn, stopped = (turn * (got / by) if abs(by) > 1e-12 else turn), link.joint
        return shift, turn, stopped


def _kept(joint, what, value, by, period=0.0):
    low = float(getattr(joint, what + "Min")) if getattr(joint, "Enable%sMin" % what, False) else -math.inf
    high = float(getattr(joint, what + "Max")) if getattr(joint, "Enable%sMax" % what, False) else math.inf
    if low == -math.inf and high == math.inf:
        return by
    if low > high:
        low, high = high, low
    if period:
        middle = 0.5 * (low + high) if math.inf not in (-low, high) else 0.0
        value += period * round((middle - value) / period)
        ways = [by + k * period for k in (0, 1, -1)]
        by = next((w for w in ways if low - 1e-9 <= value + w <= high + 1e-9), by)
    return min(max(value + by, min(low, value)), max(high, value)) - value


STEP = 0.25


def turns_passed_on(assembly, delta):
    shift, turn = delta.Base.Length, abs(math.remainder(delta.Rotation.Angle, 2.0 * math.pi)) / (2.0 * math.pi)
    most = 0.0
    for joint in joints.real_joints(assembly):
        if joint.JointType not in joints.TRANSMISSION_JOINTS or not usable(joint):
            continue
        one, two = abs(float(joint.Distance)), abs(float(getattr(joint, "Distance2", 0.0)))
        if joint.JointType == "Screw" and one:
            most = max(most, shift / one + turn)
        elif joint.JointType == "RackPinion" and one:
            most = max(most, shift / (2.0 * math.pi * one) + turn)
        elif one and two:
            most = max(most, turn * max(one / two, two / one, 1.0))
    return most


def go_by_steps(assembly, places):
    first, place = places[0]
    many = math.ceil(turns_passed_on(assembly, place.multiply(first.Placement.inverse())) / STEP)
    if many < 2:
        return True
    begin = [(part, App.Placement(part.Placement), goal) for part, goal in places]
    for i in range(1, many + 1):
        for part, start, goal in begin:
            part.Placement = start.sclerp(goal, i / float(many)) if i < many else goal
        if assembly.solve() not in joint_chains.SOLVED:
            return False
    return True


def usable(joint):
    return not (getattr(joint, "Suppressed", False) or joints.lost_reference(joint) or "Invalid" in joint.State)


def _links(assembly, places):
    out = []
    for joint in joints.real_joints(assembly):
        if not usable(joint):
            continue
        ends = [ref[0].Name if ref and ref[0] is not None else None for ref in (joint.Reference1, joint.Reference2)]
        if ends[0] in places and ends[1] in places and ends[0] != ends[1]:
            out.append((joint, ends))
    return out


def _rigid_groups(assembly):
    group = context.find_joint_group(assembly)
    for obj in getattr(group, "Group", []) or []:
        members = getattr(obj, "ObjectsToRigidGroup", None)
        if members and not getattr(obj, "Suppressed", False):
            yield [m.Name for m in members if m is not None]


def lead(targets):
    from hybriddesign.ops import move
    assembly = joints.ground_assembly(targets[0])
    if assembly is None:
        return None
    parts = dict((o.Name, o) for o in joints.components(assembly))
    if any(parts.get(t.Name) != t for t in targets):
        return None
    links = _links(assembly, parts)
    names = [j.Name for j, _ends in links]
    for joint in move.constraints_of_all(targets)["joints"]:
        if joint.Name not in names and usable(joint):
            return None
    out = Lead(assembly, list(targets))

    piece = dict((name, name) for name in parts)
    piece[GROUND] = GROUND

    def find(name):
        while piece[name] != name:
            name = piece[name]
        return name

    def unite(a, b):
        a, b = find(a), find(b)
        piece[max(a, b)] = min(a, b)

    for joint, ends in links:
        if joint.JointType == "Fixed":
            unite(*ends)
    for members in _rigid_groups(assembly):
        members = [m for m in members if m in parts]
        for other in members[1:]:
            unite(members[0], other)
    grounded = [o.Name for o in joints.grounded_parts(assembly) if o.Name in parts]
    for name in grounded:
        unite(GROUND, name)
    moving = set(find(t.Name) for t in targets)
    if GROUND in moving:
        first = next(t.Name for t in targets if find(t.Name) == GROUND)
        out.fast, out.grounded = _to_ground(first, grounded, links, assembly, parts)
        return out

    loose = [(joint, ends) for joint, ends in links if find(ends[0]) != find(ends[1])]
    standing = _reached({GROUND}, loose, find, moving)
    moving = _reached(moving, loose, find, standing)
    out.parts = list(targets) + [o for name, o in parts.items() if find(name) in moving and o not in targets]
    around = [_Joint(joint, ends) for joint, ends in loose if (find(ends[0]) in moving) != (find(ends[1]) in moving)]
    out.joints = [link for link in around if link.kind not in PASS_ON]
    if out.joints:
        _find_free(out, find, moving, [_Joint(joint, ends) for joint, ends in loose
                                       if find(ends[0]) in standing and find(ends[1]) in standing])
    return out


def _reached(start, links, find, but):
    out, last = set(start), None
    while last != len(out):
        last = len(out)
        for _joint, ends in links:
            pair = set(find(e) for e in ends)
            if pair & out and not pair & but:
                out |= pair
    return out


def _to_ground(name, grounded, links, assembly, parts):
    way = {name: []}
    todo = [name]
    fixed = [(joint, ends) for joint, ends in links if joint.JointType == "Fixed"]
    fixed += [(None, (members[0], other)) for members in _rigid_groups(assembly) for other in members[1:]]
    while todo:
        here = todo.pop(0)
        if here in grounded:
            return [j for j in way[here] if j is not None], parts.get(here)
        for joint, ends in fixed:
            if here in ends:
                there = ends[1] if ends[0] == here else ends[0]
                if there not in way:
                    way[there] = way[here] + [joint]
                    todo.append(there)
    return [], None


def _find_free(out, find, moving, others):
    direct = [link for link in out.joints if GROUND in (find(link.ends[0]), find(link.ends[1]))]
    spots = [_array(link.at[0].Base) for link in (direct or out.joints)]
    scale = max([10.0] + [float(np.linalg.norm(_array(link.at[0].Base) - spots[0])) for link in out.joints + others])
    out._scale = scale
    out.origin = spots[0]

    def left(links):
        columns = {"moving": 0}
        rows = []
        for link in links:
            row = []
            for end in link.ends:
                name = find(end)
                name = "moving" if name in moving else name
                row.append(None if name == GROUND else columns.setdefault(name, len(columns)))
            rows.append((row, link.rows(out.origin, scale)))
        matrix = []
        for (first, second), parts_of in rows:
            for part in parts_of:
                line = np.zeros(6 * len(columns))
                if second is not None:
                    line[6 * second:6 * second + 6] += part
                if first is not None:
                    line[6 * first:6 * first + 6] -= part
                matrix.append(line)
        free = _free(matrix, 6 * len(columns))
        moved = _span(free[:, :6])
        whole = np.linalg.lstsq(free[:, :6].T, moved.T, rcond=SMALL)[0].T.dot(free)
        return moved, not np.abs(whole.reshape(-1, 6)[:, :3]).max(initial=0.0) > SMALL

    whole, no_turns = left(out.joints + others)
    alone = left(direct)[0] if direct else np.eye(6)
    known = all(link.known for link in out.joints + others)
    if known and no_turns:
        out.turns, out.shifts = np.zeros((0, 3)), _span(whole[:, 3:])
        return
    if known and len(whole) == len(alone):
        for spot in spots:
            moved = whole.copy()
            moved[:, 3:] += whole[:, :3].dot(_skew((spot - out.origin) / scale))
            turns, shifts = _span(moved[:, :3]), _span(moved[:, 3:])
            if len(turns) + len(shifts) == len(whole):
                out.origin, out.turns, out.shifts = spot, turns, shifts
                return
    out.exact, out._moment = False, whole
