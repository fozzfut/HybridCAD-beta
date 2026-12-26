# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The review box from a console, for an agent that takes the remarks into work: plain Python, no FreeCAD."""
import argparse
import json
import os
import sys

if __package__ in (None, ""):
    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.curdir) != _here]
    sys.path.insert(0, os.path.dirname(_here))
    from hybriddesign import review_box
else:
    from . import review_box

PROGRAM_DIR = "HybridCAD-beta"
PREF_PATH = ("Root", "BaseApp", "Preferences", "Mod", "HybridDesign")
EXIT_OK, EXIT_BROKEN, EXIT_NOT_THERE = 0, 1, 2
TEXT_SHOWN = 4000


class Refused(Exception):
    pass


def user_data_dir(env=None):
    env = os.environ if env is None else env
    appdata = env.get("APPDATA") or ""
    return os.path.join(appdata, PROGRAM_DIR) if appdata else ""


def review_dir_pref(user_cfg):
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(user_cfg).getroot()
    except (OSError, ET.ParseError):
        return ""
    node = root
    for name in PREF_PATH:
        node = next((g for g in node.findall("FCParamGroup") if g.get("Name") == name), None)
        if node is None:
            return ""
    for item in node.findall("FCText"):
        if item.get("Name") == "ReviewDir":
            return (item.text or "").strip()
    return ""


def default_box(user_data=None, env=None):
    user_data = user_data or user_data_dir(env)
    if not user_data:
        raise Refused("no APPDATA in the environment: give the box with --box <dir>")
    custom = review_dir_pref(os.path.join(user_data, "user.cfg"))
    return custom or review_box.default_box(user_data)


def box_of(args):
    box = os.path.normpath(args.box or default_box(args.user_data))
    if not os.path.isdir(box):
        raise Refused("no review box at %s (no remark was made there yet, or give --box <dir>)" % box)
    return box


def project_of(main_file):
    path = os.path.abspath(main_file)
    if not os.path.isfile(path):
        raise Refused("no project file %s" % path)
    return review_box.make_project(path, review_box.fcstd_uid(path), os.path.splitext(os.path.basename(path))[0],
                                   files=review_box.project_files(path))


def scope_of(args):
    if args.box:
        return [box_of(args)], None, "box %s" % os.path.normpath(args.box)
    common = os.path.normpath(default_box(args.user_data))
    if args.project:
        project = project_of(args.project)
        boxes = [review_box.project_box(project["file"]), common] + review_box.known_boxes(common)
        boxes = [b for b in review_box.unique_boxes(boxes) if os.path.isdir(b)]
        return boxes, project, "project %s (box %s)" % (project["file"], review_box.project_box(project["file"]))
    boxes = [b for b in review_box.unique_boxes([common] + review_box.known_boxes(common)) if os.path.isdir(b)]
    if not boxes:
        raise Refused("no review box at %s (no remark was made there yet, or give --box <dir> / --project <file>)"
                      % common)
    return boxes, None, "every known box (%d)" % len(boxes)


def _owner(e):
    return e.get("owner") or {}


def element_text(e):
    owner = _owner(e)
    f = owner.get("file") or e.get("file") or ""
    doc = os.path.basename(f.replace("\\", "/")) if f else "%s (unsaved)" % (owner.get("doc") or e.get("doc") or "?")
    obj = owner.get("object") or e.get("object") or "?"
    if not e.get("element"):
        return "%s/%s (whole object)" % (doc, obj)
    return "%s/%s/%s" % (doc, obj, e["element"])


def selection_of(review):
    return list(((review.get("capture") or {}).get("selection")) or [])


def check_of(e):
    c = e.get("element_check")
    if not c:
        return "-" if not e.get("element") else "not_checked"
    if c == "renamed":
        return "renamed -> %s" % e.get("name_in_copy")
    return c


