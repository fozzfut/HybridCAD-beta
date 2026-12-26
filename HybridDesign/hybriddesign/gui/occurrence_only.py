# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Only this place: a change made THROUGH an assembly to a part the assembly shows at several places changes that place alone."""
import os
import time

import FreeCAD as App

from hybriddesign import HDError, log
from hybriddesign.ops import context

LINK_TYPES = ("App::Link", "App::LinkPython")
STATS = {"moved": 0, "first": 0, "last_ms": 0.0, "last": "", "removed": 0, "relinked": 0, "taken_back": 0, "stock": 0,
         "stock_cancelled": 0, "stock_steps": 0}
LAST = {"old": None, "copy": None}
FIRST = object()


AT_OK = frozenset(("HD_Extrude", "HD_PressPull"))

COPY_FIRST = frozenset(("HD_CreateSketch",))


STOCK_COMMANDS = frozenset(("HD_StockChamfer", "HD_Sweep", "HD_Loft", "HD_Box", "HD_Cylinder", "HD_Sphere", "HD_Torus",
                            "HD_JointOrigin"))


def _alive(obj):
    if obj is None:
        return False
    try:
        return obj.Name is not None and obj.isAttachedToDocument()
    except ReferenceError:
        return False


def _clean(path):
    return ".".join(part for part in (path or "").split(".") if not part.startswith(";"))


def _deep(obj):
    return obj.getLinkedObject(True)


def entry_path(root, path, part_doc):
    if root.Document is part_doc:
        return None
    if _deep(root).Document is part_doc:
        return ""
    sub = _clean(path)
    end = sub.find(".")
    while end >= 0:
        prefix = sub[:end + 1]
        obj = root.getSubObject(prefix, retType=1)
        if obj is None:
            return None
        if obj.Document is part_doc:
            return prefix
        target = _deep(obj)
        if target is not None and target.Document is part_doc:
            return prefix
        end = sub.find(".", end + 1)
    return None


def target_body(picks, part_doc):
    for pick in picks or []:
        owner = getattr(pick, "owner", None)
        if not _alive(owner):
            continue
        if owner.Document is part_doc:
            return context.body_of(owner)
    return None


def place_of(picks, part_doc, view_doc, body=FIRST):
    found = []
    for pick in picks or []:
        root = getattr(pick, "root", None)
        owner = getattr(pick, "owner", None)
        if root is None or owner is None:
            continue
        if not _alive(root) or not _alive(owner):
            log("only this place: a pick whose object is gone is left out (%r)" % (pick,))
            continue
        if root.Document is not view_doc or owner.Document is not part_doc:
            continue
        b = context.body_of(owner)
        if body is not FIRST and b is not body:
            continue
        prefix = entry_path(root, getattr(pick, "path", "") or "", part_doc)
        if prefix is None:
            continue
        entry = next((e for e in found if e[0] is b), None)
        if entry is None:
            entry = (b, [])
            found.append(entry)
        key = (root.Name, prefix)
        if all(key != k for k, _p in entry[1]):
            entry[1].append((key, (root, prefix, b)))
    if not found:
        return None
    b, places = found[0]
    if len(places) > 1:
        label = b.Label if b is not None else part_doc.Label
        exc = HDError("%s is picked at %d places of %s (%s)" % (label, len(places), view_doc.Label,
                                                                 ", ".join(k[1].rstrip(".") or k[0] for k, _p in places)),
                      "Each place is a part of its own: pick at one place, or open %s on its own to change every "
                      "place" % os.path.basename(part_doc.FileName or part_doc.Label))
        exc.short = "%s is picked at %d places - pick it at one place" % (label, len(places))
        raise exc
    return places[0][1]


def active_place(view_doc, part_doc, body=None):
    import FreeCADGui as Gui
    from hybriddesign.gui import linked
    gdoc = Gui.getDocument(view_doc.Name)
    if gdoc is None:
        return None
    active, top, sub = linked.active_body(gdoc)
    if active is None or top is None or active.Document is not part_doc or top.Document is not view_doc:
        return None
    if body is not None and active is not body:
        return None
    prefix = entry_path(top, sub or "", part_doc)
    return None if prefix is None else (top, prefix, active)


class Decision(object):
    __slots__ = ("kind", "plan", "label", "places", "why")

    def __init__(self, kind, label="", places=1, plan=None, why=""):
        self.kind, self.label, self.places, self.plan, self.why = kind, label, places, plan, why

    def note(self):
        if self.kind == "copy":
            return ("%s: used at %d places - OK changes only this one (it becomes independent)" % (self.label, self.places),
                    "%s is used at %d places of the assembly. OK changes only the place picked: it becomes independent "
                    "(a file of its own, as Make Independent makes), the other places stay as they are. One Undo takes "
                    "both back." % (self.label, self.places))
        if self.kind == "every":
            return ("%s: used at %d places - OK changes every place" % (self.label, self.places),
                    "%s is used at %d places and this one cannot become independent (%s): OK changes every place"
                    % (self.label, self.places, self.why))
        return ("", "")


def _parked(doc):
    from hybriddesign.gui import independent
    entry = independent._pending.get(doc.Name)
    return entry is not None and entry.parked


def places_of(doc, body=None):
    from hybriddesign.gui import independent
    from hybriddesign.ops import saved_links
    n = saved_links.places(doc, body, skip=_parked)
    for d in App.listDocuments().values():
        if d is doc or _parked(d):
            continue
        for o in d.Objects:
            if o.TypeId not in LINK_TYPES:
                continue
            target, _sub = independent._linked(o)
            if target is None or target.Document is not doc:
                continue
            if body is not None and not context.shows(_deep(o), body):
                continue
            n += max(1, int(getattr(o, "ElementCount", 0) or 0))
    return n


