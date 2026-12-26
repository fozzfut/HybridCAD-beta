# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""One undo step for an HD operation that changed several files: Undo and Redo in any of them take it back everywhere."""
import FreeCAD as App

from hybriddesign import main_thread
from hybriddesign.gui import part_files, status

MARK_PROP = "HD_UndoStep"
MAX_STEPS = 200

_mirrors = {}
_steps = {}
_links = {}
_tagging = {"id": None, "docs": ()}
_routing = [False]
_started = [None]
_closing = [False]
_observer = [None]
_next = [1]
STATS = {"undone": 0, "redone": 0, "refused": 0, "ahead": 0, "last": ""}


def _index_links():
    _links.clear()
    for step_id, step in _steps.items():
        for link_doc, link_name, target_doc, target_name in step.get("links", ()):
            _links.setdefault((link_doc, link_name), []).append((step_id, "link", target_doc, target_name))
            _links.setdefault((target_doc, target_name), []).append((step_id, "target", link_doc, link_name))


def _trim_steps():
    while len(_steps) > MAX_STEPS:
        _steps.pop(min(_steps))
    _index_links()


def _doc(name):
    try:
        return App.getDocument(name) if name in App.listDocuments() else None
    except Exception:
        return None


def _sync(doc, m):
    for key, count in (("undo", doc.UndoCount), ("redo", doc.RedoCount)):
        stack = m[key]
        if len(stack) > count:
            del stack[:len(stack) - count]
        elif len(stack) < count:
            stack[:0] = [None] * (count - len(stack))
    return m


def _new_mirror():
    return {"undo": [], "redo": [], "seq": 0, "moves": 0, "counts": []}


def _mirror(doc):
    m = _mirrors.get(doc.Name)
    if m is None:
        m = _mirrors[doc.Name] = _new_mirror()
    return _sync(doc, m)


def position(doc):
    m = _mirror(doc)
    return m.get("seq", 0), m.get("moves", 0)


def committed_since(doc, at):
    seq, moves = at
    m = _mirror(doc)
    if m.get("moves", 0) != moves:
        return None
    return max(0, m.get("seq", 0) - seq)


class Count(object):
    def __init__(self, doc):
        self._mirror = _mirror(doc)
        self._made = 0
        self._gone = 0
        self._mirror["counts"].append(self)

    def committed(self):
        self._made += 1
        self._gone = 0

    def undone(self):
        if self._made:
            self._made -= 1
        else:
            self._gone += 1

    def redone(self):
        if self._gone:
            self._gone -= 1
        else:
            self._made += 1

    def steps(self):
        return min(self._made, len(self._mirror["undo"]))

    def end(self):
        if self in self._mirror["counts"]:
            self._mirror["counts"].remove(self)
        return self.steps()


def cancelled_last(doc):
    return _mirror(doc).get("last") == "abort"


def close_stray(doc):
    try:
        if not doc.HasPendingTransaction or doc.getBookedTransactionID():
            return False
        name = doc.UndoNames[0] if doc.UndoNames else "Delete"
        doc.openTransaction(name)
        doc.openTransaction(name)
        doc.commitTransaction()
    except Exception as exc:
        App.Console.PrintLog("[HD] FreeCAD's own open step in %s was not committed: %s\n"
                             % (getattr(doc, "Name", "?"), exc))
        return False
    App.Console.PrintLog("[HD] FreeCAD's own open step '%s' in %s committed before a booking\n" % (name, doc.Name))
    return not doc.HasPendingTransaction


def release(doc):
    if close_stray(doc):
        return "stray"
    try:
        booked = doc.getBookedTransactionID()
        if not booked:
            return None
        what = "step" if doc.HasPendingTransaction else "booking"
        name = doc.UndoNames[0] if what == "step" and doc.UndoNames else "-"
        doc.commitTransaction()
    except Exception as exc:
        App.Console.PrintLog("[HD] what was open in %s was not closed: %s\n" % (getattr(doc, "Name", "?"), exc))
        return None
    App.Console.PrintLog("[HD] %s: %s left open by another booking (%s, '%s') closed before HD's own step\n"
                         % (doc.Name, what, booked, name))
    return what


