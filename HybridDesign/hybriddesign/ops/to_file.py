# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Save to File: a component or a body of a design goes into a FreeCAD file of its own, and a link takes its place."""
import os

import FreeCAD as App

from hybriddesign import HDError, log
from hybriddesign.ops import context

TOL = 1e-6


def _chain(obj):
    from hybriddesign.ops import component
    return component.container_chain(obj)


def target_of(obj):
    from hybriddesign.ops import external
    node = obj
    while node is not None:
        if context.is_assembly(node):
            raise HDError("%s is an assembly - Save to File takes a component or a body" % node.Label,
                          "Pick a component (or a body) inside it")
        if node.TypeId == context.PART_TYPE or context.is_body(node):
            return node, context.is_body(node)
        node = context.parent_container(node)
    if obj.TypeId == "Part::Feature" and external.convertible(obj):
        return obj, False
    raise HDError("%s is not in a component or a body" % obj.Label, "Pick a component or a body")


def members(top):
    out = []
    for o in top.Document.Objects:
        if o is top or top.Name in [c.Name for c in _chain(o)]:
            out.append(o)
            continue

        if o.TypeId == "App::Origin" or o.TypeId in ("App::Line", "App::Plane", "App::Point"):
            owner = o if o.TypeId == "App::Origin" else next((u for u in o.InList if u.TypeId == "App::Origin"), None)
            if owner is not None and any(getattr(u, "Origin", None) is owner and (u is top or top.Name in [
                    c.Name for c in _chain(u)]) for u in owner.InList):
                out.append(o)
    return out


def _is_joint(obj):
    return hasattr(obj, "ObjectToGround") or (hasattr(obj, "Reference1") and hasattr(obj, "JointType"))


def _placement_paths(obj):
    return [(p, e) for p, e in (obj.ExpressionEngine or []) if p.lstrip(".").startswith("Placement")]


def _named(obj):
    body = context.body_of(obj)
    return "%s (%s)" % (obj.Label, body.Label) if body is not None and body is not obj else obj.Label


def outside(top, inside):
    names = set(o.Name for o in inside)
    above = set(o.Name for o in _chain(top)[1:])
    users, uses = [], []
    placing = " ".join(e for _, e in _placement_paths(top))
    for o in inside:
        for u in o.InList:
            if u.Name in names or u.Name in above or _is_joint(u) or u in users:
                continue
            if o is top and u.TypeId == "App::Link" and getattr(u, "LinkedObject", None) is top:
                continue
            users.append(u)
        for d in o.OutList:
            if d.Name in names or d in uses:
                continue
            if d.Document is not top.Document:
                continue
            if o is top and (d.Name in placing or d.Label in placing):
                continue
            uses.append(d)
    return users, uses


