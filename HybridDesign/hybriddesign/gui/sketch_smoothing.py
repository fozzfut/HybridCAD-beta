# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Smooth lines in the sketch being edited, and only there."""
import FreeCAD as App
from hybriddesign import main_thread
from hybriddesign.gui.provider_object import provider_object

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "SketchLineSmoothing"
SKETCH_TYPE = "Sketcher::SketchObject"
EDITING_ROOT = "EditingRoot"
EDIT_ROOT = "Sketch_EditRoot"
CONSTRAINTS = "ConstraintGroup"
LATE_NAME = "HDSketchSmoothLate"
ON_NAME = "HDSketchSmoothOn"
OFF_NAME = "HDSketchSmoothOff"
OUR_NAMES = (ON_NAME, OFF_NAME)

CURVE_MARKS = ("CurvesMaterials", "EditCurvesMaterials")
SAY = "[HD] sketch line smoothing"

GL_LINE_SMOOTH = 0x0B20
GL_DEPTH_TEST = 0x0B71

_open = []
_smooth = [True]
_fast = {"rtype": None, "cast": None}
_stats = {"engaged": 0, "errors": 0, "recovered": 0}


def enabled():
    return App.ParamGet(PARAM).GetBool(KEY, True)


def set_enabled(value):
    App.ParamGet(PARAM).SetBool(KEY, bool(value))
    return bool(value)


def stats():
    return dict(_stats, open=len(_open))


def _failed(what, exc):
    _stats["errors"] += 1
    App.Console.PrintWarning("%s: %s (%s)\n" % (SAY, what, exc))


def _render_action(action):
    f = _fast
    if f["rtype"] is None:
        from pivy import coin
        f["rtype"] = coin.SoGLRenderAction.getClassTypeId()
        f["cast"] = coin.cast
    if not action.isOfType(f["rtype"]):
        return None
    return f["cast"](action, "SoGLRenderAction")


def _gl():
    from PySide6.QtGui import QOpenGLContext
    ctx = QOpenGLContext.currentContext()
    return ctx.functions() if ctx is not None else None


def _switch_off(ra):
    ra.setSmoothing(False)
    gl = _gl()
    if gl is not None:
        gl.glDisable(GL_LINE_SMOOTH)


def _begin(ra):
    owner = None
    try:
        if _smooth[0] and not ra.isSmoothing():
            gl = _gl()
            if gl is not None:
                ra.setSmoothing(True)
                owner = ra
                gl.glEnable(GL_LINE_SMOOTH)
                _stats["engaged"] += 1
    except Exception as exc:
        _failed("not switched on", exc)
    _open.append(owner)


def _end():
    if not _open:
        return
    owner = _open.pop()
    if owner is not None:
        try:
            _switch_off(owner)
        except Exception as exc:
            _failed("not switched off", exc)


def _recover():
    stuck = [a for a in _open if a is not None]
    del _open[:]
    _stats["recovered"] += 1
    for owner in stuck:
        try:
            _switch_off(owner)
        except Exception:
            pass
    _failed("a frame ended inside the sketch, smoothing switched off again", "%d open" % len(stuck))


def _late_on(_data, action):
    ra = _render_action(action)
    if ra is None:
        return
    if _open:
        _recover()
    try:
        gl = _gl()
        if gl is not None:
            gl.glEnable(GL_DEPTH_TEST)
    except Exception as exc:
        _failed("depth test not restored", exc)
    _begin(ra)


def _late_off(_data, action):
    ra = _render_action(action)
    if ra is None:
        return
    _end()
    try:
        gl = _gl()
        if gl is not None:
            gl.glDisable(GL_DEPTH_TEST)
    except Exception as exc:
        _failed("depth test not put back", exc)


def _annotation_on(_data, action):
    ra = _render_action(action)
    if ra is not None:
        if _open:
            _recover()
        _begin(ra)


def _annotation_off(_data, action):
    if _render_action(action) is not None:
        _end()


def _name(node):
    return node.getName().getString()


def _group(node):
    from pivy import coin
    if not node.isOfType(coin.SoGroup.getClassTypeId()):
        return None
    return coin.cast(node, "SoGroup")


def _children(group):
    return [group.getChild(i) for i in range(group.getNumChildren())]


def _views():
    from hybriddesign.gui import viewhook
    out = []
    for _name, gdoc in viewhook.gui_documents():
        out.extend(gdoc.mdiViewsOfType("Gui::View3DInventor"))
    return out


def _editing_roots(view):
    from pivy import coin
    search = coin.SoSearchAction()
    search.setName(coin.SbName(EDITING_ROOT))
    search.setInterest(coin.SoSearchAction.ALL)
    search.setSearchingAll(True)
    search.apply(view.getViewer().getSceneGraph())
    paths = search.getPaths()
    return [paths[i].getTail() for i in range(paths.getLength())]


