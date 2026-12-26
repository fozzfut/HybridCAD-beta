# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Split Body: the Split Body panel on a split that is there (ops/split.change, gui/feature_view.py)."""
from hybriddesign.gui import selection
from hybriddesign.gui.panels.split_panel import FrozenToolPick, SplitPanel, tool_ref
from hybriddesign.ops import context, split, visibility


class HeldTool(FrozenToolPick):
    __slots__ = ("said",)

    def __init__(self, feature, tool):
        super().__init__(selection.Pick(feature, feature, "", ""), tool)
        self.said = tool.label


class SplitEditPanel(SplitPanel):
    title = "Edit Split Body"

    def __init__(self, ctx):
        self.feature, self._shown = ctx["edit_feature"], None
        super().__init__(ctx)
        self._shown = visibility.roll_back(self.feature)

    def build(self, form):
        super().build(form)
        self.form.setWindowTitle("Edit %s" % self.feature.Label)
        self.body.setEnabled(False)

    def prefill(self, picks):
        body, tool = context.body_of(self.feature), split.tool_of(self.feature)
        self.body.items = [selection.Pick(body, body, "", "")]
        self.body.refresh()
        self.extend.setChecked(self.feature.Extend)
        if isinstance(tool, split.FrozenTool):
            held = HeldTool(self.feature, tool)
        else:
            obj, element = tool if isinstance(tool, tuple) else (tool, "")
            held = selection.Pick(obj, obj, element, element)
        self.tool.items = [held]
        self.tool.refresh()
        self._had = self._tool_key()
        self.set_active_field(None)
        self.refresh_status()
        self.schedule_preview()

    def _tool_key(self):
        pick = self.tool.first
        return None if pick is None else (pick.owner.Document.Name, pick.owner.Name, pick.element or "",
                                          pick.tool.serial if isinstance(pick, FrozenToolPick) else None)

    def broken_base(self, body):
        return ""

    def check_tool(self, pick):
        if not isinstance(pick, FrozenToolPick) and (pick.owner is self.feature
                                                     or self.feature in pick.owner.OutListRecursive):
            return "%s is made of what %s splits: pick something that is there before it" % (pick.owner.Label,
                                                                                              self.feature.Label)
        return super().check_tool(pick)

    def refresh_status(self, *args):
        if not isinstance(self.tool.first, HeldTool):
            return super().refresh_status(*args)
        self.refresh_ok()
        if not self.validate():
            self.set_status("%s is split with %s" % (context.body_of(self.feature).Label, self.tool.first.said))

    def _draw_as_it_was(self):
        shown, self._shown = self._shown, None
        if shown is not None:
            visibility.put_back(self.feature, shown)

    def cleanup(self):
        super().cleanup()
        self._draw_as_it_was()

    def apply(self):
        tool = None if self._tool_key() == self._had else tool_ref(self.tool.first)
        self._draw_as_it_was()
        self.open_step()
        try:
            split.change(self.feature, tool, extend=self.extend.isChecked())
        except Exception:
            self.ctx["abort"]()
            self._shown = visibility.roll_back(self.feature)
            raise


def open(ctx, feature=None):
    if feature is not None:
        ctx["edit_feature"] = feature
    SplitEditPanel(ctx).show()