def _same_file(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def check(obj, path):
    top, is_body = target_of(obj)
    doc = top.Document
    if not doc.FileName:
        raise HDError("%s is not saved yet: a link finds its file from the design's own folder" % doc.Label,
                      "Save the design, then repeat Save to File")
    path = os.path.abspath(path)
    if not path.lower().endswith(".fcstd"):
        path += ".FCStd"
    if os.path.exists(path):
        raise HDError("%s exists already - Save to File never overwrites a file" % path, "Choose another file name")
    if _same_file(path, doc.FileName) or any(d.FileName and _same_file(d.FileName, path)
                                             for d in App.listDocuments().values()):
        raise HDError("%s is a file open in FreeCAD" % path, "Choose another file name")
    if not os.path.isdir(os.path.dirname(path)):
        raise HDError("The folder %s does not exist" % os.path.dirname(path), "Choose an existing folder")
    inside = members(top)
    users, uses = outside(top, inside)
    if users:
        raise HDError("%s use%s what is inside %s, and could not follow it into its file: %s"
                      % (", ".join(_named(u) for u in users[:6]), "s" if len(users) == 1 else "",
                         top.Label, ", ".join(sorted(set(_named(u) for u in users)))[:300]),
                      "Remove those uses first (an expression, a sketch's external geometry, a binder), "
                      "or move those objects into %s" % top.Label)
    if uses:
        raise HDError("%s uses %s, outside it: the file of its own would depend on this design"
                      % (top.Label, ", ".join(_named(d) for d in uses[:6])),
                      "Remove those uses first, or move them into %s" % top.Label)
    return top, is_body, inside, path


def default_path(obj):
    top, _ = target_of(obj)
    folder = os.path.dirname(top.Document.FileName) if top.Document.FileName else os.getcwd()
    base = "".join(c if c not in '<>:"/\\|?*' else "_" for c in top.Label).strip() or "Component"
    path, n = os.path.join(folder, base + ".FCStd"), 2
    while os.path.exists(path):
        path, n = os.path.join(folder, "%s_%d.FCStd" % (base, n)), n + 1
    return path


def _write_file(top, is_body, inside, path):
    from hybriddesign.ops import external
    label = os.path.splitext(os.path.basename(path))[0]

    active = App.ActiveDocument.Name if App.ActiveDocument is not None else None
    new = App.newDocument(label, label, True)
    try:
        new.saveAs(path)
        copies = new.copyObject(inside, False)
        if not isinstance(copies, (list, tuple)):
            copies = [copies]
        mapping = dict((o.Name, c.Name) for o, c in zip(inside, copies))
        copy_top = new.getObject(mapping[top.Name])
        for p, _ in _placement_paths(copy_top):
            copy_top.setExpression(p, None)
        copy_top.Placement = App.Placement()
        part = copy_top
        if is_body:
            part = new.addObject(context.PART_TYPE, "Part")
            part.addObject(copy_top)
            part.Label = top.Label
        elif top.TypeId != context.PART_TYPE:
            part = new.addObject(context.PART_TYPE, "Part")
            part.addObject(copy_top)
            part.Label = top.Label
        new.recompute()

        for old, c in list(zip(inside, copies)):
            if c.TypeId != "Part::Feature" or not c.Shape.Solids:
                continue
            if any(getattr(u, "BaseFeature", None) is c for u in c.InList):
                continue
            label_c = c.Label
            body = external.to_body(c, new, separate=False)
            if len(body.Shape.Solids) > 1 and hasattr(body, "AllowCompound"):
                body.AllowCompound = True
            body.Label = label_c
            mapping[old.Name] = body.Name
        new.recompute()
        bad = [o.Label for o in new.Objects if "Invalid" in o.State]
        if bad:
            raise HDError("In the new file %s failed to build: %s" % (label, ", ".join(bad)))
        new.save()
        new.Label = label
        return part, mapping, new
    except BaseException:
        try:
            App.closeDocument(new.Name)
        except Exception:
            pass
        if os.path.exists(path):
            os.remove(path)
        raise
    finally:
        if active in App.listDocuments():
            App.setActiveDocument(active)


def _element_center(top, sub):
    import Part
    try:
        shape = Part.getShape(top, sub, needSubElement=True, noElementMap=True)
    except Exception:
        return None
    if shape.isNull():
        return None
    parent = context.parent_container(top)
    if parent is not None:
        shape = shape.transformGeometry(parent.getGlobalPlacement().toMatrix())
    return shape.BoundBox.Center


def _rewrite(sub, ref_top, top, link, prefix, mapping):
    parts = sub.split(".") if sub else [""]
    if ref_top is top:
        out, inner = list(prefix), parts
    elif top.Name in parts[:-1]:
        k = parts.index(top.Name)
        out, inner = parts[:k] + [link.Name] + list(prefix), parts[k + 1:]
    else:
        return sub, False
    for i, seg in enumerate(inner):
        out.append(mapping.get(seg, seg) if i < len(inner) - 1 else seg)
    return ".".join(out), True


def save(obj, path):
    top, is_body, inside, path = check(obj, path)
    doc = top.Document
    label = top.Label
    parent = context.parent_container(top)
    placement = App.Placement(top.Placement)
    expressions = _placement_paths(top)
    visible = bool(getattr(top, "Visibility", True))

    from hybriddesign.ops import component, joint_frames
    held = []
    for j in component.joints_of(top):
        for attr in ("Reference1", "Reference2"):
            ref = getattr(j, attr, None)
            if ref and ref[0] is not None:
                held.append((j, attr, [(s, _element_center(ref[0], s)) for s in ref[1]]))
    plain = sum(1 for o in inside if o.TypeId == "Part::Feature")
    twins = [u for u in top.InList if u.TypeId == "App::Link" and getattr(u, "LinkedObject", None) is top]
    part, mapping, new = _write_file(top, is_body, inside, path)
    written = path
    try:
        link = (parent.newObject if parent is not None else doc.addObject)("App::Link", "Link")
        link.LinkedObject = part
        link.Placement = placement
        for p, e in expressions:
            link.setExpression(p, e)
        prefix = [mapping[top.Name]] if part.Name != mapping[top.Name] else []

        for j in component.joints_of(top):
            if getattr(j, "ObjectToGround", None) is not None:
                if j.ObjectToGround is top:
                    j.ObjectToGround = link
                continue
            for attr in ("Reference1", "Reference2"):
                ref = getattr(j, attr, None)
                if not ref or ref[0] is None:
                    continue
                subs, touched = [], False
                for s in ref[1]:
                    new_sub, inside_ref = _rewrite(s, ref[0], top, link, prefix, mapping)
                    subs.append(new_sub)
                    touched = touched or inside_ref
                if touched:
                    setattr(j, attr, [link if ref[0] is top else ref[0], subs])
        for twin in twins:
            twin.LinkedObject = part
            for j in component.joints_of(twin):
                for attr in ("Reference1", "Reference2"):
                    ref = getattr(j, attr, None)
                    renamed = [_rewrite(s, ref[0], twin, twin, prefix, mapping) for s in ref[1]] if ref and ref[0] else []
                    if any(inside_ref for _sub, inside_ref in renamed):
                        joint_frames.point_again(j, attr, [ref[0], [sub for sub, _inside in renamed]])
        if parent is not None:
            group = list(parent.Group)
            if top in group and link in group:
                group.remove(link)
                group.insert(group.index(top), link)
                parent.Group = group
        names = [o.Name for o in reversed(inside)]
        for _ in range(3):
            for n in names:
                o = doc.getObject(n)
                if o is None:
                    continue
                try:
                    doc.removeObject(n)
                except Exception:
                    pass
        left = [n for n in names if doc.getObject(n) is not None]
        if left:
            raise HDError("%s could not be removed from %s: %s" % (label, doc.Label, ", ".join(left)))
        link.Label = label
        try:
            link.Visibility = visible
        except Exception:
            pass
        doc.recompute()
        moved = []
        for j, attr, before in held:
            ref = getattr(j, attr, None)
            for (old_sub, center), new_sub in zip(before, ref[1] if ref else []):
                now = _element_center(ref[0], new_sub)
                if center is not None and (now is None or (now - center).Length > 1e-4):
                    moved.append("%s %s" % (j.Label, new_sub))
        if moved:
            raise HDError("After Save to File the joints would hold other elements: %s" % ", ".join(moved),
                          "Nothing was changed")
    except BaseException:
        try:
            App.closeDocument(new.Name)
        except Exception:
            pass
        if os.path.exists(written):
            os.remove(written)
        raise
    log("%s saved to %s; the design links it (%d object(s) moved, %d plain shape(s) became bodies)"
        % (label, path, len(inside), plain))
    return link
