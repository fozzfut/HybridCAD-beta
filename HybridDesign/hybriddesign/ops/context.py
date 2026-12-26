# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What the document is at the moment: its root assembly, the active component and body, the labels."""
import re

import FreeCAD as App

from hybriddesign import HDError, log

ASSEMBLY_TYPE = "Assembly::AssemblyObject"
JOINT_GROUP_TYPE = "Assembly::JointGroup"
PART_TYPE = "App::Part"
BODY_TYPE = "PartDesign::Body"
CONTAINER_TYPES = (ASSEMBLY_TYPE, PART_TYPE)


ORIGIN_TYPE = "App::Origin"


MAIN_PROP = "HD_MainAssembly"


_headless_active = {}


def _gui_view(doc):
    if not App.GuiUp:
        return None
    try:
        import FreeCADGui as Gui
        gdoc = Gui.getDocument(doc.Name)
        return gdoc.ActiveView if gdoc else None
    except Exception:
        return None


def is_type(obj, type_id):
    return obj is not None and obj.TypeId == type_id


def is_container(obj):
    if obj is None:
        return False
    if getattr(obj, "TypeId", None) in CONTAINER_TYPES:
        return True
    try:
        return bool(obj.isDerivedFrom(PART_TYPE))
    except Exception:
        return False


def is_body(obj):
    return is_type(obj, BODY_TYPE)


def is_assembly(obj):
    return is_type(obj, ASSEMBLY_TYPE)


def parent_container(obj):
    try:
        parent = obj.getParentGeoFeatureGroup()
    except Exception:
        return None
    return parent if parent is not None else absorber(obj)


def top_objects(doc):
    return [o for o in doc.Objects if o.getParentGeoFeatureGroup() is None and o.getParentGroup() is None
            and absorber(o) is None]


def is_source(obj):
    if getattr(obj, "Visibility", True) or not (is_body(obj) or is_container(obj)):
        return False
    users = [u for u in obj.InList if u.Document is obj.Document]
    return (any(u.isDerivedFrom("App::Link") and getattr(u, "LinkedObject", None) is obj for u in users)
            and not any(hasattr(u, "JointType") or hasattr(u, "ObjectToGround") for u in users))


def absorber(body):
    if not is_body(body):
        return None
    try:
        parent = body.getParentGeoFeatureGroup()
        users = [parent] if parent is not None else body.InList
    except Exception:
        return None
    for user in users:
        if user.isDerivedFrom("PartDesign::Boolean") and getattr(user, "UseLegacyBodyPlacement", True) \
                and body in (user.Group or []):
            return user
    return None


def carrying_combine(obj):
    try:
        body = obj if is_body(obj) else obj.getParentGeoFeatureGroup()
        if body is None or not is_body(body) or body.getParentGeoFeatureGroup() is not None:
            return None
    except Exception:
        return None
    return absorber(body)


def body_of(obj):
    if obj is None:
        return None
    if is_body(obj):
        return obj
    parent = parent_container(obj)
    if parent is not None and is_body(parent):
        return parent

    for p in obj.InList:
        if p.TypeId == "App::Origin":
            for q in p.InList:
                if is_body(q):
                    return q
    return None


LINK_TYPES = ("App::Link", "App::LinkPython")


def rolled_back(body):
    solid = [o for o in body.Group if o.isDerivedFrom("PartDesign::Feature")]
    return bool(solid) and body.Tip is not None and body.Tip is not solid[-1]


def linked_body(obj):
    if getattr(obj, "TypeId", "") not in LINK_TYPES:
        return None
    try:
        if int(getattr(obj, "ElementCount", 0) or 0):
            return None
        linked = obj.getLinkedObject(True)
    except Exception:
        return None
    if linked is None or linked is obj or not is_body(linked):
        return None
    return linked


def component_of(obj):
    if obj is None:
        return None
    if is_container(obj):
        return obj
    node = body_of(obj) or obj
    parent = parent_container(node)
    while parent is not None and not is_container(parent):
        parent = parent_container(parent)
    return parent


