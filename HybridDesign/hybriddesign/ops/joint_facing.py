# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Which way the two sides of a joint face each other is kept with the joint."""
import contextlib
import ctypes
import sys

import FreeCAD as App

from hybriddesign import log, main_thread

NAME = "HD_Facing"
X, Y, Z = App.Vector(1, 0, 0), App.Vector(0, 1, 0), App.Vector(0, 0, 1)
WAYS = {"same": App.Rotation(), "x": App.Rotation(X, 180), "y": App.Rotation(Y, 180), "z": App.Rotation(Z, 180)}
NEAR = 0.1

_saved = {}
_asked = {}
_state = {"inside": 0, "observer": None}


def _asks(joint):
    from hybriddesign.ops import joint_chains
    return joint_chains.ASKS.get(getattr(joint, "JointType", ""), ("", None))[1]


def _off(joint, between, way):
    if _asks(joint) == "z":
        return App.Units.Quantity(between.multVec(Z).getAngle(WAYS[way].multVec(Z)), "rad").getValueAs("deg").Value
    return App.Units.Quantity((WAYS[way].inverted() * between).Angle, "rad").getValueAs("deg").Value


def frames(joint):
    import UtilsAssembly
    return [UtilsAssembly.getJcsGlobalPlc(place, ref) for place, ref in
            ((joint.Placement1, joint.Reference1), (joint.Placement2, joint.Reference2))]


def _between(joint):
    one, two = frames(joint)
    return one.Rotation.inverted() * two.Rotation


def _way(joint, between):
    ways = ("same", "x") if _asks(joint) == "z" else tuple(WAYS)
    off, way = min((_off(joint, between, w), w) for w in ways)
    return way if off < NEAR else ""


def known(joint):
    return getattr(joint, NAME, "") or _saved.get((joint.Document.Name, joint.Name), "")


def remember(joint):
    if not _asks(joint) or joint.Document.Transacting:
        return
    _wrap_of(joint)
    try:
        way = _way(joint, _between(joint))
    except Exception:
        return
    if way and way != getattr(joint, NAME, ""):
        if not hasattr(joint, NAME):
            joint.addProperty("App::PropertyString", NAME, "HybridDesign", "Which way the two sides face each other")
            joint.setPropertyStatus(NAME, ["Hidden", "Output"])
        setattr(joint, NAME, way)


def as_saved(joint):
    _wrap_of(joint)
    if hasattr(joint, NAME) or not _asks(joint) or not joint.Reference1 or not joint.Reference2:
        return
    try:
        way = _way(joint, _between(joint))
    except Exception:
        return
    if way:
        _saved[joint.Document.Name, joint.Name] = way


def forget_document(name):
    for kept in (_saved, _asked):
        for key in [k for k in kept if k[0] == name]:
            del kept[key]


def _held(assembly):
    from hybriddesign.ops import joints
    return [j for j in joints.real_joints(assembly) if _asks(j) and not getattr(j, "Suppressed", False)
            and not joints.lost_reference(j) and "Invalid" not in j.State
            and all(ref and ref[0] is not None for ref in (j.Reference1, j.Reference2))]


def note(assembly):
    unknown = []
    for joint in _held(assembly):
        if not getattr(joint, NAME, "") and not (known(joint) and wrong(joint)):
            remember(joint)
            if not known(joint):
                unknown.append(joint)
    return unknown


def wrong(joint):
    way = known(joint)
    if not way or not _asks(joint):
        return False
    try:
        return _off(joint, _between(joint), way) > NEAR
    except Exception:
        return False


def turned_over(assembly):
    return [j for j in _held(assembly) if wrong(j) and all(assembly.isPartConnected(r[0]) for r in (j.Reference1, j.Reference2))]


@contextlib.contextmanager
def plain():
    _state["inside"] += 1
    try:
        yield
    finally:
        _state["inside"] -= 1


