# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The card in the middle of the view while an operation's steps run after its OK and the 3D views are held."""
import time

import FreeCAD as App

NAME = "HD_JobProgress"
STOP_NAME = "HD_JobProgressStop"
SHOW_AFTER_MS = 300
WIDTH = 420
_state = {"card": None, "source": None, "title": "", "want": False, "visible": False, "serial": 0, "started": 0.0,
          "op": None, "part": None, "listening": False, "hide_pending": False, "host": None, "watch": None,
          "step": 0, "host_key": None}
_watched_hosts = set()
stats = {"shown": 0, "hidden": 0, "updates": 0}


def _log(text):
    App.Console.PrintLog("[HD] job progress: %s\n" % text)


def _tr(text):
    try:
        from PySide import QtCore
        return QtCore.QCoreApplication.translate("HybridDesign", text)
    except Exception:
        return text


def _later(ms, fn):
    from PySide import QtCore
    QtCore.QTimer.singleShot(ms, fn)


def _gui():
    return bool(App.GuiUp)


def show(job):
    try:
        return _begin(("job", job), job.title, getattr(job, "started", None))
    except Exception as exc:
        _log("not shown (%s)" % exc)
        return False


def show_steps(title):
    try:
        return _begin(("steps", title), title, None)
    except Exception as exc:
        _log("not shown (%s)" % exc)
        return False


def step(k):
    source = _state["source"]
    if source is None or source[0] != "steps":
        return
    _state["step"] = k
    _state["op"] = None
    _refresh()


def update(manager):
    source = _state["source"]
    if source is None or source[0] != "job" or manager.job is not source[1]:
        return
    job = source[1]
    current = next((p for p in job.parts if p.state in ("working", "pending")), None)
    part = (job.done_count(), current.label if current is not None else None)
    if part != _state["part"]:
        _state["part"] = part
        if current is not None:
            _state["op"] = current.label
    _rehost()
    _refresh()


def hide():
    _state["want"] = False
    if _state["hide_pending"]:
        return
    _state["hide_pending"] = True
    try:
        _later(0, _hide_now)
    except Exception as exc:
        _log("hide not scheduled (%s)" % exc)
        _hide_now()


def visible():
    return _state["visible"]


def wanted():
    return _state["want"]


def stop_at(global_pos, window=None):
    if not _state["visible"]:
        return False
    card = _live_card()
    if card is None:
        return False
    try:
        stop = card.stop
        if not (stop.isVisible() and stop.rect().contains(stop.mapFromGlobal(global_pos))):
            return False
        if window is None:
            return True
        from hybriddesign.gui import viewhook
        own = stop.window().windowHandle()
        return own is not None and viewhook.key(own) == viewhook.key(window)
    except Exception as exc:
        _log("Stop not found (%s)" % exc)
        return False


def release_stop():
    card = _live_card()
    if card is None:
        return False
    try:
        if not card.stop.isDown():
            return False
        card.stop.setDown(False)
        return True
    except Exception as exc:
        _log("Stop not let up (%s)" % exc)
        return False


def _begin(source, title, started):
    from hybriddesign.gui import render_hold
    if not render_hold.enabled():
        return False
    was_up = _state["visible"]
    _state["source"] = source
    _state["title"] = title
    _state["want"] = True
    _state["step"] = 0
    _state["part"] = None
    _state["op"] = None
    _state["started"] = started if started is not None else time.perf_counter()
    _state["serial"] += 1
    _listen(True)
    if was_up:
        _show_now(_state["serial"])
    else:
        serial = _state["serial"]
        _later(SHOW_AFTER_MS, lambda: _show_now(serial))
    return True


def _hide_now():
    from hybriddesign.gui import render_hold
    _state["hide_pending"] = False
    if _state["want"] or render_hold.active():
        return
    _state["serial"] += 1
    _listen(False)
    _state["source"] = None
    if not _state["visible"]:
        return
    _state["visible"] = False
    stats["hidden"] += 1
    card = _live_card()
    if card is not None:
        try:
            card.timer.stop()
            card.hide()
        except Exception as exc:
            _log("not hidden (%s)" % exc)
    _place_on(None)


def _show_now(serial):
    if serial != _state["serial"] or not _state["want"]:
        return
    was_up = _state["visible"]
    if not was_up:
        _state["visible"] = True
        stats["shown"] += 1
    card = _card()
    if card is None:
        return
    try:
        if not was_up:
            card.paint_as(_colours())
        _place_on(_host())
        _place()
        card.show()
        if not card.timer.isActive():
            card.timer.start()
    except Exception as exc:
        _log("not placed (%s)" % exc)
    _refresh()
    _place()


def _heard(text):
    if not text:
        return
    text = str(text)
    if text.startswith("HybridDesign: "):
        text = text[len("HybridDesign: "):]
    _state["op"] = text
    _refresh()


