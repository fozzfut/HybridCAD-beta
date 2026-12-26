# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Joint and As-built Joint."""
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.ops import absorbed, joints, context, subassembly
from hybriddesign.gui.panels.base import BasePanel, quantity_box, SegmentedChoice, Section
from hybriddesign.gui.panels.component_dialog import TargetPicker, pick_message, target_text


TYPE_OPTIONS = [
    ("Rigid", "Rigid: the two components cannot move against each other", "Assembly_CreateJointFixed"),
    ("Revolute", "Revolute: one rotation about the joint axis", "Assembly_CreateJointRevolute"),
    ("Slider", "Slider: one translation along the joint axis", "Assembly_CreateJointSlider"),
    ("Cylindrical", "Cylindrical: rotation and translation about the same axis",
     "Assembly_CreateJointCylindrical"),
    ("Ball", "Ball: free rotation about the joint origin", "Assembly_CreateJointBall"),
]
TYPES = [o[0] for o in TYPE_OPTIONS]
KINDS = ["rigid", "revolute", "slider", "cylindrical", "ball"]

NOTHING_PICKED = "Pick a face, an edge or a vertex on each of two components"


def joint_component(pick, assembly=None):
    owner = getattr(pick, "owner", pick)
    if owner is None:
        return None, "Nothing selected"
    from hybriddesign.gui import linked
    try:
        absorbed.refuse_used_up(context.body_of(owner))
        if assembly is None and _alone(pick) is not None:
            return _alone(pick), None
        linked_ref = linked.joint_reference(pick, assembly)
    except HDError as exc:
        return None, exc.message
    except Exception as exc:
        return None, "%s cannot be referenced by a joint (%s)" % (owner.Label, exc)
    if linked_ref is not None:
        return linked_ref[1][0], None
    asm = assembly
    if asm is None:
        asm = context.nearest_assembly(owner) or context.find_root(owner.Document)
    if asm is None:
        return None, "This document has no assembly yet: create a component first"
    try:
        comp, _subs = joints.make_ref(asm, owner, getattr(pick, "element", "") or "")
    except HDError as exc:
        return None, exc.message
    except Exception as exc:
        return None, "%s cannot be referenced by a joint (%s)" % (owner.Label, exc)
    return comp, None


def _chain(pick):
    return joints.pick_chain(getattr(pick, "root", None), getattr(pick, "path", "") or "")


def _alone(pick):
    chain = _chain(pick)
    if not chain or any(context.is_assembly(o) for o in chain):
        return None
    shown = chain[0].getLinkedObject(True)
    return chain[0] if context.is_container(shown) or context.is_body(shown) else None


def picked_component(pick):
    try:
        return joints.picked_component(_chain(pick))
    except Exception as exc:
        from hybriddesign import log
        log("joint: the component of %r was not found: %s" % (pick, exc))
        return None


def _is_linked(pick):
    owner, root = getattr(pick, "owner", None), getattr(pick, "root", None)
    return owner is not None and root is not None and owner.Document is not root.Document


def pair_assembly(pick1, pick2):
    o1, o2 = getattr(pick1, "owner", None), getattr(pick2, "owner", None)
    if o1 is None or o2 is None:
        return None
    if not _is_linked(pick1) and not _is_linked(pick2):
        found = joints.common_assembly(o1, o2) or context.nearest_assembly(o1)
        return found if found is not None else context.find_root(o1.Document)
    c1, c2 = _chain(pick1), _chain(pick2)
    found = joints.chains_assembly(c1, c2)
    if found is not None:
        return found
    for chain in (c1, c2):
        for obj in reversed(chain):
            if context.is_assembly(obj):
                return obj
    return None


class Pair(object):
    __slots__ = ("assembly", "comp1", "comp2", "own1", "own2", "problem", "keep_pick", "convert", "note", "alone")

    def __init__(self):
        self.assembly = self.comp1 = self.comp2 = self.own1 = self.own2 = self.convert = None
        self.problem, self.keep_pick, self.note, self.alone = "", True, "", []


def _goes_in(parts):
    return "OK puts %s into the assembly" % " and ".join(p.Label for p in parts)


