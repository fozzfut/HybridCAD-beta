# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Review: a remark on the model or the program, made at any moment, kept in the review box (hybriddesign/review_box.py)."""
import os
import platform
import sys
import threading
import time

import FreeCAD as App

from hybriddesign import review_box
from hybriddesign.ops import review_element

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
HD_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAX_FIELDS = 200
MAX_STATE_OBJECTS = 200
_dialogs = []


def say(text):
    App.Console.PrintLog("[HD] review: %s\n" % text)


def box():
    custom = App.ParamGet(PREF).GetString("ReviewDir", "")
    return custom or review_box.default_box(App.getUserAppDataDir())


class Capture(object):
    def __init__(self, rid, directory):
        self.id = rid
        self.dir = directory
        self.shots = {}
        self.info = {}
        self.errors = {}
        self.step_ms = {}
        self.native = {}
        self.actions = None
        self.messages = []
        self.log_lines = None
        self.copies = {}
        self.copy_failed = {}
        self.project = None
        self.review = None
        self.save_error = None
        self._thread = None
        self._writers = []

    def pictures(self, timeout=10.0):
        writers, self._writers = self._writers, []
        for kind, name, thread, result in writers:
            thread.join(timeout)
            if thread.is_alive():
                self.errors[kind] = "the picture was still being written after %.0f s" % timeout
            elif result.get("ok"):
                self.shots[kind] = name
                continue
            else:
                self.errors[kind] = result.get("error") or "the picture was not written"
            say("%s not captured: %s" % (kind, self.errors[kind]))
        return dict(self.shots)

    def native_hashes(self, timeout=15.0):
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                self.errors["native_hashes"] = "still hashing after %.0f s" % timeout
        return dict(self.native)

    def discard(self):
        import shutil
        self.pictures()
        try:
            if os.path.isfile(os.path.join(self.dir, review_box.REVIEW_FILE)):
                return
            shutil.rmtree(self.dir, ignore_errors=True)
        except Exception:
            pass


def _step(cap, name, fn):
    t0 = time.perf_counter()
    try:
        return fn()
    except Exception as exc:
        cap.errors[name] = "%s: %s" % (type(exc).__name__, exc)
        say("%s not captured: %s" % (name, exc))
        return None
    finally:
        cap.step_ms[name] = round((time.perf_counter() - t0) * 1000.0, 1)


def _slowest(step_ms, n=3):
    top = sorted(step_ms.items(), key=lambda kv: -kv[1])[:n]
    return ", ".join("%s %.0f ms" % (name, ms) for name, ms in top)


def capture():
    from hybriddesign.gui import responsiveness
    t0 = time.perf_counter()
    rid = review_box.new_id()
    try:
        project = project_of(project_root(_context_document()))
    except Exception as exc:
        say("the project of the remark not found: %s" % exc)
        project = None
    directory = os.path.join(project_box_of(project), rid)
    os.makedirs(directory, exist_ok=True)
    cap = Capture(rid, directory)
    cap.project = project
    _step(cap, "window", lambda: _shot_window(cap))
    _step(cap, "view", lambda: _shot_view(cap))
    info = cap.info
    info["selection"] = _step(cap, "selection", _selection) or []

    _step(cap, "copies", lambda: _copy(cap, documents_to_copy(info["selection"]), "docs"))
    info["preselection"] = _step(cap, "preselection", _preselection)
    info["panel"] = _step(cap, "panel", _panel)
    info["edit"] = _step(cap, "edit", _in_edit)
    info["environment"] = _step(cap, "environment", _environment)
    info["documents"] = _step(cap, "documents", _documents) or []
    info["versions"] = _step(cap, "versions", _versions)
    _step(cap, "actions", lambda: _actions(cap))
    _step(cap, "log", lambda: _log_tail(cap))
    home = App.getHomePath()
    cache = os.path.join(box(), ".cache", "native-hashes.json")

    def work():
        try:
            cap.native.update(review_box.native_hashes(home, cache))
        except Exception as exc:
            cap.errors["native_hashes"] = str(exc)
    cap._thread = threading.Thread(target=work, name="hd-review-hashes", daemon=True)
    cap._thread.start()
    ms = (time.perf_counter() - t0) * 1000.0
    info["capture_ms"] = round(ms, 1)
    info["capture_steps_ms"] = dict(cap.step_ms)
    try:
        responsiveness.record("HD_Review", "capture", ms, note=_slowest(cap.step_ms))
    except Exception:
        pass
    return cap


def _main_window():
    import FreeCADGui as Gui
    return Gui.getMainWindow()


def _offscreen():
    from PySide import QtGui
    return QtGui.QGuiApplication.platformName() in ("offscreen", "minimal")


def _shot_window(cap):
    from PySide import QtGui
    mw = _main_window()
    image = None
    if not _offscreen() and mw.isVisible() and not mw.isMinimized():
        screen = mw.screen() if hasattr(mw, "screen") else QtGui.QGuiApplication.primaryScreen()
        pixmap = screen.grabWindow(int(mw.winId()))
        if not pixmap.isNull():
            image = pixmap
    if image is None:
        image = mw.grab()
    if image.isNull():
        raise RuntimeError("the window gave an empty picture")
    _write_picture(cap, "window", "screenshot-window.png", image.toImage())


def _write_picture(cap, kind, name, image):
    path = os.path.join(cap.dir, name)
    result = {}

    def write():
        try:
            result["ok"] = bool(image.save(path, "PNG"))
        except Exception as exc:
            result["error"] = "%s: %s" % (type(exc).__name__, exc)
    thread = threading.Thread(target=write, name="hd-review-%s-png" % kind, daemon=True)
    cap._writers.append((kind, name, thread, result))
    thread.start()


def _active_view():
    import FreeCADGui as Gui
    gdoc = Gui.ActiveDocument
    if gdoc is None:
        return None
    view = gdoc.ActiveView
    return view if view is not None and hasattr(view, "saveImage") else None


def _shot_view(cap):
    view = _active_view()
    if view is None:
        cap.errors["view"] = "no 3D view"
        return
    if _offscreen():
        cap.errors["view"] = "not measured: no screen (offscreen platform)"
        return
    w, h = view.getSize()
    path = os.path.join(cap.dir, "screenshot-view.png")
    view.saveImage(path.replace("\\", "/"), int(w), int(h), "Current")
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise RuntimeError("saveImage wrote nothing")
    cap.shots["view"] = "screenshot-view.png"


