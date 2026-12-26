# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The result of Interference in a window (ops/interference.py): which parts overlap, by how much, at how many places."""
import FreeCAD as App
import FreeCADGui as Gui

SELECTED = 60


def rows(clashes):
    found = {}
    for a, b, volume in clashes:
        if (b.label, b.path) < (a.label, a.path):
            a, b = b, a
        found.setdefault((a.label, b.label, float("%.4g" % volume)), []).append((a, b))
    return [(a, b, volume, pairs) for (a, b, volume), pairs in sorted(found.items(), key=lambda r: (-r[0][2], r[0][:2]))]


def select(doc, pairs):
    from hybriddesign.gui import linked
    if doc.Name not in App.listDocuments():
        return
    done = set()
    with linked.quiet():
        Gui.Selection.clearSelection()
        for part in (p for pair in pairs for p in pair):
            if (part.root.Name, part.sub) not in done and len(done) < SELECTED:
                done.add((part.root.Name, part.sub))
                Gui.Selection.addSelection(doc.Name, part.root.Name, part.sub)


def show(doc, clashes, checked):
    from PySide import QtCore, QtWidgets
    table = rows(clashes)
    dlg = QtWidgets.QDialog(Gui.getMainWindow())
    dlg.setAttribute(QtCore.Qt.WA_DeleteOnClose)
    dlg.setObjectName("HD_InterferenceResult")
    dlg.setWindowTitle("Interference - %s (%d among %d parts)" % (doc.Label, len(clashes), checked))
    grid = QtWidgets.QTableWidget(len(table), 4, dlg)
    grid.setHorizontalHeaderLabels(["Part", "Overlaps", "Volume, mm³", "Places"])
    grid.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    grid.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    for i, (a, b, volume, pairs) in enumerate(table):
        for j, text in enumerate((a, b, "%.4g" % volume, str(len(pairs)))):
            item = QtWidgets.QTableWidgetItem(text)
            if j < 2:
                item.setToolTip(" / ".join(pairs[0][j].path))
            grid.setItem(i, j, item)
    header = grid.horizontalHeader()
    for j, how in enumerate(("Stretch", "Stretch", "ResizeToContents", "ResizeToContents")):
        header.setSectionResizeMode(j, getattr(QtWidgets.QHeaderView, how))

    def pick(*_):
        chosen = sorted({index.row() for index in grid.selectedIndexes()})
        if chosen:
            select(doc, [pair for i in chosen for pair in table[i][3]])

    def go(*_):
        pick()
        Gui.SendMsgToActiveView("ViewSelection")
    grid.itemSelectionChanged.connect(pick)
    grid.itemDoubleClicked.connect(go)
    close = QtWidgets.QPushButton("Close", dlg)
    close.clicked.connect(dlg.close)
    layout = QtWidgets.QVBoxLayout(dlg)
    layout.addWidget(grid)
    layout.addWidget(close, 0, QtCore.Qt.AlignRight)
    dlg.resize(720, 340)
    dlg.show()
    return dlg
