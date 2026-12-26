# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The review as a block of the Tasks view, its scene the main 3D view."""
import json
import os

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign import review_marks as rm
from hybriddesign.gui import review_dock, theme, viewhook
from hybriddesign.gui.panels.base import SegmentedChoice
from hybriddesign.gui.review_dock import Popup, ReviewBody
from hybriddesign.gui.review_main import MainScene

GENERAL = "User parameter:BaseApp/Preferences/General"
SELECT_TIP = ("Select: the mouse is FreeCAD's as usual, nothing is marked (Esc in the 3D view comes back here from the "
              "other modes)")


DRAFT = "draft:"
NEW = "new"
ROWS = 6
ROWS_MS = 250
MARKS_PX = 130
CHAT_PX = 90
UNDER_PX = 14


class _Watcher:
    title = "Review"

    def __init__(self, frame):
        from hybriddesign.gui.commands import icon_for
        self.widgets = [frame]
        self.icon = icon_for("HD_ReviewParts")

    def shouldShow(self):
        return True


class ChatEdit(QtWidgets.QPlainTextEdit):
    returnPressed = QtCore.Signal()
    escaped = QtCore.Signal()
    grown = QtCore.Signal()
    LINES = (1, 6)

    def __init__(self, parent):
        QtWidgets.QPlainTextEdit.__init__(self, parent)
        self.setTabChangesFocus(True)
        self.setMinimumWidth(60)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.textChanged.connect(self._grow)

    def text(self):
        return self.toPlainText()

    def setText(self, text):
        self.setPlainText(text)

    def _grow(self):
        lines = max(self.LINES[0], min(self.LINES[1], int(self.document().size().height())))
        h = int(lines * self.fontMetrics().lineSpacing() + 2 * self.document().documentMargin() + 2 * self.frameWidth() + 8)
        if h != self.height():
            self.setFixedHeight(h)
            self.grown.emit()

    def resizeEvent(self, event):
        QtWidgets.QPlainTextEdit.resizeEvent(self, event)
        self._grow()

    def setFont(self, font):
        QtWidgets.QPlainTextEdit.setFont(self, font)
        self._grow()

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and \
                not event.modifiers() & QtCore.Qt.ShiftModifier:
            self.returnPressed.emit()
            return
        if event.key() == QtCore.Qt.Key_Escape:
            self.escaped.emit()
            return
        QtWidgets.QPlainTextEdit.keyPressEvent(self, event)


ASSEMBLY_TIP = ("One text for the whole assembly, for example: make the plate 14 mm thick, put the bracket on it and join "
                "them, add the post from Post.FCStd. A lead agent gives each part to an agent of its own, then has the "
                "parts placed and joined - Enter sends it")
PART_TIP = ("What to do with %s - Enter sends it to an agent of its own, with the marks you made. The list beside Send "
            "chooses another part or the whole assembly")
WHOLE = "the whole assembly"
TELL_TIP = ("Your message to the agent: the answer to its question, or what to change - Enter sends it (a part waiting for "
            "review goes back to the agent)")


