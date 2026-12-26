# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The line under a sheet: what the mouse and the keys do on it now, or why it cannot be changed by hand and the button that helps."""
from PySide import QtCore, QtWidgets

SAID_MS = 8000
HIGH = 28
LOOKS = {"": "", "stop": "#HDSheetStrip{background:#FFC107} #HDSheetStrip QLabel{color:#1F1400;background:transparent}"}


class Strip(QtWidgets.QFrame):
    update_asked = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("HDSheetStrip")
        self.setFixedHeight(HIGH)
        self._standing, self._look = "", None
        self.words = QtWidgets.QLabel()
        self.words.setTextFormat(QtCore.Qt.PlainText)
        self.words.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.button = QtWidgets.QPushButton("Update")
        self.button.setToolTip("Draw the sheet again from the part as it is now")
        self.button.setFocusPolicy(QtCore.Qt.NoFocus)
        self.button.clicked.connect(self.update_asked.emit)
        self.button.hide()
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 6, 0)
        lay.addWidget(self.words, 1)
        lay.addWidget(self.button)
        self._over = QtCore.QTimer(self)
        self._over.setSingleShot(True)
        self._over.setInterval(SAID_MS)
        self._over.timeout.connect(lambda: self._show(self._standing))

    def stand(self, text, look="", button=False):
        self._standing = text
        self.button.setVisible(button)
        if look != self._look:
            self._look = look
            self.setStyleSheet(LOOKS[look])
        self._over.stop()
        self._show(text)

    def say(self, text):
        self._show(text)
        self._over.start()

    def text(self):
        return self.words.text()

    def _show(self, text):
        self.words.setText(text)
        self.words.setToolTip(text)