def _vec(v):
    try:
        return [round(float(v.x), 6), round(float(v.y), 6), round(float(v.z), 6)]
    except AttributeError:
        return [round(float(x), 6) for x in v]


def _label_path(top, sub):
    labels = [top.Label]
    try:
        for obj in top.getSubObjectList(review_element.object_path(sub))[1:]:
            labels.append(obj.Label)
    except Exception:
        pass
    return " > ".join(labels)


def element_entry(top, sub, point=None):
    doc = top.Document
    entry = {"doc": doc.Name, "doc_label": doc.Label, "file": doc.FileName, "doc_uid": doc_uid(doc),
             "object": top.Name, "object_label": top.Label, "sub": sub, "path_labels": _label_path(top, sub),
             "point": _vec(point) if point is not None else None}
    element = review_element.element_of(sub)
    entry["element"] = element

    entry["sub_short"] = review_element.short_subname(sub)
    entry["element_mapped"] = review_element.split(sub)[1] if element else ""
    owner, owner_doc = review_element.owner_of(top, sub)
    entry["owner"] = {"doc": owner_doc.Name, "doc_label": owner_doc.Label, "file": owner_doc.FileName,
                      "doc_uid": doc_uid(owner_doc), "object": owner.Name, "object_label": owner.Label,
                      "type": owner.TypeId}
    try:
        entry["owner"]["state"] = list(owner.State)
    except Exception:
        pass
    if element:
        shape = review_element.local_shape(owner)
        entry["signature"] = review_element.signature_of(shape, element) if shape is not None else None
    if entry["point"] is None:
        entry["point"] = _center_of(top, sub)
        entry["point_from"] = "center"
    else:
        entry["point_from"] = "click"
    return entry


def doc_uid(doc):
    try:
        return str(doc.Uid or "")
    except Exception:
        return ""


def document_of(ref, review=None):
    found = [doc for name, doc in App.listDocuments().items()
             if review_box.same_document(ref, name, doc.FileName, doc_uid(doc), review)]
    found.sort(key=lambda d: d.Name != (ref or {}).get("doc"))
    return found[0] if found else None


def _center_of(top, sub):
    try:
        import Part
        shape = Part.getShape(top, sub, needSubElement=bool(review_element.element_of(sub)),
                              noElementMap=True)
        if shape is not None and not shape.isNull():
            return _vec(shape.BoundBox.Center)
    except Exception:
        pass
    return None


def _selection():
    import FreeCADGui as Gui
    out = []
    for sel in Gui.Selection.getSelectionEx("*", 0):
        top = sel.Object
        subs = list(sel.SubElementNames) or [""]
        points = list(sel.PickedPoints)
        for i, sub in enumerate(subs):
            point = points[i] if i < len(points) else None
            try:
                out.append(element_entry(top, sub, point))
            except Exception as exc:
                out.append({"doc": sel.DocumentName, "object": sel.ObjectName, "sub": sub,
                            "error": "%s: %s" % (type(exc).__name__, exc)})
    return out


def _preselection():
    import FreeCADGui as Gui
    pre = Gui.Selection.getPreselection()
    if pre is None or not getattr(pre, "ObjectName", ""):
        return None
    out = {"doc": pre.DocumentName, "object": pre.ObjectName, "sub": list(pre.SubElementNames)}
    try:
        out["points"] = [_vec(p) for p in pre.PickedPoints]
    except Exception:
        pass
    return out


def form_fields(widget, limit=MAX_FIELDS):
    from PySide import QtWidgets
    out = []
    if widget is None:
        return out
    for w in widget.findChildren(QtWidgets.QWidget):
        if len(out) >= limit:
            break
        try:
            if not w.isVisible():
                continue
            item = None
            if isinstance(w, QtWidgets.QLabel):
                text = w.text().strip()
                if text and len(text) <= 400:
                    item = {"kind": "label", "text": text}
            elif isinstance(w, QtWidgets.QAbstractSpinBox):
                item = {"kind": "number", "value": w.text()}
            elif isinstance(w, QtWidgets.QLineEdit):
                if isinstance(w.parentWidget(), QtWidgets.QAbstractSpinBox):
                    continue
                item = {"kind": "text", "value": w.text()}
            elif isinstance(w, QtWidgets.QComboBox):
                item = {"kind": "choice", "value": w.currentText()}
            elif isinstance(w, (QtWidgets.QCheckBox, QtWidgets.QRadioButton)):
                item = {"kind": "check", "text": w.text(), "value": w.isChecked()}
            elif isinstance(w, QtWidgets.QAbstractButton) and w.isCheckable():
                item = {"kind": "toggle", "text": w.text() or w.toolTip()[:80], "value": w.isChecked()}
            elif isinstance(w, QtWidgets.QListWidget):
                item = {"kind": "list", "value": [w.item(i).text() for i in range(min(w.count(), 50))]}
            elif isinstance(w, QtWidgets.QAbstractButton) and w.text():
                item = {"kind": "button", "text": w.text(), "enabled": w.isEnabled()}
            if item is not None:
                if w.objectName():
                    item["name"] = w.objectName()
                out.append(item)
        except RuntimeError:
            continue
    return out


def _panel():
    import FreeCADGui as Gui
    if not Gui.Control.activeDialog():
        return None
    out = {"open": True}
    try:
        from hybriddesign.gui.panels import base as panels_base
        panel = panels_base.active_panel()
    except Exception:
        panel = None
    form = None
    if panel is not None:
        out["hd"] = {"class": type(panel).__name__, "title": getattr(panel, "title", ""),
                     "command": (getattr(panel, "ctx", None) or {}).get("command"),
                     "doc": getattr(getattr(panel, "doc", None), "Name", None)}
        try:
            out["hd"]["status"] = panel.status.text()
        except Exception:
            pass
        form = panel.form
    try:
        from hybriddesign.gui import panel_keys
        view = panel_keys._task_view(panel)
    except Exception:
        view = None
    root = view if view is not None else form
    if root is not None:
        from PySide import QtWidgets
        titles = []
        for w in root.findChildren(QtWidgets.QWidget):
            try:
                if w.isVisible() and w.inherits("Gui::TaskView::TaskBox") and w.windowTitle():
                    titles.append(w.windowTitle())
            except RuntimeError:
                continue
        out["titles"] = titles
        out["fields"] = form_fields(root)
    return out


