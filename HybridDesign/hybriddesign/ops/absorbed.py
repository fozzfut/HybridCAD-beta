# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Bodies a Join took: material of another body now, not bodies of their own."""
import FreeCAD as App

from hybriddesign import HDError
from hybriddesign.ops import context


ABSORBS_PROP = "HD_Absorbs"
BOOLEAN_TYPE = "PartDesign::Boolean"


def _booleans(doc):
    try:
        return list(doc.findObjects(Type=BOOLEAN_TYPE))
    except Exception:
        try:
            return [o for o in doc.Objects if o.TypeId == BOOLEAN_TYPE]
        except Exception:
            return []


def tool_source(binder):
    from hybriddesign.ops import refs
    key = str(getattr(binder, refs.KEY_PROP, "") or "")
    if not key.endswith(refs.TOOL_KEY_SUFFIX):
        return None
    parts = key.split("|")
    if len(parts) < 2:
        return None
    return _keyed(parts[0], parts[1], binder)


def _keyed(doc_name, name, near):
    doc = App.listDocuments().get(doc_name)
    obj = doc.getObject(name) if doc is not None else None
    if obj is None:
        try:
            obj = near.Document.getObject(name)
        except Exception:
            obj = None
    return obj


def _takes(boolean, binder, body):
    flag = getattr(binder, ABSORBS_PROP, None)
    if flag is not None:
        return bool(flag)
    try:
        return str(boolean.Type) == "Fuse" and not bool(body.Visibility)
    except Exception:
        return False


def taken(doc):
    out = []
    for bo in _booleans(doc):
        try:
            group = list(bo.Group or [])
        except Exception:
            continue
        for item in group:
            if context.is_body(item):
                out.append((item, bo))
                continue
            body = context.body_of(tool_source(item))
            if body is None or body.Document is not doc:
                continue
            if _takes(bo, item, body):
                out.append((body, bo))
    return out


def absorbed_map(doc):
    out = {}
    for body, bo in taken(doc):
        out.setdefault(body.Name, bo)
    return out


def absorbed_into(body):
    if body is None:
        return None
    try:
        return absorbed_map(body.Document).get(body.Name)
    except Exception:
        return None


def refuse_used_up(body, taker=None):
    taker = taker or context.absorber(body)
    if taker is None:
        return
    host = context.body_of(taker)
    host = host.Label if host is not None else "the body it went into"
    raise HDError("%s is used up by %s in %s: it is not a body of its own" % (body.Label, taker.Label, host),
                  "Pick %s, or delete %s first - %s is a body of its own again then" % (host, taker.Label, body.Label))


def target_bodies(doc, bodies=None):
    if bodies is None:
        bodies = context.all_bodies(doc)
    gone = absorbed_map(doc) if doc is not None else {}
    if not gone:
        return list(bodies)
    out = []
    for b in bodies:
        try:
            if b.Document is doc and b.Name in gone:
                continue
        except Exception:
            continue
        out.append(b)
    return out


def body_label(boolean):
    body = context.body_of(boolean)
    return body.Label if body is not None else boolean.Label


def _later_features(body, boolean):
    from hybriddesign.ops import refs
    out = []
    try:
        group = list(body.Group)
    except Exception:
        return out
    feeds = []
    for o in group:
        if not (refs.is_auto_binder(o) or refs.is_static(o)):
            continue
        source = None
        key = str(getattr(o, refs.KEY_PROP, "") or "").split("|")
        if len(key) >= 2:
            source = _keyed(key[0], key[1], o)
        if refs.is_static(o) or (source is not None and _built_on(source, boolean)):
            feeds.append(o)
    for o in group:
        try:
            if not o.isDerivedFrom("PartDesign::Feature"):
                continue
            below = o.OutList
        except Exception:
            continue
        if any(f in below for f in feeds):
            out.append(o)
    return out


def _built_on(obj, boolean):
    try:
        return obj is boolean or any(o is boolean for o in obj.OutListRecursive)
    except Exception:
        return False


def joined_report(doc):
    rows = {}
    for body, bo in taken(doc):
        rows.setdefault(body.Name, (body, []))[1].append(bo)
    parts = []
    for body, bos in rows.values():
        said = []
        if len(bos) > 1:
            said.append("joined into %s %d times (%s)" % (body_label(bos[0]), len(bos),
                                                         ", ".join(b.Label for b in bos)))
        later = _later_features(body, bos[0])
        if later:
            said.append("changed after it was joined (%s)" % ", ".join(f.Label for f in later))
        if said:
            parts.append("%s is %s" % (body.Label, " and ".join(said)))
    if not parts:
        return ""
    return ("%s: %s - a joined body's changes reach the body it was joined into through each Join; the model is left "
            "as it is" % (doc.Label, "; ".join(parts)))
