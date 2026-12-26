# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The review dock: the parts sent to review (R outside a sketch, gui/review_task.py) in a mini scene of their own, where the user pins notes on elements and draws strokes on the part for the agent."""
import os

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign import review_box, review_marks as rm
from hybriddesign.gui import review_scene

_dock = None

MODE_TEXT = {"pick": "Element", "stroke": "Stroke", "view": "View"}
MODE_TIP = {
    "pick": "Element: the LEFT mouse button pins a note on a face or an edge; Shift+click adds more elements to the "
            "same note.",
    "stroke": "Stroke: draw with the LEFT mouse button on the part what should be done - it may run off the part, "
              "staying in the plane of the face it left. One colour = one task for the agent.",
    "view": "View: the LEFT mouse button turns the view too; nothing is marked.",
}
PIN_RGB = (1.0, 0.55, 0.1)
WATCHED_PROPS = ("Shape", "Placement", "Tip", "Label", "LinkedObject", "LinkPlacement")
MIN_STROKE_PX = 3.0
TURNED_AWAY = 0.2
PALE = 0.65
HD_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HELP_GIF = os.path.join(HD_DIR, "Resources", "help", "review_marks.gif")
SAVE_TIP = ("Save task: the tasks and notes go to the project's review box (.reviews next to the main file) for the "
            "agent - the marks in the part's coordinates, their texts and a picture of this view. Reviews opens it "
            "again (double click)")
HELP_TIP = "How to use the review: the steps, one by one"
HELP_DOCK = """<li>Select a part - a face in the view, a body in the tree or a part of an assembly - and press <b>R</b> (outside a
sketch; inside one R is the rectangle, as before). <b>Review Parts</b> in the menu HybridDesign &gt; Review does the same. The
part opens in the <b>Review</b> dock on the right. While the dock is open it shows the part you select in the tree or in the
view; a part with marks not saved stays beside it. A change of the part in the model (and Undo) is seen in the dock at once,
the marks stay.</li>
"""
HELP_MAIN = """<li>Press <b>R</b> (outside a sketch) or <b>Review Parts</b>: the block <b>Review</b> appears in the <b>Tasks</b>
view, and you mark right in the main 3D view - any part on the screen, there is no need to select it first. The marks are
drawn over the model and are no part of the document.</li>
<li><b>Select</b> - the mouse works as it does without the review; <b>Esc</b> in the 3D view brings you back to it. When a
command opens its window (Extrude, Fillet...), the block makes room for it and returns after it.</li>
"""
HELP_STEPS = """<li><b>Element</b>: a click with the LEFT button puts a note on a face or an edge; <b>Shift</b>+click adds more
elements to the same note.</li>
<li><b>Stroke</b>: draw with the LEFT button on the part what is to be done. A stroke may run past the part - it stays in the
plane of the face it left. <b>A colour is a task</b>: strokes of one colour are one task with one text, another colour is
another task.</li>
<li>The slider on the right is the width of the line, 1-8 px: thin for a sketch by hand, thick to mark an area.</li>
<li>After a stroke or a note a window opens: <i>The agent sees</i> - how the agent will read the stroke (its shape and size in
mm, on which faces) - and a field for the text. <b>OK</b> (Ctrl+Enter) keeps it, <b>Cancel</b> (Esc) removes only this stroke
or this note.</li>
<li><b>Save task</b> - the task goes to the review box of the project (.reviews next to the main file). To open it again:
<b>Reviews</b>, a double click on a row <i>agent task</i>.</li>
<li>&#127908; - <b>dictation</b> in the window of a mark and in the chat: press and speak, the text appears as you go; press
again for the final text. It is recognised on this computer (Whisper), the sound goes nowhere. The first time: the command
<b>Set Up Agent and Voice</b> in the menu HybridDesign &gt; Review.</li>
<li><b>Send to agent</b> - the task for the agent: the part (its file) is locked and turns half transparent, a yellow label
<i>[working]</i> stands over it. The agent changes the part itself - each change is an Undo step of its own, "Agent: ..."; the
chat shows what it does and its questions - answer in the line below the chat. When it is done, the label is green,
<i>[check]</i>: <b>Accept</b> keeps the changes, <b>Reject</b> puts the part back as it was (the snapshot made before the
agent), <b>Send back</b> - new marks and a text, the agent goes on. <b>Stop</b> stops the agent.</li>
"""
HELP_MOUSE_DOCK = """<p>The mouse works in every mode <b>as in the main window</b>: orbit, pan and zoom with the same buttons (the
navigation style, HD's orbit, the wheel to the pointer). In the mode <b>View</b> the left button turns the part, too.
<b>Ctrl</b> - the part turns half transparent; <b>Ctrl+click</b> picks an element INSIDE the part (behind the front face),
another Ctrl+click at the same place the next one behind it. The review does not change the document: no Undo step, no
"modified" mark.</p>"""
HELP_MOUSE_MAIN = """<p>Orbit, pan and zoom - with the same mouse buttons as always. <b>Ctrl+click</b> picks an element INSIDE the
part (behind the front face), another Ctrl+click at the same place the next one behind it. The review does not change the
document: no Undo step, no "modified" mark.</p>"""


def help_html(main_view):
    return "<h3>Review of a part for the agent</h3>\n<ol>\n%s%s</ol>\n%s" % (
        (HELP_MAIN, HELP_STEPS, HELP_MOUSE_MAIN) if main_view else (HELP_DOCK, HELP_STEPS, HELP_MOUSE_DOCK))


PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
CHAT_PT = (8, 24, 11)
VIEW_NAMES = ("Fit", "Isometric", "Top", "Front", "Right", "Left", "Rear", "Bottom", "Orthographic", "Perspective")
AGENT_BUTTONS = (
    ("send", "Send to agent", "Give this task to the agent: it is saved, the part's file is copied (the snapshot), the "
                              "part is locked and half transparent, the agent edits it and shows the result"),
    ("back", "Send back", "Back to the agent with your new marks and the text below: it goes on with the same part"),
    ("accept", "Accept", "Keep the agent's edits: the part is unlocked, the pin goes; the snapshot stays in the task"),
    ("reject", "Reject", "Take the agent's edits back: the part as it was before the agent (its undo steps, or the "
                         "snapshot), unlocked"),
    ("stop", "Stop", "Stop the agent now; what it did waits for Accept or Reject"),
)
AGENT_STATE = {
    "new": "Agent: not sent yet - mark the part, then Send to agent",
    "queued": "Agent: task %(id)s waits for its turn%(why)s",
    "working": "Agent: working on task %(id)s - the part is locked (yellow pin)",
    "waiting": "Agent: waiting for you - answer below, or Accept / Reject",
    "review": "Agent: finished task %(id)s - check the part (green pin): Accept, Reject or Send back",
    "failed": "Agent: failed - see the chat; Reject takes back what it did, Send back tries again",
    "interrupted": "Agent: interrupted (HybridCAD closed) - Accept, Reject or Send back",
    "accepted": "Agent: accepted",
    "rejected": "Agent: rejected - the part is as it was",
}
CHAT_COLOURS = {"user": "#1976D2", "agent": "palette(text)", "tool": "#7b7b7b", "system": "#c77700"}
CHAT_WHO = {"user": "You:", "agent": "Agent:", "tool": "\u2192", "system": "\u2022"}


def _markdown(text):
    doc = QtGui.QTextDocument()
    doc.setMarkdown(text or "")
    html = doc.toHtml()
    i, j = html.find("<body"), html.rfind("</body>")
    if i >= 0 and j > i:
        html = html[html.find(">", i) + 1:j]
    return html


def chat_html(e):
    who, text = e.get("who"), e.get("text", "")
    if who == "agent":
        return ('<table width="100%%" cellspacing="0" cellpadding="6" style="margin-top:6px"><tr><td>%s</td></tr>'
                '</table>' % _markdown(text))
    if who == review_box.LEAD:
        return ('<table width="100%%" cellspacing="0" cellpadding="6" style="margin-top:6px"><tr><td '
                'style="background-color:rgba(128,128,128,0.16)">%s</td></tr></table>' % _escape(text))
    if who == "user":
        return ('<table width="100%%" cellspacing="0" cellpadding="0" style="margin-top:6px"><tr><td width="18%%"></td>'
                '<td style="background-color:rgba(25,118,210,0.14);padding:6px">%s</td></tr></table>' % _escape(text))
    if who == "tool":
        return '<div style="color:#8a8a8a;font-size:small;margin-left:6px">\u2192 %s</div>' % _escape(text)
    return '<div style="color:#c77700;font-size:small;margin-top:4px">\u2022 %s</div>' % _escape(text)


