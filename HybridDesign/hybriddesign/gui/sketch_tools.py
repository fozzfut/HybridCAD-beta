# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sketch tools in the window: constraints, Fix, Intersect, more ways to draw, and defaults of their own for FreeCAD's Mirror and Offset."""
from hybriddesign.gui import qtclass
import json

import FreeCAD as App
from hybriddesign import main_thread
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from hybriddesign import HDError, log
from hybriddesign.gui import sketchmode
from hybriddesign.ops import sketch_solver

TOOL_WIDGET_CLASS = "SketcherGui::SketcherToolDefaultWidget"
ASSOCIATIVE_BOX = "checkBoxTS2"
ASSOCIATIVE_COMMANDS = ("Sketcher_Symmetry", "Sketcher_Offset")
MODE_COMBO = "comboBox1"
RECTANGLE_THREE_CORNERS = 2
TANGENT_ARC_PRESSES = 3
INTERSECTION_COMMAND = "Sketcher_Intersection"

_hooks = {}
_picker = None
_intersection_armed = False
_dedupe_pending = False
_removing = False
_duplicate_observer = None
PATTERN_PROP = "HDSketchPatterns"
PLACE_RETRY_MS = 20
PLACE_RETRIES = 500
_place_pending = {}
_placing = False
_place_said = {}
_requested = {}
_place_values = {}
_edited = None


def _commands():
    from hybriddesign.gui import commands
    return commands


def _hint(message, hint=""):
    return _commands().report_hint(message, hint)


def _error(exc):
    _commands().report_error(exc)


def _editing():
    sk = sketchmode.editing_sketch()
    if sk is None:
        raise HDError("This works inside a sketch", "Open a sketch, or start one with Create Sketch")
    return sk


def selected_elements(sketch):
    names = []
    try:
        for sel in Gui.Selection.getSelectionEx(sketch.Document.Name, 1):
            if sel.Object is sketch:
                names.extend(n for n in sel.SubElementNames if n)
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch selection not read: %s\n" % exc)
    return names


def _refresh(sketch):
    try:
        sketch.recompute()
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch %s not recomputed: %s\n" % (sketch.Label, exc))


def tool_widget():
    mw = Gui.getMainWindow()
    for widget in mw.findChildren(QtWidgets.QWidget):
        if qtclass.class_name(widget) == TOOL_WIDGET_CLASS and widget.isVisibleTo(mw):
            return widget
    return None


def tick_associative():
    widget = tool_widget()
    box = widget.findChild(QtWidgets.QCheckBox, ASSOCIATIVE_BOX) if widget is not None else None
    if box is None:
        return False
    if not box.isChecked():
        box.click()
        log("sketch tool: %s ticked" % box.text())
    return box.isChecked()


def tick_associative_later(*_args):
    QtCore.QTimer.singleShot(0, tick_associative)
    return True


def associative_before(_alias):
    return tick_associative_later()


def _arm_intersection(*_args):
    global _intersection_armed
    _intersection_armed = True


def _connect(command, slot):
    if command in _hooks:
        return True
    cmd = Gui.Command.get(command)
    try:
        actions = cmd.getAction() if cmd is not None else []
    except Exception:
        actions = []
    if not actions:
        return False
    actions[0].triggered.connect(slot)
    _hooks[command] = (actions[0], slot)
    return True


def ensure_hooks():
    global _edited
    try:
        sk = sketchmode.editing_sketch()
        if sk is not None:
            _edited = (sk.Document.Name, sk.Name)
    except Exception:
        pass
    for command in ASSOCIATIVE_COMMANDS:
        _connect(command, tick_associative_later)
    _connect(INTERSECTION_COMMAND, _arm_intersection)
    return sorted(_hooks)


def apply():
    global _duplicate_observer
    ensure_hooks()
    if _duplicate_observer is None:
        _duplicate_observer = DuplicateWatch()
        try:
            main_thread.add_app_observer(_duplicate_observer)
        except Exception as exc:
            _duplicate_observer = None
            App.Console.PrintLog("[HD] intersection watch not installed: %s\n" % exc)
    return sorted(_hooks)


