# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""GUI-side context: active assembly / component / body of the active view, with dead-object guards."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import HDError
from hybriddesign.ops import context


def _alive(obj):
    if obj is None:
        return None
    try:
        obj.Name
        return obj
    except ReferenceError:
        return None


def _view(doc):
    try:
        gdoc = Gui.getDocument(doc.Name)
        return gdoc.ActiveView if gdoc else None
    except Exception:
        return None


def current(doc=None):
    doc = doc or App.ActiveDocument
    if doc is None:
        return None
    view = _view(doc)
    asm = comp = body = None
    if view is not None:
        try:
            asm = _alive(view.getActiveObject("assembly"))
            asm = asm if asm is None or context.is_container(asm) else None
            comp = _alive(view.getActiveObject("part"))
            comp = comp if comp is None or context.is_container(comp) else None
            body = _alive(view.getActiveObject("pdbody"))
            if body is None:
                from hybriddesign.gui import tree_fold
                tree_fold.hd_set_active(doc.Name, view, "pdbody", None)
            elif not context.is_body(body):
                body = None
        except Exception:
            pass
    if comp is None and asm is not None:
        comp = asm
    return {"doc": doc, "assembly": asm, "component": comp, "body": body}


GUARD = {"fired": 0, "last": None}


def _front_window_document():
    try:
        view = Gui.getMainWindow().getActiveWindow()
    except Exception:
        return None
    if view is None:
        return None
    for name, d in App.listDocuments().items():
        try:
            gdoc = Gui.getDocument(name)
            if gdoc is not None and gdoc.ActiveView is view:
                return d
        except Exception:
            continue
    return None


def front_document():
    doc = App.ActiveDocument
    if doc is None or _view(doc) is not None:
        return None
    front = _front_window_document()
    if front is None or front is doc or _view(front) is None:
        return None
    try:
        App.setActiveDocument(front.Name)
    except Exception as exc:
        App.Console.PrintLog("[HD] the document of the window in front (%s) was not made active: %s\n"
                             % (front.Label, exc))
        return None
    GUARD["fired"] += 1
    GUARD["last"] = (doc.Name, front.Name)
    App.Console.PrintLog("[HD] guard: the active document %s had no window; the command works in %s, the document of "
                         "the window in front\n" % (doc.Label, front.Label))
    return front


def ensure_document():
    front_document()
    doc = App.ActiveDocument
    if doc is not None and _view(doc) is None:
        App.Console.PrintLog("[HD] guard: the active document %s has no window and no window is in front: a new "
                             "document\n" % doc.Label)
        GUARD["fired"] += 1
        GUARD["last"] = (doc.Name, None)
        doc = None
    if doc is None:
        doc = App.newDocument("Design")
        try:
            Gui.ActiveDocument.ActiveView.viewDefaultOrientation()
            Gui.SendMsgToActiveView("ViewFit")
        except Exception:
            pass
    return doc


def ensure_body(doc):
    ctx = current(doc)
    if ctx and ctx["body"] is not None and context.is_body(ctx["body"]) and ctx["body"].Document is doc:
        return ctx["body"]
    body = context.ensure_body(doc)
    return body


def _touched(doc):
    try:
        return bool(doc.isTouched())
    except Exception:
        return True


def recompute_viewer(doc):
    try:
        active = App.ActiveDocument
        if active is None or active is doc:
            return
        if all(d is not doc for d in active.getDependentDocuments(False)):
            return
        if _touched(active):
            active.recompute()
    except Exception as exc:
        App.Console.PrintLog("[HD] the assembly was not recomputed after its part: %s\n" % exc)


_OPEN = []


def running():
    _OPEN[:] = [t for t in _OPEN if t.open]
    return _OPEN[-1] if _OPEN else None


def step_opened(doc):
    tx = running()
    if tx is not None and tx.view_doc is not None and any(doc is d for d in tx.documents()):
        tx.book_view()
    return tx is not None


def book(doc, part=None):
    from hybriddesign.gui import xundo
    if doc is None:
        return False
    tx = running()
    if tx is None:
        return part is not None and xundo.book_beside(doc, part)
    tx.include(doc)
    return True


