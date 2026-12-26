# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The review box: remarks on the model and the program, kept as plain files for a person and for an agent."""
import contextlib
import datetime
import hashlib
import io
import json
import os
import random
import re
import shutil
import threading
import time
import zipfile

FORMAT = "hd-review/1"
EXPORT_FORMAT = "hd-review-export/1"
STATUSES = ("new", "accepted", "fixed", "wontfix", "withdrawn", "obsolete")
OPEN_STATUSES = ("new", "accepted")
WITHDRAWN = "withdrawn"
OBSOLETE = "obsolete"

SET_ASIDE = (WITHDRAWN, OBSOLETE)
STATUS_LABELS = {"withdrawn": "withdrawn (not a problem)", "obsolete": "obsolete (part deleted)"}
SYSTEM = "hybriddesign"


LEAD = "lead agent"

EDITABLE = ("title", "text", "category", "severity", "anchor", "marks", "files")

CATEGORIES = (("geometry", "Part / geometry"), ("interface", "Interface"), ("speed", "Speed"),
              ("error", "Error"), ("other", "Other"))
SEVERITIES = (("minor", "Minor"), ("normal", "Normal"), ("major", "Major"), ("blocker", "Blocker"))
LOG_TAIL_LINES = 500
SESSION_LOG_MAX_BYTES = 20 * 1024 * 1024
TEXT_SUFFIXES = (".json", ".log", ".txt", ".md", ".csv", ".xml", ".py")
REVIEW_FILE = "review.json"
SKIP_DIRS = ("sessions", ".cache")


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def new_id(when=None):
    when = when or datetime.datetime.now()
    return "%s-%04x" % (when.strftime("%Y%m%d-%H%M%S"), random.randrange(0x10000))


SESSION_ID = "S%s-%d" % (datetime.datetime.now().strftime("%Y%m%d-%H%M%S"), os.getpid())
SESSION_STARTED = now_iso()


def default_box(user_data_dir):
    return os.path.join(user_data_dir, "reviews")


def _safe_name(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name or "")[:80] or "_"


def make_review(rid=None, text="", title="", category="other", severity="normal", by="user", **fields):
    rid = rid or new_id()
    review = {
        "format": FORMAT,
        "id": rid,
        "created": now_iso(),
        "session": SESSION_ID,
        "status": "new",
        "history": [{"status": "new", "at": now_iso(), "by": by}],
        "title": title_of(title, text),
        "text": text,
        "category": category,
        "severity": severity,
    }
    review.update(fields)
    return review


def title_of(title, text):
    title = (title or "").strip()
    if title:
        return title
    text = (text or "").strip()
    return text.splitlines()[0][:80] if text else ""


def write_json(path, data, retries=10):
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "wt", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=False, default=str)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(retries):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == retries - 1:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def read_json(path):
    with open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def review_dirs(box):
    out = []
    try:
        names = os.listdir(box)
    except OSError:
        return out
    for name in names:
        if name in SKIP_DIRS or name.startswith("."):
            continue
        path = os.path.join(box, name)
        if os.path.isfile(os.path.join(path, REVIEW_FILE)):
            out.append(path)
    return sorted(out, key=lambda p: os.path.basename(p), reverse=True)


def load_all(box):
    out = []
    for d in review_dirs(box):
        try:
            out.append((d, read_json(os.path.join(d, REVIEW_FILE))))
        except (OSError, ValueError):
            continue
    return out


def set_status(review_dir, status, by="user", note=""):
    if status not in STATUSES:
        raise ValueError("unknown status %r (one of %s)" % (status, ", ".join(STATUSES)))
    path = os.path.join(review_dir, REVIEW_FILE)
    review = read_json(path)
    review["status"] = status
    entry = {"status": status, "at": now_iso(), "by": by}
    if note:
        entry["note"] = note
    review.setdefault("history", []).append(entry)
    write_json(path, review)
    return review


def status_label(status):
    return STATUS_LABELS.get(status, status or "")


def withdraw(review_dir, by="user", note=""):
    return set_status(review_dir, WITHDRAWN, by=by, note=note)


def status_before(review, status):
    hist = review.get("history") or []
    for i in range(len(hist) - 1, -1, -1):
        h = hist[i]
        if h.get("status") == status and not h.get("edit") and not h.get("moved") and "part_now" not in h:
            for prev in reversed(hist[:i]):
                if prev.get("status") in STATUSES and prev.get("status") != status:
                    return prev["status"]
            break
    return "new"


def status_before_withdrawal(review):
    return status_before(review, WITHDRAWN)


def restore(review_dir, by="user"):
    review = read_json(os.path.join(review_dir, REVIEW_FILE))
    if review.get("status") != WITHDRAWN:
        return review
    return set_status(review_dir, status_before_withdrawal(review), by=by, note="withdrawal undone")


