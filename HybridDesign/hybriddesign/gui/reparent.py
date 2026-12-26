# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Moving a component or a body to another parent: Move to Component and every drop in the model tree."""
from hybriddesign.gui import qtclass
import collections
import inspect
import time

import FreeCAD as App
from hybriddesign import main_thread
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from hybriddesign import HDError, log, warn
from hybriddesign.ops import context

CANDIDATE_TYPES = (context.PART_TYPE, context.BODY_TYPE) + context.LINK_TYPES
CONTAINER_TYPES = (context.PART_TYPE, context.ASSEMBLY_TYPE)

RETARGET, RELEASE, SUBASSEMBLY, CANCEL = "retarget", "release", "subassembly", "cancel"
CHOICES = (RETARGET, RELEASE, SUBASSEMBLY, CANCEL)
CHOICE_TEXT = {
    RETARGET: "Keep the joints working",
    RELEASE: "Suppress the joints",
    SUBASSEMBLY: "Make it a sub-assembly",
    CANCEL: "Cancel",
}
CANCELLED = "Cancelled"


KEEP, PARENT = "keep", "parent"
PLACEMENT_CHOICES = (KEEP, PARENT, CANCEL)
PLACEMENT_TEXT = {
    KEEP: "Keep position in world",
    PARENT: "Move with the new parent",
    CANCEL: "Cancel",
}
ALWAYS_TEXT = "Always do this"
ALL_CHOICES = CHOICES + (KEEP, PARENT)
JOINTS, PLACEMENT = "joints", "placement"


STEP_NAME = "HD Move to Component"
DROP_TX, MOVE_TX = "Drop object", "Move object"
TREE_DROP_TRANSACTIONS = (DROP_TX, MOVE_TX)


PREF_PATH = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
PREF_KEEP_WORLD = "DropKeepsWorldPosition"


DROP_WINDOW_S = 2.0
SPY_PROPERTY = "hdDropSpy"
OFFER_WAIT_MS = 50
OFFER_WAIT_TRIES = 200

TOL = 1e-7
OFFER_TIMEOUT_MS = 120000


POLICY_KEYWORDS = ("joints", "on_joints", "joint_policy", "joint_mode", "joints_policy")


def parent_chain(obj):
    out = []
    node = context.parent_container(obj)
    while node is not None:
        out.append(node)
        node = context.parent_container(node)
    return out


def parent_global(obj):
    plc = App.Placement()
    for node in reversed(parent_chain(obj)):
        plc = plc.multiply(node.Placement)
    return plc


def global_placement(obj):
    return parent_global(obj).multiply(obj.Placement)


def set_global_placement(obj, wanted):
    from hybriddesign.ops import component as ops_component
    local = ops_component.local_keeping_world(parent_global(obj), wanted)
    current = obj.Placement
    if _same(current, local):
        return False
    obj.Placement = local
    return True


def _same(a, b, tol=TOL):
    if (a.Base - b.Base).Length > tol:
        return False
    qa, qb = a.Rotation.Q, b.Rotation.Q
    direct = max(abs(qa[i] - qb[i]) for i in range(4))
    flipped = max(abs(qa[i] + qb[i]) for i in range(4))
    return min(direct, flipped) <= tol


def assembly_of(obj):
    node = obj
    while node is not None:
        if context.is_type(node, context.ASSEMBLY_TYPE):
            return node
        node = context.parent_container(node)
    return None


def _joint_group(asm):
    for o in getattr(asm, "Group", []):
        if context.is_type(o, context.JOINT_GROUP_TYPE):
            return o
    return None


def _joint_objects(joint):
    doc = joint.Document
    out = []
    for attr in ("Reference1", "Reference2"):
        ref = getattr(joint, attr, None)
        if not ref:
            continue
        if ref[0] is not None:
            out.append(ref[0])
        for sub in (ref[1] if len(ref) > 1 else []) or []:
            for part in str(sub).split("."):
                node = doc.getObject(part)
                if node is not None:
                    out.append(node)
    return out


def _below(obj, node):
    while node is not None:
        if node is obj:
            return True
        node = context.parent_container(node)
    return False


def joints_holding(obj):
    try:
        from hybriddesign.ops import component as ops_component
        fn = getattr(ops_component, "joints_of", None)
    except ImportError:
        fn = None
    if fn is not None:
        return fn(obj)
    return _joints_holding_here(obj)


def _joints_holding_here(obj):
    asm = assembly_of(obj)
    group = _joint_group(asm) if asm is not None else None
    if group is None:
        return []
    out = []
    for j in group.Group:
        ground = getattr(j, "ObjectToGround", None)
        if ground is not None:
            if _below(obj, ground):
                out.append(j)
            continue
        if not hasattr(j, "JointType"):
            continue
        if any(_below(obj, node) for node in _joint_objects(j)):
            out.append(j)
    return out


def is_direct_child(obj, asm=None):
    asm = asm if asm is not None else assembly_of(obj)
    return asm is not None and context.parent_container(obj) is asm


def reaches_into(obj, joint):
    ground = getattr(joint, "ObjectToGround", None)
    if ground is not None:
        return False
    doc = obj.Document
    for attr in ("Reference1", "Reference2"):
        ref = getattr(joint, attr, None)
        if not ref or ref[0] is None:
            continue
        if ref[0] is obj or _below(obj, ref[0]):
            continue
        for sub in (ref[1] if len(ref) > 1 else []) or []:
            for part in str(sub).split("."):
                node = doc.getObject(part)
                if node is not None and _below(obj, node):
                    return True
    return False


def unsafe_joints(obj):
    held = [j for j in joints_holding(obj) if not is_attached(getattr(j, "ObjectToGround", None))]
    if not held:
        return []
    if not is_direct_child(obj):
        return held
    return [j for j in held if reaches_into(obj, j)]


def containers_of(doc):
    out = list(context.all_roots(doc))
    seen = {o.Name for o in out}
    for o in doc.Objects:
        if o.Name not in seen and context.is_container(o):
            out.append(o)
            seen.add(o.Name)
    return out


def _movable(obj):
    if obj is None or not hasattr(obj, "TypeId"):
        return None
    if obj.TypeId in CANDIDATE_TYPES:
        return obj
    if context.is_container(obj):
        return obj
    comp = context.component_of(obj)
    if comp is not None and comp.TypeId == context.PART_TYPE:
        return comp
    return context.body_of(obj)


def _labels(objs):
    return ", ".join(o.Label for o in objs)


