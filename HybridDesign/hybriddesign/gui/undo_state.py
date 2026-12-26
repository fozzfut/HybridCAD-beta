# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""After an Undo, a Redo or a Cancel a document is what it was: the values, and what of it has to be computed."""
import itertools

import FreeCAD as App

from hybriddesign import main_thread
from hybriddesign.gui import joint_views, sketch_session

SETTLE = [True]

_documents = {}
_due = {}
_clock = itertools.count(1)
_about = [None]

_coming = set()
_drawing = {}
_open = set()
_renaming = {}
_computing = [False]
_observer = [None]
STATS = {"computed": 0, "left": 0, "settled": 0}


class _State(object):
    __slots__ = ("broken", "waiting", "read", "values", "moment")

    def __init__(self, doc, objects=()):
        self.broken, self.read, self.moment = _broken(doc), _read(doc), _of(doc).changed
        self.waiting = frozenset(o.Name for o in _marked(doc))
        self.values = dict((o.Name, _values(o)) for o in objects if o is not None)


class _Step(object):
    __slots__ = ("before", "after", "below", "made", "links", "eyes", "written", "renamed")

    def __init__(self, doc, below, before=None):
        self.before, self.after, self.below = before or _State(doc), None, below
        self.made, self.links, self.eyes, self.written, self.renamed = set(), {}, {}, set(), {}


class _Document(object):
    def __init__(self):
        self.undo, self.redo, self.open = [], [], None
        self.as_left = False
        self.as_before = False
        self.stepping = False
        self.changed = next(_clock)
        self.state = None
        self.ahead = None

    def counted(self, doc):
        for stack, count in ((self.undo, doc.UndoCount), (self.redo, doc.RedoCount)):
            if len(stack) > count:
                del stack[:len(stack) - count]
            elif len(stack) < count:
                stack[:0] = [None] * (count - len(stack))

    def change(self, doc, obj, prop=None):
        self.changed = next(_clock)
        if self.stepping or _computing[0]:
            return
        self.state = self.ahead = None
        if doc.HasPendingTransaction:
            self.stepping = doc.Transacting
            if self.open is not None and (prop is None or not _is_kept(obj, prop)):
                self.open.made.add(obj.Name)
            return
        if prop is not None and _is_value(obj, prop):
            for step in self.undo + self.redo:
                if step is not None:
                    step.before.values.pop(obj.Name, None)
                    step.after.values.pop(obj.Name, None)

        left, before = [bool(steps) and steps[-1] is not None and (obj.Name, prop) in steps[-1].written
                        for steps in (self.undo, self.redo)]
        if self.as_left and not left or self.as_before and not before:
            self.as_left, self.as_before = self.as_left and left, self.as_before and before
            App.Console.PrintLog("[HD] %s: %s changed in no step, an Undo from here on is computed\n"
                                 % (doc.Name, "%s.%s" % (obj.Name, prop) if prop else obj.Name))


class _Due(object):
    __slots__ = ("names", "marked", "changed")

    def __init__(self, names, marked, changed):
        self.names, self.marked, self.changed = names, marked, changed


def _of(doc):
    m = _documents.get(doc.Name)
    if m is None:
        m = _documents[doc.Name] = _Document()
    return m


def _broken(doc):
    return frozenset(o.Name for o in doc.Objects if not o.isValid())


def _marked(doc):
    return [o for o in doc.Objects if "Touched" in o.State] if doc.isTouched() else []


def _read(doc):
    return tuple((d.Name, _of(d).changed) for d in doc.getDependentDocuments(False) if d is not doc)


_kinds = {"App::PropertyEnumeration": True, "App::PropertyPlacementList": True, "App::PropertyVectorList": True,
          "App::PropertyBoolList": True, "App::PropertyPythonObject": False, "App::PropertyFileIncluded": False,
          "App::PropertyPersistentObject": False}


def _is_value(obj, prop):
    kind = obj.getTypeIdOfProperty(prop)
    if kind not in _kinds:
        _kinds[kind] = isinstance(getattr(obj, prop, None), (bool, int, float, str, App.Units.Quantity))
    return _kinds[kind]


def _is_kept(obj, prop):
    return obj.getTypeIdOfProperty(prop).startswith(("App::", "Part::PropertyPartShape", "Materials::"))


def _names(obj, prop):
    value = getattr(obj, prop)
    rows = value if value and isinstance(value[0], (list, tuple)) else [value] if value else []
    return [((row[0].Document.Name, row[0].Name), [str(s) for s in ((row[1],) if isinstance(row[1], str) else row[1])])
            for row in rows if row[0] is not None]


