# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""View provider of the HybridDesign Offset Face (hybriddesign/ops/offset_face.py)."""
from hybriddesign.gui.provider_object import provider_object
import os

import FreeCAD as App

ICON = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                    "Resources", "icons", "HD_PressPull.svg")


class OffsetFaceViewProvider:
    def __init__(self, vobj):
        vobj.Proxy = self
        self.Object = provider_object(vobj)

    def attach(self, vobj):
        self.Object = provider_object(vobj)

    def getIcon(self):
        try:
            from hybriddesign.gui import theme
            return theme.icon_path(ICON)
        except Exception:
            return ICON

    def _open(self, vobj):
        feature = provider_object(vobj)
        if feature is None:
            return False
        from hybriddesign.gui.panels import press_pull_panel
        return bool(press_pull_panel.edit(feature))

    def doubleClicked(self, vobj):
        self._open(vobj)
        return True

    def setEdit(self, vobj, mode=0):
        if mode != 0:
            return None
        self._open(vobj)
        return False

    def unsetEdit(self, vobj, mode=0):
        return None

    def setupContextMenu(self, vobj, menu):
        try:
            from PySide import QtGui, QtWidgets
            from hybriddesign.gui import theme
            action_type = getattr(QtGui, "QAction", None) or QtWidgets.QAction
            action = action_type(theme.qicon(ICON), "Edit Offset Face", menu)
            action.triggered.connect(lambda *args: self._open(vobj))
            menu.addAction(action)
        except Exception as exc:
            App.Console.PrintLog("[HD] offset face context menu: %s\n" % exc)

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_attached(feature):
    try:
        return isinstance(feature.ViewObject.Proxy, OffsetFaceViewProvider)
    except Exception:
        return False


def attach(feature):
    if not App.GuiUp:
        return False
    vobj = getattr(feature, "ViewObject", None)
    if vobj is None:
        return False
    if is_attached(feature):
        return True
    try:
        OffsetFaceViewProvider(vobj)
    except Exception as exc:
        App.Console.PrintLog("[HD] offset face view provider not attached to %s: %s\n"
                             % (getattr(feature, "Name", feature), exc))
        return False
    return True


def attach_later(feature):
    if not App.GuiUp:
        return
    doc_name, name = feature.Document.Name, feature.Name

    def run():
        try:
            doc = App.listDocuments().get(doc_name)
            obj = doc.getObject(name) if doc is not None else None
            from hybriddesign.ops.offset_face import is_offset_face
            if is_offset_face(obj):
                attach(obj)
        except Exception as exc:
            App.Console.PrintLog("[HD] offset face view provider not attached after open: %s\n" % exc)

    from PySide import QtCore
    QtCore.QTimer.singleShot(0, run)