def _escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")


def mode_tip(mode):
    from hybriddesign.gui import review_nav
    return (MODE_TIP[mode] + "\nThe view: " + review_nav.describe() + ".\nCtrl: the part see-through; Ctrl+click "
            "picks INSIDE it (behind the front face; again at the same place - one deeper).")


def _rgb(color):
    return ((color >> 16) & 255) / 255.0, ((color >> 8) & 255) / 255.0, (color & 255) / 255.0


def _hex(color):
    return "#%06x" % color


class Popup(QtWidgets.QFrame):
    def __init__(self, parent, labels=lambda: ()):
        QtWidgets.QFrame.__init__(self, parent)
        self.setObjectName("HD_ReviewPopup")
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        self.setAutoFillBackground(True)
        self.setFixedWidth(330)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        self.label = QtWidgets.QLabel(self)
        self.label.setWordWrap(True)
        self.label.setCursor(QtCore.Qt.SizeAllCursor)
        self.label.setToolTip("Drag the window by this line")
        self.label.installEventFilter(self)
        self._grab = None
        self.text_edit = QtWidgets.QPlainTextEdit(self)
        self.text_edit.setPlaceholderText("What should be done here")
        self.text_edit.setFixedHeight(76)
        self.text_edit.installEventFilter(self)
        row = QtWidgets.QHBoxLayout()
        from hybriddesign.gui import voice
        self.mic = voice.make_button(self, self.text_edit, labels)
        row.addWidget(self.mic)
        self.ok = QtWidgets.QPushButton("OK", self)
        self.ok.setToolTip("Keep this mark and its text (Ctrl+Enter)")
        self.cancel = QtWidgets.QPushButton("Cancel", self)
        self.cancel.setToolTip("Take back this stroke or this note only (Esc)")
        self.ok.clicked.connect(self.accept)
        self.cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(self.ok)
        row.addWidget(self.cancel)
        lay.addWidget(self.label)
        lay.addWidget(self.text_edit)
        lay.addLayout(row)
        self.elements = []
        self.kind = None
        self._on_accept = self._on_reject = None
        self.hide()

    def open(self, kind, x, y, label, text, on_accept, on_reject, elements=None):
        self.kind = kind
        self.elements = list(elements or [])
        self._on_accept, self._on_reject = on_accept, on_reject
        self.label.setText(label)
        self.text_edit.setPlainText(text or "")
        self.adjustSize()
        self.move(*self.place_away(x, y))
        self.show()
        self.raise_()
        self.text_edit.setFocus(QtCore.Qt.OtherFocusReason)
        from hybriddesign.gui import voice
        if voice.listen_at_once():
            self.mic.start()

    def place_away(self, x, y):
        parent = self.parentWidget()
        w, h = parent.width(), parent.height()
        px = 6 if x > w / 2.0 else max(6, w - self.width() - 6)
        py = 6 if y > h / 2.0 else max(6, h - self.height() - 6)
        return px, py

    def eventFilter_drag(self, event):
        t = event.type()
        if t == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
            self._grab = event.globalPosition().toPoint() - self.pos()
            return True
        if t == QtCore.QEvent.MouseMove and getattr(self, "_grab", None) is not None:
            parent = self.parentWidget()
            pos = event.globalPosition().toPoint() - self._grab
            pos.setX(max(0, min(pos.x(), parent.width() - 40)))
            pos.setY(max(0, min(pos.y(), parent.height() - 20)))
            self.move(pos)
            return True
        if t == QtCore.QEvent.MouseButtonRelease:
            self._grab = None
            return True
        return False

    def set_label(self, label):
        self.label.setText(label)

    def accept(self):
        if not self.isVisible():
            return
        if self.mic.busy:
            self.mic.finish(after=self.accept)
            return
        cb, self._on_accept, self._on_reject = self._on_accept, None, None
        text = self.text_edit.toPlainText().strip()
        self.hide()
        if cb:
            cb(text)

    def reject(self):
        if not self.isVisible():
            return
        self.mic.cancel()
        cb, self._on_accept, self._on_reject = self._on_reject, None, None
        self.hide()
        if cb:
            cb()

    def eventFilter(self, obj, event):
        if obj is self.label:
            return self.eventFilter_drag(event)
        if obj is self.text_edit and event.type() == QtCore.QEvent.KeyPress:
            if event.key() == QtCore.Qt.Key_Escape:
                self.reject()
                return True
            if event.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter) and \
                    event.modifiers() & QtCore.Qt.ControlModifier:
                self.accept()
                return True
        return False