class Unshown(object):
    def __init__(self, view_doc, occurrences):
        self.view_doc = view_doc
        self._places = {}
        for occ in occurrences:
            self._places.setdefault((occ.body.Document.Name, occ.body.Name), []).append((occ.root, occ.path))
        self._links = None
        self._unloaded = None
        self._objects = {}
        self._counts = {}

    def _links_into(self, doc_name):
        from hybriddesign.gui import independent
        if self._links is None:
            self._links = {}
            for d in App.listDocuments().values():
                if _parked(d):
                    continue
                for o in d.Objects:
                    if o.TypeId not in LINK_TYPES:
                        continue
                    target, _sub = independent._linked(o)
                    if target is None or target.Document is d:
                        continue
                    self._links.setdefault(target.Document.Name, []).append(
                        ((d.Name, o.Name), target, _deep(o), max(1, int(getattr(o, "ElementCount", 0) or 0))))
        return self._links.get(doc_name, ())

    def _way(self, places):
        from hybriddesign.gui import independent
        used, inner, seen = set(), {}, set()
        todo, view_name = [], self.view_doc.Name
        for root, path in places:
            todo.append(root)
            if path:
                todo += [o for o in root.getSubObjectList(path) if o is not None]
        while todo:
            o = todo.pop()
            if o in seen:
                continue
            seen.add(o)
            known = self._objects.get(o)
            if known is None:
                link = o.TypeId in LINK_TYPES
                known = self._objects[o] = (o.Document.Name, o.Name, link) + (independent._linked(o) if link else (None, ""))
            doc_name, name, link, target, sub = known
            if doc_name != view_name:
                inner.setdefault(doc_name, {})[name] = o
            if link:
                used.add((doc_name, name))
                if target is not None:
                    todo.append(target)
                    if sub:
                        todo += [x for x in target.getSubObjectList(sub) if x is not None]
        return used, inner

    def count(self, body):
        from hybriddesign.ops import saved_links
        key = (body.Document.Name, body.Name)
        if key in self._counts:
            return self._counts[key]
        n = 0
        if body.Document is not self.view_doc:
            if self._unloaded is None:
                self._unloaded = saved_links.unloaded(_parked)
            used, inner = self._way(self._places.get(key, ()))
            for doc_name, shown in inner.items():
                d = App.getDocument(doc_name)
                part = d is body.Document
                here = saved_links.places(d, body if part else None, links=self._unloaded)
                for link, target, deep, size in self._links_into(doc_name):
                    if link not in used and self._holds(shown, target, deep):
                        here += size
                n = max(n, here)
        self._counts[key] = n
        return n

    @staticmethod
    def _holds(shown, *targets):
        for t in targets:
            if any(t is o for o in shown.values()):
                return True
        for t in targets:
            if not context.is_body(t) and any(t is x for o in shown.values() for x in o.InListRecursive):
                return True
        return False


def decide(root, prefix, part_doc, body=None):
    from hybriddesign.gui import independent
    label = body.Label if body is not None else part_doc.Label
    chain = independent._chain(root, prefix)
    inner = []
    for a, b in zip(chain, chain[1:]):
        if b.Document is not a.Document and all(b.Document is not d for d in inner):
            inner.append(b.Document)
            if b.Document is part_doc:
                break
    if not inner or inner[-1] is not part_doc:
        return Decision("one", label)
    places = max(places_of(d, body) for d in inner)
    if places < 2:
        return Decision("one", label, places)
    view = root.Document
    if not view.FileName:
        exc = HDError("%s is used at %d places; to change only this one HD gives it a file of its own next to %s, "
                      "which is not saved yet" % (label, places, view.Label), "Save %s first" % view.Label)
        exc.short = "%s: used at %d places - Save %s first (then OK changes only this one)" % (label, places, view.Label)
        raise exc
    try:
        plan = independent.analyse(root, prefix, allow_independent=True)
    except HDError as exc:
        return Decision("every", label, places, why=exc.message)
    if plan is None or plan.kind != "file" or not plan.files() or plan.files()[-1] != part_doc.Name:
        return Decision("every", label, places, why="its file cannot be copied for this place")
    return Decision("copy", label, places, plan=plan)


def command_place(picks, part_doc, view_doc):
    if part_doc is None or view_doc is None or part_doc is view_doc:
        return None, None
    place = place_of(picks, part_doc, view_doc)
    if place is None:
        return None, None
    try:
        decision = decide(place[0], place[1], part_doc, place[2])
    except HDError as exc:
        return place, exc
    return (place if decision.kind == "copy" else None), None


def _panel_view(panel):
    view = getattr(panel, "view_doc", None)
    if view is None:
        tx = panel.ctx.get("tx") if isinstance(panel.ctx, dict) else None
        view = getattr(tx, "view_doc", None)
    if view is None or view is panel.doc:
        return None
    try:
        return view if view.Name in App.listDocuments() else None
    except ReferenceError:
        return None


def _in_edit(view):
    import FreeCADGui as Gui
    gdoc = Gui.getDocument(view.Name)
    return gdoc is not None and gdoc.getInEdit() is not None


def panel_place(panel):
    view = _panel_view(panel)
    if view is None or _in_edit(view):
        return None, None
    if not panel.occurrence_applies():
        return None, None
    body = panel.occurrence_body()
    target = body if body is not None else FIRST
    place = place_of(panel.occurrence_picks(), panel.doc, view, target)
    if place is None:
        place = place_of(panel.ctx.get("selection") or [], panel.doc, view, target)
    if place is None:
        place = active_place(view, panel.doc, body)
    if place is None and getattr(panel, "feature", None) is not None:
        place = recent_place(view, panel.doc, body)
    if place is None:
        return None, None
    return place, decide(place[0], place[1], panel.doc, place[2])


