# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""An edit of a sketch and the model built on it stay together: at Finish, at Cancel, at Ctrl+Z and at Ctrl+Y."""
import FreeCAD as App

from hybriddesign import kernel_gate, log
from hybriddesign.gui import xundo
from hybriddesign.ops import sketch as sketch_ops

CANCEL = "Cancel sketch editing"
CREATE = "HD Create Sketch"
REBUILD = "Sketch recompute"
AUTO = "Add Auto-Constraints"
AFTER = "Sketch solved"
WAIT_MS = 100

_creating = [0]
_edits = {}
_stepped = set()
_loose = {}
_opening = [None]
_just = {}
STATS = {"taken_back": 0, "removed": 0, "empty": 0, "joined": 0, "followed": 0, "unmarked": 0}


class creating(object):
    def __enter__(self):
        _creating[0] += 1

    def __exit__(self, *exc):
        _creating[0] -= 1
        return False


class _Built(object):
    def __init__(self, sketch):
        self.sketch, self.shape = sketch, sketch.Shape
        self.on_it = [(o, o.Shape) for o in _built_on(sketch) if hasattr(o, "Shape")]

    def behind(self):
        now = _shape(self.sketch)
        return now is not None and not now.isSame(self.shape) and any(not self.changed(o, was) for o, was in self.on_it)

    def rebuilt(self):
        return any(self.changed(o, was) for o, was in self.on_it)

    @staticmethod
    def changed(obj, was):
        now = _shape(obj)
        return now is None or not now.isSame(was)


def _shape(obj):
    try:
        return obj.Shape
    except ReferenceError:
        return None


class _Edit(object):
    def __init__(self, sketch):
        self.new = bool(_creating[0])
        self.count = xundo.Count(sketch.Document)
        self.built = _Built(sketch)
        self.read = _values_read(sketch)
        self.clean = "Touched" not in sketch.State or _opening[0] == _key(sketch)

    def unmark(self, sketch):
        if (self.clean and "Touched" in sketch.State and sketch.Shape.isSame(self.built.shape)
                and _values_read(sketch) == self.read and sketch_ops.shows_what_it_holds(sketch)):
            undo_state().is_computed(sketch.Document, sketch.Name)
            STATS["unmarked"] += 1


def _values_read(sketch):
    if all(edge.FromProp != "ExpressionEngine" for edge in sketch.InListProp):
        return None
    return [(c.Name, c.Value) for c in sketch.Constraints]


def undo_state():
    from hybriddesign.gui import undo_state as module
    return module


def opening(sketch):
    _opening[0] = None if "Touched" in sketch.State else _key(sketch)


def _later(work, ms=0):
    from PySide import QtCore
    QtCore.QTimer.singleShot(ms, work)


def _key(sketch):
    return sketch.Document.Name, sketch.Name


def begun(sketch, again=False):
    key = _key(sketch)
    edit = _edits.get(key)
    if edit is None or not again:
        if edit is not None:
            edit.count.end()
        edit = _edits[key] = _Edit(sketch)
    edit.unmark(sketch)


def ended(sketch):
    key = _key(sketch)
    edit = _edits.pop(key, None)
    if edit is None:
        return
    doc = sketch.Document
    steps, at = edit.count.end(), xundo.position(doc)
    if steps:
        last = (doc.UndoNames or [""])[0]
        _later(lambda: _closed(key, edit, steps, at, last))


def _closed(key, edit, steps, at, last):
    doc = App.listDocuments().get(key[0])
    sketch = doc.getObject(key[1]) if doc is not None else None
    since = xundo.committed_since(doc, at) if sketch is not None else None
    if since is None:
        return
    try:
        if last == CANCEL:
            if since or doc.HasPendingTransaction:
                return
            _cancelled(doc, sketch, edit, steps)
        elif steps > 1 and _built_on(sketch):
            _join(doc, steps, "Edit %s" % sketch.Label, since)
        elif steps > 1 and last == REBUILD:
            _join(doc, 2, None, since)
    except Exception as exc:
        App.Console.PrintWarning("[HD] The steps of %s's edit stay as FreeCAD made them: %s\n" % (key[1], exc))


def _place(doc):
    from hybriddesign.gui import independent
    entry = independent.pending().get(doc.Name)
    view = App.listDocuments().get(entry.assembly) if entry is not None else None
    if view is None or entry.committed:
        return None
    links = [o for d in App.listDocuments().values() for o in d.Objects if o.TypeId == "App::Link"
             and getattr(independent._linked(o)[0], "Document", None) is doc]
    source = next((d for d in App.listDocuments().values() if d.FileName and _same_file(d.FileName, entry.source)), None)
    target = source.getObject(independent._linked(links[0])[0].Name) if source is not None and len(links) == 1 else None
    return (view, links[0], target) if target is not None else None


def _same_file(a, b):
    import os
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _place_given_back(doc, sketch, steps):
    from hybriddesign.gui import independent
    found = _place(doc) if doc.UndoCount == steps else None
    if found is None:
        return False
    view, link, target = found
    if steps == 1:
        names = list(view.UndoNames[:2])
        count = names.index(CREATE) + 1 if CREATE in names and (names[0] == CREATE or names[0] == CANCEL) else 0
        if not count:
            return False
        xundo.take_back_steps(view, count)
        if independent._linked(link)[0] is target:
            independent.sweep()
            independent.drop(doc)
        STATS["taken_back"] += 1
        return True
    owner = link.Document
    with xundo.tagging(CANCEL, [doc.Name, owner.Name], during={doc.Name: 1}):
        doc.openTransaction(CANCEL)
        doc.removeObject(sketch.Name)
        doc.commitTransaction()
        owner.openTransaction(CANCEL)
        independent._relink(link, target)
        link.recompute()
        owner.commitTransaction()
    independent.sweep()
    STATS["removed"] += 1
    return True


