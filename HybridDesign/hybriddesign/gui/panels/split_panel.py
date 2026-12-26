# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The panel of Split Body."""
import FreeCAD as App
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.ops import context, placed, split
from hybriddesign.gui import linked, preview, selection
from hybriddesign.gui.preview_source import GeometrySource
from hybriddesign.gui.panels.base import BasePanel
from hybriddesign.gui.panels.component_dialog import (add_target_picker, object_text, pick_message,
                                                      resolved_body, target_text)


class FrozenToolPick(selection.Pick):
    __slots__ = ("tool",)

    def __init__(self, pick, tool):
        super().__init__(pick.root, pick.owner, pick.element, pick.path, pick.point)
        self.tool = tool

    def __repr__(self):
        return "FrozenToolPick(%s, %s)" % (getattr(self.owner, "Label", None), self.element)


def _foreign_target(owner, doc):
    if owner.Document is not doc:
        return True
    try:
        return owner.TypeId == "App::Link" and owner.getLinkedObject(True).Document is not doc
    except Exception:
        return False


def tool_ref(pick):
    if isinstance(pick, FrozenToolPick):
        return pick.tool
    owner = pick.owner
    element = pick.element or ""
    if owner.TypeId in split.PLANE_TYPES:
        return owner
    if element.startswith("Face"):
        return (owner, element)
    body = context.body_of(owner)
    return body if body is not None else owner


