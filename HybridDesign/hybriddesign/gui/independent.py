# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Make Independent: one occurrence of a part in an assembly gets a part of its own - its own file, or its own body."""
import os
import tempfile
import time
import uuid

import FreeCAD as App

from hybriddesign import HDError, log, main_thread
from hybriddesign.ops import context
from hybriddesign.ops import independent as naming
from hybriddesign.ops import saved_links

LINK_TYPES = ("App::Link", "App::LinkPython")
STAGING = "HybridDesign-independent"

_pending = {}
_observer = [None]
STATS = {"made": 0, "parked": 0, "unparked": 0, "closed": 0, "written": 0, "deleted": 0, "last_ms": 0.0}


class Entry(object):
    def __init__(self, doc, final, source, assembly, new_folders):
        self.name = doc.Name
        self.final = final
        self.staged = os.path.join(staging_dir(), uuid.uuid4().hex, os.path.basename(final)).replace("\\", "/")
        self.source = source
        self.assembly = assembly
        self.new_folders = new_folders
        self.since = time.time() - 2.0
        self.parked = False
        self.committed = False
        self.written = None

    def doc(self):
        return App.listDocuments().get(self.name)


def staging_dir():
    return os.path.join(tempfile.gettempdir(), STAGING)


def pending():
    return dict(_pending)


def _fwd(path):
    return os.path.abspath(path).replace("\\", "/")


class Plan(object):
    def __init__(self, kind, top_doc, label):
        self.kind = kind
        self.top_doc = top_doc
        self.label = label
        self.link = None
        self.hops = []
        self.copy_from = 0
        self.body = None

    def files(self):
        return [h[3] for h in self.hops[self.copy_from:]]


def _linked(link):
    value = link.LinkedObject
    if isinstance(value, tuple):
        obj, sub = value[0], value[1]
        if isinstance(sub, (list, tuple)):
            sub = sub[0] if sub else ""
        return obj, sub or ""
    return value, ""


def _chain(root, sub):
    chain = [root]
    if sub:
        try:
            chain += [o for o in root.getSubObjectList(sub)[1:] if o is not None]
        except Exception as exc:
            log("Make Independent: path %s of %s not read: %s" % (sub, root.Label, exc))

    out = []
    for i, o in enumerate(chain):
        out.append(o)
        if o.TypeId in LINK_TYPES:
            target, _sub = _linked(o)
            nxt = chain[i + 1] if i + 1 < len(chain) else None
            if target is not None and target is not nxt:
                out.append(target)
    return out


def _occurrences(doc, cache=None):
    def parked(d):
        return d.Name in _pending and _pending[d.Name].parked

    if cache is not None:
        if not cache:
            cache[" filled"] = True
            for d in App.listDocuments().values():
                if parked(d):
                    continue
                for o in d.Objects:
                    if o.TypeId not in LINK_TYPES:
                        continue
                    try:
                        target, _sub = _linked(o)
                    except Exception:
                        continue
                    if target is not None and target.Document is not d:
                        name = target.Document.Name
                        cache[name] = cache.get(name, 0) + max(1, int(getattr(o, "ElementCount", 0) or 0))
        saved = (" saved", doc.Name)
        if saved not in cache:
            cache[saved] = saved_links.places(doc, skip=parked)
        return cache.get(doc.Name, 0) + cache[saved]
    n = saved_links.places(doc, skip=parked)
    for d in App.listDocuments().values():
        if d is doc or parked(d):
            continue
        for o in d.Objects:
            if o.TypeId not in LINK_TYPES:
                continue
            try:
                target, _sub = _linked(o)
            except Exception:
                continue
            if target is not None and target.Document is doc:
                n += max(1, int(getattr(o, "ElementCount", 0) or 0))
    return n


def _refuse_link(link):
    if int(getattr(link, "ElementCount", 0) or 0) > 1:
        raise HDError("%s is an array of %d copies" % (link.Label, link.ElementCount),
                      "Make Independent works on a single occurrence; FreeCAD cannot take one element out of a link "
                      "array")
    if str(getattr(link, "LinkCopyOnChange", "Disabled")) == "Owned":
        raise HDError("%s already keeps a private copy of its part inside the assembly" % link.Label,
                      "Its Link Copy On Change is 'Owned': changes to the part's file no longer reach it")


