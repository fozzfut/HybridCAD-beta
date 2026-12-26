# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Assembly joints whose view was never made: the stock view provider given back."""
import FreeCAD as App


def is_joint(obj):
    return getattr(obj, "TypeId", "") == "App::FeaturePython" and (hasattr(obj, "JointType")
                                                                  or hasattr(obj, "ObjectToGround"))


def marks():
    out = set()
    for doc in App.listDocuments().values():
        for obj in doc.findObjects("App::FeaturePython"):
            proxy = getattr(getattr(obj, "ViewObject", None), "Proxy", None)
            for name in ("switch_JCS1", "switch_JCS2", "switch_JCS_preview", "transformSeparator"):
                node = getattr(proxy, name, None)
                if node is not None:
                    out.add(int(node.this))
    return out


def on_a_mark(path, marks):
    return path.getLength() > 2 and any(int(path.getNodeFromTail(i).this) in marks for i in (1, 2))


def _needs_view(obj):
    if hasattr(obj, "ObjectToGround"):
        vobj = getattr(obj, "ViewObject", None)
        return vobj is not None and not hasattr(getattr(vobj, "Proxy", None), "set_lock_position")
    if not hasattr(obj, "JointType") or not hasattr(obj, "Reference1"):
        return False
    vobj = getattr(obj, "ViewObject", None)
    if vobj is None:
        return False
    return not hasattr(getattr(vobj, "Proxy", None), "redrawJointPlacements")


def broken(doc):
    if not App.GuiUp:
        return []
    return [o for o in doc.Objects if _needs_view(o)]


def redraw():
    for doc in App.listDocuments().values():
        for joint in doc.findObjects("App::FeaturePython"):
            proxy = getattr(getattr(joint, "ViewObject", None), "Proxy", None)
            if hasattr(joint, "JointType") and hasattr(proxy, "redrawJointPlacements") and joint.isValid():
                proxy.redrawJointPlacements(joint)


def repair(doc, say=True):
    done = []
    joints = broken(doc)
    if not joints:
        return done
    import JointObject
    for j in joints:
        vobj = j.ViewObject
        try:
            if hasattr(j, "ObjectToGround"):
                JointObject.ViewProviderGroundedJoint(vobj)
                if not hasattr(vobj.Proxy, "transform"):
                    vobj.Proxy.attach(vobj)
                done.append(j.Label)
                continue

            vp = JointObject.ViewProviderJoint.__new__(JointObject.ViewProviderJoint)
            vp.app_obj = j
            if not vobj.hasExtension("Gui::ViewProviderSuppressibleExtensionPython"):
                vobj.addExtension("Gui::ViewProviderSuppressibleExtensionPython")
            vobj.Proxy = vp
            if not hasattr(vp, "switch_JCS1"):
                vp.attach(vobj)
            done.append(j.Label)
        except Exception as exc:
            App.Console.PrintWarning("[HD] %s: the view of joint %s could not be restored: %s\n"
                                     % (doc.Label, j.Label, exc))
    if done and say:
        App.Console.PrintMessage("[HD] %s: joint(s) %s had no view of their own (made by a script) - the Assembly "
                                 "view restored; save the file to keep it\n" % (doc.Label, ", ".join(done)))
    return done