def _in_edit():
    import FreeCADGui as Gui
    gdoc = Gui.ActiveDocument
    if gdoc is None:
        return None
    vp = gdoc.getInEdit()
    if vp is None:
        return None
    obj = vp.Object
    out = {"doc": obj.Document.Name, "object": obj.Name, "label": obj.Label, "type": obj.TypeId}
    if obj.TypeId.startswith("Sketcher::"):
        out["geometry"] = int(getattr(obj, "GeometryCount", 0) or 0)
        out["constraints"] = int(getattr(obj, "ConstraintCount", 0) or 0)
    return out


def _environment():
    import FreeCADGui as Gui
    from PySide import QtGui
    mw = _main_window()
    out = {"workbench": Gui.activeWorkbench().name(), "active_document": getattr(App.ActiveDocument, "Name", None),
           "window": [mw.width(), mw.height()], "device_pixel_ratio": float(mw.devicePixelRatioF()),
           "platform": platform.platform(), "qt_platform": QtGui.QGuiApplication.platformName()}
    view = _active_view()
    if view is not None:
        out["view_size"] = list(view.getSize())
        try:
            cam = view.getCameraNode()
            out["camera"] = {"type": view.getCameraType(), "position": list(cam.position.getValue().getValue())}
        except Exception:
            pass
    return out


def _documents():
    import FreeCADGui as Gui
    out = []
    for name, doc in App.listDocuments().items():
        gdoc = Gui.getDocument(name)
        item = {"doc": name, "label": doc.Label, "file": doc.FileName, "partial": bool(getattr(doc, "Partial", False)),
                "temporary": bool(getattr(doc, "Temporary", False)),
                "modified": bool(gdoc.Modified) if gdoc is not None else None, "objects": len(doc.Objects)}
        bad = []
        for obj in doc.Objects:
            try:
                state = obj.State
            except Exception:
                continue
            flags = [s for s in state if s in ("Invalid", "Touched", "Error", "Restore", "Recompute")]
            if flags:
                bad.append({"object": obj.Name, "label": obj.Label, "state": flags})
                if len(bad) >= MAX_STATE_OBJECTS:
                    item["state_truncated"] = True
                    break
        item["not_up_to_date"] = bad
        out.append(item)
    return out


def _versions():
    from hybriddesign import VERSION, build_info
    out = {"hybriddesign": VERSION, "hybriddesign_build": build_info.describe(HD_DIR),
           "freecad": list(App.Version()), "python": sys.version.split()[0], "session": review_box.SESSION_ID,
           "session_started": review_box.SESSION_STARTED}
    try:
        import Part
        out["occt"] = Part.OCC_VERSION
    except Exception:
        pass
    try:
        from PySide import QtCore
        out["qt"] = QtCore.qVersion()
    except Exception:
        pass
    return out


RESPONSES = 100


def _fast(responsiveness, record):
    return str(responsiveness.PHASE_CLASS.get(record.phase, "")).startswith("R1") and record.ms <= record.budget


def responses(records=None):
    from hybriddesign.gui import responsiveness
    kept = [r for r in list(responsiveness.RECORDS if records is None else records)
            if not _fast(responsiveness, r)]
    return [{"t": review_box._iso(r.t), "tool": r.tool, "phase": r.phase, "ms": round(r.ms, 1),
             "budget": r.budget, "missed": r.ms > r.budget} for r in kept[-RESPONSES:]]


def _actions(cap):
    from hybriddesign.gui import review_journal
    data = {"session": review_box.SESSION_ID, "journal_started": review_journal.installed(),
            "actions": review_journal.journal().dump(), "dropped": review_journal.journal().dropped,
            "responses": responses()}
    cap.info["actions_count"] = len(data["actions"])
    cap.actions = data


def log_path():
    return App.ConfigGet("LoggingFileName") or ""


def _log_tail(cap):
    path = log_path()
    lines = review_box.tail_lines(path) if path else []
    cap.log_lines = lines
    msgs = review_box.messages_of(lines)
    cap.info["log"] = {"lines": len(lines), "messages": len(msgs), "logging": bool(path)}
    cap.messages = [{"tail_line": i + 1, "text": line} for i, line in msgs]


def project_boxes_enabled():
    return App.ParamGet(PREF).GetBool("ReviewProjectBoxes", True)


def _open_docs():
    return [d for d in App.listDocuments().values() if not getattr(d, "Temporary", False)]


def _deps(doc):
    try:
        return [d for d in doc.getDependentDocuments(True) if d is not doc]
    except Exception:
        return []


def project_root(doc):
    if doc is None:
        return None
    docs = _open_docs()
    deps = {d.Name: _deps(d) for d in docs}
    used = {x.Name for name in deps for x in deps[name]}
    roots = [d for d in docs if d.Name not in used]
    if any(d is doc for d in roots):
        return doc
    holding = [r for r in roots if any(x is doc for x in deps.get(r.Name, []))]
    if len(holding) == 1:
        return holding[0]
    active = App.ActiveDocument
    for r in holding:
        if r is active:
            return r
    return doc


def project_of(root):
    if root is None:
        return None
    docs = [root] + _deps(root)
    return review_box.make_project(root.FileName, doc_uid(root), root.Name, root.Label,
                                   files=[d.FileName for d in docs if d.FileName],
                                   uids=[doc_uid(d) for d in docs if not d.FileName])


def current_project():
    return project_of(project_root(App.ActiveDocument))


def project_box_of(project):
    if project and project.get("file") and project_boxes_enabled():
        return review_box.project_box(project["file"])
    return box()


def all_boxes():
    common = box()
    out = [common]
    for d in _open_docs():
        if d.FileName:
            path = review_box.project_box(d.FileName)
            if os.path.isdir(path):
                out.append(path)
    out.extend(review_box.known_boxes(common))
    return review_box.unique_boxes(out)


def _context_document():
    try:
        import FreeCADGui as Gui
        for sel in Gui.Selection.getSelectionEx("*", 0):
            if sel.Document is not None:
                return sel.Document
    except Exception:
        pass
    return App.ActiveDocument


