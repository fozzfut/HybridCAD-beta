# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Geometry reached through an App::Link into another document: which document an HD tool works in, the body it works on, and the body made active when the user picks it."""
import time

import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import HDError, main_thread
from hybriddesign.ops import context, geometry

PDBODY = "pdbody"
PDPART = "part"
_quiet = [0]
_observer = None
STATS = {"calls": 0, "activations": 0, "last_ms": 0.0, "max_ms": 0.0, "skipped": {}}


class quiet:
    def __enter__(self):
        _quiet[0] += 1
        return self

    def __exit__(self, *exc):
        _quiet[0] -= 1
        return False


def _alive(obj):
    try:
        obj.Name
        return True
    except Exception:
        return False


CONSTRUCT_COMMANDS = frozenset(("HD_OffsetPlane", "HD_PlaneAtAngle", "HD_Midplane", "HD_TangentPlane",
                                "HD_ThreePointPlane", "HD_AxisCylinder", "HD_AxisEdge", "HD_AxisTwoPoints",
                                "HD_PointVertex", "HD_PointCenter",

                                "HD_Coil"))


COMPONENT_COMMANDS = frozenset(("HD_NewBody",))


EDIT_COMMANDS = frozenset(("HD_EditExtrude", "HD_EditFeature", "HD_EditHole", "HD_EditPattern", "HD_EditPlane", "HD_EditSplit"))


def works_in_part_file(command_name):
    from hybriddesign.gui import external_picks
    return command_name in external_picks.COMMANDS or command_name in CONSTRUCT_COMMANDS or command_name in EDIT_COMMANDS


STOCK_BODY_ALIASES = frozenset(("HD_StockChamfer", "HD_Sweep", "HD_Loft", "HD_Box", "HD_Cylinder", "HD_Sphere",
                                "HD_Torus", "HD_JointOrigin"))


def prepare_stock(view_doc):
    if view_doc is None:
        return
    from hybriddesign.gui import selection
    picks = selection.picks(view_doc)
    work = operation_document(picks, view_doc)
    if work is not None and partial_files(work, view_doc, picks):
        picks = load_fully(work, view_doc, picks)
    elif work is None and not any(body_of_pick(p) is not None for p in picks):
        body = active_body(Gui.getDocument(view_doc.Name))[0]
        if body is not None and body.Document is not view_doc and body.Document.Partial:
            reload_full(body.Document, view_doc)
            picks = selection.picks(view_doc)

    gdoc = Gui.getDocument(view_doc.Name)
    if activate_for_picks(gdoc, picks, whole=True) is None and len(picks) == 1:
        shown = component_body(picks[0])
        if shown is not None and shown[0].Document is not view_doc and shown[0].Document.Partial:
            reload_full(shown[0].Document, view_doc)
            shown = component_body(next(iter(selection.picks(view_doc)), None))
        if shown is not None and may_activate(gdoc, shown[0]):
            activate_auto(gdoc, shown[0], picks[0].root, shown[1])
            Gui.Selection.clearSelection()


def component_body(pick):
    owner = getattr(pick, "owner", None)
    if owner is None or getattr(pick, "root", None) is None or context.body_of(owner) is not None:
        return None
    try:
        shown = owner.getLinkedObject(True)
        path = pick.path or ""
        if path and not path.endswith("."):
            path += "."
        if context.is_body(shown):
            return shown, path
        bodies = [o for o in getattr(shown, "Group", ()) if context.is_body(o)] if context.is_container(shown) else []
        return (bodies[0], "%s%s." % (path, bodies[0].Name)) if len(bodies) == 1 else None
    except Exception as exc:
        App.Console.PrintLog("[HD] the body of the picked component was not read: %s\n" % exc)
        return None


def occurrence(pick, view_doc):
    owner = getattr(pick, "owner", None)
    if owner is None or view_doc is None:
        return None
    if owner.Document is view_doc:
        root = getattr(pick, "root", None)
        if root is None or root.Document is not view_doc or not through_link(root, pick.path):
            return None
        from hybriddesign.gui.independent import LINK_TYPES
        chain = [root] + [o for o in root.getSubObjectList(pick.path or "") if o is not None]
        link = next(o for o in chain if o.TypeId in LINK_TYPES)

        return context.parent_container(link) if is_source(link.getLinkedObject(True)) else link
    sub = pick.path or ""
    end = sub.find(".")
    last = pick.root if pick.root.Document is view_doc else None
    while end >= 0:
        try:
            obj = pick.root.getSubObject(sub[:end + 1], retType=1)
        except Exception:
            obj = None
        if obj is None or obj.Document is not view_doc:
            break
        last = obj
        end = sub.find(".", end + 1)
    return last


def clean_path(path):
    return ".".join(part for part in (path or "").split(".") if not part.startswith(";"))