class ReviewBody:
    def _init_body(self):
        self.parts = []
        self.parts_list = self.notes_list = None
        self.marksets = {}
        self.mode = "pick"
        self.color = rm.COLORS[0]
        self.stroke_width = rm.DEFAULT_WIDTH
        self.dirty = False
        self._stroke = None
        self._sides = {}
        self._pending = None
        self._last = None
        self._deep = None
        self.last_saved = None
        self.help_dialog = None
        self._watch = None
        self._selection_watch = None
        self.session = None
        self._stale = False
        self._follow_pending = False

        self._follow_timer = QtCore.QTimer(self)
        self._follow_timer.setSingleShot(True)
        self._follow_timer.setInterval(120)
        self._follow_timer.timeout.connect(self._follow_selection)
        self._change_timer = QtCore.QTimer(self)
        self._change_timer.setSingleShot(True)
        self._change_timer.setInterval(150)
        self._change_timer.timeout.connect(self._show_changes)

    def _parts_row(self, body):
        prow = QtWidgets.QHBoxLayout()
        self.parts_list = QtWidgets.QListWidget(body)
        self.parts_list.setObjectName("HD_ReviewPartsList")
        self.parts_list.setMaximumHeight(64)
        self.parts_list.setToolTip("The parts in the review; select one and Remove (or Delete) to take it out")
        self.parts_list.installEventFilter(self)
        prow.addWidget(self.parts_list, 1)
        pcol = QtWidgets.QVBoxLayout()
        self.remove_button = QtWidgets.QPushButton("Remove", body)
        self.remove_button.setObjectName("HD_ReviewRemovePart")
        self.remove_button.setToolTip("Take the selected part out of the review (its marks go with it)")
        self.remove_button.clicked.connect(self.remove_selected_part)
        pcol.addWidget(self.remove_button)
        self.ghost_box = QtWidgets.QComboBox(body)
        self.ghost_box.setObjectName("HD_ReviewGhost")
        self.ghost_box.setToolTip("Ghost: an earlier state of the part drawn over it in orange - before the agent, "
                                  "or one / two of its steps back - to see what changed")
        self.ghost_box.currentIndexChanged.connect(self._ghost_changed)
        pcol.addWidget(self.ghost_box)
        prow.addLayout(pcol)
        return prow

    def _marks_row(self, body):
        nrow = QtWidgets.QHBoxLayout()
        self.notes_list = QtWidgets.QListWidget(body)
        self.notes_list.setMaximumHeight(130)
        self.notes_list.installEventFilter(self)
        self.delete_mark_button = QtWidgets.QPushButton("Delete mark", body)
        self.delete_mark_button.setObjectName("HD_ReviewDeleteMark")
        self.delete_mark_button.setToolTip("Delete the selected task (all its strokes) or note - also Delete in the list")
        self.delete_mark_button.clicked.connect(lambda: self.delete_mark())
        self.notes_list.setToolTip("The tasks (one per colour) and the notes on elements of the part, in order; "
                                   "Delete removes the selected one")
        nrow.addWidget(self.notes_list, 1)
        nrow.addWidget(self.delete_mark_button, 0, QtCore.Qt.AlignTop)
        return nrow

    MODE_TEXT = MODE_TEXT
    MAIN_VIEW = False
    NAMES_PARTS = False

    def _mode_tip(self, mode):
        return mode_tip(mode)

    def _make_tools(self, parent):
        self._make_modes(parent)
        self._make_colours(parent)
        self.width_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, parent)
        self.width_slider.setObjectName("HD_ReviewWidth")
        self.width_slider.setRange(rm.WIDTHS[0], rm.WIDTHS[1])
        self.width_slider.setMinimumWidth(50)
        self.width_slider.setToolTip("Line width of new strokes, %d-%d px: thin for sketching by hand, thick to mark "
                                     "an area" % rm.WIDTHS)
        self.width_slider.valueChanged.connect(self._width_changed)
        self.width_label = QtWidgets.QLabel(parent)
        self.save_button = QtWidgets.QPushButton("Save task", parent)
        self.save_button.setObjectName("HD_ReviewSave")
        self.save_button.setToolTip(SAVE_TIP)
        self.save_button.clicked.connect(self._save_clicked)
        self.close_button = QtWidgets.QToolButton(parent)
        self.close_button.setObjectName("HD_ReviewClose")
        self.close_button.setText("✕")
        self.close_button.setToolTip("Close the review (saved tasks stay in the box, marks not saved yet wait here; R opens "
                                     "it again)")
        self.close_button.clicked.connect(lambda: QtCore.QTimer.singleShot(0, lambda: close(keep=True)))
        self.help_button = QtWidgets.QToolButton(parent)
        self.help_button.setObjectName("HD_ReviewHelp")
        self.help_button.setText("?")
        self.help_button.setToolTip(HELP_TIP)
        self.help_button.clicked.connect(self.show_help)
        self.color_buttons[self.color].setChecked(True)
        self.width_slider.setValue(self.stroke_width)
        self._width_changed(self.stroke_width)

    def _make_modes(self, parent):
        self.mode_buttons = {}
        group = QtWidgets.QButtonGroup(parent)
        group.setExclusive(True)
        for mode in ("pick", "stroke", "view"):
            b = QtWidgets.QToolButton(parent)
            b.setObjectName("HD_ReviewMode_" + mode)
            b.setText(self.MODE_TEXT[mode])
            b.setCheckable(True)
            b.setToolTip(self._mode_tip(mode))
            b.clicked.connect(lambda _c=False, m=mode: self.set_mode(m))
            group.addButton(b)
            self.mode_buttons[mode] = b
        self._mode_group = group

    def _make_colours(self, parent):
        self.color_buttons = {}
        from hybriddesign.gui import theme
        ink = theme.DARK_INK if theme.is_dark() else theme.INK
        cgroup = QtWidgets.QButtonGroup(parent)
        cgroup.setExclusive(True)
        for n, c in enumerate(rm.COLORS, 1):
            b = QtWidgets.QToolButton(parent)
            b.setObjectName("HD_ReviewColour_%d" % n)
            b.setCheckable(True)
            b.setFixedSize(20, 20)

            b.setStyleSheet("QToolButton{background:%s;border:2px solid transparent;border-radius:9px;margin:0;"
                            "padding:0;min-width:16px;max-width:16px;min-height:16px;max-height:16px}"
                            "QToolButton:checked{border:2px solid %s}" % (_hex(c), ink))
            b.setToolTip("Colour %d: strokes of one colour are one task for the agent; pick another colour for "
                         "another task on the same part" % n)
            b.clicked.connect(lambda _c=False, col=c: self.set_color(col))
            cgroup.addButton(b)
            self.color_buttons[c] = b
        self._color_group = cgroup

    def _toolbar(self, parent):
        self._make_tools(parent)
        row = QtWidgets.QHBoxLayout()
        for b in self.mode_buttons.values():
            row.addWidget(b)
        row.addSpacing(8)
        for b in self.color_buttons.values():
            row.addWidget(b)
        row.addSpacing(8)
        self.width_slider.setFixedWidth(80)
        row.addWidget(self.width_slider)
        row.addWidget(self.width_label)
        row.addStretch(1)
        row.addWidget(self.save_button)

        self.view_button = QtWidgets.QToolButton(parent)
        self.view_button.setObjectName("HD_ReviewViews")
        self.view_button.setText("View")
        self.view_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.view_button.setToolTip("The view of the review scene: a standard view, fit, orthographic or perspective")
        menu = QtWidgets.QMenu(self.view_button)
        for name in VIEW_NAMES:
            menu.addAction(name, lambda n=name: self.set_view_named(n))
        self.view_button.setMenu(menu)
        row.addWidget(self.view_button)
        self.big_button = QtWidgets.QToolButton(parent)
        self.big_button.setObjectName("HD_ReviewBig")
        self.big_button.setText("⤢")
        self.big_button.setCheckable(True)
        self.big_button.setToolTip("A big window of its own for the review (again: back to the side panel)")
        self.big_button.clicked.connect(self.set_big)
        for b in (self.big_button, self.help_button, self.close_button):
            row.addWidget(b)
        return row

    def write_to(self, parts):
        pass

    def start_marking(self):
        pass

    def _agent_panel(self, parent):
        box = QtWidgets.QWidget(parent)
        box.setObjectName("HD_ReviewAgent")
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(0, 4, 0, 0)
        self.agent_buttons = {}
        for key, text, tip in AGENT_BUTTONS:
            b = QtWidgets.QPushButton(text, box)
            b.setObjectName("HD_ReviewAgent_" + key)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, k=key: self._agent_clicked(k))
            self.agent_buttons[key] = b
        lay.addLayout(self._agent_row())
        self.sessions = self._make_sessions(box)
        lay.addWidget(self.sessions)
        self._sessions_timer = QtCore.QTimer(box)
        self._sessions_timer.setInterval(10000)
        self._sessions_timer.timeout.connect(self.refresh_sessions)
        self._sessions_timer.start()
        self.agent_state = QtWidgets.QLabel(box)
        self.agent_state.setWordWrap(True)
        lay.addWidget(self.agent_state)
        self.chat = QtWidgets.QTextBrowser(box)
        self.chat.setObjectName("HD_ReviewChat")
        self.chat.setMinimumHeight(90)
        self.chat.setToolTip("The agent's chat: what it does (its tools), its questions, your answers")
        lay.addWidget(self.chat, 1)
        self.chat_font_row = QtWidgets.QWidget(box)
        frow = QtWidgets.QHBoxLayout(self.chat_font_row)
        frow.setContentsMargins(0, 0, 0, 0)
        frow.addStretch(1)
        frow.addWidget(QtWidgets.QLabel("Chat text", box))
        self.chat_font = QtWidgets.QSpinBox(box)
        self.chat_font.setObjectName("HD_ReviewChatFont")
        self.chat_font.setRange(CHAT_PT[0], CHAT_PT[1])
        self.chat_font.setSuffix(" pt")
        self.chat_font.setToolTip("The size of the agent chat's text (kept for the next time)")
        self.chat_font.setValue(App.ParamGet(PREF).GetInt("AgentChatFontPt", CHAT_PT[2]) or CHAT_PT[2])
        self.chat_font.valueChanged.connect(self.set_chat_font)
        frow.addWidget(self.chat_font)
        self.set_chat_font(self.chat_font.value(), keep=False)
        self.chat_input = self._make_chat_input(box)
        self.chat_input.setObjectName("HD_ReviewChatInput")
        self.chat_input.setPlaceholderText("Answer the agent or tell it what else to do")
        self.chat_input.setToolTip("Your message to the agent: the answer to its question, or what to change - "
                                   "Enter sends it (a part waiting for review goes back to the agent)")
        self.chat_input.returnPressed.connect(self._chat_send)
        from hybriddesign.gui import voice
        self.chat_mic = voice.make_button(box, self.chat_input, self.feature_labels)
        self.chat_button = QtWidgets.QPushButton("Send", box)
        self.chat_button.setObjectName("HD_ReviewChatSend")
        self.chat_button.setToolTip("Send the message to the agent (Enter)")
        self.chat_button.clicked.connect(self._chat_send)
        self._chat_rows(lay)
        self._agent_ui()
        return box

    def _make_chat_input(self, box):
        return QtWidgets.QLineEdit(box)

    def _chat_rows(self, lay):
        lay.addWidget(self.chat_font_row)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.chat_input, 1)
        row.addWidget(self.chat_mic)
        row.addWidget(self.chat_button)
        lay.addLayout(row)

    def _make_sessions(self, box):
        w = QtWidgets.QComboBox(box)
        w.setObjectName("HD_ReviewSessions")
        w.setToolTip("The parts with the agent now (every task not yet accepted or rejected) - pick one to open it here")
        w.activated.connect(lambda i: self._session_chosen(w.itemData(i)))
        return w

    def _agent_row(self):
        row = QtWidgets.QHBoxLayout()
        for b in self.agent_buttons.values():
            row.addWidget(b)
        row.addStretch(1)
        return row

    def _refresh_parts_list(self):
        self.parts_list.clear()
        for pv in self.parts:
            ms = self.marksets.get(pv.key)
            n = (len(ms.tasks) + len(ms.notes)) if ms else 0
            item = QtWidgets.QListWidgetItem("%s%s" % (pv.label, ("  (%d marks)" % n) if n else ""))
            item.setData(QtCore.Qt.UserRole, pv.key)
            self.parts_list.addItem(item)
        self.remove_button.setEnabled(bool(self.parts))

    def remove_part(self, key):
        pv = next((p for p in self.parts if p.key == key), None)
        if pv is None:
            return False
        s = self.session
        if s is not None and s.status in ("working", "waiting", "review") and pv.owner.get("object") == s.part_name:
            self.say("%s is with the agent: Accept or Reject the task first" % pv.label)
            return False
        self.popup.reject()
        ms = self.marksets.get(key)
        had = (len(ms.tasks) + len(ms.notes)) if ms else 0
        rest = [p for p in self.parts if p.key != key]
        kept = dict((p.key, self.marksets[p.key]) for p in rest)
        self.set_parts(rest, kept)
        if had:
            self.dirty = True
        self.say("%s taken out of the review%s" % (pv.label, (" with its %d mark(s)" % had) if had else ""))
        return True

    def remove_selected_part(self):
        item = self.parts_list.currentItem()
        if item is None:
            self.say("Select a part in the list first")
            return
        self.remove_part(item.data(QtCore.Qt.UserRole))

    def eventFilter(self, obj, event):
        if obj is self.notes_list and event.type() in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress) and \
                event.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            event.accept()
            if event.type() == QtCore.QEvent.KeyPress:
                self.delete_mark()
            return True
        if obj is self.parts_list and event.type() in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress) and \
                event.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            event.accept()
            if event.type() == QtCore.QEvent.KeyPress:
                self.remove_selected_part()
            return True
        return super().eventFilter(obj, event)

    def refresh_parts(self):
        from hybriddesign.gui import review_task
        self._show_again([review_task.part_again(pv) or pv for pv in self.parts])

    def _show_again(self, fresh):
        look = self.scene.look()
        self.set_parts(fresh, self.marksets)
        self.scene.put_look(look)

    def _busy(self):
        return self.popup.isVisible() or self._stroke is not None or self._pending is not None

    def _model_changed(self):
        self._change_timer.start()

    def _show_changes(self):
        if not self.parts:
            return
        if not self.on_screen():
            self._stale = True
            return
        if self._busy():
            self._change_timer.start()
            return
        from hybriddesign.gui import review_task
        self._stale = False
        fresh, changed = [], []
        for pv in self.parts:
            n = review_task.part_again(pv)
            if n is None or review_task.same_view(pv, n):
                fresh.append(pv)
                continue
            fresh.append(n)
            changed.append(n.label)
        if not changed:
            return
        self._show_again(fresh)
        self.say("%s changed in the model: shown as it is now" % ", ".join(changed))
        App.Console.PrintLog("[HD] review dock: %s changed in the model: shown again\n" % ", ".join(changed))

    def _selection_changed(self):
        self._follow_timer.start()

    def _follow_selection(self):
        if not self.on_screen():
            self._follow_pending = True
            return
        if self._busy():
            self._follow_timer.start()
            return
        from hybriddesign.gui import review_task
        try:
            parts, _why = review_task.parts_from_selection()
        except Exception as exc:
            App.Console.PrintLog("[HD] review dock: the selection not read (%s)\n" % exc)
            return
        if parts:
            self.follow(parts)

    def follow(self, parts):
        from hybriddesign.gui import agent_task
        keys = set(pv.key for pv in parts)
        s = self.session
        with_agent = s.part_name if s is not None and s.status in agent_task.OPEN else None

        def held(pv):
            ms = self.marksets.get(pv.key)
            marked = self.dirty and ms is not None and bool(ms.tasks or ms.notes)
            return marked or (with_agent is not None and pv.owner.get("object") == with_agent)
        old = [pv for pv in self.parts if pv.key not in keys]
        keep = [pv for pv in old if held(pv)]
        if set(pv.key for pv in keep) | keys == set(pv.key for pv in self.parts):
            return False
        self.set_parts(keep + list(parts), self.marksets)
        if old and not keep:
            self.last_saved = None
            self.attach_session(None)
        if keep:
            self.say("%s - %s kept with %s" % (", ".join(pv.label for pv in parts),
                                                ", ".join(pv.label for pv in keep),
                                                "its marks" if len(keep) == 1 else "their marks"))
        App.Console.PrintLog("[HD] review dock follows the selection: %s%s\n"
                             % (", ".join(pv.label for pv in parts),
                                (" (kept: %s)" % ", ".join(pv.label for pv in keep)) if keep else ""))
        return True

    def _watch_selection(self, on):
        if on and self._selection_watch is None:
            self._selection_watch = _SelectionWatch(self)
            Gui.Selection.addObserver(self._selection_watch)
        elif not on and self._selection_watch is not None:
            try:
                Gui.Selection.removeObserver(self._selection_watch)
            except Exception as exc:
                App.Console.PrintLog("[HD] review dock: selection watch not removed (%s)\n" % exc)
            self._selection_watch = None

    def _ghosts(self):
        s = self.session
        states = list(getattr(s, "states", []) or []) if s is not None else []
        out = []
        if states:
            out.append(("before the agent", states[0][1]))
            if len(states) >= 2:
                out.append(("1 step back (before %s)" % states[-1][0].replace("Agent: ", ""), states[-2][1]))
            if len(states) >= 3:
                out.append(("2 steps back (before %s)" % states[-2][0].replace("Agent: ", ""), states[-3][1]))
        return out

    def _refresh_ghosts(self):
        ghosts = self._ghosts()
        labels = ["Ghost: none"] + ["Ghost: " + g[0] for g in ghosts]
        current = self.ghost_box.currentText()
        self.ghost_box.blockSignals(True)
        self.ghost_box.clear()
        self.ghost_box.addItems(labels)
        self.ghost_box.setCurrentIndex(labels.index(current) if current in labels else 0)
        self.ghost_box.blockSignals(False)
        self.ghost_box.setEnabled(bool(ghosts))
        self._ghost_changed(self.ghost_box.currentIndex())

    def _ghost_changed(self, index):
        s = self.session
        if s is None or not self.parts:
            return
        k = next((i for i, pv in enumerate(self.parts) if pv.owner.get("object") == s.part_name), None)
        if k is None:
            return
        ghosts = self._ghosts()
        shape = ghosts[index - 1][1] if 0 < index <= len(ghosts) else None
        self.scene.show_ghost(k, shape)

    def set_view_named(self, name):
        if name == "Fit":
            self.scene.camera.viewAll(self.scene.model, self.scene._viewport())
            self.scene.request()
        elif name in ("Orthographic", "Perspective"):
            self.scene.set_projection(name == "Orthographic")
        elif name in review_scene.MiniScene.VIEWS:
            self.scene.set_view(name)

    def project(self):
        from hybriddesign.gui import review
        doc = None
        for pv in self.parts:
            src = getattr(pv, "source", None)
            doc = App.listDocuments().get(src[0]) if src else None
            if doc is not None:
                break
        try:
            return review.project_of(review.project_root(doc or App.ActiveDocument))
        except Exception as exc:
            App.Console.PrintLog("[HD] review dock: the project not read (%s)\n" % exc)
            return None

    def refresh_sessions(self):
        if not self.on_screen():
            return
        from hybriddesign.gui import agent_task
        try:
            items = agent_task.open_tasks(project=self.project())
        except Exception as exc:
            App.Console.PrintLog("[HD] review dock: the agent's tasks not read (%s)\n" % exc)
            return
        self.sessions.blockSignals(True)
        self._fill_sessions(items, os.path.normcase(self.last_saved) if self.last_saved else None)
        self.sessions.blockSignals(False)

    def _fill_sessions(self, items, here):
        self.sessions.clear()
        self.sessions.addItem("Agent tasks: %d open" % len(items), None)
        for folder, text in items:
            self.sessions.addItem(text, folder)
            if here and os.path.normcase(folder) == here:
                self.sessions.setCurrentIndex(self.sessions.count() - 1)

    def _session_chosen(self, folder):
        if not folder or (self.last_saved and os.path.normcase(folder) == os.path.normcase(self.last_saved)):
            return
        from hybriddesign.gui import review_task
        from hybriddesign.gui.commands import report_error
        try:
            review_task.load_task(folder)
        except Exception as exc:
            report_error(exc)

    def refused(self, text):
        self.say(text)
        self._refusal = text
        self._agent_ui()

    def _mark_of_row(self, row):
        k = 0
        for pv in self.parts:
            ms = self.marksets[pv.key]
            for t in ms.tasks:
                if k == row:
                    return pv.key, "task", t.no
                k += 1
            for n in ms.notes:
                if k == row:
                    return pv.key, "note", n.no
                k += 1
        return None

    def delete_mark(self, row=None):
        row = self.notes_list.currentRow() if row is None else row
        what = self._mark_of_row(row)
        if what is None:
            self.say("Select a task or a note in the list first")
            return False
        key, kind, no = what
        ms = self.marksets[key]
        if kind == "task":
            ms.tasks = [t for t in ms.tasks if t.no != no]
        else:
            ms.notes = [n for n in ms.notes if n.no != no]
        self.popup.reject()
        self.scene.clear_marks()
        self._redraw_marks()
        self._refresh_list()
        self._refresh_parts_list()
        k = self.scene.part_index(key)
        if k is not None:
            self.scene.highlight(k, [])
        self.scene.request()
        self.dirty = True
        self.say("%s %d deleted - Save task keeps it so" % (kind.capitalize(), no))
        return True

    def set_chat_font(self, pt, keep=True):
        pt = max(CHAT_PT[0], min(CHAT_PT[1], int(pt)))
        f = self.chat.font()
        f.setPointSize(pt)
        self.chat.setFont(f)
        self.chat.document().setDefaultFont(f)
        f2 = self.chat_input.font() if hasattr(self, "chat_input") else None
        if f2 is not None:
            f2.setPointSize(pt)
            self.chat_input.setFont(f2)
        if keep:
            App.ParamGet(PREF).SetInt("AgentChatFontPt", pt)
        if hasattr(self, "chat_input"):
            self._agent_ui()

    def attach_session(self, session):
        if self.session is not None and self._session_changed in self.session.listeners:
            self.session.listeners.remove(self._session_changed)
        self.session = session
        if session is not None:
            session.listeners.append(self._session_changed)
            self._edits_seen = self._edits_of(session)
        self._agent_ui()
        self._refresh_ghosts()

    def _session_changed(self, session):
        if session is self.session:
            n = self._edits_of(session)
            if n != getattr(self, "_edits_seen", n):
                self.refresh_parts()
                self._show_agent_result(session)
            self._edits_seen = n
            self._agent_ui()
            self._refresh_ghosts()
            if session.status != getattr(self, "_status_seen", None):
                self._status_seen = session.status
                self.refresh_sessions()

    @staticmethod
    def _edits_of(session):
        return (len(session.edits), getattr(session, "loads", 0), id(getattr(session, "preview", None)))

    def _show_agent_result(self, session):
        shape = getattr(session, "preview", None)
        if shape is None or not getattr(session, "unloaded", 0):
            return False
        k = next((i for i, pv in enumerate(self.parts) if pv.owner.get("object") == session.part_name), None)
        if k is None:
            return False
        pv = self.parts[k]
        shown = review_scene.PartView(key=pv.key, shape=shape, placement=pv.placement, label=pv.label,
                                      owner=dict(pv.owner), deflection=pv.deflection, mesh=None, source=pv.source,
                                      preview=True)
        parts = list(self.parts)
        parts[k] = shown
        self._show_again(parts)
        self.say("%s as the agent has it now (its own copy; it goes into the part when the agent finishes)" % pv.label)
        return True

    def _agent_ui(self):
        s = self.session
        status = s.status if s is not None else "new"
        live = s is not None and status in ("working", "waiting")
        queued = s is not None and status == "queued"
        open_ = queued or s is not None and status in ("working", "waiting", "review", "failed", "interrupted")
        b = self.agent_buttons
        b["send"].setEnabled(not open_)
        b["back"].setEnabled(open_ and status != "working" and not queued)
        b["accept"].setEnabled(open_ and (not queued or s.has_edits()))
        b["reject"].setEnabled(open_)
        b["stop"].setEnabled(live or queued)
        self.chat_input.setEnabled(open_)
        self.chat_button.setEnabled(open_)
        self.chat_mic.setEnabled(open_)
        refusal = getattr(self, "_refusal", None)
        if refusal and not open_:
            self.agent_state.setText("Not sent to the agent: " + refusal)
            self.agent_state.setStyleSheet("color:#e53935;font-weight:bold")
        else:
            self._refusal = None
            self.agent_state.setStyleSheet("")
            why = ""
            if queued:
                from hybriddesign.gui import agent_queue
                why = agent_queue.why_waiting()
                why = " (%s)" % why if why else ""
            text = AGENT_STATE.get(status, status) % {"id": s.task_id if s else "", "why": why}
            self.agent_state.setText(s.state_line() if s is not None and s.LEAD else text)
        html = [chat_html(e) for e in (s.chat if s is not None else [])]
        if getattr(self, "_refusal", None):
            html.append('<div style="color:#e53935"><b>%s</b> %s</div>' % (chr(0x2716), _escape(self._refusal)))
        self.chat.setHtml("".join(html))
        bar = self.chat.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _agent_clicked(self, key):
        from hybriddesign.gui import agent_task, review_task
        from hybriddesign.gui.commands import report_error
        try:
            if key == "send":
                agent_task.send(self)
            elif key == "back":
                text = self.chat_input.text().strip()
                self.chat_input.clear()
                others = []
                if self.dirty:
                    others = review_task.save_for(self, self.session)
                    text = (text + "\n" if text else "") + agent_task.MARKS_CHANGED
                self.session.send_back(text or "Look at the part once more")
                if others:
                    self._not_its(others)
            elif key == "accept":
                self.say(self.session.accept() or "Accepted: the agent's edits stay")
            elif key == "reject":
                how = self.session.reject()
                self.say("Rejected: %s" % how)
            elif key == "stop":
                self.session.stop()
        except Exception as exc:
            report_error(exc)
        self._agent_ui()

    def put_aside(self):
        pass

    def bring_aside(self, folder):
        pass

    def _not_its(self, keys):
        self.dirty = True
        self.say("Not given to this agent: the marks on %s, a part in another file"
                 % ", ".join(pv.label for pv in self.parts if pv.key in keys))

    def assembly_text(self):
        return ""

    def _chat_send(self):
        text = self.chat_input.text().strip()
        if not text or self.session is None:
            return
        self.chat_input.clear()
        from hybriddesign.gui.commands import report_error
        try:
            self.session.say_to_agent(text)
        except Exception as exc:
            report_error(exc)
        self._agent_ui()

    def set_parts(self, parts, marksets=None):
        self.popup.reject()
        self._stroke = None
        self._pending = None
        self.parts = list(parts)
        marksets = marksets or {}
        self.marksets = dict((pv.key, marksets.get(pv.key) or rm.MarkSet(dict(pv.owner, label=pv.label)))
                             for pv in self.parts)
        self.scene.clear_marks()
        self.scene.set_parts(self.parts)
        self.scene.fit()
        self._redraw_marks()
        self._refresh_list()
        self._refresh_parts_list()
        self._watch_documents(bool(self.parts))
        if self.parts:
            self.say("%s - pick Element or Stroke above; ? explains" % ", ".join(pv.label for pv in self.parts))

    def load_marks(self, marksets):
        for key, ms in marksets.items():
            if key in self.marksets:
                self.marksets[key] = ms
        self.scene.clear_marks()
        self._redraw_marks()
        self._refresh_list()

    def _redraw_marks(self, only=None):
        self._sides.clear()
        for i, pv in enumerate(self.parts):
            if only is not None and pv.key not in only:
                continue
            ms = self.marksets[pv.key]
            for t in ms.tasks:
                for k, st in enumerate(t.strokes, 1):
                    self._draw_stroke(i, t, k, st)
            for n in ms.notes:
                self._draw_pin(i, n)

    def say(self, text):
        self.state.setText(text)

    def feature_labels(self):
        out = []
        for pv in self.parts:
            out.append(pv.label)
            doc = App.listDocuments().get(pv.owner.get("doc", ""))
            obj = doc.getObject(pv.owner.get("object", "")) if doc is not None else None
            for f in (getattr(obj, "Group", None) or [])[:40]:
                out.append(f.Label)
        return out

    def _watch_documents(self, on):
        from hybriddesign import main_thread
        if on and self._watch is None:
            self._watch = _Watch(self)
            main_thread.add_app_observer(self._watch)
        elif not on and self._watch is not None:
            main_thread.remove_app_observer(self._watch)
            self._watch = None

    def watched_documents(self):
        names = set()
        for pv in self.parts:
            names.add(pv.owner.get("doc", ""))
            if getattr(pv, "source", None):
                names.add(pv.source[0])
        return names

    def _check_parts(self):
        if not self.parts:
            return
        gone, deleted = [], []
        fresh = []
        for pv in self.parts:
            doc = document_of(pv)
            obj = doc.getObject(pv.owner.get("object", "")) if doc is not None else None
            if doc is None:
                gone.append(pv.label)
            elif obj is None:
                deleted.append(pv.label)
            else:
                fresh.append((pv, obj))
        if not gone and not deleted:
            if any(obj.Document.Name != pv.owner.get("doc") for pv, obj in fresh):
                parts = []
                for pv, obj in fresh:
                    n = review_scene.part_view(obj, key=pv.key, placement=pv.placement)
                    n.source = pv.source
                    parts.append(n)
                self.set_parts(parts, self.marksets)
            return
        self.popup.reject()
        why = "; ".join(x for x in (("the document of %s was closed" % ", ".join(gone)) if gone else "",
                                    ("%s was deleted" % ", ".join(deleted)) if deleted else "") if x)
        kept = dict((pv.key, self.marksets[pv.key]) for pv, _obj in fresh)
        self.set_parts([pv for pv, _obj in fresh], kept)
        self.say(("The review is empty: %s" % why) if not fresh else ("Left the review: %s" % why))
        App.Console.PrintLog("[HD] review dock: %s\n" % why)

    def _save_clicked(self):
        from hybriddesign.gui import review_task
        from hybriddesign.gui.commands import report_error
        try:
            review_task.save_task(self)
        except Exception as exc:
            report_error(exc)

    def show_help(self):
        if self.help_dialog is None:
            self.help_dialog = HelpDialog(self, main_view=self.MAIN_VIEW)
        self.help_dialog.show()
        self.help_dialog.raise_()

    @property
    def marks(self):
        return self.marksets[self.parts[0].key] if self.parts else None

    def set_mode(self, mode):
        self.scene.view_mode = mode == "view"
        self.popup.accept()
        self.mode = mode
        self.mode_buttons[mode].setChecked(True)
        self.scene.set_cursor(mode)

    def set_color(self, color):
        self.popup.accept()
        self.color = color
        self.color_buttons[color].setChecked(True)
        if self.mode != "stroke":
            self.set_mode("stroke")

    def set_width(self, px):
        self.width_slider.setValue(int(px))

    def _width_changed(self, value):
        self.stroke_width = int(value)
        self.width_label.setText("%d px" % self.stroke_width)

    def _left(self, kind, x, y, mods):
        shift = bool(mods & QtCore.Qt.ShiftModifier)
        ctrl = bool(mods & QtCore.Qt.ControlModifier)
        if self.mode == "view":
            if kind == "press":
                self._last = (x, y)
            elif self._last is not None:
                self.scene.orbit(x - self._last[0], y - self._last[1])
                self._last = None if kind == "release" else (x, y)
        elif self.mode == "pick":
            if kind == "press":
                self._pick(x, y, shift, ctrl)
        elif self.mode == "stroke":
            if kind == "press":
                self.popup.accept()
                self._stroke = {"samples": [], "plane": None, "part": None, "screen": [(x, y)]}
                self._sample(x, y)
            elif self._stroke is not None:
                self._stroke["screen"].append((x, y))
                self._sample(x, y)
                if kind == "release":
                    self._finish_stroke(x, y)

    def click_screen(self, x, y, shift=False, ctrl=False):
        mods = QtCore.Qt.ShiftModifier if shift else QtCore.Qt.NoModifier
        if ctrl:
            mods = mods | QtCore.Qt.ControlModifier
        self._left("press", x, y, mods)
        self._left("release", x, y, mods)

    def stroke_screen(self, points):
        pts = list(points)
        self._left("press", pts[0][0], pts[0][1], QtCore.Qt.NoModifier)
        for x, y in pts[1:-1]:
            self._left("move", x, y, QtCore.Qt.NoModifier)
        self._left("release", pts[-1][0], pts[-1][1], QtCore.Qt.NoModifier)

    def _pick(self, x, y, shift, ctrl=False):
        deep = 0
        if ctrl:
            last = self._deep
            same = last is not None and abs(last[0] - x) <= 4 and abs(last[1] - y) <= 4
            deep = (last[2] + 1) if same else 1
            self._deep = (x, y, deep)
        else:
            self._deep = None
        hit = self.scene.pick(x, y, deep=deep)
        if hit is None:
            if ctrl:
                self.say("Nothing inside the part under the cursor")
            return
        part = self._taken(hit)
        if shift and self._pending is not None and self._pending["part"] == part and self.popup.isVisible():
            if hit.element not in self._pending["elements"]:
                self._pending["elements"].append(hit.element)
            self.popup.elements = list(self._pending["elements"])
            self.popup.set_label(self._note_label(self._pending["elements"]))
            self.scene.highlight(part, self._pending["elements"], inside=ctrl)
            return
        self.popup.accept()
        self._pending = {"part": part, "elements": [hit.element], "anchor": hit.point3}
        self.scene.highlight(part, [hit.element], inside=ctrl)
        self.popup.open("note", x, y, self._note_label([hit.element]), "", self._note_ok, self._note_cancel,
                        elements=[hit.element])

    def _note_label(self, elements):
        return "Note on %s (Shift+click adds elements)" % ", ".join(elements)

    def _note_ok(self, text):
        p, self._pending = self._pending, None
        self.scene.highlight(p["part"], [])
        pv = self.parts[p["part"]]
        note = self.marksets[pv.key].add_note(p["elements"], p["anchor"], text)
        self.dirty = True
        self._draw_pin(p["part"], note)
        self._refresh_list()

    def _note_cancel(self):
        p, self._pending = self._pending, None
        if p is not None:
            self.scene.highlight(p["part"], [])

    def _draw_pin(self, part, note):
        from pivy import coin
        pv = self.parts[part]
        w = pv.placement.multVec(App.Vector(*note.anchor))
        sep = coin.SoSeparator()
        sep.setName(self._node_name("HD_ReviewPin_", part, note.no))
        tr = coin.SoTranslation()
        tr.translation.setValue(w.x, w.y, w.z)
        mat = coin.SoMaterial()
        mat.diffuseColor.setValue(*PIN_RGB)
        mat.emissiveColor.setValue(0.4, 0.2, 0.0)
        ball = coin.SoSphere()
        ball.radius = self.scene.pin_radius(part)
        for n in (tr, mat, ball):
            sep.addChild(n)
        self.scene.layer(part).addChild(sep)
        self.scene.request()

    def _node_name(self, prefix, part, *numbers):
        head = prefix if part == 0 else "%sp%d_" % (prefix, part)
        return head + "_".join(str(n) for n in numbers)

    def _camera_plane(self, through=None):
        from pivy import coin
        look = self.scene.camera.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
        o = through if through is not None else tuple(self.scene.focus().getValue())
        return tuple(o), (-look[0], -look[1], -look[2])

    def _sample(self, x, y):
        st = self._stroke
        hit = self.scene.pick(x, y, faces_only=True, part=st["part"])
        if hit is not None:
            part = self._taken(hit)
            if st["part"] is None:
                st["part"] = part
            if part == st["part"]:
                pv = self.parts[part]
                n = App.Placement(pv.placement).Rotation.multVec(App.Vector(*hit.normal3))
                st["plane"] = (hit.world3, (n.x, n.y, n.z))
                if st.get("first") is None:
                    st["first"] = st["plane"]
                st["samples"].append((hit.world3, hit.element))
                self._draw_live()
                return
        if st["plane"] is None:
            st["plane"] = self._camera_plane()
            st["first"] = st.get("first") or st["plane"]
        p = self._on_plane(x, y, st["plane"])
        if p is None:
            last = st["samples"][-1][0] if st["samples"] else None
            st["plane"] = self._camera_plane(last)
            p = self._on_plane(x, y, st["plane"])
        if p is not None:
            st["samples"].append((p, None))
        self._draw_live()

    def _on_plane(self, x, y, plane):
        o, d = self.scene.ray(x, y)
        po, n = plane
        dn = sum(d[k] * n[k] for k in range(3))
        if abs(dn) < 1e-6:
            return None
        t = sum((po[k] - o[k]) * n[k] for k in range(3)) / dn
        if t <= 0:
            return None
        return tuple(o[k] + d[k] * t for k in range(3))

    def _draw_live(self):
        st = self._stroke
        node = st.get("node")
        if node is None:
            node = st["node"] = self._line_node("HD_ReviewStrokeLive", [s[0] for s in st["samples"]], self.color,
                                                self.stroke_width)
            st["layer"] = self.scene.layer(st["part"])
            st["layer"].addChild(node)
        else:
            pts = [s[0] for s in st["samples"]]
            node.getChild(2).point.setValues(0, len(pts), pts)
            node.getChild(2).point.setNum(len(pts))
            node.getChild(3).numVertices.setValue(len(pts))
        self.scene.request()

    def _line_node(self, name, world_pts, color, width):
        from pivy import coin

        sep = coin.SoAnnotation()
        sep.setName(name)
        col = coin.SoBaseColor()
        col.rgb.setValue(*_rgb(color))
        ds = coin.SoDrawStyle()
        ds.lineWidth = width * self.scene._dpr()
        c = coin.SoCoordinate3()
        c.point.setValues(0, len(world_pts), [tuple(p) for p in world_pts])
        ls = coin.SoLineSet()
        ls.numVertices.setValue(len(world_pts))

        for n in (col, ds, c, ls):
            sep.addChild(n)
        return sep

    def _draw_stroke(self, part, task, index, stroke):
        from pivy import coin
        pv = self.parts[part]
        world = []
        for p in stroke.points:
            w = pv.placement.multVec(App.Vector(*p))
            world.append((w.x, w.y, w.z))
        node = self._line_node(self._node_name("HD_ReviewStroke_", part, task.no, index), world, stroke.color,
                               stroke.width_px)
        self.scene.layer(part).addChild(node)
        n = pv.placement.multVec(App.Vector(*stroke.plane[1])) - pv.placement.multVec(App.Vector(0, 0, 0))
        self._sides[node.getName().getString()] = [coin.cast(node.getChild(0), "SoBaseColor"), (n.x, n.y, n.z),
                                                   stroke.color, False]
        self.scene.request()
        return node

    def _shade_strokes(self, look):
        from hybriddesign.gui.review_scene import _background
        for side in self._sides.values():
            col, n, color, pale = side
            away = sum(a * b for a, b in zip(look, n)) > TURNED_AWAY
            if away != pale:
                rgb, back = _rgb(color), _background()
                col.rgb.setValue(*[c + PALE * (b - c) if away else c for c, b in zip(rgb, back)])
                side[3] = away

    def stroke_style(self, task_no, index, part=0):
        from pivy import coin
        sa = coin.SoSearchAction()
        sa.setName(coin.SbName(self._node_name("HD_ReviewStroke_", part, task_no, index)))
        sa.apply(self.scene.layer(part))
        return coin.cast(coin.cast(sa.getPath().getTail(), "SoSeparator").getChild(1), "SoDrawStyle")

    def _finish_stroke(self, x, y):
        st, self._stroke = self._stroke, None
        live = st.get("node")
        if live is not None:
            st["layer"].removeChild(live)
        samples = [s for s in st["samples"] if s[0] is not None]
        scr = st["screen"]
        drawn = sum(((scr[k][0] - scr[k - 1][0]) ** 2 + (scr[k][1] - scr[k - 1][1]) ** 2) ** 0.5
                    for k in range(1, len(scr)))
        if len(samples) < 2 or drawn < MIN_STROKE_PX:
            self.scene.request()
            self.say("A click draws nothing in Stroke mode: drag to draw (Element mode pins a note)")
            return
        part = st["part"] if st["part"] is not None else 0
        pv = self.parts[part]
        inv = pv.placement.inverse()
        rot = App.Placement(pv.placement).Rotation.inverted()
        local = [tuple(inv.multVec(App.Vector(*p))) for p, _f in samples]
        o, n = st["first"]
        lo = inv.multVec(App.Vector(*o))
        ln = rot.multVec(App.Vector(*n))
        faces = []
        for _p, f in samples:
            if f is not None and f not in faces:
                faces.append(f)
        air = any(f is None for _p, f in samples)
        stroke = rm.Stroke.from_points(local, ((lo.x, lo.y, lo.z), (ln.x, ln.y, ln.z)), self.stroke_width,
                                       self.color, faces, air)
        marks = self.marksets[pv.key]
        task = marks.add_stroke(stroke)
        node = self._draw_stroke(part, task, len(task.strokes), stroke)
        self.dirty = True
        self._refresh_list()

        def ok(text):
            task.text = text
            self._refresh_list()

        def cancel():
            marks.remove_stroke(task, stroke)
            self._sides.pop(node.getName().getString(), None)
            self.scene.layer(part).removeChild(node)
            self.scene.request()
            self._refresh_list()
        self.popup.open("stroke", x, y, "The agent sees: " + self.agent_sees(task), task.text, ok, cancel)

    def agent_sees(self, task):
        return "; ".join(s.shape["say"] for s in task.strokes)

    def _refresh_list(self):
        self.notes_list.clear()
        many = len(self.parts) > 1 or self.NAMES_PARTS
        for pv in self.parts:
            marks = self.marksets[pv.key]
            head = (pv.label + ": ") if many else ""
            for t in marks.tasks:
                item = QtWidgets.QListWidgetItem("%sTask %d - %s%s" % (head, t.no, self.agent_sees(t),
                                                                       (" - " + t.text) if t.text else ""))
                pix = QtGui.QPixmap(12, 12)
                pix.fill(QtGui.QColor(_hex(t.color)))
                item.setIcon(QtGui.QIcon(pix))
                self.notes_list.addItem(item)
            for n in marks.notes:
                self.notes_list.addItem("%sNote %d - %s%s" % (head, n.no, n.where(),
                                                             (" - " + n.text) if n.text else ""))

    def on_screen(self):
        return self.isVisible()

    def _taken(self, hit):
        return self.scene.part_index(hit.part)


