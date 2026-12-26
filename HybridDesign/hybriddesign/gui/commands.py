# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The registry of commands: their names, keys and behaviour on top of FreeCAD's commands and hybriddesign.ops."""
import os
import traceback

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore
from PySide.QtCore import QT_TRANSLATE_NOOP

from hybriddesign import HDError, log, warn, support_methods
from hybriddesign.ops import context, refs, component, joints
from hybriddesign.ops.broken import error_of
from hybriddesign.gui import camera_move, context_gui, origin_show, pick_gate, selection, sketchmode, status, tree_fold

HD_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ICON_DIR = os.path.join(HD_DIR, "Resources", "icons")
_accels = {}
_aliases = {}
_for_edit = set()
PANEL = object()


def icon_for(name):
    from hybriddesign.gui import theme
    for candidate in (name, name.replace("HD_", "HD_Sketch_") if name.startswith("HD_") else name):
        p = os.path.join(ICON_DIR, candidate + ".svg")
        if os.path.exists(p):
            return theme.icon_path(p)
    return theme.icon_path(os.path.join(ICON_DIR, "HybridDesign.svg"))


CANCELLED = "Cancelled"


_stock_dialog_open = False


def note_stock_dialog():
    global _stock_dialog_open
    try:
        _stock_dialog_open = bool(Gui.Control.activeDialog())
    except Exception:
        _stock_dialog_open = False


def clear_stale_selection_state():
    global _stock_dialog_open
    if not _stock_dialog_open:
        return
    try:
        if Gui.Control.activeDialog():
            return
        _stock_dialog_open = False
        Gui.Selection.removeSelectionGate()
        Gui.Selection.setSelectionStyle(Gui.Selection.SelectionStyle.NormalSelection)
        App.Console.PrintLog("[HD] selection state reset after a stock dialog\n")
    except Exception as exc:
        _stock_dialog_open = False
        App.Console.PrintLog("[HD] could not reset the selection state: %s\n" % exc)


def _arm_keys():
    try:
        from hybriddesign.gui import panel_keys
        panel_keys.arm()
    except Exception as exc:
        App.Console.PrintLog("[HD] Enter/Esc keys not armed: %s\n" % exc)


PICKER_KEEPERS = ("Sketcher_ToggleConstruction", "Sketcher_ViewSketch")


def _end_picker_for(target):
    if not target.startswith("Sketcher_") or target in PICKER_KEEPERS:
        return
    try:
        from hybriddesign.gui import panel_keys, sketch_tools
        if panel_keys.disabled():
            return
        if sketch_tools.active_picker() is not None:
            sketch_tools.cancel_picker()
            App.Console.PrintLog("[HD] a waiting picking tool ended: %s starts\n" % target)
    except Exception as exc:
        App.Console.PrintLog("[HD] the picking tool was not ended before %s: %s\n" % (target, exc))


def report_error(exc):
    if isinstance(exc, HDError) and exc.message == CANCELLED:
        App.Console.PrintLog("[HD] command cancelled\n")
        return
    if isinstance(exc, HDError):
        msg = "%s%s" % (exc.message, (". " + exc.hint) if exc.hint else "")
        App.Console.PrintError("[HD] %s\n" % msg)
    else:
        msg = "%s: %s" % (type(exc).__name__, exc)
        App.Console.PrintError("[HD] %s\n%s" % (msg, traceback.format_exc()))
    try:
        status.show("HybridDesign: " + msg, 8000)
    except Exception:
        pass


def report_hint(message, hint=""):
    msg = "%s%s" % (message, (". " + hint) if hint else "")
    App.Console.PrintLog("[HD] %s\n" % msg)
    try:
        status.show("HybridDesign: " + msg, 8000)
    except Exception:
        pass
    return msg


def answer(message):
    App.Console.PrintMessage("[HD] %s\n" % message)
    on_status(message)


def on_status(message):
    try:
        status.show("HybridDesign: " + message, 12000)
    except Exception as exc:
        App.Console.PrintLog("[HD] not shown on the status bar: %s\n" % exc)


SKETCH_COMMAND_PREFIX = "HD_Sketch_"


TASK_BUTTONS_PARENT = "Gui::TaskView::TaskEditControl"


def task_panel_buttons():
    from PySide import QtWidgets
    role = QtWidgets.QDialogButtonBox.ButtonRole
    closing = (role.AcceptRole, role.RejectRole, role.YesRole, role.NoRole, role.DestructiveRole)
    out = []
    for box in Gui.getMainWindow().findChildren(QtWidgets.QDialogButtonBox):
        parent = box.parentWidget()
        if parent is None or parent.metaObject().className() != TASK_BUTTONS_PARENT or not box.isVisible():
            continue
        for button in box.buttons():
            text = button.text().replace("&", "").strip()
            if button.isVisible() and box.buttonRole(button) in closing and text and text not in out:
                out.append(text)
    return out


def panel_open_error():
    try:
        names = task_panel_buttons()
    except Exception as exc:
        App.Console.PrintLog("[HD] the buttons of the open task panel not read: %s\n" % exc)
        names = []
    hint = ("Press %s in the task panel" % " or ".join(names)) if names else "Close it with its own buttons"
    return HDError("Finish the open task panel first", hint)


def close_open_hd_panel():
    try:
        from hybriddesign.gui.panels import base as panels_base
        open_panel = panels_base.active_panel()
        if open_panel is not None:
            open_panel.reject()
    except Exception as exc:
        App.Console.PrintLog("[HD] could not close the open panel: %s\n" % exc)


def finish_sketch_blocked():
    if not Gui.Control.activeDialog() or sketchmode.editing_sketch() is not None:
        return False
    from hybriddesign.gui.panels import base as panels_base
    return panels_base.active_panel() is None


def outside_sketch_hint(name, text):
    if not name.startswith(SKETCH_COMMAND_PREFIX) or sketchmode.editing_sketch() is not None:
        return False
    report_hint("%s works inside a sketch" % text, "Open a sketch, or start one with Create Sketch")
    return True


def _arm_spline_closure(alias):
    from hybriddesign.gui import spline_closure
    return spline_closure.arm_after_spline(alias)


def _disarm_spline_closure(alias):
    from hybriddesign.gui import spline_closure
    return spline_closure.disarm_for_poles(alias)


def _run_close_spline(ctx):
    from hybriddesign.gui import spline_closure
    return spline_closure.run_close_spline(ctx)


class Alias:
    def __init__(self, name, target, text, tooltip="", accel="", index=None, before=None, quiet_when_inactive=False,
                 outside=None, in_dialogs=False, enter=None, ran=None, needs=None):
        self.name = name

        self.enter = enter
        self.ran = ran

        self.needs = needs

        self.in_dialogs = in_dialogs

        self.outside = outside
        self.target = target
        self.text = text
        self.tooltip = tooltip or text
        self.accel = accel
        self.index = index

        self.quiet_when_inactive = quiet_when_inactive

        self.before = before

        self.cmd_type = "ForEdit" if name.startswith(SKETCH_COMMAND_PREFIX) else None

    def GetResources(self):
        resources = {"MenuText": self.text, "ToolTip": self.tooltip + ("  (%s)" % self.target),
                     "Pixmap": icon_for(self.name), "Accel": self.accel}
        if self.cmd_type:
            resources["CmdType"] = self.cmd_type
        return resources

    def IsActive(self):
        return App.ActiveDocument is not None and self.target in Gui.listCommands()

    def Activated(self):
        try:
            if self.outside is not None and sketchmode.editing_sketch() is None:
                self.outside()
                return True
            from hybriddesign.gui import agent_lock, property_step
            if agent_lock.refused(self.name):
                return False
            property_step.finish()

            context_gui.front_document()
            tree_fold.look_now()
            if self._waits_for_background():
                return False
            if self.cmd_type != "ForEdit" and self.name not in VIEW_ONLY_COMMANDS:
                cancel_sketch_gate()

                if not self.in_dialogs:
                    close_open_hd_panel()
                    if Gui.Control.activeDialog():
                        report_error(panel_open_error())
                        return False
                    if self.enter is None:
                        from hybriddesign.gui import assembly_tools
                        assembly_tools.step_out()
            clear_stale_selection_state()
            from hybriddesign.gui import linked
            if self.name in linked.STOCK_BODY_ALIASES:
                linked.prepare_stock(App.ActiveDocument)
            if self.enter is not None:
                self.enter(self)
            target = Gui.Command.get(self.target)
            if target is not None and not target.isActive():
                if self.enter is not None:
                    self.ran(self)
                if outside_sketch_hint(self.name, self.text):
                    return False
                if self.quiet_when_inactive:
                    report_hint("%s is not available right now" % self.text, "Select something first")
                    return False

                if self.needs is not None:
                    report_error(HDError(*self.needs))
                    return False
                report_error(HDError("%s is not available right now" % self.text,
                                     "%s needs a different selection or an active assembly" % self.target))
                return False
            if self.name in linked.STOCK_BODY_ALIASES and self.name != "HD_JointOrigin":
                from hybriddesign.ops import broken
                view = Gui.ActiveDocument
                body = linked.active_body(view)[0] if view is not None else None
                if body is not None:
                    broken.require(body, self.text)
            if self.before is not None and not self.before(self):
                return False
            try:
                _end_picker_for(self.target)
                if self.index is None:
                    Gui.runCommand(self.target)
                else:
                    if not target.getAction():
                        raise HDError("%s cannot open: its native command action is missing" % self.text,
                                      "Reactivate HybridDesign to initialize the native command")
                    Gui.runCommand(self.target, self.index)
            finally:
                from hybriddesign.gui import occurrence_only
                occurrence_only.stock_ran()
                if self.ran is not None:
                    self.ran(self)
            note_stock_dialog()
            _arm_keys()
            return True
        except Exception as exc:
            report_error(exc)
        return False

    def _waits_for_background(self):
        if self.cmd_type == "ForEdit":
            return False
        try:
            from hybriddesign.gui import background
            m = background.manager()
            doc = App.ActiveDocument
            if doc is None or not m.busy_document(doc.Name):
                return False
            m.wait_for(None, lambda n=self.name: Gui.runCommand(n, 0),
                       "%s waits until %s is finished (exact geometry)" % (self.text, m.job.title))
            return True
        except Exception:
            return False


CONSTRUCTION_TIP = ("Construction geometry: curves to build on that are never a contour - no region of them is ever "
                    "extruded. With curves selected it converts them; with nothing selected the next curve you draw "
                    "is construction, and this button stays pressed until you switch it off.")


class ConstructionAlias(Alias):
    def GetResources(self):
        resources = super().GetResources()
        resources["Checkable"] = True
        return resources

    entries = 0

    def Activated(self, checked=None):
        try:
            from hybriddesign.gui import construction_mode
        except Exception:
            return super().Activated()
        ConstructionAlias.entries += 1
        converting = construction_mode.geometry_selected()
        ran = super().Activated()
        if ran:
            construction_mode.after_toggle(converting)
        else:
            construction_mode.sync()
        return ran


KEEP_ASSEMBLY_EDIT = ("HD_Interference", "HD_CenterOfMass", "HD_EdgeTolerance", "HD_Solve", "HD_ComputeAll")
VIEW_ONLY_COMMANDS = ("HD_TreeShowAllFiles", "HD_Section", "HD_SectionAnalysis", "HD_Home", "HD_LevelHorizon", "HD_RestoreDisplayQuality",
                      "HD_ToggleGrid", "HD_ToggleRealistic", "HD_ToggleDynamicDisplay", "HD_ExactGeometry")


def _body_links(command_name):
    try:
        from hybriddesign.gui import linked
        return bool(linked.works_in_part_file(command_name))
    except Exception:
        return False


def target_picks(command_name, picks):
    picks = list(picks or [])
    if command_name in BY_FACES:
        return [p for p in picks if not str(p.element).startswith(("Edge", "Vertex"))
                or p.owner.TypeId == "Sketcher::SketchObject"]
    if command_name != "HD_SplitBody":
        return picks
    for pick in picks:
        if pick.owner.TypeId not in PLANE_TYPES:
            return [pick]
    return []


BY_FACES = ("HD_Extrude", "HD_Revolve", "HD_Hole", "HD_Shell", "HD_Draft", "HD_DeleteFace")


IN_THE_ACTIVE_PART = ("HD_CreateSketch", "HD_OffsetPlane", "HD_PlaneAtAngle", "HD_Midplane", "HD_TangentPlane",
                      "HD_ThreePointPlane", "HD_AxisCylinder", "HD_AxisEdge", "HD_AxisTwoPoints", "HD_PointVertex",
                      "HD_PointCenter")


class Composite:
    def __init__(self, name, text, runner, tooltip="", accel="", needs_doc=True, transaction=True, finish_sketch=False,
                 cmd_type=None):
        self.name = name
        self.text = text
        self.runner = runner
        self.tooltip = tooltip or text
        self.accel = accel
        self.needs_doc = needs_doc
        self.transaction = transaction
        self.finish_sketch = finish_sketch

        self.cmd_type = cmd_type

    def GetResources(self):
        resources = {"MenuText": self.text, "ToolTip": self.tooltip, "Pixmap": icon_for(self.name), "Accel": self.accel}
        if self.cmd_type:
            resources["CmdType"] = self.cmd_type
        elif self.finish_sketch:
            resources["CmdType"] = "ForEdit"
        return resources

    def IsActive(self):
        if not ((App.ActiveDocument is not None) or not self.needs_doc):
            return False
        if self.finish_sketch and self.cmd_type is None:
            return not finish_sketch_blocked()
        return True

    def Activated(self):
        from hybriddesign.gui import responsiveness, agent_lock, property_step
        if agent_lock.refused(self.name):
            return False
        property_step.finish()
        try:
            from hybriddesign.gui import agent_tools
            agent_tools.close_orphans()
        except Exception as exc:
            App.Console.PrintLog("[HD] agent steps left open not checked: %s\n" % exc)
        t0, since = responsiveness.now(), responsiveness.marks()
        from hybriddesign.gui import stall_watch
        key = stall_watch.begin(self.name)
        try:
            return self._activated()
        finally:
            stall_watch.end(key)
            try:
                phase = "open" if Gui.Control.activeDialog() else "run"
            except Exception:
                phase = "run"
            responsiveness.until_idle(self.name, phase, t0, since)

    def _waits_for_background(self, work_doc, view_doc):
        if self.name in VIEW_ONLY_COMMANDS or self.cmd_type == "ForEdit":
            return False
        try:
            from hybriddesign.gui import background
            m = background.manager()
            if not m.running():
                return False
            names = set(d.Name for d in (work_doc, view_doc) if d is not None)
            if not any(m.busy_document(n) for n in names):
                return False
            m.wait_for(None, lambda n=self.name: Gui.runCommand(n, 0),
                       "%s waits until %s is finished (exact geometry)" % (self.text, m.job.title))
            return True
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: background check failed (%s)\n" % (self.name, exc))
            return False

    def _activated(self):
        context_gui.front_document()
        tree_fold.look_now()

        if outside_sketch_hint(self.name, self.text):
            return

        if self.name not in VIEW_ONLY_COMMANDS:
            cancel_sketch_gate()
        close_open_hd_panel()
        try:
            from hybriddesign.gui import background, undo_gate
            if undo_gate.finishing() and not background.running():
                report_hint("%s is still finishing" % undo_gate.finishing(), "Try again in a moment")
                return
        except Exception:
            pass
        in_sketch = sketchmode.editing_sketch() is not None
        if Gui.Control.activeDialog():
            allowed = in_sketch and (self.finish_sketch or self.cmd_type == "ForEdit")
            if not allowed:
                report_error(panel_open_error())
                return
        elif self.cmd_type != "ForEdit" and self.name not in VIEW_ONLY_COMMANDS + KEEP_ASSEMBLY_EDIT:
            from hybriddesign.gui import assembly_tools
            assembly_tools.step_out()
        clear_stale_selection_state()
        doc = context_gui.ensure_document()

        picks = selection.picks(doc, body_links=_body_links(self.name))
        if in_sketch and self.cmd_type == "ForEdit":
            kept = _selection_paths()
            Gui.runCommand("Sketcher_StopOperation")
            _restore_selection(kept)
        sketch = None
        if self.finish_sketch and in_sketch:
            frozen = selection.signatures(picks)
            sketch = sketchmode.finish_sketch()
            picks, lost = selection.refreshed(frozen)
            if lost:
                App.Console.PrintLog("[HD] %s: %d pick(s) did not survive finishing the sketch\n"
                                     % (self.name, lost))

        work_doc = doc
        adopts_part_file = False
        occurrence = occurrence_refusal = active_part = early = None
        try:
            from hybriddesign.gui import external_picks, linked
            editing = sketchmode.editing_sketch()
            if editing is not None and editing.Document is not doc and self.cmd_type == "ForEdit":
                work_doc = editing.Document
            elif self.name in IN_THE_ACTIVE_PART and any(p.owner.Document is not doc for p in picks) \
                    and linked.users_own(Gui.getDocument(doc.Name)) is not None:
                pass
            elif self.name in IN_THE_ACTIVE_PART \
                    and linked.users_part(doc, picks, self.name != "HD_CreateSketch") is not None:
                construct = self.name != "HD_CreateSketch"
                part = linked.users_part(doc, picks, construct)
                if linked.partial_files(part.owner.Document, doc, [part]):
                    picks = linked.load_fully(part.owner.Document, doc, [part])
                    part = linked.users_part(doc, picks, construct)
                    if part is None:
                        raise HDError("The active part's file was loaded fully just now", "Click the face once more")
                work_doc = part.owner.Document
                from hybriddesign.gui import occurrence_only
                occurrence, refusal = occurrence_only.command_place([part], work_doc, doc)
                if refusal is not None:
                    raise refusal
            elif linked.works_in_part_file(self.name):
                scope = list(picks) + ([selection.Pick(sketch, sketch, "", "")] if sketch is not None else [])
                work_doc = linked.operation_document(target_picks(self.name, scope), doc) or doc

                from hybriddesign.gui import occurrence_only
                first = occurrence_only.copy_first(self.name, self.text, target_picks(self.name, picks), work_doc, doc)
                if first is not None:
                    early, work_doc = first
                    picks = selection.through_body_links(selection.picks(doc))
                elif work_doc is not doc and linked.partial_files(work_doc, doc, target_picks(self.name, scope)):
                    picks = selection.through_body_links(linked.load_fully(work_doc, doc, picks))

                    work_doc = linked.operation_document(target_picks(self.name, picks), doc) or doc
                linked.activate_for_picks(Gui.getDocument(doc.Name), target_picks(self.name, picks))

                adopts_part_file = work_doc is doc

                if early is None:
                    occurrence, occurrence_refusal = occurrence_only.command_place(target_picks(self.name, picks),
                                                                                   work_doc, doc)
                if occurrence_refusal is not None and self.name not in occurrence_only.AT_OK:
                    raise occurrence_refusal
            elif self.name in linked.COMPONENT_COMMANDS:
                from hybriddesign.gui import occurrence_only
                active_part = linked.active_component_pick(doc)
                if active_part is not None:
                    work_doc = active_part.owner.Document
                    occurrence, refusal = occurrence_only.command_place([active_part], work_doc, doc)
                    if refusal is not None:
                        raise refusal
        except Exception as exc:
            if early is not None:
                early.abort()
            report_error(exc)
            return
        if self._waits_for_background(work_doc, doc):
            return
        ctx = context_gui.current(doc) or {"doc": doc}
        ctx["command"] = self.name
        ctx["selection"] = picks
        ctx["sketch"] = sketch
        ctx["adopts_part_file"] = adopts_part_file

        ctx["body"] = linked.work_body(work_doc, ctx.get("body"))
        ctx["component"] = active_part.owner if active_part is not None else linked.work_body(work_doc,
                                                                                             ctx.get("component"))
        ctx["active_part"] = active_part
        if work_doc is not doc:
            ctx["doc"] = work_doc
            ctx["view_doc"] = doc

        tx = early or context_gui.Transaction(work_doc, "HD " + self.text, view_doc=doc if work_doc is not doc else None)
        tx.occurrence = occurrence
        ctx["occurrence"] = occurrence
        ctx["occurrence_refusal"] = occurrence_refusal
        if self.transaction and early is None:
            tx.begin()
        ctx["tx"] = tx
        ctx["commit"] = tx.commit
        ctx["abort"] = tx.abort
        try:
            from hybriddesign.gui import external_picks

            before_conversion = len(doc.Objects) if self.name == "HD_PressPull" else None
            ctx["selection"] = external_picks.for_command(self.name, doc, picks)
            ctx["converted_external"] = (before_conversion is not None and len(doc.Objects) > before_conversion)
            from hybriddesign import kernel_gate
            with kernel_gate.operation():
                result = self.runner(ctx)
        except Exception as exc:
            tx.abort()
            report_error(exc)
            return
        if result is not PANEL and self.transaction:
            tx.commit()
        if result is PANEL:
            _arm_keys()