def _pair_alone(pair, pick1, pick2, tops):
    pair.comp1, pair.comp2 = tops[0] or joint_component(pick1)[0], tops[1] or joint_component(pick2)[0]
    pair.own1, pair.own2 = picked_component(pick1) or tops[0], picked_component(pick2) or tops[1]
    if joints.same_object(pair.own1, pair.own2):
        pair.problem = ("Both picks are on the same component (%s): a joint needs two different components"
                        % pair.own1.Label)
        pair.keep_pick = False
        return pair
    pair.alone = [t for i, t in enumerate(tops) if t is not None and not (i and joints.same_object(t, tops[0]))]
    pair.note = _goes_in(pair.alone)
    if joints.same_object(pair.comp1, pair.comp2):
        holder = common_container(pair.own1, pair.own2)
        refusal = subassembly.holder_refusal(holder, inside=False) if holder is not None else "they share no component"
        if refusal:
            pair.problem = "%s and %s cannot move against each other: %s" % (pair.own1.Label, pair.own2.Label, refusal)
            return pair
        pair.convert = holder
        pair.note += " and turns %s into a sub-assembly so %s can move against %s" % (
            holder.Label, part_name(pair.own1, pick1, holder), part_name(pair.own2, pick2, holder))
    return pair


def resolve_pair(pick1, pick2):
    pair = Pair()
    tops = [_alone(pick1), _alone(pick2)]
    if any(tops):
        return _pair_alone(pair, pick1, pick2, tops)
    pair.assembly = pair_assembly(pick1, pick2)
    if pair.assembly is None:
        pair.problem = "This document has no assembly yet: create a component first"
        return pair
    pair.comp1, error1 = joint_component(pick1, pair.assembly)
    pair.comp2, error2 = joint_component(pick2, pair.assembly)
    if error1 or error2:
        pair.problem = error1 or error2
        pair.keep_pick = False
        return pair
    pair.own1, pair.own2 = picked_component(pick1), picked_component(pick2)
    if not joints.same_object(pair.comp1, pair.comp2):
        return pair
    if pair.own1 is None or pair.own2 is None or joints.same_object(pair.own1, pair.own2):
        own = pair.own1 or pair.comp1
        pair.problem = ("Both picks are on the same component (%s): a joint needs two different components"
                        % own.Label)
        pair.keep_pick = False
        return pair
    holder = common_container(pair.own1, pair.own2)
    refusal = subassembly.holder_refusal(holder) if holder is not None else "they share no component"
    if not refusal:
        pair.convert = holder
        pair.note = ("OK turns %s into a sub-assembly so %s can move against %s"
                     % (holder.Label, part_name(pair.own1, pick1, holder), part_name(pair.own2, pick2, holder)))
        return pair
    pair.problem = held_together(pair.comp1, pair.assembly, pair.own1, pair.own2, pick1, pick2)
    if holder is not None and context.is_type(holder, context.PART_TYPE):
        pair.problem += "; HD cannot make %s a sub-assembly itself: %s" % (holder.Label, refusal)
    return pair


def _containers_up(obj):
    out = []
    node = obj if context.is_container(obj) else context.parent_container(obj)
    while node is not None and len(out) < 64:
        out.append(node)
        node = context.parent_container(node)
    return out


def common_container(own1, own2):
    if own1 is None or own2 is None:
        return None
    up2 = _containers_up(own2)
    for node in _containers_up(own1):
        if any(joints.same_object(node, o) for o in up2):
            return node
    return None


def part_name(own, pick, holder):
    if own is not None and not joints.same_object(own, holder):
        return own.Label
    body = context.body_of(getattr(pick, "owner", None)) if pick is not None else None
    return body.Label if body is not None else getattr(own, "Label", "?")


def held_together(holder, assembly, own1, own2, pick1=None, pick2=None):
    inside = [o for o in (own1, own2) if not joints.same_object(o, holder)]
    names = [o.Label for o in inside]
    if context.is_type(holder, "Assembly::AssemblyLink"):
        return ("%s %s inside the sub-assembly %s, which is rigid: the assembly moves it as one piece, so a joint "
                "cannot move %s. Turn its Rigid property off (a flexible sub-assembly), then pick again"
                % (" and ".join(names), "both sit" if len(names) > 1 else "sits", holder.Label,
                   "them against each other" if len(names) > 1 else names[0]))
    if len(inside) > 1:
        return ("%s and %s both sit inside %s, and the assembly moves %s as one rigid piece: a joint cannot move "
                "them against each other. Drag %s or %s out of %s onto %s in the tree (it keeps its place), "
                "then pick again"
                % (names[0], names[1], holder.Label, holder.Label, names[0], names[1], holder.Label,
                   assembly.Label))

    holder_pick = pick1 if joints.same_object(own1, holder) else pick2
    body = context.body_of(getattr(holder_pick, "owner", None)) if holder_pick is not None else None
    whose = ("%s, the component %s belongs to" % (holder.Label, body.Label)) if body is not None else holder.Label
    return ("%s sits inside %s, and the assembly moves %s as one rigid piece: a joint cannot move %s against it. "
            "Drag %s out of %s onto %s in the tree (it keeps its place), then pick again"
            % (names[0], whose, holder.Label, names[0], names[0], holder.Label, assembly.Label))


