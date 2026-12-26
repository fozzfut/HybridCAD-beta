# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A HybridDesign panel in a floating tool window over the 3D view."""
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

from hybriddesign.gui import adaptive
from hybriddesign.gui.panels.base import BasePanel

HOST_NAME = "HD_FloatingPanel"
SCROLL_NAME = "HD_FloatingScroll"


class FloatingHost(QtWidgets.QDialog):
    def __init__(self, panel):
        main = Gui.getMainWindow()
        super().__init__(main)
        self.setObjectName(HOST_NAME)
        self.setWindowFlags(QtCore.Qt.Tool | QtCore.Qt.WindowTitleHint | QtCore.Qt.WindowCloseButtonHint)
        self.setModal(False)
        self.setWindowTitle(panel.title)
        self.setWindowIcon(panel.form.windowIcon())
        self.panel = panel
        self.closing = False
        self.scroll = None
        self._fit_pending = False
        column = QtWidgets.QVBoxLayout(self)

        column.setSizeConstraint(QtWidgets.QLayout.SetNoConstraint)
        column.setContentsMargins(8, 8, 8, 8)
        column.addWidget(panel.form)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText("OK")
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText("Cancel")
        self.buttons.accepted.connect(panel.accept)
        self.buttons.rejected.connect(panel.reject)
        column.addWidget(self.buttons)
        area = main.findChild(QtWidgets.QMdiArea) if main is not None else None
        self.anchor = None
        if area is not None:
            self.anchor = area.mapToGlobal(QtCore.QPoint(16, 16))
            self.move(self.anchor)
        panel.form.installEventFilter(self)
        self.plain_buttons()

    def plain_buttons(self):
        count = 0
        for button in self.panel.form.findChildren(QtWidgets.QPushButton):
            try:
                if button.autoDefault():
                    button.setAutoDefault(False)
                    count += 1
            except RuntimeError:
                continue
        return count

    def natural_size(self):
        column = self.layout()
        margins = column.contentsMargins()
        form = self.panel.form.sizeHint().expandedTo(self.panel.form.minimumSizeHint())
        buttons = self.buttons.sizeHint()
        width = max(form.width(), buttons.width())
        height = form.height()
        if self.panel.form.hasHeightForWidth():
            height = max(height, self.panel.form.heightForWidth(width))
        return QtCore.QSize(width + margins.left() + margins.right(),
                            height + column.spacing() + buttons.height() + margins.top() + margins.bottom())

    def fit(self, grow_only=False):
        area = adaptive.available(self)
        extra_w, extra_h = adaptive.frame_extra(self)
        room = QtCore.QSize(area.width() - extra_w, area.height() - extra_h)
        need = self.natural_size()
        fits = need.width() <= room.width() and need.height() <= room.height()
        if fits and self.scroll is not None:
            self._unscroll()
        elif not fits and self.scroll is None:
            self._to_scroll()
        if self.scroll is None:
            want = self.sizeHint().expandedTo(self.minimumSize()).expandedTo(self.minimumSizeHint())
            if self.hasHeightForWidth():
                want.setHeight(max(want.height(), self.heightForWidth(want.width())))
        else:
            bar = self.scroll.verticalScrollBar().sizeHint().width()
            want = QtCore.QSize(need.width() + bar, need.height())
        if grow_only:
            want = want.expandedTo(self.size())
        anchor = self.pos() if grow_only or self.anchor is None else self.anchor
        fitted = adaptive.fit_window(self, want, anchor)

        self.setMinimumSize(self.minimumSizeHint().boundedTo(room))
        return fitted

    def _to_scroll(self):
        form = self.panel.form
        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName(SCROLL_NAME)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        scroll.setStyleSheet("QScrollArea#%s, QScrollArea#%s > QWidget#qt_scrollarea_viewport "
                             "{ background: transparent; }" % (SCROLL_NAME, SCROLL_NAME))
        column = self.layout()
        column.removeWidget(form)
        scroll.setWidget(form)
        column.insertWidget(0, scroll)
        form.show()
        scroll.show()
        self.scroll = scroll

    def _unscroll(self):
        form = self.scroll.takeWidget()
        column = self.layout()
        column.removeWidget(self.scroll)
        self.scroll.deleteLater()
        self.scroll = None
        column.insertWidget(0, form)
        form.show()

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Type.LayoutRequest and not self.closing and not self._fit_pending:
            self._fit_pending = True
            QtCore.QTimer.singleShot(0, self._deferred_fit)
        return False

    def _deferred_fit(self):
        self._fit_pending = False
        if self.closing:
            return
        try:
            self.plain_buttons()
            if self.isVisible():
                self.fit(grow_only=True)
        except RuntimeError:
            pass

    def reject(self):
        if not self.closing:
            self.panel.reject()

    def closeEvent(self, event):
        if not self.closing:
            self.panel.reject()
        event.accept()

    def shut(self):
        self.closing = True
        self.hide()
        self.deleteLater()


class FloatingPanel(BasePanel):
    host = None
    STATUS_AT_TOP = False

    def _open_host(self):
        self.host = FloatingHost(self)

        self.refresh_ok()
        self.host.layout().activate()
        self.host.show()
        self.host.fit()
        self.host.raise_()

    def _close_host(self):
        host, self.host = self.host, None
        if host is not None:
            host.shut()

    def ok_button(self):
        host = self.host
        if host is None:
            return None
        try:
            return host.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        except RuntimeError:
            return None