class ReviewDock(ReviewBody, QtWidgets.QDockWidget):
    def __init__(self, parent=None):
        QtWidgets.QDockWidget.__init__(self, "Review", parent)
        self.setObjectName("HD_ReviewDock")
        self._init_body()
        body = QtWidgets.QWidget(self)
        lay = QtWidgets.QVBoxLayout(body)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addLayout(self._toolbar(body))
        self.scene = review_scene.MiniScene(body)
        self.scene.on_left = self._left
        self.scene.on_frame = self._shade_strokes
        lay.addWidget(self.scene, 1)
        lay.addLayout(self._parts_row(body))
        lay.addLayout(self._marks_row(body))
        lay.addWidget(self._agent_panel(body))
        self.state = QtWidgets.QLabel(body)
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        self.popup = Popup(self.scene, self.feature_labels)

        area = QtWidgets.QScrollArea(self)
        area.setObjectName("HD_ReviewScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QtWidgets.QFrame.NoFrame)
        area.setWidget(body)
        self.setWidget(area)
        self.set_mode("pick")

    def set_big(self, big):
        mw = Gui.getMainWindow()
        self.big_button.setChecked(bool(big))
        if big:
            self._docked_size = self.size()
            self.setFloating(True)
            g = mw.geometry()
            self.resize(int(g.width() * 0.85), int(g.height() * 0.85))
            self.move(g.x() + int(g.width() * 0.075), g.y() + int(g.height() * 0.075))
        else:
            self.setFloating(False)
        self.scene.request()

    def showEvent(self, event):
        QtWidgets.QDockWidget.showEvent(self, event)
        if self._stale:
            self._change_timer.start()
        if self._follow_pending:
            self._follow_pending = False
            self._follow_timer.start()

    def closeEvent(self, event):
        self.attach_session(None)
        QtWidgets.QDockWidget.closeEvent(self, event)
        QtCore.QTimer.singleShot(0, close)


class _Watch(object):
    def __init__(self, dock):
        self.dock = dock

    def _later(self):
        QtCore.QTimer.singleShot(150, self.dock._check_parts)

    def slotDeletedDocument(self, doc):
        self._later()

    def slotDeletedObject(self, obj):
        self._later()

    def slotChangedObject(self, obj, prop):
        if prop not in WATCHED_PROPS:
            return
        try:
            name = obj.Document.Name
        except Exception:
            return
        if name in self.dock.watched_documents():
            self.dock._model_changed()


class _SelectionWatch(object):
    def __init__(self, dock):
        self.dock = dock

    def addSelection(self, *args):
        self.dock._selection_changed()

    def removeSelection(self, *args):
        self.dock._selection_changed()

    def setSelection(self, *args):
        self.dock._selection_changed()

    def clearSelection(self, *args):
        self.dock._selection_changed()


class HelpDialog(QtWidgets.QDialog):
    def __init__(self, parent=None, main_view=False):
        QtWidgets.QDialog.__init__(self, parent)
        self.setWindowTitle("Review - how to")
        lay = QtWidgets.QHBoxLayout(self)
        self.text = QtWidgets.QLabel(help_html(main_view), self)
        self.text.setWordWrap(True)
        self.text.setTextFormat(QtCore.Qt.RichText)
        self.text.setMinimumWidth(380)
        if main_view:
            lay.addWidget(self.text, 1)
            return
        self.picture = QtWidgets.QLabel(self)
        self.movie = QtGui.QMovie(HELP_GIF)
        self.picture.setMovie(self.movie)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.picture)
        if self.movie.isValid():
            self.movie.start()
        else:
            App.Console.PrintLog("[HD] review help: no animation at %s\n" % HELP_GIF)