def joint_reference(pick, assembly=None):
    owner = getattr(pick, "owner", None)
    root = getattr(pick, "root", None)
    if owner is None or root is None:
        return None
    if owner.Document is root.Document and not through_link(root, pick.path):
        return None
    path = clean_path(pick.path)
    wanted = assembly

    def holds(obj):
        if not context.is_assembly(obj):
            return False
        return wanted is None or (obj.Document is wanted.Document and obj.Name == wanted.Name)

    assembly, rest = (root, path) if holds(root) else (None, "")
    end = path.find(".")
    while end >= 0:
        try:
            obj = root.getSubObject(path[:end + 1], retType=1)
        except Exception:
            obj = None
        if obj is None or obj.Document is not root.Document:
            break
        if holds(obj):
            assembly, rest = obj, path[end + 1:]
        end = path.find(".", end + 1)
    if assembly is None:
        if wanted is not None:
            raise HDError("%s is not inside the assembly %s" % (owner.Label, wanted.Label),
                          "Pick two elements inside the same assembly")
        raise HDError("%s is not inside an assembly of %s" % (owner.Label, root.Document.Label),
                      "Put the part's link into the assembly first")
    from hybriddesign.ops import joints
    _jo, UtilsAssembly = joints._mods()
    comp, sub = UtilsAssembly.getComponentReference(assembly, assembly, rest)
    if not comp:
        raise HDError("Cannot reference %s inside %s" % (rest, assembly.Label))
    return assembly, [comp, [sub, sub]]


def world_shape(pick):
    from hybriddesign.gui import selection
    from hybriddesign.ops import geometry
    prefix, _element = selection._split(pick.path or "")
    if not prefix:
        return None
    owner = pick.owner
    shown = geometry.shown_matrix(pick.root, prefix)
    frame = shown.multiply(geometry.global_placement(owner).toMatrix().inverse())
    shape = geometry.global_shape(owner).copy()
    shape.Placement = App.Placement(frame).multiply(shape.Placement)
    return shape


class Occurrence(object):
    __slots__ = ("body", "root", "path", "frame", "via")

    def __init__(self, body, root, path, frame, via):
        self.body, self.root, self.path, self.frame, self.via = body, root, path, frame, via

    def __repr__(self):
        return "Occurrence(%s#%s via %s%s)" % (self.body.Document.Name, self.body.Name, self.root.Name, "." + self.path)


CONTAINER_TYPES = ("App::Part", "Assembly::AssemblyObject", "App::DocumentObjectGroup", "App::LinkGroup")
OCCURRENCE_STATS = {"walks": 0, "last_ms": 0.0, "nodes": 0}


def _frame_at(root, path, obj):
    shown = geometry.shown_matrix(root, path)
    return App.Placement(shown).multiply(geometry.global_placement(obj).inverse())


def _visible(parent, child_name, obj):
    try:
        vis = parent.isElementVisible(child_name) if parent is not None else -1
    except Exception:
        vis = -1
    if vis < 0:
        try:
            return bool(obj.Visibility)
        except Exception:
            return True
    return bool(vis)


class _Found(Exception):
    pass


def reachable_bodies(view_doc, visible_only=True, max_nodes=20000, stop=None, below=None):
    import time as _time
    t0 = _time.perf_counter()
    out = []
    nodes = [0]

    def walk(root, path, holder, depth):
        try:
            names = holder.getSubObjects()
        except Exception:
            names = []
        for name in names or []:
            if nodes[0] >= max_nodes:
                return
            nodes[0] += 1
            sub = path + name
            if not sub.endswith("."):
                sub += "."
            try:
                obj = root.getSubObject(sub, retType=1)
            except Exception:
                obj = None
            if obj is None:
                continue
            if visible_only and not _visible(holder, name.rstrip("."), obj):
                continue
            try:
                target = obj.getLinkedObject(True)
            except Exception:
                target = obj
            if target is None:
                continue
            if context.is_body(target):
                try:
                    out.append(Occurrence(target, root, sub, _frame_at(root, sub, target), obj))
                except Exception as exc:
                    App.Console.PrintLog("[HD] no frame for %s: %s\n" % (sub, exc))
                    continue
                if stop is not None and stop(out[-1]):
                    raise _Found()
                continue
            if depth < 32 and (target.TypeId in CONTAINER_TYPES or obj.TypeId in CONTAINER_TYPES
                               or getattr(obj, "ElementCount", 0)):
                walk(root, sub, obj, depth + 1)

    try:
        if below is not None:
            walk(below[0], below[1], below[0].getSubObject(below[1], retType=1) if below[1] else below[0], 0)
        for root in context.top_objects(view_doc) if below is None else ():
            if visible_only and not _visible(None, root.Name, root):
                continue
            try:
                target = root.getLinkedObject(True)
            except Exception:
                target = root
            if context.is_body(target):
                try:
                    out.append(Occurrence(target, root, "", App.Placement(geometry.shown_matrix(root, ""))
                                          .multiply(geometry.global_placement(target).inverse()), root))
                except Exception:
                    continue
                if stop is not None and stop(out[-1]):
                    break
                continue
            walk(root, "", root, 0)
    except _Found:
        pass
    OCCURRENCE_STATS["walks"] += 1
    OCCURRENCE_STATS["nodes"] = nodes[0]
    OCCURRENCE_STATS["last_ms"] = (_time.perf_counter() - t0) * 1000.0
    return out


def own_place(obj):
    names, node = [], obj
    while True:
        up = context.parent_container(node)
        if up is None:
            return node, "".join(reversed(names))
        names.append(node.Name + ".")
        node = up


