# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Our icons follow the theme: under a dark stylesheet the house ink turns light."""
from hybriddesign.gui import qtclass, static_objects
import os
import re
import sys

import FreeCAD as App

MAIN_WINDOW = "User parameter:BaseApp/Preferences/MainWindow"
WATCHED = ("StyleSheet", "Theme")
INK = "#37474F"
DARK_INK = "#CFD8DC"
DISABLED_INK = "#8E9396"
DISABLED_PLANE = "#171C1F"
DISABLED_MIX = 0.15
LIGHT_DISABLED_PLANE = "#DEE2E6"
LIGHT_DISABLED_MIX = 0.35
LIGHT_DESATURATE = 0.80
LIGHT_DISABLED_COLOUR_MIX = 0.10
WORKBENCH = "HybridDesignWorkbench"
ICON_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "Resources", "icons")


SEGMENT_PROPERTY = "hdSegment"


SEGMENT_POSITION = "hdSegmentPos"


MATERIAL_SHEET_PREFIX = "HybridDesign_"
POPUP_CLASSES = ("QComboBoxPrivateContainer", "QTipLabel")
PANE_CLASSES = ("Gui::TreeDockWidget", "Gui::DockWnd::PropertyDockView", "Gui::TaskView::TaskView")
PREFERENCES_DIALOG = "Gui::Dialog::DlgPreferencesImp"
PILL_PROPERTY = "hdPill"
PILL_PAINTER_NAME = "hdPillPainter"


SELECTION_PILL = {"light": ("#D0E7F3", "#081E27"), "dark": ("#21353E", "#D8EEFA")}


NAVIGATION_DRAWER = {"light": ("#FFFFFF", "#ECEDED"), "dark": ("#0A0F11", "#1B2022")}

LINK_COLOUR = {"light": "#004357", "dark": "#8AD0EF"}


WARNING_INK = {"light": "#6B2C00", "dark": "#FFB692"}


CHECK_TICK = {"light": "#FFFFFF", "dark": "#001F2A"}
CHECK_TICK_NAME = "hdCheckTick"
TREE_PILL_SHEET = (
    "Gui--TreeWidget, QTreeView#DocumentTreeItems {"
    " selection-background-color: transparent; selection-color: %(label)s; }"
    " Gui--TreeWidget::item:selected, Gui--TreeWidget::item:selected:hover,"
    " Gui--TreeWidget::item:selected:!active, QTreeView#DocumentTreeItems::item:selected,"
    " QTreeView#DocumentTreeItems::item:selected:hover, QTreeView#DocumentTreeItems::item:selected:!active {"
    " background-color: transparent; color: %(label)s; }")
PREFERENCES_MARK = "/* HybridDesign Material: navigation drawer */"
PREFERENCES_SHEET = (
    "#sidebar { background-color: %(drawer)s; }"
    " #groupsTreeView::item:hover, #groupsTreeView::item:selected, #groupsTreeView::item:selected:hover,"
    " #groupsTreeView::item:selected:!active { background-color: transparent; }"
    " #groupsTreeView::item:selected, #groupsTreeView::item:selected:!active { color: %(label)s; }")
SEGMENT_FILL_MIX = 0.18
SEGMENT_EDGE_MIX = 0.55
SEGMENT_INK_FLOOR = 7.2
SEGMENT_FILL_STEP = 1.12
SEGMENT_LIFT = 1.15
_INK_RE = re.compile(re.escape(INK), re.I)

_COLOUR_RE = re.compile(r"(?<!\()#[0-9A-Fa-f]{6}(?![0-9A-Za-z_-])")

_observer = None
_pending = False
_applied = None
_selector_observer = None
_selector_pending = False
_selector_applied = None


def _rgb(colour):
    return [int(colour[i:i + 2], 16) for i in (1, 3, 5)]


def mix(a, b, t):
    return "#%02X%02X%02X" % tuple(int(round(x + (y - x) * t)) for x, y in zip(_rgb(a), _rgb(b)))


def _luminance(colour):
    rgb = [c / 255.0 for c in _rgb(colour)]
    rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def grey_of(colour):
    lum = _luminance(colour)
    value = lum * 12.92 if lum <= 0.0031308 else 1.055 * lum ** (1 / 2.4) - 0.055
    return "#%02X%02X%02X" % ((int(round(value * 255)),) * 3)


LIGHT_DISABLED_INK = mix(INK, LIGHT_DISABLED_PLANE, LIGHT_DISABLED_MIX)
_INKS = (INK.upper(), DARK_INK.upper())


def disabled_colour(colour):
    if colour.upper() in _INKS:
        return DISABLED_INK
    return mix(grey_of(colour), DISABLED_PLANE, DISABLED_MIX)


