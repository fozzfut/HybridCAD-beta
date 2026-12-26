# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The ribbon: one tab at a time, panels of labelled buttons, and the user's toolbars put back exactly as they were when it goes away."""
import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign import names, ribbon_plan

TB_PARAM = "User parameter:BaseApp/MainWindow/Toolbars"
BACKUP_PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign/ToolbarBackup"
OBJECT_NAME = "HD_Ribbon"
LIVE_TEXT = ("HD_ExactGeometry",)


def live_label(action):
    text = action.text().replace("&", "")
    return text.replace(": ", ":\n", 1) if len(text) > 16 else text
TAKEN_KEY = "__taken__"
VISIBLE_KEY = "__visible__"
HIDING_KEY = "__hiding__"
VISIBLE_SEP = "|"


ICON_BIG = 32
ICON_SMALL = 16


SIZE_LABELS, SIZE_ICONS, SIZE_SMALL, SIZE_TIGHT = "labels", "icons", "small", "tight"
BUTTON_SIZES = (
    (SIZE_LABELS, ICON_BIG, QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon),
    (SIZE_ICONS, ICON_BIG, QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly),
    (SIZE_SMALL, ICON_SMALL, QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly),
    (SIZE_TIGHT, ICON_SMALL, QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly),
)
SIZE_NAMES = tuple(size for size, _icon, _style in BUTTON_SIZES)
CAPTION_TIGHT_CHARS = 4
SCREEN_ALLOWANCE = 32
PROMOTED = 4
WRAP_TARGET = 80
CAPTION_POINT_DROP = 1.5
CAPTION_ALPHA = 140
ROW_SPACING = 3
PANEL_FIXED = 11
PAGE_MARGINS = 6
SEPARATOR_WIDTH = 1
INDICATOR_WIDTH = 2


LINE_CONTRAST = 1.9
INDICATOR_CONTRAST = 3.0


def _luminance(colour):
    def channel(value):
        value = value / 255.0
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(colour.red()) + 0.7152 * channel(colour.green()) + 0.0722 * channel(colour.blue())


def contrast(first, second):
    a, b = _luminance(first), _luminance(second)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def divider_colour(ground, ratio=LINE_CONTRAST, start=None):
    ground = QtGui.QColor(ground)
    start = QtGui.QColor(ground if start is None else start)
    if contrast(start, ground) >= ratio:
        return start
    end = QtGui.QColor(0, 0, 0) if _luminance(ground) > 0.179 else QtGui.QColor(255, 255, 255)
    low, high, best = 0.0, 1.0, QtGui.QColor(end)
    for _step in range(24):
        middle = (low + high) / 2.0
        mixed = QtGui.QColor(*[int(round(s + (e - s) * middle)) for s, e in (
            (start.red(), end.red()), (start.green(), end.green()), (start.blue(), end.blue()))])
        if contrast(mixed, ground) < ratio:
            low = middle
        else:
            high, best = middle, mixed
    return best


def sheet_names(class_name):
    texts = []
    app = QtWidgets.QApplication.instance()
    if app is not None:
        texts.append(app.styleSheet() or "")
    try:
        window = Gui.getMainWindow()
        if window is not None:
            texts.append(window.styleSheet() or "")
    except Exception:
        pass
    return any(class_name in text for text in texts)


class _SheetLine(QtWidgets.QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._themed = None

    def changeEvent(self, event):
        if event.type() in (QtCore.QEvent.Type.StyleChange, QtCore.QEvent.Type.PaletteChange):
            self._themed = None
            self.update()
        super().changeEvent(event)

    def themed(self):
        if self._themed is None:
            self._themed = sheet_names(type(self).__name__)
        return self._themed

    def fallback(self):
        raise NotImplementedError

    def paintEvent(self, event):
        if self.themed():
            super().paintEvent(event)
            return
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), self.fallback())
        painter.end()


def _ground(widget):
    from hybriddesign.gui import theme
    return QtGui.QColor(theme.painted_colour(widget))


class _PanelSeparator(_SheetLine):
    def fallback(self):
        return divider_colour(_ground(self.parentWidget() or self))


class _DropIndicator(_SheetLine):
    def fallback(self):
        return divider_colour(_ground(self.parentWidget() or self), INDICATOR_CONTRAST,
                              start=self.palette().color(QtGui.QPalette.ColorRole.Highlight))


LAYOUT_PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
LAYOUT_KEY = "RibbonLayout"
HIDDEN_KEY = "RibbonHidden"
MIME_COMMAND = "application/x-hybriddesign-ribbon-command"
MOVE_TO_MENU = "Move to the drop-down"
KEEPS_ITS_BUTTON = "A command with a Fusion key keeps its button"
RESET_RIBBON = "Reset the ribbon"


def _translate_noop(context, text):
    return text


QT_TRANSLATE_NOOP = getattr(QtCore, "QT_TRANSLATE_NOOP", _translate_noop)
_TR = "HybridDesign"


def _tr(text):
    try:
        return QtCore.QCoreApplication.translate(_TR, text)
    except Exception:
        return text


SHORT_LABELS = {
    "HD_ThreePointPlane": QT_TRANSLATE_NOOP(_TR, "3-Point Plane"),
    "HD_PointCenter": QT_TRANSLATE_NOOP(_TR, "Circle Center"),
    "HD_ConvertToSubAssembly": QT_TRANSLATE_NOOP(_TR, "To Sub-asm"),
    "HD_AxisTwoPoints": QT_TRANSLATE_NOOP(_TR, "2-Point Axis"),
    "HD_AxisCylinder": QT_TRANSLATE_NOOP(_TR, "Cylinder Axis"),
    "HD_AxisEdge": QT_TRANSLATE_NOOP(_TR, "Edge Axis"),
    "HD_RectangularPattern": QT_TRANSLATE_NOOP(_TR, "Rect Pattern"),
    "HD_Sketch_RectangularPattern": QT_TRANSLATE_NOOP(_TR, "Rect Pattern"),
    "HD_Sketch_CircularPattern": QT_TRANSLATE_NOOP(_TR, "Circ Pattern"),
    "HD_Sketch_PathPattern": QT_TRANSLATE_NOOP(_TR, "Path"),
    "HD_Sketch_EditPattern": QT_TRANSLATE_NOOP(_TR, "Edit"),
    "HD_Sketch_HorVer": QT_TRANSLATE_NOOP(_TR, "Horiz/Vert"),
    "HD_MoveToComponent": QT_TRANSLATE_NOOP(_TR, "Move to Comp"),
    "HD_ChangeParameters": QT_TRANSLATE_NOOP(_TR, "Parameters"),
    "HD_Sketch_Dimension": QT_TRANSLATE_NOOP(_TR, "Dimension"),
    "HD_Sketch_PointOnObject": QT_TRANSLATE_NOOP(_TR, "Point on Obj"),
    "HD_NewSubAssembly": QT_TRANSLATE_NOOP(_TR, "New Sub-asm"),
    "HD_SectionAnalysis": QT_TRANSLATE_NOOP(_TR, "Section"),
    "HD_CheckGeometry": QT_TRANSLATE_NOOP(_TR, "Check Geom"),
    "HD_CenterOfMass": QT_TRANSLATE_NOOP(_TR, "Center of Mass"),
    "HD_Interference": QT_TRANSLATE_NOOP(_TR, "Interference"),
    "HD_CleanReferences": QT_TRANSLATE_NOOP(_TR, "Clean Refs"),
    "HD_Sketch_Construction": QT_TRANSLATE_NOOP(_TR, "Construction"),
    "HD_Sketch_Perpendicular": QT_TRANSLATE_NOOP(_TR, "Perpendicular"),
    "HD_TangentPlane": QT_TRANSLATE_NOOP(_TR, "Tangent Plane"),
    "HD_OffsetPlane": QT_TRANSLATE_NOOP(_TR, "Offset Plane"),
    "HD_PointVertex": QT_TRANSLATE_NOOP(_TR, "Point"),
    "HD_InsertDerive": QT_TRANSLATE_NOOP(_TR, "Derive"),
    "HD_AsBuiltJoint": QT_TRANSLATE_NOOP(_TR, "As-Built Joint"),
    "HD_JointOrigin": QT_TRANSLATE_NOOP(_TR, "Joint Origin"),
    "HD_DriveJoints": QT_TRANSLATE_NOOP(_TR, "Drive Joints"),
    "HD_ExplodedView": QT_TRANSLATE_NOOP(_TR, "Exploded View"),
}