def changed_fields(base, values):
    out = {}
    for key in EDITABLE:
        if key in values and values[key] != base.get(key):
            out[key] = values[key]
    return out


def _check_edit(changes):
    cats = {k for k, _l in CATEGORIES}
    sevs = {k for k, _l in SEVERITIES}
    for key, value in changes.items():
        if key not in EDITABLE:
            raise ValueError("%r is captured, not edited (editable: %s)" % (key, ", ".join(EDITABLE)))
        if key in ("title", "text") and not isinstance(value, str):
            raise ValueError("%s must be text" % key)
        if key == "category" and value not in cats:
            raise ValueError("unknown category %r (one of %s)" % (value, ", ".join(sorted(cats))))
        if key == "severity" and value not in sevs:
            raise ValueError("unknown severity %r (one of %s)" % (value, ", ".join(sorted(sevs))))
        if key in ("anchor", "marks", "files") and value is not None and not isinstance(value, dict):
            raise ValueError("%s must be a dictionary or None" % key)


def edit_review(review_dir, changes, by="user", note=""):
    _check_edit(changes)
    path = os.path.join(review_dir, REVIEW_FILE)
    review = read_json(path)
    changes = dict(changes)
    if "title" in changes:
        changes["title"] = title_of(changes["title"], changes.get("text", review.get("text", "")))
    edited = [k for k in EDITABLE if k in changes and changes[k] != review.get(k)]
    if not edited:
        return review, []
    was = {k: review.get(k) for k in edited}
    for k in edited:
        review[k] = changes[k]
    at = now_iso()
    entry = {"status": review.get("status", "new"), "at": at, "by": by, "edit": edited, "was": was}
    if note:
        entry["note"] = note
    review.setdefault("history", []).append(entry)
    review["revision"] = int(review.get("revision") or 0) + 1
    review["edited"] = at
    write_json(path, review)
    return review, edited


def delete_review(review_dir, box):
    real_box = os.path.realpath(box)
    real = os.path.realpath(review_dir)
    if os.path.dirname(real) != real_box or not os.path.isfile(os.path.join(real, REVIEW_FILE)):
        raise ValueError("not a review of this box: %s" % review_dir)
    shutil.rmtree(real)


class UnknownReview(LookupError):
    pass


def find_review(box, rid):
    rid = (rid or "").strip().rstrip("\\/")
    if not rid or rid in SKIP_DIRS or rid.startswith(".") or "/" in rid or "\\" in rid or rid in ("..",):
        raise UnknownReview("no remark %r in %s" % (rid, box))
    dirs = review_dirs(box)
    exact = [d for d in dirs if os.path.basename(d) == rid]
    if exact:
        return exact[0]
    found = [d for d in dirs if os.path.basename(d).startswith(rid)]
    if len(found) == 1:
        return found[0]
    if found:
        raise UnknownReview("%r names %d remarks: %s" % (rid, len(found), ", ".join(
            sorted(os.path.basename(d) for d in found))))
    raise UnknownReview("no remark %r in %s" % (rid, box))


def same_document(ref, name, file_name, uid=None, review=None, session=None):
    ref = ref or {}
    if ref.get("file"):
        return bool(file_name) and (os.path.normcase(os.path.abspath(ref["file"]))
                                    == os.path.normcase(os.path.abspath(file_name)))
    if ref.get("doc_uid"):
        return bool(uid) and str(uid) == str(ref["doc_uid"])
    if review is not None:
        if review.get("imported") or review.get("session") != (SESSION_ID if session is None else session):
            return False
    return bool(name) and name == ref.get("doc")


PROJECT_BOX = ".reviews"
REGISTRY = "project-boxes.json"


def project_box(main_file):
    return os.path.join(os.path.dirname(os.path.abspath(main_file)), PROJECT_BOX)


def norm_path(path):
    return os.path.normcase(os.path.abspath(path)) if path else ""


_XLINK_FILE = re.compile(r'<XLink\b[^>]*?\sfile="([^"]*)"')
_UID = re.compile(r'<Property\s+name="Uid"[^>]*>\s*<Uuid\s+value="([^"]*)"')


def _document_xml(path):
    try:
        with zipfile.ZipFile(path) as z:
            return z.read("Document.xml").decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None


def fcstd_uid(path):
    m = _UID.search(_document_xml(path) or "")
    return m.group(1) if m else ""


def xlink_files(path):
    import html
    text = _document_xml(path)
    if text is None:
        return []
    here = os.path.dirname(os.path.abspath(path))
    out = []
    for raw in _XLINK_FILE.findall(text):
        rel = html.unescape(raw)
        if rel:
            out.append(os.path.normpath(os.path.join(here, rel)))
    return out


