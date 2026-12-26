# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The parts a review task is about: taken from the selection when the user presses R outside a sketch (or runs Review Parts), and sent to the review dock (gui/review_dock.py)."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign.ops import context, review_element

REFUSAL_HINT = "Select a part (a body or a component): it shows in the Review dock"
NOTHING = "Nothing is selected"


def _is_body(obj):
    return obj.isDerivedFrom("PartDesign::Body")


def _is_solid_part(obj):
    if not obj.isDerivedFrom("Part::Feature") or obj.isDerivedFrom("PartDesign::Feature"):
        return False
    if obj.isDerivedFrom("Part::Part2DObject") or obj.isDerivedFrom("Part::Datum"):
        return False
    shape = getattr(obj, "Shape", None)
    return shape is not None and not shape.isNull() and len(shape.Faces) > 0


def _body_of(feature):
    parent = feature.getParentGeoFeatureGroup()
    return parent if parent is not None and _is_body(parent) else None


def _expand(group, path, depth=0):
    out = []
    if depth > 16:
        return out
    for child in getattr(group, "Group", []) or []:
        obj, p = child, path + [child.Name]
        if child.isDerivedFrom("App::Link"):
            linked = child.getLinkedObject(True)
            if linked is None or linked is child:
                continue
            obj = linked
        if _is_body(obj) and getattr(obj, "Tip", None) is not None:
            out.append((obj, _join(p + [obj.Tip.Name]), _join(p)))
        elif _is_solid_part(obj):
            out.append((obj, _join(p), _join(p)))
        elif obj.isDerivedFrom("App::Part"):
            out.extend(_expand(obj, p, depth + 1))
    return out


def _segments(path):
    return [p for p in (path or "").split(".") if p]


def _join(segments):
    return "".join(s + "." for s in segments)


def _parts_of(top, sub):
    owner, _doc = review_element.owner_of(top, sub)
    path = _segments(review_element.object_path(sub))
    if _is_body(owner):
        tip = getattr(owner, "Tip", None)
        if tip is None and getattr(owner, "BaseFeature", None) is not None:
            return [(owner, _join(path), _join(path))]
        return [(owner, _join(path + [tip.Name]), _join(path))] if tip is not None else []

    built = [u for u in getattr(owner, "InList", []) if _is_body(u) and getattr(u, "BaseFeature", None) is owner]
    if len(built) == 1 and owner.isDerivedFrom("Part::Feature") and not owner.isDerivedFrom("PartDesign::Feature"):
        body = built[0]
        to_body = path[:-1] if path and path[-1] == owner.Name else list(path)
        if not to_body or to_body[-1] != body.Name:
            to_body = to_body + [body.Name]
        tip = getattr(body, "Tip", None)
        drawn = to_body + [tip.Name] if tip is not None else to_body
        return [(body, _join(drawn), _join(to_body))]
    if owner.isDerivedFrom("PartDesign::Feature"):
        body = _body_of(owner)
        tip = getattr(body, "Tip", None) if body is not None else None
        if tip is None or owner.isDerivedFrom("Part::Part2DObject"):
            return []
        return [(body, _join(path[:-1] + [tip.Name]) if path else tip.Name + ".", _join(path[:-1]))]
    if _is_solid_part(owner):
        return [(owner, _join(path), _join(path))]
    if owner.isDerivedFrom("App::Part"):
        if not path and owner is top and owner.getParentGeoFeatureGroup() is None:
            return []
        return _expand(owner, path)
    return []


def _placement(top, path):
    import Part
    shape = Part.getShape(top, path, needSubElement=False, transform=True,
                          noElementMap=True)
    return shape.Placement.toMatrix()


def _is_joint(obj):
    return hasattr(obj, "JointType") or hasattr(obj, "ObjectToGround")


def _not_a_part(top, sub):
    try:
        owner, _doc = review_element.owner_of(top, sub)
    except Exception:
        owner = top
    label = getattr(owner, "Label", "") or getattr(owner, "Name", "?")
    path = _segments(review_element.object_path(sub))
    if owner.isDerivedFrom("App::Part") and not path and owner is top and owner.getParentGeoFeatureGroup() is None:
        return "%s is the whole design, not a part" % label
    if _is_joint(owner):
        return "%s is a joint, not a part" % label
    if owner.isDerivedFrom("Part::Part2DObject"):
        return "%s is a sketch, not a part" % label
    if owner.isDerivedFrom("App::Origin") or owner.isDerivedFrom("App::OriginFeature") or \
            owner.isDerivedFrom("Part::Datum") or owner.isDerivedFrom("App::DatumElement"):
        return "%s is a datum, not a part" % label
    if owner.hasExtension("App::GroupExtension") and not owner.isDerivedFrom("App::Part"):
        return "%s is a folder, not a part" % label
    if _is_body(owner):
        return "%s shows no solid yet" % label
    return "%s is not a part" % label