def _tag_text(tag):
    if tag is None:
        return "-"
    step = _steps.get(tag)
    return "%s#%s" % (step["name"] if step else "?", tag)


def stack_report(doc, depth=3):
    try:
        undo_names, redo_names = list(doc.UndoNames[:depth]), list(doc.RedoNames[:depth])
    except Exception as exc:
        undo_names = redo_names = ["? %s" % exc]
    m = _mirrors.get(getattr(doc, "Name", ""), None)
    if m is None:
        mu = mr = ["(no mirror)"]
    else:
        mu = [_tag_text(t) for t in reversed(m["undo"][-depth:])]
        mr = [_tag_text(t) for t in reversed(m["redo"][-depth:])]
    return "%s: UndoNames %s, RedoNames %s; mirror undo %s, redo %s" % (
        getattr(doc, "Name", "?"), undo_names, redo_names, mu, mr)


class _Observer(object):
    HD_COPY_SLOTS = {"slotCreatedObject": main_thread.COPY_SKIP, "slotDeletedObject": main_thread.COPY_SKIP}

    def slotCreatedDocument(self, doc):
        _mirrors[doc.Name] = _new_mirror()

    def slotBeforeCloseTransaction(self, abort):
        _closing[0] = True

    def slotCloseTransaction(self, abort):
        _closing[0] = False

    def slotBeforeRecomputeDocument(self, doc):
        _sketch_session().recomputing()

    def slotCreatedObject(self, obj):
        if _links:
            _ahead(obj, created=True)

    def slotDeletedObject(self, obj):
        if _links:
            _ahead(obj, created=False)

    def slotDeletedDocument(self, doc):
        _mirrors.pop(doc.Name, None)
        _unwatch(doc.Name)
        _let_beside_go(doc.Name)
        _sketch_session().closed(doc.Name)

    def slotOpenTransaction(self, doc, name):
        m = _mirrors.get(doc.Name)
        if m is not None:
            m["redo"] = []
            m["open"] = name
        from hybriddesign.gui import context_gui
        if not context_gui.step_opened(doc):
            _watch_the_view(doc, name)

    def slotCommitTransaction(self, doc):
        m = _mirrors.setdefault(doc.Name, _new_mirror())
        tag = _tagging["id"] if doc.Name in _tagging["docs"] else None
        m["undo"].append(tag)
        m["redo"] = []
        m["seq"] = m.get("seq", 0) + 1
        for watched in _watched.values():
            if watched[0] == doc.Name and watched[2] is None:
                watched[2] = m["seq"]
        m["last"] = "commit"
        _sync(doc, m)
        for count in m["counts"]:
            count.committed()
        if tag is None and not _routing[0]:
            _follow_view(doc)
            _sketch_session().committed(doc)

    def slotAbortTransaction(self, doc):
        _mirrors.setdefault(doc.Name, _new_mirror())["last"] = "abort"
        _unwatch(doc.Name, abort=True)
        _let_beside_go(doc.Name, abort=True)

    def slotUndoDocument(self, doc):
        m = _mirrors.setdefault(doc.Name, _new_mirror())
        tag = m["undo"].pop() if m["undo"] else None
        m["redo"].append(tag)
        m["moves"] = m.get("moves", 0) + 1
        _sync(doc, m)
        for count in m["counts"]:
            count.undone()
        _sketch_session().stepped(doc)
        if doc is App.ActiveDocument:
            status.outdated()
        if tag is not None and not _routing[0]:
            _route(doc, tag, undo=True)

    def slotRedoDocument(self, doc):
        m = _mirrors.setdefault(doc.Name, _new_mirror())
        tag = m["redo"].pop() if m["redo"] else None
        m["undo"].append(tag)
        m["moves"] = m.get("moves", 0) + 1
        _sync(doc, m)
        for count in m["counts"]:
            count.redone()
        _sketch_session().stepped(doc)
        if doc is App.ActiveDocument:
            status.outdated()
        if tag is not None and not _routing[0]:
            _route(doc, tag, undo=False)