def project_files(main_file, limit=5000):
    seen, todo = set(), [os.path.abspath(main_file)]
    while todo and len(seen) < limit:
        path = todo.pop()
        key = norm_path(path)
        if key in seen:
            continue
        seen.add(key)
        if os.path.isfile(path):
            todo.extend(xlink_files(path))
    return seen


def make_project(main_file="", uid="", name="", label="", files=(), uids=()):
    return {"file": main_file or "", "uid": uid or "", "name": name or "", "label": label or name or "",
            "files": {norm_path(f) for f in files if f} | ({norm_path(main_file)} if main_file else set()),
            "uids": {u for u in uids if u} | ({uid} if uid else set())}


def project_entry(project):
    return {"doc": project.get("name", ""), "label": project.get("label", ""), "file": project.get("file", ""),
            "uid": project.get("uid", "")}


def _refs(review):
    out = []
    anchor = review.get("anchor")
    if anchor:
        out.append(anchor)
    for e in ((review.get("capture") or {}).get("selection")) or []:
        out.append(e)
        if e.get("owner"):
            out.append(e["owner"])
    return out


def belongs(review, project):
    if not project:
        return False
    p = review.get("project") or {}
    if p.get("uid") and p["uid"] == project.get("uid"):
        return True
    if p.get("file") and project.get("file") and norm_path(p["file"]) == norm_path(project["file"]):
        return True
    for ref in _refs(review):
        if ref.get("file"):
            if norm_path(ref["file"]) in project["files"]:
                return True
        elif ref.get("doc_uid") and ref["doc_uid"] in project["uids"]:
            return True
    return False


def known_boxes(common_box):
    try:
        boxes = read_json(os.path.join(common_box, ".cache", REGISTRY)).get("boxes") or []
    except (OSError, ValueError, AttributeError):
        boxes = []
    return [b for b in boxes if os.path.isdir(b)]


def remember_box(common_box, box):
    path = os.path.join(common_box, ".cache", REGISTRY)
    try:
        boxes = read_json(path).get("boxes") or []
    except (OSError, ValueError, AttributeError):
        boxes = []
    if any(norm_path(b) == norm_path(box) for b in boxes):
        return False
    boxes = [b for b in boxes if os.path.isdir(b)] + [os.path.abspath(box)]
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_json(path, {"boxes": boxes})
    except OSError:
        return False
    return True


def unique_boxes(boxes):
    out, seen = [], set()
    for b in boxes:
        if b and norm_path(b) not in seen:
            seen.add(norm_path(b))
            out.append(b)
    return out


def load_boxes(boxes):
    out = []
    for b in unique_boxes(boxes):
        out.extend(load_all(b))
    return sorted(out, key=lambda x: os.path.basename(x[0]), reverse=True)


def move_review(review_dir, dest_box, by=SYSTEM, note="", project=None):
    review = read_json(os.path.join(review_dir, REVIEW_FILE))
    if norm_path(os.path.dirname(os.path.abspath(review_dir))) == norm_path(dest_box):
        return review_dir
    os.makedirs(dest_box, exist_ok=True)
    name = os.path.basename(os.path.normpath(review_dir))
    target, n = os.path.join(dest_box, name), 2
    while os.path.exists(target):
        target = os.path.join(dest_box, "%s-%d" % (name, n))
        n += 1
    tmp = target + ".moving"
    try:
        shutil.copytree(review_dir, tmp, ignore=shutil.ignore_patterns("*.tmp"))
        review["history"] = list(review.get("history") or []) + [{
            "status": review.get("status", "new"), "at": now_iso(), "by": by,
            "moved": {"from": os.path.dirname(os.path.abspath(review_dir)), "to": os.path.abspath(dest_box)},
            "note": note or "moved to the box of its project"}]
        if project is not None:
            review["project"] = project
        review["id"] = os.path.basename(target)
        write_json(os.path.join(tmp, REVIEW_FILE), review)
        os.rename(tmp, target)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    shutil.rmtree(review_dir, ignore_errors=True)
    return target


def adopt(common_box, project, legacy=True):
    if not project or not project.get("file"):
        return []
    dest = project_box(project["file"])
    if norm_path(common_box) == norm_path(dest):
        return []
    moved = []
    for d, r in load_all(common_box):
        p = r.get("project")
        if p:
            mine = bool(p.get("uid")) and p["uid"] == project.get("uid") and not p.get("file")
            note = "the project %s was saved: the remark moved to its box" % os.path.basename(project["file"])
        else:
            mine = legacy and any(ref.get("file") and norm_path(ref["file"]) in project["files"]
                                  for ref in _refs(r))
            note = "a remark of the common box moved to the box of its project %s" % (
                os.path.basename(project["file"]))
        if not mine:
            continue
        entry = dict(p or {}, **project_entry(project))
        entry["box"] = "project"
        moved.append((d, move_review(d, dest, note=note, project=entry)))
    if moved:
        remember_box(common_box, dest)
    return moved