def activate_place(panel):
    import FreeCADGui as Gui
    from hybriddesign import HDError
    from hybriddesign.gui import linked
    view = _panel_view(panel)
    body = panel.occurrence_body()
    picks = panel.occurrence_picks()
    if view is None:
        gdoc = Gui.getDocument(panel.doc.Name)
        pick = next((p for p in picks if linked.body_of_pick(p) is body and getattr(p, "root", None) is not None), None)
        if body is None or pick is None or gdoc.getInEdit() is not None or linked.active_body(gdoc)[0] is not body:
            return False
        return linked.activate_auto(gdoc, body, pick.root, pick.path)
    if _in_edit(view):
        return False
    try:
        place = place_of(picks, panel.doc, view, body if body is not None else FIRST)
    except HDError:
        return False
    if place is not None:
        root, prefix, body = place
        sub = next((p.path or "" for p in picks if getattr(p, "root", None) is root
                    and entry_path(root, p.path or "", panel.doc) == prefix), None)
    elif getattr(panel, "feature", None) is not None:
        found = _recent_reach(view, panel.doc, body)
        if found is None:
            return False
        root, prefix, body, sub = found
    else:
        return False
    now = active_place(view, panel.doc)
    if body is None or sub is None or (now is not None and now[0] is root and now[1] == prefix):
        return False
    return linked.activate_auto(Gui.getDocument(view.Name), body, root, sub)


def recent_place(view_doc, part_doc, body=None):
    found = _recent_reach(view_doc, part_doc, body)
    return None if found is None else found[:3]


def _recent_reach(view_doc, part_doc, body=None):
    from hybriddesign.gui import edit_extrude, selection
    for doc_name, obj_name, sub in reversed(list(edit_extrude._recent)):
        if doc_name != view_doc.Name:
            continue
        root = view_doc.getObject(obj_name)
        if root is None:
            continue
        prefix = entry_path(root, sub, part_doc)
        if prefix is None:
            continue

        owner = selection.through_body_links([selection.pick_of(root, sub)])[0].owner
        picked = context.body_of(owner) if owner is not None else None
        if body is not None and picked is not body:
            continue
        return root, prefix, picked, sub
    return None


def panel_note(panel):
    view = _panel_view(panel)
    if view is None:
        return _in_file_note(panel)
    try:
        _place, decision = panel_place(panel)
    except HDError as exc:
        full = "%s. %s" % (exc.message.rstrip("."), exc.hint) if exc.hint else exc.message
        return getattr(exc, "short", None) or full, full
    return decision.note() if decision is not None else ("", "")


def places_in_file(body):
    from hybriddesign.gui import independent, linked
    from hybriddesign.ops import placed
    doc = body.Document

    def ways(obj, depth):
        if depth > 20:
            return 0
        parent = context.parent_container(obj)
        n = (ways(parent, depth + 1) if parent is not None else 1) if obj.Visibility and not linked.is_source(obj) else 0
        for user in set(obj.InList):
            if user.Document is doc and user.TypeId in LINK_TYPES and independent._linked(user)[0] is obj:
                n += max(1, int(getattr(user, "ElementCount", 0) or 0)) * ways(user, depth + 1)
        return n

    count = ways(body, 0)
    if count < 2:
        return count
    frames, coincide = [], 0
    for o in linked.reachable_bodies(doc):
        if o.body is not body or (linked.is_source(body) and not linked.through_link(o.root, o.path)):
            continue
        if any(placed.is_identity(f.inverse().multiply(o.frame), 1e-7) for f in frames):
            coincide += 1
        else:
            frames.append(o.frame)
    return count - coincide


def _operation_of(panel):
    operation = getattr(panel, "_operation", None)
    return operation() if callable(operation) else None


def _shared_in_file(panel):
    if not (panel.converts_external or panel.edits_body) or not panel.occurrence_applies():
        return None, 0
    if _panel_view(panel) is not None:
        return None, 0
    if _operation_of(panel) in ("new_body", "new_component") and getattr(panel, "feature", None) is None:
        return None, 0
    body = panel.occurrence_body()
    if body is None or body.Document is not panel.doc:
        return None, 0
    places = places_in_file(body)
    return (body, places) if places > 1 else (None, 0)


def _in_file_sets(panel, body):
    if getattr(panel, "feature", None) is not None:
        raise HDError("an edit of %s changes the feature itself" % panel.feature.Label)
    return _places_to_part(panel.doc, panel.occurrence_picks(), body)


def _places_to_part(doc, picks, body):
    import FreeCADGui as Gui
    from hybriddesign.gui import independent, linked
    here = None
    for pick in picks:
        root = getattr(pick, "root", None)
        path = linked.body_path(root, getattr(pick, "path", None) or "", body) if root is not None else None
        if path is not None and linked.body_of_pick(pick) is body:
            here = (root, path)
            break
    if here is None:
        active, top, sub = linked.active_body(Gui.getDocument(doc.Name))
        here = (top, sub) if active is body and top is not None else (body, "")
    if linked.through_link(*here):
        sets, picked = [[here]], here
    elif linked.is_source(body):
        raise HDError("%s itself was picked, the source its links show" % body.Label)
    else:
        sets, picked = [[(o.root, o.path) for o in linked.reachable_bodies(doc, visible_only=False)
                         if o.body is body and linked.through_link(o.root, o.path)]], None
    for root, path in sets[0]:
        if independent.analyse(root, path).kind != "body":
            raise HDError("its copy is a link an import made")
    return sets, picked