def _listen(on):
    from hybriddesign.gui import status
    from hybriddesign.ops import progress
    if on == _state["listening"]:
        return
    _state["listening"] = on
    for listeners in (progress._listeners, status.LISTENERS):
        if on:
            listeners.append(_heard)
        else:
            while _heard in listeners:
                listeners.remove(_heard)


def _texts():
    source = _state["source"]
    title = _state.get("title") or ""
    seconds = max(0, int(time.perf_counter() - _state["started"]))
    if source is None:
        return title, seconds, "", (0, 1, False), False
    if source[0] == "steps":
        line = _state["op"] or (_tr("Step %d") % (_state["step"] + 1))
        return title, seconds, line, (0, 1, False), False
    job = source[1]
    n = len(job.parts)
    batch = getattr(job, "batch", None)
    progress = batch.progress() if batch is not None else None
    if progress is not None and progress[1] and progress[0] < progress[1]:
        value, maximum = int(progress[0]), int(progress[1])
    elif n:
        value, maximum = job.done_count(), n
    else:
        value, maximum = 0, 1
    line = _state["op"]
    if not line:
        now = getattr(job, "now", None)
        line = (now[len("pause: "):] if isinstance(now, str) and now.startswith("pause: ") else None) or _tr("Preparing")
    return title, seconds, line, (min(value, maximum), max(1, maximum), True), True


def _refresh():
    if not _state["visible"]:
        return
    card = _live_card()
    if card is None:
        return
    stats["updates"] += 1
    try:
        card.set(*_texts())
    except Exception as exc:
        _log("not refreshed (%s)" % exc)


def _tick():
    from hybriddesign.gui import render_hold
    if not render_hold.active():
        _state["want"] = False
        _hide_now()
        return
    _refresh()


def _live_card():
    card = _state["card"]
    if card is None:
        return None
    from hybriddesign.gui import viewhook
    if not viewhook._shiboken_valid(card):
        _state["card"] = None
        return None
    return card


def _card():
    if not _gui():
        return None
    card = _live_card()
    if card is None:
        try:
            card = _state["card"] = _make_card()
        except Exception as exc:
            _log("no card (%s)" % exc)
            return None
    return card


def _host():
    import FreeCADGui as Gui
    from PySide import QtWidgets
    from hybriddesign.gui import render_hold, viewhook
    window = Gui.getMainWindow()
    main_key = viewhook.key(window)
    for qw in render_hold.held_widgets():
        try:
            top = qw.window()
            viewhook._watch(top)
            if viewhook._shiboken_valid(top) and viewhook.key(top) != main_key:
                return top
        except Exception as exc:
            _log("a held view's window not read (%s)" % exc)
            continue
    area = _state.get("mdi")
    if area is None or not viewhook._shiboken_valid(area):
        area = _state["mdi"] = window.findChild(QtWidgets.QMdiArea)
    return area or window


def _rehost():
    if not _state["visible"] or not _gui() or _live_card() is None:
        return
    from hybriddesign.gui import viewhook
    try:
        host, current = _host(), _state["host"]
        if current is None or viewhook.key(host) != viewhook.key(current):
            _show_now(_state["serial"])
    except Exception as exc:
        _log("not moved (%s)" % exc)


def _place_on(host):
    from hybriddesign.gui import viewhook
    old, watch = _state["host"], _state["watch"]
    if old is not None and host is not None and viewhook.key(old) == viewhook.key(host):
        return
    if old is not None and watch is not None and viewhook._shiboken_valid(old):
        try:
            old.removeEventFilter(watch)
        except Exception as exc:
            _log("the old host's watch not taken off (%s)" % exc)
    _state["host"] = None
    _state["host_key"] = None
    if host is None:
        return
    card = _live_card()
    if card is None:
        return
    parent = card.parentWidget()
    if parent is None or viewhook.key(parent) != viewhook.key(host):
        card.setParent(host)
    if watch is None:
        watch = _state["watch"] = _make_watch()
    host.installEventFilter(watch)
    _state["host"] = host
    key = _state["host_key"] = viewhook.key(host)
    if key not in _watched_hosts:
        host.destroyed.connect(lambda *_a, k=key: _host_gone(k))
        _watched_hosts.add(key)


def _host_gone(key):
    _watched_hosts.discard(key)
    if _state["host_key"] == key:
        _state["host"] = None
        _state["host_key"] = None