class Indicator:
    def __init__(self, name):
        from hybriddesign.gui import exact_indicator
        self._impl = exact_indicator.Indicator()
        self.name = name
        self.text = exact_indicator.UP_TO_DATE
        self.accel = ""

    def GetResources(self):
        return self._impl.GetResources()

    def IsActive(self):
        return True

    def Activated(self):
        return self._impl.Activated()


class Toggle:
    def __init__(self, name, text, getter, setter, tooltip=""):
        self.name = name
        self.text = text
        self.getter = getter
        self.setter = setter
        self.tooltip = tooltip or text
        self.accel = ""

    def GetResources(self):
        try:
            checked = bool(self.getter())
        except Exception:
            checked = False
        return {"MenuText": self.text, "ToolTip": self.tooltip, "Pixmap": icon_for(self.name), "Accel": self.accel,
                "Checkable": checked}

    def IsActive(self):
        return True

    def Activated(self, checked=None):
        try:
            state = (not self.getter()) if checked is None else bool(checked)
            if state != bool(self.getter()):
                self.setter(state)
        except Exception as exc:
            report_error(exc)


class Utility:
    def __init__(self, name, text, runner, tooltip="", accel="", needs_doc=False):
        self.name = name
        self.text = text
        self.runner = runner
        self.tooltip = tooltip or text
        self.accel = accel
        self.needs_doc = needs_doc
        self.cmd_type = "ForEdit|NoTransaction"

    def GetResources(self):
        return {"MenuText": self.text, "ToolTip": self.tooltip, "Pixmap": icon_for(self.name), "Accel": self.accel,
                "CmdType": self.cmd_type}

    def IsActive(self):
        return App.ActiveDocument is not None if self.needs_doc else True

    def Activated(self):
        try:
            self.runner()
        except Exception as exc:
            report_error(exc)


def _agent_setup():
    from hybriddesign.gui import agent_setup
    agent_setup.run()


def _review_parts():
    from hybriddesign.gui import review_task
    review_task.review_parts()


def _review_run():
    from hybriddesign.gui import review
    review.run_review()


def _copy_part():
    from hybriddesign.gui import part_copies
    part_copies.copy()


def _paste_part():
    from hybriddesign.gui import part_copies
    part_copies.paste()


def _command_search():
    try:
        edit = Gui.ActiveDocument.getInEdit() if Gui.ActiveDocument is not None else None
        obj = getattr(edit, "Object", None)
        if obj is not None and obj.TypeId == "Sketcher::SketchObject":
            Gui.runCommand("Sketcher_ConstrainSymmetric", 0)
            return
    except Exception:
        pass
    from hybriddesign.gui import command_search
    command_search.open_box()


def _configurations():
    from hybriddesign.gui import configurations_dialog
    configurations_dialog.run()


def _bom():
    from hybriddesign.gui import bom_dialog
    bom_dialog.run()


def _new_drawing():
    from hybriddesign.gui import drawdocs
    drawdocs.new_drawing()


def _update_drawing():
    from hybriddesign.gui import drawdocs
    drawdocs.update_drawing()


def _sheet_roughness():
    from hybriddesign.gui import drawdocs
    drawdocs.tool("rough")


def _sheet_note():
    from hybriddesign.gui import drawdocs
    drawdocs.tool("note")


def _sheet_by_hand(what):
    def run():
        from hybriddesign.gui import drawdocs
        drawdocs.by_hand(what)
    return run


def _drawing_as_pdf():
    from hybriddesign.gui import drawdocs
    drawdocs.save_as("PDF")


def _drawing_as_dxf():
    from hybriddesign.gui import drawdocs
    drawdocs.save_as("DXF")


def _review_list():
    from hybriddesign.gui import review
    review.run_list()


def _agent_access_enabled():
    from hybriddesign.gui import agent_server
    return agent_server.running()


def _agent_access_set(on):
    from hybriddesign.gui import agent_server
    return agent_server.set_enabled(on)


def _review_markers_enabled():
    from hybriddesign.gui import review
    return review.markers_enabled()


def _review_markers_set(on):
    from hybriddesign.gui import review
    return review.set_markers_enabled(on)


def _follow_enabled():
    from hybriddesign.ops import sketch
    return sketch.follow_other_files()


def _follow_set(on):
    from hybriddesign.ops import sketch
    sketch.set_follow_other_files(on)
    answer("Create Sketch on a part of another file: the sketch %s" % (
        "follows the shape of that part from now on" if on else "takes a copy of the face, as before"))


def _grid_enabled():
    from hybriddesign.gui import grid
    return grid.enabled()


def _grid_set(on):
    from hybriddesign.gui import grid
    return grid.set_enabled(on)


_native_group_targets = set()


def native_group_targets():
    return sorted(_native_group_targets)


def _realistic_enabled():
    from hybriddesign.gui import realistic
    return realistic.active() if realistic.installed() else realistic.enabled()


def _realistic_set(on):
    from hybriddesign.gui import realistic
    return realistic.set_enabled(on)


def _dynamic_display_enabled():
    from hybriddesign.gui import view_lod
    return view_lod.enabled()


def _dynamic_display_set(on):
    from hybriddesign.gui import view_lod
    return view_lod.set_enabled(on)


def register(cmd):
    Gui.addCommand(cmd.name, cmd)
    _accels[cmd.name] = cmd.accel
    if isinstance(cmd, Alias):
        _aliases[cmd.name] = cmd.target
        if cmd.index is not None:
            _native_group_targets.add(cmd.target)
    if "ForEdit" in _resource_cmd_type(cmd):
        _for_edit.add(cmd.name)
    return cmd.name


def _resource_cmd_type(cmd):
    try:
        return str((cmd.GetResources() or {}).get("CmdType") or "")
    except Exception:
        return str(getattr(cmd, "cmd_type", None) or "")


def accelerators():
    return dict(_accels)


STOCK_TAKES_OVER = {"HD_Home": "Std_ViewHome"}


_yielded = []


def stock_takeovers(listed):
    listed = set(listed)
    return [hd for hd, stock in STOCK_TAKES_OVER.items() if stock in listed]


def yielded():
    return list(_yielded)


def _step_back(names):
    gone = set(names)
    _yielded[:] = [n for n in STOCK_TAKES_OVER if n in gone]
    if not gone:
        return
    for _title, names_ in TOOLBARS:
        names_[:] = [n for n in names_ if n not in gone]
    for _tab, panels in RIBBON:
        for _panel, promoted, overflow in panels:
            promoted[:] = [n for n in promoted if n not in gone]
            overflow[:] = [n for n in overflow if n not in gone]


def for_edit():
    return set(_for_edit)


def aliases():
    return dict(_aliases)


def _panel(module_name, **kwargs):
    def run(ctx):
        import importlib
        mod = importlib.import_module("hybriddesign.gui.panels." + module_name)
        mod.open(ctx, **kwargs)
        return PANEL
    return run


def run_new_component(ctx):
    from hybriddesign.gui.panels import component_dialog
    component_dialog.open(ctx)
    return PANEL


def run_transform_to_component(ctx):
    from hybriddesign.gui.panels import component_dialog
    doc = ctx["doc"]
    if ctx.get("view_doc") is not None:
        raise HDError("This part is a component of %s already: a link to the file %s"
                      % (ctx["view_doc"].Label, doc.Label),
                      "Open %s to change its own structure" % doc.Label)
    bodies = []
    for pick in (ctx.get("selection") or []):
        body = component_dialog.resolved_body(pick)
        if body is not None and all(body is not b for b in bodies):
            bodies.append(body)
    if not bodies:
        raise HDError("Select a body to turn into a component",
                      "Pick it in the tree, or click a face of it")
    made = [component.transform_to_component(b) for b in bodies]
    selection.replace(doc, made[-1])

    holder = context.parent_container(made[-1])
    report_hint("%s is now a component of %s"
                % (", ".join(p.Label for p in made),
                   holder.Label if holder is not None else "the assembly"),
                rigid_holder_hint(made[-1]))
    return made


def run_save_to_file(ctx):
    from PySide import QtWidgets
    from hybriddesign.ops import to_file
    doc = ctx["doc"]
    if ctx.get("view_doc") is not None:
        raise HDError("%s is in a file of its own already: %s" % (doc.Label, doc.FileName or doc.Label),
                      "Open it with Open Original to change it")
    obj = None
    for pick in (ctx.get("selection") or []):
        owner = getattr(pick, "owner", pick)
        if owner is not None:
            obj = owner
            break
    if obj is None:
        raise HDError("Select a component or a body to save to a file of its own",
                      "Pick it in the tree, or click a face of it")
    suggested = to_file.default_path(obj)
    to_file.check(obj, suggested)
    top, _ = to_file.target_of(obj)
    path, _ = QtWidgets.QFileDialog.getSaveFileName(
        Gui.getMainWindow(), "Save %s to a file of its own" % top.Label, suggested, "FreeCAD (*.FCStd)",
        options=QtWidgets.QFileDialog.DontConfirmOverwrite)
    if not path:
        raise HDError(CANCELLED)
    link = to_file.save(obj, path)
    selection.replace(doc, link)
    report_hint("%s is in its own file %s now; the design links it" % (link.Label, os.path.basename(path)),
                "Open Original opens the file to change it")
    return link


def rigid_holder_hint(comp):
    holder = context.parent_container(comp)
    if holder is None or context.is_assembly(holder) or not context.is_container(holder):
        return ""
    outer = holder
    while outer is not None and not context.is_assembly(outer):
        outer = context.parent_container(outer)
    if outer is None:
        return ""
    return ("A joint moves %s as one piece, %s included: to joint %s to the parts beside it, drag it out of %s "
            "onto %s in the tree (it keeps its place)" % (holder.Label, comp.Label, comp.Label, holder.Label,
                                                          outer.Label))


def run_new_body(ctx):
    place = ctx.get("active_part")
    from hybriddesign.gui import linked
    if place is None:
        body = component.new_body(ctx["doc"])
        linked.keep_active(ctx["doc"])
        selection.replace(ctx["doc"], body)
        return
    body = component.new_body(ctx["doc"], parent=place.owner)
    path = "%s%s." % (place.path, body.Name)
    linked.activate(Gui.getDocument(ctx["view_doc"].Name), body, place.root, path)
    selection.replace(ctx["view_doc"], place.root, path)


def _hide_reference(binder):
    if binder is None:
        return
    try:
        binder.Visibility = False
        if binder.ViewObject is not None:
            binder.ViewObject.Visibility = False
    except Exception as exc:
        App.Console.PrintLog("[HD] could not hide %s: %s\n" % (getattr(binder, "Name", binder), exc))


PLANE_TYPES = refs.PLANE_TYPES


EDIT_TRANSFORM_TOL = 1e-9


def _edit_path(sketch):
    chain = []
    node = sketch
    while True:
        parent = context.parent_container(node)
        if parent is None:
            break
        chain.append(node.Name)
        node = parent
    return node, "".join(n + "." for n in reversed(chain))


def _sketch_world(gdoc, sketch):
    from hybriddesign.gui import linked
    target = linked.edit_target(gdoc, sketch)
    if target is not None:
        return linked.placement_matrix(*target)
    from hybriddesign.ops import geometry
    return geometry.global_placement(sketch).toMatrix()


def _edit_transform_error(gdoc, sketch):
    try:
        if gdoc.getInEdit() is None:
            return 0.0
        got = gdoc.EditingTransform.A
    except Exception:
        return 0.0
    want = _sketch_world(gdoc, sketch).A
    return max(abs(a - b) for a, b in zip(got, want))


def _edit_sketch(doc, sketch, body):
    from hybriddesign.gui import linked
    gdoc = linked.view_document_of(sketch.Document)
    view = _animated_view(gdoc)
    before = camera_move.pose(view) if view is not None else None
    if view is not None:
        view.setAnimationEnabled(False)
    try:
        _open_sketch_edit(gdoc, sketch, body)
    finally:
        if view is not None:
            view.setAnimationEnabled(True)
    error = _edit_transform_error(gdoc, sketch)
    if error > EDIT_TRANSFORM_TOL:
        try:
            gdoc.EditingTransform = _sketch_world(gdoc, sketch)
            log("the sketch editor opened %.6f mm away from %s; the transform was put back"
                % (error, sketch.Label))
        except Exception as exc:
            warn("%s is edited %.3f mm away from where it stands: %s" % (sketch.Label, error, exc))
    return view is not None and _turn_to_sketch(view, before, gdoc, sketch)


def _editor_zooms():
    try:
        major, minor = int(App.Version()[0]), int(App.Version()[1])
    except Exception:
        return True
    return (major, minor) >= (1, 2)


def _animated_view(gdoc):
    if not _editor_zooms():
        return None
    try:
        view = gdoc.ActiveView
        if view is not None and hasattr(view, "setAnimationEnabled") and view.isAnimationEnabled():
            return view
    except Exception:
        pass
    return None


def _turn_to_sketch(view, before, gdoc=None, sketch=None):
    after = camera_move.pose(view)
    if before is None or after is None:
        return False
    if max(abs(a - b) for a, b in zip(before[0] + before[1], after[0] + after[1])) < 1e-9 \
            and abs(before[2] - after[2]) < 1e-9 and (before[3] or 0.0) == (after[3] or 0.0):
        return False
    try:
        camera_move.put(view.getCameraNode(), before)
        _start_turn_later(view, before, after, gdoc, sketch)
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] the turn to the sketch was not animated: %s\n" % exc)
        return False


TURN_DELAY_PREF = "SketchTurnDelayMs"
TURN_DELAY_MS = 500
_turns = [0]


def _turn_delay_ms():
    try:
        from hybriddesign.gui import workbench as wb
        return max(0, int(App.ParamGet(wb.PREF).GetInt(TURN_DELAY_PREF, TURN_DELAY_MS)))
    except Exception:
        return TURN_DELAY_MS


def _same_edit(gdoc, sketch):
    if gdoc is None or sketch is None:
        return True
    try:
        inedit = gdoc.getInEdit()
        obj = inedit.Object if inedit is not None else None
        return obj is not None and (obj.Document.Name, obj.Name) == (sketch.Document.Name, sketch.Name)
    except Exception:
        return False


def _start_turn_later(view, start, end, gdoc=None, sketch=None):
    from PySide import QtCore
    _turns[0] += 1
    token = _turns[0]

    def go():
        try:
            why = None
            if token != _turns[0]:
                why = "a newer sketch edit turns the view"
            elif not _same_edit(gdoc, sketch):
                why = "the sketch is no longer edited"
            elif not camera_move.stands_at(view, start):
                why = "the camera was moved during the pause"
            if why is not None:
                App.Console.PrintLog("[HD] the turn to the sketch was not started: %s\n" % why)
                return
            from hybriddesign.gui import region_hover
            region_hover.hold(camera_move.duration_ms() + 50)
            camera_move.play(view, start, end)
        except Exception as exc:
            App.Console.PrintLog("[HD] the turn to the sketch was not animated: %s\n" % exc)

    delay = _turn_delay_ms()
    QtCore.QTimer.singleShot(0, lambda: QtCore.QTimer.singleShot(delay, go))


def _open_sketch_edit(gdoc, sketch, body):
    opened = False
    try:
        found = gdoc.ActiveView.getActiveObject("pdbody", False)
        if found and found[0] is body and found[1] is not None:
            gdoc.setEdit(found[1], 0, "%s%s." % (found[2], sketch.Name))
            opened = True
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch edit through the active body: %s\n" % exc)
    if not opened:
        top, path = _edit_path(sketch)
        if top is not sketch:
            try:
                opened = bool(gdoc.setEdit(top, 0, path))
            except Exception as exc:
                App.Console.PrintLog("[HD] sketch edit through %s / %s: %s\n" % (top.Name, path, exc))
    if not opened and sketch.Document is not gdoc.Document:
        raise HDError("%s could not be opened for editing in %s" % (sketch.Label, gdoc.Document.Label),
                      "Double-click %s in the tree to edit it" % sketch.Label)
    if not opened:
        gdoc.setEdit(sketch.Name)


def _hold(*objs):
    return [(o, getattr(o, "Name", None) if o is not None else None) for o in objs]


def _followed(doc, held):
    from hybriddesign.gui import occurrence_only
    copy = occurrence_only.moved_to(doc)
    if copy is None:
        return (doc,) + tuple(o for o, _name in held)
    return (copy,) + tuple(copy.getObject(name) if name else None for _o, name in held)