def _assembly_of(comp):
    node = comp
    while node is not None:
        if context.is_type(node, context.ASSEMBLY_TYPE):
            return node
        node = context.parent_container(node)
    return None


def _grounded(comp):
    doc = getattr(comp, "Document", None)
    if doc is None or context.find_root(doc) is None:
        return False
    asm = _assembly_of(comp)
    if asm is None:
        return False
    if not any(context.is_type(o, context.JOINT_GROUP_TYPE) for o in asm.Group):
        return False
    try:
        return joints.is_grounded(comp)
    except Exception:
        return False


def _moves(comp, own=None):
    if comp is None:
        return "?"
    text = "%s (grounded, will not move)" % comp.Label if _grounded(comp) else comp.Label
    if own is not None and not joints.same_object(own, comp):
        text += " (%s with it)" % own.Label
    return text


class TypeChoice(SegmentedChoice):
    def currentIndex(self):
        value = self.value()
        return self.values.index(value) if value in self.values else 0

    def setCurrentIndex(self, index):
        if 0 <= index < len(self.values) and self.set_value(self.values[index]):
            self.changed.emit(self.values[index])


JointPicker = TargetPicker


class JointPanel(BasePanel):
    title = "Joint"

    takes_linked_picks = True
    PAUSE_MS = 250
    _live = None
    _said = ""
    _brought = ()

    def __init__(self, ctx, as_built=False):
        self.as_built = as_built
        super().__init__(ctx)
        if as_built:
            self.form.setWindowTitle("As-built Joint")

    def build(self, form):
        self.c1 = self.component_picker("Component 1", self.check_first)
        form.addRow("Component 1", self.c1)
        self.c2 = self.component_picker("Component 2", self.check_second)
        form.addRow("Component 2", self.c2)
        self.kind = TypeChoice(TYPE_OPTIONS)
        form.addRow("Type", self.kind)
        self.angle = quantity_box("deg", 0.0, -360, 360)
        self.ox = quantity_box("mm", 0.0)
        self.oy = quantity_box("mm", 0.0)
        self.oz = quantity_box("mm", 0.0)
        self.flip = QtWidgets.QCheckBox("Flip")
        self.alignment = Section("Joint Alignment", expanded=False)
        self.alignment.add_row("Angle", self.angle)
        self.alignment.add_row("Offset X", self.ox)
        self.alignment.add_row("Offset Y", self.oy)
        self.alignment.add_row("Offset Z", self.oz)
        self.alignment.add_row("", self.flip)
        form.addRow(self.alignment)

        self.alignment.setVisible(not self.as_built)
        self.kind.changed.connect(self.refresh_status)
        self._pause = QtCore.QTimer(self.form)
        self._pause.setSingleShot(True)
        self._pause.timeout.connect(self.show_joint)
        for changed in [box.valueChanged for box in (self.angle, self.ox, self.oy, self.oz)] + [self.flip.toggled]:
            changed.connect(lambda *_: self._pause.start(self.PAUSE_MS))

    def component_picker(self, title, validate):
        field = JointPicker(self, title, validate=validate)
        self.fields.append(field)
        return field

    def _clash(self, pick, other_field, first):
        _comp, error = joint_component(pick)
        if error:
            return error
        other = other_field.first if other_field is not None else None
        if other is None or joint_component(other)[1]:
            return None
        pair = resolve_pair(pick, other) if first else resolve_pair(other, pick)
        if pair.problem and not pair.keep_pick:
            return pair.problem
        return None

    def check_first(self, pick):
        return self._clash(pick, getattr(self, "c2", None), True)

    def check_second(self, pick):
        return self._clash(pick, getattr(self, "c1", None), False)

    def validate(self):
        if not self.c1.items and not self.c2.items:
            return NOTHING_PICKED
        if not self.c1.items:
            return "Pick a face, an edge or a vertex on component 1"
        if not self.c2.items:
            return "Pick a face, an edge or a vertex on component 2"
        return resolve_pair(self.c1.first, self.c2.first).problem

    def selection_changed(self):
        self.refresh_status()

    def refresh_status(self, *args):
        self.refresh_ok()
        self._pause.start(0)
        refused = pick_message(self)
        if refused:
            self.set_status(refused)
            return
        kind = TYPES[self.kind.currentIndex()]
        picked = [f.first for f in (self.c1, self.c2)]
        if picked[0] is None and picked[1] is None:
            self.set_status(NOTHING_PICKED + ".")
            return
        resolved = [None, None]
        if picked[0] is not None and picked[1] is not None:
            pair = resolve_pair(picked[0], picked[1])
            if pair.problem or pair.convert is not None or pair.alone:
                self.set_status(pair.problem or pair.note)
                return
            resolved = [(pair.comp1, pair.own1), (pair.comp2, pair.own2)]
        parts = []
        for i, pick in enumerate(picked):
            if pick is None:
                parts.append("Component %d: nothing selected" % (i + 1))
                continue
            if resolved[i] is not None:
                comp, own = resolved[i]
                error = None
            else:
                comp, error = joint_component(pick)
                own = picked_component(pick) if error is None else None
            if error:
                parts.append("Component %d: %s" % (i + 1, error))
            else:
                parts.append("Component %d: %s moves %s" % (i + 1, target_text(pick), _moves(comp, own)))
        name = "As-built %s" % kind if self.as_built else kind
        more = " %s." % _goes_in(self._brought) if self._brought else ""
        if self.as_built and kind == "Slider":
            more += " It slides along the axis of what is picked for Component 2."
        self.set_status("%s. %s.%s" % (name, "; ".join(parts), more))

    def prefill(self, picks):
        if not self.as_built:
            picks = [p for p in picks if p.element or not (context.is_container(p.owner.getLinkedObject(True))
                                                           or context.is_body(p.owner.getLinkedObject(True)))]
        if len(picks) >= 1:
            self.c1.set_picks(picks[:1])
        if len(picks) >= 2:
            self.c2.set_picks(picks[1:2])
        self.set_active_field(self.c2 if self.c1.items else self.c1)
        self.refresh_status()

    def _wanted(self):
        tx = self.ctx.get("tx") if isinstance(self.ctx, dict) else None
        if tx is None or not tx.open or self.as_built or self.validate():
            return None
        pick1, pick2 = self.c1.first, self.c2.first
        pair = resolve_pair(pick1, pick2)
        where = pick1.root.Document if pair.alone else pair.assembly.Document
        if pair.convert is not None or not any(d is where for d in tx.documents()):
            return None
        stood = [_as_it_stood(p, self._brought) for p in (pick1, pick2)]
        return tuple((p.root.Name, p.path, p.element) for p in stood) + (
            self.kind.currentIndex(), self.ox.hd_value(), self.oy.hd_value(), self.oz.hd_value(), self.angle.hd_value(),
            self.flip.isChecked())

    def show_joint(self):
        if self._finished or self._applying or not self.document_alive():
            return
        wanted = self._wanted()
        if wanted == self._live:
            return
        self._applying = True
        try:
            self._take_back()
            if wanted is not None:
                pick1, pick2 = self.c1.first, self.c2.first
                pair = resolve_pair(pick1, pick2)
                if pair.alone:
                    self._brought = tuple(pair.alone)
                    pair, pick1, pick2 = self._bring_in(pair, pick1, pick2)
                    self.c1.items, self.c2.items = [pick1], [pick2]
                self._said = self._join(pair, pick1, pick2)
                self._live = wanted
        except Exception as exc:
            self._take_back()
            self.set_status("%s. %s" % (exc.message.rstrip("."), exc.hint) if isinstance(exc, HDError) and exc.hint
                            else str(exc), error=True, report=False)
        finally:
            self._applying = False
        self._follow_field()

    def _take_back(self):
        for field in (self.c1, self.c2) if self._brought else ():
            field.items = [_as_it_stood(p, self._brought) for p in field.items]
        self._live, self._said, self._brought = None, "", ()
        self.ctx["tx"].start_over()

    def apply(self):
        if self.c1.first is None or self.c2.first is None:
            raise HDError("Pick a face, edge or vertex on each of two components")
        from hybriddesign.gui import commands
        pick1, pick2 = self.c1.first, self.c2.first
        pair = resolve_pair(pick1, pick2)
        if pair.problem:
            raise HDError(pair.problem, "A joint connects two different components that the assembly can move")
        if self._live is not None and self._live == self._wanted():
            if self._said:
                commands.answer(self._said)
            return
        if self._live is not None:
            self._take_back()
            pick1, pick2 = self.c1.first, self.c2.first
            pair = resolve_pair(pick1, pick2)
        changed = bool(pair.alone or pair.convert is not None)
        doc = pick1.root.Document
        try:
            if pair.alone:
                pair, pick1, pick2 = self._bring_in(pair, pick1, pick2)
            if pair.convert is not None:
                pair, pick1, pick2 = self._convert(pair, pick1, pick2)
            said = self._join(pair, pick1, pick2)
        except Exception:
            tx = self.ctx.get("tx") if isinstance(self.ctx, dict) else None
            if changed and tx is not None:
                tx.abort()
                tx.begin()
            elif changed:
                doc.abortTransaction()
            raise
        if said:
            commands.answer(said)

    def _bring_in(self, pair, pick1, pick2):
        doc = pick1.root.Document
        root = context.find_root(doc)
        if root is None:
            root = context.ensure_root(doc)
        context.bring_in(root, [o for o in pair.alone if context.parent_container(o) is None])
        pick1, pick2 = through_root(pick1, root), through_root(pick2, root)
        again = resolve_pair(pick1, pick2)
        if again.problem or again.alone:
            raise HDError(again.problem or "%s did not go into %s" % (again.alone[0].Label, root.Label), "Nothing was changed")
        return again, pick1, pick2

    def _convert(self, pair, pick1, pick2):
        holder = pair.convert
        sub = subassembly.convert_holder(holder, transaction=False)
        pick1, pick2 = through_sub(pick1, holder, sub), through_sub(pick2, holder, sub)
        pair = resolve_pair(pick1, pick2)
        if pair.problem or pair.convert is not None or not joints.same_object(pair.assembly, sub):
            raise HDError("%s was made a sub-assembly, but the two picks still do not resolve to two of its "
                          "parts: %s" % (holder.Label, pair.problem or "the joint would not live in %s" % sub.Label),
                          "Nothing was changed")
        from hybriddesign import log
        log("joint: %s is a sub-assembly of %s's parts now; %s holds still in it, %s moves"
            % (sub.Label, holder.Label, pair.comp2.Label, pair.comp1.Label))
        return pair, pick1, pick2

    def _join(self, pair, pick1, pick2):
        kind = KINDS[self.kind.currentIndex()]
        r1 = pick1.ref
        r2 = pick2.ref

        from hybriddesign.gui import linked
        l1 = linked.joint_reference(pick1, pair.assembly)
        l2 = linked.joint_reference(pick2, pair.assembly)
        assembly = None
        if l1 is not None:
            assembly, r1 = l1
        if l2 is not None:
            assembly, r2 = (assembly or l2[0]), l2[1]

        where, stays = assembly or pair.assembly, ""
        if not subassembly.grounded_components(where):
            joints.ground(pair.comp2, assembly=where)
            stays = "%s stays where it is: it is grounded, the first joint needs a part that holds still" % pair.comp2.Label
        if self.as_built:
            joints.as_built(kind, r1, r2, assembly=assembly)
            return stays
        made = joints.joint(kind, r1, r2, assembly=assembly,
                            offset=(self.ox.hd_value(), self.oy.hd_value(), self.oz.hd_value()),
                            angle=self.angle.hd_value(), flip=self.flip.isChecked())
        off = joints.apart(joints.assembly_of(made)) or stays
        return "%s made. %s" % (made.Label, off) if off else ""

    def cleanup(self):
        self._pause.stop()

    def reject(self):
        done = super().reject()
        Gui.Selection.clearSelection()
        return done