DEFAULT_LAYOUT = [
    ("SOLID", [
        ("CREATE", ["HD_Extrude", "HD_Revolve", "HD_Hole", "HD_Sweep",
                    "HD_Loft", "HD_Coil"]),
        ("PRIMITIVE", ["HD_Box", "HD_Cylinder", "HD_Sphere", "HD_Torus"]),
        ("MODIFY", ["HD_PressPull", "HD_Fillet", "HD_Chamfer", "HD_Shell",
                    "HD_Draft", "HD_Scale", "HD_Combine", "HD_SplitBody"]),
        ("PATTERN", ["HD_RectangularPattern", "HD_CircularPattern", "HD_Mirror"]),
        ("ORGANISE", ["HD_NewComponent", "HD_NewBody", "HD_CreateSketch", "HD_Move",
                      "HD_Align", "HD_Delete"]),
        ("PROPERTY", ["HD_Appearance", "HD_ChangeParameters", "HD_Configurations", "HD_ComputeAll",
                      "HD_CleanReferences"]),
    ]),
    ("ASSEMBLY", [
        ("JOINT", ["HD_Joint", "HD_AsBuiltJoint", "HD_JointOrigin", "HD_DriveJoints"]),
        ("STRUCTURE", ["HD_Ground", "HD_MoveToComponent", "HD_NewSubAssembly",
                       "HD_ConvertToSubAssembly"]),
        ("MOTION", ["HD_ExplodedView", "HD_Solve", "HD_BOM"]),
    ]),
    ("SUPPORT GEOMETRY", [
        ("PLANE", ["HD_OffsetPlane", "HD_Midplane", "HD_TangentPlane", "HD_ThreePointPlane"]),
        ("AXIS", ["HD_AxisCylinder", "HD_AxisEdge", "HD_AxisTwoPoints"]),
        ("POINT", ["HD_PointVertex", "HD_PointCenter"]),
        ("MEASUREMENTS", ["HD_Measure", "HD_SectionAnalysis", "HD_CheckGeometry", "HD_CenterOfMass",
                          "HD_Interference"]),
        ("IMPORTS", ["HD_InsertDerive", "HD_InsertMesh", "HD_InsertSVG", "HD_Canvas"]),
    ]),
    ("SKETCH", [
        ("DRAW", ["HD_Sketch_Line", "HD_Sketch_Rectangle", "HD_Sketch_Circle", "HD_Sketch_Arc",
                  "HD_Sketch_Polygon", "HD_Sketch_Ellipse", "HD_Sketch_Slot",
                  "HD_Sketch_Spline", "HD_Sketch_Point"]),
        ("MODIFY", ["HD_Sketch_Trim", "HD_Sketch_Offset", "HD_Sketch_Fillet",
                    "HD_Sketch_Extend", "HD_Sketch_Break", "HD_Sketch_Scale",
                    "HD_Sketch_Move", "HD_Sketch_Rotate"]),
        ("PATTERN", ["HD_Sketch_RectangularPattern", "HD_Sketch_CircularPattern",
                     "HD_Sketch_PathPattern", "HD_Sketch_Mirror", "HD_Sketch_EditPattern"]),
        ("CONSTRAIN", ["HD_Sketch_Dimension", "HD_Sketch_Coincident", "HD_Sketch_Tangent",
                       "HD_Sketch_Equal", "HD_Sketch_Parallel", "HD_Sketch_Perpendicular",
                       "HD_Sketch_HorVer", "HD_Sketch_Symmetric", "HD_Sketch_Fix",
                       "HD_Sketch_PointOnObject"]),
        ("PROJECT", ["HD_Sketch_Project", "HD_Sketch_Intersect", "HD_Sketch_Construction"]),
        ("FINISH", ["HD_Sketch_LookAt", "HD_Sketch_Finish"]),
    ]),
]

SKETCH_TAB = "SKETCH"
SOLID_TAB = "SOLID"


def normalise_layout(layout, promoted=PROMOTED):
    out = []
    for tab, panels in layout:
        rows = []
        for panel in panels:
            caption = panel[0]
            if len(panel) >= 3:
                front, rest = list(panel[1]), list(panel[2])
            else:
                names = list(panel[1])
                front, rest = names[:promoted], names[promoted:]
            if not front and rest:
                front, rest = rest[:1], rest[1:]
            if front:
                rows.append((caption, front, rest))
        if rows:
            out.append((tab, rows))
    return out


def default_layout():
    try:
        from hybriddesign.gui import commands
        flat = getattr(commands, "ribbon_layout", None)
        if callable(flat):
            table = flat()
            if table:
                return table
        table = getattr(commands, "RIBBON", None)
        if table:
            return table
    except Exception as exc:
        App.Console.PrintLog("[HD] ribbon: no layout from commands.py (%s)\n" % exc)
    return DEFAULT_LAYOUT


def default_short_labels():
    try:
        from hybriddesign.gui import commands
        table = getattr(commands, "RIBBON_SHORT_LABELS", None)
        if table:
            return table
    except Exception:
        pass
    return SHORT_LABELS


def layout_commands(layout):
    seen, out = set(), []
    for _tab, panels in normalise_layout(layout):
        for _caption, front, rest in panels:
            for name in list(front) + list(rest):
                if name not in seen:
                    seen.add(name)
                    out.append(name)
    return out


def check_layout(layout, accels):
    promoted, buried = set(), {}
    for tab, panels in normalise_layout(layout):
        for caption, front, rest in panels:
            promoted.update(front)
            for name in rest:
                buried.setdefault(name, (tab, caption))
    out = []
    for name in sorted(accels):
        key = accels[name]
        if not key or name in promoted:
            continue
        tab, caption = buried.get(name, (None, None))
        out.append((name, key, tab, caption))
    return out


def layout_from_toolbars(toolbars):
    layout = []
    for title, names in toolbars:
        panels, run = [], []
        for name in names:
            if name == "Separator":
                if run:
                    panels.append((str(len(panels) + 1), run))
                    run = []
            else:
                run.append(name)
        if run:
            panels.append((str(len(panels) + 1), run))
        tab = title[3:].strip().upper() if title.startswith("HD ") else title.upper()
        layout.append((tab, panels))
    return layout


def wrap_label(text, metrics, target=WRAP_TARGET):
    if " " not in text or metrics.horizontalAdvance(text) <= target:
        return text
    words = text.split(" ")
    best, best_width = text, None
    for i in range(1, len(words)):
        head, tail = " ".join(words[:i]), " ".join(words[i:])
        width = max(metrics.horizontalAdvance(head), metrics.horizontalAdvance(tail))
        if best_width is None or width < best_width:
            best, best_width = head + "\n" + tail, width
    return best


def _command(name):
    try:
        return Gui.Command.get(name)
    except Exception:
        return None


def _action(name):
    cmd = _command(name)
    if cmd is None:
        return None
    try:
        actions = cmd.getAction()
    except Exception:
        return None
    return actions[0] if actions else None


def _info(name):
    cmd = _command(name)
    if cmd is None:
        return {}
    try:
        return cmd.getInfo() or {}
    except Exception:
        return {}


def _lent_icon(name):
    try:
        from hybriddesign.gui import stock_icons
        return stock_icons.icon_for(name)
    except Exception as exc:
        App.Console.PrintLog("[HD] ribbon: no lent icon for %s (%s)\n" % (name, exc))
        return None


def _own_icon(name):
    try:
        from hybriddesign.gui import commands, theme
        return theme.qicon(commands.icon_for(name))
    except Exception as exc:
        App.Console.PrintLog("[HD] ribbon: no icon for %s (%s)\n" % (name, exc))
        return None


def button_label(name, action, short_labels=None):
    table = SHORT_LABELS if short_labels is None else short_labels
    short = table.get(name)
    if short:
        return _tr(short)
    if action is not None:
        return action.text().replace("&", "")
    return _info(name).get("menuText", name).replace("&", "")


def button_tooltip(name, action):
    if action is not None:
        tip = action.toolTip() or action.text().replace("&", "")
        key = action.shortcut().toString()
    else:
        info = _info(name)
        tip = info.get("toolTip") or info.get("menuText", name)
        key = info.get("shortcut", "")
    if key and key not in tip:
        tip = "%s (%s)" % (tip, key)
    return tip


