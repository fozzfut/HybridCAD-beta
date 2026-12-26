# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""An expression or a cell that reads a face or an edge follows that face, or says that it is gone."""
import re

import FreeCAD as App

from hybriddesign import log

_NAME = r"(?:<<(?:[^>\\]|\\.)+>>|[A-Za-z_][A-Za-z0-9_]*)"
_BY_NUMBER = re.compile(r"(?<![\w.>#])((?:%s#)?%s)\.Shape\.(?:(Face|Edge|Vertex)(\d+)|(Faces|Edges|Vertexes)\[(\d+)\])(?![\w\[])" % (_NAME, _NAME))
_LISTS = {"Faces": "Face", "Edges": "Edge", "Vertexes": "Vertex"}

_NAMED = re.compile(r"(?<![\w.>#])(%s)\.<<(\??)((?:Face|Edge|Vertex)\d+)>>\._shape" % _NAME)

_readers = {}
_rows = {}
_changed = {}


def by_name(text):
    def one(m):
        element = m.group(2) + m.group(3) if m.group(2) else "%s%d" % (_LISTS[m.group(4)], int(m.group(5)) + 1)
        return "%s.<<%s>>._shape" % (m.group(1), element)
    return _BY_NUMBER.sub(one, text)


def changed(obj, prop):
    if prop in ("ExpressionEngine", "cells"):
        names = _changed.setdefault(obj.Document.Name, None)
        if names is not None:
            names.add(obj.Name)


def forget(doc_name):
    _changed.pop(doc_name, None)
    _readers.pop(doc_name, None)
    for key in [k for k in _rows if k[0] == doc_name]:
        del _rows[key]


def settle(doc):
    if doc.Transacting or App.isRestoring():
        return
    names = _changed.get(doc.Name)
    objects = doc.Objects if names is None else [o for o in map(doc.getObject, sorted(names)) if o is not None]
    for obj in objects:
        try:
            _settle(obj)
        except Exception as exc:
            log("the elements the expressions of %s read were not looked at (%s: %s)" % (obj.Label, type(exc).__name__, exc))
    _changed[doc.Name] = set()
    remember(doc, only_new=True)


def _texts(obj):
    out = [(path, text, False) for path, text in list(getattr(obj, "ExpressionEngine", None) or []) if "._shape" in text]
    if obj.TypeId == "Spreadsheet::Sheet":
        out += [(cell, text, True) for cell, text in ((c, obj.getContents(c)) for c in obj.getUsedCells())
                if text.startswith("=") and "._shape" in text]
    return out


def _owner(doc, name):
    name = name[2:-2] if name.startswith("<<") else name
    return doc.getObject(name) or next(iter(doc.getObjectsByLabel(name)), None)


def remember(doc, only_new=False):
    from hybriddesign.ops import face_follow
    for name in list(_readers.get(doc.Name, ())):
        obj = doc.getObject(name)
        if obj is None:
            _readers[doc.Name].discard(name)
            continue
        for _where, text, _cell in _texts(obj):
            for owner_name, lost, element in _NAMED.findall(text):
                owner = None if lost else _owner(doc, owner_name)
                key = (doc.Name, getattr(owner, "Name", ""), element)
                if owner is None or only_new and key in _rows:
                    continue
                try:
                    _rows[key] = face_follow.describe(owner, element)
                except Exception as exc:
                    log("%s of %s, read by %s, was not remembered: %s" % (element, owner.Label, obj.Label, exc))


def follow_now(owner):
    doc = owner.Document
    if not _readers.get(doc.Name) or doc.Transacting:
        return
    from hybriddesign.ops import face_follow
    for name in list(_readers[doc.Name]):
        obj = doc.getObject(name)
        for where, text, cell in _texts(obj) if obj is not None else ():
            def found(m):
                if not m.group(2) or _owner(doc, m.group(1)) is not owner:
                    return m.group(0)
                row = _rows.get((doc.Name, owner.Name, m.group(3)))
                now = face_follow.find(owner, row)[0] if row else None
                return m.group(0) if not now or "," in now else "%s.<<%s>>._shape" % (m.group(1), now)
            new = _NAMED.sub(found, text)
            if new == text:
                continue
            obj.set(where, new) if cell else obj.setExpression(where, new)
            log("%s.%s reads the element that lies there now: %s" % (obj.Label, str(where).lstrip("."), new))


def _same(obj, one, two):
    try:
        a, b = obj.evalExpression(one), obj.evalExpression(two)
        return a == b or abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)))
    except Exception:
        try:
            return str(a) == str(b)
        except Exception:
            return False


def _settle(obj):
    _name(obj)
    if _texts(obj):
        _readers.setdefault(obj.Document.Name, set()).add(obj.Name)


def _name(obj):
    for path, text in list(getattr(obj, "ExpressionEngine", None) or []):
        new = by_name(text)
        if new != text and _same(obj, text, new):
            obj.setExpression(path, new)
            log("%s.%s follows its element by name now: %s" % (obj.Label, str(path).lstrip("."), new))
    if obj.TypeId == "Spreadsheet::Sheet":
        for cell in obj.getUsedCells():
            text = obj.getContents(cell)
            if not text.startswith("=") or ".Shape." not in text:
                continue
            new = by_name(text)
            if new != text and _same(obj, text[1:], new[1:]):
                obj.set(cell, new)
                log("%s.%s follows its element by name now: %s" % (obj.Label, cell, new))
