# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The chamfer dialog says which face gets Size / the Angle, and paints that face in the 3D view."""
from hybriddesign.gui.provider_object import provider_object
import FreeCAD as App
from hybriddesign import main_thread

try:
    import FreeCADGui as Gui
except ImportError:
    Gui = None

from hybriddesign.ops import chamfer as chamfer_ops

LABEL_NAME = "HD_ChamferSide"
COLOR = (0.93, 0.55, 0.10)
TRANSPARENCY = 0.25
POLL_MS = 250
_observer = None
_session = None


def _log(msg):
    App.Console.PrintLog("[HD] chamfer panel: %s\n" % msg)


def _task_widget():
    try:
        from PySide import QtWidgets
        dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "Tasks") if Gui else None
        root = dock if dock is not None else Gui.getMainWindow()

        for box in root.findChildren(QtWidgets.QAbstractButton, "flipDirection"):
            w = box.parentWidget()
            while w is not None and not w.objectName().endswith("TaskChamferParameters"):
                w = w.parentWidget()
            return w if w is not None else box.parentWidget()
    except Exception as exc:
        _log("no panel (%s)" % exc)
    return None


class _Session:
    def __init__(self, obj):
        from PySide import QtCore
        self.doc = obj.Document.Name
        self.name = obj.Name
        self.key = None
        self.box = None
        self.label = None
        self.button = None
        self.root = None
        self.scene = None
        self.timer = QtCore.QTimer()
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def obj(self):
        try:
            return App.getDocument(self.doc).getObject(self.name)
        except Exception:
            return None

    def _ensure_widgets(self):
        from PySide import QtWidgets
        if self.box is not None:
            try:
                self.box.objectName()
                return True
            except Exception:
                self.box = None
        form = _task_widget()
        if form is None:
            return False
        self.box = QtWidgets.QWidget(form)
        self.box.setObjectName(LABEL_NAME)
        lay = QtWidgets.QVBoxLayout(self.box)
        lay.setContentsMargins(0, 4, 0, 0)
        self.label = QtWidgets.QLabel(self.box)
        self.label.setWordWrap(True)
        self.label.setObjectName(LABEL_NAME + "_text")
        lay.addWidget(self.label)
        self.button = QtWidgets.QPushButton("Consistent faces", self.box)
        self.button.setObjectName(LABEL_NAME + "_consistent")
        self.button.setToolTip("Measure Size (and the Angle) on the same face for every edge, as a new chamfer does")
        self.button.clicked.connect(self.make_consistent)
        lay.addWidget(self.button)
        outer = form.layout()
        if isinstance(outer, QtWidgets.QGridLayout):
            outer.addWidget(self.box, outer.rowCount(), 0, 1, max(1, outer.columnCount()))
        elif outer is not None:
            outer.addWidget(self.box)
        return True

    def make_consistent(self):
        obj = self.obj()
        if obj is None:
            return
        doc = obj.Document
        doc.openTransaction("Consistent chamfer faces")
        try:
            chamfer_ops.make_consistent(obj)
        finally:
            doc.commitTransaction()

        try:
            base = chamfer_ops.base_object(obj)
            if not Gui.Selection.getSelectionEx("", 0) and base is not None:
                Gui.Selection.addSelection(doc.Name, base.Name)
            Gui.Selection.clearSelection()
        except Exception as exc:
            _log("gizmos not refreshed (%s)" % exc)
        self.key = None
        self.refresh()

    def refresh(self):
        obj = self.obj()
        if obj is None:
            self.close()
            return
        try:
            key = (obj.ChamferType, bool(obj.FlipDirection), tuple(getattr(obj, "ReferenceFaces", ()) or ()),
                   tuple(obj.Base[1]) if obj.Base else (), bool(getattr(obj, "UseAllEdges", False)),
                   getattr(obj, "ReferenceMode", None), obj.Shape.hashCode() if not obj.Shape.isNull() else 0,
                   float(obj.Size), float(getattr(obj, "Size2", 0)), float(getattr(obj, "Angle", 0)))
        except Exception as exc:
            _log("state not read (%s)" % exc)
            return
        widgets = self._ensure_widgets()
        if key == self.key and widgets:
            return
        self.key = key
        if widgets:
            try:
                self.label.setText(chamfer_ops.describe(obj))
                self.button.setVisible(chamfer_ops.has_rule(obj) and obj.ReferenceMode == "Legacy")
            except Exception as exc:
                _log("text not set (%s)" % exc)
        self.paint(obj)

    def paint(self, obj):
        self.unpaint()
        if obj.ChamferType == chamfer_ops.EQUAL or obj.Shape.isNull():
            return
        try:
            from pivy import coin
            from hybriddesign.ops import geometry
            names = chamfer_ops.highlight_faces(obj)
            if not names:
                return
            world = geometry.global_shape(obj)
            pts, idx = [], []
            for n in names:
                p, tri = world.getElement(n).tessellate(0.05)
                base = len(pts)
                pts.extend((v.x, v.y, v.z) for v in p)
                for a, b, c in tri:
                    idx.extend((base + a, base + b, base + c, -1))
            if not idx:
                return
            root = coin.SoSeparator()
            root.setName("HD_ChamferSide")
            pick = coin.SoPickStyle()
            pick.style = coin.SoPickStyle.UNPICKABLE
            root.addChild(pick)
            off = coin.SoPolygonOffset()
            off.factor = -2.0
            off.units = -2.0
            root.addChild(off)
            hints = coin.SoShapeHints()
            hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
            root.addChild(hints)
            mat = coin.SoMaterial()
            mat.diffuseColor.setValue(*COLOR)
            mat.emissiveColor.setValue(COLOR[0] * 0.5, COLOR[1] * 0.5, COLOR[2] * 0.5)
            mat.transparency.setValue(TRANSPARENCY)
            root.addChild(mat)
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(pts), pts)
            root.addChild(coords)
            fs = coin.SoIndexedFaceSet()
            fs.coordIndex.setValues(0, len(idx), idx)
            root.addChild(fs)
            gdoc = Gui.getDocument(obj.Document.Name)
            view = gdoc.ActiveView if gdoc is not None else None
            if view is None or not hasattr(view, "getSceneGraph"):
                return
            self.scene = view.getSceneGraph()
            self.scene.addChild(root)
            self.root = root
        except Exception as exc:
            _log("face not painted (%s)" % exc)

    def unpaint(self):
        if self.root is not None and self.scene is not None:
            try:
                self.scene.removeChild(self.root)
            except Exception:
                pass
        self.root = None
        self.scene = None

    def close(self):
        try:
            self.timer.stop()
        except Exception:
            pass
        self.unpaint()
        try:
            if self.box is not None:
                self.box.setParent(None)
                self.box.deleteLater()
        except Exception:
            pass
        self.box = None