def row(directory, review):
    sel = selection_of(review)
    first = sel[0] if sel else None
    anchor = review.get("anchor") or {}
    if first is not None:
        element = element_text(first) + ("  (+%d)" % (len(sel) - 1) if len(sel) > 1 else "")
        check = check_of(first)
    elif anchor:
        element = element_text(anchor)
        check = "-"
    else:
        element, check = "", "-"
    now = review.get("element_now") or {}
    if now.get("check"):
        check = "element not found now" if now["check"] == "missing" else "element renamed now"
    return {"id": os.path.basename(directory), "status": review.get("status"), "category": review.get("category"),
            "severity": review.get("severity"), "title": review.get("title") or "", "element": element,
            "element_check": review.get("element_check") if first is None or len(sel) > 1 else check,
            "elements": [{"doc": _owner(e).get("doc") or e.get("doc"), "file": _owner(e).get("file") or e.get("file"),
                          "doc_uid": _owner(e).get("doc_uid") or e.get("doc_uid"),
                          "object": _owner(e).get("object") or e.get("object"),
                          "element": e.get("element") or "", "sub": e.get("sub", ""),
                          "element_check": e.get("element_check"), "name_in_copy": e.get("name_in_copy")}
                         for e in sel],
            "project": (review.get("project") or {}).get("file") or (review.get("project") or {}).get("label") or "",
            "element_now": review.get("element_now"), "part_now": review.get("part_now"),
            "created": review.get("created"), "dir": directory}


def read_box(box):
    good, broken = [], []
    boxes = [box] if isinstance(box, str) else review_box.unique_boxes(box)
    dirs = [d for b in boxes for d in review_box.review_dirs(b)]
    for d in sorted(dirs, key=os.path.basename):
        try:
            r = review_box.read_json(os.path.join(d, review_box.REVIEW_FILE))
            if not isinstance(r, dict):
                raise ValueError("review.json holds no object")
            good.append((d, r))
        except (OSError, ValueError) as exc:
            broken.append({"dir": d, "error": "%s: %s" % (type(exc).__name__, exc)})
    return good, broken


def files_of(directory, review):
    files = review.get("files") or {}

    def item(name):
        if not name:
            return None
        path = os.path.join(directory, *str(name).split("/"))
        return {"path": path, "exists": os.path.isfile(path)}
    out = {"annotated": {k: item(v) for k, v in (files.get("annotated") or {}).items()},
           "screenshots": {k: item(v) for k, v in (files.get("screenshots") or {}).items()},
           "actions": item(files.get("actions")), "log_tail": item(files.get("log_tail")),
           "copies": {}}
    for name, c in (review.get("documents_copied") or {}).items():
        it = item(c.get("path"))
        if it is not None:
            it.update(label=c.get("label"), how=c.get("how"), file_name=c.get("file_name"))
        out["copies"][name] = it
    return out


def messages_of(directory, review, last=5):
    name = (review.get("files") or {}).get("actions")
    if not name:
        return 0, []
    try:
        data = review_box.read_json(os.path.join(directory, name))
    except (OSError, ValueError):
        return 0, []
    msgs = [m.get("text", "") for m in data.get("messages") or [] if isinstance(m, dict)]
    return len(msgs), msgs[-last:]


def captured(review):
    cap = review.get("capture") or {}
    out = {}
    panel = cap.get("panel") or {}
    if panel:
        hd = panel.get("hd") or {}
        out["panel"] = {"command": hd.get("command"), "title": hd.get("title") or ", ".join(panel.get("titles") or []),
                        "status": hd.get("status"), "fields": len(panel.get("fields") or [])}
    if cap.get("edit"):
        out["edit"] = cap["edit"]
    env = cap.get("environment") or {}
    if env:
        out["workbench"] = env.get("workbench")
        out["active_document"] = env.get("active_document")
    docs = cap.get("documents") or []
    out["documents"] = [{"doc": d.get("doc"), "label": d.get("label"), "file": d.get("file"),
                         "modified": d.get("modified"), "not_up_to_date": len(d.get("not_up_to_date") or [])}
                        for d in docs]
    v = cap.get("versions") or {}
    out["versions"] = {k: v.get(k) for k in ("hybriddesign", "hybriddesign_build", "freecad", "occt") if k in v}
    if cap.get("log"):
        out["log"] = cap["log"]
    if "actions_count" in cap:
        out["actions"] = cap["actions_count"]
    if review.get("capture_errors"):
        out["capture_errors"] = review["capture_errors"]
    return out


def _out(text=""):
    sys.stdout.write(text + "\n")


def _dump(data):
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=1, default=str) + "\n")


