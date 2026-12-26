# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HD's own measurement type, registered into FreeCAD's Measure chooser."""
import FreeCAD as App
import Part

from hybriddesign.ops import measure

TYPE_ID = "HD_MEASURE"
TYPE_LABEL = "HD Measure"
OBJECT_TYPE = "Measure::MeasurePython"
PARAM = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
KEY = "MeasureType"


def wanted():
    return App.ParamGet(PARAM).GetBool(KEY, True)


def _base_class():
    try:
        from UtilsMeasure import MeasureBasePython
        return MeasureBasePython
    except Exception:
        try:
            import os
            import sys
            for mod_dir in getattr(App, "__ModDirs__", []):
                if os.path.basename(os.path.normpath(mod_dir)).lower() == "measure":
                    if mod_dir not in sys.path:
                        sys.path.append(mod_dir)
            from UtilsMeasure import MeasureBasePython
            return MeasureBasePython
        except Exception:
            return None


def _shape(item):
    try:
        obj = item["object"]
        sub = item.get("subName") or ""
    except Exception:
        return None
    if obj is None or not sub:
        return None
    try:
        return measure.sub_shape(obj, sub)
    except Exception:
        return None


def _shapes(selection):
    out = []
    for item in selection or ():
        shape = _shape(item)
        if shape is None:
            return None
        out.append(shape)
    return out


def _make_class(base):
    class HDMeasure(base):
        def __init__(self, obj):
            obj.Proxy = self
            obj.addProperty("App::PropertyLinkSubGlobal", "Element1", "",
                            "The first picked element", locked=True)
            obj.addProperty("App::PropertyLinkSubGlobal", "Element2", "",
                            "The second picked element, when there is one", locked=True)
            obj.addProperty("App::PropertyString", "Readout", "",
                            "What the panel and the 3D view show", locked=True)
            obj.addProperty("App::PropertyFloat", "Result", "",
                            "The leading number: the distance, or the diameter of a single round pick",
                            locked=True)

        @classmethod
        def isValidSelection(cls, selection):
            if not selection or len(selection) > 2:
                return False
            return _shapes(selection) is not None

        @classmethod
        def isPrioritySelection(cls, selection):
            shapes = _shapes(selection)
            if shapes is None:
                return False
            if len(shapes) == 1:
                return (isinstance(shapes[0], Part.Face)
                        and measure.round_of(shapes[0]) is not None)
            if len(shapes) != 2:
                return False
            if all(isinstance(shape, Part.Vertex) for shape in shapes):
                return True
            return all(measure.round_of(shape) is not None for shape in shapes)

        @classmethod
        def getInputProps(cls):
            return ("Element1", "Element2")

        def getSubject(self, obj):
            out = []
            for name in ("Element1", "Element2"):
                link = getattr(obj, name, None)
                if link and link[0] is not None:
                    out.append(link[0])
            return tuple(out)

        def parseSelection(self, obj, selection):
            items = list(selection or ())
            obj.Element1 = (items[0]["object"], items[0].get("subName") or "")
            if len(items) > 1:
                obj.Element2 = (items[1]["object"], items[1].get("subName") or "")
            else:
                obj.Element2 = None
            self.execute(obj)

        def getResultString(self, obj):
            return getattr(obj, "Readout", "") or ""

        def _picked(self, obj):
            shapes = []
            for name in ("Element1", "Element2"):
                link = getattr(obj, name, None)
                if not link or link[0] is None:
                    continue
                subs = [s for s in (link[1] or [""]) if True]
                try:
                    shapes.append(measure.sub_shape(link[0], subs[0] if subs else ""))
                except Exception:
                    return []
            return shapes

        def execute(self, obj):
            shapes = self._picked(obj)
            if not shapes:
                return
            try:
                if len(shapes) == 2:
                    data = measure.pair(shapes[0], shapes[1])
                    lines = measure.pair_lines(data)
                    obj.Result = float(data["distance"])
                else:
                    data = measure.single(shapes[0])
                    lines = measure.single_lines(data)
                    obj.Result = float(data.get("diameter", data.get("length", data.get("area", 0.0))))
            except Exception as exc:
                App.Console.PrintLog("[HD] measure could not be read: %s\n" % exc)
                return
            obj.Readout = "\n".join(lines)
            placement = App.Placement()
            placement.Base = measure.anchor(data)
            obj.Placement = placement

        def onChanged(self, obj, prop):
            if prop in ("Element1", "Element2"):
                self.execute(obj)

    return HDMeasure


HDMeasure = None


def measure_class():
    global HDMeasure
    if HDMeasure is None:
        base = _base_class()
        if base is None:
            return None
        HDMeasure = _make_class(base)
    return HDMeasure


def register():
    global HDMeasure
    if not wanted():
        App.Console.PrintLog("[HD] HD Measure is switched off (%s): not registered\n" % KEY)
        return False
    manager = getattr(App, "MeasureManager", None)
    if manager is None:
        App.Console.PrintLog("[HD] no MeasureManager on this build: HD Measure not registered\n")
        return False
    if TYPE_ID in [t[0] for t in manager.getMeasureTypes()]:
        return True
    base = _base_class()
    if base is None:
        App.Console.PrintLog("[HD] the Measure module is absent: HD Measure not registered\n")
        return False
    if HDMeasure is None:
        HDMeasure = _make_class(base)
    try:
        manager.addMeasureType(TYPE_ID, TYPE_LABEL, HDMeasure)
    except Exception as exc:
        App.Console.PrintLog("[HD] HD Measure could not be registered: %s\n" % exc)
        return False
    App.Console.PrintLog("[HD] measure types: %s\n" % ", ".join(t[0] for t in manager.getMeasureTypes()))
    return True


def registered():
    manager = getattr(App, "MeasureManager", None)
    if manager is None:
        return False
    return TYPE_ID in [t[0] for t in manager.getMeasureTypes()]


def make(doc, name="HDMeasurement"):
    cls = measure_class()
    if cls is None:
        return None
    obj = doc.addObject(OBJECT_TYPE, name)
    cls(obj)
    return obj