def name_elements(obj, prop, names):
    from hybriddesign.ops import joint_frames
    rows = [(App.getDocument(doc_name).getObject(name), subs) for (doc_name, name), subs in names]
    if hasattr(obj, "JointType"):
        joint_frames.point_again(obj, prop, [rows[0][0], rows[0][1]])
    else:
        single = "List" not in obj.getTypeIdOfProperty(prop)
        setattr(obj, prop, None if single else [])
        setattr(obj, prop, rows[0] if single else rows)


def _call_them(step, back):
    for (doc_name, name, prop), (before, after) in step.renamed.items():
        doc = App.listDocuments().get(doc_name)
        obj = doc.getObject(name) if doc is not None else None
        want, had = (before, after) if back else (after, before)
        if obj is None or prop not in obj.PropertiesList or _names(obj, prop) != had:
            continue
        marked, _computing[0] = "Touched" in obj.State, True
        try:
            name_elements(obj, prop, want)
            if not marked:
                obj.purgeTouched()
        except Exception as exc:
            App.Console.PrintLog("[HD] %s.%s: its elements were not named again: %s\n" % (name, prop, exc))
        finally:
            _computing[0] = False


def _drawn(obj, prop):
    value = getattr(obj, prop)
    return obj.Name, value if isinstance(value, App.Placement) else tuple(part.Content for part in value)


def _as_it_was(was, now):
    if isinstance(now[1], App.Placement):
        return was[0] == now[0] and was[1].isSame(now[1], 1e-9)
    return was == now


def _value(obj, prop):
    value = getattr(obj, prop, None)
    return value.Value if isinstance(value, App.Units.Quantity) else value


def _values(obj):
    return dict((p, _value(obj, p)) for p in obj.PropertiesList
                if p not in ("Label", "Visibility") and _is_value(obj, p) and "Output" not in obj.getTypeOfProperty(p))


def _put_back(doc, values):
    for name, was in values.items():
        obj = doc.getObject(name)
        there = set(obj.PropertiesList) if obj is not None else ()
        for _ in range(3 if obj is not None else 0):
            wrong = [p for p in was if p in there and _value(obj, p) != was[p]]
            for prop in wrong:
                locked = "ReadOnly" in obj.getPropertyStatus(prop)
                if locked:
                    obj.setPropertyStatus(prop, "-ReadOnly")
                try:
                    setattr(obj, prop, was[prop])
                except Exception:
                    pass
                if locked:
                    obj.setPropertyStatus(prop, "ReadOnly")
            if not wrong:
                break
        else:
            if obj is not None:
                App.Console.PrintLog("[HD] %s.%s after an undo: not what it was: %s\n"
                                     % (doc.Name, name, ", ".join(wrong)))