def analyse(root, sub="", cache=None, allow_independent=False, by_hand=False):
    from hybriddesign.ops import dedup
    top_doc = root.Document
    chain = _chain(root, sub)
    hops = []
    for a, b in zip(chain, chain[1:]):
        if b.Document is not a.Document:
            if a.TypeId not in LINK_TYPES:
                raise HDError("%s reaches %s in another file in a way Make Independent does not know"
                              % (a.Label, b.Document.Label), "Pick the part through an App::Link")
            hops.append(a)
    bodies = [o for o in chain if context.is_body(o)]
    part = bodies[-1] if bodies else chain[-1]
    part_doc = part.Document

    used = []
    for h in hops:
        used.append(h)
        target, _sub = _linked(h)
        if target is not None and target.Document is part_doc:
            break
    if part_doc is not top_doc and used:
        plan = Plan("file", top_doc, part.Label)
        for h in used:
            target, _sub = _linked(h)
            plan.hops.append((h.Name, h.Document.Name, target.Name, target.Document.Name))
        if not top_doc.FileName:
            raise HDError("Save the assembly first", "The independent copy of %s goes into the assembly's folder"
                          % os.path.basename(part_doc.FileName))
        asm_folder = os.path.dirname(top_doc.FileName)
        start = None
        for i, h in enumerate(used):
            inner = _linked(h)[0].Document
            library = not naming.inside(inner.FileName, asm_folder)
            shared = _occurrences(inner, cache) > 1
            if shared or library:
                start = i
                break
        if start is None:
            if allow_independent:
                return None
            raise HDError("%s is already independent" % part.Label,
                          "%s is used only once in the open files; change it there (Open Original File)"
                          % os.path.basename(part_doc.FileName))
        for h in used[start:]:
            _refuse_link(h)
        plan.copy_from = start
        plan.link = used[start]
        return plan

    body = part if context.is_body(part) else None
    local_links = [o for o in chain if o.TypeId in LINK_TYPES and o.Document is top_doc]

    shown = local_links[-1].getLinkedObject(True) if local_links else None
    if context.is_container(shown):
        body = shown
    if body is None or not local_links:
        if body is not None:
            links = [o for o in body.InList if o.TypeId in LINK_TYPES]
            if links:
                raise HDError("%s is the original that %d link(s) show" % (body.Label, len(links)),
                              "Pick one of its copies (a link) to make that one independent")
            raise HDError("%s is already independent" % body.Label, "It is used only once")
        raise HDError("Select an occurrence of a part", "Pick a face of a part placed by a link, or its row in the tree")
    link = local_links[-1]
    _refuse_link(link)
    holder = context.parent_container(link)
    if len(local_links) > 1 and holder is not None:
        from hybriddesign.gui import occurrence_only
        if occurrence_only.places_in_file(holder) > 1:
            raise HDError("%s stands in %s, which is shown at several places itself: changing its link would change "
                          "every one" % (link.Label, holder.Label),
                          "Make %s independent first: select its row in the tree" % local_links[-2].Label)
    if by_hand and dedup.is_dedup_link(link):
        plan = Plan("dedup", top_doc, link.Label)
    else:
        plan = Plan("body", top_doc, body.Label)
        plan.body = body
    plan.link = link
    return plan


def _missing_folders(folder):
    out = []
    p = os.path.abspath(folder)
    while p and not os.path.isdir(p):
        out.append(p)
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return list(reversed(out))


