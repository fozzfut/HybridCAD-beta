# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Every new PartDesign feature and body takes the look of what it is made from (ops/appearance.inherit)."""
import FreeCAD as App

from hybriddesign import main_thread
from hybriddesign.ops import appearance, context

_pending = {}
OTHER_PROPERTIES = ("Transparency", "LineColor", "PointColor")
_observers = [None, None]
STATS = {"noted": 0, "inherited": 0, "kept": 0}


def _busy(doc):
    for flag in ("Restoring", "Transacting", "Importing"):
        try:
            if getattr(doc, flag):
                return True
        except Exception:
            continue
    try:
        return bool(getattr(doc, "Temporary", False))
    except Exception:
        return False


def _watched(obj):
    return context.is_body(obj) or appearance.is_feature(obj)


def note(obj):
    try:
        doc = obj.Document
        if _busy(doc) or not _watched(obj):
            return False
        born = appearance.materials_of(obj)
        if born is None:
            return False
        _pending.setdefault(doc.Name, []).append([obj.Name, born, _others(obj)])
        STATS["noted"] += 1
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] appearance_follow: %s not noted: %s\n" % (getattr(obj, "Name", "?"), exc))
        return False


def flush(doc):
    noted = _pending.pop(doc.Name, None)
    if not noted:
        return 0
    alive = []
    for name, born, others in noted:
        obj = doc.getObject(name)
        if obj is not None:
            alive.append((obj, born, others))
    done = 0
    for want_body in (True, False):
        for obj, born, others in alive:
            if context.is_body(obj) is not want_body:
                continue
            try:
                current = appearance.materials_of(obj)
                now = _others(obj)
                as_born = current and born and appearance.looks_like(current, born[0]) and now == others

                if not as_born and not (now[1:] == others[1:] and appearance.looks_of_its_material(obj)):
                    STATS["kept"] += 1
                    continue
                source = appearance.body_source(obj) if want_body else appearance.feature_source(obj)
                if source is None or appearance._same(source, obj):
                    continue
                if not want_body:
                    source = _past_defaults(obj, source, born[0])
                if appearance.inherit(obj, source, per_face=not want_body):
                    STATS["inherited"] += 1
                    done += 1
            except Exception as exc:
                App.Console.PrintLog("[HD] appearance_follow: %s kept its look: %s\n" % (obj.Name, exc))
    return done


def _others(obj):
    view = getattr(obj, "ViewObject", None)
    out = []
    for prop in OTHER_PROPERTIES:
        try:
            value = getattr(view, prop)
            out.append(tuple(round(v, 4) for v in value) if isinstance(value, tuple) else value)
        except Exception:
            out.append(None)
    return tuple(out)


def _past_defaults(feature, source, born):
    body = context.body_of(feature)
    if body is None or appearance._same(source, body) or not appearance.is_feature(source):
        return source
    base_look, body_look = appearance.materials_of(source), appearance.materials_of(body)
    if base_look and body_look and appearance.looks_like(base_look, born) and not appearance.looks_like(body_look, born):
        return body
    return source


class _GuiObserver(object):
    def slotCreatedObject(self, view):
        try:
            obj = view.Object
        except Exception:
            return
        note(obj)


class _AppObserver(object):
    def slotRecomputedDocument(self, doc):
        if doc.Name in _pending:
            flush(doc)

    def slotDeletedDocument(self, doc):
        _pending.pop(doc.Name, None)


def install():
    if _observers[0] is not None or not App.GuiUp:
        return
    gui, app = _GuiObserver(), _AppObserver()
    main_thread.add_gui_observer(gui)
    main_thread.add_app_observer(app)
    _observers[0], _observers[1] = gui, app


def installed():
    return _observers[0] is not None


def uninstall():
    gui, app = _observers
    if gui is None:
        return
    try:
        main_thread.remove_gui_observer(gui)
        main_thread.remove_app_observer(app)
    finally:
        _observers[0] = _observers[1] = None
        _pending.clear()