class _Observer(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP, "slotBeforeChangeObject": main_thread.COPY_SKIP,
                     "slotCreatedObject": main_thread.COPY_SKIP, "slotDeletedObject": main_thread.COPY_SKIP}

    def slotOpenTransaction(self, doc, name):
        if not doc.Temporary:
            m = _of(doc)
            sketch_session.recomputing()
            m.open, m.ahead = _Step(doc, m.as_left and not m.stepping, m.ahead), None
            _open.add(doc.Name)
            _look_at_the_view(doc)
            m.as_before = m.stepping = False
            obj = doc.getObject(_about[0][1]) if _about[0] is not None and _about[0][0] == doc.Name else None
            if obj is not None:
                self.slotBeforeChangeObject(obj, _about[0][2])

    def slotCommitTransaction(self, doc):
        _open.discard(doc.Name)
        m = _documents.get(doc.Name)
        if m is None:
            return
        step, m.open = m.open, None
        if step is not None:
            step.after = _State(doc, [doc.getObject(name) for name in step.before.values])
            step.made = step.links = step.eyes = None
        if m.undo and m.undo[-1] is not None:
            m.undo[-1].written = ()
        m.undo.append(step)
        m.redo = []
        m.as_left, m.as_before, m.stepping = step is not None, False, False
        m.counted(doc)

    def slotAbortTransaction(self, doc):
        _open.discard(doc.Name)
        m = _documents.get(doc.Name)
        if m is None:
            return
        step, m.open = m.open, None
        if step is not None:
            m.stepping = True
            _put_back(doc, step.before.values)
            _call_them(step, back=True)
        m.as_left, m.as_before, m.stepping = step is not None and step.below, False, False
        if step is not None:
            _settle(doc, step.before, _broken(doc))
            m.changed = step.before.moment

    def slotUndoDocument(self, doc):
        m = _documents.get(doc.Name)
        if m is None:
            return
        step, same = m.undo.pop() if m.undo else None, m.as_left
        m.redo.append(step)
        m.counted(doc)
        if step is not None:
            m.stepping = True
            _put_back(doc, step.before.values)
            _call_them(step, back=True)
        m.as_before = same and step is not None
        m.as_left, m.stepping = m.as_before and step.below, False
        if step is not None:
            broken = _broken(doc)
            step.after.broken = broken | frozenset(n for n in step.after.broken if doc.getObject(n) is None)
            _back(doc, step.before, broken, same)

    def slotRedoDocument(self, doc):
        m = _documents.get(doc.Name)
        if m is None:
            return
        step, same = m.redo.pop() if m.redo else None, m.as_before
        m.undo.append(step)
        m.counted(doc)
        if step is not None:
            m.stepping = True
            _put_back(doc, step.after.values)
            _call_them(step, back=False)
        m.as_left = same and step is not None
        m.as_before = m.as_left and bool(m.redo) and m.redo[-1] is not None and m.redo[-1].below
        m.stepping = False
        if step is not None:
            _back(doc, step.after, _broken(doc), same)

    def slotBeforeChangeObject(self, obj, prop):
        _about[0] = obj.Document.Name, obj.Name, prop
        _coming.add(_about[0])
        if _open - {_about[0][0]} and obj.getTypeIdOfProperty(prop).startswith("App::PropertyXLinkSub"):
            _renaming[_about[0]] = _names(obj, prop)
        m = _documents.get(obj.Document.Name)
        if m is None or m.open is None:
            _drawing.pop(prop, None)
            if m is None or not (m.as_left or m.as_before):
                return
            if obj.TypeId == "Sketcher::SketchObject" and prop in ("Constraints", "Geometry", "ExternalGeo"):
                if not (m.as_left and sketch_session.goes_with_the_step(obj)):
                    _drawing[prop] = _drawn(obj, prop)
            elif obj.getTypeIdOfProperty(prop) == "App::PropertyPlacement":
                _drawing[prop] = _drawn(obj, prop)
            return
        m.open.written.add((obj.Name, prop))
        if prop == "Visibility":
            m.open.eyes.setdefault(obj.Name, obj.Visibility)
        elif _is_value(obj, prop):
            if obj.Name not in m.open.before.values:
                m.open.before.values[obj.Name] = _values(obj)
        elif (obj.Name, prop) not in m.open.links and obj.getTypeIdOfProperty(prop).startswith("App::"):
            m.open.links[obj.Name, prop] = getattr(obj, prop, None)

    def slotChangedObject(self, obj, prop):
        _about[0] = None
        doc = obj.Document
        key = (doc.Name, obj.Name, prop)
        announced = key in _coming
        _coming.discard(key)
        if key in _renaming:
            before, now = _renaming.pop(key), _names(obj, prop)
            for m in [_documents.get(name) for name in _open if name != doc.Name] if before != now else ():
                if m is not None and m.open is not None:
                    m.open.renamed.setdefault(key, [before, now])[1] = now
            if doc.Name not in _open:
                return
        m = _documents.get(doc.Name)
        if m is None or "Touched" not in obj.State:
            return
        if m.open is None and not announced:
            return
        if "Output" in obj.getPropertyStatus(prop) or "Output" in obj.getTypeOfProperty(prop):
            if all(edge.ToProp != prop for edge in obj.InListProp):
                return
        if m.open is None and prop in _drawing and _as_it_was(_drawing.pop(prop), _drawn(obj, prop)):
            return
        m.change(doc, obj, prop)

    def slotCreatedObject(self, obj):
        doc = obj.Document
        m = _documents.get(doc.Name)
        if m is not None:
            m.change(doc, obj)

    def slotDeletedObject(self, obj):
        _about[0] = None
        self.slotCreatedObject(obj)

    def slotDeletedDocument(self, doc):
        _about[0] = None
        _open.discard(doc.Name)
        _documents.pop(doc.Name, None)
        _due.pop(doc.Name, None)
        _coming.difference_update([key for key in _coming if key[0] == doc.Name])


def made_in_step(doc):
    m = _documents.get(doc.Name)
    return set(m.open.made) if m is not None and m.open is not None else set()


def changed_in_step(doc):
    m = _documents.get(doc.Name)
    if m is None or m.open is None:
        return None if doc.HasPendingTransaction else set()
    names = made_in_step(doc)
    for name, was in m.open.before.values.items():
        obj = doc.getObject(name)
        if obj is None or _values(obj) != was:
            names.add(name)
    for (name, prop), was in m.open.links.items():
        obj = doc.getObject(name)
        if obj is None or (prop not in ("Proxy", "_GroupTouched") and getattr(obj, prop, None) != was
                           and "Output" not in obj.getTypeOfProperty(prop)):
            names.add(name)
    return names


