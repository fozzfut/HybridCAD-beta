# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Open Original File: open the part file a component of the assembly links to, in a tab of its own."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import HDError

VIEW_TYPE = "Gui::View3DInventor"


def _linked_document(obj, home):
    try:
        if obj.Document is not home:
            return obj.Document
        linked = obj.getLinkedObject(True)
        if linked is not None and linked.Document is not home:
            return linked.Document
    except Exception:
        pass
    return None


def target_documents(selection=None):
    found, seen = [], set()
    for sel in (selection if selection is not None else Gui.Selection.getSelectionEx("", 0)):
        top = sel.Object
        home = top.Document
        for sub in (list(sel.SubElementNames) or [""]):
            chain = [top]
            if sub:
                try:
                    chain += [o for o in top.getSubObjectList(sub)[1:]]
                except Exception:
                    pass
            for obj in chain:
                doc = _linked_document(obj, home)
                if doc is not None:
                    if doc.Name not in seen:
                        seen.add(doc.Name)
                        found.append((doc, obj))
                    break
    return found


def offered():
    try:
        return bool(target_documents())
    except Exception:
        return False


def _views(gdoc):
    try:
        return list(gdoc.mdiViewsOfType(VIEW_TYPE))
    except Exception:
        return []


def load_full(doc, view_doc=None):
    from hybriddesign.gui import linked
    if not getattr(doc, "Partial", False):
        return doc

    clean = [n for n in App.listDocuments() if not Gui.getDocument(n).Modified]
    doc = linked.reload_full(doc, view_doc or App.ActiveDocument)
    for name in clean:
        try:
            gdoc = Gui.getDocument(name)
            if gdoc is not None and gdoc.Modified:
                gdoc.Modified = False
        except Exception:
            continue
    return doc


def open_document(doc):
    doc = load_full(doc, App.ActiveDocument)
    gdoc = Gui.getDocument(doc.Name)
    views = _views(gdoc)
    if views:
        view = views[0]
    else:
        view = gdoc.createView(VIEW_TYPE)
        try:
            view.viewIsometric()
            view.fitAll()
        except Exception:
            pass
    Gui.setActiveDocument(doc.Name)
    App.setActiveDocument(doc.Name)
    try:
        gdoc.ActiveView = view
    except Exception:
        pass
    _activate_tab(doc.Name)
    return doc


def _activate_tab(doc_name):
    from PySide import QtWidgets
    area = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    if area is None:
        return False
    label = App.getDocument(doc_name).Label
    for window in area.subWindowList():
        title = window.windowTitle() or (window.widget().windowTitle() if window.widget() else "")
        if title.split(" : ")[0].rstrip("*").strip() == label:
            area.setActiveSubWindow(window)
            return True
    return False


def run(ctx=None):
    targets = target_documents()
    if not targets:
        raise HDError("Select a component that is linked from another file",
                      "Open Original File opens the part file a link of the assembly points to; this pick lives in "
                      "the assembly itself")
    opened = []
    for doc, via in targets:
        via_label = via.Label
        doc = open_document(doc)
        opened.append(doc)
        App.Console.PrintLog("[HD] Open Original File: %s (via %s)\n" % (doc.FileName, via_label))
    try:
        from hybriddesign.gui import status
        status.show(
            "HybridDesign: opened %s" % ", ".join(d.Label for d in opened), 8000)
    except Exception:
        pass
    return opened