def light_disabled_colour(colour):
    if colour.upper() in _INKS:
        return LIGHT_DISABLED_INK
    return mix(mix(colour, grey_of(colour), LIGHT_DESATURATE), LIGHT_DISABLED_PLANE, LIGHT_DISABLED_COLOUR_MIX)


def dark_by_name(name):
    low = (name or "").lower()
    dark, light = "dark" in low, "light" in low
    if dark != light:
        return dark
    return None


def _palette_is_dark():
    if not App.GuiUp:
        return False
    try:
        from PySide import QtGui, QtWidgets
        probe = QtWidgets.QWidget()
        probe.ensurePolished()
        return probe.palette().color(QtGui.QPalette.ColorRole.Window).lightness() < 128
    except Exception:
        return False


def _brush_colour(brush):
    from PySide import QtCore, QtGui
    if brush.style() == QtCore.Qt.BrushStyle.NoBrush:
        return None
    gradient = brush.gradient()
    if gradient is None or not gradient.stops():
        return QtGui.QColor(brush.color())
    stops = sorted(gradient.stops(), key=lambda s: s[0])
    below = [s for s in stops if s[0] <= 0.5] or stops[:1]
    above = [s for s in stops if s[0] >= 0.5] or stops[-1:]
    (p0, c0), (p1, c1) = below[-1], above[0]
    t = 0.0 if p1 == p0 else (0.5 - p0) / (p1 - p0)
    return QtGui.QColor(*[int(round(a + (b - a) * t)) for a, b in (
        (c0.red(), c1.red()), (c0.green(), c1.green()), (c0.blue(), c1.blue()))])


def painted_colour(widget):
    from PySide import QtGui, QtWidgets
    app = QtWidgets.QApplication.instance()
    default = app.palette().color(QtGui.QPalette.ColorRole.Window) if app is not None else None
    current = widget
    while current is not None:
        try:
            colour = _brush_colour(current.palette().brush(current.backgroundRole()))
        except RuntimeError:
            break
        if colour is not None and colour.alpha() > 0 and (default is None or colour.rgb() != default.rgb()):
            return "#%02X%02X%02X" % (colour.red(), colour.green(), colour.blue())
        current = current.parentWidget()
    if default is None:
        return "#FFFFFF"
    return "#%02X%02X%02X" % (default.red(), default.green(), default.blue())


def missing_sheet():
    if not App.GuiUp:
        return ""
    name = App.ParamGet(MAIN_WINDOW).GetString("StyleSheet", "") or ""
    if not name:
        return ""
    try:
        from PySide import QtCore
        if QtCore.QFile.exists(name) or QtCore.QFile.exists("qss:" + name):
            return ""
    except Exception:
        return ""
    return name


_missing_said = set()


def missing_sheet_warning():
    name = missing_sheet()
    if not name or not os.path.basename(name).startswith(MATERIAL_SHEET_PREFIX) or name in _missing_said:
        return ""
    _missing_said.add(name)
    try:
        from PySide import QtCore
        folders = [str(p) for p in QtCore.QDir.searchPaths("qss")]
    except Exception:
        folders = []
    line = ("[HD] the theme names the style sheet %s, but FreeCAD cannot open it: it is in none of its style "
            "sheet folders (%s), so no sheet is applied and the window keeps Qt's own %s palette; HybridDesign "
            "follows that palette. FreeCAD registers the HybridDesign themes only from a module folder it can "
            "read (the user's Mod folder or the -M path)\n"
            % (name, "; ".join(folders) or "none", "dark" if _palette_is_dark() else "light"))
    App.Console.PrintWarning(line)
    return line


def is_dark():
    if missing_sheet():
        return _palette_is_dark()
    grp = App.ParamGet(MAIN_WINDOW)
    for key in WATCHED:
        verdict = dark_by_name(grp.GetString(key, ""))
        if verdict is not None:
            return verdict
    return _palette_is_dark()


def cache_dir():
    return os.path.join(App.getUserCachePath(), "HybridDesign", "icons-dark")


def disabled_cache_dir():
    return os.path.join(App.getUserCachePath(), "HybridDesign", "icons-dark-disabled")


def light_disabled_cache_dir():
    return os.path.join(App.getUserCachePath(), "HybridDesign", "icons-light-disabled")


def recolour(text):
    return _INK_RE.sub(DARK_INK, text)


def recolour_disabled(text):
    return _COLOUR_RE.sub(lambda m: disabled_colour(m.group(0)), text)


def recolour_light_disabled(text):
    return _COLOUR_RE.sub(lambda m: light_disabled_colour(m.group(0)), text)


def _stale(source, target):
    if not os.path.isfile(target):
        return True
    made = os.path.getmtime(target)

    return os.path.getmtime(source) > made or os.path.getmtime(os.path.abspath(__file__)) > made


