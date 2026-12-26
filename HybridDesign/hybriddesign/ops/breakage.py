# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What an HD operation broke: features that computed before it and do not after it, found before its step is kept."""
import FreeCAD as App

from hybriddesign.ops import broken


_ACTIVE = []


def _key(obj):
    try:
        return (obj.Document.Name, obj.Name)
    except Exception:
        return None


def _shape_feature(obj):
    try:
        return obj.isDerivedFrom("Part::Feature")
    except Exception:
        return False


class Watch(object):
    def __init__(self, name=""):
        self.name = name
        self.seen = set()
        self.before = {}
        self.made = set()

    def arm(self):
        if all(w is not self for w in _ACTIVE):
            _ACTIVE.append(self)
        return self

    def disarm(self):
        while self in _ACTIVE:
            _ACTIVE.remove(self)

    def _note(self, obj):
        k = _key(obj)
        if k is None or k in self.before:
            return
        self.before[k] = broken.is_broken(obj)

    def changed(self, obj):
        k = _key(obj)
        if k is None or k in self.seen:
            return
        self.seen.add(k)
        self._note(obj)
        try:
            readers = obj.InList
        except Exception:
            return
        for r in readers:
            self._note(r)

    def created(self, obj):
        k = _key(obj)
        if k is not None:
            self.made.add(k)

    def settled(self):
        for k in self.made:
            self.before.pop(k, None)
            self.seen.discard(k)
        self.made.clear()

    def newly_broken(self, documents=None):
        names = None if documents is None else set(d.Name for d in documents)
        out = []
        for (doc_name, name), was in self.before.items():
            if was or (doc_name, name) in self.made:
                continue
            if names is not None and doc_name not in names:
                continue
            doc = App.listDocuments().get(doc_name)
            obj = doc.getObject(name) if doc is not None else None
            if obj is None or not _shape_feature(obj):
                continue
            if broken.is_broken(obj):
                out.append(obj)
        return broken.roots(out)


class _Observer(object):
    def __init__(self):
        from hybriddesign import main_thread

        self.HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP, "slotCreatedObject": main_thread.COPY_SKIP}

    def slotChangedObject(self, obj, prop):
        if not _ACTIVE:
            return
        for w in _ACTIVE:
            w.changed(obj)

    def slotCreatedObject(self, obj):
        if not _ACTIVE:
            return
        for w in _ACTIVE:
            w.created(obj)


_observer = [None]


def install():
    if _observer[0] is not None:
        return _observer[0]
    from hybriddesign import main_thread
    obs = _Observer()
    main_thread.add_app_observer(obs)
    _observer[0] = obs
    return obs


def watch(name=""):
    try:
        install()
    except Exception as exc:
        App.Console.PrintLog("[HD] %s: what the operation breaks is not watched (%s)\n" % (name, exc))
        return None
    return Watch(name).arm()


def judged():
    return bool(_ACTIVE)


def verdict(objects):
    first = objects[0]
    from hybriddesign.ops import context
    body = context.body_of(first)
    where = (" in %s" % body.Label) if body is not None and body is not first else ""
    more = (" (and %d more: %s)" % (len(objects) - 1, ", ".join(o.Label for o in objects[1:]))
            if len(objects) > 1 else "")
    reason = broken.describe(first).split(": ", 1)[-1]
    return ("after it %s%s no longer computes%s - %s" % (first.Label, where, more, reason), broken.hint(first))
