# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The look of a part's file kept through the agent's work (colours, line widths, visibility, tree, the views of HD's fillets and of joints)."""
import html
import os
import re
import shutil
import zipfile

import FreeCAD as App

GUI = "GuiDocument.xml"
_OBJECT = re.compile(rb'<Object type="([^"]+)" name="([^"]+)"')
_SHOWN = re.compile(rb'<Object name="([^"]+)"|<Property name="Visibility"[^>]*>\s*<Bool value="(true|false)"')
_VIEW = re.compile(rb'<ViewProvider name="([^"]+)"')
_VIEW_SHOWN = re.compile(rb'(<Property name="Visibility"[^>]*>\s*<Bool value=")(true|false)(")')
_LINKED = re.compile(rb'<XLink file="([^"]+)"')
_BLOB = re.compile(rb' file="([^"]+)"')


def _read(path):
    with zipfile.ZipFile(path) as z:
        names, xml = z.namelist(), z.read("Document.xml")
    types = dict((name, kind) for kind, name in _OBJECT.findall(xml))
    shown, at = {}, None
    for name, value in _SHOWN.findall(xml):
        if name:
            at = name
        elif at is not None:
            shown.setdefault(at, value)
    return names, dict((n, (t, shown.get(n))) for n, t in types.items())


def _views(xml, before, after):
    starts = [m.start() for m in _VIEW.finditer(xml)]
    if not starts:
        return xml
    out = [xml[:starts[0]]]
    for a, b in zip(starts, starts[1:] + [len(xml)]):
        chunk = xml[a:b]
        name = _VIEW.match(chunk).group(1)
        old, new = before.get(name), after.get(name)
        if new is not None and old is not None and old[0] != new[0]:
            chunk = chunk.replace(name, b"-" + name, 1)
        elif new is not None and old is not None and None not in (old[1], new[1]) and old[1] != new[1]:
            found = list(_VIEW_SHOWN.finditer(chunk))
            if found:
                m = found[-1]
                chunk = chunk[:m.start(2)] + new[1] + chunk[m.end(2):]
        out.append(chunk)
    return b"".join(out)


def put_back(look, work):
    names, after = _read(work)
    if GUI in names:
        return False
    with zipfile.ZipFile(look) as z:
        order = z.namelist()
        if GUI not in order:
            return False
        xml = z.read(GUI)
        blobs = [n.decode("utf-8") for n in _BLOB.findall(xml)]
        blobs = dict((n, z.read(n)) for n in blobs if n in order)
    xml = _views(xml, _read(look)[1], after)
    tmp = work + ".tmp"
    try:
        shutil.copy2(work, tmp)
        with zipfile.ZipFile(tmp, "a", zipfile.ZIP_DEFLATED) as z:
            new = {}
            for n in blobs:
                k, name = 0, n
                while name in names:
                    k += 1
                    name = "%s_%d" % (n, k)
                new[n] = name
            for n, name in new.items():
                if name != n:
                    xml = xml.replace((' file="%s"' % n).encode("utf-8"), (' file="%s"' % name).encode("utf-8"))
            z.writestr(GUI, xml)
            for n, data in blobs.items():
                z.writestr(new[n], data)
        os.replace(tmp, work)
    finally:
        if os.path.isfile(tmp):
            os.remove(tmp)
    return True


def linked_files(path):
    with zipfile.ZipFile(path) as z:
        found = _LINKED.findall(z.read("Document.xml"))
    return sorted(set(html.unescape(f.decode("utf-8")) for f in found))


def names(doc):
    return set(o.Name for o in doc.Objects)


def undrawn(doc):
    from hybriddesign.ops import context
    return set(b.Name for b in doc.Objects if context.is_body(b) and b.Tip is not None
               and not any(f.isDerivedFrom("PartDesign::Feature") and f.Visibility for f in b.Group))


def _show_tips(doc, known, empty):
    done = []
    for name in sorted(undrawn(doc) - set(empty)):
        body = doc.getObject(name)
        used_up = any(user.isDerivedFrom("PartDesign::Boolean") for user in body.InList)
        if not used_up and (name in known or body.Visibility):
            body.Tip.Visibility = True
            done.append("%s shown" % body.Tip.Name)
    return done


def follow(doc, known, empty=()):
    from hybriddesign.gui import feature_view, joint_views
    from hybriddesign.ops import appearance, context
    done = []
    for repair in (feature_view.attach_missing, lambda d: joint_views.repair(d, say=False)):
        try:
            done += ["view of %s" % n for n in repair(doc)]
        except Exception as exc:
            App.Console.PrintLog("[HD] agent look: views not repaired: %s\n" % exc)
    new = [o for o in doc.Objects if o.Name not in known]
    for body in (True, False):
        for obj in new:
            try:
                if context.is_body(obj) is not body or not (body or appearance.is_feature(obj)):
                    continue
                source = appearance.body_source(obj) if body else appearance.feature_source(obj)
                if source is not None and appearance.inherit(obj, source, per_face=not body):
                    done.append("look of %s" % obj.Name)
            except Exception as exc:
                App.Console.PrintLog("[HD] agent look: %s keeps the default look: %s\n" % (obj.Name, exc))
    return done + _show_tips(doc, known, empty)