def _same_file(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _copy(path, directory, pattern, transform, what):
    try:
        if not path.lower().endswith(".svg") or not os.path.isfile(path):
            return path
        target = os.path.join(directory, os.path.basename(path))
        if _same_file(target, path):
            return path
        if not _stale(path, target):
            return target
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if "<svg" not in text or not pattern.search(text):
            return path
        os.makedirs(os.path.dirname(target), exist_ok=True)
        temp = target + ".tmp"
        with open(temp, "w", encoding="utf-8", newline="") as f:
            f.write(transform(text))
        os.replace(temp, target)
        return target
    except Exception as exc:
        App.Console.PrintLog("[HD] %s icon for %s not made (%s)\n" % (what, path, exc))
        return path


def dark_copy(path, directory=None):
    return _copy(path, directory or cache_dir(), _INK_RE, recolour, "dark")


def disabled_copy(path, directory=None):
    return _copy(path, directory or disabled_cache_dir(), _COLOUR_RE, recolour_disabled, "disabled")


def light_disabled_copy(path, directory=None):
    return _copy(path, directory or light_disabled_cache_dir(), _COLOUR_RE, recolour_light_disabled,
                 "light disabled")


def icon_path(path, dark=None):
    if not path:
        return path
    if dark is None:
        dark = is_dark()
    return dark_copy(path) if dark else path


_memory_icons = {}


def _stamp(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def _in_memory(normal, disabled=None):
    from PySide import QtCore, QtGui
    key = (normal, disabled, _stamp(normal), _stamp(disabled) if disabled else None)
    known = _memory_icons.get(key)
    if known is not None:
        return known
    complete = key[2] is not None and (disabled is None or key[3] is not None)
    stored = _stored_icon(key) if complete else None
    if stored is not None:
        _memory_icons[key] = stored
        return stored
    if disabled is None:
        icon = QtGui.QIcon(normal)
    else:
        icon = QtGui.QIcon()
        size = QtCore.QSize()

        for state in (QtGui.QIcon.State.Off, QtGui.QIcon.State.On):
            icon.addFile(normal, size, QtGui.QIcon.Mode.Normal, state)
            icon.addFile(disabled, size, QtGui.QIcon.Mode.Disabled, state)
    try:
        data = QtCore.QByteArray()
        writer = QtCore.QDataStream(data, QtCore.QIODevice.OpenModeFlag.WriteOnly)
        writer << icon
        loaded = QtGui.QIcon()
        reader = QtCore.QDataStream(data, QtCore.QIODevice.OpenModeFlag.ReadOnly)
        reader >> loaded
        if loaded.isNull():
            raise ValueError("the icon read back is empty")
        icon = loaded
    except Exception as exc:
        App.Console.PrintLog("[HD] icon %s stays on its file (%s)\n" % (normal, exc))
        return icon
    if complete:
        _memory_icons[key] = icon
        _store_icon(key, data)
    return icon


def icon_store_dir():
    return os.path.join(App.getUserCachePath(), "HybridDesign", "icons-qicon")


def _store_digest(key):
    import hashlib
    from PySide import QtCore
    h = hashlib.sha1()
    for path in key[:2]:
        if path:
            with open(path, "rb") as f:
                data = f.read()
            h.update(b"%d:" % len(data))
            h.update(data)
        else:
            h.update(b"-:")
    h.update(("|%s|%d" % (QtCore.qVersion(), int(QtCore.QDataStream().version()))).encode("ascii"))
    return h.hexdigest()


def _store_path(key, digest=None):
    return os.path.join(icon_store_dir(), (digest or _store_digest(key)) + ".qicon")


def _stored_icon(key):
    try:
        digest = _store_digest(key)
        path = _store_path(key, digest)
        if not os.path.isfile(path):
            return None
        from PySide import QtCore, QtGui
        with open(path, "rb") as f:
            blob = f.read()
        head, sep, body = blob.partition(b"\n")
        if not sep or head != digest.encode("ascii") or not body:
            return None
        icon = QtGui.QIcon()
        data = QtCore.QByteArray(body)
        reader = QtCore.QDataStream(data, QtCore.QIODevice.OpenModeFlag.ReadOnly)
        reader >> icon
        if icon.isNull() or reader.status() != QtCore.QDataStream.Status.Ok or not reader.atEnd():
            return None
        return icon
    except Exception as exc:
        App.Console.PrintLog("[HD] stored icon for %s not used (%s)\n" % (key[0], exc))
        return None


def _store_icon(key, data):
    temp = None
    try:
        digest = _store_digest(key)
        path = _store_path(key, digest)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temp = "%s.%d.tmp" % (path, os.getpid())
        with open(temp, "wb") as f:
            f.write(digest.encode("ascii") + b"\n" + bytes(data))
        os.replace(temp, path)
    except Exception as exc:
        App.Console.PrintLog("[HD] icon for %s not stored (%s)\n" % (key[0], exc))
        if temp:
            try:
                os.remove(temp)
            except OSError:
                pass


def qicon(path, dark=None):
    from PySide import QtGui
    if not path:
        return QtGui.QIcon()
    if dark is None:
        dark = is_dark()
    if dark:
        normal = dark_copy(path)
        disabled = disabled_copy(path)
        if _same_file(disabled, path) and not _same_file(normal, path):
            disabled = disabled_copy(normal)
    else:
        normal = path
        disabled = light_disabled_copy(path)
    if _same_file(disabled, normal):
        return _in_memory(normal)
    return _in_memory(normal, disabled)


def _furthest(start, end, ok, limit=1.0):
    if ok(mix(start, end, limit)):
        return limit
    if not ok(start):
        return 0.0
    low, high = 0.0, limit
    for _step in range(24):
        middle = (low + high) / 2.0
        if ok(mix(start, end, middle)):
            low = middle
        else:
            high = middle
    return low


def segment_colours(plane, text, highlight=None, ink=None):
    dark_plane = _luminance(plane) < 0.18
    if contrast(text, plane) < 4.5:
        text = "#FFFFFF" if dark_plane else "#000000"
    if ink is None:
        ink = DARK_INK if dark_plane else INK
    toward = _furthest(plane, text, lambda c: contrast(ink, c) >= SEGMENT_INK_FLOOR, SEGMENT_FILL_MIX)
    fill = mix(plane, text, toward)
    if contrast(fill, plane) < SEGMENT_FILL_STEP:
        away = "#000000" if dark_plane else "#FFFFFF"
        lifted = mix(plane, away, _furthest(plane, away, lambda c: contrast(c, plane) <= SEGMENT_LIFT))
        if contrast(lifted, plane) > contrast(fill, plane):
            fill = lifted

    def edge_reads(colour):
        return contrast(colour, plane) >= 3.0 and contrast(colour, fill) >= 3.0

    if highlight and edge_reads(highlight):
        edge = highlight
    else:
        edge = mix(plane, text, SEGMENT_EDGE_MIX)
        if not edge_reads(edge):
            short = _furthest(text, plane, edge_reads, 1.0 - SEGMENT_EDGE_MIX)
            edge = mix(text, plane, short)
    return fill, edge


LABEL_FLOOR = 4.5
LABEL_DISABLED_MIX = 0.45
LABEL_DISABLED_FLOOR = 4.8


def _best_of_black_white(*grounds):
    return max(("#000000", "#FFFFFF"), key=lambda ink: min(contrast(ink, g) for g in grounds))


def segment_labels(plane, fill, text):
    label = text if contrast(text, plane) >= LABEL_FLOOR else _best_of_black_white(plane)
    chosen = label if contrast(label, fill) >= LABEL_FLOOR else _best_of_black_white(fill)
    off = mix(label, plane, _furthest(label, plane,
                                      lambda c: (contrast(c, plane) >= LABEL_DISABLED_FLOOR
                                                 and contrast(c, fill) >= LABEL_DISABLED_FLOOR),
                                      LABEL_DISABLED_MIX))
    if contrast(off, plane) < LABEL_FLOOR or contrast(off, fill) < LABEL_FLOOR:
        off = _best_of_black_white(plane, fill)
    return label, chosen, off


def segment_fallback_sheet(fill, edge, labels=None):
    caption, chosen, off = labels if labels else (None, None, None)

    def rule(state, body):
        selector = ", ".join('%s[%s="true"]%s' % (cls, SEGMENT_PROPERTY, state)
                             for cls in ("QToolButton", "QPushButton"))
        return "%s { %s }" % (selector, body)

    def ink(colour):
        return " color: %s;" % colour if colour else ""
    rules = [
        rule("", "background-color: transparent; border: 1px solid transparent; border-radius: 4px;" + ink(caption)),
        rule(":hover", "border: 1px solid %s;" % edge),
        rule(":checked", "background-color: %s; border: 1px solid %s; border-radius: 4px;%s" % (fill, edge, ink(chosen))),
    ]
    if off:
        rules.append(rule(":disabled", "color: %s;" % off))
    return "\n".join(rules)


def sheet_styles_segments(sheet):
    return ('[%s="true"]' % SEGMENT_PROPERTY) in (sheet or "")


_material = {"filter": None, "pills": [], "preferences": [], "dark": None}


def _live_painters(painters):
    alive = []
    for painter in painters:
        try:
            if painter.objectName() == PILL_PAINTER_NAME:
                alive.append(painter)
        except RuntimeError:
            pass
    return alive


def material_sheet_active():
    name = App.ParamGet(MAIN_WINDOW).GetString("StyleSheet", "") or ""
    return os.path.basename(name).startswith(MATERIAL_SHEET_PREFIX) and not missing_sheet()


def warning_ink(dark=None):
    if dark is None:
        dark = is_dark()
    return WARNING_INK["dark" if dark else "light"]


def _material_classes():
    if "PopupFilter" in _material:
        return _material["PopupFilter"], _material["PillPainter"]
    from PySide import QtCore, QtGui, QtWidgets
    polish, show = QtCore.QEvent.Type.Polish, QtCore.QEvent.Type.Show
    restyled, timer = QtCore.QEvent.Type.StyleChange, QtCore.QEvent.Type.Timer

    class PopupFilter(QtCore.QObject):
        def eventFilter(self, obj, event):
            kind = event.type()
            if kind != polish and kind != show and kind != restyled:
                if kind == timer:
                    static_objects.note(obj)
                return False
            try:
                if not isinstance(obj, QtWidgets.QWidget):
                    return False
                if kind != show and isinstance(obj, QtWidgets.QMdiSubWindow):
                    if kind == polish:
                        window = obj
                        QtCore.QTimer.singleShot(0, lambda: _opaque_subwindow(window))
                    else:
                        _opaque_subwindow(obj)
                    return False
                if kind == restyled:
                    return False
                if kind == polish:
                    if ((isinstance(obj, QtWidgets.QMenu) or qtclass.class_name(obj) in POPUP_CLASSES)
                            and not obj.testAttribute(QtCore.Qt.WidgetAttribute.WA_WState_Created)):
                        obj.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
                    elif isinstance(obj, QtWidgets.QCheckBox):
                        box = obj
                        QtCore.QTimer.singleShot(0, lambda: _tick(box))
                elif qtclass.class_name(obj) == PREFERENCES_DIALOG:
                    _style_preferences(obj, is_dark())
            except RuntimeError:
                pass
            return False

    class PillPainter(QtCore.QObject):
        def __init__(self, view, colour, hover=None, whole_row=False):
            super().__init__(view)
            self.setObjectName(PILL_PAINTER_NAME)
            self.colour = QtGui.QColor(colour)
            self.hover = QtGui.QColor(hover) if hover else None
            self.whole_row = whole_row
            self.sheet = None
            self._point = None
            self._top = None

        def _rect(self, view, viewport, index):
            cell = QtCore.QRectF(view.visualRect(index))
            if self.whole_row:
                return QtCore.QRectF(4.0, cell.top() + 1.0, viewport.width() - 8.0, cell.height() - 2.0)
            return cell.adjusted(1.0, 2.0, -4.0, -2.0)

        def _shown(self, view, index):
            if self.whole_row or not isinstance(view, QtWidgets.QTreeView):
                return index
            chain = []
            parent = index.parent()
            while parent.isValid():
                chain.append(parent)
                parent = parent.parent()
            for ancestor in reversed(chain):
                if not view.isExpanded(ancestor):
                    return ancestor.siblingAtColumn(0)
            return index

        def _track(self, view, viewport, point):
            index = view.indexAt(point) if point is not None else None
            top = view.visualRect(index).top() if index is not None and index.isValid() else None
            self._point = point if top is not None else None
            if top != self._top:
                self._top = top
                viewport.update()

        def eventFilter(self, obj, event):
            kind = event.type()
            try:
                view = self.parent()
                if not isinstance(view, QtWidgets.QAbstractItemView):
                    return False
                if self.hover is not None:
                    if kind in (QtCore.QEvent.Type.HoverMove, QtCore.QEvent.Type.MouseMove):
                        self._track(view, obj, event.position().toPoint())
                        return False
                    if kind in (QtCore.QEvent.Type.HoverLeave, QtCore.QEvent.Type.Leave):
                        self._track(view, obj, None)
                        return False
                if kind != QtCore.QEvent.Type.Paint:
                    return False
                model = view.selectionModel()
                if model is None:
                    return False
                rows = []
                for index in model.selectedIndexes():
                    if index.column() == 0:
                        shown = self._shown(view, index)
                        if not any(shown == row for row, _colour in rows):
                            rows.append((shown, self.colour))
                if self._point is not None:
                    index = view.indexAt(self._point)
                    if index.isValid() and not model.isSelected(index.siblingAtColumn(0)):
                        rows.insert(0, (index.siblingAtColumn(0), self.hover))
                exposed = QtCore.QRectF(event.rect())
                painter = QtGui.QPainter(obj)
                try:
                    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
                    painter.setPen(QtCore.Qt.PenStyle.NoPen)
                    for index, colour in rows:
                        rect = self._rect(view, obj, index)
                        if not rect.isEmpty() and rect.intersects(exposed):
                            painter.setBrush(colour)
                            painter.drawRoundedRect(rect, rect.height() / 2.0, rect.height() / 2.0)
                finally:
                    painter.end()
            except RuntimeError:
                pass
            return False

    class CheckTick(QtWidgets.QWidget):
        def __init__(self, box):
            super().__init__(box)
            self.box = box
            self.setObjectName(CHECK_TICK_NAME)
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_NoSystemBackground, True)
            self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            box.installEventFilter(self)

            follow = _tick_follower(self)
            box.toggled.connect(follow)
            signal = getattr(box, "checkStateChanged", None) or getattr(box, "stateChanged", None)
            if signal is not None:
                signal.connect(follow)
            self.sync()

        def eventFilter(self, obj, event):
            if event.type() in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.StyleChange, QtCore.QEvent.Type.Show,
                                QtCore.QEvent.Type.FontChange, QtCore.QEvent.Type.LayoutDirectionChange):
                self.sync()
            return False

        def sync(self, *args):
            _sync_tick(self)

        def paintEvent(self, event):
            painter = QtGui.QPainter(self)
            try:
                painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
                w, h = float(self.width()), float(self.height())
                pen = QtGui.QPen(QtGui.QColor(CHECK_TICK["dark" if _material.get("dark") else "light"]),
                                 max(1.5, round(min(w, h) / 8.0, 1)))
                pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
                painter.setPen(pen)
                path = QtGui.QPainterPath()
                path.moveTo(w * 0.25, h * 0.52)
                path.lineTo(w * 0.43, h * 0.70)
                path.lineTo(w * 0.76, h * 0.32)
                painter.drawPath(path)
            finally:
                painter.end()

    _material["PopupFilter"], _material["PillPainter"], _material["CheckTick"] = PopupFilter, PillPainter, CheckTick
    return PopupFilter, PillPainter