def reparent_function():
    try:
        from hybriddesign.ops import component as ops_component
    except ImportError as exc:
        raise HDError("hybriddesign.ops.component could not be imported: %s" % exc,
                      "Reinstall HybridDesign")
    fn = getattr(ops_component, "reparent", None)
    if fn is None:
        raise HDError("This build of HybridDesign cannot re-parent components yet",
                      "hybriddesign.ops.component.reparent is missing; update the add-on")
    return fn


def reparent_available():
    try:
        reparent_function()
        return True
    except HDError:
        return False


def subassembly_components(obj, target, *, home=None):
    if obj is None or target is None or obj is target:
        return None
    if not context.is_container(target) or context.is_type(target, context.ASSEMBLY_TYPE):
        return None
    here = home if home is not None else context.parent_container(obj)
    if here is None or context.parent_container(target) is not here:
        return None
    return [obj, target]


def choices_for(obj, target, *, home=None):
    if subassembly_components(obj, target, home=home) is not None:
        return CHOICES
    return tuple(c for c in CHOICES if c != SUBASSEMBLY)


def subassembly_available():
    try:
        from hybriddesign.gui.panels import subassembly_dialog
    except ImportError:
        return False
    return subassembly_dialog.available()


def make_subassembly(obj, target, *, name=None, home=None, transaction=True):
    comps = subassembly_components(obj, target, home=home)
    if comps is None:
        raise HDError("%s and %s cannot become a sub-assembly"
                      % (getattr(obj, "Label", obj), getattr(target, "Label", target)),
                      "The two must sit side by side in the same component or assembly")
    return _convert(comps, name=name, joints=RETARGET, transaction=transaction)


def _convert(comps, *, name=None, joints=RETARGET, transaction=True):
    from hybriddesign.gui.panels import subassembly_dialog
    doc = comps[0].Document if comps else None
    if _takes(subassembly_dialog.convert, "transaction"):
        return subassembly_dialog.convert(comps, name=name, joints=joints, transaction=transaction)
    fn = subassembly_dialog.ops_function("convert_to_subassembly")
    kwargs = {"name": name, "joints": joints}
    if _takes(fn, "anchor"):
        kwargs["anchor"] = True
    if _takes(fn, "transaction"):
        kwargs["transaction"] = transaction
    elif not transaction:
        log("this build of ops.subassembly opens its own undo step: the conversion of %s "
            "costs a second Ctrl+Z" % ", ".join(c.Label for c in comps))
    with _suspended():
        sub = fn(comps, **kwargs)
    _resync(doc)
    return sub


def _takes(fn, keyword):
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if keyword in params:
        return True
    return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _policy_keyword(fn):
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return None
    for kw in POLICY_KEYWORDS:
        if kw in params:
            return kw
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return POLICY_KEYWORDS[0]
    return None


def reparent_component(obj, target, *, policy=None):
    fn = reparent_function()
    kwargs = {"keep_position": True}
    kw = _policy_keyword(fn) if policy is not None else None
    if policy is not None and kw is not None:
        kwargs[kw] = policy
    elif policy == RELEASE:
        for j in joints_holding(obj):
            if hasattr(j, "Suppressed") and not j.Suppressed:
                j.Suppressed = True
                warn("suppressed %s to nest %s; it stays suppressed" % (j.Label, obj.Label))
        obj.Document.recompute()
    elif policy == RETARGET:
        raise HDError("This build of hybriddesign.ops.component.reparent cannot retarget joints",
                      "Update HybridDesign, or suppress the joints instead")
    from hybriddesign.ops import subassembly
    left = context.nearest_assembly(context.parent_container(obj))
    held_it = left is not None and obj in subassembly.grounded_components(left)
    with _suspended():
        result = fn(obj, target, **kwargs)
        if held_it:
            subassembly.keep_anchored(left)
    _resync(obj.Document)
    return result


def _resync(doc):
    w = _watcher[0]
    if w is None or not w.running or doc is None:
        return
    try:
        w.snapshot(doc)
    except Exception as exc:
        log("tree watcher could not resync: %s" % exc)


def repair_references(doc, what=""):
    if doc is None:
        return 0, []
    try:
        from hybriddesign.ops import refs
    except ImportError as exc:
        log("could not repair the references: %s" % exc)
        return 0, []
    rebind_all = getattr(refs, "rebind_all", None)
    if rebind_all is None:
        log("this build of hybriddesign.ops.refs cannot repair references")
        return 0, []
    try:
        report = rebind_all(doc)
    except Exception as exc:
        warn("could not repair the references after %s: %s" % (what or doc.Label, exc))
        return 0, []
    repaired = int(report)
    blocked = list(getattr(report, "blocked", ()))
    if repaired:
        App.Console.PrintMessage("[HD] repaired %d cross-body reference(s) after %s\n"
                                 % (repaired, what or "the move"))
    for entry in blocked:
        warn(getattr(entry, "message", None) or str(entry))
    return repaired, blocked


def first_body(obj):
    if context.is_body(obj):
        return obj
    if not context.is_container(obj):
        return None
    for child in getattr(obj, "Group", []):
        if context.is_body(child):
            return child
    return None


def reactivate(obj):
    if obj is None:
        return None, None
    comp = obj if context.is_container(obj) else context.parent_container(obj)
    body = first_body(obj)
    try:
        if body is not None:
            context.set_active_body(body)
        elif comp is not None:
            context.set_active_component(comp)
    except Exception as exc:
        log("could not re-activate %s: %s" % (getattr(obj, "Label", obj), exc))
        return None, None
    doc = obj.Document
    now = (context.active_component(doc) if comp is not None else None, context.active_body(doc))
    log("active again after the move: %s / %s"
        % (getattr(now[0], "Label", None), getattr(now[1], "Label", None)))
    return now


_answers = []
_test_mode = [False]


def set_test_mode(on=True):
    _test_mode[0] = bool(on)
    clear_answers()
    return _test_mode[0]


def test_mode():
    return _test_mode[0]


def answer_with(*choices, always=False):
    if not _test_mode[0]:
        raise HDError("The joint answer seam is not armed",
                      "reparent.set_test_mode(True) arms it; only tests may do that")
    for c in choices:
        if c not in ALL_CHOICES:
            raise HDError("Unknown choice %r" % (c,), "One of: %s" % ", ".join(ALL_CHOICES))
    _answers.extend((c, True) if always else c for c in choices)


def _next_answer():
    answer = _answers.pop(0)
    return answer if isinstance(answer, tuple) else (answer, False)


def pending_answers():
    return list(_answers)


def clear_answers():
    del _answers[:]