def hidden_at(root, path):
    holder, way = root, ""
    if not _visible(None, root.Name, root):
        return True
    for name in (n for n in path.split(".") if n):
        way += name + "."
        obj = root.getSubObject(way, retType=1)
        if obj is None or not _visible(holder, name, obj):
            return True
        holder = obj
    return False


def shown_place(body):
    place = own_place(body)
    if not hidden_at(*place):
        return place
    found = reachable_bodies(body.Document, stop=lambda o: o.body is body)
    return (found[-1].root, found[-1].path) if found and found[-1].body is body else None


def picked_parts(root, sub):
    from hybriddesign.gui import selection
    prefix, element = selection._split(sub or "")
    path, obj = "", root
    for name in [""] + [n for n in prefix.split(".") if n and not n.startswith(";")]:
        if name:
            path += name + "."
            obj = root.getSubObject(path, retType=1)
        shown = obj.getLinkedObject(True) if obj is not None else None
        if shown is None:
            return []
        if context.is_body(shown):
            hidden = shown.Document is root.Document and hidden_at(root, path)
            return [(shown,) + (hidden and shown_place(shown) or (root, path))]
    body = context.body_of(obj)
    if body is not None:
        return [(body,) + (shown_place(body) or own_place(body))]
    seen = []
    return [] if element else [(o.body, o.root, o.path) for o in reachable_bodies(
        root.Document, stop=lambda o: seen.append(o) or len(seen) > 1, below=(root, path))]


def own_part(root, sub):
    obj = root.getSubObject(sub, retType=1) if sub else root
    shown = obj.getLinkedObject(True) if obj is not None else None
    own = [b for b in context.bodies_in(shown, recursive=False) if b.ViewObject.Visibility] if (
        shown is not None and shown.TypeId == "App::Part") else []
    return (own[0], root, "%s%s." % (sub or "", own[0].Name)) if len(own) == 1 else None


def shown_plain_parts(doc, max_nodes=20000):
    from hybriddesign.ops import external
    found = {}
    order = []
    nodes = [0]

    def take(root, sub, obj):
        if obj.Document is not doc or not external.convertible(obj) or external.bodies_built_on(obj):
            return
        key = obj.Name
        if key in found:
            found[key] = None
            return
        try:
            shape = root.getSubObject(sub, retType=0) if sub else _top_shape(root)
        except Exception as exc:
            App.Console.PrintLog("[HD] no shape for %s: %s\n" % (sub or root.Name, exc))
            return
        if shape is None or shape.isNull() or not shape.Solids:
            return
        found[key] = (obj, shape)
        order.append(key)

    def walk(root, path, holder, depth):
        try:
            names = holder.getSubObjects()
        except Exception:
            names = []
        for name in names or []:
            if nodes[0] >= max_nodes:
                return
            nodes[0] += 1
            sub = path + name
            if not sub.endswith("."):
                sub += "."
            try:
                obj = root.getSubObject(sub, retType=1)
            except Exception:
                obj = None
            if obj is None or not _visible(holder, name.rstrip("."), obj):
                continue
            try:
                target = obj.getLinkedObject(True)
            except Exception:
                target = obj
            if target is None or context.is_body(target):
                continue
            if depth < 32 and (target.TypeId in CONTAINER_TYPES or obj.TypeId in CONTAINER_TYPES
                               or getattr(obj, "ElementCount", 0)):
                walk(root, sub, obj, depth + 1)
                continue
            take(root, sub, obj)

    for root in context.top_objects(doc):
        if not _visible(None, root.Name, root):
            continue
        try:
            target = root.getLinkedObject(True)
        except Exception:
            target = root
        if target is None or context.is_body(target):
            continue
        if target.TypeId in CONTAINER_TYPES or root.TypeId in CONTAINER_TYPES or getattr(root, "ElementCount", 0):
            walk(root, "", root, 0)
        else:
            take(root, "", root)
    return [found[k] for k in order if found[k] is not None]


def _top_shape(obj):
    import Part
    return Part.getShape(obj, "", needSubElement=False, transform=True)


def shows_other_files(view_doc, occurrences=None):
    occurrences = reachable_bodies(view_doc) if occurrences is None else occurrences
    return any(o.body.Document is not view_doc for o in occurrences)


def own_links_to(obj):
    from hybriddesign.gui.independent import LINK_TYPES, _linked
    return [u for u in dict.fromkeys(obj.InList) if u.Document is obj.Document and u.TypeId in LINK_TYPES
            and _linked(u)[0] is obj]


def is_shown(obj):
    node = obj
    while node is not None:
        holder = context.parent_container(node)
        if not _visible(holder, node.Name, node):
            return any(is_shown(link) for link in own_links_to(obj))
        node = holder
    return True


def is_source(body):
    return context.is_body(body) and context.parent_container(body) is None and any(
        context.parent_container(u) is not None for u in own_links_to(body))


def links_own_bodies(doc):
    from hybriddesign.gui.independent import LINK_TYPES

    def holds_body(obj, depth=0):
        return context.is_body(obj) or (depth < 32 and any(holds_body(o, depth + 1)
                                                           for o in getattr(obj, "Group", None) or []))

    for o in doc.Objects:
        if o.TypeId not in LINK_TYPES:
            continue
        try:
            shown = o.getLinkedObject(True)
            if shown is None or shown.Document is not doc or not holds_body(shown):
                continue
            if is_source(shown) and len(own_links_to(shown)) < 2:
                continue
            return True
        except Exception:
            continue
    return False


