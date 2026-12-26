# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The Section panel: place, flip and offset the cut, and say what the caps cost."""
import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from hybriddesign.gui import responsiveness, section

SLIDER_STEPS = 1000
STEPS_OVER_MS = 350
WIDTH_STEPS = 2
TOOL = "HD_Section"
PICK_HINT = "Click a flat face, an origin plane or a sketch"
PICK_TIP = ("While this is pressed, a click on a flat face, an origin plane, a datum plane or a sketch - in the 3D view "
            "or the tree - puts the cut on it; the offset then moves it along the normal")
PICK_TEXT_PX = 240


class SectionPanel(QtCore.QObject):
    title = "Section"

    def __init__(self, ctx=None, obj=None, created=False):
        super().__init__()
        self.ctx = ctx or {}
        self.state = section.state_for()
        self.object = obj

        self.closed = False
        self.created = created
        self.before = None
        if obj is not None:
            from hybriddesign.ops import section_feature
            self.before = section_feature.snapshot(obj)
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle(self.title)
        outer = QtWidgets.QVBoxLayout(self.form)
        outer.setContentsMargins(6, 6, 6, 4)
        outer.setSpacing(4)
        form = QtWidgets.QFormLayout()
        form.setLabelAlignment(QtCore.Qt.AlignRight)
        form.setVerticalSpacing(4)
        outer.addLayout(form)

        self.axis = QtWidgets.QComboBox()
        self.axis.addItems(["X", "Y", "Z", section.FACE])
        self.axis.setToolTip("Which way the cut faces: a preset, or Face - the face or plane picked below")
        form.addRow("Plane", self.axis)

        self.pick = QtWidgets.QPushButton(PICK_HINT)
        self.pick.setCheckable(True)
        self.pick.setChecked(True)
        self.pick.setToolTip(PICK_TIP)
        form.addRow("Face", self.pick)

        row = QtWidgets.QHBoxLayout()
        self.slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.slider.setRange(0, SLIDER_STEPS)
        self.value = QtWidgets.QDoubleSpinBox()
        self.value.setDecimals(2)
        self.value.setSuffix(" mm")
        row.addWidget(self.slider, 1)
        row.addWidget(self.value)
        form.addRow("Offset", row)

        self.flip = QtWidgets.QPushButton("Flip")
        self.flip.setToolTip("Keep the other half")
        form.addRow("", self.flip)

        self.three = QtWidgets.QCheckBox("Three orthogonal planes")
        form.addRow("", self.three)
        self.manipulator = QtWidgets.QCheckBox("FreeCAD's handle on the plane")
        self.manipulator.setToolTip("Show the stock dragger so the plane can be moved in the 3D view")
        form.addRow("", self.manipulator)
        self.caps = QtWidgets.QCheckBox("Cap and hatch the cut")
        self.caps.setToolTip("Build the section faces of the parts the plane crosses, in the "
                             "background, when the plane stops moving. Off leaves the cut hollow, "
                             "which is what FreeCAD's own clipping does.")
        form.addRow("", self.caps)

        line = QtWidgets.QHBoxLayout()
        self.width_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.width_slider.setRange(int(section.OUTLINE_WIDTH_MIN * WIDTH_STEPS),
                                   int(section.OUTLINE_WIDTH_MAX * WIDTH_STEPS))
        self.width_slider.setPageStep(WIDTH_STEPS)
        self.width_value = QtWidgets.QDoubleSpinBox()
        self.width_value.setDecimals(1)
        self.width_value.setSingleStep(1.0 / WIDTH_STEPS)
        self.width_value.setRange(section.OUTLINE_WIDTH_MIN, section.OUTLINE_WIDTH_MAX)
        self.width_value.setSuffix(" px")
        for widget in (self.width_slider, self.width_value):
            widget.setToolTip("How wide the contour of the cut faces is drawn, in pixels (remembered)")
        line.addWidget(self.width_slider, 1)
        line.addWidget(self.width_value)
        form.addRow("Outline", line)

        self.status = QtWidgets.QLabel("")
        self.status.setWordWrap(True)
        outer.addWidget(self.status)

        self._fill()
        self.axis.currentTextChanged.connect(self._axis_changed)
        self.steps_over = QtCore.QTimer(self.slider)
        self.steps_over.setSingleShot(True)
        self.steps_over.setInterval(STEPS_OVER_MS)
        self.steps_over.timeout.connect(self._steps_ended)
        self.slider.valueChanged.connect(self._slider_moved)
        self.slider.sliderPressed.connect(self._drag_started)
        self.slider.sliderReleased.connect(self._drag_ended)
        self.value.editingFinished.connect(self._value_typed)
        self.flip.clicked.connect(self._flip)
        self.three.toggled.connect(self._three)
        self.manipulator.toggled.connect(self._manipulator)
        self.caps.toggled.connect(self._caps)
        self.pick.toggled.connect(self._pick_armed)
        self.width_slider.valueChanged.connect(self._width_moved)
        self.width_slider.sliderReleased.connect(self._width_released)
        self.width_value.editingFinished.connect(self._width_typed)
        self._pick_queued = False
        self._watch = _PickWatch(self)
        Gui.Selection.addObserver(self._watch)
        self.state.on_switched = self._switched
        _shown[0] = self

    def _fill(self):
        self._fill_plane()
        width = section.width_in_force()
        self._quiet(self.width_value, width)
        self._quiet(self.width_slider, int(round(width * WIDTH_STEPS)))
        self.three.setChecked(self.state.three)
        self.manipulator.setChecked(self.state.manipulator)
        self.caps.setChecked(section.caps_enabled())

    def _fill_plane(self):
        low, high = self.state.limits()
        self.value.setRange(low, high)
        self._quiet(self.value, self.state.offset)
        self._quiet(self.slider, self._to_slider(self.state.offset))
        self._quiet_axis(self.state.axis)
        picked = self.state.picked
        ref = picked["ref"] if picked and picked.get("ref") and self.state.axis == section.FACE else ""

        self.pick.setText(self.pick.fontMetrics().elidedText(ref, QtCore.Qt.ElideLeft, PICK_TEXT_PX) if ref
                          else PICK_HINT)
        self.pick.setToolTip((ref + "\n\n" if ref else "") + PICK_TIP)

    @staticmethod
    def _quiet(widget, value):
        widget.blockSignals(True)
        try:
            widget.setValue(value)
        finally:
            widget.blockSignals(False)

    def _to_slider(self, offset):
        low, high = self.state.limits()
        span = (high - low) or 1.0
        return int(round((offset - low) / span * SLIDER_STEPS))

    def _from_slider(self, position):
        low, high = self.state.limits()
        return low + (high - low) * position / float(SLIDER_STEPS)

    def _axis_changed(self, axis):
        if self.closed:
            return
        if axis == section.FACE and not self.state.picked:
            self._quiet_axis(self.state.axis)
            self.pick.setChecked(True)
            self.status.setText(PICK_HINT + " in the 3D view or the tree.")
            return
        self.state.set_axis(axis)
        self._fill_plane()
        self._drag_ended()

    def _quiet_axis(self, axis):
        self.axis.blockSignals(True)
        try:
            self.axis.setCurrentText(axis)
        finally:
            self.axis.blockSignals(False)

    def _pick_armed(self, on):
        if self.closed:
            return
        if on and not (self.state.picked and self.state.axis == section.FACE):
            self.status.setText(PICK_HINT + " in the 3D view or the tree.")

    def selection_added(self):
        if not Gui.Control.activeDialog():
            self._unwatch()
            return
        if self.closed or not self.pick.isChecked() or self._pick_queued:
            return
        self._pick_queued = True
        responsiveness.forget_input(TOOL)
        responsiveness.change(TOOL)
        QtCore.QTimer.singleShot(0, self._take_pick)

    def _take_pick(self):
        self._pick_queued = False
        if self.closed:
            return
        from hybriddesign import HDError
        from hybriddesign.gui import selection, section_pick
        with responsiveness.measure(TOOL, "pick"):
            picks = selection.picks()
            if not picks:
                responsiveness.drop(TOOL)
                return
            try:
                plane = section_pick.plane_of_pick(picks[-1])
            except HDError as exc:
                responsiveness.drop(TOOL)
                self.status.setText(exc.message + ".")
                self._clear_selection()
                return
            except Exception as exc:
                responsiveness.drop(TOOL)
                self.status.setText("That pick gives no plane (%s)." % exc)
                self._clear_selection()
                return
            self.state.set_plane(plane)
            self._fill_plane()
            self._clear_selection()
        self._drag_ended(owed=True)

    @staticmethod
    def _clear_selection():
        from hybriddesign.gui import linked
        with linked.quiet():
            Gui.Selection.clearSelection()

    def _width_moved(self, position):
        if self.closed:
            return
        with responsiveness.measure(TOOL, "outline"):
            width = position / float(WIDTH_STEPS)
            self._quiet(self.width_value, width)
            section.set_outline_width(width, remember=not self.width_slider.isSliderDown())

    def _width_released(self):
        if self.closed:
            return
        section.set_outline_width(self.width_slider.value() / float(WIDTH_STEPS))

    def _width_typed(self):
        if self.closed:
            return
        width = section.set_outline_width(self.width_value.value())
        self._quiet(self.width_slider, int(round(width * WIDTH_STEPS)))

    def _drag_started(self):
        if self.closed:
            return
        self.state.begin_drag()

    def _slider_moved(self, position):
        if self.closed:
            return
        with responsiveness.measure(TOOL, "drag"):
            offset = self._from_slider(position)
            self._quiet(self.value, offset)
            if self.slider.isSliderDown():
                self.state.drag_to(offset)
            else:
                if not self.state.dragging:
                    self.state.begin_drag()
                self.state.drag_to(offset)
                self.steps_over.start()
            self.status.setText("")

    def _steps_ended(self):
        if not self.closed and self.state.dragging and not self.slider.isSliderDown():
            self._drag_ended()

    def _value_typed(self):
        if self.closed:
            return
        self.state.set_offset(self.value.value())
        self._quiet(self.slider, self._to_slider(self.value.value()))
        self._drag_ended()

    def _flip(self):
        if self.closed:
            return
        self.state.flip()
        self._drag_ended()

    def _three(self, on):
        if self.closed:
            return
        self.state.set_three(on)
        self._drag_ended()

    def _manipulator(self, on):
        if self.closed:
            return
        self.state.set_manipulator(on)
        self._drag_ended()

    def _caps(self, on):
        if self.closed:
            return
        section.set_caps_enabled(on)
        if on:
            self._drag_ended()
        else:
            self.status.setText("The cut is hollow, as FreeCAD's own clipping leaves it.")

    def _save(self):
        if self.object is None:
            return []
        self.state.feature = self.object
        return self.state.save_to_feature()

    def _drag_ended(self, owed=False):
        if self.closed:
            return
        self._save()
        if not section.caps_enabled():
            responsiveness.drop(TOOL)
            return
        self.status.setText("Building the section faces...")
        if not (owed and responsiveness.owed(TOOL)):
            responsiveness.change(TOOL)
        responsiveness.awaiting(TOOL)
        self._refine_from = responsiveness.now(), responsiveness.marks()
        self.state.on_progress = self._refining
        self.state.on_cutting = self._cutting
        self.state._cut_said = 0.0
        self.state.end_drag(on_done=self._caps_done, on_shown=self._caps_shown)

    def _caps_shown(self, result):
        responsiveness.settle(TOOL)
        left = result.get("refining") or []
        if left and not self.closed:
            text = "%d parts capped; making their exact faces in the background..." % len(left)
            try:
                self.status.setText(text)
            except RuntimeError:
                return
            responsiveness.progress(text)
            responsiveness.cancel_offered()

    def _cutting(self, text):
        if self.closed:
            return
        try:
            self.status.setText(text)
            self.status.repaint()
        except RuntimeError:
            return
        responsiveness.progress(text)

    def _refining(self, done, total):
        if self.closed or not total:
            return
        text = "Exact section faces: %d of %d parts" % (min(done, total), total)
        try:
            self.status.setText(text)
        except RuntimeError:
            return
        responsiveness.progress(text)

    def _switched(self, on):
        if self.closed:
            return
        try:
            self.status.setText("" if on else "The cut is off: the section is hidden in the tree.")
        except RuntimeError:
            return
        if on:
            QtCore.QTimer.singleShot(0, self._drag_ended)

    def _caps_done(self, result):
        responsiveness.settle(TOOL)
        start = getattr(self, "_refine_from", None)
        self._refine_from = None
        if start is not None and not result.get("killed"):
            responsiveness.record(TOOL, "refine", (responsiveness.now() - start[0]) * 1000.0, since=start[1])
        if not self.closed and not self.state.on:
            return
        try:
            if result.get("error"):
                self.status.setText("%s - the parts it did not reach stay hollow (%d of %d capped)."
                                    % (result["error"], len(result.get("caps", {})),
                                       len(result.get("requested", []))))
            elif not result.get("requested"):
                self.status.setText("Nothing the plane crosses.")
            else:
                line = "%d of %d parts capped in %.1f s." % (len(result.get("caps", {})),
                                                             len(result["requested"]),
                                                             result.get("wall_s", 0.0))
                empty = len(result.get("no_section", []))
                if empty:
                    line += " %d had no material on the plane." % empty
                self.status.setText(line)
        except RuntimeError:
            pass

    def getStandardButtons(self):
        return QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel

    def _hold_undo(self):
        try:
            from hybriddesign.gui import undo_gate
            undo_gate.hold_for_panel(self.reject)
            self._undo_held = True
        except Exception as exc:
            App.Console.PrintLog("[HD] section: Undo not taken by the panel (%s)\n" % exc)

    def _unwatch(self):
        if getattr(self, "_undo_held", False):
            self._undo_held = False
            try:
                from hybriddesign.gui import undo_gate
                undo_gate.release_panel()
            except Exception as exc:
                App.Console.PrintLog("[HD] section: Undo not given back (%s)\n" % exc)
        self.state.on_switched = None
        if _shown[0] is self:
            _shown[0] = None
        watch, self._watch = getattr(self, "_watch", None), None
        if watch is not None:
            try:
                Gui.Selection.removeObserver(watch)
            except Exception:
                pass
        try:
            if self.width_slider.isSliderDown():
                section.set_outline_width(self.width_slider.value() / float(WIDTH_STEPS))
        except RuntimeError:
            pass

    def accept(self):
        if self.closed:
            return True
        responsiveness.drop(TOOL)
        self._save()
        self.closed = True
        self._unwatch()
        Gui.Control.closeDialog()
        return True

    def reject(self):
        if self.closed:
            return True
        responsiveness.drop(TOOL)
        self.closed = True
        self._unwatch()
        try:
            if self.created and self.object is not None:
                document = self.object.Document
                self.state.feature = None
                self.state.enable(False)
                document.removeObject(self.object.Name)
            elif self.object is not None and self.before is not None:
                from hybriddesign.ops import section_feature
                section_feature.restore(self.object, self.before)
                self.state.read_settings(self.before["settings"])
                self.state.update_plane()
                if section.caps_enabled():
                    self.state.build_caps()
            else:
                self.state.enable(False)
        except Exception as exc:
            App.Console.PrintLog("[HD] section: not switched off (%s)\n" % exc)
        Gui.Control.closeDialog()
        return True

    def isAllowedAlterDocument(self):
        return False