def _place():
    card, host = _live_card(), _state["host"]
    if card is None or host is None or not _state["visible"]:
        return
    from hybriddesign.gui import adaptive
    width = min(adaptive.px(WIDTH), max(120, host.width() - 16))
    card.setFixedWidth(width)
    card.adjustSize()
    card.move(max(0, (host.width() - card.width()) // 2), max(0, (host.height() - card.height()) // 2))
    card.raise_()


def _stop():
    from hybriddesign.gui import background
    background.manager().cancel("stopped")


def _make_watch():
    from PySide import QtCore

    class Watch(QtCore.QObject):
        def eventFilter(self, watched, event):
            try:
                if event.type() == QtCore.QEvent.Resize and _state["visible"]:
                    _place()
            except Exception as exc:
                _log("not centred again (%s)" % exc)
            return False

    return Watch()


def _colours():
    from PySide import QtGui, QtWidgets
    from hybriddesign.gui import theme
    probe = QtWidgets.QWidget()
    probe.ensurePolished()
    palette = probe.palette()
    plane = palette.color(QtGui.QPalette.Window).name().upper()
    ink = palette.color(QtGui.QPalette.WindowText).name().upper()
    dark = palette.color(QtGui.QPalette.Window).lightness() < 128
    return {"plane": plane, "ink": ink, "edge": theme.mix(plane, ink, 0.35), "track": theme.mix(plane, ink, 0.12),
            "fill": theme.LINK_COLOUR["dark" if dark else "light"]}


def _sheet(c):
    return ("QFrame#{n} {{ background: {plane}; color: {ink}; border: 1px solid {edge}; border-radius: 0px; }}"
            "QFrame#{n} QLabel {{ background: transparent; color: {ink}; border: none; }}"
            "QFrame#{n} QLabel#HD_JobProgressTitle {{ font-weight: 600; }}"
            "QFrame#{n} QProgressBar {{ border: none; background: {track}; margin: 0px;"
            " min-height: 6px; max-height: 6px; }}"
            "QFrame#{n} QProgressBar::chunk {{ background: {fill}; margin: 0px; border-radius: 0px; }}").format(
                n=NAME, **c)


def _make_card():
    from PySide import QtCore, QtWidgets

    class Card(QtWidgets.QFrame):
        def __init__(self):
            super().__init__()
            self.setObjectName(NAME)
            self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
            self.setAutoFillBackground(True)
            self.setFocusPolicy(QtCore.Qt.NoFocus)
            self.colours = None
            self.title = QtWidgets.QLabel(objectName="HD_JobProgressTitle")
            self.seconds = QtWidgets.QLabel(objectName="HD_JobProgressSeconds")
            self.seconds.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            self.line = QtWidgets.QLabel(objectName="HD_JobProgressLine")
            self.bar = QtWidgets.QProgressBar(objectName="HD_JobProgressBar")
            self.bar.setTextVisible(False)
            self.bar.setRange(0, 1)
            self.hint = QtWidgets.QLabel(objectName="HD_JobProgressHint")
            self.hint.setWordWrap(True)
            self.stop = QtWidgets.QPushButton(_tr("Stop"), objectName=STOP_NAME)
            self.stop.clicked.connect(lambda: QtCore.QTimer.singleShot(0, _stop))
            top = QtWidgets.QHBoxLayout()
            top.addWidget(self.title, 1)
            top.addWidget(self.seconds)
            bottom = QtWidgets.QHBoxLayout()
            bottom.addWidget(self.hint, 1)
            bottom.addWidget(self.stop)
            lay = QtWidgets.QVBoxLayout(self)
            lay.setContentsMargins(16, 12, 16, 12)
            lay.setSpacing(8)
            lay.addLayout(top)
            lay.addWidget(self.line)
            lay.addWidget(self.bar)
            lay.addLayout(bottom)
            for w in (self, self.title, self.seconds, self.line, self.bar, self.hint, self.stop):
                w.setFocusPolicy(QtCore.Qt.NoFocus)
            self.timer = QtCore.QTimer(self)
            self.timer.setInterval(1000)
            self.timer.timeout.connect(_tick)
            self.shown = {}
            self.hide()

        def paint_as(self, colours):
            if colours != self.colours:
                self.colours = colours
                self.setStyleSheet(_sheet(colours))

        def _put(self, name, value, apply):
            if self.shown.get(name) != value:
                self.shown[name] = value
                apply(value)

        def set(self, title, seconds, line, bar, stop):
            room = max(40, self.width() - 32)
            elide = lambda label, text, width: label.fontMetrics().elidedText(text, QtCore.Qt.ElideMiddle, width)
            self._put("title", elide(self.title, title, room - 60), self.title.setText)
            self._put("seconds", _tr("%d s") % seconds, self.seconds.setText)
            self._put("line", elide(self.line, line, room), self.line.setText)
            value, maximum, shown = bar
            self._put("bar_shown", shown, self.bar.setVisible)
            self._put("maximum", maximum, lambda m: self.bar.setRange(0, m))
            self._put("value", value, self.bar.setValue)
            self._put("stop", stop, self.stop.setVisible)
            self._put("hint", stop, lambda s: self.hint.setText(
                _tr("The view is paused until the operation is done - Esc / Stop takes it back") if s else
                _tr("The view is paused until the operation is done")))

    return Card()
