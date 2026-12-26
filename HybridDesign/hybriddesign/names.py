# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The names HybridDesign's toolbars and ribbon panels are known by, and the ones they used to have."""
TOOLBARS = {
    "HD Assemble": "HD Assembly",
    "HD Construct": "HD Support Geometry",
    "HD Inspect": "HD Measurements",
    "HD Insert": "HD Imports",
}


PANELS = {
    "ASSEMBLE": "ASSEMBLY",
    "CONSTRUCT": "SUPPORT GEOMETRY",
    "INSPECT / INSERT": "MEASUREMENTS / IMPORTS",
    "INSPECT": "MEASUREMENTS",
    "INSERT": "IMPORTS",
}


def panel_key_alias(key):
    tab, sep, caption = key.partition("/")
    if not sep:
        return key
    return "%s/%s" % (tab, PANELS.get(caption, caption))