def install():
    if _observer[0] is not None:
        return
    obs = _Observer()
    for name, doc in App.listDocuments().items():
        _mirror(doc)
    main_thread.add_app_observer(obs)
    _observer[0] = obs


def installed():
    return _observer[0] is not None


def _sketch_session():
    from hybriddesign.gui import sketch_session
    return sketch_session


def _say(text):
    App.Console.PrintWarning("[HD] %s\n" % text)
    try:
        status.show("HybridDesign: " + text, 15000)
    except Exception:
        pass


def _ahead(obj, created):
    if _routing[0] == "back" or _closing[0]:
        return
    try:
        doc = obj.Document
        entries = _links.get((doc.Name, obj.Name))
    except Exception:
        return
    if not entries:
        return
    try:
        if not doc.Transacting:
            return
    except Exception:
        return
    want = "link" if created else "target"
    for step_id, role, other, name in entries:
        step = _steps.get(step_id)
        if role != want or step is None:
            continue
        undo = step["state"] == "done"
        m = _mirror(doc)
        stack = m["undo"] if undo else m["redo"]
        if not stack or stack[-1] != step_id:
            continue
        odoc = _doc(other)
        if odoc is None or odoc is doc or odoc.Transacting:
            continue
        om = _mirror(odoc)
        ostack = om["undo"] if undo else om["redo"]
        if not ostack or ostack[-1] != step_id:
            continue
        routing, _routing[0] = _routing[0], True
        try:
            _drain(odoc, step_id, undo, inside=odoc.Name == _started[0],
                   enough=lambda: (odoc.getObject(name) is not None) == created)
        finally:
            _routing[0] = routing
        STATS["ahead"] += 1
        App.Console.PrintLog("[HD] %s of '%s': %s stepped before %s (%s#%s %s)\n"
                             % ("undo" if undo else "redo", step["name"], odoc.Name, doc.Name, doc.Name, obj.Name,
                                "comes back and links into it" if created else "goes and is linked from it"))


def stepping():
    return _routing[0]


def _all_stepped():
    from hybriddesign.gui import independent, joint_views
    independent.follow_undo()
    joint_views.redraw()


def _route(started, step_id, undo):
    step = _steps.get(step_id)
    if step is None:
        return
    others = [n for n in step["members"] if n != started.Name]
    docs, missing, blocked, ahead, held = [], [], [], [], []
    for name in others:
        doc = _doc(name)
        if doc is None:
            missing.append(name)
            continue
        m = _mirror(doc)
        stack, other_stack = (m["undo"], m["redo"]) if undo else (m["redo"], m["undo"])
        held.extend(_with_agent(doc))
        if stack and stack[-1] == step_id:
            docs.append(doc)
        elif other_stack and other_stack[-1] == step_id:
            ahead.append(doc)
        else:
            blocked.append(doc)
    if blocked or held:
        App.Console.PrintLog("[HD] %s of '%s' (#%s) refused, started in %s; blocked: %s\n"
                             % ("undo" if undo else "redo", step["name"], step_id, started.Name,
                                ", ".join([d.Name for d in blocked] + ["%s (agent)" % s.doc_name for s in held])))
        for doc in [started] + blocked + docs + ahead:
            App.Console.PrintLog("[HD]   %s%s\n" % (stack_report(doc), " (blocked)" if doc in blocked else ""))

        _routing[0] = "back"
        try:
            (started.redo if undo else started.undo)()
            for doc in reversed(docs + ahead):
                _drain(doc, step_id, not undo)
        finally:
            _routing[0] = False
        _all_stepped()
        STATS["refused"] += 1
        if held:
            from hybriddesign.gui import agent_lock
            from hybriddesign.gui.commands import report_hint
            report_hint("%s '%s' stopped: %s" % ("Undo of" if undo else "Redo of", step["name"],
                                                 agent_lock.message(held[0])))
            return
        _say("%s '%s' stopped: %s changed after it. %s there first, then try again"
             % ("Undo of" if undo else "Redo of", step["name"], ", ".join(d.Label for d in blocked),
                "Undo the later steps" if undo else "Redo is gone because of the change made"))
        return
    _routing[0], _started[0] = True, started.Name
    try:
        for doc in docs + ahead:
            _drain(doc, step_id, undo)
        _drain(started, step_id, undo, inside=True)
    finally:
        _routing[0], _started[0] = False, None
    _all_stepped()
    step["state"] = "undone" if undo else "done"
    STATS["undone" if undo else "redone"] += 1
    STATS["last"] = "%s %s in %s" % ("undo" if undo else "redo", step["name"],
                                     ", ".join([d.Name for d in ahead] + [started.Name] + [d.Name for d in docs]))
    if missing:
        App.Console.PrintLog("[HD] %s: %s closed since, left as it is\n" % (step["name"], ", ".join(missing)))
    _after(ahead + [started] + docs)