def question_text(obj, target, held):
    return ("%s is held by %s.\n\nThe Assembly solver only moves components that sit directly "
            "in %s. Once %s is inside %s, the joint keeps solving but no longer holds it, and "
            "the part moves away on the next recompute."
            % (obj.Label, _labels(held), getattr(assembly_of(obj), "Label", "the assembly"),
               obj.Label, target.Label))


BUTTON_ROLES = {
    RETARGET: "AcceptRole",
    RELEASE: "DestructiveRole",
    SUBASSEMBLY: "ActionRole",
    CANCEL: "RejectRole",
}

PLACEMENT_ROLES = {
    KEEP: "AcceptRole",
    PARENT: "ActionRole",
    CANCEL: "RejectRole",
}


def ask_joint_policy(obj, target, held):
    if _test_mode[0] and _answers:
        return _next_answer()[0]
    box = QtWidgets.QMessageBox(Gui.getMainWindow())
    box.setIcon(QtWidgets.QMessageBox.Warning)
    box.setWindowTitle("Move to Component")
    box.setText("Move %s into %s?" % (obj.Label, target.Label))
    box.setInformativeText(question_text(obj, target, held))
    buttons = {}
    for choice in choices_for(obj, target):
        role = getattr(QtWidgets.QMessageBox, BUTTON_ROLES[choice])
        buttons[choice] = box.addButton(CHOICE_TEXT[choice], role)
    box.setDefaultButton(buttons[RETARGET])
    box.exec_()
    clicked = box.clickedButton()
    for choice, button in buttons.items():
        if clicked is button:
            return choice
    return CANCEL


def target_candidates(doc, obj):
    here = context.parent_container(obj)
    return [c for c in containers_of(doc)
            if c is not obj and not _below(obj, c) and c is not here]


def unambiguous_target(doc, obj):
    choices = target_candidates(doc, obj)
    if len(choices) == 1:
        return choices[0]
    try:
        from hybriddesign.ops import component as ops_component
        empty = [c for c in choices if ops_component.is_empty_container(c)]
    except Exception as exc:
        log("could not look for an empty component: %s" % exc)
        return None
    return empty[0] if len(empty) == 1 else None


def _ask_target(doc, obj):
    choices = target_candidates(doc, obj)
    if not choices:
        raise HDError("There is no other component to move %s into" % obj.Label,
                      "Create a component first (New Component)")
    labels = ["%s (%s)" % (c.Label, "assembly" if context.is_type(c, context.ASSEMBLY_TYPE) else "component")
              for c in choices]
    text, ok = QtWidgets.QInputDialog.getItem(Gui.getMainWindow(), "Move to Component",
                                              "Move %s into:" % obj.Label, labels, 0, False)
    if not ok:
        return None
    return choices[labels.index(text)]


def move_to_component(obj, target, *, ask=True):
    if obj is None:
        raise HDError("Select the component to move")
    if target is None:
        raise HDError("Select the component to move it into")
    if target is obj or _below(obj, target):
        raise HDError("%s cannot be moved into itself" % obj.Label)
    if not context.is_container(target):
        raise HDError("%s is not a component" % target.Label,
                      "Pick a component (App::Part) or the root assembly")
    if context.parent_container(obj) is target:
        raise HDError("%s is already inside %s" % (obj.Label, target.Label))
    held = joints_holding(obj)
    nests = not context.is_type(target, context.ASSEMBLY_TYPE)

    breaks = bool(held) and (nests or any(reaches_into(obj, j) for j in held))
    if not breaks:
        try:
            moved = reparent_component(obj, target)
            reactivate(obj)
            return moved
        except HDError:
            held = joints_holding(obj)
            if not held:
                raise
    from hybriddesign.ops import component as ops_component
    if ops_component.joints_keep(obj, target):
        moved = reparent_component(obj, target, policy=RETARGET)
        _report_kept(obj, target, [j.Label for j in held])
        reactivate(obj)
        return moved
    choice = _ask(ask, obj, target, held)
    if choice == CANCEL:
        log("move to component cancelled for %s" % obj.Label)
        raise HDError(CANCELLED)
    label = obj.Label
    if choice == SUBASSEMBLY:
        sub = make_subassembly(obj, target)
        _report_choice(label, target, [j.Label for j in held], choice, obj, sub=sub)
        reactivate(obj)
        return sub
    moved = reparent_component(obj, target, policy=choice)
    _report_choice(label, target, [j.Label for j in held], choice, obj)
    reactivate(obj)
    return moved


def _ask(ask, obj, target, held):
    if ask is True:
        return ask_joint_policy(obj, target, held)
    if not ask:
        return CANCEL
    choice = ask(obj, target, held)
    if choice not in CHOICES:
        raise HDError("Unknown choice %r" % (choice,), "One of: %s" % ", ".join(CHOICES))
    return choice


def _report_kept(obj, target, joint_labels):
    App.Console.PrintMessage("[HD] %s now sits in %s, %s hold(s) it there\n"
                             % (obj.Label, target.Label, ", ".join(joint_labels)))


def _report_choice(label, target, joint_labels, choice, obj, sub=None):
    if choice == SUBASSEMBLY:
        App.Console.PrintMessage("[HD] %s and %s are now the two components of %s; %s still hold(s) "
                                 "them inside it\n"
                                 % (label, target.Label, getattr(sub, "Label", "the sub-assembly"),
                                    ", ".join(joint_labels) or "no joint"))
        return
    if choice == RETARGET:
        App.Console.PrintMessage("[HD] %s now sits in %s; %s now hold(s) %s, so everything inside it "
                                 "moves together\n"
                                 % (label, target.Label, ", ".join(joint_labels),
                                    _top_child_label(obj, target)))
    else:
        warn("%s now sits in %s with %s suppressed: nothing holds it any more"
             % (label, target.Label, ", ".join(joint_labels)))


def _top_child_label(obj, target):
    asm = assembly_of(obj) or assembly_of(target)
    try:
        from hybriddesign.ops import component as ops_component
        top = ops_component.top_component(obj, asm)
        if top is not None:
            return top.Label
    except Exception:
        pass
    node = obj
    while node is not None and context.parent_container(node) is not asm:
        node = context.parent_container(node)
    return node.Label if node is not None else target.Label


def _picked(doc):
    from hybriddesign.gui import selection
    out = []

    def add(o):
        m = _movable(o)
        if m is not None and m not in out:
            out.append(m)

    for o in selection.objects(doc):
        add(o)
    try:
        resolved = Gui.Selection.getSelection(doc.Name)
    except Exception:
        resolved = []
    for o in resolved:
        if context.is_type(o, context.ASSEMBLY_TYPE):
            add(o)
    return out