def _opaque_subwindow(window):
    from PySide import QtCore
    try:
        brush = window.palette().brush(window.backgroundRole())
        if brush.style() == QtCore.Qt.BrushStyle.NoBrush or not brush.isOpaque():
            return False
        if not window.autoFillBackground():
            window.setAutoFillBackground(True)
        return True
    except RuntimeError:
        return False


def _sync_tick(tick):
    from PySide import QtCore, QtWidgets
    try:
        box = tick.parentWidget()
        if not isinstance(box, QtWidgets.QCheckBox):
            tick.setHidden(True)
            return
        on = _material.get("dark") is not None and box.checkState() == QtCore.Qt.CheckState.Checked
        if on:
            option = QtWidgets.QStyleOptionButton()
            option.initFrom(box)
            option.text = box.text()
            option.iconSize = box.iconSize()
            rect = box.style().subElementRect(QtWidgets.QStyle.SubElement.SE_CheckBoxIndicator, option, box)
            if rect.width() < 8 or rect.height() < 8:
                on = False
            else:
                tick.setGeometry(rect)
                tick.raise_()
        tick.setHidden(not on)
        tick.update()
    except RuntimeError:
        pass


def _tick_follower(tick):
    def follow(*_args):
        _sync_tick(tick)
    return follow


def _tick(box):
    try:
        _material_classes()
        tick = _material["CheckTick"]
        for child in box.children():
            if isinstance(child, tick):
                child.sync()
                return child
        return tick(box)
    except RuntimeError:
        return None


