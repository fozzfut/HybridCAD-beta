# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sizes that follow the screen and the font, not FullHD at 100 %."""
from PySide import QtCore, QtGui, QtWidgets

REFERENCE_POINTS = 9.0
REFERENCE_PIXELS = 12.0
QWIDGETSIZE_MAX = 16777215


def em(font=None):
    if font is None:
        app = QtWidgets.QApplication.instance()
        font = app.font() if app is not None else QtGui.QFont()
    size = font.pointSizeF()
    if size and size > 0:
        return max(0.5, size / REFERENCE_POINTS)
    pixels = font.pixelSize()
    if pixels and pixels > 0:
        return max(0.5, pixels / REFERENCE_PIXELS)
    return 1.0


def px(value, font=None):
    return int(round(value * em(font)))


def screen_of(widget=None):
    for candidate in (widget, _main_window()):
        try:
            if candidate is not None:
                handle = candidate.window().windowHandle()
                screen = handle.screen() if handle is not None else None
                screen = screen or candidate.screen()
                if screen is not None:
                    return screen
        except (RuntimeError, AttributeError):
            continue
    app = QtWidgets.QApplication.instance()
    return app.primaryScreen() if app is not None else None


def available(widget=None):
    screen = screen_of(widget)
    if screen is None:
        return QtCore.QRect(0, 0, 1920, 1032)
    return screen.availableGeometry()


def _main_window():
    try:
        import FreeCADGui as Gui
        return Gui.getMainWindow()
    except Exception:
        return None


def frame_extra(window):
    try:
        frame, geo = window.frameGeometry(), window.geometry()
        return max(0, frame.width() - geo.width()), max(0, frame.height() - geo.height())
    except RuntimeError:
        return 0, 0


def fit_window(window, want=None, anchor=None):
    area = available(window)
    extra_w, extra_h = frame_extra(window)
    want = want or window.sizeHint()
    width = max(1, min(want.width(), area.width() - extra_w))
    height = max(1, min(want.height(), area.height() - extra_h))
    window.resize(width, height)
    origin = anchor if anchor is not None else window.pos()
    left = max(area.left(), min(origin.x(), area.right() + 1 - width - extra_w))
    top = max(area.top(), min(origin.y(), area.bottom() + 1 - height - extra_h))
    if (left, top) != (window.x(), window.y()):
        window.move(left, top)
    return QtCore.QSize(width, height)


def cap_height(view, height):
    view.setMaximumHeight(height)
    policy = view.sizePolicy()
    if policy.verticalPolicy() != QtWidgets.QSizePolicy.Policy.Maximum:
        policy.setVerticalPolicy(QtWidgets.QSizePolicy.Policy.Maximum)
        view.setSizePolicy(policy)
    return height


def settle(root):
    changed = 0
    for widget in [root] + root.findChildren(QtWidgets.QWidget):
        try:
            if widget.maximumHeight() >= QWIDGETSIZE_MAX:
                continue
            policy = widget.sizePolicy()
            if policy.verticalPolicy() in (QtWidgets.QSizePolicy.Policy.Expanding,
                                           QtWidgets.QSizePolicy.Policy.MinimumExpanding):
                cap_height(widget, widget.maximumHeight())
                changed += 1
        except RuntimeError:
            continue
    return changed
