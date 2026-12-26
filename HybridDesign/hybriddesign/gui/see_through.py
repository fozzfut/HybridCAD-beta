# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""See through the parts a Cut goes into: while a panel previews a Cut or an Intersect, the parts it cuts are drawn half transparent in the preview's view, so the red ghost of the cut reads INSIDE them."""
import os

import FreeCAD as App

from hybriddesign.gui import held_nodes

PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "CutSeeThrough"
ENV = "HD_CUT_SEE_THROUGH"
TRANSPARENCY = 0.4
NODE_NAME = "HDSeeThrough"
OPS = ("cut", "intersect")


_shown = set()


def any_shown():
    return bool(_shown)


def _tell_the_light():
    from hybriddesign.gui import one_side
    one_side.look_at_views()


def enabled():
    forced = os.environ.get(ENV, "")
    if forced in ("0", "1"):
        return forced == "1"
    return App.ParamGet(PARAM).GetBool(KEY, True)


def wanted(operation):
    return operation in OPS and enabled()


def _addr(obj):
    try:
        return int(obj.this)
    except Exception:
        return None


def view_action(view):
    try:
        return _addr(view.getViewer().getSoRenderManager().getGLRenderAction())
    except Exception as exc:
        App.Console.PrintLog("[HD] see-through: the view's render action is not known (%s)\n" % exc)
        return None


_GL_TYPE = []


def _is_gl(action):
    if not _GL_TYPE:
        from pivy import coin
        _GL_TYPE.append(coin.SoGLRenderAction.getClassTypeId())
    return action.isOfType(_GL_TYPE[0])


def _gate(holder):
    from pivy import coin

    def cb(_data, action):
        if not _is_gl(action):
            return
        state = action.getState()
        try:
            coin.SoCacheElement.invalidate(state)
        except Exception:
            pass
        ours = holder[0] is not None and _addr(action) == holder[0]
        coin.SoSwitchElement.set(state, 0 if ours else -1)
    return cb


def body_transparency(body):
    from hybriddesign.gui import gpu_csg
    vp, _obj = gpu_csg.drawing_view_provider(body)
    own = 0.0
    for v in (vp, getattr(body, "ViewObject", None)):
        try:
            own = max(own, float(v.Transparency) / 100.0)
        except Exception:
            pass
    return min(max(TRANSPARENCY, own), 0.95)


class SeeThrough(object):
    def __init__(self):
        self.holder = [None]
        self.inserted = held_nodes.Inserted()
        self.keys = None
        self.bodies = []

    def active(self):
        return bool(self.inserted)

    def _plan(self, bodies):
        from hybriddesign.gui import gpu_csg
        out, seen, parts = [], set(), []
        for body in bodies:
            try:
                vp, _obj = gpu_csg.drawing_view_provider(body)
                if vp is None:
                    continue
                _found, plan = gpu_csg._mode_paths(vp)
            except Exception as exc:
                App.Console.PrintLog("[HD] see-through: %s not read (%s)\n" % (getattr(body, "Label", "?"), exc))
                continue
            t = body_transparency(body)
            mine = False
            for entry in plan:
                if entry[0] != "faces":
                    continue
                key = _addr(entry[1])
                if key in seen:
                    continue
                seen.add(key)
                out.append((entry[1], t))
                mine = True
            if mine:
                parts.append(body)
        return out, parts

    def show(self, view, bodies):
        if view is None or not bodies:
            self.clear()
            return 0
        action = view_action(view)
        if action is None:
            self.clear()
            return 0
        plan, parts = self._plan(bodies)
        keys = (action, tuple((_addr(sep), round(t, 4)) for sep, t in plan))
        if keys == self.keys and self.inserted:
            self.bodies = parts
            return len(self.inserted)
        self.clear()
        from pivy import coin
        self.holder[0] = action
        for sep, t in plan:
            try:
                group = coin.SoGroup()
                group.setName(NODE_NAME)
                gate = coin.SoCallback()
                gate.setCallback(_gate(self.holder))
                group.addChild(gate)
                switch = coin.SoSwitch()
                switch.whichChild = coin.SO_SWITCH_INHERIT
                material = coin.SoMaterial()
                for field in (material.ambientColor, material.diffuseColor, material.specularColor,
                              material.emissiveColor, material.shininess):
                    field.setIgnored(True)
                material.transparency.setValue(t)
                material.setOverride(True)
                switch.addChild(material)
                group.addChild(switch)
                self.inserted.put(sep, group, 0)
            except Exception as exc:
                App.Console.PrintLog("[HD] see-through: a face set was left opaque (%s)\n" % exc)
        self.keys = keys
        self.bodies = parts
        if self.inserted:
            _shown.add(id(self))
        _tell_the_light()
        return len(self.inserted)

    def clear(self):
        self.keys = None
        self.bodies = []
        self.holder[0] = None
        self.inserted.take_out("see-through: a node")
        if id(self) in _shown:
            _shown.discard(id(self))
            _tell_the_light()


def chained(on_clear, see):
    def cleared():
        try:
            if on_clear is not None:
                on_clear()
        finally:
            see.clear()
    return cleared
