# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""In an open sketch what lies nearest to the pointer is taken, and what a tool or a field does not take is passed over."""
import math

import FreeCAD as App

from hybriddesign import main_thread
from hybriddesign.gui import held_nodes, nearest_pick, pick_gate, sketch_smoothing
from hybriddesign.gui.provider_object import provider_object

BEFORE, BEHIND = "HDSketchNearestBefore", "HDSketchNearestBehind"

REACH = {"point": 8.0, "origin": 8.0, "curve": 5.0, "axis": 5.0, "number": 5.0, "icon": 5.0}
FARTHEST = max(REACH.values())
TIE_PX = 0.5
NAMES = (("PointSet", "point"), ("CurvesLineSet", "curve"), ("OriginPointSet", "origin"), ("RootCross", "axis"))
TYPES = {"Image": "icon", "SoImage": "icon", "SoDatumLabel": "number"}

_error = [False]


def order(offs, kind_of, refused=()):
    stay, axes, reach = [], [], None
    for off, i in sorted((off, i) for i, off in enumerate(offs)):
        if reach is not None and off > max(reach, FARTHEST):
            break
        kind = kind_of(i)
        if kind in refused:
            continue
        if reach is None:
            reach = off + TIE_PX
        if off <= max(reach, REACH.get(kind, 0.0)):
            (axes if kind == "axis" else stay).append(i)
    return stay + axes


class Editor(object):
    def __init__(self, root):
        from pivy import coin
        self.ray = coin.SoRayPickAction.getClassTypeId()
        self.drawing = coin.SoGLRenderAction.getClassTypeId()
        self.icons, self.icons_of, self.gone = [], None, False
        self.group = self.style = None
        before = None
        for child in sketch_smoothing._children(root):
            group = sketch_smoothing._group(child)
            for node in sketch_smoothing._children(group) if group is not None else ():
                if sketch_smoothing._name(node) == sketch_smoothing.CONSTRAINTS:
                    self.group, self.style = sketch_smoothing._group(node), before
            before = child
        self.held, self.held_icons = held_nodes.Held(self.group, self.style), held_nodes.Held()
        root.insertChild(sketch_smoothing._callback(self.before, BEFORE), 0)
        root.addChild(sketch_smoothing._callback(self.behind, BEHIND))

    def let_go(self):
        self.group = self.style = None
        self.icons, self.icons_of = [], None
        self.held_icons.release()
        self.held.release()

    def before(self, _data, action):
        if self.gone and action.isOfType(self.drawing):
            self.show_icons(True)

    def behind(self, _data, action):
        if not action.isOfType(self.ray) or action.getCurPath().getLength() > 3:
            return
        try:
            refused = self.refused()
            self.show_icons("icon" not in refused)
            self.arrange(action, refused)
        except Exception as exc:
            if not _error[0]:
                _error[0] = True
                App.Console.PrintError("[HD] sketch: the nearest element is not looked for: %s\n" % exc)

    def refused(self):
        from pivy import coin
        _parts, taken, _straight = pick_gate.taken()
        out = set()
        at_work = self.style is not None and self.style.style.getValue() == coin.SoPickStyle.UNPICKABLE
        if at_work or "fill" not in taken:
            out |= {"icon", "number"}
        if "point" not in taken:
            out |= {"point", "origin"}
        if "line" not in taken:
            out |= {"curve", "axis"}
        return out

    def show_icons(self, on):
        if on and not self.gone or self.group is None:
            return
        from pivy import coin
        if not on and self.icons_of != self.group.getNodeId():
            self.icons, self.icons_of, image = [], self.group.getNodeId(), coin.SoImage.getClassTypeId()
            self.held_icons.release()
            for child in sketch_smoothing._children(self.group):
                group = sketch_smoothing._group(child)
                for i in range(2, group.getNumChildren() if group is not None else 0, 3):
                    node = group.getChild(i)
                    if node.isOfType(image):
                        self.held_icons.hold(node)
                        width = coin.cast(node, "SoImage").width
                        width.enableNotify(False)
                        self.icons.append(width)
        for width in self.icons:
            width.setValue(-1 if on else 0)
        self.gone = not on

    def arrange(self, action, refused):
        from pivy import coin
        ray = coin.cast(action, "SoRayPickAction")
        points = ray.getPickedPointList()
        count = points.getLength()
        if not count or count > nearest_pick.MAX_HITS:
            return
        off, tails, kinds = _pixels(ray), nearest_pick.Tails(), {}

        def kind_of(i):
            tail = tails.of(points[i])
            key = int(tail.this)
            if key not in kinds:
                kinds[key] = _kind(tail)
            return kinds[key]
        stay = order([off(*points[i].getPoint().getValue()) for i in range(count)], kind_of, refused)
        if stay == list(range(count)):
            return
        kept = [points[i] for i in stay]
        for i in sorted(stay, reverse=True):
            coin.SbPList.remove(points, i)
        for hit in reversed(kept):
            coin.SbPList.insert(points, hit, 0)
        points.truncate(len(kept))


def _kind(node):
    name = node.getName().getString()
    for start, kind in NAMES:
        if name.startswith(start):
            return kind
    return TYPES.get(node.getTypeId().getName().getString(), "other")


def _pixels(ray):
    from pivy import coin
    state = ray.getState()
    a, b, c, d = coin.SoViewVolumeElement.get(state).getMatrix().getValue()
    width, height = (0.5 * n for n in ray.getViewportRegion().getViewportSizePixels().getValue())

    def on_screen(x, y, z):
        w = x * a[3] + y * b[3] + z * c[3] + d[3]
        return (width * (x * a[0] + y * b[0] + z * c[0] + d[0]) / w,
                height * (x * a[1] + y * b[1] + z * c[1] + d[1]) / w)
    at = on_screen(*coin.SoModelMatrixElement.get(state).multVecMatrix(ray.getLine().getPosition()).getValue())
    return lambda x, y, z: math.dist(on_screen(x, y, z), at)


def attach(vobj):
    if getattr(provider_object(vobj), "TypeId", "") != sketch_smoothing.SKETCH_TYPE or not nearest_pick.enabled():
        return None
    root = sketch_smoothing.edit_root(vobj)
    if root is None:
        return None
    detach(root)
    return Editor(root)


def detach(root):
    for child in sketch_smoothing._children(root):
        if sketch_smoothing._name(child) in (BEFORE, BEHIND):
            root.removeChild(child)


class _Observer(object):
    editor = None

    def slotInEdit(self, vobj):
        editor = attach(vobj)
        if editor is not None:
            self.slotResetEdit(vobj)
            self.editor = editor

    def slotResetEdit(self, _vobj):
        editor, self.editor = self.editor, None
        if editor is not None:
            editor.let_go()


_observer = [None]


def start():
    if _observer[0] is None and App.GuiUp:
        _observer[0] = _Observer()
        main_thread.add_gui_observer(_observer[0])
        for vobj in sketch_smoothing._edited():
            _observer[0].slotInEdit(vobj)


def stop():
    if _observer[0] is not None:
        main_thread.remove_gui_observer(_observer[0])
        for vobj in sketch_smoothing._edited():
            root = sketch_smoothing.edit_root(vobj)
            if root is not None:
                detach(root)
        _observer[0].slotResetEdit(None)
        _observer[0] = None
