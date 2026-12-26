# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The dialog of New Component, plus what the panels share to find their target."""
from PySide import QtCore, QtWidgets

from hybriddesign import warn
from hybriddesign.ops import context, component, review_element
from hybriddesign.gui.panels.base import PickerField

MAX_DEPTH = 20


def resolved_body(pick_or_obj):
    return context.body_of(_object_of(pick_or_obj))


def resolved_component(pick_or_obj):
    return context.component_of(_object_of(pick_or_obj))


def _object_of(pick_or_obj):
    return getattr(pick_or_obj, "owner", pick_or_obj)


def _element_of(pick_or_obj):
    return getattr(pick_or_obj, "element", "") or ""


def container_path(obj):
    node = context.body_of(obj) or obj
    parts = []
    depth = 0
    while node is not None and depth < MAX_DEPTH:
        depth += 1
        if context.is_type(node, context.ASSEMBLY_TYPE) and context.parent_container(node) is None:
            break
        parts.append(node.Label)
        node = context.parent_container(node)
    parts.reverse()
    return parts


def copy_path(pick):
    root, path = getattr(pick, "root", None), review_element.object_path(getattr(pick, "path", "") or "")
    if root is None or not path:
        return None
    try:
        way = root.getSubObjectList(path)
    except Exception:
        return None
    at = next((i for i, o in enumerate(way) if o.TypeId in context.LINK_TYPES), None)
    if at is None:
        return None
    return container_path(way[at]) + [o.Label for o in way[at + 1:] if context.is_container(o) or context.is_body(o)]


def object_text(obj):
    if obj is None:
        return ""
    return " / ".join(container_path(obj)) or obj.Label


def target_text(pick_or_obj):
    obj = _object_of(pick_or_obj)
    if obj is None:
        return "nothing selected"
    if getattr(pick_or_obj, "said", ""):
        return pick_or_obj.said
    element = _element_of(pick_or_obj)
    parts = copy_path(pick_or_obj) or container_path(obj)
    body = context.body_of(obj)
    if not element and body is not None and obj is not body:
        parts.append(obj.Label)
    text = " / ".join(parts) or obj.Label
    return "%s : %s" % (text, element) if element else text


class TargetPicker(PickerField):
    def __init__(self, panel, title, multiple=False, kinds=("Face", "Edge", "Vertex", ""),
                 owner_types=(), validate=None, required=True):
        super().__init__(panel, title, multiple, kinds, owner_types, required)
        self.validate = validate

    def set_picks(self, picks):
        self.panel.hd_pick_message = None
        super().set_picks(picks)

    def add_pick(self, pick, refresh=True):
        norm = self._normalize(pick)
        if norm is None:
            return False

        known = any(p.owner.Name == norm.owner.Name and p.element == norm.element for p in self.items)
        if self.validate is not None and not known:
            message = self.validate(norm)
            if message:
                self.panel.hd_pick_message = message
                self.panel.set_status(message)
                return False

        self.panel.hd_pick_message = None
        return super().add_pick(norm, refresh=refresh)

    def _text(self):
        return ", ".join(target_text(p) for p in self.items)

    @property
    def bodies(self):
        out = []
        for p in self.items:
            b = resolved_body(p)
            if b is not None and all(b is not x for x in out):
                out.append(b)
        return out


def pick_message(panel):
    message = getattr(panel, "hd_pick_message", None)
    panel.hd_pick_message = None
    return message


def add_target_picker(panel, title, multiple=False, kinds=("Face", "Edge", "Vertex", ""),
                      owner_types=(), validate=None, required=True):
    field = TargetPicker(panel, title, multiple, kinds, owner_types, validate, required)
    panel.fields.append(field)
    return field


def from_bodies_text(bodies):
    listed = ", ".join(object_text(b) for b in bodies)
    return "From Bodies (%s)" % (listed if bodies else "nothing selected")


def containers(doc):
    roots = context.all_roots(doc)
    if not roots:
        context.ensure_main_assembly(doc)
    out = []

    def walk(node):
        for o in getattr(node, "Group", []):
            if context.is_container(o):
                out.append(o)
                walk(o)

    for root in context.all_roots(doc):
        out.append(root)
        walk(root)
    return out


def under_test_harness():
    import os
    import sys
    return "-t" in sys.argv or bool(os.environ.get("HD_SMOKE_OUT"))


def exec_guarded(dlg, seconds=None):
    if not under_test_harness():
        return dlg.exec_()
    import os
    try:
        seconds = float(seconds if seconds is not None else os.environ.get("HD_DIALOG_TIMEOUT", 30))
    except (TypeError, ValueError):
        seconds = 30.0
    timer = QtCore.QTimer(dlg)
    timer.setSingleShot(True)

    def give_up():
        warn("%s was left unanswered for %.0f s under the test harness and was rejected; "
             "a GUI test that opens this dialog must drive it (see ModalWatch in "
             "tests/gui/acceptance_gui.py)" % (dlg.windowTitle() or "a dialog", seconds))
        dlg.reject()

    timer.timeout.connect(give_up)
    timer.start(int(seconds * 1000))
    try:
        return dlg.exec_()
    finally:
        timer.stop()


def open(ctx):
    doc = ctx["doc"]
    picks = ctx.get("selection") or []
    bodies = []
    for p in picks:
        b = resolved_body(p)
        if b is not None and all(b is not x for x in bodies):
            bodies.append(b)
    dlg = QtWidgets.QDialog()
    dlg.setWindowTitle("New Component")
    form = QtWidgets.QFormLayout(dlg)
    default_name = context.next_label(doc, "Component")
    name = QtWidgets.QLineEdit(default_name)
    form.addRow("Name", name)

    choices = containers(doc)
    active = context.active_component(doc)
    parent = QtWidgets.QComboBox()
    for c in choices:
        parent.addItem(c.Label, c.Name)
    if active in choices:
        parent.setCurrentIndex(choices.index(active))
    form.addRow("Parent", parent)
    activate = QtWidgets.QCheckBox("Activate")
    activate.setChecked(True)
    form.addRow("", activate)
    from_bodies = QtWidgets.QCheckBox(from_bodies_text(bodies))

    from_bodies.setChecked(False)
    from_bodies.setEnabled(bool(bodies))
    form.addRow("", from_bodies)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    form.addRow(buttons)
    if exec_guarded(dlg) != QtWidgets.QDialog.Accepted:
        ctx["abort"]()
        return None
    target = doc.getObject(parent.currentData()) or choices[0]
    typed = name.text().strip()
    if from_bodies.isChecked() and bodies:
        result = component.new_component(doc, name=typed if typed and typed != default_name else None,
                                         parent=target, from_bodies=bodies,
                                         activate=activate.isChecked())
    else:
        result = component.new_component(doc, name=name.text().strip() or None, parent=target,
                                         activate=activate.isChecked())
    if activate.isChecked():
        from hybriddesign.gui import linked
        linked.keep_active(doc)
    ctx["commit"]()
    return result
