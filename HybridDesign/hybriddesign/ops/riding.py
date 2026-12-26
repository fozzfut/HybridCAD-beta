# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A body that the joints or a drag put somewhere keeps its shape: what it takes from outside rides with it."""
import contextlib

import FreeCAD as App

from hybriddesign import log, warn
from hybriddesign.ops import context, geometry, refs

STOCK_STEPS = ("Move part", "Solve assembly")
STOCK_JOINT_STEPS = (("Create ", "Edit "), (" Joint", " Motion Link"))

_batches = {}
_followed = {}
_stock = {}
_placed = set()
_said = set()

_same = refs.same_place


def _key(obj):
    return obj.Document.Name, obj.Name


def _chain(obj):
    out = []
    while obj is not None:
        out.append(_key(obj))
        obj = context.parent_container(obj)
    return out


class _Reference(object):
    def __init__(self, binder, host, source):
        self.binder, self.host = binder, host
        self.hosts, self.sources = _chain(host), _chain(source)
        self.place = geometry.global_placement(host).inverse().multiply(self.frame())

    def frame(self):
        return refs.offset_frame(self.binder).multiply(refs.offset_of(self.binder) or App.Placement())

    def keep(self):
        if refs.rides(self.binder):
            offset = refs.offset_now(self.binder)
            if _same(offset, refs._written_offset(self.binder)):
                return self.follow()
        else:
            place = geometry.global_placement(self.host).inverse().multiply(self.frame())
            if _same(place, self.place):
                return self.follow()
            offset = refs.offset_frame(self.binder).inverse().multiply(
                geometry.global_placement(self.host)).multiply(self.place)
        touched = "Touched" in self.binder.State
        turned = refs.put_offset(self.binder, offset)
        if self.binder.Document.Recomputing and not touched and not turned and "Touched" in self.binder.State:
            self.binder.recompute()
            if self.binder.isValid():
                self.binder.purgeTouched()
        return True

    def follow(self):
        refs.refresh_deep(self.binder)
        return False


class _Attached(object):
    def __init__(self, obj, host, plane):
        self.obj, self.host, self.plane = obj, host, plane
        self.hosts, self.sources = _chain(host), _chain(plane)
        self.place = App.Placement(obj.Placement)
        world = geometry.global_placement(host).multiply(self.place)
        self.on_plane = geometry.global_placement(plane).inverse().multiply(world).multiply(
            App.Placement(obj.AttachmentOffset).inverse())

    def keep(self):
        path = offset_expression(self.obj)
        if path:
            if _key(self.obj) not in _said:
                _said.add(_key(self.obj))
                warn("%s: %s stands on its plane at an offset set by an expression (%s), so it cannot go with the body when a "
                     "joint moves it: clear the expression, or ground %s" % (self.host.Label, self.obj.Label, path,
                                                                            self.host.Label))
            return False
        frame = geometry.global_placement(self.plane).multiply(self.on_plane)
        offset = frame.inverse().multiply(geometry.global_placement(self.host)).multiply(self.place)
        if _same(offset, self.obj.AttachmentOffset):
            return False
        self.obj.AttachmentOffset = offset
        return True

    def follow(self):
        return False


def offset_expression(obj):
    return next((str(path).lstrip(".") for path, _expr in getattr(obj, "ExpressionEngine", None) or []
                 if str(path).lstrip(".").startswith("AttachmentOffset")), "")


def stands(body, at):
    return _same(geometry.global_placement(body), at)


def bound(doc):
    return [(entry.host, entry.obj, offset_expression(entry.obj), geometry.global_placement(entry.host))
            for entry in _entries(doc, ())
            if isinstance(entry, _Attached) and offset_expression(entry.obj)]


class _Traced(object):
    def __init__(self, binder, host, plane):
        self.binder, self.host, self.plane = binder, host, plane
        self.names = set(_chain(host)) | set(_chain(plane))
        self.touched = False

    def hush(self):
        self.touched = "Touched" in self.binder.State
        self._set(False)

    def _set(self, value):
        self.binder.TraceSupport = value
        if not self.touched:
            self.binder.purgeTouched()

    def speak(self):
        self._set(True)
        place = geometry.global_placement(self.host).inverse().multiply(geometry.global_placement(self.plane))
        if not _same(place, self.binder.Placement):
            self.binder.enforceRecompute()


def _read_in_host(binder):
    if not getattr(binder, "Relative", False) or refs.in_source_frame(binder):
        return True
    context_of = binder.Context
    top, sub = context_of if isinstance(context_of, (tuple, list)) else (context_of, "")
    sub = sub[0] if isinstance(sub, (tuple, list)) and sub else sub
    return top is not None and bool(sub) and top.getSubObject(sub, retType=1) is binder


def _traced(doc):
    out = []
    for binder in refs.all_auto_binders(doc):
        try:
            if refs.is_plane_reference(binder) and getattr(binder, "TraceSupport", False):
                host, plane = refs.host_body(binder), refs.target_of(binder)[0]
                if host is not None and plane is not None:
                    out.append(_Traced(binder, host, plane))
        except Exception as exc:
            log("%s: its plane was not read: %s" % (binder.Label, exc))
    return out