def run_move_to_component(ctx):
    doc = ctx["doc"]
    if not _test_mode[0]:
        clear_answers()
    picked = _picked(doc)
    if not picked:
        raise HDError("Select the component to move",
                      "Select it in the tree, and the target component after it")
    obj = picked[0]
    if context.is_type(obj, context.ASSEMBLY_TYPE):
        raise HDError("The root assembly cannot be moved into a component")
    target = None
    for cand in picked[1:]:
        if context.is_container(cand) and cand is not obj:
            target = cand
            break
    chosen_for_the_user = False
    if target is None:
        target = unambiguous_target(doc, obj)
        chosen_for_the_user = target is not None
    if target is None:
        ctx["commit"]()
        target = _ask_target(doc, obj)
        if target is None:
            raise HDError(CANCELLED)
        ctx["tx"].begin()
    move_to_component(obj, target)
    if chosen_for_the_user:
        _say_chosen(obj, target)


def _say_chosen(obj, target):
    text = "%s moved into %s - the only component it could go into" % (obj.Label, target.Label)
    App.Console.PrintMessage("[HD] %s\n" % text)
    try:
        from hybriddesign.gui import status
        status.show("HybridDesign: " + text, 8000)
    except Exception:
        pass


def drop_keeps_world():
    return App.ParamGet(PREF_PATH).GetBool(PREF_KEEP_WORLD, True)


def drop_preference_is_set():
    try:
        return PREF_KEEP_WORLD in App.ParamGet(PREF_PATH).GetBools()
    except Exception:
        return False


def set_drop_keeps_world(value):
    App.ParamGet(PREF_PATH).SetBool(PREF_KEEP_WORLD, bool(value))


def forget_drop_preference():
    App.ParamGet(PREF_PATH).RemBool(PREF_KEEP_WORLD)


def has_own_placement(obj):
    try:
        if not hasattr(obj, "Placement") or obj.getTypeIdOfProperty("Placement") != "App::PropertyPlacement":
            return False
        return not (obj.isDerivedFrom("App::Origin") or obj.isDerivedFrom("App::DatumElement"))
    except Exception:
        return False


def is_attached(obj):
    try:
        return bool(obj.hasExtension("Part::AttachExtension")) and \
            getattr(obj, "MapMode", "Deactivated") != "Deactivated"
    except Exception:
        return False


def is_plain_group(obj):
    try:
        return bool(obj.hasExtension("App::GroupExtension")) and \
            not obj.hasExtension("App::GeoFeatureGroupExtension")
    except Exception:
        return False


def frame_for_members(group):
    try:
        if group.hasExtension("App::GeoFeatureGroupExtension"):
            return group
    except Exception:
        return None
    return context.parent_container(group)


def placed_members(group, _depth=0, _seen=None):
    seen = set() if _seen is None else _seen
    out = []
    if _depth > 32:
        return out
    for child in getattr(group, "Group", None) or []:
        if child.Name in seen:
            continue
        if has_own_placement(child):
            seen.add(child.Name)
            out.append(child)
        elif is_plain_group(child):
            seen.add(child.Name)
            out.extend(placed_members(child, _depth + 1, seen))
    return out


def placement_expressions(obj):
    from hybriddesign.ops import component as ops_component
    return ops_component.placement_expressions(obj)


def keep_attached_world(obj, wanted):
    from hybriddesign.ops import component as ops_component
    obj.recompute()
    now = global_placement(obj)
    if _same(now, wanted):
        return False
    obj.AttachmentOffset = ops_component.offset_keeping_world(obj.AttachmentOffset, now, wanted)
    obj.recompute()
    return True


def tree_widgets():
    try:
        mw = Gui.getMainWindow()
    except Exception:
        return []
    if mw is None:
        return []
    return [w for w in mw.findChildren(QtWidgets.QTreeWidget)
            if qtclass.class_name(w) == "Gui::TreeWidget"]


class _DropSpy(QtCore.QObject):
    def eventFilter(self, watched, event):
        try:
            if event.type() == QtCore.QEvent.Drop:
                w = _watcher[0]
                if w is not None and w.running:
                    w.mark_drop()
        except Exception:
            pass
        return False


class Pending(object):
    def __init__(self, obj, old_parent, new_parent, wanted, held, kind=JOINTS, old_local=None, drop=None,
                 expressions=(), kept_world=True):
        self.doc_name = obj.Document.Name
        self.name = obj.Name
        self.label = obj.Label
        self.old_parent_name = old_parent.Name if old_parent is not None else None
        self.new_parent_name = new_parent.Name if new_parent is not None else None
        self.wanted = App.Placement(wanted)
        self.old_local = App.Placement(old_local if old_local is not None else obj.Placement)
        self.kind = kind
        self.joint_labels = [j.Label for j in held]
        self.expressions = ["%s = %s" % (p.lstrip("."), e) for p, e in expressions]
        self.drop = drop
        self.undo_count = None
        self.kept_world = bool(kept_world)
        if kind == JOINTS:
            self.choices = choices_for(obj, new_parent, home=old_parent)

            self.nested = not is_direct_child(obj)
        else:
            self.choices = PLACEMENT_CHOICES
            self.nested = False
        self.resolved = False
        self.offer = None

    @property
    def document(self):
        return App.getDocument(self.doc_name) if self.doc_name in App.listDocuments() else None

    def _obj(self, name):
        doc = self.document
        return doc.getObject(name) if doc is not None and name else None

    @property
    def object(self):
        return self._obj(self.name)

    @property
    def old_parent(self):
        return self._obj(self.old_parent_name)

    @property
    def new_parent(self):
        return self._obj(self.new_parent_name)

    @property
    def where(self):
        parent = self.new_parent
        return parent.Label if parent is not None else "the top level of the document"

    @property
    def short_reason(self):
        if self.kind == PLACEMENT:
            return "has its placement driven by %s" % ", ".join(self.expressions)
        return "is held by %s" % ", ".join(self.joint_labels)

    @property
    def message(self):
        if self.kind == PLACEMENT:
            return ("%s was dropped into %s and keeps its position in the world, but %s drive(s) its "
                    "placement and would put it where %s takes it the next time that is evaluated. "
                    "Choose: %s."
                    % (self.label, self.where, ", ".join(self.expressions), self.where,
                       " / ".join(PLACEMENT_TEXT[c] for c in self.choices)))
        joints = ", ".join(self.joint_labels)
        came_from = self.old_parent.Label if self.old_parent is not None else "the assembly"
        if self.nested:
            why = ("but %s still name(s) it as the moving part and the Assembly solver only "
                   "moves components that sit directly in the assembly" % joints)
        else:
            why = ("but %s reach(es) it through %s, so the reference does not resolve any more "
                   "now that it has left" % (joints, came_from))
        kept = ("It keeps its world position." if self.kept_world
                else "It moved with its new parent (DropKeepsWorldPosition is off).")
        return ("%s was dropped into %s, %s. %s Choose: %s."
                % (self.label, self.where, why, kept, " / ".join(CHOICE_TEXT[c] for c in self.choices)))

    @property
    def question(self):
        return self.message.rsplit(" Choose:", 1)[0]

    def enforce(self):
        obj = self.object
        if obj is None or self.resolved:
            return False
        if self.kind == PLACEMENT:
            if context.parent_container(obj) is not self.new_parent:
                self.resolved = True
                _close_offer(self)
            return False
        if not unsafe_joints(obj):
            self.resolved = True
            _close_offer(self)
            log("%s sits in a safe place again: the guard is off" % self.label)
            return False
        try:
            return set_global_placement(obj, self.wanted)
        except Exception as exc:
            log("could not hold %s in place: %s" % (self.label, exc))
            return False

    def __repr__(self):
        return "Pending(%s -> %s, %s, %s)" % (self.label, self.new_parent_name, self.kind,
                                              ",".join(self.joint_labels or self.expressions))