def _sketch_on_face(doc, body, face, commit, view_doc=None):
    from hybriddesign.gui import linked
    from hybriddesign.ops import sketch as sketch_ops
    other_file = face.owner.Document is not doc
    ref = face.ref
    follows = why_a_copy = ""
    if other_file:
        place = linked.into_file(view_doc, doc)
        binder = None
        if sketch_ops.follow_other_files():
            try:
                binder, names = refs.followed(body, face.root, face.path, place)
                follows = True
            except HDError as exc:
                why_a_copy = " (%s)" % exc
        if binder is None:
            binder, names = refs.as_shown(body, face.root, [face.path], place)
        ref = binder, names[0]
    sk = sketch_ops.create_sketch(ref, body=body)
    sk.Label = sk.Name
    link = sk.AttachmentSupport[0][0]
    binder = link if refs.is_auto_binder(link) else None
    if sketch_ops.project_face_edges_enabled():
        try:
            sketch_ops.project_attached_face(sk, defining=sketch_ops.FACE_EDGES_DEFINING)
        except Exception as exc:
            warn("Create Sketch could not project the edges of the face: %s" % exc)
    doc.recompute()
    held = _hold(sk, body, binder)
    if commit() is False:
        return None
    doc, sk, body, binder = _followed(doc, held)
    Gui.Selection.clearSelection()
    turning = _edit_sketch(doc, sk, body)
    _hide_reference(binder)
    if not turning:
        _look_at_sketch()
    if other_file:
        from hybriddesign.gui import shown_parts
        if follows:
            answer("%s follows the face of %s: its shape, not its place in the assembly" % (sk.Label, shown_parts.part_name(face)))
        else:
            answer("%s is drawn on the face of %s as it stands now: that part has a file of its own, and the sketch does not "
                   "follow it%s" % (sk.Label, shown_parts.part_name(face), why_a_copy))
    return binder


def _origin_holder(plane):
    for origin in plane.InList:
        if origin.TypeId != "App::Origin":
            continue
        for holder in origin.InList:
            if getattr(holder, "Origin", None) is origin:
                return holder
    return None


def _plane_container(plane):
    holder = _origin_holder(plane)
    if holder is not None:
        return holder
    parent = context.parent_container(plane)
    return parent if context.is_container(parent) else None


def _containers_of(body):
    out, node = [], context.parent_container(body)
    while node is not None and node not in out:
        out.append(node)
        node = context.parent_container(node)
    return out


FRESH_TYPES = ("Assembly::AssemblyObject", "Assembly::JointGroup", "App::DocumentObjectGroup", "App::Origin",
               "App::Plane", "App::Line", "App::Point")


WITHOUT_PLACE = ("App::VarSet", "Spreadsheet::Sheet", "App::TextDocument", "App::DocumentObjectGroup")


def _fresh_design(doc):
    return all(o.TypeId in FRESH_TYPES + WITHOUT_PLACE for o in doc.Objects)


def _picked_plane_body(doc, plane):
    body = context.body_of(plane)
    if body is not None:
        return body
    holder = _plane_container(plane)
    bodies = [o for o in doc.Objects if context.is_body(o)]
    inside = [b for b in bodies if holder is None or holder in _containers_of(b)]
    if len(inside) == 1:
        return inside[0]
    if not bodies and holder is not None and _fresh_design(doc):
        return context.new_body(doc, component=holder)
    if inside and holder is not None:
        return context.new_body(doc, component=holder)
    if not bodies:
        raise HDError("%s has no body to sketch in" % doc.Label,
                      "Pick a flat face, or a plane of a body")
    raise HDError("%s does not tell which body the sketch goes into" % plane.Label,
                  "Double-click the body to sketch in, or pick a face of it")


def _own_plane(body, plane, tol=1e-9):
    role = getattr(plane, "Role", "")
    origin = getattr(body, "Origin", None)
    holder = _origin_holder(plane)
    if (not role or origin is None or plane.Document is not body.Document or holder is None
            or holder not in _containers_of(body)):
        return None
    from hybriddesign.ops import geometry
    where = geometry.global_placement(plane)
    for own in origin.OriginFeatures:
        if getattr(own, "Role", "") == role and geometry.global_placement(own).isSame(where, tol):
            return own
    return None


def _sketch_on_plane(doc, body, plane, commit, made=False):
    from hybriddesign.ops import sketch as sketch_ops
    if plane.Document is not body.Document:
        raise HDError("%s is in %s, another file than %s where the sketch goes (into %s)"
                      % (plane.Label, plane.Document.Label, body.Document.Label, body.Label),
                      "Pick a plane or a face of %s" % body.Document.Label)
    if made:
        plane = _own_plane(body, plane) or plane
    sk = sketch_ops.create_sketch_on_plane(plane, body=body)
    sk.Label = sk.Name
    link = sk.AttachmentSupport[0][0]

    binder = link if refs.is_auto_reference(link) else None
    doc.recompute()

    if "Invalid" in sk.State or not sk.isValid():
        raise HDError("%s could not be attached to %s (%s)" % (sk.Label, plane.Label, ", ".join(sk.State)),
                      "Nothing was changed: pick a flat face, or a plane of the active body")
    held = _hold(sk, body, binder)
    if commit() is False:
        return None
    doc, sk, body, binder = _followed(doc, held)
    Gui.Selection.clearSelection()
    turning = _edit_sketch(doc, sk, body)
    _hide_reference(binder)
    if not turning:
        _look_at_sketch()
    return binder


def _sketch_on_plane_pick(ctx, doc, pick, commit):
    plane = pick.owner
    if plane.Document is not doc:
        raise HDError("%s belongs to %s, not to %s where this Create Sketch works"
                      % (plane.Label, plane.Document.Label, doc.Label),
                      "Pick a face of %s, or a plane of its body" % plane.Document.Label)
    view_doc = ctx.get("view_doc")
    had = set(o.Name for o in doc.Objects if context.is_body(o))
    if view_doc is not None:
        body = _picked_plane_body(doc, plane)
        from hybriddesign.gui import linked
        linked.activate(Gui.getDocument(view_doc.Name), body, pick.root, pick.path)
    else:
        body = context.view_body(doc) or _picked_plane_body(doc, plane)
    return _sketch_on_plane(doc, body, plane, commit, made=body.Name not in had)


def run_create_sketch(ctx):
    doc = ctx["doc"]
    face = next((p for p in ctx["selection"] if p.element.startswith("Face")), None)
    plane_picks = [p for p in ctx["selection"] if p.owner.TypeId in PLANE_TYPES]
    if face is None and not plane_picks:
        _start_sketch_gate(ctx)
        return PANEL

    commit = _commit_before_edit(ctx)
    try:
        from hybriddesign.gui import sketch_session
        with sketch_session.creating():
            if face is not None and face.owner.TypeId not in PLANE_TYPES:
                if face.owner.Document is not doc:
                    owner = ctx.get("body")
                else:
                    owner = context.body_of(face.owner) if context.active_body(doc) is None else None
                return _sketch_on_face(doc, owner or context_gui.ensure_body(doc), face, commit, ctx.get("view_doc"))
            return _sketch_on_plane_pick(ctx, doc, face if face is not None else plane_picks[0], commit)
    except Exception:
        tx = ctx.get("tx")
        if commit is not ctx["commit"] and tx is not None and not tx.open:
            context_gui.recompute_viewer(tx.doc)
        raise


def _commit_before_edit(ctx):
    tx = ctx.get("tx")
    if tx is not None and ctx.get("commit") == tx.commit:
        return lambda: tx.commit(viewer=False)
    return ctx["commit"]


PLANE_DIALOG = "PartDesignGui__TaskFeaturePick"


ATTACH_DIALOG = "PartGui__TaskAttacher"
GATE_POLL_MS = 150
_sketch_gate = None
_gate_poll = None


def plane_dialog_open():
    return _sketch_dialog() is not None


def _sketch_dialog(names=(PLANE_DIALOG, ATTACH_DIALOG)):
    try:
        from PySide import QtWidgets
        mw = Gui.getMainWindow()
        if mw is None:
            return None
        for name in names:
            widget = mw.findChild(QtWidgets.QWidget, name)
            if widget is not None:
                return widget
    except Exception:
        pass
    return None


GATE_HINT = "Create Sketch: click a plane or a flat face (Esc cancels)"
GATE_HINT_FACE = "Create Sketch: click a flat face, or a plane in the tree (Esc cancels)"
FLAT_HINT = "Create Sketch needs a flat face or a plane"
_deferred = []


class _SketchGate(object):
    def __init__(self, doc):
        self.doc_name = doc.Name
        self.shows = []
        self.shown = []
        self.view_doc = None

    @staticmethod
    def usable(pick):
        if pick.owner.TypeId in PLANE_TYPES:
            return True
        return pick.element.startswith("Face") and _flat_face_pick(pick)

    def addSelection(self, doc_name, obj_name, sub_name, pnt=None):
        if _sketch_gate is not self:
            return
        from PySide import QtCore
        try:
            picks = selection.picks(App.getDocument(self.doc_name))
        except Exception as exc:
            App.Console.PrintWarning("[HD] Create Sketch could not read the pick: %s\n" % exc)
            return
        pick = next((p for p in picks if self.usable(p)), None)
        if pick is None:
            if any(p.element or p.owner.TypeId in ("App::Line", "App::Point") for p in picks):
                report_hint(FLAT_HINT)
                QtCore.QTimer.singleShot(0, self.take_back)
            return
        QtCore.QTimer.singleShot(0, self.take)

    def take_back(self):
        if _sketch_gate is self:
            Gui.Selection.clearSelection()

    def take(self):
        if _sketch_gate is not self:
            return
        stop_waiting()
        Gui.runCommand("HD_CreateSketch", 0)

    def removeSelection(self, *args):
        pass

    def setSelection(self, *args):
        pass

    def clearSelection(self, *args):
        pass


def _flat_face_pick(pick):
    from hybriddesign.ops import sketch as sketch_ops
    try:
        obj, subs = refs.normalize(pick.owner, [pick.element])
        return bool(sketch_ops.is_flat(sketch_ops._face_of(obj, subs[0] if subs else "")))
    except Exception as exc:
        App.Console.PrintLog("[HD] Create Sketch: %s of %s is not read as a flat face (%s)\n"
                             % (pick.element, pick.owner.Label, exc))
        return False


def _origin_to_show(doc):
    if all(o.TypeId in WITHOUT_PLACE for o in doc.Objects):
        return None, True
    ctx = context_gui.current(doc) or {}
    body = ctx.get("body")
    if body is not None and context.is_body(body):
        return (body.Origin if body.Document is doc else None), False
    bodies = [o for o in doc.Objects if context.is_body(o)]
    if len(bodies) == 1:
        return bodies[0].Origin, False
    if bodies:
        root = context.find_root(doc)
        origin = getattr(root, "Origin", None) if root is not None else None
        return origin, False
    if not _fresh_design(doc):
        return None, False
    for holder in (ctx.get("component"), context.main_assembly(doc)):
        if holder is not None and holder.Document is doc and getattr(holder, "Origin", None) is not None:
            return holder.Origin, False
    tops = [o for o in context.top_objects(doc) if context.is_container(o) and getattr(o, "Origin", None) is not None]
    if len(tops) == 1:
        return tops[0].Origin, False
    return None, False


def _show_planes(gate, origin):
    if origin is None or origin.Document.Partial or getattr(origin, "ViewObject", None) is None:
        return
    show = origin_show.OriginShow(origin)
    gate.shows.append(show)
    planes = show.show()
    gate.shown = [(origin.ViewObject, show.was)] + [(p.ViewObject, True) for p in planes]


def _restore_pictures(shows):
    for show in shows:
        try:
            show.restore_picture()
        except Exception as exc:
            App.Console.PrintWarning("[HD] Create Sketch could not put the axes of %s back in the view: %s\n"
                                     % (getattr(show.origin, "Label", "?"), exc))


def _put_back(shows):
    for show in reversed(shows):
        try:
            show.restore_origin()
        except ReferenceError as exc:
            App.Console.PrintLog("[HD] Create Sketch: a plane's view is gone (%s)\n" % exc)
        except Exception as exc:
            App.Console.PrintWarning("[HD] Create Sketch could not put a plane back as it was: %s\n" % exc)


def _start_sketch_gate(ctx):
    global _sketch_gate, _gate_poll
    cancel_sketch_gate()
    if _deferred and not Gui.Control.activeDialog():
        entries = list(_deferred)
        del _deferred[:]
        _put_back(entries)
    doc = ctx["doc"]
    origin, empty = _origin_to_show(doc)
    if empty:
        root = context.ensure_root(doc)
        ctx["commit"]()
        origin = root.Origin
    else:
        ctx["abort"]()
    gate = _SketchGate(doc)
    try:
        _show_planes(gate, origin)
        Gui.Selection.clearSelection()
        Gui.Selection.addObserver(gate)
        pick_gate.pass_over(sketch_gate_waiting, flat=True)
    except Exception as exc:
        _restore_pictures(gate.shows)
        _put_back(gate.shows)
        warn("Create Sketch could not wait for a pick: %s" % exc)
        return False
    _sketch_gate = gate
    gate.view_doc = Gui.ActiveDocument.Document.Name if Gui.ActiveDocument is not None else None
    if _gate_poll is None:
        from PySide import QtCore
        _gate_poll = QtCore.QTimer()
        _gate_poll.setInterval(GATE_POLL_MS)
        _gate_poll.timeout.connect(_poll_sketch_gate)
    _gate_poll.start()
    hint = GATE_HINT if gate.shown else GATE_HINT_FACE
    App.Console.PrintMessage("[HD] %s\n" % hint)
    status.show(hint, 20000)
    return True


def _poll_sketch_gate():
    try:
        _poll_once()
    except Exception as exc:
        App.Console.PrintWarning("[HD] Create Sketch stopped waiting: its watch failed (%s)\n" % exc)
        stop_waiting()


def _poll_once():
    from hybriddesign import kernel_gate
    if kernel_gate.busy():
        return
    dialog = bool(Gui.Control.activeDialog())
    if _deferred and not dialog:
        entries = list(_deferred)
        del _deferred[:]
        _put_back(entries)
    gate = _sketch_gate
    if gate is None:
        if not _deferred and _gate_poll is not None:
            _gate_poll.stop()
        return
    gdoc = Gui.ActiveDocument
    reason = None
    if gate.doc_name not in App.listDocuments():
        reason = "its document closed"
    elif dialog:
        reason = "a task dialog opened"
    elif gdoc is None or gdoc.getInEdit() is not None:
        reason = "an edit started"
    elif gate.view_doc is not None and gdoc.Document.Name != gate.view_doc:
        reason = "another document came to the front"
    if reason is not None:
        App.Console.PrintLog("[HD] Create Sketch stopped waiting: %s\n" % reason)
        stop_waiting(defer=dialog)


def stop_waiting(defer=False):
    global _sketch_gate
    gate = _sketch_gate
    if gate is None:
        return False
    _sketch_gate = None

    shows, gate.shows, gate.shown = list(gate.shows), [], []
    try:
        try:
            Gui.Selection.removeObserver(gate)
        except Exception as exc:
            App.Console.PrintLog("[HD] Create Sketch: the pick observer was already gone (%s)\n" % exc)
        pick_gate.nothing()
        if status.HOLD["text"] in (GATE_HINT, GATE_HINT_FACE):
            status.clear()
    finally:
        _restore_pictures(shows)
        if defer:
            _deferred.extend(shows)
        else:
            _put_back(shows)
        if not _deferred and _gate_poll is not None:
            _gate_poll.stop()
    return True


def cancel_sketch_gate(say=False):
    stopped = stop_waiting()
    if stopped and say:
        report_hint("Create Sketch cancelled")
    return stopped


def sketch_gate_waiting():
    return _sketch_gate is not None


LOOK_AT_PREF = "AutoLookAtSketch"


def _look_at_sketch():
    try:
        from hybriddesign.gui import workbench as wb
        if not App.ParamGet(wb.PREF).GetBool(LOOK_AT_PREF, True):
            return False
        Gui.runCommand("Sketcher_ViewSketch")
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] could not turn the view to the sketch: %s\n" % exc)
        return False


def run_press_pull(ctx):
    picks = ctx["selection"]
    if ctx.get("sketch") is not None or any(p.owner.TypeId == "Sketcher::SketchObject" for p in picks):
        return _panel("extrude_panel")(ctx)
    if any(p.element.startswith("Edge") for p in picks):
        return _press_pull_fillet(ctx)
    _transaction_at_ok(ctx, "HD Press Pull")
    return _panel("press_pull_panel")(ctx)


def _transaction_at_ok(ctx, name):
    if ctx.get("converted_external"):
        return
    ctx["abort"]()
    closer = getattr(App, "closeActiveTransaction", None)
    if closer is not None:
        try:
            closer(True)
        except Exception as exc:
            App.Console.PrintLog("[HD] the %s transaction was not cleared: %s\n" % (name, exc))
    old = ctx.get("tx")
    tx = context_gui.Transaction(ctx["doc"], name)
    if old is not None:
        tx.inherit(old)
    ctx.update({"tx": tx, "commit": tx.commit, "abort": tx.abort})


def _press_pull_fillet(ctx):
    if ctx.get("converted_external"):
        result = run_fillet(ctx)
        from hybriddesign.gui.panels import base as panels_base
        if panels_base.active_panel() is None and ctx["tx"].open:
            ctx["abort"]()
        return result
    ctx["abort"]()
    closer = getattr(App, "closeActiveTransaction", None)
    if closer is not None:
        try:
            closer(True)
        except Exception as exc:
            App.Console.PrintLog("[HD] the Press Pull transaction was not cleared: %s\n" % exc)
    tx = context_gui.Transaction(ctx["doc"], "HD Fillet")
    tx.inherit(ctx["tx"])
    fillet_ctx = dict(ctx)
    fillet_ctx.update({"tx": tx, "commit": tx.commit, "abort": tx.abort})
    try:
        return run_fillet(fillet_ctx)
    except Exception:
        tx.abort()
        raise


def run_remove(ctx):
    from hybriddesign.ops import remove
    picked = [p.owner for p in ctx["selection"]]
    if not picked:
        raise HDError("Select the bodies to remove", "Pick a body in the tree or one of its faces")

    rows = [p.owner for p in ctx["selection"]
            if not p.element and not context.is_body(p.owner) and context.body_of(p.owner) is not None]
    if rows:
        names = ", ".join(o.Label for o in rows)
        raise HDError("%s %s a feature of %s, not a body: Remove takes whole bodies out"
                      % (names, "is" if len(rows) == 1 else "are", context.body_of(rows[0]).Label),
                      "To remove %s, select it and press Del or Ctrl+Z" % names)
    bodies = remove.bodies_for(picked)

    tx = ctx.get("tx")
    made = []
    for i, body in enumerate(bodies):
        pick = next((p for p in ctx["selection"] if context.body_of(p.owner) is body), None)
        if pick is None or pick.root is None or pick.root.Document is body.Document:
            continue
        from hybriddesign.gui import independent
        try:
            plan = independent.analyse(pick.root, pick.path)
        except HDError:
            continue
        if plan.kind != "file":
            continue
        copy = independent.make(plan, tx)["copies"][-1]
        bodies[i] = copy.getObject(body.Name)
        made.append(copy.Label)
    if tx is not None:
        for body in bodies:
            if body.Document is not tx.doc:
                tx.include(body.Document)
                if tx.view_doc is None:
                    tx.view_doc = tx.doc
    result = remove.remove(bodies, transaction=False)
    if made:
        result.message += " (made %s independent first, so only the place you picked changed)" % ", ".join(made)
    Gui.Selection.clearSelection()
    App.Console.PrintMessage("[HD] %s\n" % result.message)
    try:
        status.show("HybridDesign: " + result.message, 12000)
    except Exception:
        pass