def adopt_project(root, legacy=True):
    if root is None or not root.FileName or not project_boxes_enabled():
        return 0
    try:
        moved = review_box.adopt(box(), project_of(root), legacy=legacy)
    except Exception as exc:
        say("remarks not moved to the box of %s: %s" % (root.Label, exc))
        return 0
    if moved:
        say("%d remark(s) moved from the common box to %s" % (len(moved), review_box.project_box(root.FileName)))
        _tell("HybridDesign: %d remark(s) moved to the project's box (.reviews next to %s)"
              % (len(moved), os.path.basename(root.FileName)))
    return len(moved)


def move_to_project(dirs, project=None):
    project = project or current_project()
    if not project or not project.get("file"):
        raise ValueError("the project has no file yet: save its main document first")
    dest = review_box.project_box(project["file"])
    out = []
    for d in dirs:
        entry = dict(review_box.project_entry(project), box="project")
        out.append(review_box.move_review(d, dest, by="user", note="moved to the project %s by the user"
                                          % os.path.basename(project["file"]), project=entry))
    review_box.remember_box(box(), dest)
    MARKERS.refresh()
    return out


def _tell(text):
    try:
        from hybriddesign.gui import status
        status.show(text, 8000)
    except Exception:
        pass


def _closure(doc):
    return [doc] + _deps(doc)


def _partial(doc):
    try:
        return bool(doc.Partial)
    except Exception:
        return False


def _file_name(ref):
    return os.path.basename((ref.get("file") or "").replace("\\", "/")) or ref.get("doc_label") or ref.get("doc") \
        or "?"


def _meta_of(path):
    want = review_box.norm_path(path)
    for d in App.listDocuments().values():
        if d.FileName and review_box.norm_path(d.FileName) == want:
            try:
                return dict(d.Meta or {})
            except Exception:
                return {}
    return review_box.fcstd_meta(path)


def _copy_of(doc, owner):
    if not doc.FileName and not owner.get("doc_uid"):
        return False
    try:
        meta = dict(doc.Meta or {})
    except Exception:
        return False
    chain = review_box.ancestry(meta, os.path.dirname(doc.FileName or ""), read_meta=_meta_of)
    return review_box.descends(chain, owner.get("file") or "", owner.get("doc_uid") or "")


def entry_state(e, review, elements=False):
    if e.get("error") or not e.get("object"):
        return None
    ctx = document_of(e, review)
    if ctx is None:
        return None
    owner = e.get("owner") or {}
    odoc = document_of(owner, review) if owner else ctx
    name = owner.get("object") or e.get("object")
    what = "%s of %s" % (owner.get("object_label") or name, _file_name(owner or e))
    gone_why = "%s is no longer in %s" % (_file_name(owner), _file_name(e))
    closure = _closure(ctx)
    original = odoc is not None and any(d is odoc for d in closure)
    copies = [d for d in closure if d is not odoc and owner and _copy_of(d, owner)]

    partial = _partial(ctx)
    if (odoc is None or (partial and not original)) and not copies:
        gdoc = None
        try:
            import FreeCADGui as Gui
            gdoc = Gui.getDocument(ctx.Name)
        except Exception:
            pass
        modified = False if partial else bool(gdoc.Modified) if gdoc is not None else True
        if owner.get("file") and ctx.FileName and not modified:
            files = review_box.project_files(ctx.FileName)
            if review_box.norm_path(owner["file"]) not in files:
                on_disk = review_box.project_copies(ctx.FileName, owner["file"], owner.get("doc_uid") or "", files)
                if not on_disk:
                    return {"state": review_box.GONE, "why": gone_why}
                return {"state": review_box.ALIVE, "element": None, "checked": False, "copies": on_disk,
                        "original": False}
            original = odoc is not None
        if not original:
            return {"state": review_box.UNKNOWN, "why": "%s is not open" % _file_name(owner) if odoc is None
                    else "%s is loaded only in part" % _file_name(e)}
    holders = ([odoc] if original else []) + copies
    if not holders:
        return {"state": review_box.GONE, "why": gone_why}
    found = [d.getObject(name) for d in holders]
    found = [o for o in found if o is not None]
    if not found and any(_partial(d) for d in holders):
        return {"state": review_box.UNKNOWN, "why": "%s is loaded only in part" % _file_name(owner or e)}
    if not found:
        return {"state": review_box.GONE, "why": "%s was deleted" % what}
    state = {"state": review_box.ALIVE, "element": None, "checked": False,
             "copies": [d.FileName for d in copies if d.FileName], "original": original}
    sig = e.get("signature")
    if elements and e.get("element") and sig:
        state["checked"] = True
        try:
            shape = review_element.local_shape(found[0])
            if shape is not None:
                state["element"] = review_element.compare(shape, e["element"], sig)
        except Exception as exc:
            say("element of %s not checked: %s" % (what, exc))
    return state


def _reading():
    try:
        return bool(App.isRestoring()) or any(doc.Restoring for doc in App.listDocuments().values())
    except Exception:
        return False


def sweep(reason="", elements=False):
    out = {"obsolete": [], "restored": [], "element": [], "copies": []}
    if not App.listDocuments():
        return out
    if _reading():
        later(reason or "a document read", elements=elements)
        return out
    for d, r in review_box.load_boxes(all_boxes()):
        status = r.get("status")
        if status not in review_box.OPEN_STATUSES and not review_box.auto_closed(r):
            continue
        entries = ((r.get("capture") or {}).get("selection")) or []
        if not entries:
            continue
        try:
            states = [entry_state(e, r, elements) for e in entries]
            copied = review_box.copies_action(r, states)
            if copied is not None:
                review_box.set_part_now(d, copied[1])
                out["copies"].append((d, copied[1]))
                r = review_box.read_json(os.path.join(d, review_box.REVIEW_FILE))
            action = review_box.sweep_action(r, states)
            if action is None:
                continue
            kind, data = action
            if kind == "obsolete":
                review_box.auto_obsolete(d, data)
                out["obsolete"].append((d, data))
            elif kind == "restore":
                review_box.auto_restore(d, data)
                out["restored"].append((d, data))
            elif kind == "element":
                review_box.set_element_now(d, data)
                out["element"].append((d, data))
        except Exception as exc:
            say("remark %s not looked at (%s): %s" % (os.path.basename(d), reason, exc))
    for d, data in out["copies"]:
        say("%s: %s (%s)" % (os.path.basename(d), review_box.copies_note(data), reason))
    if out["obsolete"] or out["restored"]:
        parts = []
        if out["obsolete"]:
            parts.append("%d remark(s) closed as obsolete: %s" % (len(out["obsolete"]), out["obsolete"][0][1]))
        if out["restored"]:
            parts.append("%d remark(s) open again: the part is back" % len(out["restored"]))
        text = "HybridDesign: " + "; ".join(parts)
        say("%s (%s)" % (text, reason))
        _tell(text)
    if any(out.values()):
        MARKERS.refresh()
        try:
            from hybriddesign.gui import review_window
            review_window.refresh_list()
        except Exception:
            pass
    return out