def _with_agent(doc):
    from hybriddesign.gui import agent_lock
    s = agent_lock.session_of(doc)
    return [] if s is None or s.editing or getattr(s, "restoring", False) else [s]


def _step(doc, undo, inside=False):
    if inside:
        (doc.undo if undo else doc.redo)()
        return
    try:
        import FreeCADGui as Gui
        gdoc = Gui.getDocument(doc.Name)
        views = gdoc.mdiViewsOfType("Gui::View3DInventor") if gdoc is not None else []
        if views:
            views[0].sendMessage("Undo" if undo else "Redo")
            return
    except Exception as exc:
        App.Console.PrintLog("[HD] %s of %s through its view: %s\n" % ("undo" if undo else "redo", doc.Name, exc))
    (doc.undo if undo else doc.redo)()


def _drain(doc, step_id, undo, inside=False, enough=lambda: False):
    for _ in range(MAX_STEPS):
        m = _mirror(doc)
        stack = m["undo"] if undo else m["redo"]
        if not stack or stack[-1] != step_id:
            return
        before = len(stack)
        _step(doc, undo, inside)
        m = _mirror(doc)
        if len(m["undo"] if undo else m["redo"]) >= before:
            App.Console.PrintLog("[HD] %s of '%s': %s did not step: %s\n" % (
                "undo" if undo else "redo", _steps.get(step_id, {}).get("name", "?"), doc.Name, stack_report(doc)))
            return
        if enough():
            return


CONTAINER_TYPES = ("App::Link", "App::Part", "App::LinkGroup", "App::DocumentObjectGroup")


def _after(docs):
    for doc in docs:
        try:
            for obj in doc.Objects:
                if obj.TypeId in CONTAINER_TYPES and "Touched" in (obj.State or []):
                    obj.recompute()
        except Exception as exc:
            App.Console.PrintLog("[HD] after a grouped undo: %s\n" % exc)
    from hybriddesign.gui import undo_state
    undo_state.settle(docs)


def _view_document():
    try:
        import FreeCADGui as Gui
        gdoc = Gui.ActiveDocument
        return gdoc.Document if gdoc is not None else None
    except Exception:
        return None


