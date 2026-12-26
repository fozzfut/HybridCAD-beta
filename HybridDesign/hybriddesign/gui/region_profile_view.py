# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The GUI side of a region profile (hybriddesign/ops/regions.py): it is hidden again whenever something shows it."""
import FreeCAD as App


def hide_later(obj):
    if not App.GuiUp:
        return
    doc_name, name = obj.Document.Name, obj.Name

    def run():
        try:
            from hybriddesign.ops import regions
            doc = App.listDocuments().get(doc_name)
            found = doc.getObject(name) if doc is not None else None
            if not regions.is_region_profile(found) or not found.Visibility:
                return
            import FreeCADGui as Gui
            gdoc = Gui.getDocument(doc_name)
            was = gdoc.Modified if gdoc is not None else None
            found.Visibility = False
            if was is False and gdoc.Modified:
                gdoc.Modified = False
        except Exception as exc:
            App.Console.PrintLog("[HD] region profile not hidden after open: %s\n" % exc)

    from PySide import QtCore
    QtCore.QTimer.singleShot(0, run)
