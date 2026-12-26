# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Places of a part that no open document has in memory: the App::Links read from the saved files."""
import collections
import html
import os
import re
import zipfile

import FreeCAD as App

from hybriddesign.ops import context
from hybriddesign.review_box import norm_path

LINK_TYPES = ("App::Link", "App::LinkPython")


SavedLink = collections.namedtuple("SavedLink", "name file target sub places")

_TYPE = re.compile(r'<Object type="([^"]*)" name="([^"]*)"')
_TOKEN = re.compile(r'<Object name="([^"]*)"'
                    r'|<Property name="LinkedObject"[^>]*>\s*<XLink\b([^>]*)>'
                    r'|<Property name="ElementCount"[^>]*>\s*<Integer value="(\d+)"')
_ATTRIBUTE = re.compile(r'\b(file|name|sub)="([^"]*)"')

_cache = {}
STATS = {"read": 0}


def parse(text, folder):
    types = dict((html.unescape(name), kind) for kind, name in _TYPE.findall(text))
    found, places, name = {}, {}, None
    for m in _TOKEN.finditer(text):
        if m.group(1) is not None:
            name = html.unescape(m.group(1))
        elif name is None or types.get(name) not in LINK_TYPES:
            continue
        elif m.group(3) is not None:
            places[name] = int(m.group(3))
        else:
            found[name] = dict((k, html.unescape(v)) for k, v in _ATTRIBUTE.findall(m.group(2)))
    links = [SavedLink(n, norm_path(os.path.join(folder, a["file"])), a.get("name", ""), a.get("sub", ""),
                       max(1, places.get(n, 0)))
             for n, a in found.items() if a.get("file")]
    return links, types


def read(path):
    key = norm_path(path)
    try:
        stat = os.stat(path)
        stamp = (stat.st_mtime_ns, stat.st_size)
        if key in _cache and _cache[key][0] == stamp:
            return _cache[key][1]
        with zipfile.ZipFile(path) as z:
            text = z.read("Document.xml").decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile):
        return [], {}
    STATS["read"] += 1
    value = parse(text, os.path.dirname(os.path.abspath(path)))
    _cache[key] = (stamp, value)
    return value


def _shows(link, part_doc, body):
    if body is None:
        return True
    target = part_doc.getObject(link.target)
    if target is None:
        return bool(link.sub) or read(part_doc.FileName)[1].get(link.target) != "PartDesign::Body"
    if link.sub:
        target = target.getSubObject(link.sub, retType=1) or target
    return context.shows(target.getLinkedObject(True), body)


def unloaded(skip=lambda doc: False):
    docs = [d for d in App.listDocuments().values() if d.FileName]
    partial = [d for d in docs if d.Partial and not skip(d)]
    if not partial:
        return []
    known = set(norm_path(d.FileName) for d in docs)
    out, todo = [], []

    def take(where, link):
        out.append((where, link))
        if link.file not in known:
            known.add(link.file)
            todo.append(link.file)

    for d in partial:
        where = norm_path(d.FileName)
        for link in read(d.FileName)[0]:
            if d.getObject(link.name) is None:
                take(where, link)
    while todo:
        where = todo.pop()
        for link in read(where)[0]:
            take(where, link)
    return out


def places(part_doc, body=None, skip=lambda doc: False, links=None):
    if not part_doc.FileName:
        return 0
    if links is None:
        links = unloaded(skip)
    if not links:
        return 0
    want = norm_path(part_doc.FileName)
    return sum(link.places for where, link in links
               if link.file == want and where != want and _shows(link, part_doc, body))