def part_title(obj):
    part = component_of(obj)
    if part is None or part is obj or is_assembly(part) or not is_body(obj):
        return obj.Label
    if len(bodies_in(part, recursive=False)) < 2:
        return part.Label
    return "%s / %s" % (part.Label, obj.Label)


def standing_in(obj):
    return component_of(obj) if is_body(obj) else parent_container(obj)


def enclosing_assemblies(obj):
    out, seen = [], set()
    node = obj
    while node is not None and getattr(node, "Name", None) not in seen:
        seen.add(node.Name)
        if is_assembly(node):
            out.append(node)
        node = parent_container(node)
    return out


def nearest_assembly(obj):
    found = enclosing_assemblies(obj)
    return found[0] if found else None


def is_inside(body, obj):
    if obj is None or body is None:
        return False
    if obj is body:
        return True
    if body_of(obj) is body:
        return True
    return False


def all_roots(doc):
    roots = [o for o in doc.Objects if is_type(o, ASSEMBLY_TYPE) and parent_container(o) is None]
    main = _marked_main(roots)
    if main is not None:
        roots = [main] + [r for r in roots if r is not main]
    return roots


def _marked_main(roots):
    for r in roots:
        try:
            if getattr(r, MAIN_PROP, False):
                return r
        except Exception:
            continue
    return None


def main_assembly(doc):
    roots = all_roots(doc)
    return roots[0] if roots else None


def set_main_assembly(assembly):
    if not is_assembly(assembly):
        raise HDError("Not an assembly: %s" % getattr(assembly, "Label", assembly))
    doc = assembly.Document
    for r in all_roots(doc):
        _set_main_flag(r, r is assembly)
    return assembly


def _set_main_flag(assembly, value):
    try:
        if MAIN_PROP not in assembly.PropertiesList:
            if not value:
                return
            assembly.addProperty("App::PropertyBool", MAIN_PROP, "HybridDesign",
                                 "New components go into this assembly (HybridDesign)")
        setattr(assembly, MAIN_PROP, bool(value))
    except Exception as exc:
        log("could not mark %s as the main assembly: %s" % (getattr(assembly, "Label", assembly), exc))


def ensure_main_assembly(doc, adopt=True):
    main = main_assembly(doc)
    if main is None:
        main = ensure_root(doc, adopt=adopt)
    if not getattr(main, MAIN_PROP, False):
        set_main_assembly(main)
    return main


def find_root(doc):
    roots = all_roots(doc)
    if not roots:
        return None
    if len(roots) > 1 and not getattr(roots[0], MAIN_PROP, False):
        active = _active_obj(doc, "part")
        if active is not None:
            for r in roots:
                if active is r or component_of(active) is r:
                    return r
    return roots[0]


def find_joint_group(assembly):
    for o in getattr(assembly, "Group", []) or []:
        if is_type(o, JOINT_GROUP_TYPE):
            return o
    return None


def joint_group(assembly):
    jg = find_joint_group(assembly)
    if jg is not None:
        return jg
    return assembly.newObject(JOINT_GROUP_TYPE, "Joints")


def _links_a_part(obj):
    if obj.TypeId != "App::Link":
        return False
    src = obj.getLinkedObject(True)
    return src is not None and src.Document is not obj.Document and (is_container(src) or is_body(src))


def bring_in(root, objects):
    for o in objects:
        if not root.Placement.isIdentity():
            o.Placement = root.Placement.inverse() * o.Placement
        root.addObject(o)
        log("%s went into %s" % (o.Label, root.Label))