def run_delete_face(ctx):
    from hybriddesign.ops import delete_face
    picks = [p.ref for p in ctx["selection"]]
    if not picks:
        raise HDError("Select the faces to delete", "Click faces of a body in the 3D view")
    result = delete_face.delete(picks)
    Gui.Selection.clearSelection()
    App.Console.PrintMessage("[HD] %s\n" % result.message)
    try:
        status.show("HybridDesign: " + result.message, 12000)
    except Exception:
        pass


def run_ground(ctx):
    from hybriddesign.gui import linked
    doc = ctx["doc"]
    objs = []
    for pick in selection.picks(doc):
        obj = linked.occurrence(pick, doc) or pick.owner
        if all(obj is not o for o in objs):
            objs.append(obj)
    if not objs:
        raise HDError("Select a component or body to ground")
    grounded, released = joints.ground_together(objs)
    names = ", ".join(c.Label for c in grounded or released)
    said = "%s grounded: held in place. Ground again releases" % names if grounded else "%s released: free to move" % names
    for assembly in {a.Name: a for a in (joints.ground_assembly(c) for c in grounded) if a is not None}.values():
        off = joints.apart(assembly)
        if off:
            said = "%s grounded. %s" % (names, off)
    answer(said)


def run_move(ctx):
    return _panel("move_panel")(ctx)


def run_move_to_component(ctx):
    from hybriddesign.gui import reparent
    return reparent.run_move_to_component(ctx)


def run_new_subassembly(ctx):
    from hybriddesign.gui.panels import subassembly_dialog
    return subassembly_dialog.run_new_subassembly(ctx)


def run_convert_to_subassembly(ctx):
    from hybriddesign.gui.panels import subassembly_dialog
    return subassembly_dialog.run_convert_to_subassembly(ctx)


def run_change_parameters(ctx):
    from hybriddesign.gui import parameters_dialog
    parameters_dialog.run(ctx["doc"])


def run_tree_show_all_files(ctx):
    from hybriddesign.gui import tree_docs
    on = not tree_docs.show_all()
    tree_docs.set_show_all(on)
    answer("Model tree: %s" % ("every open file at the top" if on else
                               "the main files at the top; part files an assembly loaded are under its links"))


def run_restore_display_quality(ctx):
    from hybriddesign.gui import progressive
    doc = ctx["doc"]
    plan = progressive.repair(doc, why="HD_RestoreDisplayQuality", mark_modified=True)
    n = len(plan["restored"])
    quality = plan["quality"]
    if n:
        text = ("restored the display quality of %d view provider(s) to %.4g deg (%s); the parts are "
                "being refined in the background - save the document to keep it"
                % (n, quality, ", ".join(sorted(name for name, _was, _now in plan["restored"]))))
    elif quality is None:
        text = ("nothing to restore: the document's view providers hold no common display quality "
                "(%d values), so no view provider can be told to be wrong" % len(plan["skipped"]))
    else:
        text = ("nothing to restore: every view provider already holds the document's display "
                "quality (%.4g deg)" % quality)
    App.Console.PrintMessage("[HD] %s\n" % text)
    try:
        status.show("HybridDesign: " + text, 12000)
    except Exception:
        pass
    if n and os.environ.get("HD_NO_DIALOGS") != "1":
        try:
            from PySide import QtWidgets
            box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Information, "Restore Display Quality",
                                        text, QtWidgets.QMessageBox.Ok, Gui.getMainWindow())
            box.setAttribute(QtCore.Qt.WA_DeleteOnClose, True)
            box.show()
        except Exception as exc:
            App.Console.PrintLog("[HD] the restore message box was not shown (%s)\n" % exc)
    return n


def run_clean_references(ctx):
    doc = ctx["doc"]
    _refuse_broken(doc, "Clean References")
    hidden = refs.hide_all_in_tree(doc)
    repaired = refs.rebind_all(doc)
    doc.recompute()
    removed = refs.clean_all(doc)
    doc.recompute()
    text = "references: %d repaired, %d unused removed, %d taken out of the tree" % (repaired, removed, hidden)
    answer(text)
    broken = _report_broken_references(doc)
    if broken:
        on_status("%s; %d still broken: %s" % (text, len(broken), getattr(broken[0], "message", None) or broken[0]))
    return repaired, removed


def _report_broken_references(doc):
    finder = getattr(refs, "broken_references", None)
    if finder is None:
        return []
    try:
        broken = finder(doc)
    except Exception as exc:
        App.Console.PrintLog("[HD] could not check the references: %s\n" % exc)
        return []
    for entry in broken:
        warn(getattr(entry, "message", None) or str(entry))
    return broken


def solve_targets(doc):
    from hybriddesign.ops import subassembly
    return [a for a in subassembly.assemblies_in(doc)
            if len(context.enclosing_assemblies(a)) == 1]


def target_assemblies(assembly):
    from hybriddesign.ops import subassembly
    return subassembly.inner_assemblies(assembly) + [assembly]


def broken_joints(doc, assemblies=None):
    from hybriddesign.ops import subassembly
    pool = subassembly.assemblies_in(doc) if assemblies is None else list(assemblies)
    out = []
    for asm in pool:
        for j, comp, parent in subassembly.detached_joints(asm):
            out.append((asm, "%s names %s, which now sits in %s"
                        % (j.Label, comp.Label, parent.Label if parent is not None else "the document")))
        for j in subassembly.self_referential_joints(asm):
            out.append((asm, "%s joins a part of %s to itself" % (j.Label, asm.Label)))
    return out


def _repair_hint(assemblies):
    from hybriddesign.ops import subassembly
    parents = []
    for asm in assemblies:
        for _j, _c, parent in subassembly.detached_joints(asm):
            if parent is not None and parent.Name not in [p.Name for p in parents]:
                parents.append(parent)
    if parents and not any(subassembly.is_assembly(p) for p in parents):
        return ("%s is a component, not a sub-assembly: run Move to Component and answer "
                "'Keep the joints working', or suppress the joint or delete it - solving or "
                "recomputing would otherwise move the part by %s's placement"
                % (parents[0].Label, parents[0].Label))
    return ("Point the joint at the sub-assembly (Convert to Sub-assembly does that), "
            "suppress it or delete it: solving or recomputing would otherwise move the part "
            "by the sub-assembly's placement")


def _refusal(what, bad):
    return HDError("%s cannot repair this model: %s" % (what, "; ".join(s for _a, s in bad)),
                   _repair_hint(list(dict((a.Name, a) for a, _s in bad).values())))


def _refuse_broken(doc, what):
    bad = broken_joints(doc)
    if bad:
        raise _refusal(what, bad)


def _placements(doc):
    return dict((o.Name, App.Placement(o.Placement)) for o in doc.Objects if hasattr(o, "Placement"))


def _moved_since(doc, before, tol=1e-7):
    moved, worst, label = 0, 0.0, ""
    for o in doc.Objects:
        old = before.get(o.Name)
        if old is None or not hasattr(o, "Placement"):
            continue
        d = (o.Placement.Base - old.Base).Length
        if d > tol or not _same_rotation(o.Placement, old):
            moved += 1
            if d > worst:
                worst, label = d, o.Label
    return moved, worst, label


def _same_rotation(a, b, tol=1e-9):
    qa, qb = a.Rotation.Q, b.Rotation.Q
    return min(max(abs(qa[i] - qb[i]) for i in range(4)),
               max(abs(qa[i] + qb[i]) for i in range(4))) <= tol


COINCIDENT_JOINTS = joints.COINCIDENT_JOINTS
RESIDUAL_TOL = joints.RESIDUAL_TOL
joint_residuals = joints.residuals


def unsatisfied_joints(assemblies, tol=RESIDUAL_TOL):
    bad = [(j, d) for j, d in joint_residuals(assemblies) if d > tol]
    bad.sort(key=lambda pair: -pair[1])
    return bad


def ungrounded_assemblies(assemblies):
    from hybriddesign.ops import subassembly
    out = []
    for asm in assemblies:
        group = context.find_joint_group(asm)
        real = [o for o in (getattr(group, "Group", []) or []) if hasattr(o, "JointType")]
        if real and not subassembly.grounded_components(asm):
            out.append(asm)
    return out


def _report_solution(doc, assemblies, before, refused=(), unsolved=()):
    moved, worst, label = _moved_since(doc, before)
    said = ["Solve moved %d object(s), the largest by %.6f mm (%s)" % (moved, worst, label) if moved else
            "Solve moved nothing"]
    App.Console.PrintMessage("[HD] %s\n" % said[0])
    residuals = joint_residuals(assemblies)
    bad = [(j, d) for j, d in residuals if d > RESIDUAL_TOL]
    bad.sort(key=lambda pair: -pair[1])
    loose = ungrounded_assemblies(assemblies)
    from hybriddesign.ops import joint_facing
    over = [j.Label for asm in assemblies for j in joint_facing.turned_over(asm)]
    if over:
        said.append("not solved, a part is turned over in %s: turn it back, or reverse the joint" % ", ".join(over))
        warn("Solve: " + said[-1])
    elif unsolved:
        said.append("not solved: the joints of %s contradict each other or cannot be reached from here" % ", ".join(
            asm.Label for asm in unsolved))
        warn("Solve: " + said[-1])
    if bad:
        warn("Solve left %d of %d measurable joint(s) unsatisfied, the worst by %.6f mm (%s)%s"
             % (len(bad), len(residuals), bad[0][1], bad[0][0].Label,
                (": nothing is grounded in %s, so solving it cannot move anything - ground a part "
                 "first" % ", ".join(a.Label for a in loose)) if loose else ""))
        said.append("%d of %d joints not satisfied, the worst by %.6f mm (%s)%s" % (
            len(bad), len(residuals), bad[0][1], bad[0][0].Label, ": ground a part first" if loose else ""))
    elif residuals and not over and not unsolved:
        said.append("all %d measured joints satisfied" % len(residuals))
        App.Console.PrintMessage("[HD] every joint HybridDesign can measure is satisfied "
                                 "(%d checked, worst %.6f mm)\n"
                                 % (len(residuals), max(d for _j, d in residuals)))
    if refused:
        said.append("left alone: %s" % "; ".join("%s - %s" % (asm.Label, sentence) for asm, sentence in refused))
    on_status("; ".join(said))
    return bad


def run_solve(ctx):
    from hybriddesign.ops import subassembly
    doc = ctx["doc"]
    if not subassembly.assemblies_in(doc):
        answer("%s holds no assembly: nothing to solve" % doc.Label)
        return []
    before = _placements(doc)
    solved, refused, reached = [], [], []
    for asm in solve_targets(doc):
        reach = target_assemblies(asm)
        bad = broken_joints(doc, reach)
        if bad:
            refused.extend(bad)
            continue
        inner = subassembly.inner_assemblies(asm)
        code = subassembly.solve(asm, deep=True)
        solved.append((asm, code, inner))
        reached.extend(reach)
        log("solved %s -> %d" % (asm.Label, code))
        App.Console.PrintMessage("[HD] solved %s%s\n"
                                 % (asm.Label,
                                    (" (depth-first: %s, then %s)"
                                     % (", ".join(a.Label for a in inner), asm.Label)) if inner else ""))
    if refused and not solved:
        raise _refusal("Solve", refused)
    for asm, sentence in refused:
        warn("Solve left %s alone: %s" % (asm.Label, sentence))
    from hybriddesign.ops import joint_chains
    _report_solution(doc, reached, before, refused,
                     [asm for asm, code, _inner in solved if code not in joint_chains.SOLVED + (joint_chains.NOTHING_GROUNDED,)])
    if not _moved_since(doc, before)[0] and ctx.get("abort") is not None:
        ctx["abort"]()
    return solved


def run_level_horizon(ctx):
    from hybriddesign.gui import orbit
    angle = orbit.level_view()
    if abs(angle) < orbit.LEVEL_TOLERANCE_DEG:
        report_hint("The horizon is already level")
    else:
        log("horizon levelled by %.3f deg" % angle)
    return angle


def run_compute_all(ctx):
    doc = ctx["doc"]
    bad = broken_joints(doc)
    if bad:
        return _recompute_around(doc, bad)
    n = doc.recompute()
    from hybriddesign.ops import broken
    still = broken.roots([o for o in doc.Objects if broken.is_broken(o)])
    if still:
        text = "recomputed %d object(s); still broken - a recompute does not repair it: %s" % (
            n, "; ".join(broken.describe(o) for o in still))
        warn(text)
        on_status(text)
    elif n:
        answer("recomputed %d object(s)" % n)
    else:
        answer("nothing to recompute: every object is up to date (press Solve to re-solve the joints)")
    return n


def _recompute_around(doc, bad):
    blocked = set(a.Name for a, _s in bad)
    scope, seen = [], set()
    for o in doc.Objects:
        if "Touched" not in o.State:
            continue
        for dep in [o] + list(o.InListRecursive):
            if dep.Name in blocked or dep.Name in seen:
                continue
            seen.add(dep.Name)
            scope.append(dep)
    n = doc.recompute(scope) if scope else 0
    stale = [o.Label for o in doc.Objects if "Touched" in o.State]
    left = sorted(set(a.Label for a, _s in bad))
    warn("Compute All left %s out of the recompute: %s"
         % (", ".join(left), "; ".join(s for _a, s in bad)))
    warn(_repair_hint(list(dict((a.Name, a) for a, _s in bad).values())))
    answer("recomputed %d object(s); %d still out of date (%s) - %s left out: %s" % (
        n, len(stale), ", ".join(stale) if stale else "-", ", ".join(left), "; ".join(s for _a, s in bad)))
    return n


def run_center_of_mass(ctx):
    from hybriddesign.gui import linked
    from hybriddesign.ops import geometry
    seen = []
    measured = []
    for pick in selection.picks(ctx["doc"]):
        o = pick.owner
        if any(o is s for s in seen):
            continue
        seen.append(o)
        sh = geometry.unnamed(getattr(o, "Shape", None))
        if sh is not None and not sh.isNull():
            shown = geometry.unnamed(linked.world_shape(pick)) if o.Document is not ctx["doc"] else None
            c = geometry.centre_of_mass(shown if shown is not None and not shown.isNull() else geometry.global_unnamed(o))
            measured.append("%s centre of mass: (%.3f, %.3f, %.3f) mm, volume %.3f mm^3"
                            % (o.Label, c.x, c.y, c.z, sh.Volume))
            App.Console.PrintMessage("[HD] %s\n" % measured[-1])
    if not measured:
        raise HDError("Select the parts to measure" if not seen
                      else "Nothing to measure: %s has no shape" % ", ".join(o.Label for o in seen),
                      "Pick bodies or parts in the tree or the view")
    on_status("; ".join(measured))


def _interference_pairs(ctx, placed):
    from hybriddesign.ops import interference
    groups = []
    for pick in selection.picks(ctx["doc"]):
        path = pick.path[:len(pick.path) - len(pick.element)] if pick.element else pick.path
        group = {i for i, p in enumerate(placed)
                 if p.root is pick.root and (path.startswith(p.sub) or p.sub.startswith(path))}
        if group and group not in groups:
            groups.append(group)
    pairs = interference.near(placed)
    if len(groups) > 1:
        return [(i, j) for i, j in pairs if any(i in a and j in b for a in groups for b in groups if a is not b)]
    if groups:
        return [(i, j) for i, j in pairs if (i in groups[0] and j in groups[0] if len(groups[0]) > 1
                                             else i in groups[0] or j in groups[0])]
    return pairs