def _own_frame(doc, picks):
    for pick in picks or []:
        root, body = getattr(pick, "root", None), body_of_pick(pick)
        if root is None or body is None or root.Document is not doc or body.Document is not doc:
            continue
        path = body_path(root, pick.path or "", body)
        if path is None:
            continue
        return _frame_at(root, path, body) if through_link(root, path) else App.Placement()
    body, top, sub = active_body(Gui.getDocument(doc.Name))
    if body is not None and top is not None and body.Document is doc and through_link(top, sub):
        return _frame_at(top, sub, body)
    return App.Placement()


def doc_frame(doc, view_doc, picks=(), occurrences=None):
    if doc is view_doc:
        return _own_frame(doc, picks)
    for pick in picks or []:
        root = getattr(pick, "root", None)
        owner = getattr(pick, "owner", None)
        if root is None or owner is None or root.Document is not view_doc or owner.Document is not doc:
            continue
        path = pick.path or ""
        end = path.find(".")
        while end >= 0:
            prefix = path[:end + 1]
            try:
                obj = root.getSubObject(prefix, retType=1)
                target = obj.getLinkedObject(True) if obj is not None else None
            except Exception:
                target = None
            if target is not None and target.Document is doc:
                try:
                    return _frame_at(root, prefix, target)
                except Exception:
                    break
            end = path.find(".", end + 1)
    try:
        gdoc = Gui.getDocument(view_doc.Name)
        body, top, sub = active_body(gdoc)
        if body is not None and top is not None and body.Document is doc and top.Document is view_doc:
            return _frame_at(top, sub, body)
    except Exception:
        pass
    if occurrences is None:
        occurrences = reachable_bodies(view_doc, stop=lambda occ: occ.body.Document is doc)
    for occ in occurrences:
        if occ.body.Document is doc:
            return occ.frame
    return None


def stands_apart(pick, picks, doc, view_doc):
    from hybriddesign.gui import selection
    from hybriddesign.ops import placed
    owner, root = getattr(pick, "owner", None), getattr(pick, "root", None)
    if owner is None or root is None or owner.Document is not doc or root.Document is not view_doc:
        return False
    path, _element = selection._split(pick.path or "")
    try:
        mine = _frame_at(root, path, owner) if through_link(root, path) else App.Placement()
        frame = doc_frame(doc, view_doc, picks)
        return frame is not None and not placed.is_identity(frame.inverse().multiply(mine), 1e-7)
    except Exception as exc:
        App.Console.PrintLog("[HD] the place of %s was not read: %s\n" % (owner.Label, exc))
        return False


def body_of_pick(pick):
    try:
        return context.body_of(pick.owner)
    except Exception:
        return None


def body_path(root, sub, body):
    if root is body or root.getLinkedObject(True) is body:
        return ""
    end = sub.find(".")
    while end >= 0:
        prefix = sub[:end + 1]
        try:
            obj = root.getSubObject(prefix, retType=1)
        except Exception:
            obj = None
        if obj is None:
            return None
        if obj is body:
            return prefix
        try:
            if obj.getLinkedObject(True) is body:
                return prefix
        except Exception:
            pass
        end = sub.find(".", end + 1)
    return None


def operation_document(picks, view_doc):
    docs = []
    for pick in picks or []:
        body = body_of_pick(pick)
        if body is None:
            continue
        if all(body.Document is not d for d in docs):
            docs.append(body.Document)
    if not docs or (len(docs) == 1 and docs[0] is view_doc):
        return None
    if len(docs) > 1:
        raise HDError("The picks belong to parts of different files (%s)" % ", ".join(d.Label for d in docs),
                      "Pick geometry of one part at a time")
    doc = docs[0]
    if not doc.FileName:
        raise HDError("%s is not saved, so the assembly cannot show a change made in it" % doc.Label,
                      "Save %s first" % doc.Label)
    return doc


LOAD_STATS = {"loads": 0, "last_s": 0.0, "last_doc": ""}


RELOAD_LISTENERS = []


def _camera(view):
    try:
        cam = view.getCameraNode()
        return (cam.position.getValue().getValue(), cam.orientation.getValue().getValue())
    except Exception:
        return None