def restore():
    global _duplicate_observer, _intersection_armed
    for command, (action, slot) in list(_hooks.items()):
        try:
            action.triggered.disconnect(slot)
        except Exception:
            pass
        _hooks.pop(command, None)
    if _duplicate_observer is not None:
        try:
            main_thread.remove_app_observer(_duplicate_observer)
        except Exception:
            pass
        _duplicate_observer = None
    _intersection_armed = False
    cancel_picker()


def left_sketch():
    global _intersection_armed, _edited
    _intersection_armed = False
    cancel_picker()
    if _edited is not None:
        place_later(_edited, True)
        _edited = None
    try:
        from hybriddesign.gui.panels import sketch_pattern_panel
        sketch_pattern_panel.left_sketch()
    except Exception as exc:
        App.Console.PrintLog("[HD] the sketch pattern panel did not close with the sketch: %s\n" % exc)


class DuplicateWatch:
    HD_COPY_SLOTS = {"slotChangedObject": ("Constraints", "ExternalGeometry")}

    def slotUndoDocument(self, doc):
        global _intersection_armed
        _intersection_armed = False
        _undone(doc)

    def slotRedoDocument(self, doc):
        global _intersection_armed
        _intersection_armed = False
        _undone(doc)

    def slotDeletedDocument(self, doc):
        try:
            name = doc.Name
        except Exception:
            return
        for memory in (_place_said, _place_values, _requested):
            for key in [k for k in memory if k[0] == name]:
                memory.pop(key, None)

    def slotChangedObject(self, obj, prop):
        global _dedupe_pending
        if prop == "Constraints":
            _constraints_changed(obj)
            return
        if prop != "ExternalGeometry" or not _intersection_armed or _dedupe_pending or _removing:
            return
        try:
            if getattr(obj.Document, "Transacting", False) or obj is not sketchmode.editing_sketch():
                return
        except Exception:
            return
        _dedupe_pending = True
        QtCore.QTimer.singleShot(0, remove_duplicates_now)


def _constraints_changed(obj):
    if _placing or sketch_solver.trying():
        return
    try:
        if PATTERN_PROP not in obj.PropertiesList:
            return
        doc = obj.Document
        if getattr(doc, "Restoring", False):
            return
        key = (doc.Name, obj.Name)
        transacting = getattr(doc, "Transacting", False)
    except Exception:
        return
    if not transacting:
        _note_chords(obj, key)
    place_later(key, True)


def _undone(doc):
    try:
        name = doc.Name
    except Exception:
        return
    for key in _place_pending:
        if key[0] == name:
            _place_pending[key] = False


def _note_chords(obj, key):
    try:
        recs = json.loads(getattr(obj, PATTERN_PROP) or "[]")
        names = ["HD_%s_chord" % r["id"] for r in recs if isinstance(r, dict) and r.get("kind") == "path"]
    except Exception:
        return
    seen = _requested.setdefault(key, {})
    for name in names:
        try:
            seen.setdefault(name, []).append(float(obj.getDatum(name).Value))
        except Exception:
            pass


def _same_value(a, b):
    return abs(a - b) <= 1e-9 * max(1.0, abs(b))


def _refused(values, now, before):
    if not _same_value(now, before):
        return None
    rest = list(values)
    while rest and _same_value(rest[-1], now):
        rest.pop()
    if not rest or (len(rest) > 1 and _same_value(rest[-2], rest[-1])):
        return None
    return rest[-1]


def _pattern_values(sk):
    out = {}
    try:
        recs = json.loads(getattr(sk, PATTERN_PROP) or "[]")
    except Exception:
        return out
    for r in recs:
        for name in (r.get("names", []) if isinstance(r, dict) else []):
            try:
                out[name] = float(sk.getDatum(name).Value)
            except Exception:
                pass
    return out