_pending = []
_suspend = [0]
_Limbo = collections.namedtuple("_Limbo", "frame via_body world local drop eager")


class _suspended(object):
    def __enter__(self):
        _suspend[0] += 1
        return self

    def __exit__(self, *exc):
        _suspend[0] -= 1
        return False


def pending():
    return [p for p in _pending if not p.resolved]


def clear_pending():
    for p in list(_pending):
        p.resolved = True
        _close_offer(p)
    del _pending[:]


def resolve_pending_of(doc_name):
    gone = [p for p in pending() if p.doc_name == doc_name]
    for p in gone:
        p.resolved = True
        _close_offer(p)
    return gone


def _choice_text(choice, kind=JOINTS):
    return PLACEMENT_TEXT[choice] if kind == PLACEMENT else CHOICE_TEXT[choice]


def choose(item, choice, always=False):
    if choice not in ALL_CHOICES:
        raise HDError("Unknown choice %r" % (choice,), "One of: %s" % ", ".join(ALL_CHOICES))
    if isinstance(item, int):
        item = pending()[item]
    kind = getattr(item, "kind", JOINTS)
    valid = PLACEMENT_CHOICES if kind == PLACEMENT else CHOICES
    if choice not in valid:
        raise HDError("%r does not answer the question about %s" % (choice, getattr(item, "label", "?")),
                      "One of: %s" % ", ".join(valid))
    obj = item.object
    doc = item.document
    if obj is None or doc is None:
        item.resolved = True
        _close_offer(item)
        raise HDError("%s is gone" % item.label)
    target = item.new_parent
    old = item.old_parent
    home = old.Label if old is not None else "the top level of the document"
    item.resolved = True
    _close_offer(item)
    if kind == PLACEMENT and always and choice != CANCEL:
        set_drop_keeps_world(choice == KEEP)
        App.Console.PrintMessage("[HD] from now on every drop in the tree %s (%s/%s = %s)\n"
                                 % ("keeps the position in the world" if choice == KEEP
                                    else "moves the object with its new parent",
                                    PREF_PATH.split(":", 1)[-1], PREF_KEEP_WORLD, choice == KEEP))
    rebuilt = _undo_drop(item, doc)
    if choice == CANCEL and rebuilt:
        reactivate(obj)
        App.Console.PrintMessage("[HD] %s stays in %s\n" % (item.label, home))
        return None
    doc.openTransaction(STEP_NAME if kind == JOINTS else DROP_TX)
    try:
        if not rebuilt and context.parent_container(obj) is not old:
            with _suspended():
                _put_back(obj, old, item.old_local)
        if choice == CANCEL:
            repair_references(doc, "%s went back to %s" % (item.label, home))
            reactivate(obj)
            doc.commitTransaction()
            doc.recompute()
            _resync(doc)
            App.Console.PrintMessage("[HD] %s stays in %s\n" % (item.label, home))
            return None
        if kind == PLACEMENT:
            moved = _move_plain(obj, target, keep_world=(choice == KEEP), wanted=item.wanted,
                                old_local=item.old_local)
            _report_placement(item, choice)
        elif choice == SUBASSEMBLY:
            moved = make_subassembly(obj, target, home=old, transaction=False)
            _report_choice(item.label, target, item.joint_labels, choice, obj, sub=moved)
        else:
            from hybriddesign.ops import component as ops_component
            kept = choice == RETARGET and ops_component.joints_keep(obj, target)
            moved = reparent_component(obj, target, policy=choice)
            if kept:
                _report_kept(obj, target, item.joint_labels)
            else:
                _report_choice(item.label, target, item.joint_labels, choice, obj)
        repair_references(doc, "%s (%s)" % (item.label, _choice_text(choice, kind)))
        reactivate(obj)
        doc.commitTransaction()
        doc.recompute()
        return moved
    except Exception:
        doc.abortTransaction()
        if rebuilt:
            warn("%s stays in %s: the answer could not be applied" % (item.label, home))
            _resync(doc)
        else:
            item.resolved = False
            QtCore.QTimer.singleShot(0, lambda i=item: _show_offer(i) if not i.resolved else None)
        raise


def _undo_drop(item, doc):
    drop = getattr(item, "drop", None)
    if not drop or drop[0] not in TREE_DROP_TRANSACTIONS or getattr(item, "undo_count", None) is None:
        return False
    try:
        names = list(doc.UndoNames)
        if doc.UndoCount != item.undo_count or not names or names[0] != drop[0] or doc.HasPendingTransaction:
            return False
    except Exception:
        return False
    if [p for p in pending() if p is not item and getattr(p, "drop", None) == drop]:
        return False
    obj = item.object
    with _suspended():
        doc.undo()
    _resync(doc)
    home = obj is not None and context.parent_container(obj) is item.old_parent
    log("undid '%s' to answer the question about %s in one step (home again: %s)" % (drop[0], item.label, home))
    return home


