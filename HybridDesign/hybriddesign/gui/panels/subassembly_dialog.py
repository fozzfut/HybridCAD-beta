# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""New Sub-assembly and Convert to Sub-assembly: how the two commands run, and the dialog of the second."""
import FreeCAD as App
from PySide import QtWidgets

from hybriddesign import HDError, log, warn
from hybriddesign.ops import context
from hybriddesign.gui import adaptive, reparent, selection


POLICIES = (reparent.RETARGET, reparent.RELEASE, reparent.CANCEL)
CHOICE_TEXT = reparent.CHOICE_TEXT
CANCELLED = reparent.CANCELLED


LABEL_PREFIX = "Assembly"


def ops_module():
    try:
        from hybriddesign.ops import subassembly as ops_subassembly
    except ImportError as exc:
        raise HDError("This build of HybridDesign cannot make sub-assemblies yet",
                      "hybriddesign.ops.subassembly is missing (%s); update the add-on" % exc)
    return ops_subassembly


def ops_function(name):
    fn = getattr(ops_module(), name, None)
    if fn is None:
        raise HDError("This build of HybridDesign cannot make sub-assemblies yet",
                      "hybriddesign.ops.subassembly.%s is missing; update the add-on" % name)
    return fn


def available():
    try:
        ops_function("new_subassembly")
        ops_function("convert_to_subassembly")
        return True
    except HDError:
        return False


def label_prefix():
    return getattr(ops_module(), "LABEL_PREFIX", LABEL_PREFIX)


def default_name(doc):
    try:
        return context.next_label(doc, label_prefix())
    except HDError:
        return context.next_label(doc, LABEL_PREFIX)


def _component_for(pick_or_obj):
    obj = getattr(pick_or_obj, "owner", pick_or_obj)
    moved = reparent._movable(obj)
    if moved is None or context.parent_container(moved) is None:
        return None
    return moved


def picked_components(doc):
    out = []
    for pick in selection.picks(doc):
        comp = _component_for(pick)
        if comp is not None and all(comp is not o for o in out):
            out.append(comp)
    return out


def shared_parent(comps):
    parents = []
    for c in comps:
        p = context.parent_container(c)
        if p is None:
            raise HDError("%s is not inside a component" % c.Label,
                          "Only components of the same assembly can be converted together")
        if all(p is not q for q in parents):
            parents.append(p)
    if len(parents) > 1:
        raise HDError("%s do not sit in the same component (%s)"
                      % (_labels(comps), ", ".join(p.Label for p in parents)),
                      "Select components that are side by side in the tree")
    return parents[0]


def joints_holding(comps):
    out = []
    for c in comps:
        for j in reparent.joints_holding(c):
            if all(j is not k for k in out):
                out.append(j)
    return out


def _labels(objs):
    return ", ".join(o.Label for o in objs)


