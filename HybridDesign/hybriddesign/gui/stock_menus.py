# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""One Delete, one Copy and one Paste in FreeCAD's menus: ours, while the HybridDesign workbench is active."""
import FreeCADGui as Gui

OURS = {"Std_Delete": "HD_Delete", "Std_Copy": "HD_Copy", "Std_Paste": "HD_Paste", "Std_ToggleSuppress": "HD_ToggleSuppress"}
_entries = None


class _Entries:
    def modifyContextMenu(self, _recipient):
        from hybriddesign.gui import linked
        if not linked.in_our_workbench():
            return []
        return [step for stock, own in OURS.items() for step in ({"insert": own, "menuItem": stock}, {"remove": stock})]

    def modifyMenuBar(self):
        return self.modifyContextMenu("MenuBar")


def install():
    global _entries
    if _entries is None:
        _entries = _Entries()
        Gui.addWorkbenchManipulator(_entries)