def _follow_view(doc):
    special = _ONE_STEP.pop(doc.Name, None)
    if special is not None:
        view = _doc(special["view"])
        if view is None or view is doc:
            App.Console.PrintLog("[HD] the step of %s waited for %s, which is gone\n" % (doc.Name, special["view"]))
            _let_beside_go(doc.Name)
            return
    else:
        view = _view_document()
        if not _shows(view, doc):
            _unwatch(doc.Name)
            view = _watch_beside(doc.Name)
            if view is None:
                return
    if _watched.get(doc.Name, (view.Name,))[0] != view.Name:
        _unwatch(doc.Name)
    m = _mirrors.get(doc.Name)
    if m is None:
        _let_beside_go(doc.Name)
        return
    seq, moves = m.get("seq", 0), m.get("moves", 0)
    try:
        name = doc.UndoNames[0] if doc.UndoNames else "Edit"
    except Exception:
        name = "Edit"

    doc_name, view_name = doc.Name, view.Name
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, lambda: _tie(doc_name, view_name, seq, moves, name, special))
    except Exception:
        _tie(doc_name, view_name, seq, moves, name, special)


def _shows(view, doc):
    try:
        return view is not None and view is not doc and any(d is doc for d in view.getDependentDocuments(False))
    except Exception:
        return False


_watched = {}


def _watch_the_view(doc, name):
    view = _view_document()
    if _routing[0] or doc.Temporary or doc.Name in _watched or doc.Name in _ONE_STEP or not _shows(view, doc):
        return
    if view.HasPendingTransaction or view.getBookedTransactionID() or any(w[0] == view.Name for w in _watched.values()):
        return
    try:
        view.openTransaction(name)
        _watched[doc.Name] = [view.Name, view.getBookedTransactionID(), None]
    except Exception as exc:
        App.Console.PrintLog("[HD] %s: no step from the beginning of '%s' in %s: %s\n" % (view.Name, name, doc.Name, exc))


def _watched_view(doc_name):
    view_name, booked, _number = _watched.get(doc_name, (None, 0, None))
    view = _doc(view_name) if view_name is not None else None
    return view if view is not None and view.getBookedTransactionID() == booked else None


def _unwatch(doc_name, abort=False):
    view = _watched_view(doc_name)
    _watched.pop(doc_name, None)
    if view is not None:
        (view.abortTransaction if abort else view.commitTransaction)()


_beside = {}


def book_beside(doc, part):
    if _routing[0] or not part.HasPendingTransaction:
        return False
    booked, _across = _beside.setdefault(part.Name, ([], []))
    if not doc.getBookedTransactionID():
        doc.openTransaction(_mirror(part).get("open") or "Edit")
        booked.append((doc.Name, doc.getBookedTransactionID()))
    return True


def note_beside(link_doc, link_name, target_doc, target_name):
    if target_doc not in _beside:
        return False
    _beside[target_doc][1].append((link_doc, link_name, target_doc, target_name))
    return True


def _watch_beside(doc_name):
    booked = _beside.get(doc_name, ((), ()))[0]
    if not booked:
        _beside.pop(doc_name, None)
        return None
    name, number = booked.pop(0)
    _watched[doc_name] = [name, number, None]
    return _watched_view(doc_name)


def _let_beside_go(doc_name, abort=False):
    for name, number in _beside.pop(doc_name, ((), ()))[0]:
        doc = _doc(name)
        if doc is not None and doc.getBookedTransactionID() == number:
            (doc.abortTransaction if abort else doc.commitTransaction)()


_ONE_STEP = {}


def one_step(doc_name, view_name, before, inside, also=(), refused=None):
    _ONE_STEP[doc_name] = {"view": view_name, "before": before, "inside": inside, "also": tuple(also),
                           "refused": refused or (lambda why: None)}


def forget_one_step(doc_name):
    return _ONE_STEP.pop(doc_name, None) is not None