def run_interference(ctx):
    from hybriddesign.gui import compute_pool, interference_dialog, status
    from hybriddesign.ops import interference
    doc = ctx["doc"]
    placed, shapes = interference.parts(context.top_objects(doc))
    if len(placed) < 2:
        raise HDError("There are fewer than two parts to check: %s" % (placed[0].label if placed else "none has a solid"),
                      "Show the parts that are hidden")
    pairs = _interference_pairs(ctx, placed)
    names = {key: "s%d" % i for i, key in enumerate(sorted(shapes))}
    places = [[names[p.key], list(p.matrix.A)] for p in placed]

    count = max(1, min(compute_pool.workers_wanted(), len(pairs) // 100))
    status.show("HybridDesign: checking %d parts for interference in the background..." % len(placed), 0)
    answers = []

    def done(result):
        answers.append(result or {})
        if len(answers) < count:
            return
        wrong = [a for a in answers if not a.get("ok")]
        if wrong:
            App.Console.PrintError("[HD] Interference: the check failed: %s\n" % str(wrong[0].get("error"))[-500:])
            status.show("HybridDesign: the interference check failed (see the Report view)", 10000)
            return
        found = [r for a in answers for r in a.get("pairs", [])]
        clashes = [(placed[r["a"]], placed[r["b"]], r["volume"]) for r in found if r.get("clash")]
        failed = sum(1 for r in found if r.get("error"))
        text = ("%d interference(s) among %d parts" % (len(clashes), len(placed)) if clashes
                else "no interference among %d parts" % len(placed))
        text += " (%.1f s)" % max(a.get("seconds", 0.0) for a in answers)
        text += ", %d pair(s) could not be compared" % failed if failed else ""
        App.Console.PrintMessage("[HD] Interference: %s\n" % text)
        status.show("HybridDesign: " + text, 20000)
        if clashes and doc.Name in App.listDocuments():
            for a, b, volume, places in interference_dialog.rows(clashes):
                App.Console.PrintMessage("[HD] Interference: %s and %s share %.4g mm^3%s\n"
                                         % (a, b, volume, " at %d places" % len(places) if len(places) > 1 else ""))
            interference_dialog.select(doc, [c[:2] for c in clashes])
            interference_dialog.show(doc, clashes, len(placed))
    if not pairs:
        done({"ok": True})
        return
    for k in range(count):
        mine = pairs[k::count]
        used = {placed[i].key for pair in mine for i in pair}
        compute_pool.submit("interference", {names[key]: shapes[key] for key in used},
                            {"distances": False, "pairs": mine, "places": places}, callback=done)


def run_edge_tolerance(ctx):
    from hybriddesign.gui import edge_tolerance_view
    return edge_tolerance_view.run_edge_tolerance(ctx)


def run_appearance(ctx):
    from hybriddesign.gui.panels import appearance_panel
    appearance_panel.open(ctx)
    return PANEL


def _same_file(a, b):
    if not a or not b:
        return False
    norm = lambda p: os.path.normcase(os.path.normpath(os.path.abspath(p)))
    if norm(a) == norm(b):
        return True
    try:
        return os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b)
    except OSError:
        return False


def _derive_open_path():
    from PySide import QtWidgets
    path, _ = QtWidgets.QFileDialog.getOpenFileName(None, "Insert Derive: the file to link into this design", "",
                                                    "FreeCAD (*.FCStd)")
    return path or ""


def _derive_save_path(doc, source_path):
    from PySide import QtWidgets
    start = os.path.join(os.path.dirname(source_path), "%s.FCStd" % (doc.Label or "Design"))
    option = getattr(getattr(QtWidgets.QFileDialog, "Option", QtWidgets.QFileDialog), "DontConfirmOverwrite")
    path, _ = QtWidgets.QFileDialog.getSaveFileName(
        None, "Insert Derive: save %s first - a link to %s is kept in a saved design"
        % (doc.Label, os.path.basename(source_path)), start, "FreeCAD (*.FCStd)", options=option)
    return path or ""


def _derive_confirm_overwrite(path):
    from PySide import QtWidgets
    answer = QtWidgets.QMessageBox.question(
        Gui.getMainWindow(), "Insert Derive",
        "%s already exists.\nDo you want to replace it?" % os.path.basename(path),
        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
    return answer == QtWidgets.QMessageBox.Yes


def _save_for_derive(ctx, doc, source_path):
    while True:
        path = _derive_save_path(doc, source_path)
        if not path:
            report_hint("Insert Derive: nothing was inserted", "%s has to be saved before a file can be linked into it"
                        % doc.Label)
            raise HDError(CANCELLED)
        if not path.lower().endswith(".fcstd"):
            path += ".FCStd"
        clash = [d for d in App.listDocuments().values() if d is not doc and _same_file(d.FileName, path)]
        if _same_file(path, source_path) or clash:
            what = clash[0].Label if clash else os.path.basename(source_path)
            report_hint("Insert Derive: %s is the file of %s - it is not written over" % (os.path.basename(path), what),
                        "Pick another name to save %s under" % doc.Label)
            continue
        if os.path.exists(path) and not _derive_confirm_overwrite(path):
            report_hint("Insert Derive: %s was left as it is" % os.path.basename(path),
                        "Pick another name to save %s under" % doc.Label)
            continue
        break
    ctx["commit"]()
    doc.saveAs(path)
    log("insert derive: %s saved as %s before the link" % (doc.Label, path))
    ctx["tx"].begin()


def run_insert_derive(ctx):
    from PySide import QtWidgets
    from hybriddesign.ops import insert
    doc = ctx["doc"]
    path = _derive_open_path()
    if not path:
        raise HDError(CANCELLED)
    if _same_file(path, doc.FileName):
        raise HDError("Insert Derive links another file: %s is this design" % os.path.basename(path),
                      "Pick the file of another design")
    if not doc.FileName:
        _save_for_derive(ctx, doc, path)
    from hybriddesign import main_thread
    with main_thread.opening_for_hd():
        src = App.openDocument(path)
    App.setActiveDocument(doc.Name)
    candidates = [o for o in src.Objects if o.TypeId in ("App::Part", "PartDesign::Body", "Assembly::AssemblyObject")
                  and context.parent_container(o) is None]
    if not candidates:
        raise HDError("No component or body found in %s" % os.path.basename(path))
    labels = [o.Label for o in candidates]
    choice = labels[0]
    if len(labels) > 1:
        choice, ok = QtWidgets.QInputDialog.getItem(None, "Insert Derive", "Object", labels, 0, False)
        if not ok:
            raise HDError(CANCELLED)
    src_obj = candidates[labels.index(choice)]
    _brought(doc, path, [insert.insert_derive(doc, src_obj, component=ctx.get("component"))])


def _brought(doc, path, parts):
    if len(parts) == 1:
        selection.replace(doc, parts[0])
    answer("%s: %s%s imported" % (os.path.basename(path), ", ".join(o.Label for o in parts[:3]),
                                  " and %d more" % (len(parts) - 3) if len(parts) > 3 else "")
           + (". It is selected: M moves it, J joins it to another part" if len(parts) == 1 else ""))


def run_home(ctx):
    view = None
    try:
        view = Gui.ActiveDocument.ActiveView
    except Exception:
        view = None
    isometric = False
    if view is not None and hasattr(view, "viewIsometric"):
        try:
            view.viewIsometric()
            isometric = True
        except Exception as exc:
            App.Console.PrintLog("[HD] Home: viewIsometric refused (%s)\n" % exc)
    if not isometric:
        Gui.SendMsgToActiveView("ViewAxo")
    Gui.SendMsgToActiveView("ViewFit")
    return True


def run_import_step(ctx):
    from PySide import QtWidgets
    doc = ctx["doc"]
    path, _chosen = QtWidgets.QFileDialog.getOpenFileName(
        None, "Import STEP", "",
        "STEP (*.step *.stp *.stpz);;IGES (*.iges *.igs);;BREP (*.brep *.brp);;All files (*)")
    if not path:
        raise HDError("Cancelled")
    before = set(o.Name for o in doc.Objects)
    import_step(doc, path)
    made = [o for o in doc.Objects if o.Name not in before]
    if not made:
        raise HDError("Nothing was imported from %s" % os.path.basename(path))
    parts = [o for o in made if context.is_container(o) or context.is_body(o)]
    _brought(doc, path, [o for o in parts if not any(p in parts for p in o.InList)] or made)
    return made


def import_step(doc, path):
    import importlib
    module = "Part" if path.lower().endswith((".brep", ".brp")) else "ImportGui"
    importlib.import_module(module).insert(path, doc.Name)
    return doc


def run_convert_imports(ctx):
    from hybriddesign.ops import imports
    doc = ctx["doc"]
    report = imports.convert_document(doc)
    if not report.changed():
        ctx["abort"]()
    imports.announce(report)
    try:
        kind, text = report.lines()[0]
        status.show("HybridDesign: " + text, 8000)
    except Exception:
        pass
    return report


def run_make_independent(ctx):
    from hybriddesign.gui import independent
    return independent.run(ctx)


def run_open_original(ctx):
    from hybriddesign.gui import open_original
    return open_original.run(ctx)


def run_stop_following(ctx):
    from hybriddesign.gui import followed_files
    answer(followed_files.stop(followed_files.selected()))


def run_canvas(ctx):
    from PySide import QtWidgets
    from hybriddesign.ops import insert
    path, _ = QtWidgets.QFileDialog.getOpenFileName(None, "Canvas", "", "Images (*.png *.jpg *.jpeg *.bmp *.svg)")
    if not path:
        raise HDError("Cancelled")
    face = next((p for p in ctx["selection"] if p.element.startswith("Face")), None)
    insert.canvas(ctx["doc"], path, face.ref if face else None)


def _support_runner(method_id):
    def run(ctx):
        from hybriddesign.ops import support_sketch
        method = support_methods.by_id(method_id)
        doc = ctx.get("doc")
        gdoc = Gui.getDocument(doc.Name) if doc is not None else None
        made = False
        if not (doc is not None and not doc.Objects and not doc.FileName and gdoc is not None
                and gdoc.ActiveView is not None):
            doc = App.newDocument("Support_" + method_id)
            made = True
        try:
            Gui.setActiveDocument(doc.Name)
            App.setActiveDocument(doc.Name)
        except Exception as exc:
            App.Console.PrintLog("[HD] the support tile's document was not made active: %s\n" % exc)
        bar = None
        try:
            text = "building the %s QR code..." % method["name"]
            bar = Gui.getMainWindow().statusBar()
            status.show("HybridDesign: " + text, 0)
            bar.repaint()
            from hybriddesign.gui import responsiveness
            responsiveness.progress(text)
        except Exception:
            bar = None
        doc.openTransaction("HD " + method["name"])
        try:
            sketch, plate, code = support_sketch.create_tile(doc, method_id)
        except Exception:
            doc.abortTransaction()
            if made:
                _close_if_empty(doc)
            raise
        doc.commitTransaction()
        _face_the_tile(doc, (plate, code))
        if bar is not None:
            status.show("HybridDesign: the %s QR code is ready - point a phone camera at it" % method["name"], 8000)
        log("%s: the %s donation QR code is in %s and %s" % (support_methods.command_name(method), method_id,
                                                             plate.Label, code.Label))
    return run


def _close_if_empty(doc):
    try:
        name = doc.Name
        if doc.Objects:
            App.Console.PrintLog("[HD] %s is kept open: the failed build left %d object(s) in it\n"
                                 % (name, len(doc.Objects)))
            return False
        App.closeDocument(name)
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] the empty document of a failed build was not closed: %s\n" % exc)
        return False


def _face_the_tile(doc, bodies):
    try:
        from pivy import coin
        view = Gui.getDocument(doc.Name).ActiveView
        box = None
        for body in bodies:
            box = body.Shape.BoundBox if box is None else box.united(body.Shape.BoundBox)
        camera = view.getCameraNode()
        camera.orientation.setValue(coin.SbRotation(0.0, 0.0, 0.0, 1.0))
        region = view.getViewer().getSoRenderManager().getViewportRegion()
        camera.viewBoundingBox(coin.SbBox3f(box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax),
                               region.getViewportAspectRatio(), 1.0)
    except Exception as exc:
        App.Console.PrintLog("[HD] the view was not turned to the tile (%s); top view and fit instead\n" % exc)
        try:
            view = Gui.getDocument(doc.Name).ActiveView
            view.viewTop()
            view.fitAll()
        except Exception as exc2:
            App.Console.PrintLog("[HD] no view to turn (%s)\n" % exc2)


def _selection_paths():
    out = []
    try:
        for sel in Gui.Selection.getSelectionEx("", 0):
            for sub in (sel.SubElementNames or ("",)):
                out.append((sel.DocumentName, sel.ObjectName, sub))
    except Exception as exc:
        App.Console.PrintLog("[HD] selection not read: %s\n" % exc)
    return out


def _restore_selection(paths):
    if not paths:
        return
    try:
        if Gui.Selection.getSelectionEx("", 0):
            return
    except Exception:
        pass
    for doc_name, obj_name, sub in paths:
        try:
            Gui.Selection.addSelection(doc_name, obj_name, sub)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s.%s.%s not selected again: %s\n" % (doc_name, obj_name, sub, exc))


def _sketch_tool(runner):
    def run(ctx):
        from hybriddesign.gui import sketch_tools
        return getattr(sketch_tools, runner)(ctx)
    return run


def _no_commit():
    pass


def _sketch_pattern(kind):
    def run(ctx):
        from hybriddesign.gui.panels import sketch_pattern_panel
        ctx["commit"] = _no_commit
        sketch_pattern_panel.open(ctx, kind)
        return PANEL
    return run


def run_sketch_edit_pattern(ctx):
    from hybriddesign.gui.panels import sketch_pattern_panel
    ctx["commit"] = _no_commit
    return PANEL if sketch_pattern_panel.open_edit(ctx) else None


def _sketch_associative(alias):
    from hybriddesign.gui import sketch_tools
    return sketch_tools.associative_before(alias)


def run_project(ctx):
    if not [p for p in ctx["selection"] if p.element.startswith(("Edge", "Vertex", "Face"))]:
        from hybriddesign.gui.panels.project_panel import ProjectPanel
        ProjectPanel(ctx).show()
        return PANEL
    return apply_project(ctx)


def apply_project(ctx):
    from hybriddesign.ops import sketch as sketch_ops
    sk = sketchmode.editing_sketch()
    if sk is None:
        raise HDError("Project works inside a sketch")
    picks = [p for p in ctx["selection"] if p.element.startswith(("Edge", "Vertex", "Face"))]
    if not picks:
        raise HDError("Select edges, vertices or faces to project")
    body = context.body_of(sk)
    from hybriddesign.gui import shown_parts
    shown = [p for p in picks if shown_parts.is_elsewhere(sk, p)]
    there = [p for p in picks if not any(p is s for s in shown)]
    foreign = [p for p in there if not context.is_inside(body, p.owner)]
    own = [p for p in there if context.is_inside(body, p.owner)]

    in_place = [p for p in own if p.root.Document is not sk.Document]
    own = [p for p in own if p.root.Document is sk.Document]
    tx = context_gui.Transaction(ctx["doc"], "HD Project").begin()
    try:
        for p in in_place:
            if p.element.startswith("Face"):
                face = p.owner.Shape.getElement(p.element)
                for i, e in enumerate(p.owner.Shape.Edges, 1):
                    if any(e.isSame(fe) for fe in face.Edges):
                        sk.addExternal(p.owner.Name, "Edge%d" % i)
            else:
                sk.addExternal(p.owner.Name, p.element)
        for p in foreign:
            subs = [p.element]
            if p.element.startswith("Face"):
                from hybriddesign.ops import geometry
                shape = geometry.global_shape(refs.normalize(p.owner, [p.element])[0])
                face = shape.getElement(p.element)
                subs = ["Edge%d" % i for i, e in enumerate(shape.Edges, 1)
                        if any(e.isSame(fe) for fe in face.Edges)]
            sketch_ops.project(sk, refs.normalize(p.owner, subs)[0], subs)
        for binder, names in shown_parts.bring_in(sk, shown) if shown else ():
            sketch_ops.project(sk, binder, names)
        ctx["doc"].recompute()
    except Exception:
        tx.abort()
        raise
    tx.commit(recompute=False)
    if shown:
        shown_parts.say(sk, shown, "Project")
    if (in_place or shown) and not own:
        Gui.Selection.clearSelection()
        return None
    if own:
        Gui.Selection.clearSelection()
        for p in own:
            Gui.Selection.addSelection(p.root.Document.Name, p.root.Name, p.path)
        Gui.runCommand("Sketcher_Projection")
        return PANEL


STOCK_FILLET_RADIUS = 1.0
MOVE_FIRST = "Move the seam, then fillet"
FILLET_ANYWAY = "Fillet anyway"
CANCEL_SEAM = "Cancel"


def _seam():
    from hybriddesign.ops import seam
    return seam


def _feature_to_body(body):
    return body.Shape.Placement


def body_element(pick):
    seam = _seam()
    owner = pick.owner
    body = context.body_of(owner)
    if body is None:
        raise HDError("%s is not inside a body" % getattr(owner, "Label", owner),
                      "A seam belongs to the sketch a body feature was turned from")
    if owner is body:
        return body, pick.element
    prefix = "Face" if pick.element.startswith("Face") else "Edge"
    element = owner.Shape.getElement(pick.element).copy()
    element.Placement = _feature_to_body(body).multiply(element.Placement)
    name = seam.locate(body, element, prefix)
    if name is None:
        stale = stale_body(body)
        if stale:
            raise HDError("%s of %s is not on %s as it is now: %s" % (pick.element, owner.Label, body.Label, stale),
                          "%s shows its last good shape: repair what does not build (or Undo the step that broke it), "
                          "then pick again" % body.Label)
        raise HDError("%s of %s is not on %s" % (pick.element, owner.Label, body.Label))
    return body, name


def stale_body(body):
    try:
        broken = [o for o in body.Group if "Invalid" in o.State or "Error" in o.State]
        if broken:
            first = broken[0]
            status = error_of(first)
            return "%s does not build%s" % (first.Label, (" (%s)" % status) if status else "")
        if "Touched" in body.State or (body.Tip is not None and "Touched" in body.Tip.State):
            return "%s is not recomputed" % body.Label
    except Exception:
        return ""
    return ""


def ask_seam(title, text, options):
    from PySide import QtWidgets
    box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, title, text)
    made = [box.addButton(o, QtWidgets.QMessageBox.AcceptRole) for o in options]
    box.exec_()
    clicked = box.clickedButton()
    for option, button in zip(options, made):
        if button is clicked:
            return option
    return options[-1]


def _seam_picks(ctx):
    picks = ctx["selection"]
    face = next((p for p in picks if p.element.startswith("Face")), None)
    edge = next((p for p in picks if p.element.startswith("Edge")), None)
    return face, edge


def run_move_seam(ctx):
    seam = _seam()
    doc = ctx["doc"]
    face_pick, edge_pick = _seam_picks(ctx)
    if face_pick is None and edge_pick is None:
        raise HDError("Select the turned face whose seam is in the way",
                      "A cylindrical, conical, spherical or toroidal face - or the edge you "
                      "want to fillet")
    edge_name = None
    if face_pick is not None:
        body, face_name = body_element(face_pick)
        if edge_pick is not None:
            edge_body, candidate = body_element(edge_pick)
            if edge_body is body:
                edge_name = candidate
    else:
        body, edge_name = body_element(edge_pick)
        face_name = seam.face_of_edge(body.Shape, edge_name)
        if face_name is None:
            raise HDError("%s does not run into a seam" % edge_name,
                          "Pick the turned face itself, or an edge that ends on one")
    if not seam.seams_of_face(body.Shape, face_name):
        face = seam.face_of(body.Shape, face_name)
        kind = face.Surface.TypeId.replace("Part::Geom", "")
        raise HDError(
            "%s has no seam" % face_name,
            ("it is a %s, and only a turned face - cylinder, cone, sphere, torus, surface of "
             "revolution - carries one" % kind) if not seam.is_turned(face) else
            ("it is a %s, but the turn it came from does not reach all the way round, so its "
             "seam is not part of the shape" % kind))

    key = seam.element_key(body.Shape, edge_name) if edge_name else None
    result = seam.move_seam(body, face_name, edge_name=edge_name, transaction=False)
    if not result.ok:
        raise HDError(result.message)
    App.Console.PrintMessage("[HD] %s\n" % result.message)
    if key is not None:
        found, _distance = seam.match_edge(body.Shape, key)
        if found is not None:
            selection.replace(doc, body, found)
    return result


ADD_TO_FILLET = "Add to %s"
NEW_FILLET = "New fillet anyway"
CANCEL_FILLET = "Cancel"


