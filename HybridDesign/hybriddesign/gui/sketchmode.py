# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sketch mode: show the sketch tools and hide the solid ones while a sketch is being edited."""
from hybriddesign.gui import sketch_session
from hybriddesign.gui.provider_object import provider_object
import FreeCAD as App
from hybriddesign import main_thread
import FreeCADGui as Gui
from PySide import QtCore, QtWidgets

SOLID_TOOLBARS = ("HD Create", "HD Modify", "HD Assembly", "HD Support Geometry",
                  "HD Measurements", "HD Imports")
SKETCH_TOOLBARS = ("HD Sketch", "HD Sketch Constraints")
EDIT_WORKBENCH = "HybridDesignWorkbench"
STOCK_EDIT_WORKBENCH = "SketcherWorkbench"

_watcher = None
_save_observer = None
_ribbon_hidden = False


_show_tab = None
_current_tab = None
_solid_tab = None
_sketch_tab = None
_previous_tab = None


def use_ribbon(show_tab=None, current_tab=None, solid_tab=None, sketch_tab=None):
    global _show_tab, _current_tab, _solid_tab, _sketch_tab, _previous_tab
    _show_tab = show_tab
    _current_tab = current_tab
    _solid_tab = solid_tab
    _sketch_tab = sketch_tab
    if show_tab is None:
        _previous_tab = None
    if _watcher is not None:
        _watcher.state = None


def ribbon_on():
    return _show_tab is not None and not _ribbon_hidden


def ribbon_hidden(hidden):
    global _ribbon_hidden
    _ribbon_hidden = bool(hidden)
    if _watcher is not None:
        _watcher.state = None if (_ribbon_hidden or editing_sketch() is not None) else False
        if _watcher.timer.isActive():
            try:
                _watcher.tick()
            except Exception as exc:
                App.Console.PrintLog("[HD] sketch mode not re-applied (%s)\n" % exc)
    return _ribbon_hidden


def select_tab(in_sketch):
    global _previous_tab
    if _show_tab is None:
        return None
    if in_sketch:
        if _previous_tab is None and _current_tab is not None:
            current = _current_tab()
            if current and current != _sketch_tab:
                _previous_tab = current
        wanted = _sketch_tab
    else:
        wanted = _previous_tab or _solid_tab
        _previous_tab = None
    if wanted is None:
        return None
    _show_tab(wanted)
    return wanted


def workbench_for_editing(name):
    try:
        here = Gui.activeWorkbench().name()
    except Exception:
        here = ""
    if here == EDIT_WORKBENCH:
        return here
    return STOCK_EDIT_WORKBENCH if name == EDIT_WORKBENCH else name


def _quiet_set(vobj, value):
    had = "NoModify" in vobj.getPropertyStatus("EditingWorkbench")
    if not had:
        vobj.setPropertyStatus("EditingWorkbench", "NoModify")
    try:
        vobj.EditingWorkbench = value
    finally:
        if not had:
            vobj.setPropertyStatus("EditingWorkbench", "-NoModify")


class SaveObserver:
    def slotStartSaveDocument(self, doc, label):
        for sketch in doc.findObjects("Sketcher::SketchObject"):
            try:
                vobj = sketch.ViewObject
                if vobj is not None and vobj.EditingWorkbench == EDIT_WORKBENCH:
                    _quiet_set(vobj, STOCK_EDIT_WORKBENCH)
            except Exception as exc:
                App.Console.PrintLog("[HD] sketch %s keeps HybridDesign's name in the file: %s\n" % (sketch.Name, exc))


def editing_sketch():
    try:
        gdoc = Gui.ActiveDocument
        if gdoc is None:
            return None
        vobj = gdoc.getInEdit()
        if vobj is None:
            return None
        obj = provider_object(vobj)
        return obj if obj is not None and obj.TypeId == "Sketcher::SketchObject" else None
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch edit not resolved (%s)\n" % exc)
        return None


def _toolbars(names):
    mw = Gui.getMainWindow()
    out = []
    for tb in mw.findChildren(QtWidgets.QToolBar):
        if tb.windowTitle() in names or tb.objectName() in names:
            out.append(tb)
    return out


STOCK_SKETCH_PREFIX = "Sketcher_"
RIBBON_TOOLBAR = "HD_Ribbon"
_guard = None


