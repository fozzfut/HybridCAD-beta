# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Combine."""
import contextlib

from PySide import QtCore, QtWidgets

import FreeCADGui as Gui

from hybriddesign import HDError
from hybriddesign.ops import context, combine, external, progress
from hybriddesign.gui import linked
from hybriddesign.gui.panels.base import BasePanel, Section, SegmentedChoice
from hybriddesign.gui.panels.component_dialog import add_target_picker, object_text, pick_message


OPERATION_BUTTONS = [
    ("Join", "Join: every tool becomes part of the target body", "Part_Fuse"),
    ("Cut", "Cut: every tool is removed from the target body", "Part_Cut"),
    ("Intersect", "Intersect: only what the target and the tools share is kept", "Part_Common"),
]


def clicked_label(pick):
    owner = getattr(pick, "owner", pick)
    return getattr(owner, "Label", str(owner))


def target_of(pick):
    owner = getattr(pick, "owner", pick)
    try:
        return combine.target_body(owner), None
    except HDError as exc:
        return None, exc.message


def tools_of(pick, target=None):
    owner = getattr(pick, "owner", pick)
    try:
        return combine.tool_bodies([owner], target), None
    except HDError as exc:
        return [], exc.message


def faceted_question(exc):
    names = ", ".join(b.Label for b in exc.tools)

    text = ("%s.\n\nUse an approximate copy of %s made of flat facets instead? The facets stay within %.2f mm of the "
            "real surface, so the cut is not exact. Building it can take half a minute for a detailed part."
            % (exc.message.rstrip("."), names, external.DEFLECTION))
    std = QtWidgets.QMessageBox.StandardButton
    answer = QtWidgets.QMessageBox.question(Gui.getMainWindow(), "Combine", text, std.Yes | std.No, std.Yes)
    return answer == std.Yes


class OperationChoice(SegmentedChoice):
    def currentIndex(self):
        value = self.value()
        return self.values.index(value) if value in self.values else 0

    def setCurrentIndex(self, index):
        if 0 <= index < len(self.values):
            self.set_value(self.values[index])

            self.changed.emit(self.values[index])