def place_later(key, repair):
    pending = key in _place_pending
    _place_pending[key] = _place_pending.get(key, True) and repair
    if not pending:
        QtCore.QTimer.singleShot(0, lambda: place_now(key))


def _say(key, said):
    before = _place_said.get(key, set())
    now = set(text for _pid, _rebuilt, text in said)
    _place_said[key] = set(text for _pid, rebuilt, text in said if not rebuilt)
    for _pid, _rebuilt, text in said:
        if text in before:
            continue
        App.Console.PrintWarning("[HD] %s\n" % text)
        try:
            from hybriddesign.gui import status
            status.show("HybridDesign: " + text, 15000)
        except Exception:
            pass
    return [text for text in now if text not in before]


def place_now(key, tries=0):
    global _placing
    try:
        doc = App.getDocument(key[0])
        sk = doc.getObject(key[1])
    except Exception:
        sk = None
    if sk is None:
        _place_pending.pop(key, None)
        _place_said.pop(key, None)
        _place_values.pop(key, None)
        return []
    if (getattr(doc, "Recomputing", False) or getattr(doc, "Transacting", False)) and tries < PLACE_RETRIES:
        QtCore.QTimer.singleShot(PLACE_RETRY_MS, lambda: place_now(key, tries + 1))
        return []
    repair = _place_pending.pop(key, True)
    requested = {}
    last = _place_values.get(key, {})
    for name, values in _requested.pop(key, {}).items():
        try:
            now = float(sk.getDatum(name).Value)
            value = _refused(values, now, last.get(name, now))
        except Exception:
            value = None
        if value is not None:
            requested[name] = value

    values = _pattern_values(sk)
    if values != _place_values.get(key, values):
        _place_said.pop(key, None)
    from hybriddesign.ops import sketch_pattern
    _placing = True
    try:
        said = sketch_pattern.keep_in_place(sk, repair=repair, requested=requested if repair else None)
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch pattern copies not checked in %s: %s\n" % (sk.Label, exc))
        said = []
    finally:
        _placing = False
    made = any(rebuilt for _pid, rebuilt, _text in said)
    _place_values[key] = _pattern_values(sk) if made else values
    if made and sk is not sketchmode.editing_sketch():
        _refresh(sk)
    _say(key, said)
    return said


def remove_duplicates_now():
    global _dedupe_pending, _removing
    _dedupe_pending = False
    sk = sketchmode.editing_sketch()
    if sk is None or not _intersection_armed:
        return 0
    from hybriddesign.ops import sketch as sketch_ops
    doc = sk.Document
    own = not getattr(doc, "HasPendingTransaction", False)
    if own:
        doc.openTransaction("HD Remove duplicate intersection curves")
    removed = 0
    _removing = True
    try:
        removed = sketch_ops.remove_duplicate_externals(sk)
    except Exception as exc:
        App.Console.PrintLog("[HD] duplicate intersection curves not removed: %s\n" % exc)
    finally:
        _removing = False
    if own:
        if removed:
            doc.commitTransaction()
        else:
            doc.abortTransaction()
    if removed:
        _hint("Intersect: %d curve(s) already in the sketch were not added twice" % removed)
    return removed