def _custom_toolbar_names():
    names = set()
    root = App.ParamGet("User parameter:BaseApp/Workbench")
    for owner in (EDIT_WORKBENCH, "Global"):
        try:
            if not root.HasGroup(owner) or not root.GetGroup(owner).HasGroup("Toolbar"):
                continue
            group = root.GetGroup(owner).GetGroup("Toolbar")
            for sub in group.GetGroups():
                name = group.GetGroup(sub).GetString("Name", "")
                if name:
                    names.add(name)
        except Exception as exc:
            App.Console.PrintLog("[HD] custom toolbars of %s not read (%s)\n" % (owner, exc))
    return names


def stock_sketch_toolbars():
    mw = Gui.getMainWindow()
    if mw is None:
        return []
    ours = set(SOLID_TOOLBARS) | set(SKETCH_TOOLBARS) | {RIBBON_TOOLBAR}
    custom = _custom_toolbar_names()
    out = []
    for tb in mw.findChildren(QtWidgets.QToolBar):
        name = tb.objectName()
        if tb.parent() is not mw or not name or name in ours or name in custom:
            continue
        commands = [a.objectName() for a in tb.actions() if not a.isSeparator()]
        if commands and all(c.startswith(STOCK_SKETCH_PREFIX) for c in commands):
            out.append(tb)
    return out


class StockToolbarGuard(QtCore.QObject):
    def __init__(self):
        super().__init__()
        self._hooks = {}
        self.chosen = set()
        self.active = False
        self.hidden = []
        self._asked = set()

    def install(self):
        self.active = True
        for toolbar in stock_sketch_toolbars():
            name = toolbar.objectName()
            known = self._hooks.get(name)
            if known is not None:
                if known[0] is toolbar:
                    continue
                self._disconnect(*known)

            def on_visibility(visible, toolbar=toolbar, name=name):
                if not visible or not self.active:
                    return
                if name in self._asked:
                    return
                if not self.hide(toolbar):
                    QtCore.QTimer.singleShot(0, lambda: self.hide(toolbar))

            def on_toggle(checked, name=name):
                self._asked.discard(name)
                if checked:
                    self.chosen.add(name)
                else:
                    self.chosen.discard(name)

            def on_toggled(checked, toolbar=toolbar, name=name):
                try:
                    user = checked and not toolbar.isVisible()
                except RuntimeError:
                    return
                if user:
                    self._asked.add(name)
                    QtCore.QTimer.singleShot(0, lambda: self._asked.discard(name))

            toolbar.visibilityChanged.connect(on_visibility)
            toolbar.toggleViewAction().triggered.connect(on_toggle)
            toolbar.toggleViewAction().toggled.connect(on_toggled)
            self._hooks[name] = (toolbar, on_visibility, on_toggle, on_toggled)
        return self.enforce()

    def hide(self, toolbar):
        if not self.active:
            return False
        try:
            workbench = Gui.activeWorkbench()
            if workbench is None or workbench.name() != EDIT_WORKBENCH:
                return False
            name = toolbar.objectName()
            if name in self.chosen or not toolbar.isVisible():
                return False
            toolbar.hide()
        except RuntimeError:
            return False
        self.hidden.append(name)
        return True

    def enforce(self):
        return [name for name, hooks in list(self._hooks.items()) if self.hide(hooks[0])]

    @staticmethod
    def _disconnect(toolbar, on_visibility, on_toggle, on_toggled=None):
        try:
            toolbar.visibilityChanged.disconnect(on_visibility)
        except (RuntimeError, TypeError):
            pass
        try:
            toolbar.toggleViewAction().triggered.disconnect(on_toggle)
        except (RuntimeError, TypeError):
            pass
        if on_toggled is not None:
            try:
                toolbar.toggleViewAction().toggled.disconnect(on_toggled)
            except (RuntimeError, TypeError):
                pass

    def release(self):
        self.active = False
        for hook in list(self._hooks.values()):
            self._disconnect(*hook)
        self._hooks.clear()
        self.chosen.clear()


def guard_stock_toolbars():
    global _guard
    if _guard is None:
        _guard = StockToolbarGuard()
    try:
        return _guard.install()
    except Exception as exc:
        App.Console.PrintLog("[HD] stock sketch toolbars not watched (%s)\n" % exc)
        return []