def _wanted_state(name, action):
    if action is not None:
        try:
            return bool(action.isEnabled())
        except Exception:
            pass
    cmd = _command(name)
    if cmd is not None:
        try:
            return bool(cmd.isActive())
        except Exception:
            pass
    return False


class _Entry(object):
    def __init__(self, name, button, action, label=None):
        self.name = name
        self.button = button
        self.action = action
        self.label = label
        self.slot = None

    def bind(self):
        button, action, name = self.button, self.action, self.name
        if action is not None:
            button.setIcon(action.icon())
            button.setToolTip(button_tooltip(name, action))
            button.setStatusTip(action.statusTip())
            button.setEnabled(action.isEnabled())

            def sync(*_args):
                try:
                    button.setEnabled(action.isEnabled())
                    if button.icon().cacheKey() != action.icon().cacheKey():
                        button.setIcon(action.icon())
                    if name in LIVE_TEXT and live_label(action) != button.text():
                        button.setText(live_label(action))
                        button.setToolTip(action.toolTip())

                    if action.isCheckable():
                        if not button.isCheckable():
                            button.setCheckable(True)
                        if button.isChecked() != action.isChecked():
                            button.setChecked(action.isChecked())
                except RuntimeError:
                    pass

            self.slot = sync
            sync()
            action.changed.connect(sync)
            action.toggled.connect(sync)
            button.clicked.connect(action.trigger)
        else:
            info = _info(name)
            pixmap = info.get("pixmap")
            lent = _lent_icon(name)
            if lent is not None:
                button.setIcon(lent)
            elif pixmap:
                try:
                    button.setIcon(Gui.getIcon(pixmap))
                except Exception:
                    pass
            button.setToolTip(button_tooltip(name, None))
            button.clicked.connect(lambda checked=False, n=name: Gui.runCommand(n, 0))
        return self

    def unbind(self):
        if self.action is not None and self.slot is not None:
            try:
                self.action.changed.disconnect(self.slot)
            except Exception:
                pass
            try:
                self.button.clicked.disconnect(self.action.trigger)
            except Exception:
                pass
        self.slot = None

    def reconcile(self):
        wanted = _wanted_state(self.name, self.action)
        try:
            if self.button.isEnabled() != wanted:
                self.button.setEnabled(wanted)
                return True
        except RuntimeError:
            return False
        return False


OWN_TOOLBAR_PREFIX = "HD "


def panel_key(tab, caption):
    return "%s/%s" % (tab, caption)


def _point(event):
    position = getattr(event, "position", None)
    return position().toPoint() if position is not None else event.pos()


class _Drags(object):
    def __init__(self, ribbon):
        self.ribbon = ribbon
        self.exec_drag = lambda drag: drag.exec(QtCore.Qt.DropAction.MoveAction)

    @staticmethod
    def payload(mime):
        if mime is None or not mime.hasFormat(MIME_COMMAND):
            return None
        text = bytes(mime.data(MIME_COMMAND)).decode("utf-8", "replace")
        key, _sep, name = text.partition("\n")
        return (key, name) if key and name else None

    def mime_for(self, key, name):
        mime = QtCore.QMimeData()
        mime.setData(MIME_COMMAND, QtCore.QByteArray(("%s\n%s" % (key, name)).encode("utf-8")))
        return mime

    def start(self, source, key, name, pixmap=None):
        drag = QtGui.QDrag(source)
        drag.setMimeData(self.mime_for(key, name))
        if pixmap is not None and not pixmap.isNull():
            drag.setPixmap(pixmap)
        try:
            return self.exec_drag(drag)
        except Exception as exc:
            App.Console.PrintLog("[HD] ribbon: the drag did not run (%s)\n" % exc)
            return None

    def panel_of(self, key):
        return self.ribbon._panel_state.get(key)

    def shown_buttons(self, panel):
        return [panel["entries"][n].button for n in panel["shown"] if n in panel["entries"]]

    def slot_at(self, panel, x):
        for index, button in enumerate(self.shown_buttons(panel)):
            if x < button.geometry().center().x():
                return index
        return len(panel["shown"])

    def show_indicator(self, panel, slot):
        buttons = self.shown_buttons(panel)
        if slot < len(buttons):
            x = buttons[slot].geometry().left() - ROW_SPACING
        elif buttons:
            x = buttons[-1].geometry().right() + 1
        else:
            x = 0
        indicator = panel["indicator"]
        indicator.setGeometry(max(0, x), 0, INDICATOR_WIDTH, panel["content"].height())
        indicator.raise_()
        indicator.show()

    def from_button(self, button, key, name):
        if self.panel_of(key) is None:
            return False
        self.start(button, key, name, button.grab())
        try:
            button.setDown(False)
        except RuntimeError:
            pass
        return True

    def from_menu(self, menu, key, point):
        panel = self.panel_of(key)
        action = menu.actionAt(point) if panel is not None else None
        name = self.ribbon._menu_commands.get(key, {}).get(id(action)) if action is not None else None
        if name is None:
            return False
        icon = action.icon()
        menu.close()
        self.start(panel["content"], key, name,
                   None if icon.isNull() else icon.pixmap(ICON_BIG, ICON_BIG))
        return True

    def _taken(self, key, event, caption):
        panel = self.panel_of(key)
        data = self.payload(event.mimeData())
        if panel is None or data is None or data[0] != key:
            return None, None
        if caption and data[1] in self.ribbon._keyed:
            return None, None
        event.setDropAction(QtCore.Qt.DropAction.MoveAction)
        event.accept()
        return panel, data[1]

    def over_row(self, key, event):
        panel, _name = self._taken(key, event, caption=False)
        if panel is None:
            return False
        self.show_indicator(panel, self.slot_at(panel, _point(event).x()))
        return True

    def over_caption(self, key, event):
        return self._taken(key, event, caption=True)[0] is not None

    def leave(self, key):
        panel = self.panel_of(key)
        if panel is not None:
            panel["indicator"].hide()

    def drop_on_row(self, key, event):
        panel, name = self._taken(key, event, caption=False)
        if panel is None:
            return False
        panel["indicator"].hide()
        if self.ribbon.move_to_row(key, name, self.slot_at(panel, _point(event).x())):
            event.acceptProposedAction()
        return True

    def drop_on_caption(self, key, event):
        panel, name = self._taken(key, event, caption=True)
        if panel is None:
            return False
        panel["indicator"].hide()
        if self.ribbon.move_to_menu(key, name):
            event.acceptProposedAction()
        return True


class _RibbonBody(QtWidgets.QWidget):
    def __init__(self, ribbon):
        self._ribbon = None
        super().__init__()
        self._ribbon = ribbon

    def changeEvent(self, event):
        super().changeEvent(event)
        if self._ribbon is None:
            return
        if event.type() in (QtCore.QEvent.Type.StyleChange, QtCore.QEvent.Type.FontChange):
            try:
                self._ribbon.schedule_refit()
            except Exception as exc:
                App.Console.PrintLog("[HD] ribbon: no refit after a style change (%s)\n" % exc)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        try:
            self._ribbon.replan()
        except Exception as exc:
            App.Console.PrintLog("[HD] ribbon: not re-planned on resize (%s)\n" % exc)


class _CommandButton(QtWidgets.QToolButton):
    def __init__(self, ribbon, key, name):
        super().__init__()
        self._ribbon, self._key, self._name = ribbon, key, name
        self._press = None

    def _far_enough(self, event):
        return (self._press is not None
                and event.buttons() & QtCore.Qt.MouseButton.LeftButton
                and (_point(event) - self._press).manhattanLength()
                >= QtWidgets.QApplication.startDragDistance())

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press = _point(event)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._far_enough(event):
            self._press = None
            if self._ribbon.drags().from_button(self, self._key, self._name):
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._press = None
        super().mouseReleaseEvent(event)


class _PanelRow(QtWidgets.QWidget):
    def __init__(self, ribbon, key):
        super().__init__()
        self._ribbon, self._key = ribbon, key
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        self._ribbon.drags().over_row(self._key, event)

    def dragMoveEvent(self, event):
        self._ribbon.drags().over_row(self._key, event)

    def dragLeaveEvent(self, event):
        self._ribbon.drags().leave(self._key)

    def dropEvent(self, event):
        self._ribbon.drags().drop_on_row(self._key, event)


