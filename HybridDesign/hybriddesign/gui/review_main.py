# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The review's scene on FreeCAD's MAIN 3D view: marks, strokes and the lit element drawn where the assembly already is."""
import os
import tempfile
import time

import FreeCAD as App
from pivy import coin
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign.gui import review_scene, viewhook
from hybriddesign.gui.review_scene import PICK_RADIUS_PX, PartsScene

VIEW = "User parameter:BaseApp/Preferences/View"
CUBE = "User parameter:BaseApp/Preferences/NaviCube"
HOOK = "review scene"
SPARE = 24
HOVER_SHARE = 4
CLOSE_UP = (1200, 900)
SHADE_MS = 120


def _typed(name, fallback):
    t = coin.SoType.fromName(name)
    if not t.isBad() and t.canCreateInstance():
        return t.createInstance()
    return fallback()


class _Layer:
    def __init__(self):
        self.root = _typed("SoSkipBoundingGroup", coin.SoGroup)
        self.root.ref()
        body = coin.SoSeparator()
        body.setName("HD_ReviewLayer")
        self.body = body
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        self.parts = coin.SoSeparator()
        self.marks = coin.SoSeparator()
        for n in (pick, self.parts, self.marks):
            body.addChild(n)
        self.root.addChild(body)


class _ViewHook:
    def __init__(self, scene, doc_name, view, widget):
        self.scene, self.doc_name, self.view, self.widget = scene, doc_name, view, widget
        self.filter = None
        self.drawn = None

    def attach(self):
        self.filter = _Mouse(self)

        self.widget.installEventFilter(self.filter)
        viewhook.forget_on_destroy(self, self.widget)
        self.show_layer()
        return self

    def show_layer(self):
        layer = self.scene._layers.get(self.doc_name)
        if layer is not None and self.drawn is None:
            self.view.getSceneGraph().addChild(layer.root)
            self.drawn = layer.root

    def detach(self):
        if self.filter is not None and self.widget is not None:
            try:
                self.widget.removeEventFilter(self.filter)
            except Exception:
                pass
        self.filter = None
        if self.drawn is not None and self.widget is not None:
            try:
                self.view.getSceneGraph().removeChild(self.drawn)
            except Exception:
                pass
        self.drawn = None
        if self.scene._hook is self:
            self.scene._hook = None
            self.scene._drag = None

    def viewport(self):
        return self.widget.viewport() if self.widget is not None else None


class _Mouse(QtCore.QObject):
    def __init__(self, hook):
        QtCore.QObject.__init__(self)
        self.hook = hook

    def eventFilter(self, _obj, event):
        try:
            return self.hook.scene._event(self.hook, event)
        except Exception as exc:
            from hybriddesign.gui.commands import report_error
            self.hook.scene._drag = None
            report_error(exc)
            return False