class CombinePanel(BasePanel):
    title = "Combine"
    converts_external = True

    def build(self, form):
        self.target = add_target_picker(self, "Target Body", validate=self.check_target)
        form.addRow("Target Body", self.target)
        self.tools = add_target_picker(self, "Tool Bodies", multiple=True, validate=self.check_tool)
        form.addRow("Tool Bodies", self.tools)
        self.operation = OperationChoice(OPERATION_BUTTONS)
        form.addRow("Operation", self.operation)

        self.new_component = QtWidgets.QCheckBox("New Component")
        self.new_component.setToolTip("Put the result into a new component; the target body stays as it is")
        form.addRow("", self.new_component)

        self.options = Section("Tool Options")
        self.keep = QtWidgets.QCheckBox("Keep Tools")
        self.options.add_row("", self.keep)
        form.addRow(self.options)
        self.operation.changed.connect(self.refresh_status)
        self.keep.toggled.connect(self.refresh_status)
        self.new_component.toggled.connect(self.refresh_status)

    def target_body(self):
        return target_of(self.target.first)[0] if self.target.first is not None else None

    def tool_list(self, target=None):
        out = []
        for pick in self.tools.items:
            for b in tools_of(pick, target)[0]:
                if b is not target and all(b is not x for x in out):
                    out.append(b)
        return out

    @staticmethod
    def _no_body(pick):
        return "%s is not part of a body: pick a face, an edge or a body" % clicked_label(pick)

    def check_target(self, pick):
        body, why = target_of(pick)
        if body is None:
            owner = getattr(pick, "owner", None)
            return why if context.is_container(owner) else self._no_body(pick)
        tools = getattr(self, "tools", None)
        picked = [context.body_of(p.owner) for p in tools.items] if tools is not None else []
        if any(b is body for b in picked):
            return "%s is already a tool: Target and Tool must be two different bodies" % object_text(body)
        return None

    def check_tool(self, pick):
        bodies, why = tools_of(pick, self.target_body())
        if not bodies:
            owner = getattr(pick, "owner", None)
            return why if context.is_container(owner) else self._no_body(pick)
        target = self.target_body()
        if target is not None and all(b is target for b in bodies):
            return "Target and Tool both resolve to %s: pick an element of another body" % object_text(target)
        known = self.tool_list()
        if all(any(b is x for x in known) for b in bodies if b is not target):
            return "%s is already in the tool list" % ", ".join(object_text(b) for b in bodies)
        return None

    def validate(self):
        if self.target.first is None:
            return "Select a target body"
        target, why = target_of(self.target.first)
        if target is None:
            return why or "The target selection is not part of a body"
        if not self.tool_list(target):
            return "Select at least one tool body"
        for pick in self.tools.items if self.view_doc is None else ():
            if linked.stands_apart(pick, [self.target.first], self.doc, self.doc):
                return ("%s is seen beside a copy: Combine works where the bodies themselves stand. Pick the originals, or "
                        "use Extrude or Split Body at the copy" % object_text(pick.owner))
        for body in [target] + list(self.tool_list(target)):
            refused = self.broken_base(body) if context.is_body(body) else ""
            if refused:
                return refused
        return ""

    def selection_changed(self):
        self.refresh_status()

    def refresh_status(self, *args):
        missing = self.refresh_ok()
        refused = pick_message(self)
        if refused:
            self.set_status(refused)
            return
        target = self.target_body()
        if target is None:
            self.set_status("Pick the target body: it keeps its name and its history.")
            return
        tools = self.tool_list(target)
        op = self.operation.value()
        if not tools:
            self.set_status("%s into %s. Pick one or more tool bodies." % (op, object_text(target)))
            return
        if missing:
            return
        text = "%s: %s <- %s." % (op, object_text(target), ", ".join(object_text(b) for b in tools))
        foreign = [b for b in tools if context.component_of(b) is not context.component_of(target)]
        if foreign:
            text += (" %s in another component: referenced, not absorbed."
                     % ", ".join(object_text(b) for b in foreign))
        if self.keep.isChecked():
            text += " Keep Tools: every tool stays an independent body (referenced, not absorbed)."
        if self.new_component.isChecked():
            text += (" New Component: the result goes into a new component and %s stays as it is."
                     % object_text(target))
        self.set_status(text)

    def prefill(self, picks):
        from hybriddesign.gui.selection import Pick
        target, tool_picks, seen = None, [], []
        for p in picks:
            owner = p.owner
            body = context.body_of(owner)

            way = linked.body_path(p.root, p.path or "", body) if body is not None and p.root is not None else None
            stored = (Pick(p.root, body, "", way) if way is not None else
                      Pick(body, body, "", "") if body is not None else Pick(owner, owner, "", ""))
            if target is None:
                resolved, _why = target_of(stored)
                if resolved is not None:
                    target = (stored, resolved)
                    continue
            bodies, _why = tools_of(stored)
            if bodies and stored.owner.Name not in seen:
                seen.append(stored.owner.Name)
                tool_picks.append(stored)
        if target is not None:
            self.target.set_picks([target[0]])
            self.tools.set_picks([p for p in tool_picks if tools_of(p, target[1])[0]])
        self.set_active_field(self.tools if target is not None else self.target)
        self.refresh_status()

    def apply(self):
        if self.target.first is None:
            raise HDError("Pick a target body")
        target, why = target_of(self.target.first)
        if target is None:
            raise HDError(why or "The target selection is not part of a body")
        tools = self.tool_list(target)
        if not tools:
            raise HDError("Pick at least one tool body other than %s" % object_text(target))
        options = dict(operation=self.operation.value().lower(), keep_tools=self.keep.isChecked(),
                       new_component=self.new_component.isChecked())
        try:
            with self.working():
                combine.combine(target, tools, **options)
        except external.KernelFailure as exc:
            if not faceted_question(exc):
                raise
            self.show_progress("Building a faceted copy of %s and cutting with it: this can take half a minute"
                               % ", ".join(b.Label for b in exc.tools) if options["operation"] == "cut" else
                               "Building a faceted copy of %s: this can take half a minute"
                               % ", ".join(b.Label for b in exc.tools))
            with self.working():
                combine.combine(target, tools, faceted=exc.tools, **options)

    def show_progress(self, text):
        self.set_status(text)
        try:
            from hybriddesign.gui import status
            status.show("HybridDesign: " + text, 0)
        except Exception:
            pass

        QtCore.QCoreApplication.processEvents(QtCore.QEventLoop.ExcludeUserInputEvents)

    @contextlib.contextmanager
    def working(self):
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            with progress.listening(self.show_progress):
                yield
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
            try:
                from hybriddesign.gui import status
                status.clear_progress()
            except Exception:
                pass


def open(ctx):
    CombinePanel(ctx).show()