def _tie(doc_name, view_name, seq, moves, name, special=None):
    doc, view = _doc(doc_name), _doc(view_name)
    if doc is None or view is None:
        _unwatch(doc_name)
        _let_beside_go(doc_name)
        return
    m = _mirror(doc)
    undo = m["undo"]
    index = len(undo) - 1 - (m.get("seq", 0) - seq)
    why = None
    if m.get("moves", 0) != moves:
        why = "an undo or redo came first"
    elif index < 0 or index >= len(undo):
        why = "the step left the stack (its size), or the file was opened again since (review of f8b8337, C6)"
    elif undo[index] is not None:
        why = "the step is an operation's already (%s)" % _tag_text(undo[index])
    elif any(t is not None for t in undo[index + 1:]):
        why = "an operation's step is above it (%s)" % ", ".join(_tag_text(t) for t in undo[index + 1:] if t is not None)
    if why is not None:
        App.Console.PrintLog("[HD] '%s' committed in %s from %s's window is not tied to a step there: %s; %s\n"
                             % (name, doc_name, view_name, why, stack_report(doc)))
        _unwatch(doc_name)
        _let_beside_go(doc_name)
        if special is not None:
            special["refused"](why)
        return
    also = [d for d in (_doc(n) for n in (special["also"] if special is not None else ())) if d is not None]
    begun = _watched_view(doc_name) is view and special is None
    closed = _watched.pop(doc_name, (None, 0, None))[2]
    booked, across = _beside.pop(doc_name, ((), ()))
    step = _next[0]
    _next[0] += 1
    undo[index] = step
    for d in ([] if begun else [view]) + also:
        what = release(d)
        if what == "step" and any(d.Name == n for n, _number in booked):
            _mirror(d)["undo"][-1] = step
    beside = [d for d, number in ((_doc(n), number) for n, number in booked)
              if d is not None and d is not view and d.getBookedTransactionID() == number]
    if closed is not None:
        seen = _mirror(view)
        at = len(seen["undo"]) - 1 - (seen.get("seq", 0) - closed)
        if 0 <= at < len(seen["undo"]) and seen["undo"][at] is None:
            seen["undo"][at] = step
            if at == len(seen["undo"]) - 1 and special is None and not beside and not view.isTouched():
                part_files.in_the_step(view, doc)
                _steps[step] = {"name": name, "members": (doc_name, view_name), "state": "done", "links": tuple(across)}
                _trim_steps()
                return
    _tagging["id"], _tagging["docs"] = step, (view_name,) + tuple(d.Name for d in also + beside)
    try:
        if special is not None:
            special["before"]()
        if not begun:
            view.openTransaction(name)
        for d in also:
            d.openTransaction(name)
        if special is not None:
            special["inside"]()
        made = mark(view, name)
        part_files.in_the_step(view, doc)
        view.commitTransaction()
        for d in also + beside:
            d.commitTransaction()
    finally:
        _tagging["id"], _tagging["docs"] = None, ()
    vm = _mirror(view)
    if made and vm["undo"] and vm["undo"][-1] == step:
        members = (doc_name, view_name) + tuple(d.Name for d in also + beside
                                                if _mirror(d)["undo"] and _mirror(d)["undo"][-1] == step)
        _steps[step] = {"name": name, "members": members, "state": "done",
                        "links": tuple(x for x in across if x[0] in members)}
        _trim_steps()
    else:
        undo[index] = None
        App.Console.PrintLog("[HD] '%s' committed in %s: no step could be made in %s\n" % (name, doc_name, view_name))


def mark(view_doc, name):
    objs = [o for o in view_doc.Objects]
    if not objs:
        return False
    holder = objs[0]
    try:
        if MARK_PROP in holder.PropertiesList:
            holder.removeProperty(MARK_PROP)

        holder.addProperty("App::PropertyBool", MARK_PROP, "HybridDesign", "Undo step of a change made in other files",
                           2 | 4 | 16, True, True)
        holder.removeProperty(MARK_PROP)
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] no undo step in %s for %s: %s\n" % (view_doc.Label, name, exc))
        return False


def _claim(doc, count, step_id, name):
    m = _mirror(doc)
    undo = m["undo"]
    top = len(undo) - 1 if undo and undo[-1] == step_id else len(undo)
    claimed = []
    for i in range(max(0, top - count), top):
        old = undo[i]
        undo[i] = step_id
        claimed.append(_tag_text(old))
        if old is not None and old != step_id:
            _merge(old, step_id)
    App.Console.PrintLog("[HD] %d step(s) committed in %s while '%s' ran are its own: %s\n"
                         % (len(claimed), doc.Name, name, claimed))