def show(parts):
    _up()
    keys = set(pv.key for pv in parts)
    old = [pv for pv in _dock.parts if pv.key not in keys]
    if _dock.dirty and old:
        _dock.set_parts(old + list(parts), _dock.marksets)
        _dock.say("%s added; the marks made so far are kept - Save task when done"
                  % ", ".join(pv.label for pv in parts))
    else:
        _dock.set_parts(parts, _dock.marksets)
        if old:
            _dock.last_saved = None
            _dock.attach_session(None)
    return _dock


FORCE_DOCK = [False]


def in_main_view():
    from hybriddesign.gui import review_tasks
    return (not FORCE_DOCK[0] and App.ParamGet(PREF).GetBool("ReviewInMainView", True) and review_tasks.usable())


def _up():
    global _dock
    if in_main_view():
        from hybriddesign.gui import review_tasks
        if _dock is not None and not isinstance(_dock, review_tasks.ReviewBlock):
            close()
        if _dock is None:
            _dock = review_tasks.ReviewBlock()
            _bring_back(_dock)
        elif not review_tasks.alive(_dock):
            _dock = review_tasks.revive(_dock)
        _dock.up = True
        review_tasks.watch_agents(_dock, True)
        review_tasks.put(_dock)
        review_tasks.show_tasks()
        QtCore.QTimer.singleShot(0, _dock.refresh_sessions)
        return _dock
    if _dock is not None and not isinstance(_dock, ReviewDock):
        close()
    if _dock is None:
        mw = Gui.getMainWindow()
        _dock = ReviewDock(mw)
        mw.addDockWidget(QtCore.Qt.RightDockWidgetArea, _dock)
        _dock.resize(520, 600)
        _dock._watch_selection(True)
        _bring_back(_dock)
    _dock.show()
    _dock.raise_()
    QtCore.QTimer.singleShot(0, _dock.refresh_sessions)
    return _dock