def solved(assembly, run):
    from hybriddesign import warn
    from hybriddesign.ops import joint_chains, joints, rack_line
    if _state["inside"] or assembly.Document.Transacting or App.isRestoring():
        return run()
    with plain():
        rack_line.settle(assembly)
        before = dict((o.Name, App.Placement(o.Placement)) for o in joints.components(assembly))
        unknown = note(assembly)
        code = run()
        if code in joint_chains.SOLVED:
            if turned_over(assembly):
                code = joint_chains.right_way_round(assembly, before)
            if code in joint_chains.SOLVED:
                note(assembly)
                told = [j.Label for j in unknown if known(j) and all(assembly.isPartConnected(r[0])
                                                                     for r in (j.Reference1, j.Reference2))]
                if told:
                    warn("%s: which way the parts face in %s was not known - taken as the solver left them; if one stands on "
                         "its head, reverse that joint" % (assembly.Label, ", ".join(told)))
        return code


def _wrap_of(joint):
    from hybriddesign.ops import joints
    assembly = joints.assembly_of(joint)
    if assembly is not None and assembly.isDerivedFrom("Assembly::AssemblyObject"):
        _wrap(type(assembly))


def install():
    if _state["observer"] is None:
        _state["observer"] = _Recomputes()
        main_thread.add_app_observer(_state["observer"])
    import AssemblyApp
    kind = getattr(AssemblyApp, "AssemblyObject", None)
    if kind is not None:
        _wrap(kind)


def uninstall():
    if _state["observer"] is not None:
        main_thread.remove_app_observer(_state["observer"])
        _state["observer"] = None


class _Method(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("call", ctypes.c_void_p), ("flags", ctypes.c_int), ("doc", ctypes.c_char_p)]


_CALL = ctypes.PYFUNCTYPE(ctypes.py_object, ctypes.py_object, ctypes.py_object)
METH_VARARGS = 1


def _wrap(kind):
    if _state.get("solve") is not None:
        return
    stock = kind.__dict__.get("solve")
    if type(stock).__name__ != "method_descriptor" or sys.implementation.name != "cpython" or ctypes.sizeof(ctypes.c_void_p) != 8 \
            or not hasattr(sys, "getrefcount") or stock.__name__ != "solve":
        log("assembly.solve() is FreeCAD's own here: what it answers is looked at only in HybridDesign's commands")
        _state["solve"] = ()
        return

    line = ctypes.POINTER(_Method).from_address(id(stock) + 5 * 8).contents
    if line.name != b"solve" or line.flags != METH_VARARGS or not line.call:
        log("assembly.solve() has another shape than expected: left as it is")
        _state["solve"] = ()
        return
    own = _CALL(line.call)

    def solve(assembly, args):
        try:
            return solved(assembly, lambda: own(assembly, args))
        except Exception as exc:
            log("the answer of %s.solve() was not looked at (%s: %s)" % (assembly.Name, type(exc).__name__, exc))
            return -1
    ours = _CALL(solve)
    line.call = ctypes.cast(ours, ctypes.c_void_p).value
    _state["solve"] = (line, own, ours, solve)


class _Recomputes(object):
    HD_COPY_SLOTS = {"slotRecomputedDocument": main_thread.COPY_SKIP}

    def slotRecomputedDocument(self, doc):
        watch = sys.modules.get("hybriddesign.gui.face_watch")
        if watch is None or watch._hook is None:
            recomputed(doc)


def about_to_solve(joint):
    from hybriddesign.ops import joints
    assembly = joints.assembly_of(joint)
    if assembly is None or getattr(assembly, "Type", "") != "Assembly":
        return
    _wrap(type(assembly))
    key = (assembly.Document.Name, assembly.Name)
    if key not in _asked:
        _asked[key] = dict((o.Name, App.Placement(o.Placement)) for o in joints.components(assembly))


def recomputed(doc):
    from hybriddesign.ops import joint_chains, joints
    left = []
    for key in [k for k in _asked if k[0] == doc.Name]:
        places, assembly = _asked.pop(key), doc.getObject(key[1])
        if assembly is None or doc.Transacting:
            continue
        over = turned_over(assembly)
        if not over:
            note(assembly)
            continue
        stand = dict((o.Name, App.Placement(o.Placement)) for o in joints.components(assembly))
        with plain():
            code = joint_chains.right_way_round(assembly, places)
        if code not in joint_chains.SOLVED:
            joints._restore_placements(joints.components(assembly), stand)
            left.append(assembly)
            log("%s: %s left turned over: %s" % (assembly.Label, code, ", ".join(j.Label for j in over)))
    return left