def _in_service():
    try:
        from hybriddesign.gui import review_journal
        return bool(review_journal.journal()._service)
    except Exception:
        return False


_later = {"sweep": False, "adopt": set(), "reason": set(), "elements": False}


def later(reason, adopt=None, ms=400, elements=False):
    if _in_service():
        return
    if adopt is not None:
        _later["adopt"].add(adopt)
    _later["reason"].add(reason)
    _later["elements"] = _later["elements"] or elements
    if _later["sweep"]:
        return
    _later["sweep"] = True

    def run():
        _later["sweep"] = False
        if _reading():
            later(reason, ms=ms)
            return
        names, reasons = set(_later["adopt"]), ", ".join(sorted(_later["reason"]))
        _later["adopt"].clear()
        _later["reason"].clear()
        check, _later["elements"] = _later["elements"] or "a document opened" in reasons, False
        try:
            for name in names:
                doc = App.listDocuments().get(name)
                if doc is not None:
                    adopt_project(project_root(doc))
            sweep(reasons, elements=check)
            if "a document opened" in reasons:
                from hybriddesign.gui import review_dock
                review_dock.documents_opened()
        except Exception as exc:
            say("remarks not looked at after %s: %s" % (reasons, exc))
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(ms, run)
    except Exception:
        _later["sweep"] = False


def anchor_of(entries):
    for e in entries or []:
        if e.get("point") and not e.get("error"):
            return {"doc": e["doc"], "doc_label": e.get("doc_label"), "file": e.get("file"),
                    "doc_uid": e.get("doc_uid", ""), "object": e["object"], "sub": e.get("sub", ""),
                    "point": e["point"], "element": e.get("element", "")}
    return None


def documents_to_copy(entries, all_open=False):
    docs = []

    def add(doc):
        if doc is not None and all(doc is not d for d in docs):
            docs.append(doc)
    for e in entries or []:
        owner = (e.get("owner") or {}).get("doc") or e.get("doc")
        add(App.listDocuments().get(owner))
    if not docs:
        add(App.ActiveDocument)
    if all_open:
        import FreeCADGui as Gui
        for name, doc in App.listDocuments().items():
            gdoc = Gui.getDocument(name)
            try:
                viewed = gdoc is not None and bool(gdoc.mdiViewsOfType("Gui::View3DInventor"))
            except Exception:
                viewed = False
            if viewed and not getattr(doc, "Temporary", False):
                add(doc)
    return docs


def service(reason):
    try:
        from hybriddesign.gui import review_journal
        return review_journal.journal().service(reason)
    except Exception as exc:
        say("the journal does not mark the box's own work: %s" % exc)
        import contextlib
        return contextlib.nullcontext()


def _copy(cap, docs, sub):
    with service("copy"):
        done, failed = review_element.copy_documents(docs, os.path.join(cap.dir, *sub.split("/")))
    for name, item in done.items():
        item["path"] = sub + item["path"][len("docs"):]
        cap.copies.setdefault(name, item)
    cap.copy_failed.update(failed)


def check_elements(entries, copies, directory):
    for e in entries or []:
        if not e.get("element"):
            continue
        sig = e.get("signature")
        owner = e.get("owner") or {}
        copy = copies.get(owner.get("doc"))
        if not sig:
            e["element_check"] = "not_checked"
            e["element_check_reason"] = "no signature of the element"
            continue
        if copy is None:
            e["element_check"] = "not_checked"
            e["element_check_reason"] = "no copy of %s" % owner.get("doc_label", owner.get("doc"))
            continue
        path = os.path.join(directory, *copy["path"].split("/"))
        with service("check"):
            verdict = review_element.check_in_copy(path, owner["object"], e["element"], sig)
        e["copy"] = copy["path"]
        e.update(verdict)
        if verdict.get("element_check") != "ok":
            say("%s of %s: %s" % (e["element"], owner.get("object_label"), verdict.get("warning")
                                  or verdict.get("reason")))