_shown = [None]


def row_deleted(obj):
    panel = _shown[0]
    if panel is None or panel.closed or panel.object is not obj:
        return False
    panel.object = None
    QtCore.QTimer.singleShot(0, panel.reject)
    return True


class _PickWatch(object):
    def __init__(self, panel):
        self.panel = panel

    def addSelection(self, *_args):
        try:
            self.panel.selection_added()
        except RuntimeError:
            self.panel._unwatch()

    def setSelection(self, *_args):
        self.addSelection()


def open(ctx=None, obj=None, **_kwargs):
    from hybriddesign.ops import section_feature
    state = section.state_for()
    if state is None:
        from hybriddesign import HDError
        raise HDError("Section needs a 3D view", "Open a document first")
    state.measure()
    section.keep_scene(state)
    created = False
    if obj is None:
        obj = state.feature
    if obj is None or not section_feature.is_section(obj):
        document = (ctx or {}).get("doc") or App.ActiveDocument
        selected = [o for o in section_feature.sections(document)] if document is not None else []
        if selected:
            obj = selected[0]
        elif document is not None:
            obj = section_feature.create(document)
            created = True

    from hybriddesign.gui import section_pick
    preselected = section_pick.current_plane()
    if obj is not None:
        state.feature = obj
        state.read_settings(section_feature.settings_of(obj))
        try:
            obj.ViewObject.Visibility = True
        except Exception:
            pass
    if preselected is not None:
        state.measure()
        state.set_plane(preselected)
    if not state.on:
        state.enable(True)
        if created and preselected is None:
            state.face_the_cut()
    else:
        state.update_plane()
    if preselected is not None:
        SectionPanel._clear_selection()
    panel = SectionPanel(ctx, obj=obj, created=created)
    try:
        Gui.Control.showDialog(panel)
    except Exception:
        panel._unwatch()
        raise
    panel._hold_undo()

    if section.caps_enabled():
        responsiveness.change(TOOL)
        responsiveness.awaiting(TOOL)
        panel.status.setText("Building the section faces...")
        panel._save()
        state.pass_owed = True

        QtCore.QTimer.singleShot(0, lambda: QtCore.QTimer.singleShot(0, lambda: panel._drag_ended(owed=True)))
    from hybriddesign.gui.panels import base
    base._arm_keys()
    return panel