def show_waiting(why):
    d = _up()
    if d.MAIN_VIEW:
        if not d.parts:
            d.say("Element: click a face or an edge of any part in the 3D view. Stroke: draw on it. Select or Esc: the "
                  "mouse as usual")
    elif d.parts:
        d.say("%s - the review keeps %s. Select a body or a component to review it"
              % (why, ", ".join(pv.label for pv in d.parts)))
    else:
        d.say("%s. Select a part (a body or a component) in the tree or the view: it shows here" % why)
    return d


_unsaved = [None]


def _bring_back(d):
    kept, _unsaved[0] = _unsaved[0], None
    if not kept or d.parts:
        return
    closed = [k for k in kept if not still_there(k[0])]
    kept = [k for k in kept if still_there(k[0])]
    if hasattr(d, "drafts"):
        d.drafts = closed + d.drafts
    if not kept:
        return
    parts, marksets, saved = kept.pop()
    there = still_there(parts)
    d.set_parts(there, marksets)
    d.dirty, d.last_saved = True, saved
    d.say("The marks on %s that were not saved are back" % ", ".join(pv.label for pv in there))
    if hasattr(d, "drafts"):
        d.drafts = kept + d.drafts


def put_aside(folder):
    if _dock is not None and _dock.dirty:
        _dock.put_aside()


