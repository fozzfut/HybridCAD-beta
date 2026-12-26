# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The view provider of a section view object: properties in, clip planes out."""
from hybriddesign.gui.provider_object import provider_object
import os

import FreeCAD as App
from hybriddesign import main_thread

ICON = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                    "Resources", "icons", "HD_Section.svg")


class SectionViewProvider(object):
    def __init__(self, vobj=None):
        if vobj is not None:
            vobj.Proxy = self
            self.Object = provider_object(vobj)

    def attach(self, vobj):
        self.Object = provider_object(vobj)
        self._later(lambda: apply_object(provider_object(vobj)))
        return True

    def getIcon(self):
        try:
            from hybriddesign.gui import theme
            return theme.icon_path(ICON)
        except Exception:
            return ICON

    def claimChildren(self):
        return []

    def updateData(self, obj, prop):
        if prop in ("Axis", "Offset", "Flipped", "ThreePlanes", "Caps", "Manipulator", "PlaneOrigin", "PlaneNormal"):
            vobj = obj.ViewObject
            self._later(lambda: apply_object(provider_object(vobj)))

    def onChanged(self, vobj, prop):
        if prop == "Visibility":
            self._later(lambda: apply_object(provider_object(vobj)))

    def doubleClicked(self, vobj):
        obj = provider_object(vobj)
        if obj is None:
            return False
        try:
            from hybriddesign.gui.panels import section_panel
            section_panel.open({"doc": obj.Document}, obj=obj)
            return True
        except Exception as exc:
            App.Console.PrintError("[HD] section: the panel did not open (%s)\n" % exc)
            return False

    def setEdit(self, vobj, _mode=0):
        return self.doubleClicked(vobj)

    def unsetEdit(self, _vobj, _mode=0):
        return False

    def onDelete(self, vobj, _subelements):
        try:
            from hybriddesign.gui import section
            state = section.state_for()
            if state is not None and state.feature is provider_object(vobj):
                state.enable(False)
                state.feature = None
        except Exception as exc:
            App.Console.PrintLog("[HD] section: the cut outlived its object (%s)\n" % exc)
        return True

    def __getstate__(self):
        return None

    def __setstate__(self, _state):
        return None

    @staticmethod
    def _later(callback, delay=0):
        try:
            from PySide import QtCore
            QtCore.QTimer.singleShot(delay, callback)
        except Exception:
            callback()


def apply_object(obj):
    from hybriddesign.gui import section
    if obj is None:
        return False
    watch()
    try:
        visible = bool(obj.ViewObject.Visibility)
    except Exception:
        visible = False
    return section.apply_feature(obj, visible)


class _Observer(object):
    def slotDeletedObject(self, obj):
        try:
            from hybriddesign.ops import section_feature
            if not section_feature.is_section(obj):
                return
            from hybriddesign.gui import section
            for state in list(section.states().values()):
                if state.feature is obj:
                    state.feature = None
                    state.enable(False)
            from hybriddesign.gui.panels import section_panel
            section_panel.row_deleted(obj)
        except Exception as exc:
            App.Console.PrintLog("[HD] section: a deleted row left its cut (%s)\n" % exc)

    def slotDeletedDocument(self, doc):
        try:
            from hybriddesign.gui import section
            for state in list(section.states().values()):
                feature = state.feature
                if feature is not None and feature.Document is doc:
                    state.feature = None
                    state.enable(False)
        except Exception:
            pass


_observer = None


def watch():
    global _observer
    if _observer is None:
        _observer = _Observer()
        try:
            main_thread.add_app_observer(_observer)
        except Exception as exc:
            _observer = None
            App.Console.PrintLog("[HD] section: no document observer (%s)\n" % exc)
    return _observer is not None


def unwatch():
    global _observer
    if _observer is not None:
        try:
            main_thread.remove_app_observer(_observer)
        except Exception:
            pass
        _observer = None
    return True


def restore_all():
    from hybriddesign.ops import section_feature
    applied = 0
    for name in list(App.listDocuments()):
        for obj in section_feature.sections(App.getDocument(name)):
            try:
                if apply_object(obj):
                    applied += 1
            except Exception as exc:
                App.Console.PrintLog("[HD] section: %s not restored (%s)\n" % (obj.Name, exc))
    return applied