def reload_full(doc, view_doc=None):
    name, path, label = doc.Name, doc.FileName, doc.Label
    t0 = time.perf_counter()
    active_doc = App.ActiveDocument
    view_doc = view_doc or active_doc
    picks = []
    for sel in Gui.Selection.getSelectionEx("", 0):
        for sub in (list(sel.SubElementNames) or [""]):
            picks.append((sel.Object.Document.Name, sel.Object.Name, sub))
    bodies = []
    for gname in list(App.listDocuments()):
        try:
            gdoc = Gui.getDocument(gname)
            for key in (PDPART, PDBODY):
                body, top, sub = active_object(gdoc, key)
                if body is not None and top is not None and body.Document.Name == name:
                    bodies.append((gname, top.Name, sub, body.Name, key))
        except Exception:
            continue
    camera = None
    try:
        view = Gui.getDocument(view_doc.Name).ActiveView if view_doc is not None else None
        camera = _camera(view) if view is not None else None
    except Exception:
        view = None

    untouched = []
    for dname, d in App.listDocuments().items():
        try:
            g = Gui.getDocument(dname)
            if g is not None and not g.Modified and not any("Touched" in (o.State or []) for o in d.Objects):
                untouched.append(dname)
        except Exception:
            continue
    App.Console.PrintMessage("[HD] %s was opened only partly through the assembly: loading it fully, as you start to "
                             "edit it\n" % label)
    from hybriddesign import main_thread
    with main_thread.opening_for_hd():
        App.openDocument(path, hidden=True)
    try:
        if active_doc is not None:
            App.setActiveDocument(active_doc.Name)
            Gui.setActiveDocument(active_doc.Name)
    except Exception:
        pass
    with quiet():
        Gui.Selection.clearSelection()
        for dname, oname, sub in picks:
            try:
                Gui.Selection.addSelection(dname, oname, sub)
            except Exception as exc:
                App.Console.PrintLog("[HD] pick %s.%s not put back: %s\n" % (oname, sub, exc))
    for gname, top_name, sub, body_name, key in bodies:
        try:
            gdoc = Gui.getDocument(gname)
            top = gdoc.Document.getObject(top_name)
            from hybriddesign.gui import tree_fold
            tree_fold.hd_set_active(gname, gdoc.ActiveView, key, top, sub)
        except Exception as exc:
            App.Console.PrintLog("[HD] the active %s was not put back: %s\n" % (body_name, exc))
    try:
        if view is not None and camera is not None and _camera(view) != camera:
            cam = view.getCameraNode()
            cam.position.setValue(*camera[0])
            cam.orientation.setValue(*camera[1])
    except Exception:
        pass
    for dname in untouched:
        try:
            d = App.getDocument(dname)
            g = Gui.getDocument(dname)
            if g.Modified:
                d.purgeTouched()
                g.Modified = False
        except Exception:
            continue
    new = App.getDocument(name) if name in App.listDocuments() else None
    LOAD_STATS["loads"] += 1
    LOAD_STATS["last_s"] = time.perf_counter() - t0
    LOAD_STATS["last_doc"] = name
    App.Console.PrintLog("[HD] %s loaded fully in %.2f s\n" % (label, LOAD_STATS["last_s"]))
    if new is None or new.Partial:
        raise HDError("%s could not be loaded fully" % label, "Use Reload document in its tree menu, then retry")
    for listener in list(RELOAD_LISTENERS):
        try:
            listener(name)
        except Exception as exc:
            App.Console.PrintLog("[HD] after %s was loaded fully: %s\n" % (label, exc))
    return new


def partial_files(doc, view_doc, picks):
    out = []
    for pick in picks or []:
        body = body_of_pick(pick) if pick.root is not None else None
        if body is not None and body.Document is doc:
            for d in partial_on_the_way(pick.root, pick.path, doc):
                if all(d is not x for x in out):
                    out.append(d)
    return out + ([doc] if doc.Partial else [])


def partial_on_the_way(root, path, doc):
    from hybriddesign.gui import independent
    out = []
    for obj in independent._chain(root, path or ""):
        d = obj.Document
        if d is not doc and d is not root.Document and d.Partial and all(d is not x for x in out):
            out.append(d)
    return out


def load_fully(doc, view_doc, picks):
    from hybriddesign.gui import selection
    for name in [d.Name for d in partial_files(doc, view_doc, picks)]:
        reload_full(App.getDocument(name), view_doc)
    return [p for p in selection.picks(view_doc)]


RESTART_STATS = {"restarted": 0, "failed": 0, "last": ""}
_restarting = [False]


def _holder_of(obj):
    for gname in list(App.listDocuments()):
        try:
            gdoc = Gui.getDocument(gname)
            vp = gdoc.getInEdit() if gdoc is not None else None
            if vp is not None and getattr(vp, "Object", None) is obj:
                return gdoc
        except Exception:
            continue
    return None


def restart_edit_on_full_file(obj):
    if _restarting[0]:
        return False
    holder = _holder_of(obj)
    if holder is None or holder.Document is obj.Document or not obj.Document.Partial:
        return False
    try:
        info = holder.InEditInfo
    except Exception:
        info = None
    if not info:
        return False
    top, sub, _subelement, mode = info
    label, doc_name, obj_name = obj.Label, obj.Document.Name, obj.Name
    if top is None or top.Document is not holder.Document:
        return _restart_failed(obj, holder, "its path in the assembly is not known")
    _restarting[0] = True
    try:
        try:
            from hybriddesign.gui import edit_guard
            edit_guard._watched.pop(holder.Document.Name, None)
        except Exception:
            pass
        holder.resetEdit()
        if Gui.Control.activeDialog():
            Gui.Control.closeDialog()
        reload_full(App.getDocument(doc_name), holder.Document)
        holder.setEdit(top, int(mode), sub)
        new = App.getDocument(doc_name).getObject(obj_name)
        again = holder.InEditInfo
        if not again or holder.getInEdit() is None or holder.getInEdit().Object is not new:
            raise RuntimeError("the edit did not open again on %s" % sub)
        RESTART_STATS["restarted"] += 1
        RESTART_STATS["last"] = "%s.%s" % (doc_name, obj_name)
        App.Console.PrintMessage("[HD] %s: its file %s was loaded fully and the edit opened again on it, so what you "
                                 "change is saved\n" % (label, App.getDocument(doc_name).Label))
        return True
    except Exception as exc:
        try:
            obj = App.getDocument(doc_name).getObject(obj_name)
        except Exception:
            pass
        return _restart_failed(obj, holder, str(exc))
    finally:
        _restarting[0] = False