def cmd_list(args):
    boxes, project, label = scope_of(args)
    good, broken = read_box(boxes)
    rows = [row(d, r) for d, r in good if (args.all or r.get("status") in review_box.OPEN_STATUSES)
            and (project is None or review_box.belongs(r, project))]
    if args.json:
        _dump({"box": boxes[0] if len(boxes) == 1 else None, "boxes": boxes, "scope": label,
               "project": review_box.project_entry(project) if project else None, "all": bool(args.all),
               "reviews": rows, "broken": broken})
    else:
        _out("%s: %d %sremark(s)%s" % (label, len(rows), "" if args.all else "open ",
                                        "" if args.all else " (--all for every one)"))
        for r in rows:
            _out("%s  %-9s %-9s %-7s  %s" % (r["id"], r["status"], r["category"], r["severity"], r["title"]))
            if r["element"]:
                _out("    %s  [check: %s]" % (r["element"], r["element_check"] or "-"))
    for b in broken:
        sys.stderr.write("broken remark %s: %s\n" % (b["dir"], b["error"]))
    return EXIT_BROKEN if broken else EXIT_OK


def _find(boxes, rid):
    boxes = [boxes] if isinstance(boxes, str) else boxes
    found, errors = [], []
    for b in boxes:
        try:
            found.append(review_box.find_review(b, rid))
        except review_box.UnknownReview as exc:
            errors.append(str(exc))
    exact = [d for d in found if os.path.basename(d) == rid.strip().rstrip("\\/")]
    if len(exact) == 1:
        return exact[0]
    if len(found) == 1:
        return found[0]
    if found:
        raise Refused("%r names %d remarks in different boxes: %s" % (rid, len(found), ", ".join(sorted(found))))
    many = [e for e in errors if " names " in e]
    if many:
        raise Refused(many[0])
    raise Refused("no remark %r in %s" % (rid, ", ".join(boxes)))


def _read(directory):
    return review_box.read_json(os.path.join(directory, review_box.REVIEW_FILE))