class Watcher(QtCore.QObject):
    def __init__(self):
        super().__init__()
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.tick)
        self.state = None
        self._bars = None

    def start(self):
        self.state = None
        self._bars = None
        self.timer.start()
        try:
            self.tick()
        except Exception as exc:
            App.Console.PrintLog("[HD] sketch watcher: first tick failed, the timer tries again (%s)\n" % exc)

    def stop(self):
        self.timer.stop()
        self.state = None

    def bars(self):
        if self._bars is None:
            self._bars = (_toolbars(SOLID_TOOLBARS), _toolbars(SKETCH_TOOLBARS))
        try:
            for tb in self._bars[0] + self._bars[1]:
                tb.windowTitle()
        except RuntimeError:
            self._bars = (_toolbars(SOLID_TOOLBARS), _toolbars(SKETCH_TOOLBARS))
        return self._bars

    def misapplied(self, in_sketch):
        if ribbon_on():
            return False
        solid, sketch = self.bars()
        if not solid or not sketch:
            return False

        return (all(bool(tb.isVisible()) == bool(in_sketch) for tb in solid)
                and all(bool(tb.isVisible()) != bool(in_sketch) for tb in sketch))

    def tick(self):
        in_sketch = editing_sketch() is not None
        if in_sketch != self.state or self.misapplied(in_sketch):
            self.set_mode(in_sketch)

    def set_mode(self, in_sketch):
        self.state = in_sketch
        _tell_sketch_tools(in_sketch)
        if in_sketch:
            guard_stock_toolbars()
        if ribbon_on():
            select_tab(in_sketch)
            return
        solid, sketch = self.bars()
        for tb in solid:
            tb.setVisible(not in_sketch)
        for tb in sketch:
            tb.setVisible(in_sketch)


def _tell_sketch_tools(in_sketch):
    try:
        from hybriddesign.gui import sketch_tools
        if in_sketch:
            sketch_tools.ensure_hooks()
        else:
            sketch_tools.left_sketch()
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch tools not told about the mode (%s)\n" % exc)


_reopen_observer = None
_reopening = [False]
REOPEN_STATS = {"reopened": 0}


class HiddenParentEdit:
    def slotInEdit(self, vobj):
        try:
            sk = provider_object(vobj)
            if sk is None or sk.TypeId != "Sketcher::SketchObject":
                return
            sketch_session.begun(sk, again=_reopening[0])
        except Exception as exc:
            App.Console.PrintLog("[HD] the start of a sketch's edit was not noted: %s\n" % exc)
            return
        try:
            _go_to_it(sk)
        except Exception as exc:
            App.Console.PrintLog("[HD] the view does not go to the sketch %s: %s\n" % (sk.Label, exc))
        if _reopening[0]:
            return

        QtCore.QTimer.singleShot(0, lambda: _after_edit_start(sk))

    def slotResetEdit(self, vobj):
        try:
            sk = provider_object(vobj)
            if sk is None:
                return
            if not _reopening[0]:
                sketch_session.ended(sk)
        except Exception:
            return
        _close_left_sketch_dialog(sk)


def _warn_partial_in_place(obj, gdoc):
    try:
        doc = obj.Document
        if not doc.Partial:
            return
        msg = ("%s is loaded only partly (opened through %s), and %s was opened for editing before HD could load "
               "it: what you change here will NOT be saved. Leave the edit and start it again - HD loads the file "
               "fully as soon as a body of it is active (pick a face of the part)"
               % (doc.Label, gdoc.Document.Label, obj.Label))
        App.Console.PrintWarning("[HD] %s\n" % msg)
        from hybriddesign.gui import status
        status.show("HybridDesign: " + msg, 15000)
    except Exception as exc:
        App.Console.PrintLog("[HD] partial-file warning not shown: %s\n" % exc)


def _holder_of(obj):
    for name in list(App.listDocuments()):
        try:
            gdoc = Gui.getDocument(name)
            vp = gdoc.getInEdit() if gdoc is not None else None
            if vp is not None and provider_object(vp) is obj:
                return gdoc
        except Exception:
            continue
    return None


def _go_to_it(sk):
    gdoc = _holder_of(sk)
    if gdoc is None or gdoc.Document is sk.Document:
        return
    drawn = [g.toShape() for g in list(sk.Geometry) + list(sk.ExternalGeo)[2:]]
    if not drawn:
        return
    import Part
    from pivy import coin
    box = Part.Compound(drawn).optimalBoundingBox(False, False)
    if box.DiagonalLength < 1e-6:
        return
    from hybriddesign.gui import camera_move
    view = gdoc.ActiveView
    start = camera_move.pose(view)
    centre, half = gdoc.EditingTransform.multVec(box.Center), box.DiagonalLength / 2.0 / 3 ** 0.5
    ends = [c + side * half for side in (-1, 1) for c in centre]
    width, height = view.getSize()
    view.getCameraNode().viewBoundingBox(coin.SbBox3f(*ends), width / float(max(1, height)), 1.0)
    if view.isAnimationEnabled():
        end = camera_move.pose(view)
        camera_move.put(view.getCameraNode(), start)
        camera_move.play(view, start, end)