def _restart_failed(obj, holder, why):
    RESTART_STATS["failed"] += 1
    try:
        msg = ("%s could not be reopened on its fully loaded file (%s): %s is loaded only partly, so what you change in "
               "this edit is NOT saved. Leave the edit and start it again after picking a face of the part"
               % (obj.Label, why, obj.Document.Label))
        App.Console.PrintWarning("[HD] %s\n" % msg)
        from hybriddesign.gui import status
        status.show("HybridDesign: " + msg, 15000)
    except Exception:
        pass
    return False


class _EditStart:
    def slotInEdit(self, vobj):
        if _restarting[0]:
            return
        try:
            obj = vobj.Object
            if not obj.Document.Partial:
                return
        except Exception:
            return
        from PySide import QtCore

        QtCore.QTimer.singleShot(0, lambda: restart_edit_on_full_file(obj))

    def slotResetEdit(self, vobj):
        return None


_edit_start = None


def start_edit_restart():
    global _edit_start
    if _edit_start is not None:
        return
    _edit_start = _EditStart()
    main_thread.add_gui_observer(_edit_start)


UNSAVED_STATS = {"told": 0, "last": ""}


class _PartialStep:
    def slotCommitTransaction(self, doc):
        try:
            if not doc.Partial:
                return
            name = doc.Name
        except Exception:
            return
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, lambda: _tell_unsaved(name))


def _tell_unsaved(name):
    try:
        doc = App.getDocument(name) if name in App.listDocuments() else None
        if doc is None or not doc.Partial or not doc.UndoNames:
            return
        msg = ("'%s' in %s will NOT be saved: the assembly opened that file only in part. Undo it, open the file with "
               "Open Original File, then do it again" % (doc.UndoNames[0], doc.Label))
        UNSAVED_STATS["told"] += 1
        UNSAVED_STATS["last"] = msg
        App.Console.PrintWarning("[HD] %s\n" % msg)
        from hybriddesign.gui import status
        status.show("HybridDesign: " + msg, 15000)
    except Exception as exc:
        App.Console.PrintLog("[HD] a step in the partly loaded %s not told: %s\n" % (name, exc))


_partial_step = None


def start_partial_step_watch():
    global _partial_step
    if _partial_step is None:
        _partial_step = _PartialStep()
        main_thread.add_app_observer(_partial_step)


_poll = None
POLL_MS = 400


def _partial_active_bodies():
    out = []
    for gname in list(App.listDocuments()):
        try:
            gdoc = Gui.getDocument(gname)
            body = active_body(gdoc)[0]
            if body is not None and body.Document.Partial:
                out.append((gdoc, body))
        except Exception:
            continue
    return out


def check_active_bodies():
    if not any(d.Partial for d in App.listDocuments().values()):
        return False
    try:
        if Gui.Control.activeDialog():
            return False
        for gname in list(App.listDocuments()):
            g = Gui.getDocument(gname)
            if g is not None and g.getInEdit() is not None:
                return False
    except Exception:
        return False
    done = False
    for gdoc, body in _partial_active_bodies():
        try:
            reload_full(body.Document, gdoc.Document)
            done = True
        except Exception as exc:
            App.Console.PrintWarning("[HD] %s\n" % exc)
    return done


def _tick():
    try:
        check_active_bodies()
    except Exception as exc:
        App.Console.PrintLog("[HD] partial-file check: %s\n" % exc)


def start_partial_watch():
    global _poll
    if _poll is not None:
        return
    from PySide import QtCore
    _poll = QtCore.QTimer()
    _poll.setInterval(POLL_MS)
    _poll.timeout.connect(_tick)
    _poll.start()


def active_object(gdoc, key):
    try:
        found = gdoc.ActiveView.getActiveObject(key, False)
    except Exception:
        found = None
    if not found or found[0] is None:
        return None, None, ""
    return found[0], found[1], found[2]


def active_body(gdoc):
    return active_object(gdoc, PDBODY)


def active_component_pick(view_doc):
    from hybriddesign.gui import selection

    def read():
        comp, top, sub = active_object(Gui.getDocument(view_doc.Name), PDPART)
        if comp is None or top is None or comp.Document is view_doc or not context.is_container(comp):
            return None
        return selection.Pick(top, comp, "", sub)

    pick = read()
    if pick is None:
        return None
    doc = pick.owner.Document
    partial = partial_on_the_way(pick.root, pick.path, doc) + ([doc] if doc.Partial else [])
    for name in [d.Name for d in partial]:
        reload_full(App.getDocument(name), view_doc)
    return read() if partial else pick


def through_link(root, path):
    from hybriddesign.gui.independent import LINK_TYPES
    try:
        return any(o is not None and o.TypeId in LINK_TYPES for o in [root] + root.getSubObjectList(path or ""))
    except Exception:
        return False