def blank_png():
    from PySide import QtCore, QtGui
    img = QtGui.QImage(64, 64, QtGui.QImage.Format_ARGB32)
    img.fill(0)
    buf = QtCore.QBuffer()
    buf.open(QtCore.QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def _thumbnail_of(path):
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            data = z.read(naming.THUMBNAIL) if naming.THUMBNAIL in z.namelist() else b""
    except Exception:
        data = b""
    return data or blank_png()


def _modified(doc):
    import FreeCADGui as Gui
    gdoc = Gui.getDocument(doc.Name)
    return bool(gdoc is not None and gdoc.Modified)


def copy_document(src, final, links=None):
    from hybriddesign.gui import thumbnail_guard
    import shutil
    stem = os.path.splitext(os.path.basename(final))[0]
    if not links and not _modified(src) and os.path.isfile(src.FileName):
        from hybriddesign.gui import prepared
        doc = prepared.take(src, final)
        if doc is not None:
            mark_source(doc, src, final, write_file=True)
            share_display(src, doc)
            return doc
    if _modified(src) or not os.path.isfile(src.FileName):
        thumbnail_guard.repair(src.FileName)
        src.saveCopy(_fwd(final))
    else:
        shutil.copyfile(src.FileName, final)
    try:
        naming.rewrite(final, os.path.dirname(os.path.abspath(src.FileName)), links, label=stem,
                       thumbnail=_thumbnail_of(src.FileName), source=(src.FileName, _uid(src)))
        doc = open_copy(src, final)
        mark_source(doc, src, final)
    except Exception:
        _remove_file(final)
        raise
    share_display(src, doc)
    return doc


def _uid(doc):
    try:
        return str(doc.Uid or "")
    except Exception:
        return ""


def mark_source(doc, src, final, write_file=False):
    try:
        if write_file:
            naming.rewrite(final, None, None, source=(src.FileName, _uid(src)))
        items = naming.source_items(final, src.FileName, _uid(src))
        meta = dict(doc.Meta or {})
        if all(meta.get(k) == v for k, v in items.items()):
            return
        import FreeCADGui as Gui
        gdoc = Gui.getDocument(doc.Name)
        was = bool(gdoc.Modified) if gdoc is not None else None
        meta.update(items)
        doc.Meta = meta
        if gdoc is not None and was is False and gdoc.Modified:
            gdoc.Modified = False
    except Exception as exc:
        log("Make Independent: the copy %s does not record its source %s: %s"
            % (os.path.basename(final), os.path.basename(src.FileName or ""), exc))


CLONE_HOOK = [None]
if hasattr(App, "duplicateDocument"):
    def _clone(src, final):
        from hybriddesign.gui import doc_clone
        return doc_clone.clone(src, final, log)
    CLONE_HOOK[0] = _clone


def open_copy(src, final):
    hook = CLONE_HOOK[0]
    if hook is not None:
        try:
            doc = hook(src, _fwd(final))
            if doc is not None:
                return doc
        except Exception as exc:
            log("Make Independent: the in-memory clone of %s failed, opening the copy instead: %s" % (src.Label, exc))
    from hybriddesign.gui import doc_clone
    return doc_clone.open_restoring(_fwd(final))


def share_display(src, doc):
    try:
        from hybriddesign.gui import progressive, view_lod
        manager = view_lod.manager()
    except Exception:
        return 0
    if manager is None:
        return 0
    n = 0
    for o in doc.Objects:
        twin = src.getObject(o.Name)
        if twin is None or "Shape" not in o.PropertiesList:
            continue
        try:
            a, b = progressive.paired_shape_signatures(o.Shape, twin.Shape)
        except Exception:
            continue
        if a is None or b is None or a[1:] != b[1:]:
            continue
        if manager.alias((doc.Name, o.Name), (src.Name, o.Name), a, b):
            n += 1
    return n


def _discard(doc):
    import FreeCADGui as Gui
    try:
        gdoc = Gui.getDocument(doc.Name)
        if gdoc is not None:
            gdoc.Modified = False
        App.closeDocument(doc.Name)
    except Exception as exc:
        log("Make Independent: the unused copy %s was not closed: %s" % (getattr(doc, "Name", "?"), exc))


class _References(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP}

    def __init__(self):
        self.links = {}

    def slotChangedObject(self, obj, prop):
        if prop == "LinkedObject":
            self.links.setdefault(obj.Document.Name, set()).add(obj.Name)

    def slotCommitTransaction(self, doc):
        self.links.pop(doc.Name, None)

    def slotUndoDocument(self, doc):
        for name in self.links.pop(doc.Name, ()):
            link = doc.getObject(name)
            for user, prop, value in _paths_through(link) if link is not None else ():
                entries, marked = _entries(value), "Touched" in user.State
                if any("?" in sub for _obj, subs in entries for sub in subs):
                    continue
                try:
                    _say_reference(user, prop, entries, isinstance(value, list))
                except Exception as exc:
                    log("%s of %s was not looked up again: %s" % (prop, user.Label, exc))
                if not marked:
                    user.purgeTouched()

    slotRedoDocument = slotAbortTransaction = slotUndoDocument

    def slotDeletedDocument(self, doc):
        self.links.pop(doc.Name, None)


_references = [None]


def _relink(link, target):
    if _references[0] is None:
        _references[0] = _References()
        main_thread.add_app_observer(_references[0])
    _obj, sub = _linked(link)
    link.LinkedObject = (target, sub) if sub else target


def _taken():
    out = [d.FileName for d in App.listDocuments().values() if d.FileName]
    out += [e.final for e in _pending.values()]
    return out


def _say(text, timeout_ms=8000):
    try:
        import FreeCADGui as Gui
        from hybriddesign.gui import render_hold, status
        status.show("HybridDesign: " + text, timeout_ms)

        if not render_hold.active():
            Gui.getMainWindow().statusBar().repaint()
    except Exception:
        pass


def _load_full(names, view_doc, tx):
    from hybriddesign.gui import open_original
    partial = [n for n in names if n in App.listDocuments() and App.getDocument(n).Partial]
    if not partial:
        return
    suspended = tx.suspend() if tx is not None else None
    try:
        for n in partial:
            open_original.load_full(App.getDocument(n), view_doc)
    finally:
        if tx is not None:
            tx.resume(suspended)


def make(plan, tx=None, copied=None, shown=None):
    from hybriddesign.ops import dedup
    t0 = time.perf_counter()
    if plan.kind == "dedup":
        body = dedup.make_independent(plan.link)
        return {"kind": "dedup", "link": None, "copies": [], "body": body}
    if plan.kind == "body":
        body = copy_body(plan.link, plan.body)
        return {"kind": "body", "link": plan.link, "copies": [], "body": body}
    install()
    top = plan.top_doc
    link_name, link_doc_name = plan.link.Name, plan.link.Document.Name
    files = plan.files()

    _load_full([n for n in files if _modified(App.getDocument(n))] + [link_doc_name], top, tx)
    sources = [App.getDocument(n) for n in files]
    total = sum(len(d.Objects) for d in sources)
    _say("Make Independent: copying %s (%d objects)..." % (", ".join(os.path.basename(d.FileName) for d in sources),
                                                          total), 0)
    copies = {}
    made_folders = []
    inner = {}
    for (hname, hdoc, tname, tdoc) in plan.hops[plan.copy_from + 1:]:
        inner.setdefault(hdoc, {})[hname] = tdoc
    try:
        for src in reversed(sources):
            folder = naming.copy_folder(src.FileName, top.FileName)
            final = naming.free_name(folder, src.FileName, _taken())
            new_folders = _missing_folders(folder)
            for d in new_folders:
                os.mkdir(d)
            made_folders.extend(new_folders)
            links = dict((h, copies[t].FileName) for h, t in inner.get(src.Name, {}).items())
            doc = copy_document(src, final, links)
            copies[src.Name] = doc
            _pending[doc.Name] = Entry(doc, _fwd(final), src.FileName, top.Name, new_folders)
        held = []
        if copied is not None:
            held = _paths_through(App.getDocument(link_doc_name).getObject(link_name))
            copied()

        hname, hdoc, tname, tdoc = plan.hops[plan.copy_from]
        owner = App.getDocument(link_doc_name)
        link = owner.getObject(link_name)
        if tx is not None and owner is not tx.doc:
            tx.include(owner)
            if tx.view_doc is None and owner is not top:
                tx.view_doc = top
        _relink(link, copies[tdoc].getObject(tname))
        for user, name, value in held:
            if not any("?" in sub for _obj, subs in _entries(value) for sub in subs):
                _say_reference(user, name, _entries(value), isinstance(value, list))
        if shown is not None:
            shown(link)
        link.recompute()
        recompute_touched(owner)
    except Exception:
        for doc in copies.values():
            entry = _pending.pop(doc.Name, None)
            _discard(doc)
            if entry is not None:
                _remove_file(entry.final, entry.since)
        _remove_folders(made_folders)
        raise
    STATS["made"] += 1
    STATS["last_ms"] = (time.perf_counter() - t0) * 1000.0
    made = [copies[n] for n in files]
    log("Make Independent: %s now shows %s (%.0f ms)" % (link.Label, ", ".join(d.FileName for d in made),
                                                       STATS["last_ms"]))
    try:
        from hybriddesign.gui import review
        review.later("a part made independent")
    except Exception as exc:
        log("Make Independent: remarks not looked at: %s" % exc)
    return {"kind": "file", "link": link, "copies": made, "body": None}


def recompute_touched(doc):
    touched = []
    for o in doc.Objects:
        try:
            if "Touched" in (o.State or []):
                touched.append(o)
        except Exception:
            continue

    names = set(o.Name for o in touched)
    done, order = set(), []

    def visit(o, depth=0):
        if o.Name in done or depth > 64:
            return
        done.add(o.Name)
        for dep in getattr(o, "OutList", []):
            if dep.Document is doc and dep.Name in names:
                visit(dep, depth + 1)
        order.append(o)
    for o in touched:
        visit(o)
    for o in order:
        try:
            o.recompute()
        except Exception as exc:
            log("Make Independent: %s not recomputed: %s" % (getattr(o, "Name", "?"), exc))
    return len(order)


def make_group(plans, tx=None):
    result = make(plans[0], tx)
    if result["kind"] != "file":
        raise HDError("%s is not a part of another file" % plans[0].label)
    copies = dict(zip(plans[0].files(), result["copies"]))
    for plan in plans[1:]:
        if plan.kind != "file" or plan.files() != plans[0].files():
            more = make(plan, tx)
            copies.update(zip(plan.files(), more["copies"]))
            continue
        hname, hdoc, tname, tdoc = plan.hops[plan.copy_from]
        _load_full([hdoc], plan.top_doc, tx)
        owner = App.getDocument(hdoc)
        link = owner.getObject(hname)
        if tx is not None and owner is not tx.doc:
            tx.include(owner)
            if tx.view_doc is None and owner is not plan.top_doc:
                tx.view_doc = plan.top_doc
        _relink(link, copies[tdoc].getObject(tname))
        link.recompute()
        recompute_touched(owner)
    return copies


def _own_objects(part):
    out = [part]
    origin = getattr(part, "Origin", None)
    if origin is not None:
        out.append(origin)
        out += list(getattr(origin, "OriginFeatures", []) or [])
    for o in getattr(part, "Group", None) or []:
        if all(o is not x for x in out):
            out += [x for x in _own_objects(o) if all(x is not y for y in out)]
    return out


_PATH_PROPERTIES = ("App::PropertyLinkSub", "App::PropertyXLinkSub")


def _paths_through(link):
    from hybriddesign.ops import context
    holders, h = [], link
    while h is not None and len(holders) < 32:
        holders.append(h)
        h = context.parent_container(h)
    out, seen = [], set()
    for h in holders:
        for user in h.InList:
            if user.Document is not link.Document:
                continue
            for name in user.PropertiesList:
                if (user.Name, name) in seen or not user.getTypeIdOfProperty(name).startswith(_PATH_PROPERTIES):
                    continue
                seen.add((user.Name, name))
                value = getattr(user, name)
                if any(_through(obj, sub, link) is not None for obj, subs in _entries(value) for sub in subs):
                    out.append((user, name, value))
    return out


def _entries(value):
    if not value:
        return []
    one = not isinstance(value, list)
    out = []
    for entry in ([value] if one else value):
        obj, subs = entry[0], entry[1]
        if obj is not None:
            out.append((obj, [subs] if isinstance(subs, str) else list(subs or [])))
    return out


def _through(obj, sub, link):
    if obj is link:
        return 0
    try:
        chain = obj.getSubObjectList(sub)
    except Exception:
        return None
    return next((i for i, o in enumerate(chain) if o is link), None)


def renamed_path(sub, step, names):
    parts = sub.split(".")
    if step is not None:
        parts = parts[:step] + [names.get(p, p) for p in parts[step:-1]] + parts[-1:]
    return ".".join(parts)


def _say_reference(user, name, entries, many):
    if [(o, list(p)) for o, p in entries] == [(o, list(p)) for o, p in _entries(getattr(user, name))]:
        twice = [(o, list(p) + list(p[-1:])) for o, p in entries]
        setattr(user, name, twice if many else twice[0])
    setattr(user, name, entries if many else entries[0])


def show_copy(link, original, copy):
    from hybriddesign.ops import dedup
    names = dict((old, new.Name) for old, new in copy_pairs(original, copy).items())
    held = [(user, name, [(obj, subs, [_through(obj, s, link) for s in subs]) for obj, subs in _entries(value)],
             isinstance(value, list)) for user, name, value in _paths_through(link)]
    _relink(link, copy)
    dedup.parted(link, original)
    for user, name, entries, many in held:
        new = []
        for obj, subs, steps in entries:
            paths = []
            for sub, step in zip(subs, steps):
                paths.append(renamed_path(sub, step, names))
            new.append((obj, paths))
        try:
            _say_reference(user, name, new, many)
        except Exception as exc:
            from hybriddesign import warn
            warn("%s of %s still names %s, not its copy: %s" % (name, user.Label, original.Label, exc))


def copy_pairs(original, copy):
    return dict((o.Name, c) for o, c in zip(_own_objects(original), _own_objects(copy)))


def shown_part(link, body):
    shown = link.getLinkedObject(True)
    return shown if context.is_container(shown) else body


def split_own_file(sets):
    planned = [[analyse(root, path) for root, path in place_set] for place_set in sets]
    moved = {}
    for plans in planned:
        copies = {}
        for plan in plans:
            key = (plan.link.Document.Name, plan.link.Name)
            if key in moved:
                continue
            if plan.kind != "body":
                raise HDError("%s is not a part of %s" % (plan.label, plan.top_doc.Label))
            if plan.body.Name in copies:
                show_copy(plan.link, plan.body, copies[plan.body.Name])
                plan.link.recompute()
            else:
                copies[plan.body.Name] = copy_body(plan.link, plan.body)
            moved[key] = copy_pairs(plan.body, copies[plan.body.Name])
    return moved


def copy_body(link, body):
    steps = copy_body_steps(link, body)
    while True:
        try:
            next(steps)
        except StopIteration as stop:
            return stop.value


def copy_body_steps(link, body):
    doc = body.Document
    own = _own_objects(body)
    labels = [o.Label for o in doc.Objects]
    copied = doc.copyObject(own, False, True)
    names = set(o.Name for o in copied)
    new_body = [o for o in copied if o.TypeId == body.TypeId
                and getattr(context.parent_container(o), "Name", None) not in names]
    if not new_body:
        raise HDError("The copy of %s was not made" % body.Label)
    new_body = new_body[0]
    new_body.Label = naming.copy_label(body.Label, labels)
    inside = _own_objects(new_body)
    if [o.TypeId for o in inside] != [o.TypeId for o in own]:
        raise HDError("The copy of %s is not complete (%d of its %d objects)" % (body.Label, len(inside), len(own)))
    for old, new in zip(own[1:], inside[1:]):
        if context.is_body(old) or context.is_container(old):
            labels.append(new_body.Label)
            new.Label = naming.copy_label(old.Label, labels)
            try:
                new.ViewObject.ShapeAppearance = old.ViewObject.ShapeAppearance
            except Exception:
                pass
        elif not new.Label.startswith(old.Label):
            new.Label = naming.copy_label(old.Label, labels)
            labels.append(new.Label)
    container = context.standing_in(body)
    if container is not None and context.parent_container(new_body) is not container:
        try:
            container.addObject(new_body)
        except Exception as exc:
            log("Make Independent: %s not put next to %s: %s" % (new_body.Label, body.Label, exc))
    new_body.Visibility = False
    try:
        import FreeCADGui as Gui
        new_body.ViewObject.ShapeAppearance = body.ViewObject.ShapeAppearance
    except Exception:
        pass
    yield new_body

    doc.recompute()
    show_copy(link, body, new_body)
    doc.recompute()
    log("Make Independent: %s now shows %s, a copy of %s" % (link.Label, new_body.Label, body.Label))
    return new_body


def _users(entry):
    doc = entry.doc()
    if doc is None:
        return
    for o in doc.Objects:
        for user in o.InList:
            d = user.Document
            if d is doc:
                continue
            other = _pending.get(d.Name)
            if other is not None and other.parked:
                continue
            yield user


def _stat(path):
    try:
        st = os.stat(path)
        return (st.st_size, st.st_mtime)
    except OSError:
        return None


def _backups(path, since):
    folder, name = os.path.split(path)
    stem = os.path.splitext(name)[0]
    out = []
    try:
        for n in os.listdir(folder):
            if (n.startswith(stem + ".") and n.endswith(".FCBak")) or (n.startswith(name) and n[len(name):].isdigit()):
                full = os.path.join(folder, n)
                if os.path.getmtime(full) >= since:
                    out.append(full)
    except OSError:
        pass
    return out


def _remove_file(path, since=None):
    for f in ([path] if os.path.isfile(path) else []) + (_backups(path, since) if since is not None else []):
        try:
            os.remove(f)
            STATS["deleted"] += 1
        except OSError as exc:
            log("Make Independent: %s not removed: %s" % (f, exc))


def _remove_folders(folders):
    for folder in reversed(list(folders)):
        try:
            if os.path.isdir(folder) and not os.listdir(folder):
                os.rmdir(folder)
        except OSError as exc:
            log("Make Independent: folder %s not removed: %s" % (folder, exc))


def _move(doc, src, dst):
    folder = os.path.dirname(dst)
    if not os.path.isdir(folder):
        os.makedirs(folder)
    if os.path.isfile(src):
        os.replace(src, dst)
    doc.FileName = _fwd(dst)


def _park(entry):
    import FreeCADGui as Gui
    doc = entry.doc()
    if doc is None or entry.parked:
        return
    entry.parked = True
    if not entry.committed:
        _move(doc, entry.final, entry.staged)
        _remove_file(entry.final, entry.since)
        _remove_folders(entry.new_folders)
    gdoc = Gui.getDocument(doc.Name)
    if gdoc is not None:
        gdoc.Modified = False
    STATS["parked"] += 1
    log("Make Independent: the copy %s is not used now" % os.path.basename(entry.final))


def _unpark(entry):
    import FreeCADGui as Gui
    doc = entry.doc()
    if doc is None or not entry.parked:
        return
    entry.parked = False
    if naming.norm(doc.FileName) != naming.norm(entry.final):
        if os.path.exists(entry.final):
            entry.final = _fwd(naming.free_name(os.path.dirname(entry.final), entry.final, _taken()))
        entry.new_folders = _missing_folders(os.path.dirname(entry.final))
        _move(doc, entry.staged, entry.final)
        _remove_folders([os.path.dirname(entry.staged)])
    for user in list(_users(entry)):
        if user.TypeId in LINK_TYPES:
            target, sub = _linked(user)
            user.LinkedObject = None
            user.LinkedObject = (target, sub) if sub else target
            user.recompute()
    gdoc = Gui.getDocument(doc.Name)
    if gdoc is not None:
        gdoc.Modified = not os.path.isfile(entry.final)
    STATS["unparked"] += 1


def sweep():
    for _round in range(len(_pending) + 1):
        changed = False
        for name, entry in list(_pending.items()):
            if entry.doc() is None:
                continue
            used = any(True for _user in _users(entry))
            if used and entry.parked:
                _unpark(entry)
                changed = True
            elif not used and not entry.parked:
                _park(entry)
                changed = True
        if not changed:
            break


def follow_undo():
    from hybriddesign.gui import xundo
    if _pending and not xundo.stepping():
        sweep()


def drop(doc):
    entry = _pending.pop(doc.Name, None)
    _discard(doc)
    if entry is None:
        return
    for path in (entry.final, entry.staged):
        _remove_file(path, entry.since)
    _remove_folders(entry.new_folders)
    _remove_folders([os.path.dirname(entry.staged)])
    log("Make Independent: the copy %s was dropped" % os.path.basename(entry.final))


def _forget(name):
    entry = _pending.pop(name, None)
    if entry is not None and os.path.isfile(entry.staged):
        _remove_file(entry.staged)
        _remove_folders([os.path.dirname(entry.staged)])


def _given_up(assembly):
    for entry in list(_pending.values()):
        doc = entry.doc()
        if doc is None or entry.assembly != assembly.Name or not (entry.parked and entry.committed):
            continue
        entry.committed = False
        if entry.written is not None and _stat(entry.final) != entry.written:
            log("Make Independent: %s was changed outside; left where it is" % entry.final)
            _pending.pop(entry.name, None)
            continue
        _move(doc, entry.final, entry.staged)
        _remove_file(entry.final, entry.since)
        _remove_folders(entry.new_folders)
        log("Make Independent: %s removed - the assembly no longer uses it" % entry.final)


class _Observer(object):
    def slotStartSaveDocument(self, doc, filename):
        if not _pending:
            return
        try:
            _given_up(doc)
        except Exception as exc:
            App.Console.PrintError("[HD] Make Independent: unused copies of %s were not cleared: %s\n"
                                   % (doc.Label, exc))

    def slotFinishSaveDocument(self, doc, filename):
        if not _pending:
            return
        entry = _pending.get(doc.Name)
        if entry is not None:
            if naming.norm(filename) == naming.norm(entry.final):
                entry.written = _stat(entry.final)
                STATS["written"] += 1
            return
        for entry in _pending.values():
            if entry.assembly == doc.Name and not entry.parked:
                entry.committed = True

    def slotUndoDocument(self, doc):
        follow_undo()

    def slotRedoDocument(self, doc):
        follow_undo()

    def slotDeletedDocument(self, doc):
        if not _pending:
            return
        try:
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, _after_close)
        except Exception:
            _after_close()


