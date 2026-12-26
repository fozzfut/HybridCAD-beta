# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The small panel of Press Pull for faces, and the Offset Face it adds."""
import time

import FreeCAD as App
from hybriddesign import main_thread
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from hybriddesign import HDError
from hybriddesign.gui import preview, selection
from hybriddesign.ops import context, external, offset_face, press_pull, visibility
from hybriddesign.gui.panels.base import BasePanel, SegmentedChoice, quantity_box
from hybriddesign.gui.panels.component_dialog import add_target_picker, object_text, resolved_body, target_text


def problem_text(problem):
    return problem.message if not problem.hint else "%s - %s" % (problem.message, problem.hint)


def _local_face(obj, element):
    if context.is_body(obj):
        tip = obj.Tip
        shape = tip.Shape if tip is not None else obj.Shape
    else:
        shape = obj.Shape
    return shape.getElement(element)


class PressPullPanel(BasePanel):
    title = "Press Pull"
    converts_external = True

    undo_cancels = False

    ZERO = 1e-7

    def __init__(self, ctx, feature=None):
        if feature is not None and not offset_face.is_offset_face(feature):
            raise HDError("%s is not an Offset Face" % getattr(feature, "Label", feature))
        self.feature = feature
        self._shown = None
        self._rolled_back = False
        self._edited_in_preview = False
        super().__init__(ctx)

    PREVIEW_MS = 120

    def build(self, form):
        from hybriddesign.gui.panels.pull_background import BackgroundPull
        self._background = BackgroundPull(self)
        self._plan = None
        self._plan_faces = None
        self.ghost = preview.Ghost()
        self.preview_ms = None
        self._preview = None
        self._ghost_timer = QtCore.QTimer()
        self._ghost_timer.setSingleShot(True)
        self._ghost_timer.setInterval(self.PREVIEW_MS)
        self._scheduled_preview_key = None
        self._ghost_timer.timeout.connect(self._run_scheduled_preview)
        self.face = add_target_picker(self, "Faces", multiple=True, kinds=("Face",))
        form.addRow("Faces", self.face)
        self._build_same_holes(form)
        start = float(self.feature.Distance.Value) if self.feature is not None else 1.0
        self.distance = quantity_box("mm", start)
        self._edit = self._exact_input(self.distance)
        self.distance.hd_set(start)
        form.addRow("Distance", self.distance)

        self.fillets = SegmentedChoice([
            (offset_face.MODE_CHAIN, "Offset with faces: the faces tangent to the picked ones move with them and their "
                                     "fillets change radius (Fusion's Offset Face)"),
            (offset_face.MODE_ROLL, "Keep fillet radius: only the picked faces move; the fillets next to them follow "
                                    "at their own radius")])
        if self.feature is not None:
            self.fillets.set_value(offset_face.mode_of(self.feature))
        form.addRow("Fillets", self.fillets)
        self._fillets_label = form.labelForField(self.fillets)
        self._mode_matters = (None, False)
        self._show_fillets(self.feature is not None)
        self.fillets.changed.connect(self.refresh_status)
        self._pick_refusal = None
        self._seen = set()
        if self._edit is not None:
            self._edit.textChanged.connect(self._text_changed)
            self._edit.returnPressed.connect(self._return_pressed)

        for signal in ("valueChanged", "editingFinished"):
            try:
                getattr(self.distance, signal).connect(self.refresh_status)
            except Exception:
                pass

        self.face.clear_button.clicked.connect(self.refresh_status)

    def prefill(self, picks):
        if self.feature is not None:
            self._roll_back_view()
            base = self.feature.BaseFeature
            body = context.body_of(self.feature)

            here = [row.current for row in offset_face.rows(self.feature) if not row.broken]
            self.face.set_picks([selection.Pick(body, base, str(name), "%s.%s" % (base.Name, name))
                                 for name in here])
        else:
            self.face.set_picks([p for p in picks if p.element.startswith("Face")])

        self.set_active_field(self.face)
        self.refresh_status()

    def selection_changed(self):
        self.refresh_status()

    @staticmethod
    def _pick_key(pick):
        return pick.owner.Name, pick.element, pick.path

    def addSelection(self, doc_name, obj_name, sub_name, pnt):
        if self.active_field is not self.face or self._finished or self._applying:
            return super().addSelection(doc_name, obj_name, sub_name, pnt)
        if not self.is_for_us(doc_name, obj_name, sub_name):
            return None
        try:
            found = selection.picks(self.doc)
        except Exception as exc:
            self.set_status(str(exc), error=True)
            return None
        try:
            if self.converts_external and any(external.convertible(p.owner) for p in found):
                return super().addSelection(doc_name, obj_name, sub_name, pnt)
        except Exception:
            pass
        new = [p for p in found if self._pick_key(p) not in self._seen]
        self._seen = set(self._pick_key(p) for p in found)
        refusal = None
        for pick in new:
            if not pick.element.startswith("Face"):
                continue
            key = self._face_key(pick)
            same = [p for p in self.face.items if self._face_key(p) == key]
            if same:
                self.face.items = [p for p in self.face.items if all(p is not s for s in same)]
                self.face.refresh()
                continue
            elsewhere = self._other_body(pick)
            if elsewhere:
                refusal = elsewhere
            else:
                self.face.add_pick(pick)
        self._pick_refusal = (self._key(), refusal) if refusal else None
        self.selection_changed()
        QtCore.QTimer.singleShot(0, self._forget_selection)
        return None

    def _face_key(self, pick):
        try:
            body = resolved_body(pick)
            name = self._name_for(body, pick) if body is not None else None
            if body is not None and name is not None:
                return body.Name, name
        except Exception:
            pass
        return None, getattr(pick.owner, "Name", None), pick.element

    def clearSelection(self, *args):
        self._seen = set()

    def removeSelection(self, *args):
        try:
            self._seen = set(self._pick_key(p) for p in selection.picks(self.doc))
        except Exception:
            self._seen = set()

    def _forget_selection(self):
        if self._finished:
            return
        try:
            Gui.Selection.clearSelection()
        except Exception:
            pass
        self._seen = set()

    def _other_body(self, pick):
        body = resolved_body(pick)
        if self.feature is not None:
            home = context.body_of(self.feature)
        else:
            home = next((b for b in (resolved_body(p) for p in self.face.items) if b is not None), None)
        if body is None or home is None or body is home:
            return None
        return ("%s is a face of %s - one Press Pull moves faces of one body, and Faces holds faces of %s"
                % (target_text(pick), object_text(body), object_text(home)))

    SAME_HOLES_TEXT = "Select holes like this one"
    COUNTERBORES_TEXT = "with counterbores and countersinks"

    def _build_same_holes(self, form):
        self._hole_note = None
        self._hole_seeds = []
        self._hole_added = set()
        self.same_holes_ms = None
        row = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        self.same_holes = QtWidgets.QPushButton(self.SAME_HOLES_TEXT)
        self.same_holes.setToolTip(
            "Every hole of this body with the same diameter AND the same type as the hole picked last -"
            " blind or through, and the same depth. Press Pull then resizes them all at once.")
        self.same_holes.clicked.connect(self.select_same_holes)
        self.counterbores = QtWidgets.QCheckBox(self.COUNTERBORES_TEXT)
        self.counterbores.setToolTip(
            "Off: only the hole walls themselves move - the d5 walls of an M5 tap job."
            " On: the counterbore and countersink faces of each matched hole move with them.")
        self.counterbores.toggled.connect(self._counterbores_toggled)
        layout.addWidget(self.same_holes)
        layout.addWidget(self.counterbores)
        layout.addStretch(1)
        form.addRow("Same holes", row)

    def _hole_shape(self):
        body, names, error = self.targets()
        if error:
            return None, None, None, error
        target = self.feature.BaseFeature if self.feature is not None else body.Tip
        if target is None:
            return body, None, None, "This body has nothing built yet"
        return body, target, names, None

    def select_same_holes(self, *args):
        if self._finished or self._applying:
            return
        from hybriddesign.ops import holes
        body, target, names, error = self._hole_shape()
        if error or not names:
            self._say_hole_problem(error or "Pick the wall of a hole first")
            return
        here = set(names)
        self._hole_added &= here
        seeds = [seed for seed in self._hole_seeds if seed in here]

        last = names[-1]
        seed = last if last not in self._hole_added else (seeds[-1] if seeds else last)
        if seed not in seeds:
            seeds.append(seed)
        by_hand = [name for name in names if name not in self._hole_added]
        started = time.perf_counter()
        wanted, added, kept_seeds = list(by_hand), set(), []
        answer = None
        for one in seeds:
            try:
                found, picked, count = holes.same_holes(target.Shape, one,
                                                        self.counterbores.isChecked())
            except HDError as exc:
                if one == seed:
                    self._say_hole_problem(problem_text(exc))
                    return
                continue
            except Exception as exc:
                if one == seed:
                    self._say_hole_problem("Could not look through %s: %s" % (object_text(body), exc))
                    return
                continue
            kept_seeds.append(one)
            for name in found:
                if name not in wanted:
                    wanted.append(name)
                if name not in by_hand:
                    added.add(name)
            if one == seed:
                answer = (found, picked, count)
        self.same_holes_ms = (time.perf_counter() - started) * 1000.0
        self._hole_seeds, self._hole_added = kept_seeds, added
        App.Console.PrintLog("[HD] same holes: %d faces of %d in %.1f ms (%d in Faces)\n"
                             % (len(answer[0]) if answer else 0, len(target.Shape.Faces),
                                self.same_holes_ms, len(wanted)))
        self.face.set_picks([selection.Pick(target, target, name, "%s.%s" % (target.Name, name))
                             for name in wanted])
        self._pick_refusal = None
        if answer is not None:
            found, picked, count = answer
            line = holes.summary(picked, count, found, self.counterbores.isChecked())
            if len(wanted) > len(found):
                line += ", %d faces selected in all" % len(wanted)
            self._hole_note = (self._picks_key(), line)
        self.refresh_status()

    def _counterbores_toggled(self, *args):
        if self._finished or self._applying or not self._hole_seeds:
            return
        self.select_same_holes()

    def _say_hole_problem(self, text):
        self._hole_note = None
        self._pick_refusal = (self._key(), text)
        self.refresh_status()

    def _note(self):
        note = self._hole_note
        if note is None:
            return None
        if note[0] != self._picks_key():
            self._hole_note = None
            return None
        return note[1]

    @staticmethod
    def _exact_input(box):
        try:
            if box.property("rawValue") is None:
                return None
            edit = box.findChild(QtWidgets.QLineEdit)
        except Exception:
            return None
        if edit is None:
            return None

        exact = [None]

        def hd_set(value):
            value = float(value)
            text = ("%.12f" % value).rstrip("0").rstrip(".")
            exact[0] = value
            edit.setText("%s mm" % (text if text not in ("", "-", "-0") else "0"))

        def hd_value():
            raw = float(box.property("rawValue"))
            if exact[0] is not None and abs(raw - exact[0]) <= 5e-4 + 1e-12:
                return exact[0]
            exact[0] = None
            return raw

        def typed(*args):
            exact[0] = None
        edit.textEdited.connect(typed)
        box.hd_set = hd_set
        box.hd_value = hd_value
        return edit

    def _distance_problem(self):
        if self._edit is None:
            return ""
        try:
            acceptable = self.distance.property("acceptableInput")
            text = self._edit.text()
        except RuntimeError:
            return ""

        try:
            quantity = App.Units.Quantity(text)
            signature = tuple(quantity.Unit.Signature)
        except Exception:
            quantity, signature = None, ()
        if signature and (signature[0] not in (0, 1) or any(signature[1:])):
            return "Enter a length, not %s" % quantity.UserString
        if acceptable is False:
            return "Enter a distance"
        return ""

    def _text_changed(self, *args):
        if self._finished or self._applying:
            return
        if self._distance_problem():
            try:
                self._ghost_timer.stop()
            except Exception:
                pass
            self.ghost.clear()

            self._preview = None
            self.refresh_status()

    def _return_pressed(self):
        QtCore.QTimer.singleShot(0, self._accept_on_return)

    def _accept_on_return(self):
        if self._finished or self._applying:
            return
        if self._background.pending(self._key()):
            self.accept()
            return
        button = self.ok_button()
        if button is not None and button.isEnabled():
            button.click()

    def show(self):
        from hybriddesign.gui import undo_gate
        undo_gate.install()
        undo_gate.hold_keys()
        super().show()
        self._close_on_undo()
        self._watch_undo()

    def _close_on_undo(self):
        try:
            dialog = Gui.Control.activeTaskDialog()
            if dialog is None:
                return False
            dialog.setDocumentName(self.doc.Name)
            dialog.setAutoCloseOnTransactionChange(True)
            return bool(dialog.isAutoCloseOnTransactionChange())
        except Exception as exc:
            App.Console.PrintLog("[HD] Press Pull does not close on Undo: %s\n" % exc)
            return False

    def _roll_back_view(self):
        self._shown = visibility.roll_back(self.feature)
        self._rolled_back = self._shown is not None

    def cleanup(self):
        self._background.cancel()
        try:
            self._ghost_timer.stop()
        except Exception:
            pass
        timer = getattr(self, "_thin_timer", None)
        if timer is not None:
            timer.stop()
        self.ghost.clear(forget=True)
        if not self._rolled_back:
            return
        self._rolled_back = False
        self._show_feature()

    def _show_feature(self):
        if self.feature is not None and self._shown is not None:
            visibility.put_back(self.feature, self._shown)

    def _watch_undo(self):
        try:
            self._stacks = (list(self.doc.UndoNames), list(self.doc.RedoNames))
        except Exception:
            self._stacks = None
            return
        panel = self

        class UndoWatch(object):
            def slotUndoDocument(self, doc):
                try:
                    same = doc.Name == panel.doc.Name
                except Exception:
                    same = False
                if same and getattr(panel, "_stacks", None) is not None and not panel._applying:
                    from hybriddesign.gui import undo_gate
                    undo_gate.expect_put_back(panel._put_back_after_undo)
                    QtCore.QTimer.singleShot(0, panel._put_back_after_undo)

            def slotRedoDocument(self, doc):
                try:
                    same = doc.Name == panel.doc.Name
                except Exception:
                    same = False
                if same and panel._finished:
                    panel._stacks = None
                    panel._forget_undo_watch()
        self._undo_watch = UndoWatch()
        try:
            main_thread.add_app_observer(self._undo_watch)
        except Exception as exc:
            self._undo_watch = None
            App.Console.PrintLog("[HD] press pull: Undo is not watched while the panel is open: %s\n" % exc)

    def _forget_undo_watch(self):
        from hybriddesign.gui import undo_gate
        undo_gate.release_keys()
        watch, self._undo_watch = getattr(self, "_undo_watch", None), None
        if watch is not None:
            try:
                main_thread.remove_app_observer(watch)
            except Exception:
                pass

    def autoClosedOnTransactionChange(self):
        self._closed_by_transaction = True

    def _stop(self):
        super()._stop()

        if not getattr(self, "_closed_by_transaction", False):
            self._forget_undo_watch()

    def _put_back_after_undo(self):
        from hybriddesign.gui import undo_gate
        try:
            self._put_back()
        finally:
            undo_gate.put_back_done(self._put_back_after_undo)

    def _put_back(self):
        self._forget_undo_watch()
        stacks, self._stacks = getattr(self, "_stacks", None), None
        if stacks is None or not self.document_alive():
            return
        undo0, redo0 = stacks
        undo, redo = list(self.doc.UndoNames), list(self.doc.RedoNames)
        if (undo, redo) != (undo0, redo0) and undo0 and undo == undo0[1:] and redo[:1] == undo0[:1] and redo[1:] == redo0:
            try:
                self.doc.redo()
                self.doc.recompute()
            except Exception as exc:
                App.Console.PrintLog("[HD] the step Ctrl+Z took during the preview was not put back: %s\n" % exc)
            else:
                self._show_feature()
        after = (list(self.doc.UndoNames), list(self.doc.RedoNames))
        if after != (undo0, redo0):
            App.Console.PrintLog("[HD] after Ctrl+Z during the preview: undo %s, redo %s (as the panel opened: %s, %s)\n"
                                 % (after[0], after[1], undo0, redo0))

    def accept(self):
        if not self._finished and self._background.pending(self._key()):
            self._background.accept_key = self._key()
            self.refresh_status()
            return False
        self._background.cancel()
        return super().accept()

    def reject(self):
        result = super().reject()
        self._show_feature()
        self._settle_after_abort()
        return result

    def _on_form_destroyed(self, *args):
        super()._on_form_destroyed(*args)
        self._show_feature()
        self._settle_after_abort()

    def _settle_after_abort(self):
        if not self._edited_in_preview:
            return
        self._edited_in_preview = False
        try:
            if self.document_alive():
                self.doc.recompute()
        except Exception as exc:
            App.Console.PrintLog("[HD] recompute after the Press Pull preview failed: %s\n" % exc)

    def _name_for(self, body, pick):
        target = self.feature.BaseFeature if self.feature is not None else body.Tip
        owner = pick.owner
        if target is None or owner is target or (self.feature is None and owner is body):
            return pick.element
        try:
            face = _local_face(owner, pick.element)
            if face is None or face.isNull():
                return None
            return offset_face.matching_face(target.Shape, face)
        except Exception:
            return None

    def targets(self):
        picks = list(self.face.items)
        if not picks:
            return None, [], "Select a face"
        bodies, names = [], []
        for pick in picks:
            body = resolved_body(pick)
            if body is None:
                return None, [], "%s does not belong to a body." % target_text(pick)
            if all(body is not b for b in bodies):
                bodies.append(body)
            name = self._name_for(body, pick)
            if name is None:
                where = self.feature.BaseFeature.Label if self.feature is not None else body.Label
                return body, [], "%s is not a face of %s - pick it again" % (target_text(pick), where)
            if name not in names:
                names.append(name)
        if len(bodies) > 1:
            return None, [], ("Pick faces of one body: these are in %s"
                              % ", ".join(object_text(b) for b in bodies))
        if self.feature is not None and bodies[0] is not context.body_of(self.feature):
            return None, [], "Pick faces of %s, the body %s works in" % (
                object_text(context.body_of(self.feature)), self.feature.Label)
        return bodies[0], names, None

    def mode(self):
        try:
            value = self.fillets.value()
        except (AttributeError, RuntimeError):
            return offset_face.MODE_CHAIN
        return value if value in offset_face.MODES else offset_face.MODE_CHAIN

    def _show_fillets(self, shown):
        for widget in (self.fillets, getattr(self, "_fillets_label", None)):
            try:
                if widget is not None:
                    widget.setVisible(bool(shown))
            except RuntimeError:
                pass

    def _update_fillets_row(self, body, names):
        if self.feature is not None:
            self._show_fillets(True)
            return
        key = (getattr(body, "Name", None), tuple(names))
        if self._mode_matters[0] != key:
            matters = bool(body is not None and names and press_pull.mode_matters(body, names))
            self._mode_matters = (key, matters)
        self._show_fillets(self._mode_matters[1])

    def _picks_key(self):
        try:
            return tuple((p.owner.Name, p.element) for p in self.face.items)
        except Exception:
            return object()

    def _key(self):
        try:
            picks = tuple((p.owner.Name, p.element) for p in self.face.items)
        except Exception:
            return object()
        if self._distance_problem():
            return picks, None, self.mode()
        return picks, round(self.distance.hd_value(), 9), self.mode()

    BUSY = "Working out what OK does with these faces..."

    def plan_state(self):
        key = self._key()
        if self._plan is not None and self._plan[0] == key:
            return self._plan[1]
        if press_pull.trial_running():
            self._defer_refresh()
            return None, None, None, self.BUSY
        try:
            self._plan = (key, self._read_plan())
        except press_pull.TrialBusy:
            self._defer_refresh()
            return None, None, None, self.BUSY
        return self._plan[1]

    def _defer_refresh(self):
        if getattr(self, "_refresh_pending", False):
            return
        self._refresh_pending = True

        def later():
            self._refresh_pending = False
            if self._finished:
                return
            if press_pull.trial_running():
                self._defer_refresh()
                return
            self.refresh_status()
        QtCore.QTimer.singleShot(60, later)

    def _read_plan(self):
        body, names, error = self.targets()
        self._update_fillets_row(body, [] if error else names)
        if error:
            return body, None, None, error
        delta = self.distance.hd_value()
        if self.feature is not None:
            rows = offset_face.distances(self.feature)
            now = ""
            if len(set(round(value, 9) for _name, value, _common in rows)) > 1:
                now = " (every face; now %s)" % ", ".join("%s %+g" % (name, round(value, 6)) for name, value, _c in rows)
            return body, "edit", "changes %s to %s, %+g mm%s" % (
                self.feature.Label, ", ".join(names), round(delta, 6), now), None
        try:
            planned = press_pull.plan_faces(body, names, delta, self.mode())
            _feature, role, what, problem = planned
            self._plan_faces = (self._key(), planned)
        except press_pull.TrialBusy:
            raise
        except HDError as exc:
            return body, None, None, problem_text(exc)
        except Exception as exc:
            return body, None, None, "%s: %s" % (", ".join(names), exc)
        if problem is not None:
            return body, role, None, problem_text(problem)
        return body, role, what, None

    def planned(self):
        self.plan_state()
        if self._plan_faces is not None and self._plan_faces[0] == self._key():
            return self._plan_faces[1]
        return None

    def owner(self):
        body, _role, what, error = self.plan_state()
        return body, what, error

    def validate(self):
        if not self.face.items:
            return "Select a face"
        problem = self._distance_problem()
        if problem:
            return problem
        _body, _role, _what, error = self.plan_state()
        if error:
            return error
        if abs(self.distance.hd_value()) < self.ZERO:
            return "Enter a distance other than zero"
        if self.feature is None and _body is not None and not offset_face.is_offset_face(_body.Tip):
            refused = self.broken_base(_body)
            if refused:
                return refused
        if self._background.pending(self._key()):
            return self._background.waiting_text()
        return self.preview_refusal() or ""

    def ok_waits(self):
        return self._background.pending(self._key()) and self._background.refused is None

    def preview_refusal(self):
        if self._preview is not None and self._preview[0] == self._key():
            return self._preview[1]
        return None

    def schedule_preview(self, *args):
        if self._finished or self._applying:
            return
        key = self._key()
        self._background.inputs_changed(key)
        if self._background.pending(key):
            return
        if self._preview is not None and self._preview[0] == key:
            if self._scheduled_preview_key is not None:
                self._ghost_timer.stop()
                self._scheduled_preview_key = None
            return
        try:
            if self._ghost_timer.isActive() and self._scheduled_preview_key == key:
                return
            self._scheduled_preview_key = key
            self._ghost_timer.start()
        except Exception:
            self.update_preview()

    def _run_scheduled_preview(self):
        pending, self._scheduled_preview_key = self._scheduled_preview_key, None
        if self._finished or self._applying:
            return
        if pending is not None and self._preview is not None and self._preview[0] == self._key():
            return
        if not press_pull.trial_running() and self._background.start():
            return
        self.update_preview()

    def preview_parts(self):
        if self._distance_problem():
            return []
        body, names, error = self.targets()
        delta = self.distance.hd_value()
        if error or not names or abs(delta) < self.ZERO:
            return []
        changes = {}
        if self.feature is not None:
            before, after = press_pull.preview_edit(self.feature, names, delta, self.mode(), changes=changes)
            self._built = (self._key(), before, after, _moved(names, delta))
            return press_pull.ghost_parts(self.feature.BaseFeature, before, after, changes=changes)
        _plan_body, role, _what, plan_error = self.plan_state()
        if plan_error:
            return []
        if role not in ("offset", "blend", None):
            self._edited_in_preview = True
        _role, before, after = press_pull.preview(body, names, delta, self.mode(), changes=changes, plan=self.planned())
        self._built = (self._key(), before, after, _moved(names, delta) if role == "offset" else {})
        return press_pull.ghost_parts(body.Tip, before, after, changes=changes)

    def _schedule_thin(self, key):
        self._thin = None
        self._thin_key = key
        timer = getattr(self, "_thin_timer", None)
        if timer is None:
            timer = QtCore.QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(self._thin_due)
            self._thin_timer = timer
        timer.start(THIN_PAUSE_MS)

    def _thin_due(self):
        if self._finished or self._applying or press_pull.trial_running():
            return
        try:
            key = self._key()
        except Exception:
            return
        if key != getattr(self, "_thin_key", None) or self._background.pending(key):
            return
        self._measure_thin(key)
        if self._thin is not None:
            self.refresh_status()

    def _measure_thin(self, key):
        self._thin = None
        built = getattr(self, "_built", None)
        if built is None or built[0] != key or not built[3]:
            return
        try:
            text = offset_face.thin_wall_text(offset_face.thin_walls(built[1], built[2], built[3]))
        except Exception as exc:
            App.Console.PrintLog("[HD] press pull thin-wall check skipped: %s\n" % exc)
            return
        if text:
            self._thin = (key, text)
            App.Console.PrintLog("[HD] press pull preview: %s\n" % text)

    def _thin_line(self):
        thin = getattr(self, "_thin", None)
        if thin is None or thin[0] != self._key():
            return ""
        return " %s%s." % (thin[1][0].upper(), thin[1][1:])

    def update_preview(self):
        self._background.cancel()
        self._ghost_timer.stop()
        self._scheduled_preview_key = None
        if self._finished:
            self.ghost.clear(forget=True)
            return
        if self._applying:
            return
        if press_pull.trial_running():
            self._ghost_timer.start()
            return
        key = self._key()
        start = time.perf_counter()
        refusal, parts = None, []
        try:
            parts = self.preview_parts()
        except press_pull.TrialBusy:
            self._ghost_timer.start()
            return
        except HDError as exc:
            refusal = problem_text(exc)
        except Exception as exc:
            App.Console.PrintLog("[HD] press pull preview skipped: %s\n" % exc)
        if parts:
            self.ghost.show_instances(parts)
        else:
            self.ghost.clear()
        if refusal is None:
            self._schedule_thin(key)
        else:
            self._thin = None
        self.preview_ms = (time.perf_counter() - start) * 1000.0

        changed = self._preview is None or self._preview != (key, refusal)
        self._preview = (key, refusal)
        if changed:
            self.refresh_status()

    def refresh_status(self, *args):
        if self._finished:
            return
        if press_pull.trial_running():
            self._defer_refresh()
            return
        try:
            self.face.clear_button.setVisible(bool(self.face.items))
            self.same_holes.setEnabled(bool(self.face.items))
        except RuntimeError:
            return
        self.schedule_preview()
        missing = self.refresh_ok()
        refused = self._pick_refusal
        if refused is not None:
            if refused[0] == self._key():
                self.set_status(refused[1], error=True, report=False)
                return
            self._pick_refusal = None
        if missing:
            refusal = self.preview_refusal()

            self.set_status(self._with_note(missing), error=bool(refusal),
                            report=not (refusal and missing == refusal))
            return
        body, role, what, _error = self.plan_state()
        if role in ("offset", "blend"):
            self.set_status(self._with_note("%s in %s.%s" % (what, object_text(body), self._thin_line())))
        else:
            self.set_status(self._with_note("OK %s in %s.%s" % (what, object_text(body), self._thin_line())))

    def _with_note(self, line):
        note = self._note()
        return line if not note else "%s. %s" % (note, line)

    def _say_thin_after_ok(self, before, feature, names, delta):
        try:
            text = offset_face.thin_wall_text(offset_face.thin_walls(before, feature.Shape, _moved(names, delta)))
        except Exception as exc:
            App.Console.PrintLog("[HD] press pull thin-wall check skipped: %s\n" % exc)
            return
        if not text:
            return
        line = "Press Pull: %s in %s" % (text, getattr(feature, "Label", "the body"))
        App.Console.PrintLog("[HD] %s\n" % line)
        try:
            from hybriddesign.gui import status
            status.show(line, 10000)
        except Exception as exc:
            App.Console.PrintLog("[HD] status bar not written: %s\n" % exc)

    def apply(self):
        problem = self._distance_problem()
        if problem:
            raise HDError(problem)
        refused = self.preview_refusal()
        if refused:
            raise HDError(refused)
        body, names, error = self.targets()
        if error:
            raise HDError(error)
        delta = self.distance.hd_value()
        if self.feature is not None:
            self._show_feature()
        tx = self.ctx.get("tx")
        if tx is not None and not tx.open:
            tx.begin()
        try:
            if self.feature is not None:
                before = self.feature.BaseFeature.Shape
                press_pull.edit_offset_face(self.feature, names, delta, self.mode())
                self._say_thin_after_ok(before, self.feature, names, delta)
                return
            before = body.Tip.Shape
            obj, role = press_pull.press_pull_faces(body, names, delta, self.mode())
            if role == "offset":
                self._say_thin_after_ok(before, obj, names, delta)
        except Exception:
            try:
                self.ctx["abort"]()
            except Exception as exc:
                App.Console.PrintLog("[HD] abort after a refused Press Pull failed: %s\n" % exc)
            if self.feature is not None and self._rolled_back:
                self._roll_back_view()
            raise


THIN_PAUSE_MS = 400


def _moved(names, delta):
    moved = {}
    for name in names:
        try:
            moved[offset_face.face_index(name)] = float(delta)
        except ValueError:
            continue
    return moved


def open(ctx):
    PressPullPanel(ctx).show()


def edit(feature):
    import FreeCADGui as Gui
    from hybriddesign.gui import commands, context_gui
    from hybriddesign.gui.panels import base as panels_base
    try:
        open_panel = panels_base.active_panel()
        if open_panel is not None:
            if getattr(open_panel, "feature", None) is feature:
                return True
            open_panel.reject()
    except Exception as exc:
        App.Console.PrintLog("[HD] could not close the open panel: %s\n" % exc)
    if Gui.Control.activeDialog():
        commands.report_error(commands.panel_open_error())
        return False
    doc = feature.Document
    ctx = context_gui.current(doc) or {"doc": doc}

    tx = context_gui.Transaction(doc, "HD Edit Offset Face")
    ctx.update({"selection": [], "sketch": None, "tx": tx, "commit": tx.commit, "abort": tx.abort})
    try:
        tx.at_ok()
        PressPullPanel(ctx, feature).show()
    except Exception as exc:
        tx.abort()
        commands.report_error(exc)
        return False
    return True