def _in_file_note(panel):
    body, places = _shared_in_file(panel)
    if body is None:
        return "", ""
    try:
        _sets, picked = _in_file_sets(panel, body)
    except HDError as exc:
        return ("%s: used at %d places - OK changes every place" % (body.Label, places),
                "%s is shown at %d places of %s, all of them the same body, and this change cannot be made at one alone "
                "(%s): OK changes every place. Make Independent on a copy parts it" % (body.Label, places,
                                                                                       panel.doc.Label, exc.message))
    return ("%s: used at %d places - OK changes only this one (it becomes independent)" % (body.Label, places),
            "%s is shown at %d places of %s. OK changes only the place picked: %s in the same file, the other place%s as "
            "it was. One Undo takes both back." % (
                body.Label, places, panel.doc.Label,
                "the copy gets a body of its own" if picked is not None else "the copies go to a body of their own",
                " stays" if places == 2 else "s stay"))


class InFile(object):
    def __init__(self, panel, body, places, sets, picked):
        from hybriddesign.gui import independent
        self.panel, self.places, self.label = panel, places, body.Label
        self.kept = []
        doc = self.doc = panel.doc
        plans = [independent.analyse(root, path) for root, path in sets[0]]
        self.links = [(p.link.Name, p.body.Name) for p in plans]
        self.link = plans[0].link.Label
        self.where = picked is not None
        self.names = {}
        before = set(o.Name for o in doc.Objects)
        state = panel.before_copy()
        try:
            moved = independent.split_own_file(sets)
        except Exception:
            self._drop([o.Name for o in doc.Objects if o.Name not in before])
            raise
        self.made = [o.Name for o in doc.Objects if o.Name not in before]
        if picked is not None:
            self.names = moved[(doc.Name, plans[0].link.Name)]
            self._follow(plans[0].link)
            self._activate(picked, plans[0].link, body)
            panel.after_copy(state)

    def _activate(self, picked, link, body):
        import FreeCADGui as Gui
        from hybriddesign.gui import independent, linked
        root, path = picked
        try:
            path = independent.renamed_path(path, independent._through(root, path, link),
                                            dict((k, v.Name) for k, v in self.names.items()))
            linked.activate_auto(Gui.getDocument(self.doc.Name), self.names[body.Name], root, path)
        except Exception as exc:
            log("only this place: the copy's body was not made active: %s" % exc)

    def _follow(self, link):
        from hybriddesign.gui import independent, selection
        from hybriddesign.gui.preview_source import GeometrySource
        names = dict((old, new.Name) for old, new in self.names.items())
        doc, seen = self.doc, set()

        def is_object(v):
            return hasattr(v, "TypeId") and getattr(v, "Document", None) is doc

        def put(holder, key, value, new):
            self.kept.append((holder, key, value))
            if isinstance(holder, (dict, list)):
                holder[key] = new
            else:
                setattr(holder, key, new)

        def mapped(v, depth):
            if is_object(v):
                return self.names.get(v.Name, v)
            if isinstance(v, selection.Pick):
                if id(v) not in seen:
                    seen.add(id(v))
                    if is_object(v.owner) and v.owner.Name in self.names:
                        step = independent._through(v.root, v.path or "", link) if v.root is not None else None
                        put(v, "path", v.path, independent.renamed_path(v.path or "", step, names))
                        if v.root is v.owner:
                            put(v, "root", v.root, self.names[v.owner.Name])
                        put(v, "owner", v.owner, self.names[v.owner.Name])
                return v
            if depth < 4 and isinstance(v, (list, dict)):
                for k, x in list(v.items() if isinstance(v, dict) else enumerate(v)):
                    new = mapped(x, depth + 1)
                    if new is not x:
                        put(v, k, x, new)
                return v
            if depth < 4 and type(v) is tuple:
                new = tuple(mapped(x, depth + 1) for x in v)
                return new if any(a is not b for a, b in zip(new, v)) else v
            return v

        for holder in [self.panel] + list(self.panel.fields):
            for key, value in list(vars(holder).items()):
                new = mapped(value, 0)
                if new is not value:
                    put(holder, key, value, new)
        for value in list(vars(self.panel).values()):
            if isinstance(value, GeometrySource):
                value.invalidate()

    def _drop(self, names):
        for name in reversed(names):
            if self.doc.getObject(name) is not None:
                try:
                    self.doc.removeObject(name)
                except Exception as exc:
                    log("only this place: %s of a refused OK not removed: %s" % (name, exc))

    def take_back(self):
        from hybriddesign.gui import independent
        for holder, key, value in reversed(self.kept):
            if isinstance(holder, (dict, list)):
                holder[key] = value
            else:
                setattr(holder, key, value)
        self.kept = []
        alive = [n for n in self.made if self.doc.getObject(n) is not None]
        if alive:
            for link_name, original_name in self.links:
                link, original = self.doc.getObject(link_name), self.doc.getObject(original_name)
                shown = link.getLinkedObject(True)
                if shown is not original:
                    independent.show_copy(link, shown, original)
            self._drop(alive)
            self.doc.recompute()

    def say(self):
        others = self.places - 1
        rest = "the other place%s keep%s it as it was" % ("" if others == 1 else "s", "s" if others == 1 else "")
        what = "%s has a body of its own now" % self.link if self.where else "the copies have a body of their own now"
        _say("%s changed %s only here: %s; %s (Undo takes it back)" % (self.panel.title, self.label, what, rest))


def for_delete(doc, objects, picks):
    from hybriddesign.gui import independent
    bodies = []
    for o in objects:
        b = context.body_of(o)
        if b is None or b is o or b.Document is not doc:
            return None
        if all(b is not x for x in bodies):
            bodies.append(b)
    if len(bodies) != 1 or places_in_file(bodies[0]) < 2:
        return None
    body = bodies[0]
    try:
        sets, picked = _places_to_part(doc, picks, body)
    except HDError as exc:
        _say("%s: used at %d places - every one changes (%s)" % (body.Label, places_in_file(body), exc.message))
        return None

    def part():
        link = independent.analyse(*sets[0][0]).link
        moved = independent.split_own_file(sets)
        if picked is None:
            return list(objects)
        names = moved[(doc.Name, link.Name)]
        return [names.get(o.Name, o) for o in objects]
    return part