def save(cap, text="", title="", category="other", severity="normal", annotated=None, all_open=False, pin=True,
         marks=None):
    cap.pictures()
    entries = cap.info.get("selection") or []
    if all_open:
        extra = [d for d in documents_to_copy(entries, True) if d.Name not in cap.copies]
        if extra:
            try:
                _copy(cap, extra, "docs/all-open")
            except Exception as exc:
                cap.copy_failed["*"] = "%s: %s" % (type(exc).__name__, exc)
    copies, failed = cap.copies, cap.copy_failed
    try:
        check_elements(entries, copies, cap.dir)
    except Exception as exc:
        cap.errors["element_check"] = "%s: %s" % (type(exc).__name__, exc)
    files = {"screenshots": dict(cap.shots)}
    for kind, image in (annotated or {}).items():
        name = "annotated-%s.png" % kind
        if image is not None and image.save(os.path.join(cap.dir, name), "PNG"):
            files.setdefault("annotated", {})[kind] = name
    actions = dict(cap.actions or {})
    actions["messages"] = list(cap.messages)
    if actions:
        review_box.write_json(os.path.join(cap.dir, "actions.json"), actions)
        files["actions"] = "actions.json"
    lines = cap.log_lines
    if lines is not None:
        with open(os.path.join(cap.dir, "freecad-tail.log"), "wt", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
        files["log_tail"] = "freecad-tail.log"
    versions = dict(cap.info.get("versions") or {})
    versions["native"] = cap.native_hashes()
    info = dict(cap.info)
    info["versions"] = versions
    review = review_box.make_review(
        cap.id, text=text, title=title, category=category, severity=severity,
        capture=info, files=files, documents_copied=copies, documents_not_copied=failed,
        anchor=anchor_of(entries) if pin else None, capture_errors=dict(cap.errors))
    if marks:
        review["marks"] = {k: v for k, v in marks.items() if v and v.get("marks") and k in files.get("annotated", {})}
    if cap.project:
        review["project"] = review_box.project_entry(cap.project)
        in_project = review_box.norm_path(os.path.dirname(cap.dir)) != review_box.norm_path(box())
        review["project"]["box"] = "project" if in_project else "common"
        if in_project:
            review_box.remember_box(box(), os.path.dirname(cap.dir))
    checks = [e.get("element_check") for e in entries if e.get("element")]
    review["element_check"] = ("ok" if checks and all(c == "ok" for c in checks)
                               else (next((c for c in checks if c != "ok"), None) if checks else None))
    review_box.write_json(os.path.join(cap.dir, review_box.REVIEW_FILE), review)
    cap.review = review
    say("%s saved in %s (%d document copies, element check %s)" % (cap.id, cap.dir, len(copies),
                                                                     review["element_check"]))
    try:
        from hybriddesign.gui import status
        status.show("HybridDesign: remark %s saved" % cap.id, 6000)
    except Exception:
        pass
    MARKERS.refresh()
    return review


class Edit(object):
    def __init__(self, directory):
        self.dir = directory
        self.base = review_box.read_json(os.path.join(directory, review_box.REVIEW_FILE))
        self.id = self.base.get("id") or os.path.basename(os.path.normpath(directory))
        self.result = None
        self.save_error = None

    def selection(self):
        return (self.base.get("capture") or {}).get("selection") or []

    def can_pin(self):
        return bool(self.base.get("anchor") or anchor_of(self.selection()))


def _new_picture(directory, kind, revision):
    n = 0
    while True:
        name = "annotated-%s-r%d%s.png" % (kind, revision, "" if not n else "-%d" % n)
        if not os.path.exists(os.path.join(directory, name)):
            return name
        n += 1


def _save_picture(image, path):
    tmp = path + ".tmp"
    try:
        if not image.save(tmp, "PNG"):
            raise RuntimeError("the picture %s was not written" % os.path.basename(path))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def save_edit(ed, text, title, category, severity, pin=True, drawings=None, status=None):
    t0 = time.perf_counter()
    base = ed.base
    values = {"text": text, "title": review_box.title_of(title, text), "category": category, "severity": severity}
    if pin:
        values["anchor"] = base.get("anchor") or anchor_of(ed.selection())
    else:
        values["anchor"] = None
    made = []
    if drawings:
        import copy
        files = copy.deepcopy(base.get("files") or {})
        marks = copy.deepcopy(base.get("marks") or {})
        revision = int(base.get("revision") or 0) + 1
        for kind, (image, entry) in sorted(drawings.items()):
            annotated = files.setdefault("annotated", {})
            if image is None:
                annotated.pop(kind, None)
                marks.pop(kind, None)
            else:
                name = _new_picture(ed.dir, kind, revision)
                _save_picture(image, os.path.join(ed.dir, name))
                made.append(name)
                annotated[kind] = name
                marks[kind] = entry
            if not annotated:
                files.pop("annotated", None)
        values["files"] = files
        values["marks"] = marks or None
    base_view = dict(base)
    base_view["title"] = review_box.title_of(base.get("title"), base.get("text", ""))
    changes = review_box.changed_fields(base_view, values)
    try:
        review, edited = review_box.edit_review(ed.dir, changes, by="user")
    except Exception:
        for name in made:
            try:
                os.remove(os.path.join(ed.dir, name))
            except OSError:
                pass
        raise
    if not edited:
        for name in made:
            try:
                os.remove(os.path.join(ed.dir, name))
            except OSError:
                pass
    if status is not None and status != review.get("status"):
        if status == review_box.WITHDRAWN:
            review = review_box.withdraw(ed.dir, by="user")
        elif review.get("status") == review_box.WITHDRAWN:
            review = review_box.restore(ed.dir, by="user")
        edited = edited + ["status"]
    ed.result = (review, edited)
    ms = (time.perf_counter() - t0) * 1000.0
    say("%s edited (%s), revision %s, %.0f ms" % (ed.id, ", ".join(edited) or "nothing changed",
                                                review.get("revision", 0), ms))
    if edited:
        try:
            from hybriddesign.gui import status as status_bar
            status_bar.show("HybridDesign: remark %s edited" % ed.id, 6000)
        except Exception:
            pass
        MARKERS.refresh()
    return review, edited


def run_edit(directory):
    from hybriddesign.gui import review_window
    want = os.path.normcase(os.path.abspath(directory))
    for d in _dialogs:
        ed = getattr(d, "edit", None)
        if ed is not None and os.path.normcase(os.path.abspath(ed.dir)) == want:
            d.show()
            d.raise_()
            d.activateWindow()
            return d
    dialog = review_window.ReviewDialog(edit=Edit(directory))
    _dialogs.append(dialog)
    dialog.finished_with = lambda d=dialog: _dialogs.remove(d) if d in _dialogs else None
    dialog.show()
    dialog.raise_()
    return dialog


def run_review():
    cap = capture()
    from hybriddesign.gui import review_window
    dialog = review_window.ReviewDialog(cap)
    _dialogs.append(dialog)
    dialog.finished_with = lambda d=dialog: _dialogs.remove(d) if d in _dialogs else None
    dialog.show()
    dialog.raise_()
    return dialog


def run_list():
    from hybriddesign.gui import review_window
    return review_window.show_list()


def open_review(directory):
    from hybriddesign.gui import review_window
    try:
        if review_box.read_json(os.path.join(directory, review_box.REVIEW_FILE)).get("kind") == "agent_task":
            from hybriddesign.gui import review_task
            return review_task.load_task(directory)
    except (OSError, ValueError) as exc:
        say("the pin's task not read: %s" % exc)
    return review_window.show_list(select=directory)


def agent_pins_enabled():
    return App.ParamGet(PREF).GetBool("AgentPins", True)


def markers_enabled():
    return App.ParamGet(PREF).GetBool("ReviewMarkers", True)


def set_markers_enabled(on):
    App.ParamGet(PREF).SetBool("ReviewMarkers", bool(on))
    MARKERS.refresh()


NODE_NAME = "HD_ReviewMarkers"
REMARK_RGB = (0.27, 0.35, 0.39)
PIN_PX = 10


class Markers(object):
    def __init__(self):
        self.bubbles = []
        self.views = {}
        self._observer = None

    def install(self):
        if self._observer is None:
            from hybriddesign import main_thread
            self._observer = _MarkerWatch()
            main_thread.add_app_observer(self._observer)

    def uninstall(self):
        self.clear()
        if self._observer is not None:
            from hybriddesign import main_thread
            main_thread.remove_app_observer(self._observer)
            self._observer = None

    def clear(self, doc_name=None):
        for bub in list(self.bubbles):
            if doc_name is None or bub.doc_name == doc_name:
                bub.close()
                self.bubbles.remove(bub)
        for name in list(self.views) if doc_name is None else [doc_name]:
            for view, node, callback, _pins, _texts in self.views.pop(name, []):
                try:
                    view.getSceneGraph().removeChild(node)
                except Exception:
                    pass
                try:
                    from pivy import coin
                    view.removeEventCallbackPivy(coin.SoMouseButtonEvent.getClassTypeId(), callback)
                except Exception:
                    pass

    def pins_for(self, doc, reviews):
        from hybriddesign.gui import agent_task
        out = []
        for d, review in reviews:
            if review.get("kind") == "agent_task":
                pin, state = review.get("pin"), agent_task.status_of(review)
                if (pin and pin.get("point") and state in agent_task.PIN_RGB
                        and review.get("status") in review_box.OPEN_STATUSES
                        and review_box.same_document(pin, doc.Name, doc.FileName, doc_uid(doc), review)):
                    word = "[question] " if state == "waiting" and (review.get("agent") or {}).get("question") \
                        else agent_task.PIN_WORD[state]
                    label = (review.get("parts") or [{}])[0].get("label") or ""
                    out.append((pin["point"], d, word + label + ": " + (review.get("title") or review.get("id")),
                                agent_task.PIN_RGB[state], bubble_text(word + (label or review.get("title") or ""))))
                continue
            anchor = review.get("anchor")
            if not anchor or review.get("status") not in review_box.OPEN_STATUSES or not anchor.get("point"):
                continue

            if review_box.same_document(anchor, doc.Name, doc.FileName, doc_uid(doc), review):
                title = review.get("title") or review.get("id")
                out.append((anchor["point"], d, title, REMARK_RGB, bubble_text(title)))
        return out

    def refresh(self):
        self.clear()
        remarks, agents = markers_enabled(), agent_pins_enabled()
        if not remarks and not agents:
            return 0
        try:
            import FreeCADGui as Gui
        except Exception:
            return 0

        reviews = [(d, r) for d, r in review_box.load_boxes(all_boxes())
                   if (remarks and r.get("anchor") and r.get("kind") != "agent_task")
                   or (agents and r.get("pin") and r.get("kind") == "agent_task")]
        if not reviews:
            return 0
        shown = 0
        for name, doc in App.listDocuments().items():
            pins = self.pins_for(doc, reviews)
            if not pins:
                continue
            gdoc = Gui.getDocument(name)
            if gdoc is None:
                continue
            try:
                views = gdoc.mdiViewsOfType("Gui::View3DInventor")
            except Exception:
                views = []
            for view in views:
                try:
                    self._attach(name, view, pins)
                    shown += len(pins)
                except Exception as exc:
                    say("pins not shown in %s: %s" % (name, exc))
        return shown

    def _attach(self, doc_name, view, pins):
        from pivy import coin
        node = coin.SoSeparator()
        node.setName(NODE_NAME)
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        node.addChild(pick)
        layer = coin.SoAnnotation()
        node.addChild(layer)
        texts = []
        dpr = _screen_ratio()
        for point, _d, title, rgb, _short in pins:
            pin = coin.SoSeparator()
            colour = coin.SoBaseColor()
            colour.rgb.setValue(*rgb)
            pin.addChild(colour)
            coords = coin.SoCoordinate3()
            coords.point.setValue(coin.SbVec3f(*point))
            pin.addChild(coords)
            marker = coin.SoMarkerSet()
            marker.markerIndex = coin.SoMarkerSet.CIRCLE_FILLED_9_9
            pin.addChild(marker)
            move = coin.SoTranslation()
            move.translation.setValue(coin.SbVec3f(*point))
            pin.addChild(move)
            label = (title or "")[:60]
            texts.append(label)
            layer.addChild(pin)
        view.getSceneGraph().addChild(node)
        targets = [(p[0], p[1]) for p in pins]
        callback = view.addEventCallbackPivy(coin.SoMouseButtonEvent.getClassTypeId(),
                                             lambda cb, v=view, t=targets: self._click(cb, v, t))
        self.views.setdefault(doc_name, []).append((view, node, callback, targets, texts))
        try:
            self.bubbles.append(PinBubbles(view, pins))
        except Exception as exc:
            say("pin labels not shown in %s: %s" % (doc_name, exc))

    def _click(self, cb, view, targets):
        from pivy import coin
        try:
            ev = cb.getEvent()
            if ev.getButton() != coin.SoMouseButtonEvent.BUTTON1 or ev.getState() != coin.SoButtonEvent.DOWN:
                return
            x, y = ev.getPosition().getValue()
            hit = self.hit(view, targets, x, y)
            if hit is None:
                return
            if self.handle_under(view, x, y):
                return
            cb.setHandled()
            from PySide import QtCore
            QtCore.QTimer.singleShot(0, lambda d=hit: open_review(d))
        except Exception as exc:
            say("a click on a pin was not read: %s" % exc)

    @staticmethod
    def handle_under(view, x, y):
        try:
            from hybriddesign.gui import handle_hover
            return handle_hover.handle_at(view, int(x), int(y)) is not None
        except Exception as exc:
            say("a handle under a pin was not looked for: %s" % exc)
            return False

    @staticmethod
    def hit(view, targets, x, y, radius=PIN_PX):
        from hybriddesign.gui import screen_size
        best, at = None, screen_size.projector(view) if targets else None
        for point, d in targets if at is not None else ():
            px, py = at(App.Vector(*point))
            dist = ((px - x) ** 2 + (py - y) ** 2) ** 0.5
            if dist <= radius and (best is None or dist < best[0]):
                best = (dist, d)
        return best[1] if best else None

    def shown(self, doc_name=None):
        out = []
        for name, items in self.views.items():
            if doc_name is None or name == doc_name:
                out.extend((view, pins) for view, _n, _c, pins, _t in items)
        return out

    def texts(self, doc_name=None):
        out = {}
        for name, items in self.views.items():
            if doc_name is None or name == doc_name:
                for _view, _n, _c, pins, texts in items:
                    for (_p, d), text in zip(pins, texts):
                        out[d] = text.strip()
        return out


def _screen_ratio():
    try:
        import FreeCADGui as Gui
        return float(Gui.getMainWindow().devicePixelRatioF()) or 1.0
    except Exception:
        return 1.0


BUBBLE_CHARS = 48


def bubble_text(text):
    text = " ".join((text or "").split())
    return text if len(text) <= BUBBLE_CHARS else text[:BUBBLE_CHARS - 1].rstrip() + "\u2026"


def free_place(x, y, w, h, taken, kept=None):
    near = [(9, -h - 6), (-w - 9, -h - 6), (9, 6), (-w - 9, 6)]
    far = [(dx, dy + step * k * (h + 4)) for k in range(1, 7) for step, row in ((-1, near[:2]), (1, near[2:]))
           for dx, dy in row]

    def free(place, room=0):
        left, top = x + place[0], y + place[1]
        return all(left + w + room <= a or a + c + room <= left or top + h + room <= b or b + d + room <= top
                   for a, b, c, d in taken)
    if kept in near and free(kept):
        return kept
    if kept in far and free(kept):
        return next((p for p in near if free(p, 8)), kept)
    return next((p for p in near + far if free(p)), near[0])


def bubble_style(rgb):
    light = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2] > 0.6
    fill = "rgb(%d,%d,%d)" % tuple(int(round(255 * c)) for c in rgb)
    ink = "#1b1f23" if light else "#ffffff"
    return ("QLabel{background:%s;color:%s;border:1px solid #263238;border-radius:7px;padding:2px 7px;"
            "font-weight:bold}" % (fill, ink))


