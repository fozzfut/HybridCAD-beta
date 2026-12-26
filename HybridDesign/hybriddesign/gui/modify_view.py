# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""View provider of the HD shell and the HD scale (hybriddesign/ops/shell.py, ops/scale.py)."""
from hybriddesign.gui.provider_object import provider_object
import os

import FreeCAD as App

ICON_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "Resources", "icons")
KINDS = {
    "HDShell": ("HD_Shell", "shell_panel", "Edit Shell"),
    "HDScale": ("HD_Scale", "scale_panel", "Edit Scale"),
}


def kind_of(obj):
    try:
        kind = getattr(obj, "HDKind", "")
        return kind if kind in KINDS else ""
    except Exception:
        return ""


class ModifyViewProvider:
    def __init__(self, vobj):
        vobj.Proxy = self
        self.Object = provider_object(vobj)

    def attach(self, vobj):
        self.Object = provider_object(vobj)
        from hybriddesign.gui import shell_advice
        shell_advice.install()

    def _feature(self, vobj=None):
        return provider_object(vobj) if vobj is not None else getattr(self, "Object", None)

    def getIcon(self):
        kind = kind_of(getattr(self, "Object", None)) or "HDShell"
        from hybriddesign.gui import theme
        return theme.icon_path(os.path.join(ICON_DIR, KINDS[kind][0] + ".svg"))

    def _open(self, vobj):
        feature = self._feature(vobj)
        if feature is None:
            return False
        return bool(edit(feature))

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
            kind = kind_of(provider_object(vobj)) or "HDShell"
            action_type = getattr(QtGui, "QAction", None) or QtWidgets.QAction
            action = action_type(theme.qicon(os.path.join(ICON_DIR, KINDS[kind][0] + ".svg")),
                                 KINDS[kind][2], menu)
            action.triggered.connect(lambda *args: self._open(vobj))
            menu.addAction(action)
        except Exception as exc:
            App.Console.PrintLog("[HD] modify context menu: %s\n" % exc)

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_attached(feature):
    try:
        return isinstance(feature.ViewObject.Proxy, ModifyViewProvider)
    except Exception:
        return False


def attach(feature):
    if not App.GuiUp or not kind_of(feature):
        return False
    vobj = getattr(feature, "ViewObject", None)
    if vobj is None:
        return False
    if is_attached(feature):
        return True
    try:
        ModifyViewProvider(vobj)
    except Exception as exc:
        App.Console.PrintLog("[HD] view provider not attached to %s: %s\n" % (getattr(feature, "Name", feature), exc))
        return False
    return True


def attach_later(feature):
    if not App.GuiUp:
        return False
    try:
        doc_name, name = feature.Document.Name, feature.Name
        from PySide import QtCore

        def run():
            doc = App.listDocuments().get(doc_name)
            obj = doc.getObject(name) if doc is not None else None
            if obj is not None:
                attach(obj)
        QtCore.QTimer.singleShot(0, run)
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] view provider not scheduled: %s\n" % exc)
        return False


def edit(feature):
    import importlib
    import FreeCADGui as Gui
    from hybriddesign.gui import commands, context_gui
    kind = kind_of(feature)
    if not kind:
        return False
    try:
        from hybriddesign.gui.panels import base as panels_base
        open_panel = panels_base.active_panel()
        if open_panel is not None:
            if getattr(open_panel, "feature", None) is feature:
                return True
            open_panel.reject()
    except Exception as exc:
        App.Console.PrintLog("[HD] could not close the open panel: %s\n" % exc)
    if Gui.Control.activeDialog():
        commands.report_error(commands.panel_open_error())
        return False
    doc = feature.Document
    ctx = context_gui.current(doc) or {"doc": doc}
    tx = context_gui.Transaction(doc, "HD " + KINDS[kind][2])
    ctx.update({"selection": [], "sketch": None, "tx": tx, "commit": tx.commit, "abort": tx.abort})
    try:
        tx.at_ok()
        module = importlib.import_module("hybriddesign.gui.panels." + KINDS[kind][1])
        module.open(ctx, feature=feature)
    except Exception as exc:
        tx.abort()
        commands.report_error(exc)
        return False
    return True