def cmd_show(args):
    boxes, _project, _label = scope_of(args)
    d = _find(boxes, args.id)
    r = _read(d)
    files = files_of(d, r)
    n_msgs, last_msgs = messages_of(d, r)
    if args.json:
        _dump({"id": os.path.basename(d), "dir": d, "review": r, "files": files, "captured": captured(r),
               "messages": {"count": n_msgs, "last": last_msgs}})
        return EXIT_OK
    _out("%s  [%s / %s / %s]" % (os.path.basename(d), review_box.status_label(r.get("status")), r.get("category"),
                                 r.get("severity")))
    _out("title:   %s" % (r.get("title") or ""))
    _out("created: %s   session %s%s" % (r.get("created"), r.get("session"),
                                         ("   edited %d time(s), last %s" % (r["revision"], r.get("edited")))
                                         if r.get("revision") else ""))
    proj = r.get("project") or {}
    _out("project: %s" % (proj.get("file") or ("%s (not saved when the remark was made)" % proj.get("label"))
                           if proj else "(none: written before projects)"))
    if r.get("status") == review_box.OBSOLETE:
        last = next((h for h in reversed(r.get("history") or []) if h.get("status") == review_box.OBSOLETE), {})
        _out("obsolete: %s (by %s)" % (last.get("note", ""), last.get("by")))
    if r.get("part_now"):
        _out("NOW (%s): %s" % (r["part_now"].get("at"), review_box.copies_note(r["part_now"])))
    for x in (r.get("element_now") or {}).get("elements") or []:
        _out("NOW (%s): %s %s - the part is there; decide whether the remark still holds" % (
            r["element_now"].get("at"), x.get("element"),
            "is not found" if x.get("element_check") == "missing" else "is named %s" % x.get("name_now")))
    if r.get("imported"):
        imp = r["imported"]
        _out("imported from %s (sender's status %s)" % (imp.get("from") or imp.get("updated_from"),
                                                       imp.get("sender_status")))
    text = r.get("text") or ""
    _out("text:")
    for line in (text[:TEXT_SHOWN] + (" ..." if len(text) > TEXT_SHOWN else "")).splitlines() or [""]:
        _out("    " + line)
    sel = selection_of(r)
    _out("selected (%d):" % len(sel))
    for e in sel:
        if e.get("error"):
            _out("    %s.%s  not read: %s" % (e.get("doc"), e.get("sub") or e.get("object"), e["error"]))
            continue
        owner = _owner(e)
        _out("    %s  [check: %s]" % (element_text(e), check_of(e)))
        _out("        label %s; picked as %s.%s; point %s (%s)" % (
            owner.get("object_label") or e.get("object_label"), e.get("object"), e.get("sub_short") or e.get("sub"),
            e.get("point"), e.get("point_from", "?")))
        if e.get("signature"):
            sig = e["signature"]
            _out("        signature %s" % ", ".join("%s %s" % (k, sig[k]) for k in sig))
        if e.get("warning"):
            _out("        warning: %s" % e["warning"])
    if not sel:
        _out("    nothing (the active document was copied)")
    c = captured(r)
    _out("captured:")
    if c.get("panel"):
        p = c["panel"]
        _out("    panel %s %s (%d fields)%s" % (p.get("command") or "", p.get("title") or "", p.get("fields") or 0,
                                               ("; status: %s" % p["status"]) if p.get("status") else ""))
    if c.get("edit"):
        _out("    in edit: %s (%s)" % (c["edit"].get("label") or c["edit"].get("object"), c["edit"].get("type")))
    _out("    workbench %s, active document %s" % (c.get("workbench"), c.get("active_document")))
    for doc in c.get("documents") or []:
        _out("    document %s (%s)%s%s" % (doc["doc"], os.path.basename((doc.get("file") or "").replace("\\", "/"))
                                         or "unsaved", ", modified" if doc.get("modified") else "",
                                         (", %d not up to date" % doc["not_up_to_date"]) if doc["not_up_to_date"]
                                         else ""))
    if c.get("versions"):
        _out("    versions %s" % ", ".join("%s %s" % (k, v) for k, v in c["versions"].items()))
    _out("    %s actions; log tail %s line(s), %d Err/Wrn" % (c.get("actions", "?"), (c.get("log") or {}).get(
        "lines", "?"), n_msgs))
    for m in last_msgs:
        _out("        " + m)
    for k, v in (c.get("capture_errors") or {}).items():
        _out("    not captured: %s - %s" % (k, v))
    _out("files:")
    for group in ("annotated", "screenshots"):
        for kind, it in files[group].items():
            if it:
                _out("    %-11s %-6s %s%s" % (group, kind, it["path"], "" if it["exists"] else "  (missing)"))
    for role in ("actions", "log_tail"):
        it = files[role]
        if it:
            _out("    %-18s %s%s" % (role, it["path"], "" if it["exists"] else "  (missing)"))
    for name, it in files["copies"].items():
        if it:
            _out("    copy of %-9s %s%s" % (name, it["path"], "" if it["exists"] else "  (missing)"))
    for name, why in (r.get("documents_not_copied") or {}).items():
        _out("    no copy of %s: %s" % (name, why))
    _out("history:")
    for h in r.get("history") or []:
        what = ("edited %s" % ", ".join(h["edit"])) if h.get("edit") else review_box.status_label(h.get("status"))
        if h.get("moved"):
            what = "moved to %s" % h["moved"].get("to")
        _out("    %s  %s  by %s%s%s" % (h.get("at"), what, h.get("by"), " (import)" if h.get("via") == "import" else "",
                                     (": " + h["note"]) if h.get("note") else ""))
    return EXIT_OK


def cmd_set_status(args):
    if args.status not in review_box.STATUSES:
        raise Refused("unknown status %r (one of %s)" % (args.status, ", ".join(review_box.STATUSES)))
    if not (args.by or "").strip():
        raise Refused("--by must name who sets the status")
    boxes, _project, _label = scope_of(args)
    d = _find(boxes, args.id)
    before = _read(d).get("status")
    r = review_box.set_status(d, args.status, by=args.by.strip(), note=args.note or "")
    entry = r["history"][-1]
    if args.json:
        _dump({"id": os.path.basename(d), "dir": d, "was": before, "status": r["status"], "entry": entry})
    else:
        _out("%s: %s -> %s by %s%s" % (os.path.basename(d), before, r["status"], entry["by"],
                                       (": " + entry["note"]) if entry.get("note") else ""))
    return EXIT_OK


