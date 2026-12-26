# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""View provider of HybridDesign's PartDesign features that have no panel of their own."""
from hybriddesign.gui.provider_object import provider_object
import FreeCAD as App


class FeatureViewProvider:
    def __init__(self, vobj):
        vobj.Proxy = self
        self.Object = provider_object(vobj)

    def attach(self, vobj):
        self.Object = provider_object(vobj)

    def dumps(self):
        return None

    def loads(self, state):
        return None


def attach(feature):
    if not App.GuiUp:
        return False
    vobj = getattr(feature, "ViewObject", None)
    if vobj is None:
        return False
    try:
        if getattr(vobj, "Proxy", None) is not None:
            return True
        FeatureViewProvider(vobj)
    except Exception as exc:
        App.Console.PrintLog("[HD] view provider not attached to %s: %s\n" % (getattr(feature, "Name", feature), exc))
        return False
    return True


def attach_missing(doc):
    from hybriddesign.gui import fillet_view, modify_view, offset_face_view
    from hybriddesign.ops import fillet_feature, offset_face
    out = []
    if not App.GuiUp:
        return out
    for obj in doc.Objects:
        try:
            if not obj.isDerivedFrom("PartDesign::FeaturePython") and not obj.isDerivedFrom("Part::FeaturePython"):
                continue
            view = obj.ViewObject
            if view is None or not isinstance(getattr(view, "Proxy", None), (int, type(None))):
                continue
            ours = type(getattr(obj, "Proxy", None)).__module__.startswith("hybriddesign.")
            if obj.isDerivedFrom("Part::FeaturePython"):
                if view.Proxy is None:
                    view.Proxy = 0
                    out.append(obj.Name)
            elif fillet_feature.is_hd_blend(obj):
                if fillet_view.attach(obj):
                    out.append(obj.Name)
            elif modify_view.kind_of(obj):
                if modify_view.attach(obj):
                    out.append(obj.Name)
            elif offset_face.is_offset_face(obj):
                if offset_face_view.attach(obj):
                    out.append(obj.Name)
            elif ours:
                FeatureViewProvider(view)
                out.append(obj.Name)
        except Exception as exc:
            App.Console.PrintLog("[HD] view provider not attached to %s: %s\n" % (getattr(obj, "Name", "?"), exc))
    return out
