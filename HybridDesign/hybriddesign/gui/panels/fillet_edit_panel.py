# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Fillet and Edit Chamfer: HybridDesign's panel on a Fillet or a Chamfer that FreeCAD's own command made (ops/stock_blend.py)."""
import FreeCAD as App

from hybriddesign import HDError
from hybriddesign.gui.panels.fillet_panel import ChamferPanel, FilletPanel, Row
from hybriddesign.ops import edge_id, fillet_convert, fillet_feature, stock_blend


class _Stock(object):
    def edits(self, feature):
        return stock_blend.read(feature) is not None

    def build(self, form):
        super().build(form)
        self.form.setWindowTitle("Edit %s" % self.feature.Label)
        for widget in (self.through, self.into):
            widget.setVisible(False)

    def rows_there(self):
        shape = self.feature.BaseFeature.Shape
        return [Row("" if name.startswith("?") else name, edge_id.of_name(shape, name),
                    note="%s is gone" % name[1:] if name.startswith("?") else "") for name in stock_blend.read(self.feature)]

    def write(self, names, radii, common):
        stock, own = self.feature, any(r and abs(r - common) > 1e-9 for r in radii)
        if not own:
            was = stock_blend.change(stock, names, common)
            self.follow(stock, radius=self.size)
            self.doc.recompute()
            why = fillet_feature.error(stock)
            if not why or self.chamfer:
                return
            stock_blend.restore(stock, was)
            self.doc.recompute()
            App.Console.PrintLog("[HD] %s: FreeCAD's fillet does not build these edges (%s)\n" % (stock.Label, why))
        elif self.chamfer:
            raise HDError("The edges of %s have one distance" % stock.Label,
                          "Take the edge out here and make a Chamfer of its own for it")
        self.feature = fillet_convert.convert(self.body, stock, transaction=False)
        from hybriddesign.gui import fillet_view
        fillet_view.attach(self.feature)
        super().write(names, radii, common)


class FilletEditPanel(_Stock, FilletPanel):
    pass


class ChamferEditPanel(_Stock, ChamferPanel):
    size = "Size"


def open(ctx):
    feature = ctx["edit_feature"]
    (FilletEditPanel if feature.TypeId == "PartDesign::Fillet" else ChamferEditPanel)(ctx, feature).show()