def _after_edit_start(sk):
    if _reopening[0]:
        return
    try:
        gdoc = _holder_of(sk)
        if gdoc is None:
            return
        if gdoc.Document is not sk.Document:
            from hybriddesign.gui import linked
            if linked._edit_start is None:
                _warn_partial_in_place(sk, gdoc)
            return
        _reopen_where_shown(gdoc, sk)
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch edit start not checked: %s\n" % exc)


def _reopen_where_shown(gdoc, sk):
    from hybriddesign.gui import linked
    top, path = gdoc.InEditInfo[:2]
    parts = linked.picked_parts(top, path)
    if not parts or not linked.hidden_at(*linked.own_place(parts[0][0])) or linked.through_link(top, path):
        return
    _body, root, prefix = parts[0]
    if linked.hidden_at(root, prefix):
        return
    _reopening[0] = True
    try:
        gdoc.resetEdit()
        gdoc.setEdit(root, 0, prefix + sk.Name + ".")
        REOPEN_STATS["reopened"] += 1
        App.Console.PrintLog("[HD] %s was opened at a hidden body: opened again where %s shows it\n"
                             % (sk.Label, root.getSubObject(prefix, retType=1).Label if prefix else root.Label))
    except Exception as exc:
        App.Console.PrintLog("[HD] %s not reopened: %s\n" % (sk.Label, exc))
    finally:
        _reopening[0] = False


def start():
    global _watcher, _save_observer, _reopen_observer
    if _reopen_observer is None:
        _reopen_observer = HiddenParentEdit()
        try:
            main_thread.add_gui_observer(_reopen_observer)
        except Exception as exc:
            _reopen_observer = None
            App.Console.PrintLog("[HD] hidden-container edit observer not installed: %s\n" % exc)
    try:
        from hybriddesign.gui import sketch_tools
        sketch_tools.apply()
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch tool defaults not applied: %s\n" % exc)
    if _save_observer is None:
        _save_observer = SaveObserver()
        try:
            main_thread.add_app_observer(_save_observer)
        except Exception as exc:
            _save_observer = None
            App.Console.PrintLog("[HD] save observer not installed: %s\n" % exc)
    guard_stock_toolbars()
    if _watcher is None:
        _watcher = Watcher()
    _watcher.start()


def stop():
    global _save_observer, _reopen_observer
    if _reopen_observer is not None:
        try:
            main_thread.remove_gui_observer(_reopen_observer)
        except Exception:
            pass
        _reopen_observer = None
    if _guard is not None:
        _guard.release()
    try:
        from hybriddesign.gui import sketch_tools
        sketch_tools.restore()
    except Exception as exc:
        App.Console.PrintLog("[HD] sketch tool defaults not restored: %s\n" % exc)
    if _watcher is not None:
        _watcher.stop()
    if _save_observer is not None:
        try:
            main_thread.remove_app_observer(_save_observer)
        except Exception:
            pass
        _save_observer = None


def _close_left_sketch_dialog(sk):
    for name in list(App.listDocuments()):
        try:
            gdoc = Gui.getDocument(name)
            if name == sk.Document.Name or gdoc is None or gdoc.getInEdit() is not None:
                continue
            dialog = Gui.Control.activeTaskDialog(gdoc)
            names = [w.metaObject().className() for w in dialog.getDialogContent()] if dialog is not None else []
            if any(n.startswith("SketcherGui::TaskSketcher") for n in names):
                Gui.Control.closeDialog(gdoc)
        except Exception as exc:
            App.Console.PrintLog("[HD] the dialog of the sketch %s was not closed in %s: %s\n" % (sk.Label, name, exc))


def finish_sketch():
    sk = editing_sketch()
    if sk is not None:
        in_place = sk.Document is not Gui.ActiveDocument.Document
        try:
            Gui.ActiveDocument.resetEdit()
        except Exception:
            pass
        try:
            sk.Document.recompute()
        except Exception:
            pass
        if in_place:
            from hybriddesign.gui import context_gui
            context_gui.recompute_viewer(sk.Document)
    return sk