class PickTool:
    def __init__(self, title, prompts, accept, apply_fn):
        self.title = title
        self.prompts = list(prompts)
        self.accept = accept
        self.apply_fn = apply_fn
        self.sketch = None
        self.picks = []
        self.active = False
        self._quiet = False

    def start(self, sketch):
        self.sketch = sketch
        self.picks = []
        self._quiet = True
        try:
            Gui.Selection.clearSelection()
        finally:
            self._quiet = False
        Gui.Selection.addObserver(self)
        self.active = True
        _hint("%s: %s" % (self.title, self.prompts[0]), "Esc to cancel")
        log("%s: picking in %s" % (self.title, sketch.Label))
        return self

    def cancel(self):
        if not self.active:
            return
        self.active = False
        try:
            Gui.Selection.removeObserver(self)
        except Exception:
            pass

    def addSelection(self, doc_name, obj_name, sub, pnt=None):
        if not self.active or self._quiet or self.sketch is None or not sub:
            return
        try:
            if doc_name != self.sketch.Document.Name or obj_name != self.sketch.Name:
                return
        except Exception:
            return
        QtCore.QTimer.singleShot(0, lambda s=sub: self.take(s))

    def removeSelection(self, doc_name, obj_name, sub):
        if self.active and not self._quiet and sub in self.picks:
            self.picks.remove(sub)

    def clearSelection(self, doc_name):
        if self.active and not self._quiet:
            QtCore.QTimer.singleShot(0, self.cancel)

    def take(self, sub):
        if not self.active:
            return "inactive"
        if sketchmode.editing_sketch() is not self.sketch:
            self.cancel()
            return "inactive"
        if sub in self.picks:
            return "waiting"
        reason = self.accept(self.sketch, sub)
        if reason:
            self._deselect(sub)
            _hint("%s: %s" % (self.title, reason), self.prompts[min(len(self.picks), len(self.prompts) - 1)])
            return "refused"
        self.picks.append(sub)
        if len(self.picks) < len(self.prompts):
            _hint("%s: %s" % (self.title, self.prompts[len(self.picks)]), "Esc to cancel")
            return "waiting"
        doc = self.sketch.Document
        doc.openTransaction("HD " + self.title)
        try:
            self.apply_fn(self.sketch, list(self.picks))
        except HDError as exc:
            doc.abortTransaction()
            self.picks = []
            self._clear()
            _error(exc)
            return "failed"
        except Exception as exc:
            doc.abortTransaction()
            self.cancel()
            _error(exc)
            return "failed"
        doc.commitTransaction()
        _refresh(self.sketch)
        self.cancel()
        self._clear()
        _hint("%s applied" % self.title)
        return "applied"

    def _deselect(self, sub):
        self._quiet = True
        try:
            Gui.Selection.removeSelection(self.sketch.Document.Name, self.sketch.Name, sub)
        except Exception:
            pass
        finally:
            self._quiet = False

    def _clear(self):
        self._quiet = True
        try:
            Gui.Selection.clearSelection()
        except Exception:
            pass
        finally:
            self._quiet = False


def active_picker():
    return _picker if (_picker is not None and _picker.active) else None


def cancel_picker():
    global _picker
    if _picker is not None:
        _picker.cancel()
    _picker = None


def start_picker(tool, sketch):
    global _picker
    cancel_picker()
    _picker = tool.start(sketch)
    return _picker


def _kind(sketch, name):
    from hybriddesign.ops import sketch_tools as st
    try:
        geo, pos = st.element_ref(sketch, name)
    except HDError as exc:
        return None, None, exc.message
    return geo, pos, st.type_name(sketch, geo)


def _accept_point_or_line(sketch, name):
    from hybriddesign.ops import sketch_tools as st
    geo, pos, kind = _kind(sketch, name)
    if geo is None:
        return kind
    if pos in (st.START, st.END, st.MID) or kind in ("Point", "LineSegment"):
        return None
    return "pick a point or a line"


def _accept_centred(sketch, name):
    from hybriddesign.ops import sketch_tools as st
    geo, pos, kind = _kind(sketch, name)
    if geo is None:
        return kind
    return None if (kind in st.CENTRED and pos in (st.EDGE, st.MID)) else "pick a circle, an arc or an ellipse"


def _accept_line(sketch, name):
    from hybriddesign.ops import sketch_tools as st
    geo, pos, kind = _kind(sketch, name)
    if geo is None:
        return kind
    return None if (kind == "LineSegment" and pos == st.EDGE) else "pick a line"


def _accept_line_or_arc_end(sketch, name):
    from hybriddesign.ops import sketch_tools as st
    geo, pos, kind = _kind(sketch, name)
    if geo is None:
        return kind
    if geo >= 0 and pos in (st.START, st.END) and kind in ("LineSegment", "ArcOfCircle"):
        return None
    return "pick the end of a line or an arc"