class _CaptionButton(QtWidgets.QToolButton):
    def __init__(self, ribbon, key):
        super().__init__()
        self._ribbon, self._key = ribbon, key
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        self._ribbon.drags().over_caption(self._key, event)

    def dragMoveEvent(self, event):
        self._ribbon.drags().over_caption(self._key, event)

    def dropEvent(self, event):
        self._ribbon.drags().drop_on_caption(self._key, event)


class _PanelMenu(QtWidgets.QMenu):
    def __init__(self, ribbon, key, parent=None):
        super().__init__(parent)
        self._ribbon, self._key = ribbon, key
        self._press = None

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press = _point(event)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        far_enough = (self._press is not None
                      and event.buttons() & QtCore.Qt.MouseButton.LeftButton
                      and (_point(event) - self._press).manhattanLength()
                      >= QtWidgets.QApplication.startDragDistance())
        if far_enough:
            point, self._press = self._press, None
            if self._ribbon.drags().from_menu(self, self._key, point):
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._press = None
        super().mouseReleaseEvent(event)


def _laid_out_width(widget):
    return max(widget.sizeHint().width(), widget.minimumWidth())


def _our_workbench_is_active():
    try:
        import FreeCADGui as Gui
        return Gui.activeWorkbench().name() == "HybridDesignWorkbench"
    except Exception:
        return False


MENU_STRIP_MAX = 48