def begin(obj):
    global _session
    end()
    if chamfer_ops.is_chamfer(obj):
        _session = _Session(obj)
    return _session


def end():
    global _session
    if _session is not None:
        _session.close()
    _session = None


def session():
    return _session


class _GuiObserver(object):
    def slotInEdit(self, vobj):
        try:
            obj = provider_object(vobj)
            if chamfer_ops.is_chamfer(obj):
                from PySide import QtCore

                QtCore.QTimer.singleShot(0, lambda: begin(provider_object(vobj)))
        except Exception as exc:
            _log("edit start not handled (%s)" % exc)

    def slotResetEdit(self, vobj):
        try:
            obj = provider_object(vobj)
            if (_session is not None and obj is not None
                    and (obj.Document.Name, obj.Name) == (_session.doc, _session.name)):
                end()
        except Exception as exc:
            _log("edit end not handled (%s)" % exc)


def start():
    global _observer
    if Gui is None or _observer is not None:
        return
    _observer = _GuiObserver()
    main_thread.add_gui_observer(_observer)

    try:
        gdoc = Gui.ActiveDocument
        vobj = gdoc.getInEdit() if gdoc is not None else None
        obj = provider_object(vobj)
        if chamfer_ops.is_chamfer(obj):
            begin(obj)
    except Exception as exc:
        _log("existing edit not handled (%s)" % exc)
