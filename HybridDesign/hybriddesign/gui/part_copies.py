# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Ctrl+C and Ctrl+V of a part: the copy is placed with Move/Copy."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import HDError
from hybriddesign.gui import selection, shown_parts, status
from hybriddesign.ops import context

_held = []


def _is_part(pick):
    owner = pick.owner.getLinkedObject(True)
    if not pick.element:
        return context.is_body(owner) or context.is_container(owner)
    return not owner.isDerivedFrom("Sketcher::SketchObject") and (context.body_of(owner) is not None
                                                                  or owner.isDerivedFrom("Part::Feature"))


def copy():
    from hybriddesign.gui import sketchmode
    if sketchmode.editing_sketch() is not None:
        Gui.runCommand("Sketcher_CopyClipboard")
        return
    picks = selection.picks()
    if not picks:
        status.show("HybridDesign: Copy: select a part first", 5000)
        return
    if not all(_is_part(p) for p in picks):
        del _held[:]
        Gui.runCommand("Std_Copy")
        return
    _held[:] = [(p.root.Document.Name, p.root.Name, p.path) for p in picks]
    names = list(dict.fromkeys(shown_parts.part_name(p) for p in picks))
    status.show("HybridDesign: %s copied. Ctrl+V places the copy" % ", ".join(names), 8000)


def paste():
    from hybriddesign.gui import sketchmode
    if sketchmode.editing_sketch() is not None:
        Gui.runCommand("Sketcher_PasteClipboard")
        return
    if not _held:
        if Gui.Command.get("Std_Paste").isActive():
            Gui.runCommand("Std_Paste")
        else:
            status.show("HybridDesign: Paste: nothing is copied. Select a part and press Ctrl+C", 5000)
        return
    rows = [(App.listDocuments().get(d), o, path) for d, o, path in _held]
    there = [(doc.getObject(o), path) for doc, o, path in rows if doc is App.ActiveDocument and doc is not None
             and doc.getObject(o) is not None and (not path or doc.getObject(o).getSubObject(path, retType=1) is not None)]
    if not there:
        raise HDError("What was copied is not in this file", "A part goes into another file with Insert Component")
    from hybriddesign.gui.panels import move_panel
    Gui.Selection.clearSelection()
    for obj, path in there:
        Gui.Selection.addSelection(obj.Document.Name, obj.Name, path)
    move_panel.AS_COPY[0] = True
    try:
        Gui.runCommand("HD_Move")
    finally:
        move_panel.AS_COPY[0] = False
