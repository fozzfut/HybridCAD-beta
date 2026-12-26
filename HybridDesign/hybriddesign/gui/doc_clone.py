# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""doc_clone: Make Independent copies cloned in memory with App.duplicateDocument."""
import os
import re
import time
import zipfile

import FreeCAD as App

_XLINK = re.compile(r'<XLink file="([^"]*)"')
STATS = {"clones": 0, "fallbacks": 0, "ms": []}


def _unescape(v):
    for raw, ent in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ('"', "&quot;"), ("'", "&apos;"))[::-1]:
        v = v.replace(ent, raw)
    return v


def _xlinks(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("Document.xml").decode("utf-8")
    folder = os.path.dirname(os.path.abspath(path))
    out = []
    for m in _XLINK.finditer(xml):
        v = _unescape(m.group(1))
        if not v:
            out.append("")
        elif os.path.isabs(v) or v.startswith(("http://", "https://")):
            out.append(os.path.normpath(v))
        else:
            out.append(os.path.normpath(os.path.join(folder, v)))
    return out


def link_map(src_file, final):
    a, b = _xlinks(src_file), _xlinks(final)
    if len(a) != len(b):
        return None
    m = {}
    for x, y in zip(a, b):
        if not x or os.path.normcase(x) == os.path.normcase(y):
            continue
        k = os.path.normcase(x)
        if m.get(k, (None, y))[1] != y:
            return None
        m[k] = (x, y)
    return dict((x.replace("\\", "/"), y.replace("\\", "/")) for x, y in m.values())


def open_restoring(path):
    from hybriddesign import main_thread
    with main_thread.restoring_copy() as quiet:
        doc = App.openDocument(path.replace("\\", "/"), hidden=True)
    quiet.finish(doc)
    return doc


def clone(src, final, log=None):
    t = time.perf_counter()
    if src.Partial:
        STATS["fallbacks"] += 1
        doc = open_restoring(final)
        if log:
            log("CUTFAST %s is partly loaded: copy opened from its file (%.0f ms)"
                % (src.Label, (time.perf_counter() - t) * 1000.0))
        return doc
    links = {}
    if src.FileName and os.path.isfile(src.FileName) and os.path.isfile(final):
        links = link_map(src.FileName, final)
        if links is None:
            STATS["fallbacks"] += 1
            if log:
                log("CUTFAST clone of %s: a linked file goes to two places, HD opens the copy" % src.Label)
            return None
    from hybriddesign import main_thread
    with main_thread.restoring_copy() as quiet:
        doc = App.duplicateDocument(src, final.replace("\\", "/"), hidden=True, links=links or None)
    quiet.finish(doc)
    ms = (time.perf_counter() - t) * 1000.0
    STATS["clones"] += 1
    STATS["ms"].append(round(ms, 1))
    if log:
        log("CUTFAST clone %s -> %s %.0f ms (links mapped %d)" % (src.Label, os.path.basename(final), ms,
                                                                   len(links or {})))
    return doc


def install(log=None):
    from hybriddesign.gui import independent
    independent.CLONE_HOOK[0] = lambda src, final: clone(src, final, log)
    if log:
        log("CUTFAST hooks installed: CLONE_HOOK (App.duplicateDocument)")
