# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Combine: the Combine panel on a Combine that is there (ops/combine.change, edit_of.py): another operation, a tool more or one less."""
from hybriddesign.gui.panels.combine_panel import CombinePanel, OPERATION_BUTTONS
from hybriddesign.gui.panels.edit_of import EditOf
from hybriddesign.ops import combine, context


class CombineEditPanel(EditOf, CombinePanel):
    title = "Edit Combine"
    icon_name = "HD_Combine"

    def build(self, form):
        super().build(form)
        self.target.setEnabled(False)
        self.hide_rows(self.new_component)

    def prefill(self, picks):
        was = combine.read(self.feature)
        self.put(self.target, [(context.body_of(self.feature), "")])
        self.put(self.tools, [(tool, "") for tool in was["tools"]])
        self.operation.setCurrentIndex([label.lower() for label, _tip, _icon in OPERATION_BUTTONS].index(was["operation"]))
        self.set_active_field(None)
        self.refresh_status()

    def check_tool(self, pick):
        body = context.body_of(pick.owner)
        if body is not None and self.feature in body.OutListRecursive:
            return "%s is made of %s: pick a body that is there before it" % (body.Label, self.feature.Label)
        return super().check_tool(pick)

    def change(self):
        with self.working():
            combine.change(self.feature, self.operation.value().lower(), self.tool_list(self.target_body()),
                           keep_tools=self.keep.isChecked())


def open(ctx):
    CombineEditPanel(ctx).show()