def part_in_file(panel):
    body, places = _shared_in_file(panel)
    if body is None:
        return None
    try:
        sets, picked = _in_file_sets(panel, body)
    except HDError:
        return None
    tx = panel.ctx.get("tx") if isinstance(panel.ctx, dict) else None
    if tx is None:
        return None
    if not tx.open:
        tx.begin()
    parted = InFile(panel, body, places, sets, picked)
    if tx.watch is not None:
        tx.watch.settled()
    return parted


def note_key(panel):
    view = _panel_view(panel)
    picks = panel.occurrence_picks()
    roots = tuple(sorted(set((getattr(getattr(p, "root", None), "Name", None), _clean(getattr(p, "path", "") or ""))
                             for p in picks)))
    body = panel.occurrence_body()
    return (panel.doc.Name, getattr(view, "Name", None), roots, getattr(body, "Name", None),
            panel.occurrence_applies(), _operation_of(panel), len(App.listDocuments()))


def for_ok(panel):
    place, decision = panel_place(panel)
    if place is None or decision is None:
        return None
    return place if decision.kind == "copy" else None


def _links_into(tx, old, created):
    out = []
    docs = []
    for d in list(tx.documents()) + [tx.view_doc]:
        if d is not None and d is not old and all(d is not x for x in docs):
            docs.append(d)
    from hybriddesign.gui import independent
    for d in docs:
        born = tx.born(d)
        for o in d.Objects:
            if o.TypeId not in LINK_TYPES:
                continue
            target, _sub = independent._linked(o)
            if target is None or target.Document is not old or target.Name not in created:
                continue
            out.append((d.Name, o.Name, target.Name, born is not None and o.Name not in born))
    return out


def _stands_beside(link, place_link, copy, target_name, tol=1e-6):
    from hybriddesign.ops import solids
    if link.Document is not place_link.Document:
        return False
    new = copy.getObject(target_name)
    source = solids._plain_link_target(place_link)
    if new is None or source is None:
        return False
    if getattr(link, "LinkTransform", False):
        return App.Placement(link.Placement).isSame(App.Placement(place_link.Placement), tol)
    want = solids.shown_placement(place_link, source).multiply(source.Placement.inverse()).multiply(new.Placement)
    return want.isSame(App.Placement(link.Placement), tol)


def _number_the_copy(tx, link, names):
    from hybriddesign.gui import independent, undo_state
    for (doc_name, name, prop), (_before, now) in names.items():
        doc = App.listDocuments().get(doc_name)
        obj = doc.getObject(name) if doc is not None else None
        if obj is None or prop not in obj.PropertiesList:
            continue
        if any(independent._through(target, sub, link) is not None
               for target, subs in independent._entries(getattr(obj, prop)) for sub in subs):
            tx.include(doc)
            undo_state.name_elements(obj, prop, now)


def _follow_active(view, old, copy):
    import FreeCADGui as Gui
    from hybriddesign.gui import linked, tree_fold
    for key in (linked.PDPART, linked.PDBODY):
        try:
            gdoc = Gui.getDocument(view.Name)
            held, top, sub = linked.active_object(gdoc, key)
            if held is None or top is None or held.Document is not old:
                continue
            shown = top.getSubObject(sub, retType=1) if sub else top
            shown = _deep(shown) if shown is not None else None
            if shown is None or shown.Document is not copy:
                continue
            auto = key == linked.PDBODY and linked.is_auto(gdoc)
            tree_fold.hd_set_active(view.Name, gdoc.ActiveView, key, top, sub)
            if auto:
                linked.mark_auto(gdoc)
        except Exception as exc:
            log("the active %s was not moved to the copy: %s" % (key, exc))


def _unalias(copy):
    try:
        from hybriddesign.gui import view_lod
        manager = view_lod.manager()
        if manager is None:
            return
        for o in copy.Objects:
            manager.aliases.pop((copy.Name, o.Name), None)
    except Exception as exc:
        log("the copy's display aliases were not dropped: %s" % exc)


def _say(text):
    App.Console.PrintMessage("[HD] %s\n" % text)
    try:
        from hybriddesign.gui import status
        status.show("HybridDesign: " + text, 15000)
    except Exception as exc:
        log("the status bar did not take '%s': %s" % (text, exc))