def _put_back(obj, old_parent, old_local):
    group = obj.getParentGroup()
    if group is not None and group is not old_parent:
        group.removeObject(obj)
    if old_parent is not None and context.parent_container(obj) is not old_parent:
        old_parent.addObject(obj)
    obj.Placement = App.Placement(old_local)


def _move_plain(obj, target, keep_world, wanted, old_local):
    with _suspended():
        group = obj.getParentGroup()
        if group is not None and group is not target:
            group.removeObject(obj)
        if target is not None and context.parent_container(obj) is not target:
            target.addObject(obj)
        if keep_world:
            for path, _expr in placement_expressions(obj):
                obj.setExpression(path, None)
            if is_attached(obj):
                keep_attached_world(obj, wanted)
            else:
                set_global_placement(obj, wanted)
        else:
            obj.Placement = App.Placement(old_local)
    return obj


def _report_placement(item, choice):
    if choice == KEEP:
        App.Console.PrintMessage("[HD] %s sits in %s where it was in the world; removed %s\n"
                                 % (item.label, item.where, ", ".join(item.expressions)))
    else:
        App.Console.PrintMessage("[HD] %s sits in %s and moved with it; %s still drive(s) its placement\n"
                                 % (item.label, item.where, ", ".join(item.expressions)))


def _close_offer(item):
    offer = getattr(item, "offer", None)
    item.offer = None
    if offer is None:
        return
    try:
        widget, timer = offer
        if timer is not None:
            timer.stop()
        bar = Gui.getMainWindow().statusBar()
        bar.removeWidget(widget)
        widget.setParent(None)
    except Exception as exc:
        log("could not remove the status bar offer: %s" % exc)


def _show_offer(item):
    try:
        bar = Gui.getMainWindow().statusBar()
        widget = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(widget)
        row.setContentsMargins(4, 0, 4, 0)
        row.addWidget(QtWidgets.QLabel("[HD] %s %s:" % (item.label, item.short_reason)))
        kind = getattr(item, "kind", JOINTS)
        for choice in getattr(item, "choices", CHOICES):
            button = QtWidgets.QPushButton(_choice_text(choice, kind))
            button.setToolTip(item.message)
            button.clicked.connect(lambda _checked=False, c=choice, i=item: _offer_clicked(i, c))
            row.addWidget(button)
        bar.addWidget(widget)
        widget.show()
        timer = QtCore.QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(lambda i=item: _offer_timeout(i))
        timer.start(OFFER_TIMEOUT_MS)
        item.offer = (widget, timer)
        from hybriddesign.gui import status
        status.show("HybridDesign: %s" % item.message, OFFER_TIMEOUT_MS)
    except Exception as exc:
        item.offer = None
        log("could not show the status bar offer: %s" % exc)


def _offer_clicked(item, choice):
    _apply_answer(item, choice)


def _apply_answer(item, choice, always=False):
    try:
        choose(item, choice, always=always)
    except Exception as exc:
        from hybriddesign.gui import commands
        commands.report_error(exc)


def _offer_timeout(item):
    if item.resolved:
        return
    _close_offer(item)
    if getattr(item, "kind", JOINTS) == PLACEMENT:
        warn("%s keeps its world position in %s, and %s still drive(s) its placement; drop it again, "
             "or edit the expression, to settle it" % (item.label, item.where, ", ".join(item.expressions)))
        return
    warn("%s is still nested in %s and still held by %s; HybridDesign keeps it at its old world "
         "position until you undo the drop or run Move to Component"
         % (item.label, item.new_parent.Label if item.new_parent is not None else "?",
            ", ".join(item.joint_labels)))


def build_drop_dialog(item, parent=None):
    kind = getattr(item, "kind", JOINTS)
    box = QtWidgets.QMessageBox(parent if parent is not None else Gui.getMainWindow())
    box.setIcon(QtWidgets.QMessageBox.Question if kind == PLACEMENT else QtWidgets.QMessageBox.Warning)
    box.setWindowTitle("HybridDesign")
    box.setText("%s was dropped into %s" % (item.label, item.where))
    box.setInformativeText(item.question)
    roles = PLACEMENT_ROLES if kind == PLACEMENT else BUTTON_ROLES
    buttons = {}
    for choice in item.choices:
        buttons[choice] = box.addButton(_choice_text(choice, kind), getattr(QtWidgets.QMessageBox, roles[choice]))
    box.setDefaultButton(buttons[KEEP if kind == PLACEMENT else RETARGET])
    box.setEscapeButton(buttons[CANCEL])
    check = None
    if kind == PLACEMENT:
        check = QtWidgets.QCheckBox(ALWAYS_TEXT)
        check.setToolTip("Stores the answer in %s/%s: every later drop in the tree follows it without asking"
                         % (PREF_PATH.split(":", 1)[-1], PREF_KEEP_WORLD))
        box.setCheckBox(check)
    return box, buttons, check


def ask_drop_question(item):
    box, buttons, check = build_drop_dialog(item)
    box.exec_()
    clicked = box.clickedButton()
    choice = CANCEL
    for c, button in buttons.items():
        if clicked is button:
            choice = c
    return choice, bool(check is not None and check.isChecked() and choice != CANCEL)


def _joints_go_along(obj):
    from hybriddesign.ops import component as ops_component
    try:
        return ops_component.joints_keep(obj, None)
    except Exception as exc:
        log("the joints of %s were not read: %s" % (obj.Label, exc))
        return False


def _offer(item, tries=0):
    if item.resolved:
        return
    if item.object is None:
        item.resolved = True
        return
    item.enforce()
    if item.resolved:
        return
    goes_along = item.kind == JOINTS and _joints_go_along(item.object)
    if _test_mode[0] and not goes_along:
        if _answers:
            choice, always = _next_answer()
            _apply_answer(item, choice, always)
        else:
            _show_offer(item)
        return
    try:
        tx = App.getActiveTransaction()
    except Exception:
        tx = None
    drop = getattr(item, "drop", None)
    if drop and tx and tx[1] == drop[1] and tries < OFFER_WAIT_TRIES:
        QtCore.QTimer.singleShot(OFFER_WAIT_MS, lambda i=item, t=tries + 1: _offer(i, t))
        return
    if goes_along:
        _apply_answer(item, RETARGET, False)
        return
    try:
        choice, always = ask_drop_question(item)
    except Exception as exc:
        log("could not ask about %s in a dialog, the status bar asks instead: %s" % (item.label, exc))
        _show_offer(item)
        return
    _apply_answer(item, choice, always)


