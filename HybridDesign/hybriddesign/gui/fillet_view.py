# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""View provider of the HybridDesign fillet (hybriddesign/ops/fillet_feature.py)."""
from hybriddesign.gui.provider_object import provider_object
import os

import FreeCAD as App
from hybriddesign import main_thread

ICON = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                    "Resources", "icons", "HD_Fillet.svg")

CHAMFER_ICON = os.path.join(os.path.dirname(ICON), "HD_Chamfer.svg")


class FilletViewProvider:
    def __init__(self, vobj):
        vobj.Proxy = self
        self.Object = provider_object(vobj)

    def attach(self, vobj):
        self.Object = provider_object(vobj)

    def getIcon(self):
        from hybriddesign.gui import theme
        from hybriddesign.ops.fillet_feature import is_hd_chamfer
        return theme.icon_path(CHAMFER_ICON if is_hd_chamfer(getattr(self, "Object", None)) else ICON)

    def _open(self, vobj):
        feature = provider_object(vobj)
        if feature is None:
            return False
        from hybriddesign.gui import commands
        return bool(commands.edit_fillet(feature))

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
            action = action_type(theme.qicon(ICON), "Edit Fillet", menu)
            action.triggered.connect(lambda *args: self._open(vobj))
            menu.addAction(action)
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet context menu: %s\n" % exc)

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_attached(feature):
    try:
        return isinstance(feature.ViewObject.Proxy, FilletViewProvider)
    except Exception:
        return False


def _bind(feature):
    try:
        proxy = feature.ViewObject.Proxy
        if provider_object(proxy) is not None:
            return
        proxy.Object = feature
    except Exception as exc:
        App.Console.PrintLog("[HD] fillet view provider of %s not bound: %s\n" % (getattr(feature, "Name", feature), exc))
        return
    try:
        feature.ViewObject.signalChangeIcon()
    except Exception:
        pass


def attach(feature):
    if not App.GuiUp:
        return False
    vobj = getattr(feature, "ViewObject", None)
    if vobj is None:
        return False
    if is_attached(feature):
        _bind(feature)
        return True

    from hybriddesign.ops import fillet_convert
    look = fillet_convert._view_state(feature)
    try:
        FilletViewProvider(vobj)
        fillet_convert._apply_view(feature, look)
    except Exception as exc:
        App.Console.PrintLog("[HD] fillet view provider not attached to %s: %s\n"
                             % (getattr(feature, "Name", feature), exc))
        return False
    return True


def attach_all(doc):
    from hybriddesign.ops.fillet_feature import is_hd_blend as is_hd_fillet
    done = []
    for obj in getattr(doc, "Objects", []):
        if is_hd_fillet(obj) and not is_attached(obj) and attach(obj):
            done.append(obj.Name)
    return done


class _DocumentHook(object):
    def __init__(self):
        self.pending = set()
        self.candidates = {}

    def remember(self, obj):
        try:
            if obj.TypeId == "PartDesign::FeaturePython":
                self.candidates.setdefault(obj.Document.Name, set()).add(obj.Name)
        except Exception:
            pass

    def scan(self, doc):
        self.candidates[doc.Name] = {obj.Name for obj in doc.Objects
                                     if obj.TypeId == "PartDesign::FeaturePython"}

    def attach_candidates(self, doc):
        from hybriddesign.ops.fillet_feature import is_hd_blend as is_hd_fillet
        names = self.candidates.get(doc.Name, set())
        done = []
        for name in tuple(names):
            obj = doc.getObject(name)
            if obj is None:
                names.discard(name)
            elif is_hd_fillet(obj):
                if not is_attached(obj):
                    if attach(obj):
                        done.append(name)
                else:
                    _bind(obj)
        return done

    def slotCreatedObject(self, obj):
        self.remember(obj)

    def slotDeletedObject(self, obj):
        try:
            self.candidates.get(obj.Document.Name, set()).discard(obj.Name)
        except Exception:
            pass

    def slotCreatedDocument(self, doc):
        name = doc.Name
        from hybriddesign.ops.fillet_feature import SCRATCH
        if name.startswith(SCRATCH):
            return
        self.pending.add(name)
        try:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, lambda: self.attach_named(name, "after open"))
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet view providers not scheduled: %s\n" % exc)

    def slotActivateDocument(self, doc):
        name = doc.Name
        if name in self.pending:
            self.pending.discard(name)
            self.attach_named(name, "on activation")

    def slotDeletedDocument(self, doc):
        name = doc.Name
        self.pending.discard(name)
        self.candidates.pop(name, None)

    def attach_named(self, name, when):
        try:
            doc = App.listDocuments().get(name)
            if doc is None:
                return
            self.scan(doc)
            done = self.attach_candidates(doc)
            if done:
                App.Console.PrintLog("[HD] fillet view provider attached %s: %s\n"
                                     % (when, ", ".join(done)))
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet view providers not attached %s: %s\n" % (when, exc))

    def slotRecomputedObject(self, obj):
        try:
            if obj.TypeId != "PartDesign::FeaturePython":
                return
        except Exception:
            return
        self.remember(obj)
        from hybriddesign.ops.fillet_feature import is_hd_blend as is_hd_fillet
        if is_hd_fillet(obj):
            attach(obj)

    def slotRecomputedDocument(self, doc):
        try:
            from hybriddesign.ops.fillet_feature import SCRATCH
            if doc.Name.startswith(SCRATCH):
                return

            self.attach_candidates(doc)
        except Exception as exc:
            App.Console.PrintLog("[HD] fillet view providers not attached after recompute: %s\n" % exc)


_hook = None


def install():
    global _hook
    if not App.GuiUp:
        return None
    if _hook is None:
        hook = _DocumentHook()
        main_thread.add_app_observer(hook)
        _hook = hook
        for doc in App.listDocuments().values():
            hook.scan(doc)
            hook.attach_candidates(doc)
    return _hook


def uninstall():
    global _hook
    if _hook is not None:
        try:
            main_thread.remove_app_observer(_hook)
        except Exception:
            pass
        _hook = None


def installed():
    return _hook is not None
