# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What is broken in a model, said so that a user can act on it."""
import re

import FreeCAD as App


_LOST = re.compile(r"(?:Sub shape not found|Invalid element)\s*:?\s*(?P<doc>[^#\s:]+)#(?P<obj>[^.\s]+)\."
                   r"(?:[^\s]*\.)?\??(?P<element>(?:Face|Edge|Vertex)\d+)")


_NO_REASON = ("", "Valid", "Touched", "Freezed", "Error", "Invalid")

_WORDS = {"Face": "face", "Edge": "edge", "Vertex": "vertex"}


_reasons = {}


def _state(obj):
    try:
        return list(obj.State)
    except Exception:
        return []


def is_broken(obj):
    state = _state(obj)
    return "Invalid" in state or "Error" in state


def _reason(obj):
    text = str(obj.getStatusString() or "")
    return "" if text in _NO_REASON else text


def error_of(obj):
    try:
        text = _reason(obj)
        if not text and is_broken(obj):
            text = _reasons.get(obj.Document.Name, {}).get(obj.Name, "")
        return text
    except Exception:
        return ""


def remember(doc):
    old, now = _reasons.get(doc.Name, {}), {}
    for obj in doc.Objects:
        if not obj.isValid():
            text = _reason(obj) or old.get(obj.Name, "")
            if text:
                now[obj.Name] = text
    if now:
        _reasons[doc.Name] = now
    else:
        _reasons.pop(doc.Name, None)


def forget(doc_name):
    _reasons.pop(doc_name, None)


def lost_element(obj):
    m = _LOST.search(error_of(obj))
    if m is None:
        return None
    return m.group("doc"), m.group("obj"), m.group("element")


def _label_of(doc_name, obj_name, near=None):
    try:
        doc = App.listDocuments().get(doc_name)
        target = doc.getObject(obj_name) if doc is not None else None
        if target is None and near is not None:
            target = near.Document.getObject(obj_name)
        return target.Label if target is not None else obj_name
    except Exception:
        return obj_name


def lost_words(obj):
    lost = lost_element(obj)
    if lost is None:
        return ""
    doc_name, obj_name, element = lost
    kind = re.match(r"[A-Za-z]+", element).group(0)
    return "the %s it was built on (%s %s) is gone" % (_WORDS.get(kind, "element"), _label_of(doc_name, obj_name, obj),
                                                      element)


def describe(obj):
    label = getattr(obj, "Label", "?")
    lost = lost_words(obj)
    if lost:
        return "%s is broken: %s" % (label, lost)
    why = error_of(obj)
    return "%s is broken: %s" % (label, why.rstrip(". ")) if why else "%s does not compute" % label


def hint(obj):
    label = getattr(obj, "Label", "?")
    if lost_element(obj) is not None:
        return "Edit %s and pick its face again, or delete %s" % (label, label)
    return "Repair or delete %s" % label


def _key(obj):
    try:
        return (obj.Document.Name, obj.Name)
    except Exception:
        return None


def roots(objects):
    objects = [o for o in objects if _key(o) is not None]
    keys = set(_key(o) for o in objects)
    out, seen = [], set()
    for o in objects:
        k = _key(o)
        if k in seen:
            continue
        seen.add(k)
        try:
            below = o.OutListRecursive
        except Exception:
            below = []
        if any(_key(b) in keys and _key(b) != k for b in below):
            continue
        out.append(o)
    return out


def upstream_broken(obj):
    try:
        below = obj.OutListRecursive
    except Exception:
        return []
    return roots([b for b in below if is_broken(b)])


def first_broken(body):
    try:
        group = list(body.Group)
        tip = body.Tip
    except Exception:
        return None
    for obj in group:
        try:
            if obj.isDerivedFrom("PartDesign::Feature") and is_broken(obj):
                return obj
        except Exception:
            continue
        if tip is not None and obj is tip:
            break
    return None


def stopping(body):
    try:
        tip = body.Tip
        doc = body.Document
        chain = [] if tip is None else [tip] + list(tip.OutListRecursive)
    except Exception:
        return None
    bad = roots([o for o in chain if o.Document is doc and is_broken(o)])
    return bad[0] if bad else None


def refusal(body, word):
    bad = stopping(body)
    if bad is None:
        return None
    return "%s cannot take the %s: %s" % (body.Label, word, describe(bad)), hint(bad)


def require(body, word):
    no = refusal(body, word)
    if no is not None:
        from hybriddesign import HDError
        raise HDError(*no)


def newly_stuck(doc, stuck, before):
    old = [o for o in (doc.getObject(n) for n in before) if o is not None and is_broken(o)]
    keys = set(_key(o) for o in old)
    out = set()
    for name in set(stuck) - set(before):
        obj = doc.getObject(name)
        if old and obj is not None and not is_broken(obj):
            try:
                if any(_key(b) in keys for b in obj.OutListRecursive):
                    continue
            except Exception:
                pass
        out.add(name)
    return out


def blocked(feature):
    up = [b for b in upstream_broken(feature) if b is not feature]
    if not up:
        return None
    first = up[0]
    from hybriddesign.ops import context
    body = context.body_of(first)
    where = (" in %s" % body.Label) if body is not None else ""
    more = (" (and %d more)" % (len(up) - 1)) if len(up) > 1 else ""
    return ("%s was not built: %s%s, which it is built on, is broken%s - %s"
            % (feature.Label, first.Label, where, more, describe(first).split(": ", 1)[-1]), hint(first))