def note(link, target):
    from hybriddesign.gui import xundo
    if link is None or target is None:
        return False
    tx, ends = running(), (link.Document.Name, link.Name, target.Document.Name, target.Name)
    if tx is None:
        return xundo.note_beside(*ends)
    tx.links.append(ends)
    return True


def _install_book():
    from hybriddesign.ops import solids
    solids.BOOK[0] = book
    solids.NOTE[0] = note


_install_book()


BREAKING_ALLOWED = ("HD Delete", "HD Remove", "HD Roll History")


class Transaction:
    def __init__(self, doc, name, view_doc=None):
        self.doc = doc
        self.name = name
        if view_doc is None:
            view_doc = self._viewing(doc)
        self.view_doc = view_doc if (view_doc is not None and view_doc is not doc) else None
        self.open = False
        self.others = []
        self.watched = None
        self.forgotten = set()
        self.links = []
        self.occurrence = None
        self.moved = None
        self.failed = None
        self.occurrence_copies = None
        self._born = {}
        self._modified = {}
        self._ids = {}
        self._at = {}
        self.unrecorded = None
        self._suspended = set()
        self._snapshot(doc)

        self.watch = None
        self.allow_breaking = name in BREAKING_ALLOWED

    def _snapshot(self, doc):
        if doc is None:
            return
        try:
            self._born[doc.Name] = set(o.Name for o in doc.Objects)
            gdoc = Gui.getDocument(doc.Name)
            self._modified.setdefault(doc.Name, bool(gdoc.Modified) if gdoc is not None else None)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: the state of a booked document was not read: %s\n" % (self.name, exc))

    def inherit(self, other):
        for name, flag in getattr(other, "_modified", {}).items():
            self._modified[name] = flag
        if self.occurrence is None:
            self.occurrence = getattr(other, "occurrence", None)

    def born(self, doc):
        try:
            return self._born.get(doc.Name)
        except ReferenceError:
            return None

    def modified_at_begin(self, doc):
        try:
            return self._modified.get(doc.Name)
        except ReferenceError:
            return None

    @staticmethod
    def _viewing(doc):
        try:
            active = App.ActiveDocument
            if active is None or doc is None or active is doc:
                return None
            if any(d is doc for d in active.getDependentDocuments(False)):
                return active
        except Exception:
            pass
        return None

    def _open(self, doc, fresh=False):
        from hybriddesign.gui import agent_lock, xundo
        agent_lock.refuse_change(doc)
        xundo.close_stray(doc)
        doc.openTransaction(self.name)
        self._ids[doc.Name] = doc.getBookedTransactionID()
        if fresh or doc.Name not in self._at:
            self._at[doc.Name] = xundo.position(doc)

    def rebook(self, docs=None):
        if not self.open:
            return []
        again = []
        for d in (self.documents() if docs is None else docs):
            try:
                if self._forgotten(d) or d.Name in self._suspended or self._keeps_no_record(d) or \
                        d.getBookedTransactionID() == self._ids.get(d.Name):
                    continue
                App.Console.PrintLog("[HD] %s: %s was booked by something else while the operation ran (now %s, "
                                     "its own %s): booked again\n"
                                     % (self.name, d.Name, d.getBookedTransactionID(), self._ids.get(d.Name)))
                self._open(d)
                again.append(d.Name)
            except ReferenceError:
                continue
            except HDError:
                raise
            except Exception as exc:
                App.Console.PrintLog("[HD] %s: the booking of %s was not checked: %s\n"
                                     % (self.name, getattr(d, "Name", "?"), exc))
        return again

    def _during(self):
        from hybriddesign.gui import xundo
        out = {}
        for d in self.documents():
            try:
                at = self._at.get(d.Name)
                if at is None:
                    continue
                count = xundo.committed_since(d, at)
                if count is None:
                    App.Console.PrintLog("[HD] %s: %s was undone or redone in while it ran: the steps committed there "
                                         "meanwhile stay their own\n" % (self.name, d.Name))
                elif count:
                    out[d.Name] = count
            except ReferenceError:
                continue
        return out

    def begin(self):
        self._snapshot(self.doc)
        self._open(self.doc)
        self.open = True
        if App.GuiUp and self.watch is None:
            from hybriddesign.ops import breakage
            self.watch = breakage.watch(self.name)
        _OPEN[:] = [t for t in _OPEN if t.open and t is not self] + [self]
        return self

    def at_ok(self):
        from hybriddesign.gui import agent_lock, xundo
        agent_lock.refuse_change(self.doc)
        xundo.release(self.doc)
        return self

    def documents(self):
        alive = []
        for d in [self.doc] + list(self.others):
            try:
                if d.Name not in self.forgotten:
                    alive.append(d)
            except Exception:
                continue
        return alive

    def forget(self, doc_name):
        self.forgotten.add(doc_name)

    def _forgotten(self, doc):
        try:
            return doc.Name in self.forgotten
        except Exception:
            return True

    def include(self, doc):
        if doc is None or not self.open:
            return
        if doc is self.doc or any(doc is d for d in self.others):
            self.rebook([doc])
            return
        self._snapshot(doc)
        if doc is not self.watched:
            self._open(doc)
        self.others.append(doc)

    def book_view(self):
        view = self.view_doc
        if not self.open or view is None or view is self.watched or self._forgotten(view) \
                or any(view is d for d in self.documents()):
            return
        try:
            self._open(view)
            self.watched = view
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: no step in %s from its beginning: %s\n" % (self.name, view.Name, exc))

    def _unwatch(self):
        view, self.watched = self.watched, None
        if view is None or self._forgotten(view) or any(view is d for d in self.documents()):
            return
        try:
            view.abortTransaction()
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: the step of the view was not taken back: %s\n" % (self.name, exc))

    def retarget(self, doc, view_doc):
        if doc is None or doc is self.doc:
            return
        if self.open:
            try:
                if not self.doc.HasPendingTransaction:
                    self.doc.commitTransaction()
            except Exception:
                pass
        try:
            self._ids.pop(self.doc.Name, None)
            self._at.pop(self.doc.Name, None)
        except ReferenceError:
            pass
        self.doc = doc
        self.view_doc = view_doc if view_doc is not doc else None
        self.others = [d for d in self.others if d is not doc]
        if self.open:
            self._snapshot(doc)
            self._open(doc)

    def work_in(self, copy, view, said):
        self.others = [self.doc] + [d for d in self.others if d is not copy]
        self.doc, self.view_doc = copy, view
        self.unrecorded = (copy, copy.UndoMode, said)
        copy.UndoMode = 0
        self._snapshot(copy)

    def _keeps_no_record(self, doc):
        return self.unrecorded is not None and self.unrecorded[0] is doc

    def _record_again(self, done):
        if self.unrecorded is None:
            return
        (copy, mode, said), self.unrecorded = self.unrecorded, None
        try:
            copy.UndoMode = mode
        except ReferenceError:
            return
        if done:
            from hybriddesign.gui import occurrence_only
            occurrence_only._say(said)

    def start_over(self):
        for d in self.documents() if self.open else ():
            if d.HasPendingTransaction:
                d.abortTransaction()
                self._open(d)
        self._unwatch()

    def suspend(self):
        names = [d.Name for d in self.documents()]
        unbooked = []
        for d in self.documents():
            try:
                if not d.HasPendingTransaction:
                    d.commitTransaction()
                    unbooked.append(d.Name)
            except Exception:
                continue
        if self.watched is not None and unbooked and not self.watched.HasPendingTransaction:
            self._unwatch()
        self._suspended.update(unbooked)
        return names, unbooked

    def resume(self, suspended):
        names, unbooked = suspended
        self._suspended.difference_update(unbooked)
        docs = [App.getDocument(n) for n in names if n in App.listDocuments()]
        if docs:
            self.doc, self.others = docs[0], docs[1:]
        for name in unbooked:
            try:
                self._open(App.getDocument(name), fresh=True)
            except Exception:
                continue

    def _close_application_transaction(self, abort):
        try:
            active = App.getActiveTransaction()
            if active and active[0] == self.name:
                App.closeActiveTransaction(abort)
        except Exception as exc:
            App.Console.PrintLog("[HD] could not close the transaction %s: %s\n" % (self.name, exc))

    def _compute(self, docs):
        for d in docs:
            try:
                if _touched(d):
                    d.recompute()
            except Exception as exc:
                App.Console.PrintLog("[HD] %s: %s was not computed: %s\n" % (self.name, d.Name, exc))

    def _commit_group(self, during=None, compute=False, viewer=True):
        from hybriddesign.gui import xundo
        during = during or {}
        docs = self.documents()
        changed = []
        for d in docs:
            try:
                if d.HasPendingTransaction or during.get(d.Name):
                    changed.append(d)
            except Exception:
                continue
        view = self.view_doc
        if view is not None and self._forgotten(view):
            view = None
        group = list(changed)
        if changed and view is not None and not any(view is d for d in changed):
            if not any(view is d for d in docs):
                if view is not self.watched or view.getBookedTransactionID() != self._ids.get(view.Name):
                    self._open(view)
                docs.append(view)
            if xundo.mark(view, self.name):
                group.append(view)
        else:
            self._unwatch()
        self.watched = None
        if compute:
            self._compute([d for d in group if viewer or d is not view])
        if len(group) >= 2 or during:
            with xundo.tagging(self.name, [d.Name for d in group], links=self.links, during=during):
                for d in docs:
                    d.commitTransaction()
        else:
            for d in docs:
                d.commitTransaction()

    def _only_this_place(self):
        from hybriddesign.gui import independent, occurrence_only
        try:
            occurrence_only.carry(self)
            return True
        except Exception as exc:
            if not isinstance(exc, HDError):
                import traceback
                App.Console.PrintLog("[HD] %s: the move to this place's own file failed:\n%s\n"
                                     % (self.name, traceback.format_exc()))
            reason = exc.message if isinstance(exc, HDError) else "%s: %s" % (type(exc).__name__, exc)
        root, prefix, body = self.occurrence
        label = body.Label if occurrence_only._alive(body) else getattr(self.doc, "Label", "?")
        where = prefix.rstrip(".") or getattr(root, "Label", "?")
        copies = list(self.occurrence_copies or [])
        self.occurrence_copies = None
        self.abort()
        for copy in copies:
            try:
                if copy.Name in App.listDocuments():
                    independent.drop(copy)
            except ReferenceError:
                continue
        occurrence_only.STATS["taken_back"] += 1
        self.failed = ("%s was taken back: %s could not get a file of its own at %s (%s); nothing was changed"
                       % (self.name.replace("HD ", "", 1), label, where, reason))
        App.Console.PrintError("[HD] %s\n" % self.failed)
        try:
            from hybriddesign.gui import status
            status.show("HybridDesign: " + self.failed, 15000)
        except Exception as exc:
            App.Console.PrintLog("[HD] the status bar did not take it: %s\n" % exc)
        return False

    def _booked(self):
        docs = list(self.documents())
        try:
            if self.view_doc is not None and not self._forgotten(self.view_doc) and all(self.view_doc is not d
                                                                                       for d in docs):
                docs.append(self.view_doc)
        except Exception:
            pass
        return docs

    def _nothing_broken(self, documents):
        watch = self.watch
        if watch is None or self.allow_breaking:
            return True
        try:
            bad = watch.newly_broken(documents)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: what it broke was not read: %s\n" % (self.name, exc))
            return True
        if not bad:
            return True
        from hybriddesign.ops import breakage, face_follow
        why = {}
        try:
            _found, missing = face_follow.follow_all(bad)
            why = dict(((a.feature.Document.Name, a.feature.Name), a) for a in missing)
            bad = watch.newly_broken(documents)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: the lost faces were not looked for: %s\n" % (self.name, exc))
        if not bad:
            return True
        message, hint = breakage.verdict(bad)
        answer = why.get((bad[0].Document.Name, bad[0].Name))
        if answer is not None and answer.searched:
            message, hint = "after it %s" % answer.sentence(), answer.hint()
        watch.disarm()
        self.abort()
        self.failed = "%s was taken back: %s; nothing was changed" % (self.name.replace("HD ", "", 1), message)
        App.Console.PrintError("[HD] %s (%s)\n" % (self.failed, hint))
        try:
            from hybriddesign.gui import status
            status.show("HybridDesign: " + self.failed, 15000)
        except Exception as exc:
            App.Console.PrintLog("[HD] the status bar did not take it: %s\n" % exc)
        return False

    def _compute_what_failed(self):
        try:
            left = [] if self.watch is None else self.watch.newly_broken()
            docs = []
            for obj in left:
                d = obj.Document
                if not d.Temporary and all(d is not x for x in docs):
                    docs.append(d)
            for d in docs:
                d.recompute()
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: after taking it back the design was not recomputed: %s\n" % (self.name, exc))

    def commit(self, recompute=True, viewer=True):
        if self.open:
            from hybriddesign.gui import occurrence_only
            from hybriddesign.ops import solids
            self.rebook()
            for d in self.documents():
                solids.settle_new(d)
            occurrence_only.LAST["old"] = occurrence_only.LAST["copy"] = None
            if self.occurrence is not None:
                if not self._nothing_broken(self.documents()):
                    return False
                if not self._only_this_place():
                    if self.watch is not None:
                        self.watch.disarm()
                    return False
            if not self._nothing_broken(self._booked()):
                return False
        if self.watch is not None:
            self.watch.disarm()
        if self.open:
            try:
                during = self._during()
                if self.others or self.view_doc is not None or self.forgotten or during:
                    self._commit_group(during, recompute, viewer)
                else:
                    if recompute and self.doc.HasPendingTransaction:
                        self._compute([self.doc])
                    self.doc.commitTransaction()
            except ReferenceError:
                self.open = False
                return True
            self.open = False
            self._close_application_transaction(False)
            self._record_again(True)
        if not recompute:
            return True
        done = []
        for d in self.documents():
            try:
                if _touched(d):
                    d.recompute()
                done.append(d)
            except Exception:
                pass
        if self._forgotten(self.doc):
            return True
        if viewer and all(d is not App.ActiveDocument for d in done):
            recompute_viewer(self.doc)

        try:
            from hybriddesign.gui import health
            health.after_operation(self.doc)
        except Exception as exc:
            App.Console.PrintLog("[HD] health check not scheduled: %s\n" % exc)
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, self._say_no_effect)
        return True

    def _say_no_effect(self):
        from hybriddesign.gui import status
        from hybriddesign.ops import effect
        try:
            for doc in self.documents():
                before = self.born(doc)
                for obj in effect.without_effect(doc, before) if before is not None else ():
                    text = effect.sentence(obj)
                    App.Console.PrintLog("[HD] %s\n" % text)
                    status.show("HybridDesign: " + text, 15000)
        except (ReferenceError, RuntimeError) as exc:
            App.Console.PrintLog("[HD] %s: its effect was not read: %s\n" % (self.name, exc))

    def abort(self):
        if self.watch is not None:
            self.watch.disarm()
        if self.open:
            for d in reversed(self.others):
                if self._forgotten(d):
                    continue
                try:
                    d.abortTransaction()
                except Exception:
                    pass
            self._unwatch()
            try:
                if not self._forgotten(self.doc):
                    self.doc.abortTransaction()
            except ReferenceError:
                self.open = False
                return
            self.open = False
            self._close_application_transaction(True)
            self._record_again(False)
            self._compute_what_failed()
            self.watch = None

            try:
                from hybriddesign.gui import independent
                if independent.pending():
                    independent.sweep()
            except Exception as exc:
                App.Console.PrintLog("[HD] copies after an abort: %s\n" % exc)

        if not self._forgotten(self.doc):
            current(self.doc)