def ensure_root(doc, adopt=True):
    root = find_root(doc)
    if root is None:
        loose = [o for o in doc.Objects if parent_container(o) is None
                 and (o.TypeId in (BODY_TYPE, PART_TYPE) or _links_a_part(o))] if adopt else []
        root = doc.addObject(ASSEMBLY_TYPE, "Assembly")
        root.Type = "Assembly"
        root.Label = "Assembly"
        joint_group(root)
        for o in loose:
            try:
                root.addObject(o)
            except Exception as exc:
                log("could not move %s into root assembly: %s" % (o.Label, exc))
        if _marked_main(all_roots(doc)) is None:
            _set_main_flag(root, True)
        log("created root assembly %s in %s (%d objects moved in, main=%s)"
            % (root.Name, doc.Name, len(loose), bool(getattr(root, MAIN_PROP, False))))
        set_active_component(root)
    else:
        if root.Type != "Assembly":
            root.Type = "Assembly"
        joint_group(root)
    return root


def _active_obj(doc, key):
    view = _gui_view(doc)
    if view is not None:
        try:
            return view.getActiveObject(key)
        except Exception:
            return None
    name = _headless_active.get(doc.Name, {}).get(key)
    return doc.getObject(name) if name else None


def own_way(doc, obj):
    if obj is None or obj.Document is not doc or not any(u.TypeId in LINK_TYPES for u in obj.InList):
        node, linked = obj, False
        while node is not None and not linked:
            linked = node.Document is doc and any(u.TypeId in LINK_TYPES for u in node.InList)
            node = parent_container(node)
        if not linked:
            return None
    names, node = [], obj
    while True:
        up = parent_container(node)
        if up is None:
            return (node, "".join(reversed(names))) if names else None
        names.append(node.Name + ".")
        node = up


def _set_active_obj(doc, key, obj):
    view = _gui_view(doc)
    if view is not None:
        try:
            from hybriddesign.gui import tree_fold
            way = own_way(doc, obj)
            if key == "pdbody":
                import FreeCADGui as Gui
                from hybriddesign.gui import linked
                gdoc = Gui.getDocument(doc.Name)
                users = view_body(doc) if not linked.is_auto(gdoc) else None
            if way is None:
                tree_fold.hd_set_active(doc.Name, view, key, obj)
            else:
                tree_fold.hd_set_active(doc.Name, view, key, *way)
            if key == "pdbody":
                linked.hd_activated(gdoc, users, obj)
        except Exception as exc:
            log("setActiveObject(%s) failed: %s" % (key, exc))
    _headless_active.setdefault(doc.Name, {})[key] = obj.Name if obj is not None else None


def active_component(doc):
    obj = _active_obj(doc, "part")
    if obj is not None and is_container(obj) and obj.Document is doc:
        return obj
    return ensure_main_assembly(doc)


def set_active_component(obj):
    if not is_container(obj):
        raise HDError("Not a component: %s" % getattr(obj, "Label", obj))
    _set_active_obj(obj.Document, "part", obj)


def active_body(doc):
    obj = view_body(doc)
    return obj if obj is not None and obj.Document is doc else None


def view_body(doc):
    obj = _active_obj(doc, "pdbody")
    return obj if is_body(obj) else None


def set_active_body(body):
    if body is not None and not is_body(body):
        raise HDError("Not a body: %s" % getattr(body, "Label", body))
    _set_active_obj(body.Document if body is not None else App.ActiveDocument, "pdbody", body)
    if body is not None:
        comp = component_of(body)
        if comp is not None:
            _set_active_obj(body.Document, "part", comp)


def clear_active(doc):
    _headless_active.pop(doc.Name, None)


def headless_active(doc):
    return dict(_headless_active.get(doc.Name, {}))


def restore_headless_active(doc, kept):
    names = {key: name for key, name in (kept or {}).items() if name and doc.getObject(name) is not None}
    if names:
        _headless_active[doc.Name] = names


def next_label(doc, prefix):
    pat = re.compile(r"^%s(\d+)$" % re.escape(prefix))
    best = 0
    for o in doc.Objects:
        m = pat.match(o.Label)
        if m:
            best = max(best, int(m.group(1)))
    return "%s%d" % (prefix, best + 1)