def carry(tx):
    LAST["old"] = LAST["copy"] = None
    place = getattr(tx, "occurrence", None)
    old = tx.doc
    if place is None or not tx.open or old is None:
        return None
    try:
        pending = old.HasPendingTransaction
    except ReferenceError:
        return None
    if not pending:
        return None
    root, prefix, body = place
    if not _alive(root):
        raise HDError("the place %s it was made at is gone" % (prefix.rstrip(".") or "?"))
    decision = decide(root, prefix, old, body if _alive(body) else None)
    if decision.kind == "every":
        App.Console.PrintMessage("[HD] %s: every place of %s changed (%s)\n" % (tx.name, decision.label, decision.why))
        return None
    if decision.kind != "copy":
        return None
    import FreeCADGui as Gui
    from hybriddesign.gui import independent, undo_state
    t0 = time.perf_counter()
    view = root.Document
    gold = Gui.getDocument(old.Name)
    was = tx.modified_at_begin(old)

    if old.isTouched():
        old.recompute()
    born = tx.born(old)
    created = set(o.Name for o in old.Objects) - born if born is not None else set()
    beside = _links_into(tx, old, created)
    if gold is not None:
        gold.Modified = True

    held = dict((id(o), (o, o.Name)) for o in old.Objects)
    names = undo_state.renamed_in_step(old)

    def roll_back():
        old.abortTransaction()
        if old.isTouched():
            old.recompute()

    result = independent.make(decision.plan, tx, roll_back, lambda link: _number_the_copy(tx, link, names))
    copy = dict(zip(decision.plan.files(), result["copies"])).get(old.Name)
    tx.occurrence_copies = list(result["copies"])
    place_link = result["link"]
    if copy is None:
        raise HDError("the copy of %s was not made" % old.Label)

    for doc_name, link_name, target_name, made in beside:
        link = App.getDocument(doc_name).getObject(link_name)
        if link is None:
            continue
        tx.include(link.Document)
        if _stands_beside(link, place_link, copy, target_name):
            independent._relink(link, copy.getObject(target_name))
            link.recompute()
            STATS["relinked"] += 1
        elif made:
            link.Document.removeObject(link.Name)
            STATS["removed"] += 1
        else:
            App.Console.PrintWarning("[HD] %s shows %s, which %s made only at %s: it is left as it is\n"
                                     % (link.Label, target_name, tx.name, place_link.Label))
    if gold is not None and was is not None:
        gold.Modified = was
    tx.others = [d for d in tx.others if d is not old]
    tx.doc = copy
    tx.moved = (old.Name, copy, held)
    tx.occurrence_copies = None
    LAST["old"], LAST["copy"] = old.Name, copy
    _unalias(copy)
    _follow_active(view, old, copy)
    STATS["moved"] += 1
    STATS["last_ms"] = (time.perf_counter() - t0) * 1000.0
    STATS["last"] = "%s -> %s" % (old.Name, copy.Name)
    others = decision.places - 1
    _say("%s changed %s only here: %s now uses its own file %s; the other place%s keep%s %s (Undo takes it back)"
         % (tx.name.replace("HD ", "", 1), decision.label, place_link.Label, os.path.basename(copy.FileName),
            "" if others == 1 else "s", "s" if others == 1 else "", os.path.basename(old.FileName)))
    log("only this place: %s in %.0f ms" % (STATS["last"], STATS["last_ms"]))
    return copy


def copy_first(command, text, picks, part_doc, view):
    import FreeCADGui as Gui
    from hybriddesign.gui import background, context_gui, independent, linked, selection
    if command not in COPY_FIRST or part_doc is None or view is None or part_doc is view or background.running():
        return None
    place = place_of(picks, part_doc, view)
    if place is None:
        return None
    root, prefix, body = place
    decision = decide(root, prefix, part_doc, body)
    if decision.kind != "copy" or any(independent._modified(App.getDocument(n)) for n in decision.plan.files()):
        return None
    t0, kept = time.perf_counter(), _selection_paths()
    tx = context_gui.Transaction(view, "HD " + text).begin()
    try:
        result = independent.make(decision.plan, tx)
        copy = dict(zip(decision.plan.files(), result["copies"])).get(part_doc.Name)
        if copy is None:
            raise HDError("the copy of %s was not made" % part_doc.Label)
        _unalias(copy)
        _follow_active(view, part_doc, copy)
        with linked.quiet():
            Gui.Selection.clearSelection()
            for doc_name, obj_name, sub in kept:
                Gui.Selection.addSelection(doc_name, obj_name, sub)
        others = decision.places - 1
        tx.work_in(copy, view, "%s changed %s only here: %s now uses its own file %s; the other place%s keep%s %s (Undo takes "
                   "it back)" % (text, decision.label, result["link"].Label, os.path.basename(copy.FileName),
                                 "" if others == 1 else "s", "s" if others == 1 else "", os.path.basename(part_doc.FileName)))
    except Exception:
        tx.abort()
        raise
    STATS["first"] += 1
    log("only this place, before %s: %s -> %s in %.0f ms" % (text, part_doc.Name, copy.Name, (time.perf_counter() - t0) * 1000.0))
    return tx, copy


def moved_to(doc):
    try:
        name = doc.Name
    except ReferenceError:
        return None
    return LAST["copy"] if LAST["old"] == name and LAST["copy"] is not None else None


def follow_panel(panel):
    tx = panel.ctx.get("tx") if isinstance(panel.ctx, dict) else None
    moved = getattr(tx, "moved", None)
    if not moved:
        return
    _old_name, copy, held = moved

    def mapped(value, depth=0):
        entry = held.get(id(value))
        if entry is not None and entry[0] is value:
            return copy.getObject(entry[1]) or value
        if depth < 1 and isinstance(value, list):
            new = [mapped(v, depth + 1) for v in value]
            return new if any(a is not b for a, b in zip(new, value)) else value
        return value

    for key, value in list(vars(panel).items()):
        new = mapped(value)
        if new is not value:
            try:
                setattr(panel, key, new)
            except (AttributeError, TypeError) as exc:
                log("%s: %s does not follow the copy (%s)" % (getattr(panel, "title", "?"), key, exc))
    panel.doc = copy
    panel._doc_name = copy.Name
    panel.ctx["doc"] = copy


_stock = {"timer": None, "state": None}


def _selection_paths():
    import FreeCADGui as Gui
    out = []
    for sel in Gui.Selection.getSelectionEx("", 0):
        for sub in (sel.SubElementNames or ("",)):
            out.append((sel.DocumentName, sel.ObjectName, _clean(sub)))
    return out