def edit_root(vobj):
    switch = vobj.SwitchNode
    for view in _views():
        for editing in _editing_roots(view):
            if editing.findChild(switch) >= 0:
                for child in _children(editing)[1:]:
                    if _name(child) == EDIT_ROOT:
                        return child
    for child in _children(vobj.RootNode):
        if _name(child) == EDIT_ROOT:
            return child
    return None


def _is_curves(node):
    group = _group(node)
    if group is None or _name(node) == LATE_NAME:
        return False
    for child in _children(group):
        if _name(child).startswith(CURVE_MARKS):
            return True
        sub = _group(child)
        if sub is not None and any(_name(x).startswith(CURVE_MARKS) for x in _children(sub)):
            return True
    return False


def _constraint_annotations(root):
    from pivy import coin
    kind = coin.SoAnnotation.getClassTypeId()
    return [c for c in _children(root) if c.isOfType(kind) and _name(c) != LATE_NAME
            and any(_name(x) == CONSTRAINTS for x in _children(c))]


def _callback(fn, name):
    from pivy import coin
    node = coin.SoCallback()
    node.setName(name)
    node.setCallback(fn)
    return node


def _strip(group):
    removed = 0
    for child in _children(group):
        if _name(child) in OUR_NAMES:
            group.removeChild(child)
            removed += 1
    return removed


def _bracket(group, on, off):
    _strip(group)
    group.insertChild(_callback(on, ON_NAME), 0)
    group.addChild(_callback(off, OFF_NAME))


def _late(curves):
    from pivy import coin
    node = coin.SoAnnotation()
    node.setName(LATE_NAME)
    node.addChild(_callback(_late_on, ON_NAME))
    node.addChild(curves)
    node.addChild(_callback(_late_off, OFF_NAME))
    return node


def attach(vobj, root=None):
    root = root if root is not None else edit_root(vobj)
    if root is None:
        return None
    for index, child in enumerate(_children(root)):
        if _is_curves(child):
            child.ref()
            try:
                root.replaceChild(index, _late(child))
            finally:
                child.unref()
    for annotation in _constraint_annotations(root):
        _bracket(annotation, _annotation_on, _annotation_off)
    return root


def detach(vobj, root=None):
    root = root if root is not None else edit_root(vobj)
    removed = 0
    if root is not None:
        for index, child in enumerate(_children(root)):
            if _name(child) == LATE_NAME:
                late = _group(child)
                curves = late.getChild(1)
                curves.ref()
                try:
                    root.replaceChild(index, curves)
                finally:
                    curves.unref()
                removed += 1
        for annotation in _constraint_annotations(root):
            removed += _strip(annotation)
    if _open:
        for owner in [a for a in _open if a is not None]:
            _switch_off(owner)
        del _open[:]
    return removed


def entered_edit(vobj):
    if not enabled() or getattr(provider_object(vobj), "TypeId", "") != SKETCH_TYPE:
        return None
    root = edit_root(vobj)
    if root is None:
        _say_missing(vobj)
        return None
    return attach(vobj, root)


def _say_missing(vobj):
    import FreeCADGui as Gui
    obj = provider_object(vobj)
    gdoc = Gui.getDocument(obj.Document.Name)
    info = gdoc.InEditInfo if gdoc is not None else None
    mode = info[3] if info else None
    if mode == 0:
        _failed("the sketch editor's nodes were not found", obj.Name)
    else:
        App.Console.PrintLog("[HD] sketch smoothing: %s is edited in mode %s, no sketch editor nodes\n"
                             % (obj.Name, mode))


class _Observer(object):
    def slotInEdit(self, vobj):
        try:
            entered_edit(vobj)
        except Exception as exc:
            _failed("not attached", exc)


_observer = None


def _edited():
    from hybriddesign.gui import viewhook
    out = []
    for _name, gdoc in viewhook.gui_documents():
        vobj = gdoc.getInEdit()
        if vobj is not None:
            out.append(vobj)
    return out


def start():
    global _observer
    if _observer is None and App.GuiUp:
        candidate = _Observer()
        main_thread.add_gui_observer(candidate)
        _observer = candidate
    for vobj in _edited():
        entered_edit(vobj)
    return True


def stop():
    global _observer
    if _observer is not None:
        main_thread.remove_gui_observer(_observer)
        _observer = None
    for vobj in _edited():
        if getattr(provider_object(vobj), "TypeId", "") == SKETCH_TYPE:
            detach(vobj)
    return True