def _constraint_runner(title, prompts, accept, op_name):
    def apply_fn(sketch, picks):
        from hybriddesign.ops import sketch_tools as st
        return getattr(st, op_name)(sketch, *picks)

    def run(ctx):
        sk = _editing()
        picks = selected_elements(sk)
        if len(picks) == len(prompts):
            apply_fn(sk, picks)
            _refresh(sk)
            Gui.Selection.clearSelection()
            return None
        if picks:
            raise HDError("%s needs %d picks, %d are selected" % (title, len(prompts), len(picks)),
                          "Select %s, or nothing to pick them one by one" % " and ".join(prompts))
        ctx["commit"]()
        start_picker(PickTool(title, prompts, accept, apply_fn), sk)
        return _commands().PANEL
    return run


run_midpoint = _constraint_runner("MidPoint", ["pick a point", "pick a line"], _accept_point_or_line, "midpoint")
run_concentric = _constraint_runner("Concentric", ["pick a circle or arc", "pick another circle or arc"],
                                    _accept_centred, "concentric")
run_collinear = _constraint_runner("Collinear", ["pick a line", "pick another line"], _accept_line, "collinear")


def run_fix(ctx):
    from hybriddesign.ops import sketch_tools as st
    sk = _editing()
    picks = selected_elements(sk)
    if picks:
        st.fix(sk, picks)
        _refresh(sk)
        Gui.Selection.clearSelection()
        return None
    ctx["commit"]()
    Gui.runCommand("Sketcher_ConstrainBlock")
    return _commands().PANEL


def _accept_breakable(sketch, name):
    from hybriddesign.ops import sketch_tools as st
    geo, pos, kind = _kind(sketch, name)
    if geo is None:
        return kind
    return None if (geo >= 0 and pos == st.EDGE and kind in st.BREAKABLE) else "pick a line or an arc"


def run_break(ctx):
    from hybriddesign.ops import sketch_tools as st
    sk = _editing()
    picks = [n for n in selected_elements(sk) if _accept_breakable(sk, n) is None]
    if picks:
        for name in sorted(picks, key=lambda n: -st.element_ref(sk, n)[0]):
            st.break_at_intersections(sk, name)
        _refresh(sk)
        Gui.Selection.clearSelection()
        return None
    ctx["commit"]()
    start_picker(PickTool("Break", ["pick a line or an arc to break"], _accept_breakable,
                          lambda sketch, names: st.break_at_intersections(sketch, names[0])), sk)
    return _commands().PANEL


def run_intersect(ctx):
    from hybriddesign.gui import shown_parts
    from hybriddesign.gui.selection import Pick
    from hybriddesign.ops import sketch as sketch_ops
    sk = _editing()
    groups, shown = [], []
    for p in ctx["selection"]:
        owner = p.owner
        if owner is sk or owner is None:
            continue
        element = p.element if p.element.startswith(("Face", "Edge")) else ""
        if owner.Document is not sk.Document:
            target = owner.getLinkedObject(True)
            if target is not None and target.Document is sk.Document:
                owner = target
        path = p.path if element else p.path[:len(p.path) - len(p.element)] if p.element else p.path
        there = Pick(p.root, owner, element, path, p.point)
        if shown_parts.is_elsewhere(sk, there):
            shown.append(there)
            continue
        for entry in groups:
            if entry[0] is owner:
                if element and entry[1] is not None:
                    entry[1].append(element)
                elif not element:
                    entry[1] = None
                break
        else:
            groups.append([owner, [element] if element else None])
    if not groups and not shown:
        ctx["commit"]()
        _arm_intersection()
        Gui.runCommand(INTERSECTION_COMMAND)
        return _commands().PANEL
    total, removed, labels = 0, 0, []
    for owner, subs in groups + [(ref, names) for ref, names in shown_parts.bring_in(sk, shown, faces=True)]:
        result = sketch_ops.intersect(sk, owner, subs)
        total += int(result)
        removed += result.removed
        labels.append(owner.Label)
    Gui.Selection.clearSelection()
    if total == 0 and removed:
        _hint("Intersect: the sketch has the outline of %s already" % ", ".join(labels), "Nothing was added")
    elif total == 0:
        _hint("Intersect: the sketch plane does not cut %s" % ", ".join(labels), "Nothing was added")
    else:
        _hint("Intersect: %d curve(s) from %s" % (total, ", ".join(labels)))
        if shown:
            shown_parts.say(sk, shown, "Intersect")
    return None