class MainScene(PartsScene):
    def __init__(self):
        self._init_parts()
        self.kept = 0
        self.mode = "view"
        self._looking = False
        self.on_escape = None
        self.on_dialog = None
        self._layers = {}
        self._hooks = {}
        self._hook = None
        self._group = coin.SoSwitch()
        self._group.whichChild = coin.SO_SWITCH_ALL
        self._root = coin.SoSeparator()
        self._root.ref()
        self._root.addChild(coin.SoOrthographicCamera())
        self._root.addChild(self._group)
        self._shade_timer = QtCore.QTimer()
        self._shade_timer.setInterval(SHADE_MS)
        self._shade_timer.timeout.connect(self._shade)
        self._look_seen = None
        viewhook.register(HOOK, self.attach_all)
        self.attach_all()

    def attach_all(self):
        if self._alive:
            viewhook.attach_views(self._hooks, lambda name, view, widget: _ViewHook(self, name, view, widget),
                                  "review")

    def release(self):
        if not self._alive:
            return
        self._alive = False
        self.on_frame = self.on_left = self.on_escape = self.on_dialog = None
        self._hover_timer.stop()
        self._shade_timer.stop()
        self.set_cursor("view")
        viewhook.unregister(HOOK)
        for k in list(self._hooks):
            self._hooks.pop(k).detach()
        self._parts = []
        self._group.removeAllChildren()
        for layer in self._layers.values():
            layer.root.removeAllChildren()
            layer.root.unref()
        self._layers = {}
        self._root.unref()

    def _hook_now(self):
        live = [h for h in self._hooks.values() if h.widget is not None]
        if self._hook in live:
            return self._hook
        if self._parts:
            name = self._doc_of(self._parts[0]["view"])
            for h in live:
                if h.doc_name == name:
                    return h
        doc = App.ActiveDocument
        for h in live:
            if doc is not None and h.doc_name == doc.Name:
                return h
        return live[0] if live else None

    def to_front(self):
        if not self._parts:
            return
        name = self._doc_of(self._parts[0]["view"])
        if self._hook is None or self._hook.doc_name != name:
            self._hook = next((h for h in self._hooks.values() if h.widget is not None and h.doc_name == name), None)
        w = self._hook.widget if self._hook is not None else None
        while w is not None and not isinstance(w, QtWidgets.QMdiSubWindow):
            w = w.parentWidget()
        if w is not None and w.mdiArea() is not None and w.mdiArea().currentSubWindow() is not w:
            w.mdiArea().setActiveSubWindow(w)

    @property
    def view(self):
        h = self._hook_now()
        return h.view if h is not None else None

    def popup_host(self):
        h = self._hook_now()
        return h.viewport() if h is not None else None

    @property
    def camera(self):
        v = self.view
        cam = v.getCameraNode() if v is not None else None
        return cam if cam is not None else self._root.getChild(0)

    @property
    def model(self):
        return self._group

    @property
    def root(self):
        cam = self.camera
        if self._root.getChild(0) != cam:
            self._root.replaceChild(0, cam)
        return self._root

    def _dpr(self):
        vp = self.popup_host()
        return float(vp.devicePixelRatioF()) if vp is not None else 1.0

    def _size(self):
        vp = self.popup_host()
        w, h = (vp.width(), vp.height()) if vp is not None else (0, 0)
        return (w, h) if w > 0 and h > 0 else (640, 480)

    def _viewport(self):
        w, h = self._size()
        dpr = self._dpr()
        return coin.SbViewportRegion(int(round(w * dpr)), int(round(h * dpr)))

    @staticmethod
    def _doc_of(pv):
        return pv.source[0] if pv.source else pv.owner.get("doc", "")

    def _layer_of(self, doc_name):
        layer = self._layers.get(doc_name)
        if layer is None:
            layer = self._layers[doc_name] = _Layer()
            for h in self._hooks.values():
                if h.doc_name == doc_name:
                    h.show_layer()
        return layer

    def layer(self, part=None):
        if part is not None and part < len(self._parts):
            return self._layer_of(self._doc_of(self._parts[part]["view"])).marks
        h = self._hook_now()
        return self._layer_of(h.doc_name if h is not None else "").marks

    def clear_marks(self):
        for layer in self._layers.values():
            layer.marks.removeAllChildren()

    def _drawing_of(self, pv, sep):
        group = coin.SoSeparator()
        group.addChild(self._place_node(pv.placement))
        if pv.preview:
            for n in range(1, sep.getNumChildren()):
                group.addChild(sep.getChild(n))
        self._layer_of(self._doc_of(pv)).parts.addChild(group)
        return group

    def _element_node(self, part, elements, rgb, name, inside=False):
        node = PartsScene._element_node(self, part, elements, rgb, name, inside)
        if inside:
            over = coin.SoDepthBuffer()
            over.test = False
            node.insertChild(over, 0)
        return node

    def set_parts(self, parts):
        for layer in self._layers.values():
            layer.parts.removeAllChildren()
        self._group.whichChild = coin.SO_SWITCH_ALL
        PartsScene.set_parts(self, parts)
        self.kept = len(self._parts)
        self._look_seen = None

    def _forget(self, i):
        p = self._parts.pop(i)
        self._group.removeChild(i)
        self._layer_of(self._doc_of(p["view"])).parts.removeChild(p["sep"])

    def forget_spare(self):
        self.hover_off()
        while len(self._parts) > self.kept:
            self._forget(len(self._parts) - 1)

    def adopt(self, i):
        p = self._parts.pop(i)
        node = self._group.getChild(i)
        node.ref()
        self._group.removeChild(i)
        self._group.insertChild(node, self.kept)
        node.unref()
        self._parts.insert(self.kept, p)
        self.kept += 1
        self._model_size = None
        return self.kept - 1

    def _infos(self, x, y):
        view = self.view
        if view is None:
            return
        dpr = self._dpr()
        _w, h = self._size()
        at = (int(x * dpr), int((h - y) * dpr))
        first = view.getObjectInfo(at, PICK_RADIUS_PX * dpr)
        if not first:
            return
        yield first
        for info in (view.getObjectsInfo(at, PICK_RADIUS_PX * dpr) or [])[1:]:
            yield info

    def _front_part(self, x, y, fresh=False):
        from hybriddesign.gui import review_task
        for info in self._infos(x, y):
            top = info.get("ParentObject")
            sub = info.get("SubName") if top is not None else info.get("Component", "")
            if top is None:
                doc = App.listDocuments().get(info.get("Document", ""))
                top = doc.getObject(info.get("Object", "")) if doc is not None else None
            if top is None:
                continue
            found = review_task.part_at(top, sub or "")
            if found is None:
                continue
            i = self._number_of(found)
            if i is not None and i >= self.kept and fresh and review_task.changed(self._parts[i]["view"]):
                self._forget(i)
                i = None
            if i is None:
                while len(self._parts) >= self.kept + SPARE:
                    self._forget(self.kept)
                self._add_part(found.read())
                i = len(self._parts) - 1
            return i
        return None

    def _number_of(self, found):
        i = self.part_index(found.key)
        if i is None:
            who = (found.part.Document.Name, found.part.Name)
            i = next((k for k, p in enumerate(self._parts) if not p["view"].source and
                      (p["view"].owner.get("doc"), p["view"].owner.get("object")) == who), None)
        return i

    def pick(self, x, y, faces_only=False, deep=0, part=None):
        i = part if part is not None else self._front_part(x, y, fresh=not self._looking)
        if i is None:
            return None
        self._group.whichChild = i
        try:
            return PartsScene.pick(self, x, y, faces_only, deep)
        finally:
            self._group.whichChild = coin.SO_SWITCH_ALL

    def hover(self, x, y, deep=False):
        t = time.perf_counter()
        self._looking = True
        try:
            PartsScene.hover(self, x, y, deep)
        finally:
            self._looking = False

        cost = 1000.0 * (time.perf_counter() - t)
        self.hover_ms = max(review_scene.HOVER_MS, min(500.0, HOVER_SHARE * cost))

    def bound_box(self, parts=None):
        out = App.BoundBox()
        ba = coin.SoGetBoundingBoxAction(self._viewport())
        for i in range(self.kept) if parts is None else parts:
            ba.apply(self._group.getChild(i))
            lo, hi = ba.getBoundingBox().getMin(), ba.getBoundingBox().getMax()
            if lo[0] <= hi[0]:
                out.add(App.BoundBox(lo[0], lo[1], lo[2], hi[0], hi[1], hi[2]))
        return out

    def model_size(self):
        if self._model_size is None:
            b = App.BoundBox()
            for p in self._parts:
                b.add(p["view"].shape.BoundBox)
            self._model_size = b.DiagonalLength if b.isValid() else 1.0
        return self._model_size

    def pin_radius(self, part):
        return review_scene.pin_size(self._parts[part]["view"].shape.BoundBox)

    def fit(self):
        pass

    def look(self):
        return None

    def put_look(self, look):
        pass

    def see_through(self, on, why="ctrl"):
        pass

    def set_cursor(self, mode):
        self.mode = mode
        for h in self._hooks.values():
            vp = h.viewport()
            if vp is not None:
                if mode == "view":
                    vp.unsetCursor()
                else:
                    vp.setCursor(QtCore.Qt.CrossCursor)
        if mode != "pick":
            self.hover_off()

    def request(self):
        self._shade_timer.start() if self.kept else self._shade_timer.stop()

    def render_now(self):
        vp = self.popup_host()
        if vp is not None:
            vp.repaint()
        QtWidgets.QApplication.processEvents()

    def _shade(self):
        if not self._alive or self.on_frame is None or not self.kept:
            self._shade_timer.stop()
            return
        look = self.camera.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
        look = (look[0], look[1], look[2])
        if look != self._look_seen:
            self._look_seen = look
            self.on_frame(look)

    @staticmethod
    def _drawn_by_save(scene):
        for i in range(scene.getNumChildren()):
            n = scene.getChild(i)
            if n.getTypeId().getName().getString() == "SoFCUnifiedSelection":
                return coin.cast(n, "SoSeparator")
        return scene

    def grab(self, parts=None):
        parts = list(range(self.kept)) if parts is None else list(parts)
        cam = self.camera
        look = cam.orientation.getValue()
        own = cam.getTypeId().createInstance()
        own.orientation.setValue(look)
        light = coin.SoDirectionalLight()
        light.direction.setValue(look.multVec(coin.SbVec3f(0, 0, -1)))
        shown = coin.SoSeparator()
        for i in parts:
            shown.addChild(self._group.getChild(i))
        root = coin.SoSeparator()
        root.ref()
        for n in (own, light, shown):
            root.addChild(n)
        for name in sorted(set(self._doc_of(self._parts[i]["view"]) for i in parts)):
            root.addChild(self._layer_of(name).marks)
        w, h = CLOSE_UP
        region = coin.SbViewportRegion(w, h)
        own.viewAll(shown, region)
        try:
            r = coin.SoOffscreenRenderer(region)
            r.setComponents(coin.SoOffscreenRenderer.RGB)
            r.setBackgroundColor(coin.SbColor(*review_scene._background()))
            if not r.render(root):
                App.Console.PrintLog("[HD] review: the parts were not drawn by themselves, the view's picture is taken\n")
                return self.grab_around()
            return QtGui.QImage(r.getBuffer(), w, h, 3 * w, QtGui.QImage.Format_RGB888).mirrored(False, True)
        finally:
            root.unref()

    def grab_around(self):
        w, h = self._size()
        dpr = self._dpr()
        hook = self._hook_now()
        layer = self._layers.get(hook.doc_name)
        scene = self._drawn_by_save(hook.view.getSceneGraph())
        fd, path = tempfile.mkstemp(prefix="hd-review-", suffix=".png")
        os.close(fd)
        try:
            if layer is not None:
                scene.addChild(layer.body)
            hook.view.saveImage(path, int(w * dpr), int(h * dpr), "Current")
            return QtGui.QImage(path).copy()
        finally:
            if layer is not None:
                scene.removeChild(layer.body)
            try:
                os.remove(path)
            except OSError:
                pass

    def _guarded(self, fn, *args):
        try:
            fn(*args)
        except Exception as exc:
            from hybriddesign.gui.commands import report_error
            report_error(exc)

    @staticmethod
    def _over_cube(widget, x, y):
        if not App.ParamGet(VIEW).GetBool("ShowNaviCube", True):
            return False
        g = App.ParamGet(CUBE)
        size, corner = g.GetInt("CubeSize", 132), g.GetInt("CornerNaviCube", 1)
        w, h = widget.width(), widget.height()
        bx = min(g.GetInt("OffsetX", 0) + size * 0.55, w / 2.0)
        by = min(g.GetInt("OffsetY", 0) + size * 0.55, h / 2.0)
        cx = bx if corner in (0, 2) else w - bx
        cy = by if corner in (0, 1) else h - by
        return abs(x - cx) <= size / 2.0 and abs(y - cy) <= size / 2.0

    def _over_pin(self, hook, x, y):
        from hybriddesign.gui import review
        dpr = self._dpr()
        px, py = x * dpr, (hook.widget.viewport().height() - y) * dpr
        return any(review.Markers.hit(view, targets, px, py) is not None
                   for view, targets in review.MARKERS.shown(hook.doc_name)
                   if viewhook.key(view.graphicsView()) == viewhook.key(hook.widget))

    @staticmethod
    def _mods(event):
        m, out = event.modifiers(), set()
        for flag, name in ((QtCore.Qt.ShiftModifier, "shift"), (QtCore.Qt.ControlModifier, "ctrl"),
                           (QtCore.Qt.AltModifier, "alt")):
            if m & flag:
                out.add(name)
        return out

    def _event(self, hook, event):
        if not self._alive or self.mode == "view" or self.on_left is None:
            return False
        E = QtCore.QEvent
        kind = event.type()
        left = QtCore.Qt.LeftButton
        if kind in (E.MouseButtonPress, E.MouseButtonDblClick):
            if event.button() != left or event.buttons() & ~left:
                return False
            import FreeCADGui as Gui
            if Gui.Control.activeDialog():
                if self.on_dialog is not None:
                    self.on_dialog()
                return False
            from hybriddesign.gui import review_nav
            p = event.position()
            if (review_nav.action_for("L", self._mods(event), False) is not None
                    or self._over_cube(hook.widget, p.x(), p.y()) or self._over_pin(hook, p.x(), p.y())):
                return False
            self._hook = hook
            self._drag = hook
            self.hover_off()
            self.on_left("press", p.x(), p.y(), event.modifiers())
            return True
        if kind == E.MouseMove:
            p = event.position()
            if self._drag is hook:
                lost = not (event.buttons() & left)
                self.on_left("release" if lost else "move", p.x(), p.y(), event.modifiers())
                if lost:
                    self._drag = None
                return True
            if event.buttons() != QtCore.Qt.NoButton or self.mode != "pick":
                return False
            import FreeCADGui as Gui
            if Gui.Control.activeDialog() or self._over_cube(hook.widget, p.x(), p.y()):
                self.hover_off()
                return False
            self._hook = hook
            if hook.viewport().cursor().shape() != QtCore.Qt.CrossCursor:
                hook.viewport().setCursor(QtCore.Qt.CrossCursor)
            if Gui.Selection.getPreselection().ObjectName:
                Gui.Selection.clearPreselection()
            self.hover(p.x(), p.y(), deep=bool(event.modifiers() & QtCore.Qt.ControlModifier))
            return True
        if kind == E.MouseButtonRelease:
            if self._drag is not hook or event.button() != left:
                return False
            p = event.position()
            try:
                self.on_left("release", p.x(), p.y(), event.modifiers())
            finally:
                self._drag = None
            return True
        if kind == E.Leave:
            self.hover_off()
            return False
        if kind in (E.ShortcutOverride, E.KeyPress) and event.key() == QtCore.Qt.Key_Escape:
            event.accept()
            if kind == E.KeyPress and self.on_escape is not None:
                self.on_escape()
            return True
        return False
