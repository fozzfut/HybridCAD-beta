# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Quick measure: what is selected, measured at once in the status bar - no command, no dialog."""
import math

import FreeCAD as App
import FreeCADGui as Gui

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
DELAY_MS = 120
MAX_FACES = 3000

_state = {"observer": None, "label": None, "timer": None}


def _fmt(v, unit="mm"):
    return "%s %s" % (("%.3f" % v).rstrip("0").rstrip("."), unit)


def _shapes():
    import Part
    out = []
    try:
        sel = Gui.Selection.getSelectionEx("", 0)
    except Exception:
        return out
    for s in sel:
        subs = list(s.SubElementNames) or [""]
        for sub in subs:
            try:
                shape = Part.getShape(s.Object, sub, needSubElement=True, noElementMap=True)
            except Exception:
                continue
            if shape is None or shape.isNull():
                continue
            name = sub.split(".")[-1] if sub else ""
            if not name:
                own = s.Object.getSubObject(sub, retType=1) if sub else s.Object
                name = (own if own is not None else s.Object).Label
            out.append((name, shape))
            if len(out) > 2:
                return out
    return out


ENDLESS = 1e50


def _one(label, shape):
    t = shape.ShapeType
    if max(shape.Length, shape.Area) > ENDLESS:
        return ""
    if t == "Face":
        surf = shape.Surface
        text = "%s: area %s" % (label, _fmt(shape.Area, "mm²"))
        if hasattr(surf, "Radius") and surf.__class__.__name__ in ("Cylinder", "Sphere", "Cone"):
            text += ", radius %s" % _fmt(surf.Radius)
        return text
    if t == "Edge":
        text = "%s: length %s" % (label, _fmt(shape.Length))
        curve = shape.Curve
        if curve.__class__.__name__ == "Circle":
            text += ", radius %s (Ø %s)" % (_fmt(curve.Radius), _fmt(2 * curve.Radius))
        return text
    if t == "Vertex":
        p = shape.Point
        return "%s: (%s, %s, %s)" % (label, _fmt(p.x, ""), _fmt(p.y, ""), _fmt(p.z, "mm"))
    if shape.Solids:
        return "%s: volume %s" % (label, _fmt(shape.Volume, "mm³"))
    return ""


def _direction(shape):
    try:
        if shape.ShapeType == "Face" and shape.Surface.__class__.__name__ == "Plane":
            u, v = shape.Surface.parameter(shape.CenterOfMass)
            return "plane", shape.normalAt(u, v)
        if shape.ShapeType == "Edge" and shape.Curve.__class__.__name__ in ("Line", "LineSegment"):
            return "line", shape.Curve.Direction
    except Exception:
        return None
    return None


def _two(a, b):
    (la, sa), (lb, sb) = a, b
    parts = []
    try:
        d = sa.distToShape(sb)[0]
        parts.append("distance %s" % _fmt(d))
    except Exception:
        pass
    da, db = _direction(sa), _direction(sb)
    if da and db:
        ang = math.degrees(da[1].getAngle(db[1]))
        if da[0] == db[0] == "plane" or da[0] == db[0] == "line":
            ang = min(ang, 180.0 - ang) if da[0] == "line" else ang
        else:
            ang = abs(90.0 - ang)
        parts.append("angle %s" % _fmt(ang, "°"))
    return "%s – %s: %s" % (la, lb, ", ".join(parts)) if parts else ""


def text():
    shapes = _shapes()
    if not shapes:
        return ""
    if sum(len(s.Faces) for _l, s in shapes) > MAX_FACES:
        return ""
    if len(shapes) == 1:
        return _one(*shapes[0])
    if len(shapes) == 2:
        return _two(shapes[0], shapes[1])
    return ""


def _update():
    label = _state["label"]
    if label is None:
        return
    try:
        value = text()
    except Exception as exc:
        App.Console.PrintLog("[HD] quick measure: %s\n" % exc)
        value = ""
    try:
        label.setText(value)
    except RuntimeError:
        _state["label"] = None


def _later(*_args):
    timer = _state["timer"]
    if timer is not None:
        timer.start(DELAY_MS)


class _Observer(object):
    def addSelection(self, *args):
        _later()

    def removeSelection(self, *args):
        _later()

    def setSelection(self, *args):
        _later()

    def clearSelection(self, *args):
        _later()


def start():
    if _state["observer"] is not None or not App.ParamGet(PREF).GetBool("QuickMeasure", True):
        return False
    from PySide import QtCore, QtWidgets
    from hybriddesign.gui import status
    label = QtWidgets.QLabel(Gui.getMainWindow().statusBar())
    label.setObjectName("HDQuickMeasure")
    label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    status.add_permanent(label)
    timer = QtCore.QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(_update)
    _state.update(label=label, timer=timer, observer=_Observer())
    Gui.Selection.addObserver(_state["observer"], 0)
    return True


def stop():
    obs = _state["observer"]
    if obs is not None:
        try:
            Gui.Selection.removeObserver(obs)
        except Exception:
            pass
    label = _state["label"]
    if label is not None:
        try:
            label.deleteLater()
        except RuntimeError:
            pass
    _state.update(label=None, timer=None, observer=None)