class _Shown:
    def __init__(self, top, part, path, part_path):
        self.top, self.part, self.path, self.part_path = top, part, path, part_path
        self.key = "%s#%s@%s#%s" % (top.Document.Name, top.Name, path, part.Name)

    def read(self):
        from hybriddesign.gui import review_scene
        pv = review_scene.part_view(self.part, key=self.key, placement=_placement(self.top, self.path))
        pv.source = (self.top.Document.Name, self.top.Name, self.path, self.part_path)
        return pv


def part_at(top, sub):
    for part, path, part_path in _parts_of(top, sub):
        return _Shown(top, part, path, part_path)
    return None


def changed(pv):
    obj = _part_object(pv)
    if obj is None:
        return True
    drawn = obj.Tip if _is_body(obj) and getattr(obj, "Tip", None) is not None else obj
    try:
        if not drawn.Shape.isSame(pv.shape):
            return True
        top = _top_of(pv)
        return top is not None and any(abs(a - b) > 1e-9 for a, b in
                                       zip(_placement(top, pv.source[2]).A, pv.placement.A))
    except Exception:
        return True


def parts_from_selection():
    parts, seen, refused = [], set(), []
    for sel in Gui.Selection.getSelectionEx("*", 0):
        top = sel.Object
        for sub in (sel.SubElementNames or ("",)):
            found = _parts_of(top, sub)
            if not found and len(refused) < 2:
                refused.append(_not_a_part(top, sub))
            for part, path, part_path in found:
                shown = _Shown(top, part, path, part_path)
                if shown.key not in seen:
                    seen.add(shown.key)
                    parts.append(shown.read())
    if not parts:
        if not refused:
            return [], NOTHING
        return [], "; ".join(refused)
    return parts, ""


def part_again(pv):
    from hybriddesign.gui import review_scene
    obj = _part_object(pv)
    if obj is None:
        return None
    top, placement = _top_of(pv), pv.placement
    if top is not None:
        try:
            placement = _placement(top, pv.source[2])
        except Exception as exc:
            App.Console.PrintLog("[HD] review: where %s is shown not read again (%s)\n" % (pv.label, exc))
    fresh = review_scene.part_view(obj, key=pv.key, placement=placement)
    fresh.source = pv.source
    return fresh


def same_view(a, b):
    try:
        if not a.shape.isSame(b.shape) or a.label != b.label:
            return False
        return all(abs(x - y) <= 1e-9 for x, y in zip(a.placement.A, b.placement.A))
    except Exception:
        return False


def review_parts():
    from hybriddesign.gui import review_dock
    from hybriddesign.gui.commands import report_hint
    from hybriddesign.gui import status
    status.outdated()
    parts, refusal = parts_from_selection()
    if not parts:
        if not review_dock.in_main_view():
            report_hint(refusal, REFUSAL_HINT)
        dock = review_dock.show_waiting(refusal)
    else:
        dock = review_dock.show(parts)
    dock.write_to(parts)
    dock.start_marking()
    return dock


KIND = "agent_task"
VIEW_WIDTH = 1200


def _top_of(pv):
    if not pv.source:
        return None
    doc = App.listDocuments().get(pv.source[0])
    return doc.getObject(pv.source[1]) if doc is not None else None


def _part_object(pv):
    doc = App.listDocuments().get(pv.owner.get("doc", ""))
    return doc.getObject(pv.owner.get("object", "")) if doc is not None else None


def _entry(pv):
    from hybriddesign.gui import review
    top = _top_of(pv)
    if top is not None:
        return review.element_entry(top, pv.source[3])
    obj = _part_object(pv)
    if obj is not None:
        return review.element_entry(obj, "")
    raise LookupError("%s is no longer open" % (pv.label or pv.owner.get("object")))