def at_place(gdoc, body, root=None, sub=""):
    current, top, path = active_body(gdoc)
    if current is not body:
        return False
    if root is None:
        return True
    want = body_path(root, sub, body)
    if want is None or (top is root and path == want):
        return True

    return body.Document is gdoc.Document and not through_link(root, want) and (top is None
                                                                               or not through_link(top, path))


def activate(gdoc, body, root=None, sub=""):
    view = getattr(gdoc, "ActiveView", None)
    if view is None or not hasattr(view, "setActiveObject") or body is None:
        return False
    from hybriddesign.gui import tree_fold
    if at_place(gdoc, body, root, sub):
        return False

    name = gdoc.Document.Name
    path = body_path(root, sub, body) if root is not None else None
    if body.Document is gdoc.Document and (path is None or (not through_link(root, path)
                                                            and context.own_way(body.Document, body) is None)):
        tree_fold.hd_set_active(name, view, PDBODY, body)
    else:
        if path is None:
            raise HDError("%s is not reached by the pick in %s" % (body.Label, gdoc.Document.Label))
        tree_fold.hd_set_active(name, view, PDBODY, root, path)
    return active_body(gdoc)[0] is body


_auto = {}


def _key(body):
    try:
        return body.FullName
    except Exception:
        return None


def mark_auto(gdoc):
    body, top, sub = active_body(gdoc)
    if body is not None:
        _auto[gdoc.Document.Name] = (_key(body), (getattr(top, "Name", None), sub))


_users = {}


def hd_activated(gdoc, users, body):
    name = gdoc.Document.Name
    if body is None or users is body:
        return
    if _users.get(name) == _key(body):
        keep_active(gdoc.Document)
        return
    if users is not None:
        _users[name] = _key(users)
    mark_auto(gdoc)


def keep_active(doc):
    _auto.pop(doc.Name, None)
    _users.pop(doc.Name, None)


_worked_on = {}


def component_activated(gdoc):
    from hybriddesign.gui import tree_fold
    part, top, sub = gdoc.ActiveView.getActiveObject("part", False) or (None, None, "")
    body = active_body(gdoc)[0]
    own = context.bodies_in(part, recursive=False) if part is not None else []
    if body in own:
        return False
    last = _worked_on.get((part.Document.Name, part.Name)) if own else None
    seen = [b for b in own if b.ViewObject.Visibility] or own
    if own:
        body = next((b for b in own if b.Name == last), seen[-1])
        activate(gdoc, body, top, "%s%s." % (sub or "", body.Name))
    else:
        tree_fold.hd_set_active(gdoc.Document.Name, gdoc.ActiveView, PDBODY, None)
    keep_active(gdoc.Document)
    return True


def assembly_activated(gdoc, assembly, top, path):
    from hybriddesign.gui import tree_fold
    view, name = gdoc.ActiveView, gdoc.Document.Name
    again = view.getActiveObject("assembly") == assembly and view.getActiveObject("part") is None
    for kind in (PDBODY, "part"):
        tree_fold.hd_set_active(name, view, kind, None)
    keep_active(gdoc.Document)
    if again:
        tree_fold.hd_set_active(name, view, "assembly", None)
    else:
        tree_fold.hd_set_active(name, view, "assembly", top, path)


def worked_on(gdoc):
    body = active_body(gdoc)[0]
    above = context.parent_container(body) if body is not None else None
    if above is not None:
        _worked_on[above.Document.Name, above.Name] = body.Name


def is_auto(gdoc):
    held = _auto.get(gdoc.Document.Name)
    body, top, sub = active_body(gdoc)
    return held is not None and body is not None and (held[0] == _key(body)
                                                      or held[1] == (getattr(top, "Name", None), sub))


def users_own(gdoc):
    body = active_body(gdoc)[0]
    return body if body is not None and body.Document is gdoc.Document and not is_auto(gdoc) else None


def users_part(view_doc, picks, construct=False):
    from hybriddesign.gui import selection
    gdoc = Gui.getDocument(view_doc.Name)
    body, top, sub = active_body(gdoc)
    if body is None or top is None or body.Document is view_doc or is_auto(gdoc):
        return None
    faces = [p for p in picks if construct or p.element.startswith("Face")]
    if not faces and not construct or any(p.owner.Document is body.Document or p.owner.Document is view_doc for p in faces):
        return None
    return selection.Pick(top, body, "", sub)


def into_file(view_doc, doc):
    frame = view_frame(Gui.getDocument(view_doc.Name).ActiveView, doc) if view_doc is not None else None
    return App.Placement(frame.inverse()) if frame is not None else None


def may_activate(gdoc, body):
    current = active_body(gdoc)[0]
    if current is None:
        return True
    if body.Document is not gdoc.Document or current is body:
        return True
    return is_auto(gdoc)


def activate_auto(gdoc, body, root, sub):
    moved_only = active_body(gdoc)[0] is body
    if not activate(gdoc, body, root, sub):
        return False
    if not moved_only:
        mark_auto(gdoc)
    return True


def _entry(root, sub, body):
    from hybriddesign.gui import occurrence_only
    return root, occurrence_only.entry_path(root, sub or "", body.Document)