GONE, ALIVE, UNKNOWN = "gone", "alive", "unknown"


def auto_obsolete(review_dir, note):
    review = read_json(os.path.join(review_dir, REVIEW_FILE))
    if review.get("status") not in OPEN_STATUSES:
        return None
    return _system_status(review_dir, review, OBSOLETE, note)


def auto_closed(review):
    hist = [h for h in review.get("history") or [] if not h.get("moved") and not h.get("edit")
            and "part_now" not in h]
    return (review.get("status") == OBSOLETE and bool(hist) and hist[-1].get("by") == SYSTEM
            and bool(hist[-1].get("auto")) and hist[-1].get("status") == OBSOLETE)


def auto_restore(review_dir, note):
    review = read_json(os.path.join(review_dir, REVIEW_FILE))
    if not auto_closed(review):
        return None
    return _system_status(review_dir, review, status_before(review, OBSOLETE), note)


def _system_status(review_dir, review, status, note):
    review["status"] = status
    review.setdefault("history", []).append({"status": status, "at": now_iso(), "by": SYSTEM, "auto": True,
                                             "note": note})
    write_json(os.path.join(review_dir, REVIEW_FILE), review)
    return review


def _element_marks(states):
    found = []
    for i, s in enumerate(states):
        v = (s or {}).get("element")
        if s and s["state"] == ALIVE and v and v.get("element_check") in ("missing", "renamed"):
            found.append({"index": i, "element": v.get("selected_name"), "element_check": v["element_check"],
                          "name_now": v.get("name_in_copy")})
    if not found:
        return None
    return {"check": "missing" if any(f["element_check"] == "missing" for f in found) else "renamed",
            "elements": found}


def sweep_action(review, states):
    judged = [s for s in states if s]
    if not judged:
        return None
    status = review.get("status")
    if status in OPEN_STATUSES:
        if all(s["state"] == GONE for s in judged):
            whys = []
            for s in judged:
                if s.get("why") and s["why"] not in whys:
                    whys.append(s["why"])
            return ("obsolete", "; ".join(whys) or "the part was deleted from the project")
        if any(s["state"] == ALIVE and s.get("checked") for s in judged):
            data = _element_marks(states)
            old = review.get("element_now")
            old_key = (old.get("check"), old.get("elements")) if old else None
            new_key = (data.get("check"), data.get("elements")) if data else None
            if old_key != new_key:
                return ("element", data)
        return None
    if auto_closed(review) and any(s["state"] == ALIVE for s in judged):
        return ("restore", "the part is back in the project")
    return None


def set_element_now(review_dir, data):
    path = os.path.join(review_dir, REVIEW_FILE)
    review = read_json(path)
    if data is None:
        if "element_now" not in review:
            return review
        review.pop("element_now")
    else:
        review["element_now"] = dict(data, at=now_iso())
    write_json(path, review)
    return review


def fcstd_meta(path):
    from hybriddesign.ops import independent as naming
    text = _document_xml(path)
    return naming.document_meta(text) if text is not None else None


def source_of(meta, folder):
    from hybriddesign.ops import independent as naming
    meta = meta or {}
    rel = meta.get(naming.SOURCE_FILE) or ""
    if rel and not os.path.isabs(rel):
        rel = os.path.join(folder or "", rel)
    return (os.path.normpath(rel) if rel else ""), (meta.get(naming.SOURCE_UID) or "")


def ancestry(meta, folder, read_meta=None, limit=32):
    read_meta = read_meta or fcstd_meta
    out, seen = [], set()
    while len(out) < limit:
        f, u = source_of(meta, folder)
        if not f and not u:
            break
        key = (norm_path(f), u)
        if key in seen:
            break
        seen.add(key)
        out.append((f, u))
        if not f:
            break
        meta, folder = read_meta(f) or {}, os.path.dirname(f)
    return out


def descends(ancestors, file_name="", uid=""):
    for f, u in ancestors:
        if file_name and f and norm_path(f) == norm_path(file_name):
            return True
        if uid and u and u == uid:
            return True
    return False


def project_copies(main_file, part_file="", part_uid="", files=None):
    out = []
    for f in sorted(files if files is not None else project_files(main_file)):
        if f == norm_path(part_file) or not os.path.isfile(f):
            continue
        if descends(ancestry(fcstd_meta(f), os.path.dirname(f)), part_file, part_uid):
            out.append(f)
    return out