def cmd_migrate(args):
    if not args.project:
        raise Refused("migrate needs --project <main file>")
    project = project_of(args.project)
    common = os.path.normpath(args.box or default_box(args.user_data))
    if not os.path.isdir(common):
        raise Refused("no common box at %s" % common)
    dest = review_box.project_box(project["file"])
    if args.dry_run:
        mine = []
        for d, r in review_box.load_all(common):
            p = r.get("project")
            if p:
                ok = bool(p.get("uid")) and p["uid"] == project["uid"] and not p.get("file")
            else:
                ok = any(ref.get("file") and review_box.norm_path(ref["file"]) in project["files"]
                         for ref in review_box._refs(r))
            if ok:
                mine.append(d)
        moved = [(d, None) for d in mine]
    else:
        moved = review_box.adopt(common, project)
    if args.json:
        _dump({"project": project["file"], "box": dest, "dry_run": bool(args.dry_run),
               "moved": [{"from": a, "to": b} for a, b in moved]})
    else:
        _out("%s %d remark(s) from %s to %s" % ("would move" if args.dry_run else "moved", len(moved), common, dest))
        for a, b in moved:
            _out("    %s%s" % (os.path.basename(a), "" if b is None else " -> " + b))
    return EXIT_OK


def cmd_boxes(args):
    common = os.path.normpath(args.box or default_box(args.user_data))
    known = review_box.known_boxes(common)
    rows = [{"box": b, "kind": kind, "remarks": len(review_box.review_dirs(b)) if os.path.isdir(b) else 0}
            for b, kind in [(common, "common")] + [(k, "project") for k in known]]
    if args.json:
        _dump({"boxes": rows})
    else:
        for x in rows:
            _out("%-8s %4d  %s" % (x["kind"], x["remarks"], x["box"]))
    return EXIT_OK


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--box", default=argparse.SUPPRESS, help="the review box (a directory)")
    common.add_argument("--user-data", default=argparse.SUPPRESS, help="the program's user data folder")
    common.add_argument("--project", default=argparse.SUPPRESS, help="the project's main file (.FCStd)")
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="JSON on stdout")
    p = argparse.ArgumentParser(prog="review_cli", parents=[common],
                                description="The HybridCAD review box (F8 remarks) for an agent.")
    sub = p.add_subparsers(dest="command", metavar="command")
    sub.required = True
    pl = sub.add_parser("list", parents=[common], help="the open remarks (new, accepted), oldest first")
    pl.add_argument("--all", action="store_true", help="every remark, any status")
    pl.set_defaults(fn=cmd_list)
    ps = sub.add_parser("show", parents=[common], help="one remark")
    ps.add_argument("id")
    ps.set_defaults(fn=cmd_show)
    pt = sub.add_parser("set-status", parents=[common], help="set a remark's status (history keeps who and why)")
    pt.add_argument("id")
    pt.add_argument("status", help=" | ".join(review_box.STATUSES))
    pt.add_argument("--by", default="agent", help="who sets it (default: agent)")
    pt.add_argument("--note", default="", help="why: what was done, with numbers")
    pt.set_defaults(fn=cmd_set_status)
    pm = sub.add_parser("migrate", parents=[common], help="move the common box's remarks of a project into its box")
    pm.add_argument("--dry-run", action="store_true", help="say which, move nothing")
    pm.set_defaults(fn=cmd_migrate)
    pb = sub.add_parser("boxes", parents=[common], help="the boxes this computer knows")
    pb.set_defaults(fn=cmd_boxes)
    return p


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = parser().parse_args(argv)
    for name, value in (("box", None), ("user_data", None), ("json", False), ("project", None)):
        if not hasattr(args, name):
            setattr(args, name, value)
    try:
        return args.fn(args)
    except Refused as exc:
        sys.stderr.write("review_cli: %s\n" % exc)
        return EXIT_NOT_THERE
    except (OSError, ValueError) as exc:
        sys.stderr.write("review_cli: %s: %s\n" % (type(exc).__name__, exc))
        return EXIT_BROKEN


if __name__ == "__main__":
    sys.exit(main())
