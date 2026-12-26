# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Resolve a live document object without assuming a provider owns geometry."""
def provider_object(provider):
    if provider is None:
        return None
    try:
        obj = getattr(provider, "Object", None)
        if obj is None:
            return None
        doc = obj.Document
        return obj if doc is not None and doc.getObject(obj.Name) is obj else None
    except ReferenceError as exc:
        message = str(exc)
        if message.startswith("Cannot access attribute '") and message.endswith("' of deleted object"):
            return None
        raise
def gui_document(name):
    import FreeCADGui as Gui
    try:
        return Gui.getDocument(name)
    except NameError as exc:
        if str(exc) == "Unknown document '%s'" % name:
            return None
        raise