def _texts(marked):
    lines, title = [], ""
    for pv, ms in marked:
        head = (pv.label + ": ") if len(marked) > 1 else ""
        for t in ms.tasks:
            lines.append("%sTask %d (%s): %s" % (head, t.no, "; ".join(s.shape["say"] for s in t.strokes), t.text))
            title = title or t.text
        for n in ms.notes:
            lines.append("%sNote %d (%s): %s" % (head, n.no, n.where(), n.text))
            title = title or n.text
    return title, "\n".join(lines)


def _signatures(pv, ms):
    from hybriddesign.ops import review_element
    names = []
    for n in ms.notes:
        names.extend(n.elements)
    for t in ms.tasks:
        for st in t.strokes:
            names.extend(st.faces)
    names = sorted(set(names))
    if not names:
        return {}
    obj = _part_object(pv)
    shape = review_element.local_shape(obj) if obj is not None else None
    if shape is None:
        raise LookupError("%s is no longer open: its elements cannot be signed" % pv.label)
    return dict((name, review_element.signature_of(shape, name)) for name in names)


def by_file(dock):
    groups = {}
    for i in _marked_numbers(dock):
        pv = dock.parts[i]
        groups.setdefault(pv.owner.get("doc", ""), []).append(pv)
    return list(groups.values())


def save_by_file(dock):
    groups = by_file(dock)
    if len(groups) < 2:
        folder = save_task(dock)
        return [folder] if folder else []
    out, before = [], dock.last_saved
    own = _keys_of(_same_task(dock))
    groups.sort(key=lambda group: not any(pv.key in own for pv in group))
    try:
        for n, group in enumerate(groups):
            dock.last_saved = before if n == 0 else None
            out.append(_save_only(dock, [pv.key for pv in group]))
    finally:
        dock.last_saved = out[0] if out else before
    return out


def _keys_of(folder):
    import os
    from hybriddesign import review_box
    if not folder:
        return ()
    return [p.get("key") for p in review_box.read_json(os.path.join(folder, review_box.REVIEW_FILE)).get("parts") or []]


def _save_only(dock, keys):
    dock.scene.clear_marks()
    dock._redraw_marks(keys)
    try:
        return save_task(dock, keys)
    finally:
        dock.scene.clear_marks()
        dock._redraw_marks()


def save_for(dock, session):
    numbers = _marked_numbers(dock)
    others = [] if session.LEAD else [dock.parts[i].key for i in numbers
                                      if dock.parts[i].owner.get("doc", "") != session.doc_name]
    if others:
        _save_only(dock, [dock.parts[i].key for i in numbers if dock.parts[i].key not in others])
    else:
        save_task(dock)
    return others


def closed(folder, rejected=True):
    import os
    from hybriddesign import review_box
    from hybriddesign.gui import agent_task
    try:
        data = review_box.read_json(os.path.join(folder, review_box.REVIEW_FILE))
    except (OSError, ValueError):
        return False
    if agent_task.status_of(data) == "rejected":
        return rejected
    return agent_task.status_of(data) == "accepted" or data.get("status") in ("fixed", "withdrawn")


def _same_task(dock):
    import os
    from hybriddesign import review_box
    folder = dock.last_saved
    if not folder or not os.path.isfile(os.path.join(folder, review_box.REVIEW_FILE)) or closed(folder):
        return None
    try:
        r = review_box.read_json(os.path.join(folder, review_box.REVIEW_FILE))
    except (OSError, ValueError):
        return None
    keys = set(p.get("key") for p in r.get("parts") or [])

    return folder if r.get("kind") == KIND and (keys or r.get("assembly")) and keys <= set(pv.key for pv in dock.parts) \
        else None


def _pin(dock, doc, only=None):
    from hybriddesign.gui import review
    if doc is None:
        return None
    b = dock.scene.bound_box(_marked_numbers(dock, only))
    return {"doc": doc.Name, "file": doc.FileName or "", "doc_uid": review.doc_uid(doc),
            "point": [round(b.Center.x, 4), round(b.Center.y, 4), round(b.ZMax, 4)]}