def document_of(pv):
    from hybriddesign.gui import review
    return review.document_of({"doc": pv.owner.get("doc", ""), "file": pv.owner.get("file", ""),
                               "doc_uid": pv.owner.get("uid", "")})


def documents_opened():
    d = current()
    if d is not None and hasattr(d, "take_back"):
        d.take_back()


def still_there(parts):
    out = []
    for pv in parts:
        doc = App.listDocuments().get(pv.owner.get("doc"))
        if doc is not None and str(doc.Uid or "") == pv.owner.get("uid", "") and \
                doc.getObject(pv.owner.get("object") or "") is not None:
            out.append(pv)
    return out


def current():
    return _dock if _dock is not None and _dock.on_screen() else None


def close(keep=False):
    global _dock
    d, _dock = _dock, None
    _unsaved[0] = None
    if d is None:
        return
    if hasattr(d, "take_away"):
        d.take_away()
    drafts = list(getattr(d, "drafts", ())) + ([(list(d.parts), d.marksets, d.last_saved)] if d.dirty else [])
    if keep and drafts:
        _unsaved[0] = drafts
        App.Console.PrintMessage("[HD] Review closed: the marks not saved yet are there again when it opens (R)\n")
    from hybriddesign.gui import review_tasks
    block = isinstance(d, review_tasks.ReviewBlock)
    if block and not review_tasks.alive(d):
        d = review_tasks.revive(d)
    d.popup.reject()
    d.attach_session(None)
    d._watch_documents(False)
    d._watch_selection(False)
    d._follow_timer.stop()
    d._change_timer.stop()
    if block:
        d.up = False
        review_tasks.remove(d)
        if d.popup.parentWidget() is not d:
            d.popup.deleteLater()
    d.scene.release()
    d.hide()
    if block:
        review_tasks.watch_agents(d, False)
    else:
        Gui.getMainWindow().removeDockWidget(d)
    d.deleteLater()