def merge_before_fillet(alias, ctx=None):
    doc = App.ActiveDocument
    if doc is None:
        return True
    try:
        from hybriddesign.ops import fillet as fillet_ops
        picks = [p for p in selection.picks(doc) if p.element.startswith(("Edge", "Face"))]
        if not picks:
            return True
        body, elements = None, []
        for pick in picks:
            owner_body, name = body_element(pick)
            if body is None:
                body = owner_body
            elif owner_body is not body:
                return True
            elements.append(name)
        kind, feature, edges, why = fillet_ops.plan(body, elements)
        if kind != "extend" or feature is None:
            return True
        radius = feature.Radius.Value
    except Exception as exc:
        log("the fillet pre-flight could not read the selection (%s); the stock fillet runs" % exc)
        return True
    text = ("%s already fillets this body, and %s.\n\n"
            "Adding them to %s keeps one feature and rounds the corner where they meet, the way a "
            "die is rounded. A second fillet on top of it is refused by the kernel.\n\n"
            "What should happen?" % (feature.Label, why, feature.Label))
    answer = ask_seam("Fillet", text, [ADD_TO_FILLET % feature.Label, NEW_FILLET, CANCEL_FILLET])
    if answer == CANCEL_FILLET:
        return False
    if answer != ADD_TO_FILLET % feature.Label:
        App.Console.PrintMessage("[HD] a second fillet was asked for; the kernel may refuse it "
                                 "where the two meet\n")
        return True
    tx = ctx.get("tx") if ctx else None
    if tx is None:
        tx = context_gui.Transaction(doc, "HD Fillet")
    if not tx.open:
        tx.begin()
    from hybriddesign.ops.fillet_feature import is_hd_fillet
    stacked = len(fillet_ops.chain(feature)) > 1 if is_hd_fillet(feature) else False
    if is_hd_fillet(feature) and not stacked:
        panel_ctx = dict(ctx) if ctx else (context_gui.current(doc) or {"doc": doc})
        panel_ctx.update({"selection": list(picks), "sketch": None, "tx": tx,
                          "commit": tx.commit, "abort": tx.abort, "fillet_notice": ""})
        try:
            open_fillet_panel(panel_ctx, feature)
        except Exception as exc:
            tx.abort()
            report_error(exc)
        return False
    try:
        report = fillet_ops.extend(body, elements, radius=radius, transaction=False)
    except HDError as exc:
        tx.abort()
        App.Console.PrintError("[HD] %s\n" % exc)
        return False
    except Exception as exc:
        tx.abort()
        App.Console.PrintError("[HD] %s\n" % traceback.format_exc())
        return False
    App.Console.PrintMessage("[HD] %s\n" % report["message"])
    if report.get("skipped"):
        App.Console.PrintMessage("[HD] already rounded, left alone: %s\n"
                                 % ", ".join(report["skipped"]))
    from hybriddesign.ops import fillet_convert

    feature = report.get("feature") or feature
    if not is_hd_fillet(feature):
        if report.get("kept_stock"):
            report_hint("%s keeps one radius for every edge" % feature.Label, report["kept_stock"])
        tx.commit()
        return False
    panel_ctx = dict(ctx) if ctx else (context_gui.current(doc) or {"doc": doc})

    panel_ctx.update({"selection": [], "sketch": None, "tx": tx,
                      "commit": tx.commit, "abort": tx.abort,
                      "fillet_notice": fillet_convert.NOTICE if report.get("converted") else ""})
    try:
        open_fillet_panel(panel_ctx, feature)
    except Exception as exc:
        tx.commit()
        report_error(exc)
    return False


FILLET_DEFAULT_RADIUS = 1.0


def open_fillet_panel(ctx, feature=None, chamfer=None):
    from hybriddesign.gui import fillet_view
    from hybriddesign.gui.panels import fillet_panel
    from hybriddesign.ops import fillet_feature
    if feature is not None:
        fillet_view.attach(feature)
        chamfer = fillet_feature.is_hd_chamfer(feature)
    kind = fillet_panel.ChamferPanel if chamfer else fillet_panel.FilletPanel
    panel = kind(ctx, feature)
    made = getattr(panel, "feature", None)
    if made is not None:
        fillet_view.attach(made)
    panel.show()
    return panel


def _fillet_target(ctx, picks):
    body, elements = None, []
    for pick in picks:
        if not pick.element.startswith(("Edge", "Face")):
            continue
        owner_body, name = body_element(pick)
        if body is None:
            body = owner_body
        elif owner_body is not body:
            raise HDError("Fillet rounds the edges of one body at a time",
                          "Pick edges of %s only, or run Fillet once per body" % body.Label)
        if name not in elements:
            elements.append(name)
    if body is None:
        body = ctx.get("body")
    return body, elements


def run_fillet(ctx):
    doc = ctx["doc"]
    if not seam_before_fillet(None):
        return None
    picks = selection.picks(doc)
    body, _elements = _fillet_target(ctx, picks)
    tx = ctx["tx"]
    if not tx.open:
        tx.begin()
    panel_ctx = dict(ctx)
    panel_ctx.update({"selection": list(picks), "body": body})
    open_fillet_panel(panel_ctx, None)
    return PANEL


def edit_fillet(feature):
    try:
        from hybriddesign.gui.panels import base as panels_base
        open_panel = panels_base.active_panel()
        if open_panel is not None:
            if getattr(open_panel, "feature", None) is feature:
                return True
            open_panel.reject()
    except Exception as exc:
        App.Console.PrintLog("[HD] could not close the open panel: %s\n" % exc)
    if Gui.Control.activeDialog():
        report_error(panel_open_error())
        return False
    doc = feature.Document
    ctx = context_gui.current(doc) or {"doc": doc}
    from hybriddesign.ops import fillet_feature
    tx = context_gui.Transaction(doc, "HD Edit Chamfer" if fillet_feature.is_hd_chamfer(feature) else "HD Edit Fillet")
    ctx.update({"selection": [], "sketch": None, "tx": tx, "commit": tx.commit, "abort": tx.abort})
    try:
        tx.at_ok()
        open_fillet_panel(ctx, feature)
    except Exception as exc:
        tx.abort()
        report_error(exc)
        return False
    return True


def run_chamfer(ctx):
    doc = ctx["doc"]
    picks = selection.picks(doc)
    body, _elements = _fillet_target(ctx, picks)
    tx = ctx["tx"]
    if not tx.open:
        tx.begin()
    panel_ctx = dict(ctx)
    panel_ctx.update({"selection": list(picks), "body": body})
    open_fillet_panel(panel_ctx, None, chamfer=True)
    return PANEL


def seam_before_fillet(alias):
    doc = App.ActiveDocument
    if doc is None:
        return True
    try:
        seam = _seam()
        if seam.kernel_fillets_through_seams():
            return True
        picked, plans = [], []
        for pick in selection.picks(doc):
            if not pick.element.startswith("Edge"):
                continue
            body, edge_name = body_element(pick)
            picked.append((body, edge_name))
            plan = seam.plan_for_edge(body, edge_name, STOCK_FILLET_RADIUS)
            if plan.needed:
                plans.append((body, edge_name, plan))
        if not plans:
            return True
    except Exception as exc:
        log("the seam pre-flight could not read the selection (%s); the stock fillet runs" % exc)
        return True
    body, edge_name, plan = plans[0]
    text = "%s\n\nWhat should happen?" % plan.message
    if not plan.possible:
        App.Console.PrintWarning("[HD] %s\n" % plan.message)
        return True
    answer = ask_seam("Fillet", text, [MOVE_FIRST, FILLET_ANYWAY, CANCEL_SEAM])
    if answer == CANCEL_SEAM:
        return False
    if answer != MOVE_FIRST:
        App.Console.PrintMessage("[HD] the seam was left where it is; the fillet may be wrong "
                                 "(measured: at d <= r it removes about 2.15x the right material "
                                 "and still reports success)\n")
        return True

    keys = [(pick_body, name, seam.element_key(pick_body.Shape, name))
            for pick_body, name in picked]
    tx = context_gui.Transaction(doc, "HD Move Seam")
    tx.begin()
    try:
        result = seam.move_seam(body, plan.face_name, edge_name=edge_name,
                                radius=STOCK_FILLET_RADIUS, transaction=False)
    except Exception as exc:
        tx.abort()
        report_error(exc)
        return False
    if not result.ok:
        tx.abort()
        report_error(HDError(result.message))
        return False
    tx.commit()
    App.Console.PrintMessage("[HD] %s\n" % result.message)

    Gui.Selection.clearSelection()
    renamed = []
    for pick_body, name, key in keys:
        found, distance = seam.match_edge(pick_body.Shape, key)
        if found is None:
            App.Console.PrintWarning("[HD] %s is gone after the turn and was not re-selected\n" % name)
            continue
        Gui.Selection.addSelection(doc.Name, pick_body.Name, found)
        if found != name:
            renamed.append("%s -> %s (%.1e mm)" % (name, found, distance))
    if renamed:
        App.Console.PrintMessage("[HD] the picked edge was renamed by the turn: %s\n"
                                 % ", ".join(renamed))

    still = []
    for pick_body, name, key in keys:
        found, _distance = seam.match_edge(pick_body.Shape, key)
        if found is None:
            continue
        left = seam.edge_meets_seam(pick_body.Shape, found, STOCK_FILLET_RADIUS)
        if left is not None and left.blocked:
            still.append("%s (%.6f mm from the seam of %s)"
                         % (found, left.distance, left.seam.face_name))
    if still:
        App.Console.PrintWarning("[HD] still in the way of a %.3f mm fillet: %s\n"
                                 % (STOCK_FILLET_RADIUS, ", ".join(still)))
    return True


