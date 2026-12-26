# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The Section view as a document object: a row in the tree, and nothing else."""
import FreeCAD as App

MARK = "HD_SectionView"
LABEL = "Section"
AXES = ("X", "Y", "Z")
FACE = "Face"
AXIS_CHOICES = AXES + (FACE,)


PLANE_PROPERTIES = (("App::PropertyVector", "PlaneOrigin", "A point of the picked plane (offset 0)"),
                    ("App::PropertyVector", "PlaneNormal", "The normal of the picked plane, out of the picked face"),
                    ("App::PropertyString", "PlaneReference", "What the plane was picked on"))


def is_section(obj):
    return obj is not None and MARK in getattr(obj, "PropertiesList", [])


def sections(doc):
    return [obj for obj in doc.Objects if is_section(obj)]


class SectionView(object):
    def __init__(self, obj=None):
        if obj is not None:
            self.attach_properties(obj)
            obj.Proxy = self

    @staticmethod
    def attach_properties(obj):
        def add(kind, name, doc, value=None, enum=None):
            if name not in obj.PropertiesList:
                obj.addProperty(kind, name, "Section", doc)
                if enum is not None:
                    setattr(obj, name, list(enum))
                if value is not None:
                    setattr(obj, name, value)
            return getattr(obj, name)

        add("App::PropertyBool", MARK, "Marks this object as a HybridDesign section view", True)
        add("App::PropertyEnumeration", "Axis", "Which way the cutting plane faces (Face: the picked plane)",
            enum=AXIS_CHOICES)
        add("App::PropertyDistance", "Offset",
            "Distance of the plane from the centre of the visible scene (Face: from the picked plane, along its "
            "normal)", 0.0)
        add("App::PropertyBool", "Flipped", "Keep the other half", False)
        add("App::PropertyBool", "ThreePlanes", "Cut with three orthogonal planes", False)
        add("App::PropertyBool", "Caps", "Cap and hatch the cut faces", True)
        add("App::PropertyBool", "Manipulator", "Show FreeCAD's own handle on the plane", False)

        add("App::PropertyMap", "HatchMaterials",
            "Hatch pattern per part, when it is not the general-purpose metal one", {})
        return obj

    def execute(self, obj):
        return None

    def onDocumentRestored(self, obj):
        self.attach_properties(obj)
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, _state):
        return None


def create(doc, name=LABEL):
    obj = doc.addObject("App::FeaturePython", name)
    obj.Label = name
    SectionView(obj)
    plane_properties(obj)
    if App.GuiUp:
        try:
            from hybriddesign.gui import section_view
            section_view.SectionViewProvider(obj.ViewObject)
        except Exception as exc:
            App.Console.PrintLog("[HD] section: no view provider (%s)\\n" % exc)
    obj.purgeTouched()
    return obj


def plane_properties(obj):
    added = False
    for kind, name, doc in PLANE_PROPERTIES:
        if name not in obj.PropertiesList:
            obj.addProperty(kind, name, "Section", doc)
            added = True
    try:
        choices = list(obj.getEnumerationsOfProperty("Axis") or [])
    except Exception:
        choices = list(AXIS_CHOICES)
    if FACE not in choices:
        current = str(obj.Axis)
        obj.Axis = list(AXIS_CHOICES)
        obj.Axis = current if current in AXIS_CHOICES else AXES[0]
        added = True
    return added


def _vector(value):
    return tuple(float(v) for v in (value.x, value.y, value.z))


def plane_of(obj):
    if "PlaneNormal" not in getattr(obj, "PropertiesList", []):
        return None
    normal = _vector(obj.PlaneNormal)
    if sum(v * v for v in normal) < 1e-18:
        return None
    return {"origin": _vector(obj.PlaneOrigin), "normal": normal, "ref": str(getattr(obj, "PlaneReference", ""))}


def settings_of(obj):
    offset = getattr(obj, "Offset", 0.0)
    return {"materials": dict(getattr(obj, "HatchMaterials", {}) or {}),
            "axis": str(getattr(obj, "Axis", "X")),
            "offset": float(getattr(offset, "Value", offset)),
            "flipped": bool(getattr(obj, "Flipped", False)),
            "three": bool(getattr(obj, "ThreePlanes", False)),
            "caps": bool(getattr(obj, "Caps", True)),
            "manipulator": bool(getattr(obj, "Manipulator", False)),
            "plane": plane_of(obj)}


def write_settings(obj, settings):
    changed = []
    current = settings_of(obj)
    plane = settings.get("plane")
    if (plane or settings.get("axis") == FACE) and plane_properties(obj):
        current = settings_of(obj)
    if "plane" in settings and plane != current.get("plane"):
        if plane is None:
            if current.get("plane") is not None:
                obj.PlaneNormal = App.Vector(0, 0, 0)
                changed.append("PlaneNormal")
        else:
            obj.PlaneOrigin = App.Vector(*plane["origin"])
            obj.PlaneNormal = App.Vector(*plane["normal"])
            obj.PlaneReference = str(plane.get("ref") or "")
            changed += ["PlaneOrigin", "PlaneNormal", "PlaneReference"]
    mapping = {"axis": "Axis", "offset": "Offset", "flipped": "Flipped",
               "three": "ThreePlanes", "caps": "Caps", "manipulator": "Manipulator",
               "materials": "HatchMaterials"}
    for key, prop in mapping.items():
        if key not in settings:
            continue
        if current.get(key) == settings[key]:
            continue
        setattr(obj, prop, settings[key])
        changed.append(prop)
    return changed


def snapshot(obj):
    try:
        choices = list(obj.getEnumerationsOfProperty("Axis") or [])
    except Exception:
        choices = None
    return {"settings": settings_of(obj), "properties": set(obj.PropertiesList), "axis_choices": choices}


def restore(obj, snap):
    if snap is None:
        return []
    changed = write_settings(obj, snap["settings"])
    for _kind, name, _doc in PLANE_PROPERTIES:
        if name in obj.PropertiesList and name not in snap["properties"]:
            obj.removeProperty(name)
            changed.append(name)
    choices = snap.get("axis_choices")
    if choices is not None:
        try:
            now = list(obj.getEnumerationsOfProperty("Axis") or [])
        except Exception:
            now = choices
        if now != choices:
            current = str(obj.Axis)
            obj.Axis = list(choices)
            obj.Axis = current if current in choices else choices[0]
            changed.append("Axis")
    return changed
