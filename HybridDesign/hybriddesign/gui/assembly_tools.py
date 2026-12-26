# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""FreeCAD's tools that work on an assembly in EDIT: Exploded View and Create Simulation (Drive Joints) run from HybridDesign's ribbon, the editor of a joint."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import HDError, main_thread
from hybriddesign.ops import context, joints, solids

MOVING = ("Revolute", "Slider", "Cylindrical")


_state = {"edit": None, "timer": None}
_observer = [None]


def picked_assembly(doc):
    from hybriddesign.gui import selection
    for pick in selection.picks(doc):
        root = getattr(pick, "root", None)
        if root is None or root.Document is not doc:
            continue
        chain = [root] + [o for o in root.getSubObjectList(pick.path or "") if o is not None and o.Document is doc]
        for obj in reversed(chain):
            found = context.nearest_assembly(obj)
            if found is not None:
                return found
    return context.main_assembly(doc)


def _check(name, assembly):
    _joint, utils = joints._mods()
    if utils.number_of_components_in(assembly) < 2:
        raise HDError("%s has fewer than two parts" % assembly.Label, "Create or insert the parts first")
    if name == "HD_DriveJoints" and not utils.getJointsOfType(assembly, list(MOVING)):
        raise HDError("%s has no joint to drive" % assembly.Label,
                      "Drive Joints moves Revolute, Slider and Cylindrical joints: make one with Joint first")


def enter(alias):
    doc = App.ActiveDocument
    _joint, utils = joints._mods()
    leave()
    editing = utils.activeAssembly()
    assembly = editing or picked_assembly(doc)
    if assembly is None:
        raise HDError("There is no assembly in %s" % doc.Label,
                      "Make the bodies components first: Transform to Component, or New Component")
    _check(alias.name, assembly)
    if editing is not None:
        return
    gdoc = Gui.getDocument(doc.Name)
    was = _active(gdoc)
    top, path = next(((t, p) for t, p in assembly.Parents if t.Document is doc), (None, ""))
    if top is None:
        gdoc.setEdit(assembly.Name)
    else:
        gdoc.setEdit(top, 0, path)
    if utils.activeAssembly() is None:
        gdoc.resetEdit()
        raise HDError("%s could not be opened for %s" % (assembly.Label, alias.text))
    _state["edit"] = was


def _active(gdoc):
    from hybriddesign.gui import linked, tree_fold
    doc = gdoc.Document
    return doc.Name, linked.active_body(gdoc), solids.active_state(doc), tree_fold.known(doc.Name, "assembly")


def ran(alias):
    if _state["edit"] is not None:
        _wait()


def _wait():
    from PySide import QtCore
    if _state["timer"] is None:
        timer = _state["timer"] = QtCore.QTimer()
        timer.setInterval(150)
        timer.timeout.connect(_look)
    _state["timer"].start()
    _look()


def _look():
    if Gui.Control.activeDialog():
        return
    _state["timer"].stop()
    leave()


def leave():
    from hybriddesign.gui import linked
    held, _state["edit"] = _state["edit"], None
    if held is None or held[0] not in App.listDocuments():
        return
    gdoc = Gui.getDocument(held[0])
    try:
        _end(gdoc)
        _name, (body, top, path), state, assembly = held
        solids.restore_active(gdoc.Document, state)
        if body is not None:
            linked.activate(gdoc, body, top, path)
        if assembly is not None:
            context._set_active_obj(gdoc.Document, "assembly", assembly)
    except Exception as exc:
        App.Console.PrintLog("[HD] the assembly's edit was not left: %s\n" % exc)


def in_edit(gdoc):
    if gdoc is None or gdoc.getInEdit() is None:
        return None
    obj = context._active_obj(gdoc.Document, "assembly")
    return obj if obj is not None and context.is_assembly(obj) and obj.ViewObject.isInEditMode() else None


def _end(gdoc):
    if in_edit(gdoc) is not None:
        context._set_active_obj(gdoc.Document, "assembly", None)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def step_out():
    from hybriddesign.gui import commands
    if _state["edit"] is not None and not Gui.Control.activeDialog():
        leave()
    gdoc = Gui.ActiveDocument
    assembly = in_edit(gdoc)
    if assembly is None or Gui.Control.activeDialog():
        return
    picked = commands._selection_paths()
    _end(gdoc)
    context._set_active_obj(gdoc.Document, "assembly", assembly)
    commands._restore_selection(picked)


class _Observer(object):
    def slotInEdit(self, vobj):
        if _state["edit"] is None and hasattr(vobj, "isInEditMode") and Gui.ActiveDocument is not None:
            from PySide import QtCore
            was = _active(Gui.ActiveDocument)
            QtCore.QTimer.singleShot(0, lambda: _opened(was))


def _opened(was):
    gdoc = Gui.ActiveDocument
    if _state["edit"] is None and Gui.Control.activeDialog() and gdoc is not None and gdoc.Document.Name == was[0] \
            and in_edit(gdoc) is not None and Gui.activeWorkbench().name() == "HybridDesignWorkbench":
        _state["edit"] = was
        _wait()


def start():
    if _observer[0] is None:
        _observer[0] = _Observer()
        main_thread.add_gui_observer(_observer[0])


def stop():
    observer, _observer[0] = _observer[0], None
    if observer is not None:
        main_thread.remove_gui_observer(observer)
