# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What FreeCAD's sketch editor asks its Show module for as it opens, answered for HybridDesign (FreeCAD 26.3)."""
import FreeCAD as App

_installed = [False]


def fallback_view():
    import FreeCADGui as Gui
    for gdoc in (Gui.editDocument(), Gui.ActiveDocument):
        if gdoc is None:
            continue
        try:
            v = gdoc.activeView()
            if hasattr(v, "toggleClippingPlane"):
                return v
            views = gdoc.mdiViewsOfType("Gui::View3DInventor")
            if views:
                return views[0]
        except Exception:
            continue
    try:
        v = Gui.activeView()
        if hasattr(v, "toggleClippingPlane"):
            return v
    except Exception:
        pass
    return None


def install():
    if _installed[0]:
        return True
    try:
        from Show.SceneDetails import ClipPlane as module
    except Exception as exc:
        App.Console.PrintLog("[HD] Show's clip plane not guarded: %s\n" % exc)
        return False
    stock = module.ClipPlane._viewer

    def _viewer(self):
        try:
            return stock(self)
        except IndexError:
            v = fallback_view()
            if v is None:
                raise
            return v
    _viewer.hd_stock = stock
    module.ClipPlane._viewer = _viewer

    try:
        from Show import mTempoVis
        from hybriddesign.gui import sketch_session, sketchmode
        stock_clip = mTempoVis.TempoVis.sketchClipPlane
        stock_switch = mTempoVis.TempoVis.activateWorkbench
        stock_dependent = mTempoVis.TempoVis.get_all_dependent

        def sketchClipPlane(self, sketch, editDoc=None, enable=None, reverted=False):
            sketch_session.opening(sketch)
            editDoc = _edit_document(editDoc)
            return stock_clip(self, sketch, editDoc, enable, reverted)

        def activateWorkbench(self, wb_name):
            return stock_switch(self, sketchmode.workbench_for_editing(wb_name))

        def get_all_dependent(self, doc_obj, subname=None):
            top, way = (doc_obj, subname) if subname else _way_of_the_edit(doc_obj)
            edited = (top.getSubObject(way, retType=1) if way else top).getLinkedObject(True)
            return [o for o in stock_dependent(self, top, way)
                    if not _only_shows(o) and not _of_another_part(o, edited)]
        sketchClipPlane.hd_stock, activateWorkbench.hd_stock = stock_clip, stock_switch
        get_all_dependent.hd_stock = stock_dependent
        mTempoVis.TempoVis.sketchClipPlane = sketchClipPlane
        mTempoVis.TempoVis.activateWorkbench = activateWorkbench
        mTempoVis.TempoVis.get_all_dependent = get_all_dependent
        from Show.SceneDetails.VProperty import VProperty
        VProperty.apply_data = _marking_no_group(VProperty.apply_data)
    except Exception as exc:
        App.Console.PrintLog("[HD] the sketch editor's start is not guarded: %s\n" % exc)
    _installed[0] = True
    return True


def _marking_no_group(stock_apply):
    def apply_data(self, val):
        obj = self.doc.getObject(self.objname) if self.propname == "Visibility" else None
        if obj is not None and val and _is_in_pieces(obj):
            return
        clean = [g for g in _groups_of(obj) if "Touched" not in g.State] if obj is not None else []
        stock_apply(self, val)
        for group in clean:
            if "Touched" in group.State:
                group.purgeTouched()
    apply_data.hd_stock = stock_apply
    return apply_data


def _is_in_pieces(obj):
    from hybriddesign.ops import context, solids
    tip = getattr(context.body_of(obj), "Tip", None)
    if tip is None or not solids.is_keep_solid(tip) or tip.BaseFeature is not obj or not tip.Visibility:
        return False
    solids.UNDO_SHOWS[obj.Document.Name, tip.Name] = obj.Name
    return True


def _groups_of(obj):
    found, ends = {}, [obj]
    while ends:
        for user in ends.pop().InList:
            if user.Name not in found and user.Document is obj.Document and user.hasExtension("App::GroupExtension"):
                found[user.Name] = user
                ends.append(user)
    return list(found.values())


def _only_shows(obj):
    from hybriddesign.ops import context
    try:
        if obj.hasExtension("App::LinkBaseExtension"):
            obj = obj.getLinkedObject(True)
            if context.is_body(obj):
                return True
        return any(obj.isDerivedFrom(t) for t in ("App::Part", "App::DocumentObjectGroup", "App::LinkGroup"))
    except Exception:
        return False


def _of_another_part(obj, edited):
    from hybriddesign.ops import context
    own, body = context.body_of(edited), context.body_of(obj)
    return own is not None and body is not None and body is not own


def _way_of_the_edit(obj):
    import FreeCADGui as Gui
    gdoc = Gui.editDocument()
    info = gdoc.InEditInfo if gdoc is not None else None
    if info and info[1] and info[0].getSubObject(info[1], retType=1) == obj:
        return info[0], info[1]
    return obj, None


def _edit_document(gdoc):
    import FreeCADGui as Gui
    try:
        if gdoc is None or gdoc.mdiViewsOfType("Gui::View3DInventor"):
            return gdoc
        edit = Gui.editDocument()
        return edit if edit is not None else gdoc
    except Exception:
        return gdoc