def _after_close():
    open_docs = App.listDocuments()
    for name, entry in list(_pending.items()):
        doc = entry.doc()
        if entry.assembly in open_docs:
            if doc is None:
                _forget(name)
            continue
        _pending.pop(name, None)
        if entry.committed:
            continue
        path = doc.FileName if doc is not None else (entry.staged if entry.parked else entry.final)
        if doc is not None:
            _discard(doc)
        if entry.written is None or _stat(path) == entry.written or naming.norm(path) == naming.norm(entry.staged):
            _remove_file(path, entry.since)
            _remove_folders(entry.new_folders)
            _remove_folders([os.path.dirname(entry.staged)])
        STATS["closed"] += 1


def install():
    if _observer[0] is not None:
        return
    obs = _Observer()
    main_thread.add_app_observer(obs)
    _observer[0] = obs


def offered(selection=None):
    import FreeCADGui as Gui
    try:
        for sel in (selection if selection is not None else Gui.Selection.getSelectionEx("", 0)):
            for sub in (list(sel.SubElementNames) or [""]):
                if sel.Object.TypeId not in LINK_TYPES and not _passes_link(sel.Object, sub):
                    continue
                try:
                    analyse(sel.Object, sub)
                    return True
                except HDError:
                    continue
    except Exception:
        return False
    return False