def renamed_in_step(doc):
    m = _documents.get(doc.Name)
    return dict((key, tuple(names)) for key, names in m.open.renamed.items()) if m is not None and m.open is not None else {}


def shown_before_step(doc):
    m = _documents.get(doc.Name)
    return [name for name, shown in m.open.eyes.items() if shown] if m is not None and m.open is not None else []


def is_computed(doc, name):
    m, obj = _documents.get(doc.Name), doc.getObject(name)
    if obj is None or not obj.isValid():
        return
    obj.purgeTouched()
    if m is not None and m.as_left and m.undo and m.undo[-1] is not None:
        m.undo[-1].after.waiting = frozenset(o.Name for o in _marked(doc))


def _back(doc, state, broken, same):
    names = state.broken ^ broken
    settled = same and _settle(doc, state, broken)
    m = _of(doc)
    m.state = state if same else None
    if same:
        m.changed = state.moment
    if not names:
        _due.pop(doc.Name, None)
        return
    if not _due:
        from PySide import QtCore
        QtCore.QTimer.singleShot(0, compute)
    _due[doc.Name] = _Due(names, state.waiting if settled else names, _of(doc).changed)


def _settle(doc, state, broken):
    if not SETTLE[0] or state.read != _read(doc):
        return False
    readers = []
    for obj in _marked(doc):
        if obj.Name not in state.waiting and obj.Name not in broken and _keeps_its_result(obj):
            readers.extend(_who_must_hear(obj))
            obj.purgeTouched()
    for obj in [doc.getObject(name) for name in state.waiting] + readers:
        if obj is not None:
            obj.touch()
    STATS["settled"] += 1
    return True


def settle(docs):
    states = [(doc, _of(doc).state) for doc in docs]
    for doc, state in sorted((pair for pair in states if pair[1] is not None), key=lambda pair: len(pair[1].read)):
        moment = _of(doc).changed
        if _settle(doc, state, _broken(doc)):
            _of(doc).changed, _of(doc).state = moment, state


def _look_at_the_view(doc):
    view = App.ActiveDocument
    if view is not None and view is not doc and not view.Temporary and view.Name not in _open \
            and any(d is doc for d in view.getDependentDocuments(False)):
        _of(view).ahead = _State(view)


def _keeps_its_result(obj):
    return (any(obj.isDerivedFrom(kind) for kind in ("Part::Feature", "App::VarSet", "App::Part", "App::Link",
                                                     "Assembly::JointGroup")) or joint_views.is_joint(obj))


def _who_must_hear(obj):
    found, seen, todo = [], set(), [obj]
    while todo:
        for reader in todo.pop().InList:
            if reader in seen:
                continue
            seen.add(reader)
            if reader.Document is not obj.Document:
                found.append(reader)
            elif reader.isDerivedFrom("App::Part") or reader.isDerivedFrom("App::DocumentObjectGroup") \
                    or reader.isDerivedFrom("App::Link"):
                todo.append(reader)
            elif not _keeps_its_result(reader):
                found.append(reader)
    return found


def compute():
    due = dict(_due)
    _due.clear()
    for doc_name, what in due.items():
        doc = App.listDocuments().get(doc_name)
        if doc is None:
            continue
        settled = what.changed == _of(doc).changed
        todo = left = [o for o in doc.Objects if o.Name in what.names]
        _computing[0] = True
        try:
            while left:
                for o in left:
                    try:
                        o.recompute()
                    except Exception as exc:
                        App.Console.PrintLog("[HD] %s after the undo: %s\n" % (o.Name, exc))
                still = [o for o in left if not o.isValid()]
                STATS["computed"] += len(left) - len(still)
                if len(still) == len(left):
                    STATS["left"] += len(still)
                    break
                left = still
        finally:
            _computing[0] = False
        for o in todo:
            if settled and o.isValid() and o.Name not in what.marked:
                o.purgeTouched()
        App.Console.PrintLog("[HD] %s: computed again after an undo or redo: %s\n"
                             % (doc_name, ", ".join(sorted(what.names))))


def install():
    if _observer[0] is None:
        obs = _Observer()
        main_thread.add_app_observer(obs)
        _observer[0] = obs


def uninstall():
    obs, _observer[0] = _observer[0], None
    if obs is not None:
        main_thread.remove_app_observer(obs)
        for kept in (_documents, _due, _open, _renaming):
            kept.clear()