def copies_action(review, states):
    if review.get("status") not in OPEN_STATUSES:
        return None
    alive = [s for s in states if s and s.get("state") == ALIVE]
    if not alive:
        return None
    copies = sorted({c for s in alive for c in s.get("copies") or []}, key=norm_path)
    data = {"copies": copies, "original_used": any(s.get("original") for s in alive)} if copies else None
    old = review.get("part_now")
    old_key = (old.get("copies"), old.get("original_used")) if old else None
    new_key = (data["copies"], data["original_used"]) if data else None
    return ("copies", data) if old_key != new_key else None


def copies_note(data):
    if not data:
        return "no independent copy of the part in the project any more"
    names = ", ".join(os.path.basename(c.replace("\\", "/")) for c in data["copies"])
    if data.get("original_used"):
        return "the part has independent copies in the project: %s (the original is still used too)" % names
    return "the part became the independent copy %s: look there (the original is not used by the project)" % names


def set_part_now(review_dir, data):
    path = os.path.join(review_dir, REVIEW_FILE)
    review = read_json(path)
    at = now_iso()
    if data is None:
        review.pop("part_now", None)
    else:
        review["part_now"] = dict(data, at=at)
    review.setdefault("history", []).append({"status": review.get("status", "new"), "at": at, "by": SYSTEM,
                                             "note": copies_note(data), "part_now": data})
    write_json(path, review)
    return review


def tail_lines(path, lines=LOG_TAIL_LINES, block=65536, max_bytes=8 * 1024 * 1024):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            data = b""
            pos = size
            while pos > 0 and data.count(b"\n") <= lines and size - pos < max_bytes:
                step = min(block, pos)
                pos -= step
                f.seek(pos)
                data = f.read(step) + data
    except OSError:
        return []
    text = data.decode("utf-8", "replace").splitlines()
    if pos > 0 and text:
        text = text[1:]
    return text[-lines:]


MESSAGE_RE = re.compile(r"^(Err|Wrn|Critical): ")


def messages_of(lines):
    return [(i, line) for i, line in enumerate(lines) if MESSAGE_RE.match(line)]


SERVICE_KIND = "review-copy"


class Journal(object):
    def __init__(self, size=300):
        import collections
        self.events = collections.deque(maxlen=size)
        self.dropped = 0
        self._service = []

    @contextlib.contextmanager
    def service(self, reason="copy"):
        self._service.append(reason)
        try:
            yield self
        finally:
            self._service.pop()

    def add(self, kind, **fields):
        if self._service:
            fields = dict(fields, event=kind, reason=self._service[-1])
            kind = SERVICE_KIND
        if len(self.events) == self.events.maxlen:
            self.dropped += 1
        self.events.append((time.time(), kind, fields))

    def last(self):
        return self.events[-1] if self.events else None

    def command(self, name, source="action", dedupe_s=0.3):
        last = self.last()
        if last is not None and last[1] == "command" and last[2].get("name") == name and time.time() - last[0] < dedupe_s:
            return
        self.add("command", name=name, source=source)

    def dump(self, n=None):
        items = list(self.events)[-n:] if n else list(self.events)
        return [dict(t=_iso(t), kind=kind, **fields) for t, kind, fields in items]


def _iso(t):
    return datetime.datetime.fromtimestamp(t).astimezone().isoformat(timespec="milliseconds")


NATIVE_MODULES = ("bin/FreeCAD.exe", "bin/FreeCADApp.dll", "bin/FreeCADBase.dll", "bin/FreeCADGui.dll",
                  "lib/Part.pyd", "lib/PartGui.pyd", "lib/_PartDesign.pyd", "lib/PartDesignGui.pyd",
                  "lib/Sketcher.pyd", "lib/SketcherGui.pyd", "lib/AssemblyApp.pyd", "lib/AssemblyGui.pyd",
                  "lib/Spreadsheet.pyd", "bin/TKOffset.dll", "bin/TKFillet.dll", "bin/TKBO.dll", "bin/TKBool.dll",
                  "bin/TKTopAlgo.dll", "bin/TKBRep.dll", "bin/TKShHealing.dll")
_hash_lock = threading.Lock()


def native_hashes(home, cache_path=None, modules=NATIVE_MODULES):
    with _hash_lock:
        cache = {}
        if cache_path:
            try:
                cache = read_json(cache_path)
            except (OSError, ValueError):
                cache = {}
        out, changed = {}, False
        for rel in modules:
            path = os.path.join(home, *rel.split("/"))
            try:
                st = os.stat(path)
            except OSError:
                continue
            key = "%s|%d|%d" % (rel, st.st_size, int(st.st_mtime))
            sha = cache.get(key)
            if not sha:
                h = hashlib.sha256()
                with open(path, "rb") as f:
                    for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
                        h.update(chunk)
                sha = h.hexdigest()
                cache[key] = sha
                changed = True
            out[rel] = sha
        if cache_path and changed:
            try:
                os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                write_json(cache_path, cache)
            except OSError:
                pass
        return out


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _short_path(path):
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024)
        if 0 < n < 1024:
            return buf.value
    except Exception:
        pass
    return path