class ReviewBlock(ReviewBody, QtWidgets.QWidget):
    MODE_TEXT = dict(review_dock.MODE_TEXT, view="Select")
    MAIN_VIEW = True
    NAMES_PARTS = True

    def __init__(self):
        QtWidgets.QWidget.__init__(self)
        self.setObjectName("HD_ReviewBlock")
        self._init_body()
        self._popup = None
        self.drafts = []
        self.addressed = []
        self.away = []
        self.up = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self.setStyleSheet("QPushButton { min-width: 30px; padding-left: 6px; padding-right: 6px; } "
                           "QToolButton[%s=\"true\"] { padding-left: 5px; padding-right: 5px; }" % theme.SEGMENT_PROPERTY)
        self._make_tools(self)
        self.width_slider.setMinimumWidth(24)
        lay.addWidget(self.modes)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(3)
        for b in self.color_buttons.values():
            row.addWidget(b)
        row.addWidget(self.width_slider, 1)
        row.addWidget(self.width_label)
        lay.addLayout(row)
        aside = QtWidgets.QWidget(self)
        rows = QtWidgets.QVBoxLayout(aside)
        rows.addLayout(self._parts_row(aside))
        rows.addLayout(self._marks_row(aside))
        aside.hide()
        self.notes_list.setMinimumWidth(60)
        self.notes_list.setWordWrap(True)
        self.notes_list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        lay.addWidget(self.notes_list)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(2)
        row.addWidget(self.delete_mark_button)
        row.addStretch(1)
        row.addWidget(self.help_button)
        row.addWidget(self.close_button)
        lay.addLayout(row)
        lay.addWidget(self._agent_panel(self))
        lay.addWidget(self.ghost_box)
        self.state = QtWidgets.QLabel(self)
        self.state.setWordWrap(True)
        self.state.setMinimumWidth(60)
        lay.addWidget(self.state)
        self._rows_timer = QtCore.QTimer(self)
        self._rows_timer.setSingleShot(True)
        self._rows_timer.setInterval(ROWS_MS)
        self._rows_timer.timeout.connect(self._show_rows)
        self._statuses = None
        self._area = None
        self._fit_timer = QtCore.QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self._fit)
        self.chat_input.grown.connect(self._fit_timer.start)
        self.scene = MainScene()
        self.scene.on_left = self._left
        self.scene.on_frame = self._shade_strokes
        self.scene.on_escape = self._escape
        self.scene.on_dialog = lambda: self.set_mode("view")
        self.set_mode("view")
        self._refresh_ghosts()
        self._refresh_list()

    def _refresh_list(self):
        ReviewBody._refresh_list(self)
        w = self.notes_list
        n = w.count()
        w.setVisible(n > 0)
        if n:
            w.setFixedHeight(min(MARKS_PX, sum(w.sizeHintForRow(i) for i in range(n)) + 2 * w.frameWidth() + 8))
        self._fit_timer.start()
        self._send_ui()

    def _refresh_ghosts(self):
        ReviewBody._refresh_ghosts(self)
        self.ghost_box.setVisible(self.ghost_box.isEnabled())
        self._fit_timer.start()

    def _fit(self):
        area = self.parentWidget()
        while area is not None and not isinstance(area, QtWidgets.QScrollArea):
            area = area.parentWidget()
        if area is not self._area and area is not None:
            area.viewport().installEventFilter(self)
            self._area = area
        if area is None or not self.chat.isVisibleTo(self):
            return
        top = self.mapTo(area.widget(), QtCore.QPoint(0, 0)).y()
        rest = self.layout().totalHeightForWidth(self.width()) - self.chat.height()
        self.chat.setFixedHeight(max(CHAT_PX, area.viewport().height() - top - rest - UNDER_PX))

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.Resize and self._area is not None and obj is self._area.viewport():
            self._fit_timer.start()
        return ReviewBody.eventFilter(self, obj, event)

    def showEvent(self, event):
        QtWidgets.QWidget.showEvent(self, event)
        self._fit_timer.start()

    def _make_modes(self, parent):
        order = ("view", "pick", "stroke")
        self.modes = SegmentedChoice([(m, self._mode_tip(m), "", self.MODE_TEXT[m]) for m in order], 0, parent)
        self.modes.changed.connect(self.set_mode)
        self.mode_buttons = dict(zip(order, self.modes.buttons))
        for m, b in self.mode_buttons.items():
            b.setObjectName("HD_ReviewMode_" + m)

    def _agent_row(self):
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(4)
        b = self.agent_buttons
        for k, w in enumerate((self.save_button, b["send"], b["accept"], b["reject"], b["back"], b["stop"])):
            w.setMinimumWidth(40)
            grid.addWidget(w, k // 2, k % 2)
        return grid

    def _make_chat_input(self, box):
        return ChatEdit(box)

    def _chat_rows(self, lay):
        lay.addWidget(self.chat_input)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(3)
        row.addWidget(self.chat_mic)

        self.to = QtWidgets.QComboBox(self)
        self.to.setObjectName("HD_ReviewTo")
        self.to.setToolTip("Whom your text is for: the part you selected, another marked part, or the whole assembly (a lead "
                           "agent gives the work out to the parts' agents)")
        self.to.setMinimumWidth(50)
        self.to.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.to.activated.connect(self._to_chosen)
        self.chat_input.escaped.connect(self._to_the_view)
        row.addWidget(self.to, 1)
        row.addStretch(0)
        row.addWidget(self.chat_font_row)
        row.addWidget(self.chat_button)
        lay.addLayout(row)
        self.chat_font_row.findChild(QtWidgets.QLabel).hide()

    def _make_sessions(self, box):
        w = QtWidgets.QListWidget(box)
        w.setObjectName("HD_ReviewAgents")
        w.setMinimumWidth(60)
        w.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        w.setTextElideMode(QtCore.Qt.ElideRight)
        w.setToolTip("The agents: one for each file of the marked parts, what each does now. Click one to see its part, "
                     "its chat and to accept or reject its work")
        w.itemClicked.connect(lambda item: self._session_chosen(item.data(QtCore.Qt.UserRole)))
        w.hide()
        return w

    def _fill_sessions(self, items, here):
        self.sessions.clear()
        for n, (parts, marksets, _saved) in enumerate(self.drafts):
            there = [pv for pv in review_dock.still_there(parts) if marksets[pv.key].tasks or marksets[pv.key].notes]
            if not there:
                continue
            item = QtWidgets.QListWidgetItem("Marks not sent: %s" % ", ".join(pv.label for pv in there))
            item.setData(QtCore.Qt.UserRole, "%s%d" % (DRAFT, n))
            self.sessions.addItem(item)
        if not self._may_give():
            item = QtWidgets.QListWidgetItem("+ New task")
            item.setData(QtCore.Qt.UserRole, NEW)
            item.setToolTip("Leave the task shown (its agent goes on): mark other parts, or write a task for the whole "
                            "assembly in the line below")
            self.sessions.addItem(item)
        for folder, text in items:
            item = QtWidgets.QListWidgetItem(text)
            item.setData(QtCore.Qt.UserRole, folder)
            item.setData(QtCore.Qt.UserRole + 1, text)
            self.sessions.addItem(item)
            if here and os.path.normcase(folder) == here:
                self.sessions.setCurrentItem(item)
        n = self.sessions.count()
        self.sessions.setVisible(n > 0)
        self._fit_timer.start()
        if n:
            self.sessions.setFixedHeight(min(n, ROWS) * max(18, self.sessions.sizeHintForRow(0))
                                         + 2 * self.sessions.frameWidth() + 8)
        self._show_rows()

    def _show_rows(self):
        from hybriddesign.gui import agent_task
        if not self.on_screen():
            return
        statuses = sorted((k, s.status) for k, s in agent_task.SESSIONS.items())
        if statuses != self._statuses:
            self._statuses = statuses
            self.refresh_sessions()
            return
        for i in range(self.sessions.count()):
            item = self.sessions.item(i)
            folder, text = item.data(QtCore.Qt.UserRole), item.data(QtCore.Qt.UserRole + 1)
            if folder == NEW or folder.startswith(DRAFT):
                continue
            s = agent_task.session_for(folder)
            doing = agent_task.activity(s)
            status = s.status if s is not None else "new"
            if s is not None and doing and status in agent_task.LIVE:
                text = "%s%s - %s" % (agent_task.INDENT if s.data.get("lead") else "", s.part_label, doing)
            item.setText(text)
            item.setToolTip("%s\n%s" % (item.data(QtCore.Qt.UserRole + 1), doing or ""))
            pix = QtGui.QPixmap(12, 12)
            pix.fill(QtGui.QColor.fromRgbF(*agent_task.PIN_RGB.get(status, agent_task.PIN_RGB["new"])))
            item.setIcon(QtGui.QIcon(pix))
        if self.session is not None and self.session.status == "queued":
            self._agent_ui()

    def agents_changed(self, _session):
        if not self._rows_timer.isActive():
            self._rows_timer.start()

    def _session_chosen(self, folder):
        if not folder or _same(folder, self.last_saved):
            self.take_back()
            return
        if folder.startswith(DRAFT):
            draft = self.drafts.pop(int(folder[len(DRAFT):]))
            self.put_aside()
            self._take(draft)
            return
        if folder == NEW:
            self.put_aside()
            self._leave_task()
            return
        ReviewBody._session_chosen(self, folder)
        self.refresh_sessions()

    def bring_aside(self, folder):
        draft = next((x for x in self.drafts if _same(folder, x[2])), None)
        if draft is not None and review_dock.still_there(draft[0]):
            self.drafts.remove(draft)
            self._take(draft)

    def _check_parts(self):
        before = [(pv, self.marksets[pv.key]) for pv in self.parts]
        ReviewBody._check_parts(self)
        here = set(pv.key for pv in self.parts)
        left = [(pv, ms, self.dirty, self.last_saved) for pv, ms in before
                if pv.key not in here and (ms.tasks or ms.notes or self.last_saved) and review_dock.document_of(pv) is None]
        self.away += left
        if left and not self.parts:
            self.dirty = False

    def take_back(self):
        from hybriddesign.gui import review_scene
        if self.away and self._busy():
            QtCore.QTimer.singleShot(500, self._take_back_later)
            return
        away, self.away, back, other = self.away, [], [], []
        for pv, ms, dirty, saved in away:
            doc = review_dock.document_of(pv)
            obj = doc.getObject(pv.owner.get("object") or "") if doc is not None else None
            if obj is None:
                self.away.append((pv, ms, dirty, saved))
                continue
            new = review_scene.part_view(obj, key=pv.key, placement=pv.placement)
            new.source = pv.source
            if pv.key not in self.marksets and (_same(saved, self.last_saved) or not saved and not self.last_saved):
                back.append((new, ms, dirty))
            else:
                other.append((new, ms, dirty, saved))
        self._put_in_rows(other)
        if back:
            dirty = self.dirty or any(x[2] for x in back)
            self.set_parts(self.parts + [x[0] for x in back],
                           dict(self.marksets, **dict((x[0].key, x[1]) for x in back)))
            self.dirty = dirty
            self.refresh_parts()
            self.say("%s open again: %s back" % (", ".join(x[0].label for x in back),
                                                 "its marks are" if len(back) == 1 else "their marks are"))
        if len(self.away) != len(away) or self.drafts:
            self.refresh_sessions()

    def _take_back_later(self):
        if alive(self) and self.on_screen():
            self.take_back()

    def take_away(self):
        self._put_in_rows(self.away)
        self.away = []

    def _put_in_rows(self, away):
        lots = {}
        for pv, ms, dirty, saved in away:
            if dirty and (ms.tasks or ms.notes):
                parts, marksets, _saved = lots.setdefault(os.path.normcase(saved or ""), ([], {}, saved))
                parts.append(pv)
                marksets[pv.key] = ms
        self.drafts += list(lots.values())

    def put_aside(self):
        if self.dirty and any(ms.tasks or ms.notes for ms in self.marksets.values()):
            self.drafts.append((list(self.parts), self.marksets, self.last_saved))
        self.dirty = False

    def _leave_task(self):
        self.attach_session(None)
        self.set_parts([])
        self.dirty, self.last_saved = False, None
        self.refresh_sessions()

    def _take(self, draft):
        from hybriddesign.gui import agent_task
        parts, marksets, saved = draft
        session = agent_task.SESSIONS.get(agent_task._key(saved)) if saved else None
        self.attach_session(None)
        self.set_parts(review_dock.still_there(parts), marksets)
        self.dirty, self.last_saved = True, saved
        self.refresh_parts()
        if session is not None and session.status in agent_task.OPEN:
            self.attach_session(session)
        self.refresh_sessions()

    def _not_its(self, keys):
        rest = [pv for pv in self.parts if pv.key in keys]
        self.drafts.append((rest, dict((pv.key, self.marksets[pv.key]) for pv in rest), None))
        own = [pv for pv in self.parts if pv.key not in keys]
        self.set_parts(own, dict((pv.key, self.marksets[pv.key]) for pv in own))
        self.say("The marks on %s are not this agent's (a part in another file): they wait in the list, not sent"
                 % ", ".join(pv.label for pv in rest))
        self.refresh_sessions()

    def assembly_text(self):
        return self.chat_input.text().strip() if self._may_give() and not self._to_parts() else ""

    def write_to(self, parts):
        self.addressed = [pv.key for pv in parts]
        self._agent_ui()
        if self._may_give():
            self.chat_input.setFocus(QtCore.Qt.OtherFocusReason)

    def _to_the_view(self):
        view = Gui.activeView()
        if view is not None and hasattr(view, "graphicsView"):
            view.graphicsView().setFocus(QtCore.Qt.OtherFocusReason)

    def _to_parts(self):
        return [pv for pv in self.parts if pv.key in self.addressed]

    def _to_chosen(self, row):
        self.addressed = list(self.to.itemData(row) or [])
        self._agent_ui()

    def _refresh_parts_list(self):
        ReviewBody._refresh_parts_list(self)
        if hasattr(self, "to"):
            self._fill_to()

    def _fill_to(self):
        chosen = self._to_parts()
        rows = [([pv.key for pv in chosen], ", ".join(pv.label for pv in chosen))] if len(chosen) > 1 else []
        rows += [([pv.key], pv.label) for pv in self.parts] + [([], WHOLE)]
        self.to.clear()
        for keys, text in rows:
            self.to.addItem("for " + text, keys)
        keys = [pv.key for pv in chosen]
        self.to.setCurrentIndex(next(i for i, row in enumerate(rows) if row[0] == keys))

    def _text_to_parts(self):
        text, parts = self.chat_input.text().strip(), self._to_parts() if self._may_give() else []
        if not text or not parts:
            return
        for pv in parts:
            middle = pv.shape.BoundBox.Center
            self.marksets[pv.key].add_note([], (middle.x, middle.y, middle.z), text)
        self.dirty = True
        self.chat_input.clear()
        self.scene.clear_marks()
        self._redraw_marks()
        self._refresh_list()

    def _may_give(self):
        from hybriddesign.gui import agent_task
        return self.session is None or self.session.status not in agent_task.OPEN

    def _agent_ui(self):
        ReviewBody._agent_ui(self)
        give = self._may_give()
        if give:
            for w in (self.chat_input, self.chat_button, self.chat_mic):
                w.setEnabled(True)
        names = ", ".join(pv.label for pv in self._to_parts())
        self._fill_to()
        self.to.setVisible(give)
        self.chat_input.setPlaceholderText("What to do with %s" % names if give and names else
                                           "A task for the whole assembly" if give else "Tell the agent")
        self.chat_input.setToolTip((PART_TIP % names if names else ASSEMBLY_TIP) if give else TELL_TIP)
        self.agent_buttons["send"].setText("Send marks" if give else "Send to agent")
        if self.session is None and not getattr(self, "_refusal", None):
            self.agent_state.setText("Mark parts and Send marks, or write what to do with %s" % (names or WHOLE))
        for w in (self.chat, self.chat_font_row):
            w.setVisible(self.session is not None)
        self._send_ui()
        if hasattr(self, "_fit_timer"):
            self._fit_timer.start()

    def _send_ui(self):
        from hybriddesign.gui import agent_task
        s = self.session
        if s is not None and s.status in agent_task.LIVE + ("queued",):
            self.agent_buttons["send"].setEnabled(bool(self.dirty))

    def _chat_send(self):
        if not self._may_give():
            ReviewBody._chat_send(self)
        elif self.chat_input.text().strip():
            self._agent_clicked("send")

    def _agent_clicked(self, key):
        text = self.assembly_text() if key == "send" else ""
        if key == "send":
            self._text_to_parts()
        ReviewBody._agent_clicked(self, key)
        if key == "accept" and self.session is not None and self.session.status == "accepted":
            said = self.state.text()
            fresh = self._marks_since(self.last_saved) if self.dirty else []
            self._leave_task()
            if fresh:
                self.set_parts([pv for pv, _ms in fresh], dict((pv.key, ms) for pv, ms in fresh))
                self.dirty = True
            self.say(said)
        if text and not self._may_give():
            self.chat_input.clear()

    def _marks_since(self, folder):
        from hybriddesign import review_box
        try:
            saved = review_box.read_json(os.path.join(folder or "", review_box.REVIEW_FILE)).get("task_marks") or {}
        except (OSError, ValueError):
            saved = {}
        out = []
        for pv in self.parts:
            ms, old = self.marksets[pv.key], saved.get(pv.key) or {}
            known = [json.dumps(x, sort_keys=True) for x in list(old.get("tasks") or []) + list(old.get("notes") or [])]
            fresh = rm.MarkSet(ms.part, *([m for m in marks if json.dumps(m.to_json(), sort_keys=True) not in known]
                                          for marks in (ms.tasks, ms.notes)))
            if fresh.tasks or fresh.notes:
                out.append((pv, fresh))
        return out

    def on_screen(self):
        return self.up

    def _mode_tip(self, mode):
        return SELECT_TIP if mode == "view" else ReviewBody._mode_tip(self, mode)

    @property
    def popup(self):
        p = self._popup
        if p is None or not viewhook._shiboken_valid(p):
            p = self._popup = Popup(self.scene.popup_host() if hasattr(self, "scene") else self, self.feature_labels)
            p.setAttribute(QtCore.Qt.WA_NoMousePropagation, True)
        return p

    def _left(self, kind, x, y, mods):
        if kind == "press":
            self._popup_here()
        ReviewBody._left(self, kind, x, y, mods)

    def _popup_here(self):
        host, p = self.scene.popup_host(), self.popup
        if host is not None and viewhook.key(p.parentWidget()) != viewhook.key(host):
            p.accept()
            p.setParent(host)
            p.hide()

    def _escape(self):
        if self.popup.isVisible():
            self.popup.reject()
        elif self._stroke is None:
            self.set_mode("view")

    def _taken(self, hit):
        i = self.scene.part_index(hit.part)
        done = self._accepted()
        if i < self.scene.kept and not done:
            return i
        pv = self.scene._parts[i]["view"]
        if done or (self.last_saved and not self.dirty and not self._the_leads()):
            stroke = self._stroke
            draft = self._open_draft()
            if draft is not None:
                self._take(draft)
                self._stroke = stroke
                if self.scene.part_index(pv.key) is None:
                    self._add(pv)
                    self.scene.set_parts(self.parts)
                    self._redraw_marks()
                return self.scene.part_index(pv.key)
            self.set_parts([pv])
            self._stroke = stroke
            self.last_saved = None
            self.attach_session(None)
            return 0
        i = self.scene.adopt(i)
        self._add(pv)
        return i

    def _the_leads(self):
        from hybriddesign.gui import agent_task
        s = self.session
        return s is not None and s.LEAD and s.status in agent_task.OPEN

    def _open_draft(self):
        from hybriddesign.gui import agent_task
        for draft in reversed(self.drafts):
            s = agent_task.SESSIONS.get(agent_task._key(draft[2])) if draft[2] else None
            if (s is None or s.status not in agent_task.OPEN) and review_dock.still_there(draft[0]):
                self.drafts.remove(draft)
                return draft
        return None

    def _accepted(self):
        if not self.last_saved or self.dirty:
            return False
        from hybriddesign.gui import review_task
        return review_task.closed(self.last_saved, rejected=False)

    def _add(self, pv):
        self.parts.append(pv)
        self.marksets[pv.key] = rm.MarkSet(dict(pv.owner, label=pv.label))
        self._watch_documents(True)
        self._refresh_parts_list()

    def _show_changes(self):
        self.scene.forget_spare()
        ReviewBody._show_changes(self)

    def start_marking(self):
        self.set_mode("pick")

    def raise_(self):
        show_tasks()


def show_tasks():
    try:
        Gui.Control.showTaskView()
    except Exception as exc:
        App.Console.PrintLog("[HD] review: the Tasks view was not raised (%s)\n" % exc)


def usable():
    return hasattr(Gui.Control, "addTaskWatcher") and App.ParamGet(GENERAL).GetBool("ShowTaskWatcher", True)


_frame = [None]


def alive(block):
    return block is not None and viewhook._shiboken_valid(block)


def in_view(block):
    f = _frame[0]
    return alive(block) and f is not None and viewhook._shiboken_valid(f) and block.parentWidget() is f


def put(block):
    if in_view(block):
        return
    take_out(block)
    frame = QtWidgets.QWidget()
    frame.setObjectName("HD_ReviewFrame")
    lay = QtWidgets.QVBoxLayout(frame)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(block)
    block.show()
    _frame[0] = frame
    Gui.Control.addTaskWatcher([_Watcher(frame)])
    if not Gui.Control.activeDialog() and not Gui.getMainWindow().isAncestorOf(frame):
        App.ParamGet(GENERAL).SetBool("ShowTaskWatcher", True)


def take_out(block):
    if alive(block) and block.parentWidget() is not None:
        block.parentWidget().layout().removeWidget(block)
        block.hide()
        block.setParent(None)
    _frame[0] = None


def remove(block):
    there = in_view(block)
    take_out(block)
    if there:
        Gui.Control.clearTaskWatcher()


def _same(folder, other):
    return bool(folder and other) and os.path.normcase(folder) == os.path.normcase(other)


def revive(old):
    try:
        old.scene.release()
        old._watch_documents(False)
        s = old.session
        if s is not None and old._session_changed in s.listeners:
            s.listeners.remove(old._session_changed)
    except Exception as exc:
        App.Console.PrintLog("[HD] review: the deleted block was not let go of cleanly (%s)\n" % exc)
    new = ReviewBlock()
    new.up = old.up
    new.set_parts(old.parts, old.marksets)
    new.dirty, new.last_saved, new.drafts, new.away = old.dirty, old.last_saved, old.drafts, old.away
    watch_agents(old, False)
    watch_agents(new, True)
    new.attach_session(old.session)
    App.Console.PrintLog("[HD] review: the block was deleted with the Tasks view's frame and made anew\n")
    return new


def watch_agents(block, on):
    from hybriddesign.gui import agent_task
    if on and block.agents_changed not in agent_task.WATCHERS:
        agent_task.WATCHERS.append(block.agents_changed)
    elif not on and block.agents_changed in agent_task.WATCHERS:
        agent_task.WATCHERS.remove(block.agents_changed)


def leave():
    block = review_dock._dock
    if isinstance(block, ReviewBlock) and alive(block) and block.up:
        block.set_mode("view")
        take_out(block)


def back():
    block = review_dock._dock
    if isinstance(block, ReviewBlock) and block.up:
        if not alive(block):
            block = review_dock._dock = revive(block)
        put(block)