def next_name(doc, label):
    taken = {o.Label for o in doc.Objects}
    ends = re.match(r"^(.*?)(\d*)$", label)
    base, number = ends.group(1), int(ends.group(2) or 0)
    if base and not re.search(r"\d", base) and (number < 2 or base in ("Component", "Body", "Part") or base in taken
                                                or "%s%d" % (base, number - 1) in taken):
        return next_label(doc, base)
    base, number = re.sub(r" \(\d+\)$", "", label), 2
    while "%s (%d)" % (base, number) in taken:
        number += 1
    return "%s (%d)" % (base, number)


def new_body(doc, component=None, name=None):
    comp = component if component is not None else active_component(doc)
    label = name or next_label(doc, "Body")
    body = comp.newObject(BODY_TYPE, "Body")
    body.Label = label
    set_active_body(body)
    return body


def new_body_beside(body, name=None):
    doc = body.Document
    label = name or next_label(doc, "Body")
    new = doc.addObject(BODY_TYPE, "Body")
    new.Label = label
    try:
        group = body.getParentGroup()
    except Exception:
        group = None
    if group is not None and not is_container(group) and hasattr(group, "addObject"):
        group.addObject(new)
    set_active_body(new)
    return new


def ensure_body(doc, component=None):
    body = active_body(doc)
    if body is not None:
        return body
    return new_body(doc, component)


def new_feature(body, type_id, name, before=None):
    feature = body.Document.addObject(type_id, name)
    try:
        feature.Visibility = False
    except Exception:
        pass
    if before is None:
        body.addObject(feature)
        return feature
    base = before.BaseFeature
    body.insertObject(feature, before, False)
    before.BaseFeature = base
    before.purgeTouched()
    body.Tip = feature
    return feature


REVEALED = []


def reveal(feature, like=None):
    body = body_of(feature)
    shown = []
    if body is not None:
        for obj in body.Group:
            try:
                if obj is not feature and obj.isDerivedFrom("PartDesign::Feature") and obj.Visibility:
                    shown.append(obj)
            except Exception:
                continue
    carry_appearance(like if like is not None else (shown[0] if shown else None), feature)
    try:
        feature.Visibility = True
    except Exception:
        return
    for obj in shown:
        try:
            if obj.Visibility:
                obj.Visibility = False
        except Exception:
            continue
    for listener in list(REVEALED):
        try:
            listener(feature, body)
        except Exception as exc:
            App.Console.PrintLog("[HD] reveal listener failed: %s\n" % exc)


def carry_appearance(source, target):
    if source is None or target is None or source is target or not App.GuiUp:
        return False
    try:
        materials = source.ViewObject.ShapeAppearance
        if len(materials) != 1:
            return False
        target.ViewObject.ShapeAppearance = materials
        return True
    except Exception:
        return False


def remove_feature(feature):
    doc = feature.Document
    body = body_of(feature)
    base = getattr(feature, "BaseFeature", None)
    was_tip = body is not None and body.Tip is feature
    doc.removeObject(feature.Name)
    if was_tip and body.Tip is None and base is not None:
        body.Tip = base
    if was_tip and base is not None and body.Tip is base:
        try:
            base.Visibility = True
        except Exception:
            pass
    doc.recompute()
    return body


def bodies_in(container, recursive=True):
    out = []
    for o in getattr(container, "Group", []):
        if is_body(o):
            out.append(o)
        elif recursive and is_container(o):
            out.extend(bodies_in(o, True))
    return out


def shows(shown, body, _seen=None):
    seen = set() if _seen is None else _seen
    if shown is None or shown in seen:
        return False
    seen.add(shown)
    if shown is body or is_body(shown):
        return shown is body
    inside = getattr(shown, "Group", None)
    if inside is None:
        return body in shown.OutListRecursive
    return any(shows(o.getLinkedObject(True), body, seen) for o in inside)


def all_bodies(doc):
    return [o for o in doc.Objects if is_body(o)]