def register_all():
    reg = register
    takeovers = stock_takeovers(Gui.listCommands())

    reg(Composite("HD_NewComponent", "New Component", run_new_component, "Create a component (App::Part) and activate its body", needs_doc=False))
    reg(Composite("HD_SaveToFile", "Save to File", run_save_to_file, "Save the selected component or body to a FreeCAD file of its own; a link takes its place in this design, its joints hold the link"))
    reg(Composite("HD_TransformToComponent", "Transform to Component", run_transform_to_component, "Turn the selected body into a component, where the body already sits"))
    reg(Composite("HD_NewBody", "New Body", run_new_body, "Create a body in the active component", needs_doc=False))
    reg(Composite("HD_CreateSketch", "Create Sketch", run_create_sketch, "Sketch on any face or plane, even of another body; a face's edges come in as reference geometry", finish_sketch=True, needs_doc=False))
    reg(Composite("HD_Extrude", "Extrude", _panel("extrude_panel"), "Extrude: Join / Cut / New Body, Objects To Cut", "E", finish_sketch=True))
    reg(Composite("HD_Revolve", "Revolve", _panel("revolve_panel"), "Revolve: profile regions about an axis; One Side / Two Sides / Symmetric; Join / Cut / Intersect / New Body / New Component", finish_sketch=True))
    reg(Composite("HD_Hole", "Hole", _panel("hole_panel"), "Hole on a face at a point, threads and counterbores", "H", finish_sketch=True))

    from hybriddesign.gui import occurrence_only
    here = occurrence_only.stock_before
    reg(Alias("HD_Sweep", "PartDesign_AdditivePipe", "Sweep", before=here))
    reg(Alias("HD_Loft", "PartDesign_AdditiveLoft", "Loft", before=here))
    reg(Alias("HD_Box", "PartDesign_CompPrimitiveAdditive", "Box", index=0, before=here))
    reg(Alias("HD_Cylinder", "PartDesign_CompPrimitiveAdditive", "Cylinder", index=1, before=here))
    reg(Alias("HD_Sphere", "PartDesign_CompPrimitiveAdditive", "Sphere", index=2, before=here))
    reg(Alias("HD_Torus", "PartDesign_CompPrimitiveAdditive", "Torus", index=5, before=here))
    reg(Composite("HD_Coil", "Coil", _panel("coil_panel"), "Coil: a helix about an axis; Revolutions and Height / Revolutions and Pitch / Height and Pitch / Spiral; circular, square or triangular section; Join / Cut / New Body / New Component"))
    reg(Composite("HD_RectangularPattern", "Rectangular Pattern", _panel("pattern_panel", kind="rectangular"), "Pattern bodies (a body per copy) or features along a direction: Quantity, Distance, Spacing / Extent, Symmetric, Combine"))
    reg(Composite("HD_CircularPattern", "Circular Pattern", _panel("pattern_panel", kind="circular"), "Pattern bodies (a body per copy) or features about an axis: Quantity, Angle, Symmetric, Combine"))
    reg(Composite("HD_Mirror", "Mirror", _panel("pattern_panel", kind="mirror"), "Mirror bodies (a body per copy) or features about a plane or a flat face, Combine"))

    reg(Composite("HD_PressPull", "Press Pull", run_press_pull, "Face: move it (an extrude end or fillet: that feature; any other face or faces: Offset Face); edge: fillet; sketch: extrude", "Q", finish_sketch=True))

    reg(Composite("HD_Fillet", "Fillet", run_fillet, "Fillet: one feature, every edge on the common radius or on its own", accel="F", transaction=False))
    reg(Composite("HD_MoveSeam", "Move Seam", run_move_seam, "Turn the seam of a turned face out of a fillet's way, moving no material"))

    reg(Composite("HD_Chamfer", "Chamfer", run_chamfer, "Chamfer: one feature, every edge on the common size or on its own; the size that builds when it does not", transaction=False))

    reg(Alias("HD_StockChamfer", "PartDesign_Chamfer", "Chamfer (PartDesign)", before=occurrence_only.stock_before))
    reg(Composite("HD_Shell", "Shell", _panel("shell_panel"), "Shell: hollow a body, or open it by removing faces; inside, outside or both, sharp or rounded corners"))
    reg(Composite("HD_Draft", "Draft", _panel("draft_panel"), "Draft: tilt faces away from a fixed plane, pulling along its outside as Fusion does"))
    reg(Composite("HD_Scale", "Scale", _panel("scale_panel"), "Scale bodies about a point, uniformly or per axis, as a feature of each body"))
    reg(Composite("HD_Combine", "Combine", _panel("combine_panel"), "Join / Cut / Intersect bodies, Keep Tools"))
    reg(Composite("HD_SplitBody", "Split Body", _panel("split_panel"), "Split a body with a plane, a face or another body: every piece becomes a body, Extend Splitting Tool"))
    reg(Composite("HD_Move", "Move/Copy", run_move, "Move or copy a component or a body: Free Move, Translate, Rotate, Point to Point, Point to Position, Set Pivot, Create Copy. To move faces use Press Pull", "M"))
    reg(Utility("HD_Copy", "Copy", _copy_part, "Copy the selected parts (Ctrl+C): Paste places one more of each", needs_doc=True))
    reg(Utility("HD_Paste", "Paste", _paste_part, "Paste the copied parts (Ctrl+V): Move/Copy opens on them with Create Copy on", needs_doc=True))
    reg(Alias("HD_Align", "Std_Alignment", "Align", needs=("Align needs exactly two parts of this file", "Select two bodies or components: the first stays, the second is moved onto it. A part linked from another file is placed with Joint or Move")))
    reg(Alias("HD_ToggleSuppress", "Std_ToggleSuppress", "Toggle Suppressed", "Leave the selected operation out of its part, or count it again", before=lambda alias: __import__("hybriddesign.gui.timeline", fromlist=["before_toggle"]).before_toggle(alias)))
    reg(Alias("HD_Delete", "Std_Delete", "Delete", before=lambda alias: __import__("hybriddesign.gui.stock_guards", fromlist=["before_delete"]).before_delete(alias), quiet_when_inactive=True, in_dialogs=True))
    reg(Composite("HD_DeleteFace", "Delete Face", run_delete_face, "Delete Face: the picked faces go and the body heals, the faces around them extended (Del on faces picked in the 3D view)"))
    reg(Composite("HD_Remove", "Remove", run_remove,"Remove bodies from the design and keep the operation: a Remove feature ends each body, delete it to bring the body back"))
    reg(Composite("HD_Appearance", "Appearance", run_appearance, "Appearance: a palette of twelve pastels; click a swatch to colour the selection, or drag one onto a part in the 3D view or onto its row in the tree", "A", transaction=False))
    reg(Composite("HD_ChangeParameters", "Change Parameters", run_change_parameters, "The user's parameters in a table: a name, a number or a formula, a comment. Write Parameters.<name> in the formula of a dimension", transaction=False))

    reg(Composite("HD_ComputeAll", "Compute All", run_compute_all, "Recompute the document, refusing a model a recompute would corrupt", transaction=False))
    reg(Composite("HD_CleanReferences", "Clean References", run_clean_references, "Remove unused automatic cross-body references"))
    reg(Composite("HD_TreeShowAllFiles", "Show All Open Files", run_tree_show_all_files, "Model tree: show every open file at the top, or only the main files - the part files an assembly loaded stay under its links (the default)", needs_doc=False, transaction=False))
    reg(Composite("HD_RestoreDisplayQuality", "Restore Display Quality", run_restore_display_quality, "Put the document's own display quality back where an earlier session left a coarse one, and refine those parts", transaction=False))

    reg(Composite("HD_Joint", "Joint", _panel("joint_panel"), "Joint between two components", "J"))
    reg(Composite("HD_AsBuiltJoint", "As-built Joint", _panel("joint_panel", as_built=True), "Joint that keeps the current positions"))
    reg(Alias("HD_JointOrigin", "PartDesign_CoordinateSystem", "Joint Origin", before=here))
    reg(Composite("HD_Ground", "Ground", run_ground, "Toggle grounding of the selected component"))
    reg(Composite("HD_MoveToComponent", "Move to Component", run_move_to_component, "Move a component into another component, keeping its position and its joints"))
    reg(Composite("HD_NewSubAssembly", "New Sub-assembly", run_new_subassembly, "Create a sub-assembly in the active component and activate it", transaction=False))
    reg(Composite("HD_ConvertToSubAssembly", "Convert to Sub-assembly", run_convert_to_subassembly, "Move the selected components into a new sub-assembly, keeping their joints working", transaction=False))
    from hybriddesign.gui import assembly_tools
    asm = {"enter": assembly_tools.enter, "ran": assembly_tools.ran}
    reg(Alias("HD_DriveJoints", "Assembly_CreateSimulation", "Drive Joints", **asm))
    reg(Alias("HD_ExplodedView", "Assembly_CreateView", "Exploded View", **asm))
    reg(Composite("HD_Solve", "Solve", run_solve, "Solve every assembly of the document, innermost first, and report what it did"))

    reg(Composite("HD_OffsetPlane", "Offset Plane", _panel("construct_panel", kind="offset_plane"), "Plane offset from a face"))
    reg(Composite("HD_PlaneAtAngle", "Plane at Angle", _panel("construct_panel", kind="plane_at_angle"), "Plane through an edge or an axis, turned from a reference plane"))
    reg(Composite("HD_Midplane", "Midplane", _panel("construct_panel", kind="midplane"), "Plane between two parallel faces"))
    reg(Composite("HD_TangentPlane", "Tangent Plane", _panel("construct_panel", kind="tangent_plane"), "Plane tangent to a cylinder at a vertex"))
    reg(Composite("HD_ThreePointPlane", "Plane Through Three Points", _panel("construct_panel", kind="three_point_plane")))
    reg(Composite("HD_AxisCylinder", "Axis Through Cylinder", _panel("construct_panel", kind="axis_cylinder")))
    reg(Composite("HD_AxisEdge", "Axis Through Edge", _panel("construct_panel", kind="axis_edge")))
    reg(Composite("HD_AxisTwoPoints", "Axis Through Two Points", _panel("construct_panel", kind="axis_two_points")))
    reg(Composite("HD_PointVertex", "Point at Vertex", _panel("construct_panel", kind="point_vertex")))
    reg(Composite("HD_PointCenter", "Point at Center of Circle", _panel("construct_panel", kind="point_center")))

    reg(Alias("HD_Measure", "Std_Measure", "Measure", accel="I"))
    reg(Composite("HD_LevelHorizon", "Level Horizon", run_level_horizon, "Put the horizon back level without changing the view direction or the zoom (a NaviCube corner leaves it rolled by 35 degrees and the stock orbit never takes that out)", "Shift+H", transaction=False))
    reg(Composite("HD_Section", "Section", _panel("section_panel"), "Section view: cut the view with a clip plane instead of cutting the model - no objects in the tree, the cut faces capped and hatched in the background", transaction=False))
    reg(Alias("HD_SectionAnalysis", "Part_SectionCut", "Section Analysis"))
    reg(Alias("HD_CheckGeometry", "Part_CheckGeometry", "Check Geometry"))
    reg(Composite("HD_EdgeTolerance", "Check Edge Tolerances", run_edge_tolerance, "Check Edge Tolerances: for the selected edges (or the body), a proven bound of the gap between the 3D curve and the p-curve on each face, against the tolerance stored in the edge; tens of times costlier than an ordinary check, so it runs only on command", transaction=False))
    reg(Composite("HD_CenterOfMass", "Center of Mass", run_center_of_mass, "Print centre of mass and volume", transaction=False))
    reg(Composite("HD_Interference", "Interference", run_interference, "Find the parts that overlap and by how much - computed in the background, the model stays live", transaction=False))

    reg(Composite("HD_StopFollowing", "Stop Following the Other File", run_stop_following, "The selected sketch keeps the shape it took from a part of another file, and does not need that file any more", transaction=False))
    reg(Toggle("HD_FollowOtherFiles", "Follow Parts of Other Files", _follow_enabled, _follow_set, "Create Sketch on a face of a part that has a file of its own: on - the sketch follows the shape of that part, and this part's file needs that file: keep them together; off - it takes a copy of the face"))
    reg(Toggle("HD_ToggleGrid", "Layout Grid", _grid_enabled, _grid_set, "Fusion's layout grid on the ground of every 3D view, and the grid of a sketch in edit"))

    reg(Indicator("HD_ExactGeometry"))

    reg(Utility("HD_Review", "Review", _review_run, "Review: a remark on the model, FreeCAD or HybridDesign - pictures of the window and the view to draw on, the selection, the open panel, the last actions and FreeCAD.log, a checked copy of the document; works with a task panel open and inside a sketch", accel="F8"))
    reg(Utility("HD_ReviewParts", "Review Parts", _review_parts, "Review Parts (R outside a sketch): pin notes on faces and edges of any part in the 3D view, draw on it what should be done, send it to the agent; one colour of strokes is one task for the agent", needs_doc=True))
    reg(Utility("HD_CommandSearch", "Command Search", _command_search, "Search any command by name and run it (S, as in Fusion): words in any order, HybridDesign's and recent ones first"))
    reg(Utility("HD_Configurations", "Configurations", _configurations, "Configurations: named sets of the design's parameter values (HG15 / HG20...) - apply one, save the current values as one", needs_doc=True))
    reg(Utility("HD_BOM", "Bill of Materials", _bom, "Bill of materials: every part of the design once with its quantity (through sub-assemblies, links and arrays), file, material and volume; Save CSV", needs_doc=True))
    reg(Utility("HD_ReviewList", "Reviews", _review_list, "Reviews: the remarks of the review box - status, export to one ZIP for sending, import"))
    reg(Toggle("HD_AgentAccess", "Agent Access", _agent_access_enabled, _agent_access_set, "Agent Access: Claude Code in a terminal sees this HybridCAD's live scene - documents, tree, parameters, faces, selection, the view, the remarks - read only, over MCP on 127.0.0.1 with a token; the line to register it goes to the Report view and the clipboard"))
    reg(Utility("HD_AgentSetup", "Set Up Agent and Voice", _agent_setup, "Set Up Agent and Voice: the window of the review's agent - sign in to Claude, choose the model, say what the agent may do, check that it answers; voice input and the access from your terminal; installs what is missing"))
    reg(Toggle("HD_ReviewMarkers", "Review Pins", _review_markers_enabled, _review_markers_set, "Red pins at the places of the open remarks in the 3D view; a click on a pin opens the remark"))
    reg(Toggle("HD_ToggleDynamicDisplay", "Dynamic Display", _dynamic_display_enabled, _dynamic_display_set, "Tessellate every visible part for its size on screen (chord error under half a pixel), refined when the camera stops; small and far parts get few triangles. Nothing is written into the model"))
    reg(Toggle("HD_ToggleRealistic", "Realistic Display", _realistic_enabled, _realistic_set, "The document in front, as long as it is open: physically based materials, a soft studio light, tone mapping and faint tangent edges - or FreeCAD's classic picture. Works in orthographic and perspective views; nothing is written into the model"))

    if "HD_Home" not in takeovers:
        reg(Composite("HD_Home", "Home", run_home, "Fit the whole visible design and look at it from the default isometric corner", transaction=False))
    reg(Composite("HD_ImportStep", "Import STEP", run_import_step, "Import a STEP, IGES or BREP file - STEP preselected - and heal it into bodies"))
    reg(Composite("HD_InsertDerive", "Insert Derive", run_insert_derive, "Link a component from another file"))
    reg(Alias("HD_InsertMesh", "Std_Import", "Insert Mesh"))
    reg(Alias("HD_InsertSVG", "Std_Import", "Insert SVG / DXF"))
    reg(Composite("HD_Canvas", "Canvas", run_canvas, "Image plane on a face"))
    reg(Composite("HD_ConvertImports", "Convert Imports to Bodies", run_convert_imports, "Every imported STEP, IGES or BREP part becomes a body: healed exactly, in a component, where it stands"))
    reg(Composite("HD_MakeIndependent", "Make Independent", run_make_independent, "The selected occurrence of a part gets a part of its own (its own file, or its own body); the other occurrences stay as they are"))
    reg(Composite("HD_EditExtrude", "Edit Extrude", lambda ctx: __import__("hybriddesign.gui.edit_extrude", fromlist=["run"]).run(ctx), "Edit Extrude: reopen the Extrude panel on an Extrude, a Pad or a Pocket; OK changes that feature, its operation included (also a double click on it)", transaction=False))
    reg(Composite("HD_EditFeature", "Edit Feature", lambda ctx: __import__("hybriddesign.gui.edit_extrude", fromlist=["run"]).run_feature(ctx), "Edit Feature: the panel of a Revolve, a Draft, a Combine, a Coil, a Fillet or a Chamfer on one that is there; OK changes that feature (also a double click on it)", transaction=False))
    reg(Composite("HD_EditHole", "Edit Hole", lambda ctx: __import__("hybriddesign.gui.edit_extrude", fromlist=["run"]).run_hole(ctx), "Edit Hole: the Hole panel on a hole that is there; OK changes its type and sizes (also a double click on it)", transaction=False))
    reg(Composite("HD_EditPattern", "Edit Pattern", lambda ctx: __import__("hybriddesign.gui.edit_extrude", fromlist=["run"]).run_pattern(ctx), "Edit Pattern: the panel of a pattern or a mirror on one that is there; OK changes its numbers, its direction and what it repeats (also a double click on it)", transaction=False))
    reg(Composite("HD_EditPlane", "Edit Offset Plane", lambda ctx: __import__("hybriddesign.gui.edit_extrude", fromlist=["run"]).run_plane(ctx), "Edit Offset Plane: another distance for a construction plane (also a double click on it)", transaction=False))
    reg(Composite("HD_EditSplit", "Edit Split Body", lambda ctx: __import__("hybriddesign.gui.edit_extrude", fromlist=["run"]).run_split(ctx), "Edit Split Body: another plane, face or body for a split that is there; every piece keeps a body (also a double click on it)", transaction=False))
    reg(Composite("HD_OpenOriginal", "Open Original File", run_open_original, "Open the part file the selected component links to, in a tab of its own", transaction=False))

    for method in support_methods.METHODS:
        register(Composite(support_methods.command_name(method), method["name"], _support_runner(method["id"]), method["tooltip"], needs_doc=False,
                           transaction=False))

    reg(Alias("HD_Sketch_Line", "Sketcher_CreatePolyline", "Line", accel="L"))
    reg(Alias("HD_Sketch_Rectangle", "Sketcher_CreateRectangle", "Rectangle", accel="R", outside=_review_parts))
    reg(Alias("HD_Sketch_RectangleCenter", "Sketcher_CreateRectangle_Center", "Center Rectangle"))
    reg(Composite("HD_Sketch_RectangleThreePoint", "3-Point Rectangle", _sketch_tool("run_rectangle_3point"), "3-Point Rectangle: two corners give one side, the third the other", cmd_type="ForEdit"))
    reg(Alias("HD_Sketch_Circle", "Sketcher_CreateCircle", "Circle", accel="C"))
    reg(Alias("HD_Sketch_CircleThreePoint", "Sketcher_Create3PointCircle", "3-Point Circle"))
    reg(Alias("HD_Sketch_Arc", "Sketcher_Create3PointArc", "Arc"))
    reg(Alias("HD_Sketch_ArcCenter", "Sketcher_CreateArc", "Center Point Arc"))
    reg(Composite("HD_Sketch_ArcTangent", "Tangent Arc", _sketch_tool("run_tangent_arc"), "Tangent Arc from the end of a line or an arc", cmd_type="ForEdit"))
    reg(Alias("HD_Sketch_Polygon", "Sketcher_CreateHexagon", "Polygon"))
    reg(Alias("HD_Sketch_Ellipse", "Sketcher_CreateEllipseByCenter", "Ellipse"))
    reg(Alias("HD_Sketch_Slot", "Sketcher_CreateSlot", "Slot"))

    reg(Alias("HD_Sketch_Spline", "Sketcher_CreateBSplineByInterpolation", "Spline", before=_arm_spline_closure))
    reg(Alias("HD_Sketch_SplineControlPoint", "Sketcher_CreateBSpline", "Control Point Spline", before=_disarm_spline_closure))
    reg(Composite("HD_CloseSpline", "Close Spline", _run_close_spline, "Close Spline: the closure of a B-spline, smooth (periodic) or sharp", transaction=False, cmd_type="ForEdit"))
    reg(Alias("HD_Sketch_Point", "Sketcher_CreatePoint", "Point"))
    reg(Alias("HD_Sketch_Mirror", "Sketcher_Symmetry", "Mirror", before=_sketch_associative))
    reg(Composite("HD_Sketch_RectangularPattern", "Rectangular Pattern", _sketch_pattern("rectangular"), "Rectangular pattern in a sketch: constrained copies, a step in two directions", transaction=False, cmd_type="ForEdit"))
    reg(Composite("HD_Sketch_CircularPattern", "Circular Pattern", _sketch_pattern("circular"), "Circular pattern in a sketch: constrained copies around a centre", transaction=False, cmd_type="ForEdit"))
    reg(Composite("HD_Sketch_PathPattern", "Path Pattern", _sketch_pattern("path"), "Path pattern in a sketch: constrained copies along a curve or a chain", transaction=False, cmd_type="ForEdit"))
    reg(Composite("HD_Sketch_EditPattern", "Edit Pattern", run_sketch_edit_pattern, "Edit a sketch pattern: select its source, a copy or a helper line - the panel opens with the pattern's values, OK makes the copies again", transaction=False, cmd_type="ForEdit"))
    reg(Alias("HD_Sketch_Move", "Sketcher_Translate", "Move/Copy"))
    reg(Alias("HD_Sketch_Rotate", "Sketcher_Rotate", "Rotate"))
    reg(Composite("HD_Sketch_Project", "Project", run_project, "Project geometry of any body into the sketch", "P", transaction=False, cmd_type="ForEdit"))
    reg(Composite("HD_Sketch_Intersect", "Intersect", _sketch_tool("run_intersect"), "Intersect: where the sketch plane cuts the picked bodies, in one pick", cmd_type="ForEdit"))
    reg(Alias("HD_Sketch_Fillet", "Sketcher_CreateFillet", "Fillet"))
    reg(Alias("HD_Sketch_Trim", "Sketcher_Trimming", "Trim", accel="T"))
    reg(Alias("HD_Sketch_Extend", "Sketcher_Extend", "Extend"))
    reg(Composite("HD_Sketch_Break", "Break", _sketch_tool("run_break"), "Break: cut lines and arcs where other curves cross them", cmd_type="ForEdit"))
    reg(Alias("HD_Sketch_Offset", "Sketcher_Offset", "Offset", accel="O", before=_sketch_associative))
    reg(Alias("HD_Sketch_Scale", "Sketcher_Scale", "Scale"))
    reg(Alias("HD_Sketch_Dimension", "Sketcher_Dimension", "Sketch Dimension", accel="D"))
    reg(ConstructionAlias("HD_Sketch_Construction", "Sketcher_ToggleConstruction", "Construction", CONSTRUCTION_TIP, accel="X"))
    reg(Alias("HD_Sketch_LookAt", "Sketcher_ViewSketch", "Look At"))
    reg(Alias("HD_Sketch_Finish", "Sketcher_LeaveSketch", "Finish Sketch"))
    reg(Alias("HD_Sketch_Coincident", "Sketcher_ConstrainCoincidentUnified", "Coincident"))
    reg(Alias("HD_Sketch_Tangent", "Sketcher_ConstrainTangent", "Tangent"))
    reg(Alias("HD_Sketch_Equal", "Sketcher_ConstrainEqual", "Equal"))
    reg(Alias("HD_Sketch_Parallel", "Sketcher_ConstrainParallel", "Parallel"))
    reg(Alias("HD_Sketch_Perpendicular", "Sketcher_ConstrainPerpendicular", "Perpendicular"))
    reg(Alias("HD_Sketch_HorVer", "Sketcher_ConstrainHorVer", "Horizontal/Vertical"))
    reg(Alias("HD_Sketch_Symmetric", "Sketcher_ConstrainSymmetric", "Symmetry"))
    reg(Composite("HD_Sketch_Fix", "Fix", _sketch_tool("run_fix"), "Fix: one Block constraint and no dimensions", cmd_type="ForEdit"))
    reg(Composite("HD_Sketch_MidPoint", "MidPoint", _sketch_tool("run_midpoint"), "MidPoint: a point in the middle of a line", cmd_type="ForEdit"))
    reg(Composite("HD_Sketch_Concentric", "Concentric", _sketch_tool("run_concentric"), "Concentric: circles and arcs share a centre", cmd_type="ForEdit"))
    reg(Composite("HD_Sketch_Collinear", "Collinear", _sketch_tool("run_collinear"), "Collinear: two lines on one line", cmd_type="ForEdit"))
    reg(Alias("HD_Sketch_PointOnObject", "Sketcher_ConstrainPointOnObject", "Point on object"))

    reg(Utility("HD_NewDrawing", "New Drawing", _new_drawing, "New Drawing: the sheet of the selected part - views, dimensions, title block by ESKD - in a tab beside the 3D view; opens the one the project has in its folder DrawDocs", needs_doc=True))
    reg(Utility("HD_UpdateDrawing", "Update Drawing", _update_drawing, "Update Drawing: draw the sheet in front again from the part as it is now", needs_doc=True))
    reg(Utility("HD_SheetMove", "Move on the Sheet", _sheet_by_hand("move"), "Move on the Sheet: the mouse drags what stands on the sheet in front - a size, a callout, a view by one of its lines - and lays any other tool down", needs_doc=True))
    reg(Utility("HD_SheetTolerance", "Tolerance of a Size", _sheet_by_hand("tolerance"), "Tolerance of a Size: type it for the size that is taken on the sheet - H7, \u00b10,1, +0,2/0; a double click on the size does the same", needs_doc=True))
    reg(Utility("HD_SheetHide", "Take Off the Sheet", _sheet_by_hand("hide"), "Take Off the Sheet: the sizes, callouts and notes that are taken (Delete); Show All brings them back", needs_doc=True))
    reg(Utility("HD_SheetShowAll", "Show All Taken Off", _sheet_by_hand("show"), "Show All Taken Off: all that was taken off the sheet in front stands on it again", needs_doc=True))
    reg(Utility("HD_SheetPutBack", "Put Back", _sheet_by_hand("back"), "Put Back: what is taken goes where the program had placed it, all that was moved by hand when nothing is taken", needs_doc=True))
    reg(Utility("HD_SheetUndo", "Undo on the Sheet", _sheet_by_hand("undo"), "Undo on the Sheet: take back the last change by hand on the sheet in front (Ctrl+Z on the sheet); the model stays as it is", needs_doc=True))
    reg(Utility("HD_SheetRedo", "Redo on the Sheet", _sheet_by_hand("redo"), "Redo on the Sheet: do the change by hand again that was taken back last (Ctrl+Y on the sheet)", needs_doc=True))
    reg(Utility("HD_SheetRoughness", "Surface Roughness", _sheet_roughness, "Surface Roughness: a sign on a surface of the sheet in front - click a line of the part, an extension line or a callout; Esc ends", needs_doc=True))
    reg(Utility("HD_SheetNote", "Note on the Sheet", _sheet_note, "Note on the Sheet: words on a leader from a surface, or by themselves beside the part", needs_doc=True))
    reg(Utility("HD_ExportDrawingPDF", "Save Drawing as PDF", _drawing_as_pdf, "Save Drawing as PDF: the sheet in front, in its true size", needs_doc=True))
    reg(Utility("HD_ExportDrawingDXF", "Save Drawing as DXF", _drawing_as_dxf, "Save Drawing as DXF: the sheet in front for another CAD or a shop, 1 unit = 1 mm of the paper", needs_doc=True))
    _step_back(takeovers)
    for name in takeovers:
        App.Console.PrintLog("[HD] %s is not registered: FreeCAD's %s does the job\n" % (name, STOCK_TAKES_OVER[name]))


MENU_ONLY = [
    ("Modify", ["HD_ComputeAll", "HD_CleanReferences", "HD_MakeIndependent", "HD_OpenOriginal", "HD_EditExtrude",
                "HD_EditFeature", "HD_EditHole", "HD_EditPattern", "HD_EditPlane", "HD_EditSplit", "HD_StockChamfer",
                "HD_ToggleSuppress", "HD_StopFollowing"]),
    ("Display", ["HD_RestoreDisplayQuality", "HD_TreeShowAllFiles", "HD_CommandSearch"]),

    ("Inspect", ["HD_EdgeTolerance", "HD_ExactGeometry"]),
]