class Ribbon(object):
    def __init__(self):
        self.bar = None
        self.body = None
        self.tabs = None
        self.stack = None
        self.layout_table = []
        self.short_labels = None
        self.backup_group = BACKUP_PARAM
        self.entries = []
        self.panels = {}
        self.install_report = {}
        self.layout_param = LAYOUT_PARAM
        self.layout_key = LAYOUT_KEY
        self._tab_entries = {}
        self._pages = {}
        self._contextual = []
        self._menus = []
        self._mw = None
        self._hidden = []
        self._content_h = 0
        self._line_h = 0
        self._tab_h = {}
        self._previous_tab = None
        self._panel_state = {}
        self._tab_panels = {}
        self._menu_commands = {}
        self._widths = {}
        self._size_widths = {}
        self._tab_size = {}
        self._caption_widths = {}
        self._keyed = set()
        self._saved = {}
        self._available = None
        self._planned_width = None
        self._used = {}
        self._dnd = None
        self._refit_pending = False
        self.refits = 0

    def build(self, layout=None, short_labels=None):
        self.dispose()
        self.layout_table = normalise_layout(layout if layout is not None else default_layout())
        self.short_labels = default_short_labels() if short_labels is None else short_labels
        self._report_keymap_violations()
        self._keyed = self._keyed_commands()
        self._saved = self._saved_layout()
        self._panel_state, self._tab_panels, self._menu_commands = {}, {}, {}
        self._dnd = _Drags(self)
        self.body = _RibbonBody(self)
        self.body.setObjectName("hdribbon_body")

        self.body.setMinimumWidth(1)
        column = QtWidgets.QVBoxLayout(self.body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.tabs = QtWidgets.QTabBar()
        self.tabs.setObjectName("hdribbon_tabs")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.stack = QtWidgets.QStackedWidget()
        self.stack.setObjectName("hdribbon_stack")
        self.stack.setMinimumWidth(1)
        self.tabs.currentChanged.connect(self.stack.setCurrentIndex)
        self.stack.currentChanged.connect(self._fit_stack)
        column.addWidget(self.tabs)
        column.addWidget(self.stack)
        self._content_h = 0
        for tab, panels in self.layout_table:
            self._add_tab(tab, panels, contextual=False)
        self.refit(replan=False)
        self._planned_width = None
        self.replan(force=True)
        return self.measure()

    def schedule_refit(self):
        if self._refit_pending or self.body is None:
            return False
        self._refit_pending = True
        QtCore.QTimer.singleShot(0, self._deferred_refit)
        return True

    def _deferred_refit(self):
        self._refit_pending = False
        if self.body is None:
            return
        try:
            self.refit()
        except RuntimeError:
            pass
        except Exception as exc:
            App.Console.PrintLog("[HD] ribbon: refit failed (%s)\n" % exc)

    def refit(self, replan=True):
        for entry in list(self.entries):
            try:
                if entry.label is not None:
                    text = wrap_label(entry.label, QtGui.QFontMetrics(entry.button.font()))
                    if entry.button.text() != text:
                        entry.button.setText(text)
            except RuntimeError:
                continue
        for panel in self._panel_state.values():
            try:
                self._style_caption(panel["caption_button"], panel["panel"])
            except RuntimeError:
                pass
        tallest = 0
        self._size_widths = self._measure_sizes()
        for entry in list(self.entries):
            try:
                hint = entry.button.sizeHint()
            except RuntimeError:
                continue
            tallest = max(tallest, hint.height())
        self._widths = self._size_widths.get(SIZE_LABELS, {})
        self._line_h = self._reference_height(lines=1)
        height = max(tallest, self._line_h)
        self._content_h = height
        self._fit_heights()
        self.refits += 1
        if replan:
            self._planned_width = None
            self.replan(force=True)
        return height

    def _fit_heights(self):
        heights = {}
        for tab, keys in self._tab_panels.items():
            tallest = self._line_h if self.tab_size(tab) == SIZE_LABELS else 0
            for key in keys:
                panel = self._panel_state[key]
                names = panel.get("shown")
                for name in (panel["order"] if names is None else names):
                    entry = panel["entries"].get(name)
                    if entry is None:
                        continue
                    try:
                        tallest = max(tallest, entry.button.sizeHint().height())
                    except RuntimeError:
                        pass
            for key in keys:
                content = self._panel_state[key]["content"]
                try:
                    if content.minimumHeight() != tallest or content.maximumHeight() != tallest:
                        content.setFixedHeight(tallest)
                except RuntimeError:
                    pass
            heights[tab] = tallest
        self._tab_h = heights
        self._fit_stack()
        return heights

    def _fit_stack(self, *_args):
        if self.stack is None:
            return
        try:
            current = self.stack.currentWidget()
            for index in range(self.stack.count()):
                page = self.stack.widget(index)
                policy = page.sizePolicy()
                wanted = (QtWidgets.QSizePolicy.Policy.Preferred if page is current
                          else QtWidgets.QSizePolicy.Policy.Ignored)
                if policy.verticalPolicy() != wanted:
                    policy.setVerticalPolicy(wanted)
                    page.setSizePolicy(policy)
        except RuntimeError:
            pass

    def _reference_height(self, lines=2):
        host = None
        for panel in self._panel_state.values():
            host = panel.get("content")
            if host is not None:
                break
        probe = _CommandButton(self, None, None)
        probe.setObjectName("hdribbon_reference")
        probe.hide()
        try:
            if host is not None:
                probe.setParent(host)
                probe.hide()
            probe.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            probe.setIconSize(QtCore.QSize(ICON_BIG, ICON_BIG))
            probe.setAutoRaise(True)
            blank = QtGui.QPixmap(ICON_BIG, ICON_BIG)
            blank.fill(QtCore.Qt.GlobalColor.transparent)
            probe.setIcon(QtGui.QIcon(blank))
            probe.setText("\n".join(["Xg"] * max(1, lines)))
            return probe.sizeHint().height()
        finally:
            probe.setParent(None)
            probe.deleteLater()

    def _report_keymap_violations(self):
        try:
            from hybriddesign.gui import commands
            accels = commands.accelerators()
        except Exception:
            return []
        bad = check_layout(self.layout_table, accels)
        for name, key, tab, caption in bad:
            if tab is None:
                continue
            App.Console.PrintWarning(
                "[HD] ribbon: %s carries the key '%s' but is only in the %s/%s drop-down; a "
                "drop-down-only command is invisible to the shortcut API\n"
                % (name, key, tab, caption))
        return bad

    def _add_tab(self, tab, panels, contextual, index=None):
        page = QtWidgets.QWidget()
        page.setObjectName("hdribbon_page_" + tab)
        row = QtWidgets.QHBoxLayout(page)
        row.setContentsMargins(3, 0, 3, 0)
        row.setSpacing(0)
        records, entries, keys = [], [], []
        for position, (caption, front, rest) in enumerate(panels):
            if position:
                line = _PanelSeparator()
                line.setObjectName("hdrsep_%s_%d" % (tab, position))
                line.setFixedWidth(SEPARATOR_WIDTH)
                row.addWidget(line)
            names = list(front) + list(rest)
            panel, panel_entries = self._build_panel(tab, caption, names)
            row.addWidget(panel)
            keys.append(panel_key(tab, caption))
            records.append((caption, panel, panel_key(tab, caption)))
            entries.extend(panel_entries)
        row.addStretch(1)
        self._tab_panels[tab] = keys
        self._pages[tab] = page
        self.panels[tab] = records
        self._tab_entries[tab] = entries
        self.entries.extend(entries)
        if index is None:
            self.stack.addWidget(page)
            self.tabs.addTab(tab)
        else:
            self.stack.insertWidget(index, page)
            self.tabs.insertTab(index, tab)
        if contextual:
            self._contextual.append(tab)
        return page

    def _build_panel(self, tab, caption, names):
        key = panel_key(tab, caption)
        panel = QtWidgets.QWidget()
        panel.setObjectName("hdrpanel_%s_%s" % (tab, caption))
        outer = QtWidgets.QVBoxLayout(panel)
        outer.setContentsMargins(5, 1, 5, 1)
        outer.setSpacing(0)
        content = _PanelRow(self, key)
        content.setObjectName("hdrcontent_%s_%s" % (tab, caption))
        if self._content_h:
            content.setFixedHeight(self._content_h)
        row = QtWidgets.QHBoxLayout(content)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(ROW_SPACING)
        metrics = QtGui.QFontMetrics(panel.font())
        entries = []
        for name in names:
            entry = self._big_button(name, metrics, key)
            entry.button.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
            entry.button.customContextMenuRequested.connect(
                lambda point, k=key, n=name, b=entry.button: self._button_menu(k, n, b, point))
            row.addWidget(entry.button, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            entries.append(entry)
        row.addStretch(1)
        indicator = _DropIndicator(content)
        indicator.setObjectName("hdrdrop_%s_%s" % (tab, caption))
        indicator.setFixedWidth(INDICATOR_WIDTH)
        indicator.hide()
        caption_button = self._caption(tab, caption, names, key)
        outer.addWidget(content)
        outer.addWidget(caption_button, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        order, hidden = ribbon_plan.merge_panel(names, self._saved.get(key), self._keyed)
        pinned = ribbon_plan.merge_pinned(order, self._saved.get(key), hidden)
        self._panel_state[key] = {
            "key": key, "tab": tab, "caption": caption, "panel": panel, "content": content,
            "row": row, "caption_button": caption_button, "indicator": indicator,
            "entries": dict((entry.name, entry) for entry in entries),
            "default": list(names), "order": order, "hidden": hidden, "pinned": pinned,
            "kept": ribbon_plan.merge_kept(order, self._saved.get(key)),
            "shown": [],
        }
        return panel, entries

    def _big_button(self, name, metrics, key=None):
        action = _action(name)
        button = _CommandButton(self, key, name) if key else QtWidgets.QToolButton()
        button.setObjectName("hdrbtn_" + name)
        button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        button.setIconSize(QtCore.QSize(ICON_BIG, ICON_BIG))
        button.setAutoRaise(True)
        label = button_label(name, action, self.short_labels)
        button.setText(wrap_label(label, metrics))
        return _Entry(name, button, action, label).bind()

    def _attach_menu(self, button, names, key):
        menu = _PanelMenu(self, key, button)
        menu.setObjectName(button.objectName() + "_menu")
        mapping = {}
        for name in names:
            action = _action(name)
            if action is not None:
                menu.addAction(action)
            else:
                action = menu.addAction(button_label(name, None, self.short_labels))
                lent = _lent_icon(name) if not name.startswith("HD_") else _own_icon(name)
                if lent is not None:
                    action.setIcon(lent)
                action.setToolTip(button_tooltip(name, None))
                action.triggered.connect(lambda checked=False, n=name: Gui.runCommand(n, 0))
            mapping[id(action)] = name
        self._menu_commands[key] = mapping
        self._menus.append(menu)
        button.setMenu(menu)
        button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self._clear_indicator(button, QtGui.QFontMetrics(button.font()))
        return menu

    def _clear_indicator(self, button, metrics):
        widest = max(metrics.horizontalAdvance(line) for line in button.text().split("\n"))
        indicator = self._indicator_width(button)
        button.setMinimumWidth(widest + 2 * indicator + 4)
        return indicator

    def _indicator_width(self, button):
        option = QtWidgets.QStyleOptionToolButton()
        try:
            button.initStyleOption(option)
            rect = button.style().subControlRect(
                QtWidgets.QStyle.ComplexControl.CC_ToolButton, option,
                QtWidgets.QStyle.SubControl.SC_ToolButtonMenu, button)
            whole = option.rect.width()
            if rect.isValid() and 0 < rect.x() < whole:
                width = whole - rect.x()

                if 0 < width <= MENU_STRIP_MAX:
                    return width
        except Exception:
            pass
        try:
            metric = button.style().pixelMetric(
                QtWidgets.QStyle.PixelMetric.PM_MenuButtonIndicator, None, button)
            if metric > 0:
                return metric
        except Exception:
            pass
        return 18

    def _caption(self, tab, caption, names, key):
        button = _CaptionButton(self, key)
        button.setObjectName("hdrcap_%s_%s" % (tab, caption))
        button.setText(caption)
        button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setAutoRaise(True)
        button.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        button.customContextMenuRequested.connect(
            lambda point, b=button: self._panel_menu(b, point))
        button.setFont(self._caption_font(button.font()))
        palette = button.palette()
        for role in (QtGui.QPalette.ColorRole.ButtonText, QtGui.QPalette.ColorRole.WindowText):
            colour = palette.color(role)
            colour.setAlpha(CAPTION_ALPHA)
            palette.setColor(role, colour)
        button.setPalette(palette)
        self._attach_menu(button, names, key)
        return button

    @staticmethod
    def _caption_font(base):
        font = QtGui.QFont(base)
        if font.pointSizeF() > 0:
            font.setPointSizeF(max(6.5, font.pointSizeF() - CAPTION_POINT_DROP))
        elif font.pixelSize() > 0:
            font.setPixelSize(max(9, font.pixelSize() - 2))
        return font

    def _style_caption(self, button, panel):
        font = self._caption_font(panel.font())
        if button.font() != font:
            button.setFont(font)
        if button.menu() is not None:
            self._clear_indicator(button, QtGui.QFontMetrics(button.font()))

    def drags(self):
        return self._dnd

    def _keyed_commands(self):
        try:
            from hybriddesign.gui import commands
            keyed = set(name for name, key in commands.accelerators().items() if key)
            shown = set()
            for tab, _panels in self.layout_table:
                for name in keyed:
                    shown.add(commands.ribbon_button_for(name, tab))
            return shown
        except Exception as exc:
            App.Console.PrintLog("[HD] ribbon: keyed commands unknown (%s)\n" % exc)
            return set()

    def _saved_layout(self):
        try:
            saved = ribbon_plan.loads(App.ParamGet(self.layout_param).GetString(self.layout_key, ""))
        except Exception as exc:
            App.Console.PrintLog("[HD] ribbon: saved layout unreadable (%s)\n" % exc)
            return {}
        out = {}
        for key, value in (saved or {}).items():
            alias = names.panel_key_alias(key)
            if alias != key and alias not in saved:
                App.Console.PrintLog("[HD] ribbon: saved panel %r read as %r\n" % (key, alias))
            out.setdefault(alias, value)
        return out

    def _store_layout(self):
        state = {}
        for key, panel in self._panel_state.items():
            if panel["order"] != panel["default"] or panel["hidden"] or panel["pinned"]:
                state[key] = (panel["order"], panel["hidden"], panel["pinned"], panel["kept"])
            elif panel["kept"]:
                state[key] = ([], [], [], panel["kept"])
        group = App.ParamGet(self.layout_param)
        if state:
            group.SetString(self.layout_key, ribbon_plan.dumps(state))
        else:
            group.RemString(self.layout_key)
        return state

    def available_width(self):
        if self._available:
            return self._available

        for widget in (self.stack, self.body, self.bar):
            width = widget.width() if widget is not None else 0
            if width > 100:
                return width
        try:
            return QtWidgets.QApplication.primaryScreen().availableGeometry().width()
        except Exception:
            return 1280

    def set_available_width(self, width):
        self._available = width
        return self.replan(force=True)

    def floor_width(self):
        return max([self._plan_tab(tab, width=0, size=SIZE_NAMES[-1])[1] for tab in self._tab_panels] or [1])

    def _screen_width(self):
        try:
            screen = self._mw.screen() if self._mw is not None else None
            if screen is None:
                screen = QtWidgets.QApplication.primaryScreen()
            return screen.availableGeometry().width() if screen is not None else None
        except Exception:
            return None

    def _hold_floor(self):
        if self.body is None:
            return 0
        floor = max(1, self.floor_width())
        screen = self._screen_width()
        if screen:
            floor = max(1, min(floor, screen - SCREEN_ALLOWANCE))
        try:
            if self.body.minimumWidth() != floor:
                self.body.setMinimumWidth(floor)
        except RuntimeError:
            return 0
        return floor

    def tab_size(self, tab):
        return self._tab_size.get(tab, SIZE_LABELS)

    def _widths_for(self, size):
        return self._size_widths.get(size) or self._widths

    def _caption_width(self, key, size):
        width = self._caption_widths.get(size, {}).get(key)
        if width is None:
            width = _laid_out_width(self._panel_state[key]["caption_button"])
        return width

    def _caption_text(self, panel, size):
        caption = panel["caption"]
        if size != SIZE_TIGHT or len(caption) <= CAPTION_TIGHT_CHARS + 1:
            return caption
        return caption[:CAPTION_TIGHT_CHARS].rstrip(" /") + "\u2026"

    def _dress_caption(self, panel, size):
        button = panel["caption_button"]
        text = self._caption_text(panel, size)
        if button.text() != text:
            button.setText(text)
            if button.menu() is not None:
                self._clear_indicator(button, QtGui.QFontMetrics(button.font()))
        tip = panel["caption"] if text != panel["caption"] else ""
        if button.toolTip() != tip:
            button.setToolTip(tip)

    def _size_for(self, tab, width):
        for size in SIZE_NAMES:
            if self._plan_tab(tab, width=0, size=size)[1] <= width:
                return size
        return SIZE_NAMES[-1]

    def _measure_sizes(self):
        out = {}
        for size, icon, style in BUTTON_SIZES:
            widths = {}
            for entry in list(self.entries):
                try:
                    self._style_button(entry.button, icon, style)
                    widths[entry.name] = _laid_out_width(entry.button)
                except RuntimeError:
                    continue
            out[size] = widths
            captions = {}
            for key, panel in self._panel_state.items():
                try:
                    self._dress_caption(panel, size)
                    captions[key] = _laid_out_width(panel["caption_button"])
                except RuntimeError:
                    continue
            self._caption_widths[size] = captions
        for tab, entries in self._tab_entries.items():
            self._apply_size(tab, self.tab_size(tab), entries=entries, force=True)
        return out

    @staticmethod
    def _style_button(button, icon, style):
        if button.toolButtonStyle() != style:
            button.setToolButtonStyle(style)
        if button.iconSize() != QtCore.QSize(icon, icon):
            button.setIconSize(QtCore.QSize(icon, icon))

    def _apply_size(self, tab, size, entries=None, force=False):
        if not force and self._tab_size.get(tab) == size:
            return False
        self._tab_size[tab] = size
        icon, style = [(i, st) for s, i, st in BUTTON_SIZES if s == size][0]
        for entry in (self._tab_entries.get(tab, []) if entries is None else entries):
            try:
                self._style_button(entry.button, icon, style)
                tip = button_tooltip(entry.name, entry.action)
                label = (entry.label or "").strip()
                if size != SIZE_LABELS and label and label.lower() not in tip.lower():
                    tip = ("<b>%s</b><br>%s" % (label, tip) if tip.lstrip().startswith("<")
                           else "%s\n%s" % (label, tip))
                if entry.button.toolTip() != tip:
                    entry.button.setToolTip(tip)
            except RuntimeError:
                continue
        for key in self._tab_panels.get(tab, []):
            try:
                self._dress_caption(self._panel_state[key], size)
            except (RuntimeError, KeyError):
                continue
        return True

    def _plan_tab(self, tab, override=None, width=None, size=None):
        rows, forced, kept = [], set(self._keyed), {}
        for key in self._tab_panels.get(tab, []):
            panel = self._panel_state[key]
            order, hidden, pinned = panel["order"], panel["hidden"], panel["pinned"]
            if override is not None and override[0] == key:
                order, hidden, pinned = override[1], override[2], override[3]
            forced.update(pinned)
            kept[key] = panel["kept"]
            rows.append((key, order, hidden, panel.get("fixed", PANEL_FIXED),
                         self._caption_width(key, self.tab_size(tab) if size is None else size)))
        available = self.available_width() if width is None else width
        widths = self._widths_for(self.tab_size(tab) if size is None else size)
        return ribbon_plan.plan(rows, widths, available, keyed=forced,
                                spacing=ROW_SPACING, base=PAGE_MARGINS,
                                kept=kept if any(kept.values()) else None)

    def _keep(self, tab, kept=None):
        for key in self._tab_panels.get(tab, []):
            self._panel_state[key]["kept"] = list((kept or {}).get(key, []))

    def _shown_for(self, key, order, hidden, pinned=()):
        panel = self._panel_state[key]
        shown, _used = self._plan_tab(panel["tab"], override=(key, order, hidden, list(pinned)))
        return shown[key]

    def replan(self, force=False):
        if not self._panel_state:
            return {}
        width = self.available_width()
        if not force and width == self._planned_width:
            return dict(self._used)
        self._planned_width = width
        self._used = {}
        for tab in self._tab_panels:
            self._apply_size(tab, self._size_for(tab, width))

            for _pass in range(2):
                before = [self._panel_state[k].get("fixed") for k in self._tab_panels[tab]]
                shown, used = self._plan_tab(tab)
                for key, names in shown.items():
                    self._apply_panel(self._panel_state[key], names)
                self._used[tab] = used
                if before == [self._panel_state[k].get("fixed") for k in self._tab_panels[tab]]:
                    break
        self._fit_heights()
        self._hold_floor()
        return dict(self._used)

    def _apply_panel(self, panel, shown):
        wanted = set(shown)
        row = panel["row"]
        for position, name in enumerate(panel["order"]):
            entry = panel["entries"].get(name)
            if entry is None:
                continue
            button = entry.button
            try:
                if row.indexOf(button) != position:
                    row.removeWidget(button)
                    row.insertWidget(position, button, 0, QtCore.Qt.AlignmentFlag.AlignTop)
                button.setVisible(name in wanted)
            except RuntimeError:
                pass

        try:
            row.invalidate()
            panel["content"].updateGeometry()
            panel["panel"].updateGeometry()
            panel["panel"].layout().activate()
            content = ribbon_plan.panel_width(shown, self._widths_for(self.tab_size(panel["tab"])), 0,
                                              _laid_out_width(panel["caption_button"]), ROW_SPACING)

            panel["fixed"] = max(PANEL_FIXED,
                                 panel["panel"].sizeHint().width() + SEPARATOR_WIDTH - content)
        except RuntimeError:
            pass
        panel["shown"] = list(shown)

    def panel_keys(self, tab=None):
        if tab is None:
            return [key for keys in self._tab_panels.values() for key in keys]
        return list(self._tab_panels.get(tab, []))

    def panel_state(self, tab, caption=None):
        key = tab if caption is None else panel_key(tab, caption)
        panel = self._panel_state[key]
        return list(panel["order"]), list(panel["hidden"]), list(panel["shown"])

    def move_to_menu(self, key, name):
        panel = self._panel_state.get(key)
        if panel is None or name not in panel["entries"]:
            return False
        try:
            order, hidden = ribbon_plan.to_menu(panel["order"], panel["hidden"], name, self._keyed)
        except ValueError as exc:
            App.Console.PrintMessage("[HD] %s\n" % exc)
            return False
        panel["order"], panel["hidden"] = order, hidden
        panel["pinned"] = [n for n in panel["pinned"] if n != name]
        self._keep(panel["tab"])
        self._store_layout()
        self.replan(force=True)
        return True

    def move_to_row(self, key, name, slot):
        panel = self._panel_state.get(key)
        if panel is None or name not in panel["entries"]:
            return False
        position = ribbon_plan.position_for_drop(panel["order"], panel["shown"], slot, name)
        order, hidden = ribbon_plan.to_row(panel["order"], panel["hidden"], name, position)
        if name in panel["shown"]:
            if order != panel["order"]:
                self._keep(panel["tab"], {k: self._panel_state[k]["shown"] for k in self._tab_panels[panel["tab"]]})
                panel["order"], panel["hidden"] = order, hidden
                self._store_layout()
                self.replan(force=True)
            return True
        self._keep(panel["tab"])
        pinned = [n for n in panel["pinned"] if n != name]
        order, hidden = ribbon_plan.pull_into_view(
            order, hidden, name, lambda o, h: self._shown_for(key, o, h, pinned), self._keyed)
        if name not in self._shown_for(key, order, hidden, pinned):
            pinned.append(name)
        panel["order"], panel["hidden"], panel["pinned"] = order, hidden, pinned
        self._store_layout()
        self.replan(force=True)
        return True

    def reset_layout(self):
        try:
            App.ParamGet(self.layout_param).RemString(self.layout_key)
        except Exception:
            pass
        self._saved = {}
        for panel in self._panel_state.values():
            panel["order"], panel["hidden"] = ribbon_plan.merge_panel(
                panel["default"], None, self._keyed)
            panel["pinned"] = []
            panel["kept"] = []
        self.replan(force=True)
        return True

    def command_menu(self, key, name):
        menu = QtWidgets.QMenu()
        away = menu.addAction(_tr(MOVE_TO_MENU))
        away.setEnabled(name not in self._keyed)
        if name in self._keyed:
            away.setToolTip(_tr(KEEPS_ITS_BUTTON))
        away.triggered.connect(lambda checked=False: self.move_to_menu(key, name))
        menu.addSeparator()
        reset = menu.addAction(_tr(RESET_RIBBON))
        reset.triggered.connect(lambda checked=False: self.reset_layout())
        return menu

    def _button_menu(self, key, name, button, point):
        menu = self.command_menu(key, name)
        menu.exec(button.mapToGlobal(point))
        menu.deleteLater()

    def _panel_menu(self, button, point):
        menu = QtWidgets.QMenu()
        reset = menu.addAction(_tr(RESET_RIBBON))
        reset.triggered.connect(lambda checked=False: self.reset_layout())
        menu.exec(button.mapToGlobal(point))
        menu.deleteLater()

    def install(self, mainwindow=None, hide=None, layout=None, short_labels=None,
                backup_group=None):
        self._mw = mainwindow or Gui.getMainWindow()
        if backup_group:
            self.backup_group = backup_group
        if self.bar is not None:
            unchanged = ((layout is None or normalise_layout(layout) == self.layout_table)
                         and (short_labels is None or short_labels == self.short_labels))
            if unchanged:
                return self
            self._remove_bar()
        if self.body is None or layout is not None or short_labels is not None:
            self.build(layout, short_labels)
        if hide is None:
            hide = self._hd_toolbar_names()
        keys = self._snapshot(hide)
        self._hidden = []
        hidden_now = []
        for toolbar in self._toolbars():
            if toolbar.objectName() not in hide:
                continue
            if toolbar.isVisible():
                toolbar.hide()
                hidden_now.append(toolbar.objectName())

            self._hidden.append(toolbar.objectName())
            self._watch(toolbar)
        self.bar = QtWidgets.QToolBar("HD Ribbon")
        self.bar.setObjectName(OBJECT_NAME)
        self.bar.setMovable(False)
        self.bar.setFloatable(False)
        self.bar.setAllowedAreas(QtCore.Qt.ToolBarArea.TopToolBarArea)
        self.bar.setContentsMargins(0, 0, 0, 0)
        self.bar.addWidget(self.body)
        self._mw.addToolBarBreak(QtCore.Qt.ToolBarArea.TopToolBarArea)
        self._mw.addToolBar(QtCore.Qt.ToolBarArea.TopToolBarArea, self.bar)
        self.bar.show()

        self.refit()

        self.bar.toggleViewAction().triggered.connect(self._ticked)
        if self.user_hid():
            self.bar.hide()
        self._hand_mode_to(self.user_hid())
        self.install_report = {"hidden": hidden_now, "keeping_hidden": list(self._hidden),
                               "buttons": len(self.entries), "backed_up_keys": keys,
                               "bar_h": self.bar.height()}
        return self

    def _hd_toolbar_names(self):
        try:
            from hybriddesign.gui import commands
            return [title for title, _names in commands.TOOLBARS]
        except Exception:
            return []

    def _toolbars(self):
        return [t for t in self._mw.findChildren(QtWidgets.QToolBar)
                if t.parent() is self._mw and t.objectName()]

    def _visible_toolbars(self):
        return sorted(t.objectName() for t in self._toolbars() if t.isVisible())

    def _sketch_only_now(self):
        try:
            from hybriddesign.gui import sketchmode
            if sketchmode.editing_sketch() is not None:
                return ()
            return tuple(sketchmode.SKETCH_TOOLBARS)
        except Exception:
            return ()

    def _snapshot(self, hide=()):
        group = App.ParamGet(self.backup_group)
        if group.GetBool(TAKEN_KEY, False):
            return 0
        source = App.ParamGet(TB_PARAM)
        keys = list(source.GetBools())
        for key in keys:
            group.SetBool(key, source.GetBool(key, True))
        sketch_only = self._sketch_only_now()
        group.SetString(VISIBLE_KEY, VISIBLE_SEP.join(
            name for name in self._visible_toolbars() if name not in sketch_only))
        group.SetString(HIDING_KEY, VISIBLE_SEP.join(hide))
        group.SetBool(TAKEN_KEY, True)
        return len(keys)

    def uninstall(self):
        report = {"disconnected": 0, "params_restored": 0, "reshown": [],
                  "buttons": len(self.entries)}
        for entry in self.entries:
            if entry.slot is not None:
                entry.unbind()
                report["disconnected"] += 1
        self._remove_bar()

        self.dispose()
        report.update(self._restore())
        return report

    def _remove_bar(self):
        if self.body is not None:
            try:
                self.body.setParent(None)
            except Exception:
                self.body = None
        if self.bar is not None:
            try:
                if self._mw is not None:
                    self._mw.removeToolBar(self.bar)
                self.bar.setParent(None)
                self.bar.deleteLater()
            except Exception as exc:
                App.Console.PrintLog("[HD] ribbon: toolbar not removed: %s\n" % exc)
        self.bar = None

    def _restore(self):
        group = App.ParamGet(self.backup_group)
        scope = None
        if HIDING_KEY in group.GetStrings():
            scope = set(n for n in group.GetString(HIDING_KEY, "").split(VISIBLE_SEP) if n)
        keys = [k for k in group.GetBools() if k != TAKEN_KEY and (scope is None or k in scope)]
        target = App.ParamGet(TB_PARAM)
        for key in keys:
            target.SetBool(key, group.GetBool(key, True))
        visible = [n for n in group.GetString(VISIBLE_KEY, "").split(VISIBLE_SEP) if n]
        reshown = []
        ours_active = _our_workbench_is_active()

        sketch_only = self._sketch_only_now()
        if self._mw is not None:
            for toolbar in self._toolbars():
                name = toolbar.objectName()
                if name not in visible or toolbar.isVisible() or name in sketch_only:
                    continue
                if scope is not None and name not in scope:
                    continue

                if name.startswith(OWN_TOOLBAR_PREFIX) and not ours_active:
                    continue
                toolbar.show()
                reshown.append(name)
        if ours_active and sketch_only:
            self._hold_hidden(sketch_only)
        self._drop_backup(group)
        self._hidden = []
        return {"params_restored": len(keys), "reshown": reshown}

    def _hold_hidden(self, names, window_ms=2000):
        held = []

        def hide_later(toolbar):
            def hide():
                try:
                    if toolbar.objectName() in self._sketch_only_now():
                        toolbar.hide()
                except RuntimeError:
                    pass
            QtCore.QTimer.singleShot(0, hide)

        for toolbar in self._toolbars():
            if toolbar.objectName() not in names:
                continue

            def on_visibility(visible, toolbar=toolbar):
                if visible:
                    hide_later(toolbar)
            toolbar.visibilityChanged.connect(on_visibility)
            held.append((toolbar, on_visibility))

        def release():
            for toolbar, slot in held:
                try:
                    toolbar.visibilityChanged.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
        QtCore.QTimer.singleShot(window_ms, release)
        return len(held)

    def _drop_backup(self, group=None):
        group = group or App.ParamGet(self.backup_group)
        for key in list(group.GetBools()):
            group.RemBool(key)
        for key in list(group.GetStrings()):
            group.RemString(key)
        if "/" in self.backup_group:
            parent, leaf = self.backup_group.rsplit("/", 1)
            try:
                App.ParamGet(parent).RemGroup(leaf)
            except Exception:
                pass

    def _watch(self, toolbar):
        name = toolbar.objectName()
        if toolbar.property("hdWatched"):
            return
        toolbar.setProperty("hdWatched", True)

        def shown(visible):
            if visible and self.bar is not None and self.bar.isVisible() and name in self._hidden:
                QtCore.QTimer.singleShot(0, self.enforce_hidden)

        def ticked(on):
            if on and name in self._hidden:
                self._hidden.remove(name)
        toolbar.visibilityChanged.connect(shown)
        toolbar.toggleViewAction().triggered.connect(ticked)

    def enforce_hidden(self):
        again = []
        if self._mw is None:
            return again
        for toolbar in self._toolbars():
            if toolbar.objectName() in self._hidden and toolbar.isVisible():
                toolbar.hide()
                again.append(toolbar.objectName())
        return again

    def hidden_toolbars(self):
        return list(self._hidden)

    def user_hid(self):
        return App.ParamGet(self.layout_param).GetBool(HIDDEN_KEY, False)

    def _ticked(self, checked):
        group = App.ParamGet(self.layout_param)
        if checked:
            group.RemBool(HIDDEN_KEY)
            self.enforce_hidden()
        else:
            group.SetBool(HIDDEN_KEY, True)
        if not self._hand_mode_to(not checked) and not checked:
            sketch_only = self._sketch_only_now()
            for toolbar in self._toolbars():
                if toolbar.objectName() in self._hidden and toolbar.objectName() not in sketch_only:
                    toolbar.show()

    def _hand_mode_to(self, hidden):
        try:
            from hybriddesign.gui import sketchmode
            sketchmode.ribbon_hidden(hidden)
            watcher = sketchmode._watcher
            return watcher is not None and watcher.timer.isActive()
        except Exception as exc:
            App.Console.PrintLog("[HD] ribbon: the sketch mode was not told (%s)\n" % exc)
            return False

    def set_tab(self, name):
        if self.tabs is None:
            return False
        for index in range(self.tabs.count()):
            if self.tabs.tabText(index) == name:
                if self.tabs.currentIndex() != index:
                    self._previous_tab = self.tabs.tabText(self.tabs.currentIndex())
                self.tabs.setCurrentIndex(index)
                return True
        return False

    def current_tab(self):
        if self.tabs is None or self.tabs.currentIndex() < 0:
            return None
        return self.tabs.tabText(self.tabs.currentIndex())

    def tab_names(self):
        if self.tabs is None:
            return []
        return [self.tabs.tabText(i) for i in range(self.tabs.count())]

    def previous_tab(self):
        return self._previous_tab

    def refresh(self):
        return sum(1 for entry in self.entries if entry.reconcile())

    def add_contextual_tab(self, name, panels, activate=True):
        if self.tabs is None or name in self._pages:
            return False
        rows = normalise_layout([(name, panels)])
        if not rows:
            return False
        self._add_tab(name, rows[0][1], contextual=True)
        self.refit()
        if activate:
            self.set_tab(name)
        return True

    def remove_contextual_tab(self, name, restore_previous=True):
        if name not in self._contextual or self.tabs is None:
            return False
        for index in range(self.tabs.count()):
            if self.tabs.tabText(index) == name:
                self.tabs.removeTab(index)
                break
        page = self._pages.pop(name, None)
        self._tab_size.pop(name, None)
        for entry in self._tab_entries.pop(name, []):
            entry.unbind()
            try:
                self.entries.remove(entry)
            except ValueError:
                pass
        if page is not None:
            self.stack.removeWidget(page)
            page.setParent(None)
            page.deleteLater()
        self.panels.pop(name, None)
        for key in self._tab_panels.pop(name, []):
            self._panel_state.pop(key, None)
            self._menu_commands.pop(key, None)
        self._contextual.remove(name)
        if restore_previous and self._previous_tab:
            self.set_tab(self._previous_tab)
        return True

    def contextual_tabs(self):
        return list(self._contextual)

    def measure(self):
        out = {"buttons": len(self.entries),
               "mirrored": sum(1 for e in self.entries if e.action is not None),
               "content_h": self._content_h,
               "tabs_h": self.tabs.sizeHint().height() if self.tabs is not None else 0,
               "stack_h": self.stack.sizeHint().height() if self.stack is not None else 0,
               "bar_h": self.bar.height() if self.bar is not None else 0,
               "tabs": {}}
        out["ribbon_h"] = out["tabs_h"] + out["stack_h"]
        out["available"] = self.available_width()
        for tab, records in self.panels.items():
            width, total, shown_n, in_menu, panels = PAGE_MARGINS, 0, 0, 0, []
            for caption, panel, key in records:
                state = self._panel_state.get(key, {})
                order = list(state.get("order", []))
                shown = list(state.get("shown", []))
                if panel.layout() is not None:
                    panel.layout().activate()
                hint = panel.sizeHint()
                panels.append({"panel": caption, "w": hint.width(), "h": hint.height(),
                               "cmds": len(order), "promoted": len(shown),
                               "in_menu": len(order) - len(shown),
                               "hidden": len(state.get("hidden", []))})
                width += hint.width() + SEPARATOR_WIDTH
                total += len(order)
                shown_n += len(shown)
                in_menu += len(order) - len(shown)
            out["tabs"][tab] = {"width_px": width, "cmds": total, "promoted": shown_n,
                                "size": self.tab_size(tab),
                                "in_dropdowns": in_menu, "panels": panels,
                                "panel_h": max([p["h"] for p in panels] or [0]),
                                "planned_px": self._used.get(tab, 0),
                                "fits": width <= out["available"]}
        return out

    def dispose(self):
        for entry in self.entries:
            entry.unbind()
        self.entries = []
        self._tab_entries = {}
        self._pages = {}
        self._contextual = []
        self._menus = []
        self.panels = {}
        self._panel_state = {}
        self._tab_panels = {}
        self._menu_commands = {}
        self._widths = {}
        self._size_widths = {}
        self._tab_size = {}
        self._caption_widths = {}
        self._planned_width = None
        self._used = {}
        self._dnd = None
        self._remove_bar()
        if self.body is not None:
            try:
                self.body.setParent(None)
                self.body.deleteLater()
            except Exception:
                pass
        self.body = None
        self.tabs = None
        self.stack = None


_ribbon = None


def ribbon():
    global _ribbon
    if _ribbon is None:
        _ribbon = Ribbon()
    return _ribbon


def build(layout=None, short_labels=None):
    return ribbon().build(layout, short_labels)


def install(mainwindow=None, hide=None, layout=None, short_labels=None, backup_group=None):
    return ribbon().install(mainwindow, hide, layout, short_labels, backup_group)


def uninstall():
    if _ribbon is None:
        return {"disconnected": 0, "params_restored": 0, "reshown": []}
    return _ribbon.uninstall()


def set_tab(name):
    return ribbon().set_tab(name)


def current_tab():
    if _ribbon is None:
        return None
    return _ribbon.current_tab()


def refresh():
    return ribbon().refresh()


def add_contextual_tab(name, panels, activate=True):
    return ribbon().add_contextual_tab(name, panels, activate)


def remove_contextual_tab(name, restore_previous=True):
    if _ribbon is None:
        return False
    return _ribbon.remove_contextual_tab(name, restore_previous)


def enforce_hidden():
    if _ribbon is None:
        return []
    return _ribbon.enforce_hidden()


def installed():
    return _ribbon is not None and _ribbon.bar is not None


def pending_backup(backup_group=None):
    group = backup_group or (_ribbon.backup_group if _ribbon is not None else BACKUP_PARAM)
    return App.ParamGet(group).GetBool(TAKEN_KEY, False)


def recover(mainwindow=None, backup_group=None):
    instance = ribbon()
    if backup_group:
        instance.backup_group = backup_group
    if not pending_backup(instance.backup_group):
        return None
    instance._mw = mainwindow or Gui.getMainWindow()
    return instance._restore()


def replan(force=False):
    return ribbon().replan(force)


def set_available_width(width):
    return ribbon().set_available_width(width)


def panel_state(tab, caption=None):
    return ribbon().panel_state(tab, caption)


def move_to_row(key, name, slot):
    return ribbon().move_to_row(key, name, slot)


def move_to_menu(key, name):
    return ribbon().move_to_menu(key, name)


def reset_layout():
    return ribbon().reset_layout()