def _entries(doc, leave):
    from hybriddesign.ops import move
    out = []
    for binder in refs.all_auto_binders(doc):
        try:
            host, source = refs.host_body(binder), refs.target_of(binder)[0]
            if host is None or source is None or _key(host) in _chain(source) or set(leave).intersection(_chain(host)):
                continue
            if not refs.is_plane_reference(binder):
                if _read_in_host(binder):
                    out.append(_Reference(binder, host, source))
                continue
            for obj in binder.InList:
                support = getattr(obj, "AttachmentSupport", None)
                if support and len(support) == 1 and hasattr(obj, "AttachmentOffset") \
                        and str(getattr(obj, "MapMode", "Deactivated")) != "Deactivated" \
                        and move._plane_outside(support[0][0], host) and context.body_of(obj) is host:
                    out.append(_Attached(obj, host, source))
        except Exception as exc:
            log("%s: where it stands in its body was not read: %s" % (binder.Label, exc))
    return out


class _Batch(object):
    def __init__(self, doc):
        self.entries = _entries(doc, set(_key(t) for moved in _followed.get(doc.Name, ()) for t in moved))
        self.traced = _traced(doc)
        self.hushed = []
        self.moved = set()
        self.kept = {}

    def hush(self, obj):
        for traced in self.traced:
            if _key(obj) in traced.names and traced not in self.hushed:
                self.hushed.append(traced)
                traced.hush()

    def speak(self):
        hushed, self.hushed = self.hushed, []
        for traced in hushed:
            traced.speak()

    def changed(self, obj):
        self.moved.add(_key(obj))

    def settle(self, doc):
        moved, self.moved = self.moved, set()
        for entry in self.entries:
            rides = moved.intersection(entry.hosts)
            if not rides and not moved.intersection(entry.sources):
                continue
            try:
                if entry.keep() if rides or refs.held(entry.host) else entry.follow():
                    self.kept[entry.host.Name] = entry.host.Label
            except Exception as exc:
                log("%s: what it is built from did not ride with it: %s" % (entry.host.Label, exc))

    def close(self, doc):
        self.speak()
        self.settle(doc)
        if self.kept:
            log("%s: placed by the joints, what it is built from rode with it" % ", ".join(sorted(self.kept.values())))


def make_ready(doc, parts, inside):
    joined = set()
    for obj, subs in parts:
        joined.add(_key(obj))
        for sub in subs:
            try:
                joined.update(_key(o) for o in obj.getSubObjectList(str(sub)))
            except Exception as exc:
                log("%s.%s: what lies on the way was not read: %s" % (obj.Label, sub, exc))
    joined.difference_update(_chain(inside))
    done = False
    for entry in _entries(doc, ()):
        binder = entry.binder if isinstance(entry, _Reference) else None
        if binder is None or refs.rides(binder) or not joined.intersection(entry.hosts):
            continue
        turns = not refs.in_source_frame(binder) and not refs.is_framed(binder) and not refs.held(entry.host)
        refs.let_ride(binder, in_source=turns)
        if turns:
            binder.enforceRecompute()
            done = True
    return done


@contextlib.contextmanager
def following(doc, but=()):
    name = doc.Name
    if name not in _followed and not doc.Recomputing and not _step_open(doc):
        _batches.pop(name, None)
    _followed.setdefault(name, []).append(but)
    try:
        yield
    finally:
        _followed[name].pop()
        if not _followed[name]:
            del _followed[name]
            close(doc)


def close(doc):
    batch = _batches.pop(doc.Name, None)
    if batch is not None:
        batch.close(doc)


def _step_open(doc):
    return doc.Name in _stock and doc.getBookedTransactionID() == _stock[doc.Name]


def _concerns(obj):
    doc = obj.Document
    return (context.is_body(obj) or context.is_container(obj)) and not doc.Transacting \
        and (doc.Recomputing or doc.Name in _followed or _step_open(doc))


def before_change(obj):
    if not _concerns(obj):
        return
    doc = obj.Document
    if doc.Name not in _batches:
        _batches[doc.Name] = _Batch(doc)
    if doc.Recomputing:
        _batches[doc.Name].hush(obj)


def changed(obj):
    batch = _batches.get(obj.Document.Name)
    if context.is_body(obj) or context.is_container(obj):
        _placed.add(obj.Document.Name)
    if batch is None or not _concerns(obj):
        return
    batch.changed(obj)
    if obj.Document.Recomputing:
        batch.settle(obj.Document)


def solved(obj):
    batch = _batches.get(obj.Document.Name)
    if batch is not None and batch.hushed and context.is_container(obj):
        batch.speak()


def before_recompute(doc):
    batch = _batches.get(doc.Name)
    if batch is not None:
        if doc.Name in _followed or _step_open(doc):
            batch.settle(doc)
        else:
            close(doc)
    if doc.Name in _placed and not doc.Transacting:
        _placed.discard(doc.Name)
        refs.refresh_riding(doc)


def recomputed(doc):
    if doc.Name in _batches:
        close(doc)


def _moves_parts(step):
    return (step in STOCK_STEPS or step.startswith(STOCK_JOINT_STEPS[0]) and step.endswith(STOCK_JOINT_STEPS[1])
            or step == App.Qt.translate("AssemblyGui::ViewProviderAssembly", "Move part"))


def step_opened(doc, name):
    if _moves_parts(name):
        _stock[doc.Name] = doc.getBookedTransactionID()
        if doc.Name not in _followed:
            _batches[doc.Name] = _Batch(doc)


def step_closing(abort):
    for name in list(_stock):
        doc = App.listDocuments().get(name)
        if doc is not None and _step_open(doc):
            continue
        del _stock[name]
        if abort or doc is None:
            _batches.pop(name, None)
        else:
            close(doc)


def forget(name):
    _batches.pop(name, None)
    _followed.pop(name, None)
    _stock.pop(name, None)
    _placed.discard(name)
    _said.difference_update([key for key in _said if key[0] == name])
