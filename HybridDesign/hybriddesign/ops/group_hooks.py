# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Not open source, read only: HybridDesign/LICENSE
"""What gui/pattern_links needs to know about groups without importing ops/patterns."""
GROUP_SOURCE = "HDGroupSource"
STEP_TYPES = ("PartDesign::LinearPattern", "PartDesign::PolarPattern", "PartDesign::Mirrored")
MULTI_TYPE = "PartDesign::MultiTransform"


GROUP_MADE = []
