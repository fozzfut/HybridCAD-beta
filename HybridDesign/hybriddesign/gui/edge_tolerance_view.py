# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HD_EdgeTolerance ("Check Edge Tolerances"): the certified edge-tolerance check as a command."""
import FreeCAD as App

from hybriddesign import HDError
from hybriddesign.ops import edge_tolerance as et


DIALOG_MIN_USES = et.DIALOG_MIN_USES


def _shape_of(obj):
    sh = getattr(obj, "Shape", None)
    return sh if sh is not None and not sh.isNull() and sh.Edges else None


def targets(doc, picks):
    from hybriddesign.ops import context
    by_owner, order = {}, []
    for p in picks:
        if p.element.startswith("Edge") and p.element[4:].isdigit() and _shape_of(p.owner) is not None:
            if p.owner.Name not in by_owner:
                by_owner[p.owner.Name] = (p.owner, set())
                order.append(p.owner.Name)
            by_owner[p.owner.Name][1].add(int(p.element[4:]))
    if by_owner:
        return [(by_owner[n][0], sorted(by_owner[n][1])) for n in order]
    whole = []
    for p in picks:
        if not p.element and _shape_of(p.owner) is not None and p.owner.Name not in [o.Name for o, _e in whole]:
            whole.append((p.owner, None))
    if whole:
        return whole
    body = context.view_body(doc)
    if body is not None and _shape_of(body) is not None:
        return [(body, None)]
    return []


def _ask(title, text):
    import FreeCADGui as Gui
    from PySide import QtWidgets
    box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, title, text,
                                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, Gui.getMainWindow())
    box.setDefaultButton(QtWidgets.QMessageBox.No)
    return box.exec_() == QtWidgets.QMessageBox.Yes


class _Progress:
    MIN_MS = et.MIN_DIALOG_MS
    TITLE = "Check Edge Tolerances - running"

    def __init__(self, total, title):
        import FreeCADGui as Gui
        from PySide import QtWidgets, QtCore
        self._app = QtWidgets.QApplication.instance()
        self.dlg = QtWidgets.QProgressDialog(title, "Cancel", 0, total, Gui.getMainWindow())
        self.dlg.setWindowTitle(self.TITLE)
        self.dlg.setWindowModality(QtCore.Qt.WindowModal)
        self.dlg.setMinimumDuration(self.MIN_MS)
        self.dlg.setValue(0)

    def __call__(self, done, total, row):
        self.dlg.setValue(done)
        self._app.processEvents()
        return not self.dlg.wasCanceled()

    def close(self):
        self.dlg.close()


def check_targets(pairs, ask=_ask, progress_factory=_Progress, echo=None):
    echo = echo or App.Console.PrintMessage
    certs = []
    try:
        total_uses = 0
        for obj, edges in pairs:
            c = et.Certifier(obj.Shape)
            certs.append((obj, edges, c))
            total_uses += c.plan(edges).n_uses
        est = total_uses * et.EST_MS_PER_USE / 1000.0
        if total_uses > et.WARN_USES:
            n_edges = sum(c.plan(e).n_edges for _o, e, c in certs)
            if not ask("Check Edge Tolerances",
                       "The check will take a while: %d edges, %d face uses, about %.0f s (estimate). "
                       "The certified check costs tens of times more than an ordinary one. It can be stopped with "
                       "Cancel. Continue?" % (n_edges, total_uses, est)):
                echo("[HD] Check Edge Tolerances: cancelled before it started\n")
                return []
        results = []
        done_before = 0
        progress = progress_factory(total_uses, "Check Edge Tolerances") if total_uses >= DIALOG_MIN_USES else None
        try:
            for obj, edges, c in certs:
                base = done_before

                def cb(done, total, row, base=base):
                    if progress is None:
                        return True
                    return progress(base + done, total_uses, row)

                rep = c.run(edges, progress=cb)
                results.append((obj, rep))
                done_before += len(rep.rows)
                if rep.cancelled:
                    break
        finally:
            if progress is not None:
                progress.close()
        return results
    finally:
        for _o, _e, c in certs:
            c.close()


def mark(doc, results):
    import FreeCADGui as Gui
    Gui.Selection.clearSelection()
    n = 0
    for obj, rep in results:
        for e in rep.edges_with(*et.OFFENDING):
            Gui.Selection.addSelection(doc.Name, obj.Name, "Edge%d" % e)
            n += 1
    return n


def run_edge_tolerance(ctx):
    doc = ctx["doc"]
    ok, why = et.available()
    if not ok:
        raise HDError("Check Edge Tolerances is not available", why)
    pairs = targets(doc, ctx.get("selection") or [])
    if not pairs:
        raise HDError("Nothing to check", "Select edges or a body, or make a body active")
    results = check_targets(pairs)
    for obj, rep in results:
        for line in et.summary_lines(rep, obj.Label):
            App.Console.PrintMessage("[HD] " + line + "\n")
    if results:
        n = mark(doc, results)
        if n:
            App.Console.PrintMessage("[HD] %d edge(s) selected: not ok\n" % n)
        from hybriddesign.gui.commands import on_status
        on_status("Check Edge Tolerances%s: %s, %s" % (
            " (cancelled, not every edge checked)" if any(rep.cancelled for _obj, rep in results) else "",
            ", ".join("%d edges of %s" % (len(rep.edge_rows()), obj.Label) for obj, rep in results),
            "%d not ok - selected, the list is in the Report view" % n if n else "none found that is not ok"))