def _tag_pill(tree, on):
    from PySide import QtWidgets
    targets = [tree] + [w for w in tree.findChildren(QtWidgets.QTreeView) if w.objectName() == "DocumentTreeItems"]
    for widget in targets:
        if bool(widget.property(PILL_PROPERTY)) != bool(on):
            widget.setProperty(PILL_PROPERTY, bool(on))
            widget.style().unpolish(widget)
            widget.style().polish(widget)
    tree.viewport().update()


def _link_palette(app, colour):
    from PySide import QtGui
    roles = (QtGui.QPalette.ColorRole.Link, QtGui.QPalette.ColorRole.LinkVisited)
    palette = app.palette()
    if colour is None:
        if "link" not in _material:
            return False
        wanted = [QtGui.QColor(c) for c in _material.pop("link")]
    else:
        _material.setdefault("link", [palette.color(role).name() for role in roles])
        wanted = [QtGui.QColor(colour)] * 2
    if all(palette.color(role) == c for role, c in zip(roles, wanted)):
        return False
    for role, c in zip(roles, wanted):
        palette.setColor(role, c)
    app.setPalette(palette)
    return True


def _style_preferences(dialog, dark):
    from PySide import QtCore, QtWidgets
    PillPainter = _material_classes()[1]
    try:
        sheet = dialog.styleSheet() or ""
        base = sheet.split(PREFERENCES_MARK)[0].rstrip() if PREFERENCES_MARK in sheet else sheet
        view = dialog.findChild(QtWidgets.QTreeView, "groupsTreeView")
        old = view.findChild(QtCore.QObject, PILL_PAINTER_NAME) if view is not None else None
        if old is not None:
            view.viewport().removeEventFilter(old)
            old.setObjectName("")
            old.deleteLater()
        _material["preferences"] = _live_painters(_material["preferences"])
        if dark is None:
            wanted = base
        else:
            key = "dark" if dark else "light"
            fill, label = SELECTION_PILL[key]
            drawer, hover = NAVIGATION_DRAWER[key]
            wanted = "%s\n%s\n%s" % (base, PREFERENCES_MARK, PREFERENCES_SHEET % {"drawer": drawer, "label": label})
            if view is not None:
                painter = PillPainter(view, fill, hover, whole_row=True)
                view.viewport().installEventFilter(painter)

                _material["preferences"].append(painter)
        if view is not None:
            view.viewport().update()
        if sheet != wanted:
            dialog.setStyleSheet(wanted)
            return True
    except RuntimeError:
        pass
    return False