def personal_strings(env=None, extra=()):
    env = os.environ if env is None else env
    pairs = []
    home = env.get("USERPROFILE") or env.get("HOME") or ""
    if home:
        for form in {home, _short_path(home)}:
            if form and len(form) > 3:
                pairs.append((form, "<HOME>"))
    user = env.get("USERNAME") or env.get("USER") or ""
    if len(user) >= 3:
        pairs.append((user, "<USER>"))
        if home:
            short_user = os.path.basename(_short_path(home).rstrip("\\/"))
            if short_user and short_user.lower() != user.lower() and len(short_user) >= 3:
                pairs.append((short_user, "<USER>"))
    host = env.get("COMPUTERNAME") or env.get("HOSTNAME") or ""
    if len(host) >= 3:
        pairs.append((host, "<HOST>"))
    for s in extra or ():
        s = (s or "").strip()
        if len(s) >= 3:
            pairs.append((s, "<PRIVATE>"))
    out, seen = [], set()
    for s, token in sorted(pairs, key=lambda p: -len(p[0])):
        if s.lower() not in seen:
            seen.add(s.lower())
            out.append((s, token))
    return out


def _variants(s):
    forms = {s, s.replace("\\", "/"), s.replace("/", "\\")}
    forms |= {f.replace("\\", "\\\\") for f in list(forms)}
    return sorted(forms, key=len, reverse=True)


def _compile(pairs):
    out = []
    for s, token in pairs:
        if token in ("<USER>", "<HOST>", "<PRIVATE>"):
            rx = re.compile(r"(?<![^\W_])" + re.escape(s) + r"(?![^\W_])", re.I)
        else:
            rx = re.compile("|".join(re.escape(v) for v in _variants(s)), re.I)
        out.append((rx, token))
    return out


class Scrubber(object):
    def __init__(self, pairs=None):
        self.pairs = personal_strings() if pairs is None else list(pairs)
        self.rules = _compile(self.pairs)
        self.counts = {}

    def text(self, s):
        if not s:
            return s
        for rx, token in self.rules:
            s, n = rx.subn(token, s)
            if n:
                self.counts[token] = self.counts.get(token, 0) + n
        s, n = EMAIL_RE.subn("<EMAIL>", s)
        if n:
            self.counts["<EMAIL>"] = self.counts.get("<EMAIL>", 0) + n
        return s

    def data(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.data(v) for v in value]
        if isinstance(value, dict):
            return {self.text(k) if isinstance(k, str) else k: self.data(v) for k, v in value.items()}
        return value

    def leaks(self, data_bytes):
        t = data_bytes.decode("utf-8", "replace")
        out = {}
        for rx, token in self.rules:
            n = len(rx.findall(t))
            if n:
                out[token] = out.get(token, 0) + n
        n = len(EMAIL_RE.findall(t))
        if n:
            out["<EMAIL>"] = out.get("<EMAIL>", 0) + n
        return out


def scrub_file_bytes(name, data, scrubber):
    low = name.lower()
    if low.endswith(".json"):
        try:
            value = json.loads(data.decode("utf-8"))
        except ValueError:
            return scrubber.text(data.decode("utf-8", "replace")).encode("utf-8")
        return json.dumps(scrubber.data(value), ensure_ascii=False, indent=1).encode("utf-8")
    if low.endswith(TEXT_SUFFIXES):
        return scrubber.text(data.decode("utf-8", "replace")).encode("utf-8")
    if low.endswith(".fcstd"):
        return scrub_fcstd(data, scrubber)
    return data


def scrub_fcstd(data, scrubber):
    try:
        src = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return data
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            body = src.read(info.filename)
            if info.filename.lower().endswith((".xml", ".txt", ".json")):
                body = scrubber.text(body.decode("utf-8", "replace")).encode("utf-8")
            dst.writestr(info, body)
    return out.getvalue()


def _files_of(directory):
    for base, _dirs, files in os.walk(directory):
        for name in sorted(files):
            if name.endswith(".tmp"):
                continue
            path = os.path.join(base, name)
            yield path, os.path.relpath(path, directory).replace("\\", "/")


def export_name(when=None):
    when = when or datetime.datetime.now()
    return "hybridcad-review-%s.zip" % when.strftime("%Y%m%d-%H%M%S")


