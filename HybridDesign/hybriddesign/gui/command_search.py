# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The command search box: S, type a few letters, Enter - any command, HybridDesign's or FreeCAD's."""
import FreeCAD as App
import FreeCADGui as Gui

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
RECENT = 12
SHOWN = 14

_box = [None]


def _recent():
    text = App.ParamGet(PREF).GetString("CommandSearchRecent", "")
    return [x for x in text.split(";") if x]


def _remember(name):
    items = [name] + [x for x in _recent() if x != name]
    App.ParamGet(PREF).SetString("CommandSearchRecent", ";".join(items[:RECENT]))


def _plain(text):
    return str(text or "").replace("&", "").strip()


def catalogue():
    out = []
    for name in Gui.listCommands():
        try:
            info = Gui.Command.get(name).getInfo()
        except Exception:
            continue
        menu = _plain(info.get("menuText"))
        if not menu or name.startswith(("Std_Recent", "Std_Workbench", "Std_Macro_")):
            continue
        out.append((name, menu, _plain(info.get("toolTip"))))
    return out


def rank(query, items, recent=(), active=None):
    words = [w for w in query.lower().split() if w]
    scored = []
    for name, menu, tip in items:
        hay_menu, hay_all = menu.lower(), (name + " " + menu + " " + tip).lower()
        if words and not all(w in hay_all for w in words):
            continue
        score = 0
        for w in words:
            if hay_menu.startswith(w):
                score += 6
            elif w in hay_menu:
                score += 3
            elif w in name.lower():
                score += 2
        if name.startswith("HD_"):
            score += 2
        if active is not None and not active(name):
            score -= 5
        if name in recent:
            score += 4 + (len(recent) - list(recent).index(name)) * 0.1
        scored.append((-score, menu.lower(), name, menu, tip))
    scored.sort()
    return [(name, menu, tip) for _s, _m, name, menu, tip in scored]


def _greyed_by_dialog(name):
    if name.startswith("HD_") or not Gui.Control.activeDialog():
        return False
    cmd = Gui.Command.get(name)
    actions = cmd.getAction()
    if actions:
        return not any(a.isEnabled() for a in actions) and bool(cmd.isActive())
    return not name.startswith("Sketcher_")


def _enabled(name):
    try:
        return not _greyed_by_dialog(name) and bool(Gui.Command.get(name).isActive())
    except Exception:
        return True


def _run(name):
    try:
        greyed = _greyed_by_dialog(name)
    except Exception as exc:
        App.Console.PrintLog("[HD] command search: %s not checked against the open dialog: %s\n" % (name, exc))
        greyed = False
    if greyed:
        from hybriddesign.gui import commands
        commands.report_error(commands.panel_open_error())
        return
    Gui.runCommand(name, 0)


class Box(object):
    def __init__(self):
        from PySide import QtCore, QtWidgets
        self.items = catalogue()
        parent = Gui.getMainWindow()
        w = QtWidgets.QFrame(parent, QtCore.Qt.Popup)
        w.setObjectName("HDCommandSearch")
        w.setFrameShape(QtWidgets.QFrame.StyledPanel)
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        self.edit = QtWidgets.QLineEdit(w)
        self.edit.setPlaceholderText("Search commands (Enter runs, Esc closes)")
        self.list = QtWidgets.QListWidget(w)
        self.list.setMinimumWidth(420)
        self.list.setMinimumHeight(260)
        lay.addWidget(self.edit)
        lay.addWidget(self.list)
        self.widget = w
        self.edit.textChanged.connect(self.fill)
        self.edit.returnPressed.connect(self.run)
        self.list.itemActivated.connect(lambda _item: self.run())
        self.edit.installEventFilter(self._filter())
        self.fill("")

    def _filter(self):
        from PySide import QtCore
        box = self

        class F(QtCore.QObject):
            def eventFilter(self, obj, event):
                if event.type() == QtCore.QEvent.KeyPress:
                    key = event.key()
                    if key in (QtCore.Qt.Key_Down, QtCore.Qt.Key_Up):
                        row = box.list.currentRow() + (1 if key == QtCore.Qt.Key_Down else -1)
                        box.list.setCurrentRow(max(0, min(box.list.count() - 1, row)))
                        return True
                    if key == QtCore.Qt.Key_Escape:
                        box.widget.close()
                        return True
                return False
        self.keys = F(self.widget)
        return self.keys

    def fill(self, text):
        from PySide import QtCore, QtGui, QtWidgets
        self.list.clear()
        for name, menu, tip in rank(text, self.items, _recent(), _enabled)[:SHOWN]:
            item = QtWidgets.QListWidgetItem("%s    %s" % (menu, name))
            item.setData(QtCore.Qt.UserRole, name)
            item.setToolTip(tip)
            try:
                icon = Gui.Command.get(name).getInfo().get("pixmap")
                if icon:
                    item.setIcon(QtGui.QIcon(Gui.getIcon(icon) if hasattr(Gui, "getIcon") else icon))
            except Exception:
                pass
            if not _enabled(name):
                item.setForeground(QtGui.QBrush(QtGui.QColor("#90A4AE")))
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def run(self):
        from PySide import QtCore
        item = self.list.currentItem()
        if item is None:
            return
        name = item.data(QtCore.Qt.UserRole)
        self.widget.close()
        _remember(name)
        QtCore.QTimer.singleShot(0, lambda: _run(name))

    def show(self):
        from PySide import QtGui
        pos = QtGui.QCursor.pos()
        self.widget.adjustSize()
        self.widget.move(pos.x() - 40, pos.y() - 20)
        self.widget.show()
        self.edit.setFocus()


def open_box():
    box = Box()
    _box[0] = box
    box.show()
    return box
