# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Pick geometry for Project without leaving the native Sketcher editor."""
from hybriddesign import HDError
from hybriddesign.gui import region_hover, sketch_pick, sketchmode
from hybriddesign.gui.panels.floating import FloatingPanel


class ProjectPanel(FloatingPanel):
    title = "Project"
    icon_name = "HD_Sketch_Project"
    closes_with_sketch = True
    takes_shown_parts = True

    def __init__(self, ctx):
        self.sketch = sketchmode.editing_sketch()
        ctx["commit"] = lambda: None
        super().__init__(ctx)

    def build(self, form):
        self.geometry = self.picker("Select geometry", multiple=True, kinds=("Edge", "Vertex", "Face"))
        form.addRow("Geometry", self.geometry)

    def _open_host(self):
        super()._open_host()
        sketch_pick.reach_model(True)
        region_hover.follow("panel", lambda: [])

    def _close_host(self):
        sketch_pick.reach_model(False)
        region_hover.release("panel")
        super()._close_host()

    def prefill(self, picks):
        self.geometry.add_picks(picks)
        self.set_active_field(self.geometry)

    def validate(self):
        if sketchmode.editing_sketch() is not self.sketch:
            return "Open the sketch to project geometry"
        if not self.geometry.items:
            return "Select edges, vertices or faces in the view or model tree, then press OK"
        if any(p.owner is self.sketch for p in self.geometry.items):
            return "Select geometry outside the sketch being edited"
        return ""

    def selection_changed(self):
        self.refresh_ok()

    def apply(self):
        missing = self.validate()
        if missing:
            raise HDError(missing)
        from hybriddesign.gui import commands
        ctx = dict(self.ctx, selection=list(self.geometry.items))
        commands.apply_project(ctx)