def _cancelled(doc, sketch, edit, steps):
    if edit.new and _place_given_back(doc, sketch, steps):
        return
    if steps == 1:
        xundo.take_back_steps(doc, 2 if edit.new else 1)
        STATS["taken_back" if edit.new else "empty"] += 1
        if not edit.new:
            edit.unmark(sketch)
    elif edit.new:
        _remove(doc, sketch)
    else:
        if steps > 2 and _built_on(sketch):
            _join(doc, steps - 1, "Edit %s" % sketch.Label, 1)
        if edit.built.rebuilt():
            _rebuild(doc, [sketch])


def _remove(doc, sketch):
    with xundo.tagging(CANCEL, [doc.Name], during={doc.Name: 1}):
        doc.openTransaction(CANCEL)
        doc.removeObject(sketch.Name)
        doc.commitTransaction()
    STATS["removed"] += 1


def _join(doc, count, name, skip=0):
    if xundo.join(doc, count, name, skip):
        STATS["joined"] += 1


def _built_on(sketch):
    from hybriddesign.ops import delete
    return delete.dependents([sketch])


def committed(doc):
    name = doc.Name
    if all(key[0] != name for key in _edits):
        return
    step = (doc.UndoNames or [""])[0]
    if step in (AUTO, AFTER):
        at = xundo.position(doc)
        _later(lambda: _with_its_curve(name, at))
    if step not in (AFTER, CANCEL, REBUILD) and name not in _just:
        _just[name] = None
        _later(lambda: _event_over(name))


def _with_its_curve(name, at):
    doc = App.listDocuments().get(name)
    edit = next((e for key, e in _edits.items() if key[0] == name), None)
    above = xundo.committed_since(doc, at) if doc is not None else None
    if edit is not None and above is not None and edit.count.steps() > above + 1:
        _join(doc, 2, None, above)


def goes_with_the_step(sketch):
    doc = sketch.Document
    if (doc.Name not in _just or _key(sketch) not in _edits or not sketch.RedundantConstraints
            or doc.HasPendingTransaction or doc.getBookedTransactionID()):
        return False
    doc.openTransaction(AFTER)
    _just[doc.Name] = doc.getBookedTransactionID()
    return True


def _event_over(name):
    booked, doc = _just.pop(name, None), App.listDocuments().get(name)
    if booked and doc is not None and doc.getBookedTransactionID() == booked:
        doc.commitTransaction()


def recomputing():
    for key, edit in _edits.items():
        doc = App.listDocuments().get(key[0])
        sketch = doc.getObject(key[1]) if doc is not None else None
        if sketch is not None:
            edit.unmark(sketch)


def stepped(doc):
    if not App.GuiUp:
        return
    first = not _stepped
    _stepped.add(doc.Name)
    if first:
        _later(_look)


def closed(name):
    _just.pop(name, None)
    _loose.pop(name, None)
    _stepped.discard(name)
    for key in [k for k in _edits if k[0] == name]:
        del _edits[key]


def _look():
    names = [n for n in _stepped if n in App.listDocuments()]
    _stepped.clear()
    if names and (kernel_gate.busy() or xundo.stepping() or any(_at_work(App.getDocument(n)) for n in names)):
        _stepped.update(names)
        _later(_look, WAIT_MS)
        return
    for name in names:
        doc = App.getDocument(name)
        try:
            follow(doc)
        except Exception as exc:
            App.Console.PrintWarning("[HD] %s: its sketches were not looked at after the Undo: %s\n" % (doc.Label, exc))


def _at_work(doc):
    return doc.HasPendingTransaction or doc.Transacting or doc.Restoring


def _in_edit(sketch):
    import FreeCADGui as Gui
    from hybriddesign.gui.provider_object import provider_object
    holder = Gui.editDocument()
    provider = holder.getInEdit() if holder is not None else None
    return provider is not None and provider_object(provider) is sketch


def follow(doc):
    behind = [built.sketch for built in _loose.get(doc.Name, ()) if built.behind()]
    for sketch in doc.findObjects("Sketcher::SketchObject"):
        if "Touched" not in sketch.State:
            continue
        edit = _edits.get(_key(sketch))
        if edit is not None:
            edit.unmark(sketch)
        elif sketch not in behind and not _in_edit(sketch) and not sketch_ops.shows_what_it_holds(sketch):
            behind.append(sketch)
    if behind:
        _rebuild(doc, behind)
        STATS["followed"] += 1
        log("%s: rebuilt from what the Undo left in it" % ", ".join(s.Label for s in behind))
    return behind


def _rebuild(doc, sketches):
    if any(_built_on(sketch) for sketch in sketches):
        for sketch in sketches:
            sketch.touch()
        doc.recompute()
        from hybriddesign.gui import context_gui
        context_gui.recompute_viewer(doc)
        _loose[doc.Name] = ([built for built in _loose.get(doc.Name, ()) if built.sketch not in sketches]
                            + [_Built(sketch) for sketch in sketches])
    else:
        for sketch in sketches:
            sketch.recompute()
            sketch.purgeTouched()