def material_chrome(dark=None):
    from PySide import QtCore, QtWidgets
    app = QtWidgets.QApplication.instance()
    if app is None:
        return {"popups": False, "panes": 0, "pills": 0, "preferences": 0}
    if dark is None:
        dark = is_dark()
    PopupFilter, PillPainter = _material_classes()
    for painter in _material["pills"]:
        try:
            tree = painter.parent()
            tree.viewport().removeEventFilter(painter)
            _tag_pill(tree, False)
            if painter.sheet is not None and tree.styleSheet() == painter.sheet:
                tree.setStyleSheet("")
            tree.viewport().update()
            painter.deleteLater()
        except RuntimeError:
            pass
    _material["pills"] = []
    preferences = [w for w in app.allWidgets() if qtclass.class_name(w) == PREFERENCES_DIALOG]
    if not material_sheet_active():
        if _material["filter"] is not None:
            app.removeEventFilter(_material["filter"])
            _material["filter"] = None
        _material["dark"] = None
        _link_palette(app, None)
        for dialog in preferences:
            _style_preferences(dialog, None)
        for tick in [w for w in app.allWidgets() if w.objectName() == CHECK_TICK_NAME]:
            tick.sync()
        return {"popups": False, "panes": 0, "pills": 0, "preferences": len(preferences), "ticks": 0}
    if _material["filter"] is None:
        _material["filter"] = PopupFilter()
        app.installEventFilter(_material["filter"])
    key = "dark" if dark else "light"
    _material["dark"] = bool(dark)
    _link_palette(app, LINK_COLOUR[key])
    panes = 0
    for widget in app.allWidgets():
        name = qtclass.class_name(widget)
        if name in PANE_CLASSES and not widget.testAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground):
            widget.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            panes += 1
        elif ((isinstance(widget, QtWidgets.QMenu) or name in POPUP_CLASSES)
              and not widget.testAttribute(QtCore.Qt.WidgetAttribute.WA_WState_Created)):
            widget.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        elif isinstance(widget, QtWidgets.QMdiSubWindow):
            _opaque_subwindow(widget)
    fill, label = SELECTION_PILL[key]
    for widget in app.allWidgets():
        if qtclass.class_name(widget) != "Gui::TreeWidget" or widget.styleSheet():
            continue
        painter = PillPainter(widget, fill)
        painter.sheet = TREE_PILL_SHEET % {"label": label}
        widget.setStyleSheet(painter.sheet)
        widget.viewport().installEventFilter(painter)
        _tag_pill(widget, True)
        _material["pills"].append(painter)
    for dialog in preferences:
        _style_preferences(dialog, dark)
    ticks = sum(1 for w in app.allWidgets() if isinstance(w, QtWidgets.QCheckBox) and _tick(w) is not None)
    return {"popups": True, "panes": panes, "pills": len(_material["pills"]), "preferences": len(preferences),
            "ticks": ticks}