def _passes_link(root, sub):
    try:
        return any(o is not None and o.TypeId in LINK_TYPES for o in root.getSubObjectList(sub)[1:]) if sub else False
    except Exception:
        return False


def picks():
    import FreeCADGui as Gui
    out = []
    for sel in Gui.Selection.getSelectionEx("", 0):
        for sub in (list(sel.SubElementNames) or [""]):
            out.append((sel.Object, sub))
    return out


def run(ctx):
    import FreeCADGui as Gui
    tx = ctx.get("tx") if ctx else None
    plans, seen = [], set()
    for root, sub in picks():
        plan = analyse(root, sub, by_hand=True)
        key = (plan.link.Document.Name, plan.link.Name)
        if key not in seen:
            seen.add(key)
            plans.append(plan)
    if not plans:
        raise HDError("Select an occurrence of a part", "Pick a face of a part placed several times, or its row in the tree")
    results = []
    Gui.Selection.clearSelection()
    try:
        from PySide import QtCore, QtWidgets
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
    except Exception:
        QtWidgets = None
    try:
        for plan in plans:
            results.append(make(plan, tx))
    finally:
        if QtWidgets is not None:
            QtWidgets.QApplication.restoreOverrideCursor()
    words = []
    for r in results:
        if r["kind"] == "file":
            words.append("%s now uses its own file %s" % (r["link"].Label, ", ".join(
                os.path.basename(d.FileName) for d in r["copies"])))
        else:
            words.append("%s is now its own %s %s" % (r["link"].Label if r["link"] else r["body"].Label,
                                                       "body" if context.is_body(r["body"]) else "component",
                                                       r["body"].Label))
    tail = (" (Undo takes it back; it stays with the assembly once you save it)"
            if any(r["kind"] == "file" for r in results) else "")
    _say("; ".join(words) + tail, 12000)
    App.Console.PrintMessage("[HD] Make Independent: %s%s\n" % ("; ".join(words), tail))
    return results