MENU_ONLY_NAMES = tuple(n for _title, names in MENU_ONLY for n in names)


SUPPORT_COMMANDS = [support_methods.command_name(m) for m in support_methods.METHODS]

TOOLBARS = [
    ("HD Create", ["HD_NewComponent", "HD_NewBody", "HD_CreateSketch", "Separator", "HD_Extrude", "HD_Revolve", "HD_Hole",
                   "HD_Sweep", "HD_Loft", "Separator", "HD_Box", "HD_Cylinder", "HD_Sphere", "HD_Torus", "HD_Coil",
                   "Separator", "HD_RectangularPattern", "HD_CircularPattern", "HD_Mirror"]),
    ("HD Modify", ["HD_PressPull", "HD_Fillet", "HD_MoveSeam", "HD_Chamfer", "HD_Shell", "HD_Draft", "HD_Scale",
                   "HD_Combine", "HD_SplitBody", "Separator", "HD_Move", "HD_Copy", "HD_Paste", "HD_Align", "HD_Delete", "HD_DeleteFace",
                   "HD_Remove", "HD_Appearance",
                   "HD_ChangeParameters", "HD_Configurations"]),
    ("HD Assembly", ["HD_TransformToComponent", "HD_SaveToFile", "HD_Joint", "HD_AsBuiltJoint", "HD_JointOrigin", "HD_Ground", "HD_MoveToComponent",
                     "HD_NewSubAssembly", "HD_ConvertToSubAssembly", "HD_DriveJoints", "HD_ExplodedView", "HD_BOM",
                     "HD_Solve"]),
    ("HD Support Geometry", ["HD_OffsetPlane", "HD_PlaneAtAngle", "HD_Midplane", "HD_TangentPlane", "HD_ThreePointPlane",
                      "HD_AxisCylinder", "HD_AxisEdge", "HD_AxisTwoPoints", "HD_PointVertex", "HD_PointCenter"]),
    ("HD Measurements", ["HD_Measure", "HD_Section", "HD_SectionAnalysis", "HD_CheckGeometry",
                         "HD_CenterOfMass", "HD_Interference", "HD_FollowOtherFiles", "HD_ToggleGrid", "HD_ToggleDynamicDisplay", "HD_ToggleRealistic", "HD_Home",
                         "HD_LevelHorizon"]),
    ("HD Review", ["HD_Review", "HD_ReviewParts", "HD_ReviewList", "HD_ReviewMarkers", "HD_AgentAccess",
                   "HD_AgentSetup"]),
    ("HD Imports", ["HD_ImportStep", "HD_InsertDerive", "HD_InsertMesh", "HD_InsertSVG", "HD_Canvas",
                    "HD_ConvertImports"]),

    ("HD Support Project", SUPPORT_COMMANDS),
    ("HD DrawDocs", ["HD_NewDrawing", "HD_UpdateDrawing", "Separator", "HD_SheetMove", "HD_SheetTolerance", "HD_SheetHide", "HD_SheetShowAll",
                     "HD_SheetPutBack", "HD_SheetUndo", "HD_SheetRedo", "Separator", "HD_SheetRoughness", "HD_SheetNote", "Separator",
                     "HD_ExportDrawingPDF", "HD_ExportDrawingDXF"]),
    ("HD Sketch", ["HD_Sketch_Line", "HD_Sketch_Rectangle", "HD_Sketch_RectangleCenter", "HD_Sketch_RectangleThreePoint",
                   "HD_Sketch_Circle", "HD_Sketch_CircleThreePoint", "HD_Sketch_Arc", "HD_Sketch_ArcCenter",
                   "HD_Sketch_ArcTangent", "HD_Sketch_Polygon", "HD_Sketch_Ellipse", "HD_Sketch_Slot", "HD_Sketch_Spline",
                   "HD_Sketch_SplineControlPoint", "HD_CloseSpline", "HD_Sketch_Point", "Separator",
                   "HD_Sketch_Mirror", "HD_Sketch_RectangularPattern", "HD_Sketch_CircularPattern", "HD_Sketch_PathPattern",
                   "HD_Sketch_EditPattern", "HD_Sketch_Project",
                   "HD_Sketch_Intersect", "Separator", "HD_Sketch_Fillet", "HD_Sketch_Trim", "HD_Sketch_Extend",
                   "HD_Sketch_Break", "HD_Sketch_Offset", "HD_Sketch_Scale", "HD_Sketch_Move", "HD_Sketch_Rotate",
                   "Separator", "HD_Sketch_Dimension",
                   "HD_Sketch_Construction", "HD_Sketch_LookAt", "HD_Sketch_Finish"]),
    ("HD Sketch Constraints", ["HD_Sketch_Coincident", "HD_Sketch_Tangent", "HD_Sketch_Equal", "HD_Sketch_Parallel",
                               "HD_Sketch_Perpendicular", "HD_Sketch_HorVer", "HD_Sketch_Symmetric", "HD_Sketch_Fix",
                               "HD_Sketch_MidPoint", "HD_Sketch_Concentric", "HD_Sketch_Collinear",
                               "HD_Sketch_PointOnObject"]),
]


RIBBON_SOLID_TAB = "SOLID"
RIBBON_SKETCH_TAB = "SKETCH"
RIBBON_DRAWDOCS_TAB = "DRAWDOCS"

RIBBON_SUPPORT_TAB = "SUPPORT PROJECT"


RIBBON_SHORT_LABELS = {
    "HD_ThreePointPlane": QT_TRANSLATE_NOOP("HybridDesign", "3-Point Plane"),
    "HD_PointCenter": QT_TRANSLATE_NOOP("HybridDesign", "Circle Center"),
    "HD_ConvertToSubAssembly": QT_TRANSLATE_NOOP("HybridDesign", "To Sub-asm"),
    "HD_AxisTwoPoints": QT_TRANSLATE_NOOP("HybridDesign", "2-Point Axis"),
    "HD_AxisCylinder": QT_TRANSLATE_NOOP("HybridDesign", "Cylinder Axis"),
    "HD_RectangularPattern": QT_TRANSLATE_NOOP("HybridDesign", "Rect Pattern"),
    "HD_Sketch_RectangularPattern": QT_TRANSLATE_NOOP("HybridDesign", "Rect Pattern"),
    "HD_Sketch_CircularPattern": QT_TRANSLATE_NOOP("HybridDesign", "Circ Pattern"),
    "HD_Sketch_PathPattern": QT_TRANSLATE_NOOP("HybridDesign", "Path"),
    "HD_Sketch_EditPattern": QT_TRANSLATE_NOOP("HybridDesign", "Edit"),
    "HD_Sketch_HorVer": QT_TRANSLATE_NOOP("HybridDesign", "Horiz/Vert"),
    "HD_MoveToComponent": QT_TRANSLATE_NOOP("HybridDesign", "Move to Comp"),
    "HD_TransformToComponent": QT_TRANSLATE_NOOP("HybridDesign", "To Component"),
    "HD_SaveToFile": QT_TRANSLATE_NOOP("HybridDesign", "To File"),
    "HD_ChangeParameters": QT_TRANSLATE_NOOP("HybridDesign", "Parameters"),

    "HD_PressPull": QT_TRANSLATE_NOOP("HybridDesign", "Pull"),
    "HD_AxisEdge": QT_TRANSLATE_NOOP("HybridDesign", "Edge Axis"),
    "HD_Sketch_Dimension": QT_TRANSLATE_NOOP("HybridDesign", "Dimension"),
    "HD_Sketch_PointOnObject": QT_TRANSLATE_NOOP("HybridDesign", "Point on Obj"),

    "HD_Sketch_Polygon": QT_TRANSLATE_NOOP("HybridDesign", "Polygon"),
    "HD_Sketch_RectangleCenter": QT_TRANSLATE_NOOP("HybridDesign", "Center Rectangle"),
    "HD_Sketch_CircleThreePoint": QT_TRANSLATE_NOOP("HybridDesign", "3-Point Circle"),
    "HD_Sketch_ArcCenter": QT_TRANSLATE_NOOP("HybridDesign", "Center Point Arc"),
    "HD_Sketch_SplineControlPoint": QT_TRANSLATE_NOOP("HybridDesign", "Control Point Spline"),
    "HD_NewSubAssembly": QT_TRANSLATE_NOOP("HybridDesign", "New Sub-asm"),
    "HD_SectionAnalysis": QT_TRANSLATE_NOOP("HybridDesign", "Section Cut"),
    "HD_LevelHorizon": QT_TRANSLATE_NOOP("HybridDesign", "Level Horizon"),
    "HD_CheckGeometry": QT_TRANSLATE_NOOP("HybridDesign", "Check Geom"),
    "HD_CenterOfMass": QT_TRANSLATE_NOOP("HybridDesign", "Center of Mass"),
    "HD_Interference": QT_TRANSLATE_NOOP("HybridDesign", "Interference"),
    "HD_CleanReferences": QT_TRANSLATE_NOOP("HybridDesign", "Clean Refs"),
    "HD_Sketch_Construction": QT_TRANSLATE_NOOP("HybridDesign", "Construction"),
    "HD_Sketch_Perpendicular": QT_TRANSLATE_NOOP("HybridDesign", "Perpendicular"),
    "HD_TangentPlane": QT_TRANSLATE_NOOP("HybridDesign", "Tangent Plane"),
    "HD_OffsetPlane": QT_TRANSLATE_NOOP("HybridDesign", "Offset Plane"),
    "HD_PlaneAtAngle": QT_TRANSLATE_NOOP("HybridDesign", "Angled Plane"),
    "HD_PointVertex": QT_TRANSLATE_NOOP("HybridDesign", "Point"),
    "HD_InsertDerive": QT_TRANSLATE_NOOP("HybridDesign", "Derive"),
    "HD_ImportStep": QT_TRANSLATE_NOOP("HybridDesign", "Import STEP"),
    "HD_ConvertImports": QT_TRANSLATE_NOOP("HybridDesign", "Imports to Bodies"),
    "HD_AsBuiltJoint": QT_TRANSLATE_NOOP("HybridDesign", "As-Built Joint"),
    "HD_JointOrigin": QT_TRANSLATE_NOOP("HybridDesign", "Joint Origin"),
    "HD_DriveJoints": QT_TRANSLATE_NOOP("HybridDesign", "Drive Joints"),
    "HD_ExplodedView": QT_TRANSLATE_NOOP("HybridDesign", "Exploded View"),
    "HD_UpdateDrawing": QT_TRANSLATE_NOOP("HybridDesign", "Update"),
    "HD_SheetMove": QT_TRANSLATE_NOOP("HybridDesign", "Move"),
    "HD_SheetTolerance": QT_TRANSLATE_NOOP("HybridDesign", "Tolerance"),
    "HD_SheetHide": QT_TRANSLATE_NOOP("HybridDesign", "Take Off"),
    "HD_SheetShowAll": QT_TRANSLATE_NOOP("HybridDesign", "Show All"),
    "HD_SheetPutBack": QT_TRANSLATE_NOOP("HybridDesign", "Put Back"),
    "HD_SheetUndo": QT_TRANSLATE_NOOP("HybridDesign", "Undo"),
    "HD_SheetRedo": QT_TRANSLATE_NOOP("HybridDesign", "Redo"),
    "HD_SheetRoughness": QT_TRANSLATE_NOOP("HybridDesign", "Roughness"),
    "HD_SheetNote": QT_TRANSLATE_NOOP("HybridDesign", "Note"),
    "HD_ExportDrawingPDF": QT_TRANSLATE_NOOP("HybridDesign", "PDF"),
    "HD_ExportDrawingDXF": QT_TRANSLATE_NOOP("HybridDesign", "DXF"),
}


RIBBON_PROMOTED_PER_PANEL = 4

RIBBON = [
    (RIBBON_SOLID_TAB, [
        ("CREATE",
         ["HD_CreateSketch", "HD_Extrude", "HD_Revolve", "HD_Hole"],
         ["HD_Sweep", "HD_NewBody", "HD_Loft", "HD_Box", "HD_Cylinder",
          "HD_Sphere", "HD_Torus", "HD_Coil", "HD_RectangularPattern", "HD_CircularPattern",
          "HD_Mirror"]),
        ("MODIFY",
         ["HD_PressPull", "HD_Fillet", "HD_Chamfer", "HD_Move"],
         ["HD_MoveSeam", "HD_Shell", "HD_Draft", "HD_Scale", "HD_Combine", "HD_SplitBody",
          "HD_Copy", "HD_Paste", "HD_Align", "HD_Delete", "HD_DeleteFace", "HD_Remove"]),

        ("PROPERTY",
         ["HD_Appearance", "HD_ChangeParameters"],
         ["HD_Configurations"]),
        ("ASSEMBLY",
         ["HD_NewComponent", "HD_TransformToComponent", "HD_Joint", "HD_Ground", "HD_Solve"],
         ["HD_SaveToFile", "HD_AsBuiltJoint", "HD_JointOrigin", "HD_MoveToComponent", "HD_NewSubAssembly",
          "HD_ConvertToSubAssembly", "HD_DriveJoints", "HD_ExplodedView", "HD_BOM"]),
        ("SUPPORT GEOMETRY",
         ["HD_OffsetPlane", "HD_PlaneAtAngle", "HD_Midplane", "HD_TangentPlane"],
         ["HD_ThreePointPlane", "HD_AxisCylinder", "HD_AxisEdge", "HD_AxisTwoPoints",
          "HD_PointVertex", "HD_PointCenter"]),
        ("MEASUREMENTS / IMPORTS",
         ["HD_Home", "HD_LevelHorizon", "HD_Measure", "HD_Section", "HD_ToggleRealistic", "HD_ImportStep"],
         ["HD_SectionAnalysis", "HD_InsertDerive", "HD_FollowOtherFiles", "HD_Canvas", "HD_CenterOfMass", "HD_Interference", "HD_CheckGeometry", "HD_ToggleGrid",
          "HD_ToggleDynamicDisplay",
          "HD_InsertMesh", "HD_InsertSVG", "HD_ConvertImports"]),

        ("REVIEW",
         ["HD_Review"],
         ["HD_ReviewParts", "HD_ReviewList", "HD_ReviewMarkers", "HD_AgentAccess", "HD_AgentSetup"]),
    ]),
    (RIBBON_SKETCH_TAB, [
        ("CREATE",
         ["HD_Sketch_Line", "HD_Sketch_Rectangle", "HD_Sketch_Circle", "HD_Sketch_Dimension"],
         ["HD_Sketch_Arc", "HD_Sketch_Polygon", "HD_Sketch_Ellipse", "HD_Sketch_Slot",
          "HD_Sketch_Spline", "HD_Sketch_Point",

          "HD_Sketch_RectangleCenter", "HD_Sketch_RectangleThreePoint", "HD_Sketch_CircleThreePoint",
          "HD_Sketch_ArcCenter", "HD_Sketch_ArcTangent", "HD_Sketch_SplineControlPoint",
          "HD_CloseSpline"]),
        ("PATTERN",
         ["HD_Sketch_RectangularPattern", "HD_Sketch_CircularPattern", "HD_Sketch_PathPattern",
          "HD_Sketch_Mirror", "HD_Sketch_EditPattern"],
         []),
        ("PROJECT",
         ["HD_Sketch_Project", "HD_Sketch_Intersect", "HD_Sketch_Construction"],
         []),
        ("MODIFY",
         ["HD_Sketch_Fillet", "HD_Sketch_Trim", "HD_Sketch_Extend", "HD_Sketch_Offset"],
         ["HD_Sketch_Break", "HD_Sketch_Scale", "HD_Sketch_Move", "HD_Sketch_Rotate"]),
        ("CONSTRAINTS",
         ["HD_Sketch_Coincident", "HD_Sketch_HorVer", "HD_Sketch_Tangent",
          "HD_Sketch_Perpendicular"],
         ["HD_Sketch_Parallel", "HD_Sketch_Equal", "HD_Sketch_Symmetric", "HD_Sketch_Fix",
          "HD_Sketch_MidPoint", "HD_Sketch_Concentric", "HD_Sketch_Collinear",
          "HD_Sketch_PointOnObject"]),
        ("FINISH SKETCH",
         ["HD_Sketch_LookAt", "HD_Sketch_Finish"],
         []),
    ]),

    (RIBBON_DRAWDOCS_TAB, [
        ("DRAWING", ["HD_NewDrawing", "HD_UpdateDrawing"], []),
        ("EDIT", ["HD_SheetMove", "HD_SheetTolerance", "HD_SheetHide", "HD_SheetShowAll", "HD_SheetPutBack", "HD_SheetUndo", "HD_SheetRedo"], []),
        ("ANNOTATE", ["HD_SheetRoughness", "HD_SheetNote"], []),
        ("OUTPUT", ["HD_ExportDrawingPDF", "HD_ExportDrawingDXF"], []),
    ]),
    (RIBBON_SUPPORT_TAB, [
        ("DONATE", SUPPORT_COMMANDS, []),
    ]),
]

def ribbon_layout():
    return [(tab, [(panel, [ribbon_button_for(n, tab) for n in list(promoted) + list(overflow)])
                   for panel, promoted, overflow in panels])
            for tab, panels in RIBBON]


def ribbon_button_for(name, tab):
    if tab != RIBBON_SKETCH_TAB:
        return name
    return _aliases.get(name, name)


def ribbon_tabs():
    return [tab for tab, _panels in RIBBON]


def ribbon_commands(promoted_only=False):
    out = []
    for _tab, panels in RIBBON:
        for _panel, promoted, overflow in panels:
            out.extend(promoted)
            if not promoted_only:
                out.extend(overflow)
    return out


def ribbon_promoted():
    return set(ribbon_commands(promoted_only=True))


def ribbon_short_labels():
    table = dict(RIBBON_SHORT_LABELS)
    for hd, target in _aliases.items():
        label = RIBBON_SHORT_LABELS.get(hd)
        if label and target not in table:
            table[target] = label
    return table


def ribbon_label(name, text=None):
    return ribbon_short_labels().get(name) or (text.replace("&", "") if text else name)


def ribbon_gaps(registered=None):
    known = list(accelerators()) if registered is None else list(registered)
    placed = ribbon_commands()
    seen, duplicated = set(), []
    for name in placed:
        if name in seen:
            duplicated.append(name)
        seen.add(name)
    missing = [n for n in known if n not in seen and n not in MENU_ONLY_NAMES]
    unknown = [n for n in placed if known and n not in known]
    promoted = ribbon_promoted()
    keys = accelerators() if registered is None else {}
    unpromoted_keys = [(n, k) for n, k in sorted(keys.items()) if k and n not in promoted]

    return missing, unknown, duplicated, unpromoted_keys