def parts_in(doc):
    out = []

    def take(root, group):
        for child in group:
            if root is None and not getattr(child, "Visibility", True):
                continue
            top = root or child
            path = [] if root is None else [child.Name]
            obj = child.getLinkedObject(True) if child.isDerivedFrom("App::Link") else child
            if obj is None or obj is child and child.isDerivedFrom("App::Link"):
                continue
            if _is_body(obj):
                if getattr(obj, "Tip", None) is not None:
                    out.append(_Shown(top, obj, _join(path + [obj.Tip.Name]), _join(path)))
            elif _is_solid_part(obj):
                out.append(_Shown(top, obj, _join(path), _join(path)))
            elif obj.isDerivedFrom("App::Part"):
                out.extend(_Shown(top, *found) for found in _expand(obj, path))
            elif root is None and obj.hasExtension("App::GroupExtension"):
                take(child, obj.Group)
    take(None, context.top_objects(doc))
    return out


def save_task(dock, only=None):
    from hybriddesign.gui import review, status
    numbers = _marked_numbers(dock, only)
    marked = [(dock.parts[i], dock.marksets[dock.parts[i].key]) for i in numbers]
    if not marked:
        dock.say("Nothing to save: draw a stroke or pin a note first")
        return None
    first = marked[0][0]
    top = _top_of(first)
    doc = top.Document if top is not None else App.listDocuments().get(first.owner.get("doc", ""))
    project = review.project_of(review.project_root(doc)) if doc is not None else review.current_project()
    title, text = _texts(marked)

    fields = dict(task_fields(marked), pin=_pin(dock, doc, only))
    pictures = _fit({"view.png": dock.scene.grab(numbers), "assembly.png": dock.scene.grab_around()})
    same = _same_task(dock)
    if same is not None:
        return _update_task(dock, same, pictures, title or "Task for the agent: %s" % first.label, text, fields)
    folder, rid = new_task(project, title or "Task for the agent: %s" % first.label, text, pictures, fields)
    dock.last_saved = folder
    dock.dirty = False
    App.Console.PrintLog("[HD] review: task %s saved in %s (%d task(s), %d note(s))\n"
                         % (rid, folder, sum(len(ms.tasks) for _p, ms in marked),
                            sum(len(ms.notes) for _p, ms in marked)))
    status.show("HybridDesign: Task saved: %s" % rid, 8000)
    dock.say("Task saved: %s" % rid)
    from hybriddesign.gui import review_window
    review_window.refresh_list(select=folder)
    return folder


def new_task(project, title, text, pictures, fields, by="user"):
    import os
    from hybriddesign import review_box
    from hybriddesign.gui import review
    box = review.project_box_of(project)
    rid = review_box.new_id()
    folder = os.path.join(box, rid)
    os.makedirs(folder)
    data = review_box.make_review(rid, text=text, title=title, category="geometry", kind=KIND, by=by,
                                  files=_write_pictures(folder, pictures), **fields)
    if project:
        data["project"] = review_box.project_entry(project)
        in_project = review_box.norm_path(box) != review_box.norm_path(review.box())
        data["project"]["box"] = "project" if in_project else "common"
        if in_project:
            review_box.remember_box(review.box(), box)
    review_box.write_json(os.path.join(folder, review_box.REVIEW_FILE), data)
    return folder, rid


def task_fields(marked):
    return {
        "task_marks": dict((pv.key, ms.to_json()) for pv, ms in marked),
        "parts": [{"key": pv.key, "label": pv.label, "owner": dict(pv.owner), "placement": list(pv.placement.A),
                   "source": list(pv.source) if pv.source else None, "signatures": _signatures(pv, ms)}
                  for pv, ms in marked],
        "capture": {"selection": [_entry(pv) for pv, _ms in marked]},
    }


def _fit(pictures):
    from PySide import QtCore
    return dict((name, img.scaledToWidth(VIEW_WIDTH, QtCore.Qt.SmoothTransformation) if img.width() > VIEW_WIDTH
                 else img) for name, img in pictures.items() if img is not None)


def _marked_numbers(dock, only=None):
    return [i for i, pv in enumerate(dock.parts) if (only is None or pv.key in only) and
            (dock.marksets[pv.key].tasks or dock.marksets[pv.key].notes)]


def _write_pictures(folder, pictures):
    import os
    for name, img in pictures.items():
        if not img.save(os.path.join(folder, name)):
            raise OSError("the picture %s was not written to %s" % (name, folder))
    return dict((name[:-4], name) for name in pictures)


def _written(data):
    if "written" in data:
        return data["written"] or ""
    marks = [m for ms in (data.get("task_marks") or {}).values() for m in (ms.get("tasks") or []) + (ms.get("notes") or [])]
    return "" if marks else data.get("text") or ""


