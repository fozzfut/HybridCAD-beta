# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Working with the history of a part its own file shows at several places changes the part that is selected, that one alone."""
import FreeCAD as App

from hybriddesign.ops import context

POLL_MS = 120
_edit = {"state": None, "timer": None}
STATS = {"parted": 0, "taken back": 0}


def _place(obj, root, path):
    from hybriddesign.gui import linked, occurrence_only
    if obj is None or root is None or root.Document is not obj.Document:
        return None
    body = context.body_of(obj)
    if body is None or body is obj:
        return None
    prefix = linked.body_path(root, path or "", body)
    if prefix is None or not linked.through_link(root, prefix):
        return None
    places = occurrence_only.places_in_file(body)
    return (body, prefix, places) if places > 1 else None


def part(obj, root, path):
    from hybriddesign.gui import occurrence_only, selection
    found = _place(obj, root, path)
    if found is None:
        return None
    _body, prefix, _places = found
    parting = occurrence_only.for_delete(obj.Document, [obj], [selection.pick_of(root, prefix + obj.Name + ".")])
    if parting is None:
        return None

    def go():
        copy = parting()[0]
        STATS["parted"] += 1
        return copy, prefix + copy.Name + "."
    return go


def said(what, root, path, places):
    from hybriddesign.gui import status
    link = root.getSubObject(path[:path.rstrip(".").rfind(".") + 1], retType=1) if "." in path.rstrip(".") else root
    others = places - 1
    text = "%s: only %s changes, it has a history of its own now; the other %splace%s stay%s as %s (Undo takes it back)" % (
        what, link.Label, "" if others == 1 else "%d " % others, "" if others == 1 else "s", "s" if others == 1 else "",
        "it is" if others == 1 else "they are")
    App.Console.PrintMessage("[HD] %s\n" % text)
    status.show("HybridDesign: " + text, 12000)


def before_edit(obj, root, path):
    import FreeCADGui as Gui
    from hybriddesign.gui import context_gui, xundo
    if _edit["state"] is not None:
        _finish()
    found, go = _place(obj, root, path), part(obj, root, path)
    if go is None:
        return obj, path
    doc, gdoc = obj.Document, Gui.getDocument(obj.Document.Name)
    xundo.release(doc)
    state = {"doc": doc.Name, "at": xundo.position(doc), "name": "HD Edit " + obj.Label, "modified": gdoc.Modified,
             "place": (root.Name, path), "open": False}
    tx = context_gui.Transaction(doc, state["name"])
    try:
        tx.begin()
        copy, there = go()
        tx.commit()
    except Exception:
        tx.abort()
        raise
    _edit["state"] = state
    said("Edit " + obj.Label, root, there, found[2])
    return copy, there


def opened():
    if _edit["state"] is None:
        return
    _edit["state"]["open"] = True
    from PySide import QtCore
    if _edit["timer"] is None:
        _edit["timer"] = QtCore.QTimer()
        _edit["timer"].setInterval(POLL_MS)
        _edit["timer"].timeout.connect(_poll)
    _edit["timer"].start()


def editing():
    return _edit["state"]["doc"] if _edit["state"] is not None else None


def _poll():
    import FreeCADGui as Gui
    from PySide import QtWidgets
    state = _edit["state"]
    if state is None:
        _edit["timer"].stop()
        return
    doc = App.listDocuments().get(state["doc"])
    if doc is not None:
        if any(d.Recomputing for d in App.listDocuments().values()) or Gui.Control.activeDialog() \
                or QtWidgets.QApplication.activeModalWidget() is not None or Gui.getDocument(doc.Name).getInEdit() is not None:
            return
    _finish()


def _finish():
    import FreeCADGui as Gui
    from hybriddesign.gui import xundo
    state, _edit["state"] = _edit["state"], None
    if _edit["timer"] is not None:
        _edit["timer"].stop()
    doc = App.listDocuments().get(state["doc"]) if state is not None else None
    if doc is None:
        return
    try:
        xundo.release(doc)
        count = xundo.committed_since(doc, state["at"])
        if count is None:
            return
        if count > 1:
            xundo.join(doc, count, state["name"])
            return
        xundo.take_back(doc, state["at"])
        STATS["taken back"] += 1
        if doc.isTouched():
            doc.recompute()
        Gui.getDocument(doc.Name).Modified = state["modified"]
        root = doc.getObject(state["place"][0])
        if root is not None and not Gui.Selection.getSelectionEx("", 0):
            Gui.Selection.addSelection(doc.Name, root.Name, state["place"][1])
    except Exception as exc:
        App.Console.PrintError("[HD] the edit at one place was not closed: %s\n" % exc)