def _ribbon_fallback_buttons():
    ribbon = sys.modules.get("hybriddesign.gui.ribbon")
    try:
        widget = ribbon.ribbon() if ribbon is not None and ribbon.installed() else None
    except Exception:
        widget = None
    out = []
    for entries in (getattr(widget, "_tab_entries", None) or {}).values():
        out.extend((e.name, e.button) for e in entries if e.action is None)
    return out


def refresh_selector(dark=None):
    global _selector_applied
    import FreeCADGui as Gui
    from PySide import QtWidgets
    if dark is None:
        dark = is_dark()
    path = os.path.join(ICON_DIR, "HybridDesign.svg")
    icon = qicon(path, dark)
    changed = 0
    texts = set()
    try:
        workbench = Gui.listWorkbenches().get(WORKBENCH)
        if workbench is not None:
            workbench.Icon = icon_path(path, dark)
            texts.add(getattr(workbench, "MenuText", "") or "")
    except Exception as exc:
        App.Console.PrintLog("[HD] workbench icon attribute not set (%s)\n" % exc)
    try:
        command = Gui.Command.get("Std_Workbench")
        actions = command.getAction() if command is not None else []
    except Exception:
        actions = []
    for action in actions:
        if action.objectName() == WORKBENCH:
            action.setIcon(icon)
            texts.add(action.text())
            changed += 1
    texts.discard("")
    main = Gui.getMainWindow()
    if main is not None and texts:
        for box in main.findChildren(QtWidgets.QComboBox):
            if not qtclass.class_name(box).startswith("Gui::Workbench"):
                continue
            for index in range(box.count()):
                if box.itemText(index) in texts:
                    box.setItemIcon(index, icon)
                    changed += 1
        for bar in main.findChildren(QtWidgets.QTabBar):
            parent = bar.parentWidget()
            owner = "%s %s" % (qtclass.class_name(bar),
                               qtclass.class_name(parent) if parent is not None else "")
            if "Workbench" not in owner:
                continue
            for index in range(bar.count()):
                if bar.tabText(index) in texts or bar.tabToolTip(index) in texts:
                    bar.setTabIcon(index, icon)
                    changed += 1
    _selector_applied = dark
    return changed