def _as_it_stood(pick, brought):
    from hybriddesign.gui import selection
    path = pick.path or ""
    for part in brought:
        at = path.find(part.Name + ".")
        if not joints.same_object(pick.root, part) and (at == 0 or at > 0 and path[at - 1] == "."):
            return selection.Pick(part, pick.owner, pick.element, path[at + len(part.Name) + 1:], pick.point)
    return pick


def through_root(pick, root):
    from hybriddesign.gui import selection
    names, node = [], pick.root
    while node is not None and not joints.same_object(node, root):
        names.append(node.Name + ".")
        node = context.parent_container(node)
    if node is None or not names:
        return pick
    return selection.Pick(root, pick.owner, pick.element, "".join(reversed(names)) + (pick.path or ""), pick.point)


def through_sub(pick, holder, sub):
    from hybriddesign.gui import selection
    from hybriddesign.gui.linked import clean_path
    root = getattr(pick, "root", None)
    path = clean_path(getattr(pick, "path", "") or "")
    parts = path.split(".")
    for i in range(len(parts) - 1):
        if parts[i] != holder.Name:
            continue
        try:
            found = root.getSubObject(".".join(parts[:i + 1]) + ".", retType=1)
        except Exception:
            found = None
        if joints.same_object(found, holder):
            new_path = ".".join(parts[:i + 1] + [sub.Name] + parts[i + 1:])
            return selection.Pick(root, pick.owner, pick.element, new_path, pick.point)
    return pick


def open(ctx, as_built=False):
    JointPanel(ctx, as_built=as_built).show()