def _bodies_of(picks, element):
    bodies = []
    for pick in picks or []:
        if element is not None and bool(pick.element) is not element:
            continue
        body = body_of_pick(pick)
        if body is not None and all(body is not b for b, _p in bodies):
            bodies.append((body, pick))
    return bodies


def activate_for_picks(gdoc, picks, whole=False):
    bodies = _bodies_of(picks, None if whole else True)
    if not bodies and not whole:
        bodies = [(b, p) for b, p in _bodies_of(picks, False) if b.Document is not gdoc.Document]
        current, top, path = active_body(gdoc)
        if (len(bodies) == 1 and current is not None and top is not None
                and current.Document is bodies[0][0].Document
                and _entry(top, path, current) == _entry(bodies[0][1].root, bodies[0][1].path, bodies[0][0])):
            return current
        if not bodies:
            bodies = [(b, p) for b, p in _bodies_of(picks, False)
                      if p.root is not None and (current is not None or through_link(p.root, p.path))]
    if len(bodies) != 1:
        return None
    body, pick = bodies[0]
    try:
        if may_activate(gdoc, body):
            activate_auto(gdoc, body, pick.root, pick.path)
    except Exception as exc:
        App.Console.PrintLog("[HD] the picked body was not activated: %s\n" % exc)
    return body


def work_body(doc, active):
    return active if active is not None and active.Document is doc else None


def view_frame(view, doc=None):
    try:
        found = view.getActiveObject(PDBODY, False)
    except Exception:
        return None
    if not found or found[0] is None or found[1] is None:
        return None
    body, top, sub = found
    try:
        if doc is not None and body.Document is not doc:
            return None
        if body.Document is top.Document and not through_link(top, sub):
            return None
        feature = body.Tip or (body.Group[0] if body.Group else None)
        if feature is not None:
            shown = geometry.shown_matrix(top, sub + feature.Name + ".")
            own = geometry.global_placement(feature).toMatrix()
        else:
            shown = geometry.shown_matrix(top, sub)
            own = geometry.global_placement(body).toMatrix()
        return shown.multiply(own.inverse())
    except Exception as exc:
        App.Console.PrintLog("[HD] no frame for the linked body: %s\n" % exc)
        return None


def edit_target(gdoc, obj):
    body, top, sub = active_body(gdoc)
    if body is None or top is None or context.body_of(obj) is not body:
        return None
    return top, sub + obj.Name + "."


def placement_matrix(top, path):
    return geometry.shown_matrix(top, path)


def view_document_of(doc):
    gdoc = Gui.ActiveDocument
    if gdoc is not None and gdoc.Document is not doc:
        body = active_body(gdoc)[0]
        if body is not None and body.Document is doc:
            return gdoc
    return Gui.getDocument(doc.Name)


def _skip(reason):
    STATS["skipped"][reason] = STATS["skipped"].get(reason, 0) + 1
    return None


def in_our_workbench():
    try:
        return type(Gui.activeWorkbench()).__name__ == "HybridDesignWorkbench"
    except Exception:
        return False


def on_pick(doc_name, obj_name, sub_name):
    t0 = time.perf_counter()
    STATS["calls"] += 1
    try:
        if _quiet[0]:
            return _skip("tool")
        from hybriddesign.gui import selection
        _prefix, element = selection._split(sub_name or "")
        if not element:
            return _skip("no element")
        if not in_our_workbench():
            return _skip("workbench")
        if Gui.Control.activeDialog():
            return _skip("task panel")
        gdoc = Gui.getDocument(doc_name)
        if gdoc is None or gdoc.getInEdit() is not None:
            return _skip("edit")
        try:
            from hybriddesign.gui import commands
            if commands.sketch_gate_waiting():
                return _skip("sketch gate")
        except Exception:
            pass
        root = gdoc.Document.getObject(obj_name)
        if root is None:
            return _skip("no object")
        prefix = _prefix
        owner = root.getSubObject(prefix, retType=1) if prefix else root
        body = context.body_of(owner)
        if body is None:
            return _skip("no body")
        if at_place(gdoc, body, root, sub_name):
            return _skip("already active")
        if not may_activate(gdoc, body) or body.Document is not gdoc.Document and users_own(gdoc) is not None:
            return _skip("the user's active body")
        if activate_auto(gdoc, body, root, sub_name):
            STATS["activations"] += 1
            if body.Document.Partial:
                from PySide import QtCore
                QtCore.QTimer.singleShot(0, check_active_bodies)
    except Exception as exc:
        App.Console.PrintLog("[HD] body activation on pick: %s\n" % exc)
    finally:
        ms = (time.perf_counter() - t0) * 1000.0
        STATS["last_ms"] = ms
        STATS["max_ms"] = max(STATS["max_ms"], ms)
    return None


class _Observer:
    def addSelection(self, doc_name, obj_name, sub_name, pnt=None):
        on_pick(doc_name, obj_name, sub_name)


def install():
    global _observer
    start_partial_watch()
    start_edit_restart()
    start_partial_step_watch()
    if _observer is not None:
        return
    obs = _Observer()
    Gui.Selection.addObserver(obs, 0)
    _observer = obs


def uninstall():
    global _observer
    if _observer is None:
        return
    try:
        Gui.Selection.removeObserver(_observer)
    except Exception:
        pass
    _observer = None


def installed():
    return _observer is not None