def _retheme_panels(dark):
    base = sys.modules.get("hybriddesign.gui.panels.base")
    if base is None:
        return 0
    return base.retheme(dark)


def _recolour_grid():
    module = sys.modules.get("hybriddesign.gui.grid")
    if module is None or not module.active():
        return 0
    return module.refresh_colours()


def refresh():
    global _applied
    import FreeCADGui as Gui
    from hybriddesign.gui import commands, stock_icons
    try:
        missing_sheet_warning()
    except Exception as exc:
        App.Console.PrintLog("[HD] style sheet check failed (%s)\n" % exc)
    dark = is_dark()
    count = 0
    for name in Gui.listCommands():
        if not name.startswith("HD_"):
            continue
        try:
            command = Gui.Command.get(name)
            actions = command.getAction() if command is not None else []
        except Exception:
            continue
        if not actions:
            continue
        art = qicon(commands.icon_for(name), dark)
        for action in actions:
            action.setIcon(art)
            count += 1
    for name, button in _ribbon_fallback_buttons():
        try:
            if name.startswith("HD_"):
                button.setIcon(qicon(commands.icon_for(name), dark))
            else:
                lent = stock_icons.icon_for(name, dark)
                if lent is not None:
                    button.setIcon(lent)
        except RuntimeError:
            pass
    if stock_icons.borrowed():
        count += len(stock_icons.apply())
    for label, step in (("workbench selector", lambda: refresh_selector(dark)),
                        ("open panel", lambda: _retheme_panels(dark)),
                        ("material chrome", lambda: material_chrome(dark)),
                        ("layout grid", _recolour_grid)):
        try:
            step()
        except Exception as exc:
            App.Console.PrintLog("[HD] %s icons not refreshed (%s)\n" % (label, exc))
    _applied = dark
    App.Console.PrintLog("[HD] icons refreshed for a %s theme (%d actions)\n"
                         % ("dark" if dark else "light", count))
    return count


def _deferred_refresh():
    global _pending
    _pending = False
    try:
        if is_dark() != _applied:
            refresh()
    except Exception as exc:
        App.Console.PrintLog("[HD] icons not refreshed (%s)\n" % exc)


def _later(callback):
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, callback)
    except Exception:
        callback()


def _changed(name):
    global _pending
    if name not in WATCHED or _pending:
        return
    _pending = True
    _later(_deferred_refresh)


def refresh_selector_quietly():
    try:
        if is_dark() != _selector_applied:
            return refresh_selector()
    except Exception as exc:
        App.Console.PrintLog("[HD] workbench selector icon not refreshed (%s)\n" % exc)
    return 0


def _deferred_selector():
    global _selector_pending
    _selector_pending = False
    refresh_selector_quietly()


def _selector_changed(name):
    global _selector_pending
    if name not in WATCHED or _selector_pending:
        return
    _selector_pending = True
    _later(_deferred_selector)


class _Observer(object):
    def __init__(self, callback=None):
        self.callback = callback or _changed

    def onChange(self, grp, name):
        self.callback(name)


def attach(chrome=True):
    global _observer
    if _observer is not None:
        return True
    grp = App.ParamGet(MAIN_WINDOW)
    observer = _Observer()
    grp.Attach(observer)
    _observer = (grp, observer)
    if not chrome:
        return True
    try:
        material_chrome()
    except Exception as exc:
        App.Console.PrintLog("[HD] material chrome not installed (%s)\n" % exc)
    return True


def detach():
    global _observer
    if _observer is None:
        return False
    grp, observer = _observer
    _observer = None
    try:
        grp.Detach(observer)
    except Exception as exc:
        App.Console.PrintLog("[HD] theme observer not detached (%s)\n" % exc)
        return False
    return True


def watch_selector():
    global _selector_observer
    if _selector_observer is not None:
        return True
    grp = App.ParamGet(MAIN_WINDOW)
    observer = _Observer(_selector_changed)
    grp.Attach(observer)
    _selector_observer = (grp, observer)
    return True