def stock_before(alias):
    import FreeCADGui as Gui
    from hybriddesign.gui import independent, linked, selection, xundo
    if _stock["state"] is not None:
        _stock_end()
    view = App.ActiveDocument
    if view is None:
        return True
    picks = selection.picks(view)
    part = linked.operation_document(picks, view)
    if part is None and not any(linked.body_of_pick(p) is not None for p in picks):
        body = linked.active_body(Gui.getDocument(view.Name))[0]
        part = body.Document if body is not None else None
        place = active_place(view, part, body) if part is not None and part is not view else None
        if place is None:
            return True
    else:
        if part is None or part is view:
            body = next((b for b in (linked.body_of_pick(p) for p in picks) if b is not None), None)
            places = places_in_file(body) if body is not None and body.Document is view else 1
            if places > 1 and not isinstance(alias, _Edit):
                _say("%s: %s is used at %d places and every one changes. To change only one, select a copy and run Make "
                     "Independent first" % (alias.text, body.Label, places))
            return True
        place, refusal = command_place(picks, part, view)
        if refusal is not None:
            raise refusal
        if place is None:
            return _book_single(alias, view, part)
    root, prefix, body = place
    decision = decide(root, prefix, part, body)
    if decision.kind != "copy":
        if decision.kind == "every":
            _say("%s: %s is used at %d places and every one changes: %s"
                 % (alias.text, decision.label, decision.places, decision.why))
        return _book_single(alias, view, part)
    gview = Gui.getDocument(view.Name)
    kept = _selection_paths()
    plan = decision.plan
    hname, hdoc, tname, tdoc = plan.hops[plan.copy_from]
    owner = App.getDocument(hdoc)
    gowner = Gui.getDocument(owner.Name)
    state = {"view": view.Name, "owner": owner.Name, "link": hname, "original": (tdoc, tname), "target": None,
             "copies": [], "copy": None, "label": decision.label, "places": decision.places,
             "was": bool(gview.Modified) if gview is not None else None,
             "owner_was": bool(gowner.Modified) if gowner is not None else None,
             "command": alias.text, "tied": False, "born": None, "undo": 0, "view_at": xundo.position(view)}
    try:
        result = independent.make(plan, None)
        copies = dict(zip(plan.files(), result["copies"]))
        state["copies"] = [c.Name for c in result["copies"]]
        copy = copies.get(part.Name)
        if copy is None:
            raise HDError("the copy of %s was not made" % part.Label)
        state["copy"], state["target"] = copy.Name, (copies[tdoc].Name, tname)
        state["born"], state["undo"] = set(o.Name for o in copy.Objects), copy.UndoCount
        _unalias(copy)
        _follow_active(view, part, copy)
        Gui.Selection.clearSelection()
        for doc_name, obj_name, sub in kept:
            Gui.Selection.addSelection(doc_name, obj_name, sub)
        linked.activate_for_picks(gview, selection.picks(view))
    except Exception:
        _put_back(state)
        raise

    def back():
        _relink_named(state, "original")

    def forward():
        _relink_named(state, "target")
        state["tied"] = True

    def refused(why):
        _own_step(state, why)

    xundo.one_step(copy.Name, view.Name, back, forward, also=() if owner is view else (owner.Name,), refused=refused)
    _stock["state"] = state
    STATS["stock"] += 1
    _say("%s: %s is used at %d places - only %s changes: it gets its own file %s (Cancel takes it back)"
         % (alias.text, decision.label, decision.places, hname, os.path.basename(copy.FileName)))
    return True


def _book_single(alias, view, part):
    from hybriddesign.gui import xundo
    xundo.release(part)
    _stock["state"] = {"single": part.Name, "view": view.Name, "command": alias.text, "at": xundo.position(part),
                       "view_at": xundo.position(view), "born": {o.Name for o in part.Objects}}
    part.openTransaction(alias.text)
    return True


def _single_end(state):
    from hybriddesign.gui import xundo
    docs = App.listDocuments()
    part, view = docs.get(state["single"]), docs.get(state["view"])
    if part is None or view is None:
        return
    _roll_back(state, part)
    xundo.release(part)
    cancelled = xundo.cancelled_last(part) and xundo.committed_since(part, state["at"]) is not None

    _gather_later(state, take_back=part if cancelled else None)


def _gather_later(state, take_back=None):
    from PySide import QtCore
    from hybriddesign.gui import xundo
    view_name, part_name = state["view"], take_back.Name if take_back is not None else None

    def settle():
        docs = App.listDocuments()
        view, part = docs.get(view_name), docs.get(part_name)
        if view is None:
            return
        try:
            xundo.gather(view, state["view_at"], state["command"])
            if part is not None:
                xundo.take_back(view, state["view_at"])
                xundo.take_back(part, state["at"])
        except Exception as exc:
            App.Console.PrintError("[HD] %s: its Undo steps were not joined: %s\n" % (state["command"], exc))
    QtCore.QTimer.singleShot(0, settle)


class _Edit(object):
    def __init__(self, text):
        self.text = text


def edit_at(obj, root, path):
    import FreeCADGui as Gui
    view = root.Document
    if obj.Document.Partial:
        from hybriddesign.gui import linked
        doc_name, name = obj.Document.Name, obj.Name
        linked.reload_full(obj.Document, view)
        obj = App.getDocument(doc_name).getObject(name)
    proxy = getattr(obj.ViewObject, "Proxy", None)
    if hasattr(proxy, "doubleClicked") and proxy.doubleClicked(obj.ViewObject):
        return
    if not obj.isDerivedFrom("Sketcher::SketchObject"):
        stock_before(_Edit("Edit " + obj.Label))
    try:
        Gui.getDocument(view.Name).setEdit(root, 0, path)
    finally:
        stock_ran()


def stock_edit_reaches_more(obj, root, path):
    if obj is None or obj.Document is root.Document or not obj.isDerivedFrom("PartDesign::Feature"):
        return False
    if hasattr(getattr(obj.ViewObject, "Proxy", None), "doubleClicked"):
        return False
    prefix = entry_path(root, path, obj.Document)
    if prefix is None:
        return False
    try:
        return decide(root, prefix, obj.Document, context.body_of(obj)).kind == "copy"
    except HDError:
        return True