def _scan(arc, data, scrubber, leak):
    low = arc.lower()
    if low.endswith((".png", ".brp", ".brep", ".jpg")):
        return
    if low.endswith(".fcstd"):
        try:
            inner = zipfile.ZipFile(io.BytesIO(data))
            data = b"\n".join(inner.read(n) for n in inner.namelist() if n.lower().endswith((".xml", ".txt", ".json")))
        except zipfile.BadZipFile:
            pass
    for token, n in scrubber.leaks(data).items():
        leak[token] = leak.get(token, 0) + n


def export_zip(out_path, review_dirs_, session=None, scrubber=None, versions=None, include_docs=True):
    scrubber = scrubber or Scrubber()
    files, ids, leak, statuses = [], [], {}, {}
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        def put(arc, data):
            arc = scrubber.text(arc)
            data = scrub_file_bytes(arc, data, scrubber)
            _scan(arc, data, scrubber, leak)
            z.writestr(arc, data)
            files.append({"path": arc, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})

        for d in review_dirs_:
            rid = os.path.basename(os.path.normpath(d))
            ids.append(rid)
            try:
                r = read_json(os.path.join(d, REVIEW_FILE))
                statuses[rid] = {"status": r.get("status"), "revision": int(r.get("revision") or 0)}
                proj = r.get("project") or {}
                if proj:
                    statuses[rid]["project"] = os.path.basename((proj.get("file") or "").replace(chr(92), "/")) or None
                    statuses[rid]["project_uid"] = proj.get("uid") or None
            except (OSError, ValueError):
                statuses[rid] = {"status": None, "revision": None}
            for path, rel in _files_of(d):
                if not include_docs and (rel.startswith("docs/") or rel.lower().endswith(".fcstd")):
                    continue
                with open(path, "rb") as f:
                    put("reviews/%s/%s" % (rid, rel), f.read())
        if session is not None:
            put("session/session.json", json.dumps({k: v for k, v in session.items() if k != "log_path"},
                                                   ensure_ascii=False, indent=1, default=str).encode("utf-8"))
            log_path = session.get("log_path")
            if log_path and os.path.isfile(log_path):
                with open(log_path, "rb") as f:
                    f.seek(0, os.SEEK_END)
                    size = f.tell()
                    f.seek(max(0, size - SESSION_LOG_MAX_BYTES))
                    put("session/FreeCAD.log", f.read())
        manifest = {
            "format": EXPORT_FORMAT,
            "created": now_iso(),
            "reviews": ids,

            "statuses": statuses,
            "withdrawn": [rid for rid in ids if statuses.get(rid, {}).get("status") == WITHDRAWN],

            "obsolete": [rid for rid in ids if statuses.get(rid, {}).get("status") == OBSOLETE],
            "session": session.get("id") if session else None,
            "versions": scrubber.data(versions or {}),
            "scrubbed": dict(scrubber.counts),
            "files": files,
        }
        body = json.dumps(manifest, ensure_ascii=False, indent=1).encode("utf-8")
        _scan("manifest.json", body, scrubber, leak)
        manifest["leak_check"] = leak
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
    return manifest


class ImportRefused(ValueError):
    pass


def _member_ok(name):
    if not name or name.startswith(("/", "\\")) or ":" in name.split("/")[0]:
        return False
    parts = name.replace("\\", "/").split("/")
    return ".." not in parts


def _same_remark(local, incoming):
    lid = (local.get("imported") or {}).get("id_in_export") or local.get("id")
    return (lid == incoming.get("id") and local.get("created") == incoming.get("created")
            and local.get("session") == incoming.get("session") and bool(incoming.get("created")))


def _history_key(h):
    return json.dumps({k: v for k, v in h.items() if k != "via"}, sort_keys=True, ensure_ascii=False, default=str)


def _rename_refs(review, renamed):
    if not renamed:
        return
    files = review.get("files") or {}
    for group in ("annotated", "screenshots"):
        for kind, name in list((files.get(group) or {}).items()):
            if name in renamed:
                files[group][kind] = renamed[name]
    for entry in (review.get("marks") or {}).values():
        if isinstance(entry, dict) and entry.get("on") in renamed:
            entry["on"] = renamed[entry["on"]]