class SplitPanel(BasePanel):
    title = "Split Body"
    converts_external = True
    icon_name = "HD_SplitBody"
    feature = None

    def build(self, form):
        self.ghost = preview.Ghost()
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(120)
        self._ghost_timer.timeout.connect(self.update_preview)
        self._source = GeometrySource(self.doc, self.ghost, self.schedule_preview)
        self._slice_ms = None
        self._slice_gave_up = False
        self.body = add_target_picker(self, "Body to Split", validate=self.check_body)
        form.addRow("Body to Split", self.body)
        self.tool = add_target_picker(self, "Splitting Tool", kinds=("Face", ""), validate=self.check_tool)
        self.tool.origin, self.tool.containers = "App::Plane", True
        form.addRow("Splitting Tool", self.tool)
        self.extend = QtWidgets.QCheckBox("Extend Splitting Tool")
        self.extend.setToolTip("Continue a face that does not reach across the body until it does")
        self.extend.setChecked(True)
        form.addRow("", self.extend)
        self.extend.toggled.connect(self.extend_changed)

    def extend_changed(self, *args):
        self.refresh_status()
        self.schedule_preview()

    def schedule_preview(self, *args):
        if self._finished or self._applying:
            return
        try:
            self._ghost_timer.start()
        except Exception:
            self.update_preview()

    def _prepared(self):
        body = resolved_body(self.body.first)
        pick = self.tool.first
        if body is None or pick is None:
            return None
        tool = tool_ref(pick)
        extend = self.extend.isChecked()

        frozen = tool.serial if isinstance(tool, split.FrozenTool) else None
        key = (body.Name, tuple(body.Placement.Matrix.A),
               (pick.owner.Document.Name, pick.owner.Name, pick.element, pick.path), frozen, extend,
               self._slice_gave_up)

        def make():
            surface = split.preview_tool(body, tool, extend=extend, feature=self.feature)
            pieces, ms = None, None
            if not self._slice_gave_up:
                found, elapsed = split.preview_pieces(body, tool, extend=extend, feature=self.feature)
                ms = elapsed * 1000.0
                if elapsed > split.SLICE_BUDGET_S:
                    self._slice_gave_up = True
                pieces = found if len(found) > 1 else None
            return surface, pieces, ms

        return self._source.get(key, make)

    def update_preview(self):
        self._ghost_timer.stop()
        if self._applying:
            return
        if self._finished:
            self.ghost.clear()
            return
        try:
            if self.validate():
                self.ghost.clear()
                return
            prepared = self._prepared()
            if prepared is None:
                self.ghost.clear()
                return
            token, (surface, pieces, ms) = prepared
        except Exception as exc:
            App.Console.PrintLog("[HD] split preview skipped: %s\n" % exc)
            self.ghost.clear()
            return
        if ms is not None:
            self._slice_ms = ms
        parts = []
        if surface is not None and not surface.isNull():
            parts.append((token, surface, [App.Placement()], "plane"))
        if pieces:
            for index, piece in enumerate(pieces):
                parts.append(((token, index), piece, [App.Placement()],
                              "new_body" if index else "neutral"))
        if not parts:
            self.ghost.clear()
            return
        self.ghost.show_instances(parts)
        self.refresh_status()

    def cleanup(self):
        try:
            self._ghost_timer.stop()
        except Exception:
            pass
        self._source.close()
        self.ghost.clear(forget=True)

    def check_body(self, pick):
        body = resolved_body(pick)
        if body is None:
            return "%s is not part of a body: pick a body or one of its faces" % pick.owner.Label
        tool = self.tool.first if getattr(self, "tool", None) is not None else None
        if tool is not None and not (tool.element or "") and tool_ref(tool) is body:
            return "%s is already the splitting tool: a body cannot split itself" % object_text(body)
        return None

    def check_tool(self, pick):
        if isinstance(pick, FrozenToolPick):
            return None
        owner = pick.owner
        element = pick.element or ""
        if owner.TypeId in split.PLANE_TYPES or element.startswith("Face"):
            return None
        body = context.body_of(owner)
        solid = context.is_body(owner) or bool(getattr(getattr(owner, "Shape", None), "Solids", None))
        if body is None or not solid:
            return "%s cannot split a body: pick a plane, a face or a body" % owner.Label
        target = resolved_body(self.body.first) if self.body.first is not None else None
        if body is target:
            return "%s cannot split itself: pick another body, a plane or a face" % object_text(body)
        return None

    def validate(self):
        if self.body.first is None:
            return "Select the body to split"
        if resolved_body(self.body.first) is None:
            return "The selection is not part of a body"
        if self.tool.first is None:
            return "Select a splitting tool: a plane, a face or a body"
        return self.broken_base(resolved_body(self.body.first))

    def selection_changed(self):
        self.refresh_status()
        self.schedule_preview()

    def refresh_status(self, *args):
        self.refresh_ok()
        refused = pick_message(self)
        if refused:
            self.set_status(refused)
            return
        if self.validate():
            return
        body = resolved_body(self.body.first)
        text = "Split %s with %s." % (object_text(body), target_text(self.tool.first))
        if (self.tool.first.element or "").startswith("Face"):
            text += (" The face is extended across the body." if self.extend.isChecked()
                     else " The face is used as it is: it has to reach across the body.")
        if isinstance(self.tool.first, FrozenToolPick):
            owner = self.tool.first.owner
            here = owner.Document is self.doc
            text += (" %s is %s: the split uses it where it is now and won't follow later changes "
                     "of %s." % (owner.Label, "seen beside a copy" if here else "in another file",
                                 owner.Label if here else owner.Document.Label))
        text += " Every piece becomes a body."
        if getattr(self, "_slice_gave_up", False):
            text += (" The pieces are not previewed: slicing this body took %.0f ms, over the "
                     "%.0f ms a preview may take, so only the cutting surface is drawn."
                     % (self._slice_ms or 0.0, split.SLICE_BUDGET_S * 1000.0))
        self.set_status(text)

    def prefill(self, picks):
        body_pick = None
        tool_pick = None
        for pick in picks:
            if pick.owner.TypeId in split.PLANE_TYPES:
                tool_pick = tool_pick or pick
            elif body_pick is None and resolved_body(pick) is not None:
                body_pick = pick
            elif tool_pick is None:
                tool_pick = pick
        if body_pick is not None:
            self.body.set_picks([body_pick])
        if tool_pick is not None and body_pick is not None and self._to_freeze(tool_pick):
            tool_pick = self.freeze(tool_pick)
        if tool_pick is not None:
            self.tool.set_picks([tool_pick])
        self.set_active_field(self.tool if self.body.items and not self.tool.items else
                              (self.body if not self.body.items else self.tool))
        self.refresh_status()
        self.schedule_preview()

    def _to_freeze(self, pick):
        return _foreign_target(pick.owner, self.doc) or (bool(self.body.items) and linked.stands_apart(
            pick, list(self.body.items), self.doc, self.view_doc or self.doc))

    def freeze(self, pick):
        import Part
        from hybriddesign.ops import geometry
        owner = pick.owner
        element = pick.element or ""
        try:
            shown = Part.getShape(pick.root, pick.path or "", needSubElement=True, transform=True, noElementMap=True)
        except Exception as exc:
            self.set_status("%s could not be read: %s" % (owner.Label, exc), error=True)
            return None
        if shown is None or shown.isNull():
            self.set_status("%s has no shape to split with" % owner.Label, error=True)
            return None
        root_doc = pick.root.Document

        frame = linked.doc_frame(self.doc, root_doc, list(self.body.items))
        if frame is None:
            self.set_status("%s does not show %s, so %s cannot be placed against it"
                            % (root_doc.Label, self.doc.Label, owner.Label), error=True)
            return None
        if not placed.is_identity(frame):
            shown = shown.copy()
            shown.Placement = frame.inverse().multiply(shown.Placement)
        if owner.TypeId in split.PLANE_TYPES:
            kind = "plane"
        elif element.startswith("Face"):
            kind = "face"
        elif shown.Solids:
            kind = "body"
            body = resolved_body(self.body.first) if self.body.first is not None else None
            try:
                target = owner.getLinkedObject(True) if owner.TypeId == "App::Link" else owner
            except Exception:
                target = owner
            if body is not None and (target is body or context.body_of(target) is body):
                self.set_status("%s is the body to split: a body cannot split itself - pick another body, a plane or "
                                "a face" % object_text(body), error=True)
                return None
            shown = shown.Solids[0] if len(shown.Solids) == 1 else Part.makeCompound(shown.Solids)
        else:
            self.set_status("%s cannot split a body: pick a plane, a face or a body" % owner.Label, error=True)
            return None
        if kind == "plane" and not (shown.Faces and geometry.is_planar(shown.Faces[0])):
            self.set_status("%s is not a flat plane" % owner.Label, error=True)
            return None
        label = "%s%s (%s)" % (owner.Label, (" " + element) if element else "", owner.Document.Label)
        return FrozenToolPick(pick, split.FrozenTool(kind, shown, label))

    def addSelection(self, doc_name, obj_name, sub_name, pnt):
        if (self.active_field is self.tool and not self._finished and not self._applying
                and self.take_foreign_tool()):
            return
        return super().addSelection(doc_name, obj_name, sub_name, pnt)

    def take_foreign_tool(self):
        view = self.view_doc or self.doc
        try:
            picks = [p for p in selection.picks(view) if self._to_freeze(p)]
        except Exception:
            return False
        if not picks:
            return False
        if not self.body.items:
            self.set_status("Pick the body to split first: a tool of another file is placed against it", error=True)
            return True
        frozen = self.freeze(picks[-1])
        if frozen is None:
            return True
        self.tool.items = [frozen]
        self.tool.refresh()
        self.selection_changed()
        return True

    def apply(self):
        missing = self.validate()
        if missing:
            raise HDError(missing)
        body = resolved_body(self.body.first)

        split.split_body(body, tool_ref(self.tool.first), extend=self.extend.isChecked())


def open(ctx):
    SplitPanel(ctx).show()