def say_reach(obj, view=None):
    from hybriddesign.gui import one_place
    if _stock["state"] is not None or one_place.editing() == obj.Document.Name:
        return
    if not (obj.isDerivedFrom("Sketcher::SketchObject") or obj.isDerivedFrom("PartDesign::Feature")):
        return
    body = context.body_of(obj)
    if view is not obj.Document:
        places = places_of(obj.Document, body)
    else:
        places = places_in_file(body) if body is not None else 1
    if places > 1:
        _say("%s: %s is used at %d places - this edit changes every one (to change one alone, select it and run Make "
             "Independent first)" % (obj.Label, (body or obj).Label, places))


def made_by_stock_tool(obj):
    state = _stock["state"] or {}
    return obj.Document.Name in (state.get("copy"), state.get("single")) and obj.Name not in state["born"]


def _own_step(state, why):
    _relink_named(state, "original")
    doc = App.getDocument(state["owner"])
    doc.openTransaction("HD " + state["command"])
    _relink_named(state, "target")
    doc.commitTransaction()
    state["tied"] = True
    STATS["stock_steps"] += 1
    _say("%s: %s became independent in an Undo step of its own (%s): the first Undo takes back the %s, the second "
         "puts %s back on %s" % (state["command"], state["label"], why, state["command"].lower(), state["link"],
                                 os.path.basename(App.getDocument(state["original"][0]).FileName)))


def _put_back(state):
    import FreeCADGui as Gui
    from hybriddesign.gui import independent
    owner = App.getDocument(state["owner"])
    link = owner.getObject(state["link"])
    original = App.getDocument(state["original"][0]).getObject(state["original"][1])
    if link is not None and independent._linked(link)[0] is not original:
        _relink_named(state, "original")
    for name in state["copies"]:
        if name in App.listDocuments():
            independent.drop(App.getDocument(name))

    for name in (state["view"], state["owner"]):
        doc = App.getDocument(name)
        if doc.isTouched():
            doc.recompute()
    for name, flag in ((state["view"], state["was"]), (state["owner"], state["owner_was"])):
        gdoc = Gui.getDocument(name)
        if gdoc is not None and flag is not None:
            gdoc.Modified = flag
    App.Console.PrintLog("[HD] put back: %s\n" % ", ".join("%s Modified=%s touched %s" % (
        name, getattr(Gui.getDocument(name), "Modified", None),
        [o.Name for o in App.getDocument(name).Objects if "Touched" in o.State])
        for name in (state["view"], state["owner"])))


def _relink_named(state, which):
    from hybriddesign.gui import independent
    link = App.getDocument(state["owner"]).getObject(state["link"])
    doc_name, obj_name = state[which]
    independent._relink(link, App.getDocument(doc_name).getObject(obj_name))
    link.recompute()


def _watch_cancel(state):
    import FreeCADGui as Gui
    from PySide import QtWidgets
    if state.get("watched") or not Gui.Control.activeDialog():
        return
    for box in Gui.getMainWindow().findChildren(QtWidgets.QDialogButtonBox):
        button = box.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        if button is not None and button.isVisible():
            for other in box.buttons():
                other.pressed.connect(lambda: state.pop("cancelled", None))
            button.released.connect(lambda: state.__setitem__("cancelled", True))
            state["watched"] = True


def _roll_back(state, doc):
    if state.get("cancelled") and doc is not None and doc.HasPendingTransaction:
        doc.abortTransaction()
        doc.recompute()


def stock_ran():
    if _stock["state"] is None:
        return
    _stock["state"]["ran"] = True
    _watch_cancel(_stock["state"])
    from PySide import QtCore
    timer = _stock["timer"]
    if timer is None:
        timer = _stock["timer"] = QtCore.QTimer()
        timer.setInterval(150)
        timer.timeout.connect(_stock_poll)
    timer.start()


def _stock_poll():
    import FreeCADGui as Gui
    if _stock["state"] is None:
        _stock["timer"].stop()
        return
    if "ran" not in _stock["state"] or any(d.Recomputing for d in App.listDocuments().values()):
        return
    from PySide import QtWidgets
    _watch_cancel(_stock["state"])
    if Gui.Control.activeDialog() or QtWidgets.QApplication.activeModalWidget() is not None:
        return
    _stock["timer"].stop()
    _stock_end()


def _stock_end():
    from hybriddesign.gui import xundo
    state, _stock["state"] = _stock["state"], None
    if state is None:
        return
    if "single" in state:
        _single_end(state)
        return
    copy = App.listDocuments().get(state["copy"])
    _roll_back(state, copy)
    if copy is not None and not state["tied"] and copy.HasPendingTransaction and not xundo.cancelled_last(copy):
        xundo.release(copy)
    if state["tied"] or not xundo.forget_one_step(state["copy"]):
        _gather_later(state)
        return

    changed = copy is not None and set(o.Name for o in copy.Objects) != state["born"]
    committed = copy is not None and copy.UndoCount != state["undo"]
    if copy is not None:
        App.Console.PrintLog("[HD] %s ended: %s undo %d -> %d, objects %s\n"
                             % (state["command"], copy.Name, state["undo"], copy.UndoCount,
                                ("changed: +%s -%s" % (sorted(set(o.Name for o in copy.Objects) - state["born"]),
                                                        sorted(state["born"] - set(o.Name for o in copy.Objects))))
                                if changed else "as made"))
    try:
        if changed and committed:
            _own_step(state, "its step was not seen in %s" % copy.Label)
            return
        view = App.listDocuments().get(state["view"])
        if view is not None:
            xundo.take_back(view, state["view_at"])
        _put_back(state)
    except Exception as exc:
        App.Console.PrintError("[HD] %s: %s could not be put back on %s: %s\n"
                               % (state["command"], state["link"], state["original"][0], exc))
        return
    STATS["stock_cancelled"] += 1
    _say("%s cancelled: %s shows %s again" % (state["command"], state["link"],
                                               os.path.basename(App.getDocument(state["original"][0]).FileName)))