def _update_from_import(local_dir, incoming, members, zip_name):
    path = os.path.join(local_dir, REVIEW_FILE)
    local = read_json(path)
    imported = dict(local.get("imported") or {})
    known = imported.get("sender_revision")
    if known is None:
        known = int(local.get("revision") or 0) if imported else 0
    sender_revision = int(incoming.get("revision") or 0)

    renamed, added = {}, []
    for rel, data in members:
        dest = os.path.join(local_dir, *rel.split("/"))
        if os.path.isfile(dest):
            with open(dest, "rb") as f:
                if f.read() == data:
                    continue
            stem, ext = os.path.splitext(rel)
            n = 1
            while os.path.exists(os.path.join(local_dir, *("%s-in%d%s" % (stem, n, ext)).split("/"))):
                n += 1
            renamed[rel] = "%s-in%d%s" % (stem, n, ext)
            dest = os.path.join(local_dir, *renamed[rel].split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
        added.append(renamed.get(rel, rel))
    incoming = json.loads(json.dumps(incoming))
    _rename_refs(incoming, renamed)
    edited, was = [], {}
    if sender_revision > known:
        for key in EDITABLE:
            if key in incoming and incoming.get(key) != local.get(key):
                was[key] = local.get(key)
                local[key] = incoming.get(key)
                edited.append(key)
    have = {_history_key(h) for h in local.get("history") or []}
    arrived = [dict(h, via="import") for h in incoming.get("history") or [] if _history_key(h) not in have]
    if not edited and not arrived and not added:
        return "unchanged"
    at = now_iso()
    local.setdefault("history", []).extend(arrived)
    entry = {"status": local.get("status", "new"), "at": at, "by": "import", "from": zip_name,
             "sender_status": incoming.get("status"), "sender_revision": sender_revision,
             "note": "an edit of the remark arrived" if edited else "the remark arrived again"}
    if edited:
        entry["edit"] = edited
        entry["was"] = was
    if added:
        entry["files_added"] = added
    local["history"].append(entry)
    if edited:
        local["revision"] = int(local.get("revision") or 0) + 1
        local["edited"] = incoming.get("edited") or at
    imported.update({"updated_from": zip_name, "updated_at": at, "sender_status": incoming.get("status"),
                     "sender_revision": max(sender_revision, known)})
    imported.setdefault("id_in_export", incoming.get("id"))
    local["imported"] = imported
    write_json(path, local)
    return "updated"


def import_zip(zip_path, box, max_bytes=2 * 1024 * 1024 * 1024, report=None):
    report = {} if report is None else report
    for key in ("new", "updated", "unchanged"):
        report[key] = []
    zip_name = os.path.basename(zip_path)
    try:
        z = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ImportRefused("not a ZIP file: %s" % exc)
    with z:
        names = z.namelist()
        if "manifest.json" not in names:
            raise ImportRefused("no manifest.json: not a review export")
        try:
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
        except ValueError:
            raise ImportRefused("manifest.json is not JSON")
        if manifest.get("format") != EXPORT_FORMAT:
            raise ImportRefused("unknown export format %r" % manifest.get("format"))
        total = sum(i.file_size for i in z.infolist())
        if total > max_bytes:
            raise ImportRefused("the export unpacks to %d bytes, more than %d" % (total, max_bytes))
        for name in names:
            if not _member_ok(name):
                raise ImportRefused("member %r leaves its directory" % name)
        os.makedirs(box, exist_ok=True)
        groups = {}
        for name in names:
            parts = name.split("/")
            if parts[0] == "reviews" and len(parts) >= 3 and parts[2]:
                groups.setdefault(parts[1], []).append(("/".join(parts[2:]), name))
            elif parts[0] == "session" and len(parts) >= 2 and parts[-1]:
                sid = _safe_name(manifest.get("session") or os.path.splitext(zip_name)[0])
                dest = os.path.join(box, "sessions", sid, *parts[1:])
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(z.read(name))
        existing = None
        for member_rid, members in groups.items():
            rid = _safe_name(member_rid)
            incoming = None
            if any(rel == REVIEW_FILE for rel, _n in members):
                try:
                    incoming = json.loads(z.read("reviews/%s/%s" % (member_rid, REVIEW_FILE)).decode("utf-8"))
                except (KeyError, ValueError):
                    incoming = None
            if isinstance(incoming, dict):
                if existing is None:
                    existing = load_all(box)
                match = next((d for d, r in existing if _same_remark(r, incoming)), None)
                if match is not None:
                    data = [(rel, z.read(n)) for rel, n in members if rel != REVIEW_FILE]
                    report[_update_from_import(match, incoming, data, zip_name)].append(match)
                    continue
            target = os.path.join(box, rid)
            n = 2
            while os.path.exists(target):
                target = os.path.join(box, "%s-%d" % (rid, n))
                n += 1
            os.makedirs(target)
            for rel, name in members:
                dest = os.path.join(target, *rel.split("/"))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(dest, "wb") as f:
                    f.write(z.read(name))
            report["new"].append(target)
    for d in report["new"]:
        path = os.path.join(d, REVIEW_FILE)
        try:
            review = read_json(path)
        except (OSError, ValueError):
            continue
        review["imported"] = {"from": zip_name, "at": now_iso(), "id_in_export": review.get("id"),
                              "sender_status": review.get("status"),
                              "sender_revision": int(review.get("revision") or 0)}
        review["id"] = os.path.basename(d)
        write_json(path, review)
    return report["new"] + report["updated"]