class PinBubbles(object):
    def __init__(self, view, pins):
        from PySide import QtCore, QtWidgets
        self.view = view
        self.doc_name = None
        self.host = view.graphicsView().viewport()
        self.items = []
        for point, d, text, rgb, short in pins:
            label = QtWidgets.QLabel(short, self.host)
            label.setObjectName("HD_ReviewPinBubble")
            label.setStyleSheet(bubble_style(rgb))
            label.setCursor(QtCore.Qt.PointingHandCursor)
            label.setToolTip("Open: " + text)
            label.mousePressEvent = (lambda e, dd=d: QtCore.QTimer.singleShot(0, lambda: open_review(dd)))
            label.adjustSize()
            self.items.append((point, label, rgb))
        self.stand = {}
        self.last = None
        self.timer = QtCore.QTimer(self.host)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.place)
        self.timer.start()
        self.place()

    def place(self):
        try:
            cam = self.view.getCameraNode()
            key = (tuple(cam.position.getValue().getValue()), tuple(cam.orientation.getValue().getValue()),
                   self.host.width(), self.host.height(),
                   float(getattr(cam, "height", getattr(cam, "heightAngle", None)).getValue()))
        except Exception:
            key = None
        if key is not None and key == self.last:
            return
        self.last = key
        from hybriddesign.gui import screen_size
        h = self.host.height()
        try:
            dpr = float(self.host.devicePixelRatioF()) or 1.0
        except Exception:
            dpr = 1.0
        taken = []
        for i, (point, label, _rgb) in enumerate(self.items):
            try:
                x, y = screen_size.project(self.view, point)
            except Exception:
                label.hide()
                continue
            qx, qy = x / dpr, h - y / dpr
            if not (-200 < qx < self.host.width() + 50 and -50 < qy < h + 50):
                label.hide()
                continue
            dx, dy = self.stand[i] = free_place(qx, qy, label.width(), label.height(), taken, self.stand.get(i))
            label.move(int(qx + dx), int(qy + dy))
            taken.append((qx + dx, qy + dy, label.width(), label.height()))
            label.show()

    def texts(self):
        return [label.text() for _p, label, _c in self.items]

    def close(self):
        try:
            self.timer.stop()
        except Exception:
            pass
        for _p, label, _c in self.items:
            try:
                label.hide()
                label.deleteLater()
            except Exception:
                pass
        self.items = []


