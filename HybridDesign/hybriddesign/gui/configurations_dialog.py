# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HD_Configurations: the design's configurations in a small window - apply one, save the current values as one, delete one (ops/configurations.py)."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import HDError


def _step(doc, title, fn):
    doc.openTransaction(title)
    try:
        out = fn()
        doc.commitTransaction()
        return out
    except Exception:
        doc.abortTransaction()
        raise


def run():
    from PySide import QtWidgets
    from hybriddesign.ops import configurations as cf
    doc = App.ActiveDocument
    if doc is None:
        raise HDError("Open a design first")
    cf.holder(doc)
    dlg = QtWidgets.QDialog(Gui.getMainWindow())
    dlg.setWindowTitle("Configurations - %s" % doc.Label)
    lay = QtWidgets.QVBoxLayout(dlg)
    lst = QtWidgets.QListWidget(dlg)
    lay.addWidget(lst)
    note = QtWidgets.QLabel(dlg)
    note.setWordWrap(True)
    lay.addWidget(note)
    row = QtWidgets.QHBoxLayout()
    b_apply = QtWidgets.QPushButton("Apply", dlg)
    b_save = QtWidgets.QPushButton("Save current as...", dlg)
    b_del = QtWidgets.QPushButton("Delete", dlg)
    b_close = QtWidgets.QPushButton("Close", dlg)
    for b in (b_apply, b_save, b_del, b_close):
        row.addWidget(b)
    lay.addLayout(row)

    def fill():
        lst.clear()
        act = cf.active(doc)
        for name in cf.names(doc):
            lst.addItem(name + ("   (active)" if name == act else ""))
        note.setText("Each configuration is a set of the values of the design's parameters (%s)."
                     % cf.holder(doc).Label)

    def current():
        item = lst.currentItem()
        return item.text().replace("   (active)", "") if item is not None else None

    def apply():
        name = current()
        if not name:
            return
        changed = _step(doc, "HD Apply Configuration", lambda: cf.apply(doc, name))
        note.setText("%s applied: %s" % (name, ", ".join(changed) or "nothing changed"))
        fill()

    def save():
        name, ok = QtWidgets.QInputDialog.getText(dlg, "Save configuration", "Name of the configuration:")
        if ok and name.strip():
            _step(doc, "HD Save Configuration", lambda: cf.capture(doc, name))
            fill()

    def delete():
        name = current()
        if name:
            _step(doc, "HD Delete Configuration", lambda: cf.remove(doc, name))
            fill()

    b_apply.clicked.connect(apply)
    lst.itemDoubleClicked.connect(lambda _i: apply())
    b_save.clicked.connect(save)
    b_del.clicked.connect(delete)
    b_close.clicked.connect(dlg.close)
    fill()
    dlg.resize(420, 320)
    dlg.show()
    return dlg
