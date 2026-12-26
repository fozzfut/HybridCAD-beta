# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HD_BOM: the design's bill of materials in a window (ops/bom.py) - a table, and Save CSV."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import HDError


def run():
    from PySide import QtWidgets
    from hybriddesign.ops import bom
    doc = App.ActiveDocument
    if doc is None:
        raise HDError("Open a design first")
    table = bom.rows(doc)
    dlg = QtWidgets.QDialog(Gui.getMainWindow())
    dlg.setWindowTitle("Bill of materials - %s (%d parts, %d pieces)"
                       % (doc.Label, len(table), sum(r["quantity"] for r in table)))
    lay = QtWidgets.QVBoxLayout(dlg)
    grid = QtWidgets.QTableWidget(len(table), 5, dlg)
    grid.setHorizontalHeaderLabels(["Part", "File", "Qty", "Material", "Volume, mm³"])
    for i, r in enumerate(table):
        for j, key in enumerate(("part", "file", "quantity", "material", "volume")):
            item = QtWidgets.QTableWidgetItem(str(r[key]))
            grid.setItem(i, j, item)
    grid.resizeColumnsToContents()
    grid.setSortingEnabled(True)
    lay.addWidget(grid)
    row = QtWidgets.QHBoxLayout()
    save = QtWidgets.QPushButton("Save CSV...", dlg)
    close = QtWidgets.QPushButton("Close", dlg)
    row.addStretch(1)
    row.addWidget(save)
    row.addWidget(close)
    lay.addLayout(row)

    def do_save():
        import os

        start = (os.path.splitext(doc.FileName)[0] + "-BOM.csv" if doc.FileName else
                 os.path.join(os.path.expanduser("~"), "BOM.csv"))
        path, _ = QtWidgets.QFileDialog.getSaveFileName(dlg, "Save the bill of materials", start, "CSV (*.csv)")
        if path:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write(bom.csv_text(table))
            App.Console.PrintMessage("[HD] Bill of materials saved: %s\n" % path)

    save.clicked.connect(do_save)
    close.clicked.connect(dlg.close)
    dlg.resize(720, 420)
    dlg.show()
    return dlg
