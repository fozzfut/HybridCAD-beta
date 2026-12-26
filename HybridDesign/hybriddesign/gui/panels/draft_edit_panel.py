# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Draft: the Draft panel on a draft that is there (ops/draft.change, edit_of.py)."""
from hybriddesign import HDError
from hybriddesign.gui.panels.draft_panel import DraftPanel
from hybriddesign.gui.panels.edit_of import EditOf
from hybriddesign.ops import context, draft, geometry, shell


class DraftEditPanel(EditOf, DraftPanel):
    title = "Edit Draft"

    def prefill(self, picks):
        was, base = draft.read(self.feature), self.feature.BaseFeature
        self.put(self.faces, [(base, name) for name in was["faces"] if not name.startswith("?")])
        self.put(self.plane, [was["plane"]] if not was["plane"][1].startswith("?") else [])
        self.angle.hd_set(was["angle"])
        self.flip.setChecked(was["flip"])
        self.set_active_field(None if self.faces.items and self.plane.items else self.faces if not self.faces.items else self.plane)
        self.schedule_preview()

    def _on_base(self, pick):
        base = self.feature.BaseFeature
        if pick.owner is base:
            return pick.element
        found = str(shell.follow_faces(pick.owner, base, [pick.element])[0])
        if found.startswith("?"):
            raise HDError("%s of %s is not a face of %s" % (pick.element, pick.owner.Label, base.Label),
                          "Pick a face of the body as it is shown now")
        return found

    def target(self):
        body, names = context.body_of(self.feature), []
        for pick in self.faces.items:
            if context.body_of(pick.owner) is not body:
                raise HDError("Draft works on one body at a time", "Pick faces of %s only" % body.Label)
            name = self._on_base(pick)
            if name not in names:
                names.append(name)
        pick = self.plane.first
        plane = None if pick is None else (self.feature.BaseFeature, self._on_base(pick)) \
            if pick.element.startswith("Face") and context.body_of(pick.owner) is body else (pick.owner, pick.element or "")
        return body, names, plane

    def face_of(self, _body, name):
        return geometry.global_shape(self.feature.BaseFeature, name)

    def built(self, body, names, plane, angle, flip):
        return draft.preview(body, names, plane, angle, flip, tip=self.feature.BaseFeature)

    def change(self):
        _body, names, plane = self.target()
        draft.change(self.feature, names, plane, self.angle.hd_value(), self.flip.isChecked())
        self.follow(self.feature, angle="Angle")


def open(ctx):
    DraftEditPanel(ctx).show()