class ConvertDialog(QtWidgets.QDialog):
    def __init__(self, comps, held, name, parent_label, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Convert to Sub-assembly")
        self.comps = list(comps)
        self.held = list(held)
        form = QtWidgets.QFormLayout(self)
        self.name_field = QtWidgets.QLineEdit(name)
        form.addRow("Name", self.name_field)
        self.list = QtWidgets.QListWidget()
        for c in self.comps:
            self.list.addItem(c.Label)
        adaptive.cap_height(self.list, adaptive.px(110))
        form.addRow("Components", self.list)
        form.addRow("Into", QtWidgets.QLabel(parent_label))
        self.joints_label = QtWidgets.QLabel(self.joints_text())
        self.joints_label.setWordWrap(True)
        form.addRow("Joints", self.joints_label)
        self.grounding_hint = QtWidgets.QLabel(self.grounding_text(parent_label))
        self.grounding_hint.setObjectName("HD_ConvertGroundingHint")
        self.grounding_hint.setWordWrap(True)
        form.addRow("Grounding", self.grounding_hint)
        self.radios = {}
        for choice in POLICIES:
            radio = QtWidgets.QRadioButton(CHOICE_TEXT[choice])
            radio.setToolTip(self.tooltip_for(choice))
            self.radios[choice] = radio
            form.addRow("", radio)
        self.radios[POLICIES[0]].setChecked(True)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def joints_text(self):
        if not self.held:
            return "no joint holds %s" % _labels(self.comps)
        return "%s hold(s) %s" % (_labels(self.held), _labels(self.comps))

    def grounding_text(self, parent_label):
        grounds = [j for j in self.held if getattr(j, "ObjectToGround", None) in self.comps]
        if grounds:
            names = _labels([j.ObjectToGround for j in grounds])
            return ("The existing grounding of %s moves with these components. If it was %s's "
                    "last anchor, that same world anchor is retained on the new sub-assembly. "
                    "No other component is grounded." % (names, parent_label))
        return ("%s stays where it is in the sub-assembly (it is grounded there), the others follow it "
                "by their joints. For another one to stay, use Ground on both afterwards."
                % ops_function("staying")(self.comps).Label)

    def tooltip_for(self, choice):
        if choice == reparent.RETARGET:
            return ("Joints between the moved components move into the sub-assembly; a joint that "
                    "crosses the new boundary is pointed at the sub-assembly itself, which then "
                    "moves as one rigid unit.")
        if choice == reparent.RELEASE:
            return "The joints that cross the new boundary are suppressed: nothing holds the parts any more."
        return "Nothing is created and nothing is moved."

    def chosen_name(self):
        return self.name_field.text().strip() or None

    def choice(self):
        for choice, radio in self.radios.items():
            if radio.isChecked():
                return choice
        return reparent.CANCEL


_answers = []
_test_mode = [False]


def set_test_mode(on=True):
    _test_mode[0] = bool(on)
    clear_answers()
    return _test_mode[0]


def test_mode():
    return _test_mode[0]


def answer_with(choice, name=None):
    if not _test_mode[0]:
        raise HDError("The sub-assembly answer seam is not armed",
                      "subassembly_dialog.set_test_mode(True) arms it; only tests may do that")
    if choice not in POLICIES:
        raise HDError("Unknown choice %r" % (choice,), "One of: %s" % ", ".join(POLICIES))
    _answers.append((name, choice))


def pending_answers():
    return list(_answers)


def clear_answers():
    del _answers[:]


def ask(comps, held, name, parent_label):
    if _test_mode[0] and _answers:
        answer_name, choice = _answers.pop(0)
        return (answer_name if answer_name is not None else name), choice
    import FreeCADGui as Gui
    dlg = ConvertDialog(comps, held, name, parent_label, Gui.getMainWindow())
    if dlg.exec_() != QtWidgets.QDialog.Accepted:
        return None, reparent.CANCEL
    return dlg.chosen_name(), dlg.choice()


def new_subassembly(doc, parent=None, name=None):
    fn = ops_function("new_subassembly")
    sub = fn(doc, parent=parent, name=name)
    try:
        context.set_active_body(None)
    except Exception as exc:
        log("could not clear the active body after %s: %s" % (getattr(sub, "Label", "?"), exc))
    return sub


def convert(comps, name=None, parent=None, joints=reparent.RETARGET):
    fn = ops_function("convert_to_subassembly")
    with reparent._suspended():
        sub = fn(comps, name=name, parent=parent, joints=joints, anchor=True)
    reparent._resync(comps[0].Document if comps else None)
    return sub


def report(sub, comps, held, choice):
    inside = [j for j in held if context.parent_container(j) is sub]
    outside = [j for j in held if context.parent_container(j) is not sub]
    suppressed = [j for j in outside if getattr(j, "Suppressed", False)]
    log("%s now holds %s (%s)" % (sub.Label, _labels(comps), CHOICE_TEXT[choice]))
    if inside:
        log("%s moved into the Joints group of %s" % (_labels(inside), sub.Label))
    retargeted = [j for j in outside if all(j is not k for k in suppressed)]
    if retargeted:
        log("%s now hold(s) %s itself, so everything inside it moves together"
            % (_labels(retargeted), sub.Label))
    App.Console.PrintMessage("[HD] %s now holds %s\n" % (sub.Label, _labels(comps)))
    if suppressed:
        warn("%s stay(s) suppressed: nothing holds %s any more" % (_labels(suppressed), _labels(comps)))


def run_new_subassembly(ctx):
    doc = ctx["doc"]
    sub = new_subassembly(doc)
    selection.replace(doc, sub)
    log("new sub-assembly %s in %s" % (sub.Label, getattr(context.parent_container(sub), "Label", "?")))
    App.Console.PrintMessage("[HD] %s is the active component\n" % sub.Label)
    return sub


def run_convert_to_subassembly(ctx):
    doc = ctx["doc"]
    if not _test_mode[0]:
        clear_answers()
    comps = picked_components(doc)
    if not comps:
        raise HDError("Select the components to move into a sub-assembly",
                      "Select two or more components of the same assembly in the tree")
    parent = shared_parent(comps)
    held = joints_holding(comps)

    name, choice = ask(comps, held, default_name(doc), parent.Label)
    if choice == reparent.CANCEL:
        log("convert to sub-assembly cancelled for %s" % _labels(comps))
        raise HDError(CANCELLED)
    sub = convert(comps, name=name, parent=parent, joints=choice)
    report(sub, comps, held, choice)
    selection.replace(doc, sub)
    return sub