def _merge(old, new):
    step, into = _steps.pop(old, None), _steps.get(new)
    if step is not None and into is not None:
        into["links"] = tuple(into.get("links", ())) + tuple(step.get("links", ()))
    for name in (step["members"] if step is not None else list(_mirrors)):
        m = _mirrors.get(name)
        if m is not None:
            m["undo"] = [new if t == old else t for t in m["undo"]]
    _index_links()


class tagging(object):
    def __init__(self, name, doc_names, links=(), during=None):
        self.name = name
        self.doc_names = tuple(doc_names)
        self.links = tuple(links)
        self.during = dict(during or {})
        self.id = None

    def __enter__(self):
        self.id = _next[0]
        _next[0] += 1
        _tagging["id"] = self.id
        _tagging["docs"] = self.doc_names
        return self.id

    def __exit__(self, *exc):
        _tagging["id"] = None
        _tagging["docs"] = ()
        for name, count in self.during.items():
            doc = _doc(name)
            if doc is not None and count > 0:
                _claim(doc, count, self.id, self.name)
        names = list(self.doc_names) + [n for n in _mirrors if n not in self.doc_names]
        members = [n for n in names if _mirrors.get(n, {}).get("undo") and _mirrors[n]["undo"][-1] == self.id]
        if len(members) >= 2 or (members and self.during):
            links = tuple(x for x in self.links if x[0] in members and x[2] in members and x[0] != x[2])
            _steps[self.id] = {"name": self.name, "members": tuple(members), "state": "done", "links": links}
            _trim_steps()
        return False


def gather(doc, at, name):
    count = committed_since(doc, at)
    undo = _mirror(doc)["undo"]
    if count and count > 1 and undo and undo[-1] is not None:
        _claim(doc, count - 1, undo[-1], name)
    return count


def join(doc, count, name, skip=0):
    m = _mirror(doc)
    top = len(m["undo"]) - skip
    wanted = set(range(max(0, top - count), top))
    old = set(m["undo"][i] for i in wanted) - {None}
    places = {}
    for doc_name, other in _mirrors.items():
        at = set(i for i, tag in enumerate(other["undo"]) if tag in old) | (wanted if other is m else set())
        if at and max(at) - min(at) + 1 != len(at):
            return False
        if at:
            places[doc_name] = at
    here = places.get(doc.Name, ())
    if len(here) < 2:
        return False
    if name is None:
        name = doc.UndoNames[len(m["undo"]) - 1 - min(here)]
    step_id = _next[0]
    _next[0] += 1
    links = tuple(x for tag in old for x in (_steps.pop(tag, None) or {}).get("links", ()))
    for doc_name, at in places.items():
        for i in at:
            _mirrors[doc_name]["undo"][i] = step_id
    members = (doc.Name,) + tuple(n for n in places if n != doc.Name)
    _steps[step_id] = {"name": name, "members": members, "state": "done", "links": links}
    _trim_steps()
    return True


def take_back_steps(doc, count):
    for _ in range(min(count, len(_mirror(doc)["undo"]))):
        _step(doc, undo=True)
    _forget_redo(doc)


def _forget_redo(doc):
    if doc.RedoCount:
        doc.openTransaction("HD")
        mark(doc, "HD")
        doc.abortTransaction()


def take_back(doc, at):
    stepped = False
    for _ in range(MAX_STEPS):
        m = _mirror(doc)
        count = m.get("seq", 0) - at[0] - (m.get("moves", 0) - at[1])
        if count <= 0 or not m["undo"]:
            break
        _step(doc, undo=True)
        stepped = True
    if stepped or _mirror(doc).get("moves", 0) > at[1]:
        _forget_redo(doc)


def step_of(doc, undo=True):
    m = _mirror(doc)
    stack = m["undo"] if undo else m["redo"]
    return _steps.get(stack[-1]) if stack else None