class Watcher(object):
    HD_COPY_SLOTS = {"slotBeforeChangeObject": ("Group",), "slotChangedObject": ("Group", "Placement")}

    def __init__(self):
        self.before = {}
        self.limbo = {}
        self.running = False
        self._busy = False
        self._drop_seen = 0.0
        self._spy = None

    def start(self):
        if self.running:
            self.ensure_spies()
            return self
        main_thread.add_app_observer(self)
        self.running = True
        self.ensure_spies()
        log("tree watcher started")
        return self

    def stop(self):
        if not self.running:
            return self
        try:
            main_thread.remove_app_observer(self)
        except Exception as exc:
            log("could not remove the tree watcher: %s" % exc)
        self.remove_spies()
        self.running = False
        self.before.clear()
        self.limbo.clear()
        log("tree watcher stopped")
        return self

    def ensure_spies(self):
        added = 0
        try:
            if self._spy is None:
                self._spy = _DropSpy()
            for tree in tree_widgets():
                viewport = tree.viewport()
                if viewport.property(SPY_PROPERTY):
                    continue
                viewport.installEventFilter(self._spy)
                viewport.setProperty(SPY_PROPERTY, True)
                added += 1
        except Exception as exc:
            log("tree drop spy not installed: %s" % exc)
        return added

    def remove_spies(self):
        try:
            for tree in tree_widgets():
                viewport = tree.viewport()
                if viewport.property(SPY_PROPERTY) and self._spy is not None:
                    viewport.removeEventFilter(self._spy)
                    viewport.setProperty(SPY_PROPERTY, False)
        except Exception as exc:
            log("tree drop spy not removed: %s" % exc)

    def mark_drop(self):
        self._drop_seen = time.monotonic()

    def drop_context(self):
        try:
            tx = App.getActiveTransaction()
        except Exception:
            tx = None
        if tx and tx[0] in TREE_DROP_TRANSACTIONS:
            return (tx[0], tx[1])
        if self._drop_seen and time.monotonic() - self._drop_seen <= DROP_WINDOW_S:
            return ("tree drop", tx[1] if tx else 0)
        return None

    def snapshot(self, doc):
        return None

    def forget(self, doc_name):
        for store in (self.before, self.limbo):
            for key in [k for k in store if k[0] == doc_name]:
                del store[key]

    def slotBeforeChangeObject(self, obj, prop):
        if prop != "Group" or self._skip():
            return
        try:
            self.before_group(obj)
        except Exception as exc:
            log("tree watcher could not cache %s: %s" % (getattr(obj, "Name", "?"), exc))

    def slotChangedObject(self, obj, prop):
        if self._skip():
            return
        try:
            if prop == "Group":
                self.on_group(obj)
            elif prop == "Placement" and _pending:
                self.on_placement(obj)
        except Exception as exc:
            log("tree watcher failed on %s.%s: %s" % (getattr(obj, "Name", "?"), prop, exc))

    def slotRecomputedDocument(self, doc):
        if self._skip():
            return
        try:
            self.enforce(doc)
        except Exception as exc:
            log("tree watcher failed after a recompute: %s" % exc)

    def slotUndoDocument(self, doc):
        if self._skip():
            return
        try:
            self.rearm(doc)
        except Exception as exc:
            log("tree watcher failed after an undo: %s" % exc)

    def slotRedoDocument(self, doc):
        self.slotUndoDocument(doc)

    def slotCloseTransaction(self, abort):
        self._drop_seen = 0.0
        try:
            for item in _pending:
                if item.undo_count is None and item.drop is not None and not item.resolved:
                    doc = item.document
                    if doc is not None:
                        item.undo_count = doc.UndoCount
            if self.limbo:
                left = list(self.limbo.items())
                self.limbo.clear()
                if not abort:
                    for key, entry in left:
                        self.settle(key, entry)
        except Exception as exc:
            log("tree watcher failed after a transaction: %s" % exc)

    def slotCreatedDocument(self, doc):
        if not getattr(self, "_spies_due", False):
            self._spies_due = True
            QtCore.QTimer.singleShot(0, self._ensure_spies_due)

    def _ensure_spies_due(self):
        self._spies_due = False
        self.ensure_spies()

    def slotActivateDocument(self, doc):
        self.ensure_spies()

    def rearm(self, doc):
        back = []
        for item in _pending:
            if item.doc_name != doc.Name or not item.resolved or getattr(item, "kind", JOINTS) != JOINTS:
                continue
            obj = item.object
            if obj is None or not unsafe_joints(obj):
                continue
            item.resolved = False
            self._busy = True
            try:
                item.enforce()
            finally:
                self._busy = False
            back.append(item)
            warn("the answer for %s has been undone: %s" % (item.label, item.message))
            QtCore.QTimer.singleShot(0, lambda i=item: _show_offer(i) if not i.resolved else None)
        return back

    def slotDeletedDocument(self, doc):
        resolve_pending_of(doc.Name)
        self.forget(doc.Name)

    def _skip(self):
        return self._busy or _suspend[0] > 0

    def before_group(self, group):
        doc = group.Document
        key = (doc.Name, group.Name)
        if doc.Transacting or doc.Restoring or self.drop_context() is None:
            self.before.pop(key, None)
            return
        frame = frame_for_members(group)
        if frame is not None and context.is_body(frame):
            self.before[key] = (frame.Name, True, [o.Name for o in getattr(group, "Group", None) or []])
            return
        base = global_placement(frame) if frame is not None else App.Placement()
        worlds = dict((m.Name, (base.multiply(m.Placement), App.Placement(m.Placement)))
                      for m in placed_members(group))
        self.before[key] = (frame.Name if frame is not None else None, False, worlds)

    def on_group(self, group):
        doc = group.Document
        snap = self.before.pop((doc.Name, group.Name), None)
        if snap is None or doc.Transacting or doc.Restoring:
            return
        drop = self.drop_context()
        if drop is None:
            return
        frame_name, body_group, old = snap
        if body_group:
            self.on_body_group(group, frame_name, old, drop)
            return
        members = placed_members(group)
        now = set(m.Name for m in members)
        for name, (world, local) in old.items():
            if name not in now:
                self.departure(doc, name, frame_name, world, local, drop)
        for m in members:
            if m.Name not in old:
                self.arrival(m, drop)

    def on_body_group(self, body, frame_name, old_names, drop):
        doc = body.Document
        now = set(o.Name for o in getattr(body, "Group", None) or [])
        for name in old_names:
            if name not in now:
                self.limbo[(doc.Name, name)] = _Limbo(frame_name, True, None, None, drop, False)
        for name in now - set(old_names):
            entry = self.limbo.pop((doc.Name, name), None)
            obj = doc.getObject(name)
            if entry is not None and entry.eager and obj is not None:
                self.put_local(obj, entry.local)

    def departure(self, doc, name, frame_name, world, local, drop):
        obj = doc.getObject(name)
        if obj is None:
            return
        now = context.parent_container(obj)
        if (now.Name if now is not None else None) == frame_name:
            return
        if now is not None:
            return
        eager = False
        if drop_keeps_world() and not is_attached(obj):
            eager = self.hold(obj, world)
        key = (doc.Name, name)
        self.limbo[key] = _Limbo(frame_name, False, App.Placement(world), App.Placement(local), drop, eager)
        if drop[0] == MOVE_TX:
            self.settle(key)
        elif drop[0] != DROP_TX:
            QtCore.QTimer.singleShot(0, lambda k=key: self.settle(k))

    def arrival(self, obj, drop):
        doc = obj.Document
        entry = self.limbo.pop((doc.Name, obj.Name), None)
        if entry is None:
            entry = _Limbo(None, False, App.Placement(obj.Placement), App.Placement(obj.Placement), drop, False)
        if entry.via_body:
            return
        new = context.parent_container(obj)
        new_name = new.Name if new is not None else None
        if (new is not None and context.is_body(new)) or new_name == entry.frame:
            if entry.eager:
                self.put_local(obj, entry.local)
            return
        old = doc.getObject(entry.frame) if entry.frame else None
        self.on_reparented(obj, old, new, entry.world, entry.local, drop)

    def settle(self, key, entry=None):
        entry = entry if entry is not None else self.limbo.pop(key, None)
        if entry is None or entry.via_body:
            return
        doc = App.getDocument(key[0]) if key[0] in App.listDocuments() else None
        obj = doc.getObject(key[1]) if doc is not None else None
        if obj is None or context.parent_container(obj) is not None:
            return
        old = doc.getObject(entry.frame) if entry.frame else None
        self.on_reparented(obj, old, None, entry.world, entry.local, entry.drop)

    def on_reparented(self, obj, old_parent, new_parent, wanted, old_local=None, drop=None):
        doc = obj.Document
        self.resolve_offers_for(obj)
        wanted = App.Placement(wanted) if wanted is not None else global_placement(obj)
        old_local = App.Placement(old_local if old_local is not None else obj.Placement)
        where = new_parent.Label if new_parent is not None else "the top level of the document"
        exprs = placement_expressions(obj)
        explicit = drop_preference_is_set()
        keep = drop_keeps_world()
        if keep:
            if exprs and explicit:
                self.clear_expressions(obj, exprs)
            self.keep_world(obj, wanted)
        else:
            self.put_local(obj, old_local)
            wanted = global_placement(obj)
        try:
            held = joints_holding(obj)
            bad = unsafe_joints(obj) if held else []
        except Exception as exc:
            log("could not read the joints of %s: %s" % (obj.Label, exc))
            bad = []
        item = None
        if bad:
            item = Pending(obj, old_parent, new_parent, wanted, bad, old_local=old_local, drop=drop,
                           kept_world=keep)
        elif exprs and keep and not explicit:
            item = Pending(obj, old_parent, new_parent, wanted, [], kind=PLACEMENT, old_local=old_local,
                           drop=drop, expressions=exprs, kept_world=True)
        if item is not None:
            _pending.append(item)
            if item.kind == JOINTS:
                self._busy = True
                try:
                    item.enforce()
                finally:
                    self._busy = False

        repair_references(doc, "%s moved into %s" % (obj.Label, where))
        self.reactivate(obj)
        log("%s %s in %s" % (obj.Label, "kept its world position" if keep
                             else "kept its local placement (DropKeepsWorldPosition is off)", where))
        if item is None:
            return None
        (log if item.kind == JOINTS and _joints_go_along(obj) else warn)(item.message)

        QtCore.QTimer.singleShot(0, lambda i=item: _offer(i))
        return item

    def reactivate(self, obj):
        self._busy = True
        try:
            return reactivate(obj)
        finally:
            self._busy = False

    def hold(self, obj, wanted):
        self._busy = True
        try:
            return set_global_placement(obj, wanted)
        except Exception as exc:
            log("could not hold %s in place: %s" % (getattr(obj, "Label", "?"), exc))
            return False
        finally:
            self._busy = False

    def keep_world(self, obj, wanted):
        if not is_attached(obj):
            return self.hold(obj, wanted)
        self._busy = True
        try:
            return keep_attached_world(obj, wanted)
        except Exception as exc:
            log("could not keep %s attached where it was: %s" % (getattr(obj, "Label", "?"), exc))
            return False
        finally:
            self._busy = False

    def put_local(self, obj, local):
        if _same(obj.Placement, local):
            return False
        self._busy = True
        try:
            obj.Placement = App.Placement(local)
            return True
        finally:
            self._busy = False

    def clear_expressions(self, obj, exprs):
        self._busy = True
        try:
            for path, _expr in exprs:
                obj.setExpression(path, None)
        finally:
            self._busy = False
        warn("removed %s from %s to keep it where it was in the world (%s is on)"
             % (", ".join("%s = %s" % (p.lstrip("."), e) for p, e in exprs), obj.Label, PREF_KEEP_WORLD))

    def resolve_offers_for(self, obj):
        key = (obj.Document.Name, obj.Name)
        for item in pending():
            if (item.doc_name, item.name) == key:
                item.resolved = True
                _close_offer(item)

    def on_placement(self, obj):
        key = (obj.Document.Name, obj.Name)
        for item in pending():
            if (item.doc_name, item.name) == key and item.kind == JOINTS:
                self._busy = True
                try:
                    if item.enforce():
                        log("%s put back at its world position" % item.label)
                finally:
                    self._busy = False

    def enforce(self, doc):
        self._busy = True
        try:
            for item in pending():
                if item.doc_name == doc.Name:
                    item.enforce()
        finally:
            self._busy = False


_watcher = [None]


def watcher():
    if _watcher[0] is None:
        _watcher[0] = Watcher()
    return _watcher[0]


def install():
    w = watcher().start()
    try:
        QtCore.QTimer.singleShot(0, w.ensure_spies)
    except Exception as exc:
        log("tree drop spy postponed: %s" % exc)
    return w


def start():
    return watcher().start()


def stop():
    if _watcher[0] is None:
        return None
    return _watcher[0].stop()


def running():
    return _watcher[0] is not None and _watcher[0].running