class _MarkerWatch(object):
    def slotCreatedDocument(self, doc):
        _later_refresh()

    def slotActivateDocument(self, doc):
        _later_refresh()

    def slotDeletedDocument(self, doc):
        MARKERS.views.pop(doc.Name, None)

    def slotDeletedObject(self, obj):
        later("an object deleted")

    def slotUndoDocument(self, doc):
        later("undo")

    def slotRedoDocument(self, doc):
        later("redo")

    def copy_restored(self, doc):
        from hybriddesign import main_thread
        if main_thread.restored_kind() == main_thread.COPY or getattr(doc, "Temporary", False):
            return
        later("a document opened", adopt=doc.Name, ms=1000)

    def slotFinishSaveDocument(self, doc, path):
        later("a document saved", adopt=doc.Name)


_pending = [False]


def _later_refresh():
    if _pending[0] or not markers_enabled():
        return
    _pending[0] = True

    def run():
        _pending[0] = False
        try:
            MARKERS.refresh()
        except Exception as exc:
            say("pins not refreshed: %s" % exc)
    try:
        from PySide import QtCore
        QtCore.QTimer.singleShot(300, run)
    except Exception:
        _pending[0] = False


MARKERS = Markers()


def install():
    from hybriddesign.gui import review_journal
    review_journal.install()
    MARKERS.install()
    try:
        from hybriddesign.gui import agent_server
        agent_server.install()
    except Exception as exc:
        say("agent access not installed: %s" % exc)
    try:
        from hybriddesign.gui import agent_task
        agent_task.install()
    except Exception as exc:
        say("agent tasks not watched: %s" % exc)
    if not _quit[0]:
        try:
            from PySide import QtWidgets
            QtWidgets.QApplication.instance().aboutToQuit.connect(uninstall)
            _quit[0] = True
        except Exception as exc:
            say("no quit hook: %s" % exc)


_quit = [False]


def uninstall():
    from hybriddesign.gui import review_journal
    review_journal.uninstall()
    MARKERS.uninstall()