def set_construction_method(index):
    widget = tool_widget()
    combo = widget.findChild(QtWidgets.QComboBox, MODE_COMBO) if widget is not None else None
    if combo is None or index >= combo.count():
        return False
    combo.setCurrentIndex(index)
    return combo.currentIndex() == index


def run_rectangle_3point(ctx):
    _editing()
    ctx["commit"]()
    Gui.runCommand("Sketcher_CreateRectangle")
    if not set_construction_method(RECTANGLE_THREE_CORNERS):
        QtCore.QTimer.singleShot(0, lambda: set_construction_method(RECTANGLE_THREE_CORNERS))
    return _commands().PANEL


def _screen_of(sketch, geo, pos):
    gdoc = Gui.ActiveDocument
    view = gdoc.ActiveView
    point = gdoc.EditingTransform.multVec(sketch.getPoint(geo, pos))
    from hybriddesign.gui import screen_size
    return view, screen_size.pixel(view, point)


def _viewer_event(view, event):
    return view.getViewer().getSoEventManager().processEvent(event)


def polyline_command():
    try:
        if "Sketcher_CreatePolylineLegacy" in Gui.listCommands():
            return "Sketcher_CreatePolylineLegacy"
    except Exception:
        pass
    return "Sketcher_CreatePolyline"


def start_tangent_arc(sketch, vertex_name):
    from pivy import coin
    from hybriddesign.ops import sketch_tools as st
    geo, pos = st.element_ref(sketch, vertex_name)
    Gui.Selection.clearSelection()
    Gui.runCommand(polyline_command())
    view, (sx, sy) = _screen_of(sketch, geo, pos)
    for kind in ("move", "down", "up"):
        if kind == "move":
            event = coin.SoLocation2Event()
        else:
            event = coin.SoMouseButtonEvent()
            event.setButton(coin.SoMouseButtonEvent.BUTTON1)
            event.setState(coin.SoButtonEvent.DOWN if kind == "down" else coin.SoButtonEvent.UP)
        event.setPosition(coin.SbVec2s(int(round(sx)), int(round(sy))))
        event.setTime(coin.SbTime.getTimeOfDay())
        _viewer_event(view, event)
    for _ in range(TANGENT_ARC_PRESSES):
        for state in (coin.SoButtonEvent.DOWN, coin.SoButtonEvent.UP):
            event = coin.SoKeyboardEvent()
            event.setKey(coin.SoKeyboardEvent.M)
            event.setState(state)
            event.setTime(coin.SbTime.getTimeOfDay())
            _viewer_event(view, event)
    log("tangent arc started at %s of %s" % (vertex_name, sketch.Label))
    return True


def run_tangent_arc(ctx):
    sk = _editing()
    picks = selected_elements(sk)
    ends = [n for n in picks if _accept_line_or_arc_end(sk, n) is None]
    ctx["commit"]()
    if ends:
        start_tangent_arc(sk, ends[-1])
        return _commands().PANEL
    tool = PickTool("Tangent Arc", ["pick the end of a line or an arc"], _accept_line_or_arc_end,
                    lambda sketch, names: QtCore.QTimer.singleShot(0, lambda: start_tangent_arc(sketch, names[0])))
    start_picker(tool, sk)
    return _commands().PANEL