def _update_task(dock, folder, pictures, title, text, fields):
    import os
    from hybriddesign import review_box
    from hybriddesign.gui import status, review_window
    path = os.path.join(folder, review_box.REVIEW_FILE)
    data = review_box.read_json(path)
    files = dict(data.get("files") or {}, **_write_pictures(folder, pictures))
    changes = dict(fields, title=title, text=text)
    written = _written(data)
    if written:
        changes.update(written=written, title=data.get("title") or title, text=written + ("\n\n" + text if text else ""))
        new = dict((p["key"], p) for p in fields["parts"])
        old = data.get("parts") or []
        kept = [p for p in old if p.get("key") not in new]
        changes["parts"] = [new.pop(p.get("key"), p) for p in old] + list(new.values())
        changes["task_marks"] = dict(((p["key"], {"part": p.get("owner"), "tasks": [], "notes": []}) for p in kept),
                                     **fields["task_marks"])
    edited = [k for k in ("title", "text", "task_marks", "parts", "capture", "pin") if changes[k] != data.get(k)]
    at = review_box.now_iso()
    data.update(changes, files=files)
    data.setdefault("history", []).append({"status": data.get("status", "new"), "at": at, "by": "user",
                                           "edit": edited, "note": "task edited in the review dock"})
    data["revision"] = int(data.get("revision") or 0) + 1
    data["edited"] = at
    review_box.write_json(path, data)
    dock.last_saved = folder
    dock.dirty = False
    App.Console.PrintLog("[HD] review: task %s updated in %s (%s)\n" % (data.get("id"), folder, ", ".join(edited)))
    status.show("HybridDesign: Task saved: %s" % data.get("id"), 8000)
    dock.say("Task saved: %s (updated)" % data.get("id"))
    review_window.refresh_list(select=folder)
    return folder


def load_task(folder):
    import os
    from hybriddesign import review_box, review_marks as rm
    from hybriddesign.gui import review, review_dock, review_scene
    from hybriddesign.gui.commands import report_hint
    data = review_box.read_json(os.path.join(folder, review_box.REVIEW_FILE))
    if data.get("kind") != KIND:
        raise ValueError("%s is a remark, not a task for the agent" % data.get("id"))
    parts, missing = [], []
    for p in data.get("parts") or []:
        owner = p.get("owner") or {}
        ref = {"doc": owner.get("doc", ""), "file": owner.get("file", ""), "doc_uid": owner.get("uid", "")}
        doc = review.document_of(ref, data)
        if doc is None and owner.get("file") and os.path.isfile(owner["file"]):
            App.Console.PrintLog("[HD] review: opening %s for task %s\n" % (owner["file"], data.get("id")))
            doc = App.openDocument(owner["file"])
        obj = doc.getObject(owner.get("object", "")) if doc is not None else None
        if obj is None:
            missing.append(p.get("label") or owner.get("object", "?"))
            continue
        placement, src = None, p.get("source")
        if src:
            sdoc = App.listDocuments().get(src[0])
            top = sdoc.getObject(src[1]) if sdoc is not None else None
            if top is not None:
                try:
                    placement = _placement(top, src[2])
                except Exception as exc:
                    App.Console.PrintLog("[HD] review: %s shown where it was saved (%s)\n" % (p.get("label"), exc))
        if placement is None and p.get("placement"):
            placement = App.Matrix(*p["placement"])
        pv = review_scene.part_view(obj, key=p["key"], placement=placement)
        pv.source = tuple(src) if src and placement is not None else None
        parts.append(pv)
    whole = data.get("assembly")
    if not parts and not whole:
        report_hint("The parts of task %s are not open" % data.get("id"), ", ".join(missing))
        return None
    review_dock.put_aside(folder)
    dock = review_dock.show(parts)
    dock.load_marks(dict((k, rm.MarkSet.from_json(v)) for k, v in (data.get("task_marks") or {}).items()))
    dock.last_saved = folder
    dock.dirty = False
    if parts:
        dock.scene.to_front()
    else:
        doc = review.document_of(whole, data)
        if doc is not None:
            Gui.setActiveDocument(doc.Name)
    dock.say("Task %s%s" % (data.get("id"), (" - not found: " + ", ".join(missing)) if missing else ""))
    from hybriddesign.gui import agent_task
    dock.attach_session(agent_task.session_for(folder))
    dock.bring_aside(folder)
    return dock
