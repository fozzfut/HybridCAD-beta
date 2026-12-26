# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The review agent's own FreeCAD: a FreeCADCmd without a window that holds a copy of the part's file and runs the agent's model tools on it, so HybridCAD's window never waits for them."""
import json
import os
import time
import traceback
from pathlib import Path

from hybriddesign import exchange

POLL_S = 0.02
EDITS = ("set_property", "set_constraint", "run_python", "operation", "save_to_file", "save")
READS = ("tree", "object", "element")


def _write_json(path, value):
    exchange.write_json(path, value, ensure_ascii=False, default=str)


def _scope_class():
    from hybriddesign.gui import agent_tools, agent_worker

    class WorkerScope(agent_tools.TaskScope):
        own_document_only = True

        def __init__(self, cfg, doc):
            agent_tools.TaskScope.__init__(self, cfg.get("task_id"), doc.Name, cfg.get("part_name", ""),
                                           data=cfg.get("data") or {}, folder=cfg.get("folder"))
            self.whole_file = bool(cfg.get("whole_file"))
            self.full_access = bool(cfg.get("full_access"))
            self.reads, self.dirs = bool(cfg.get("reads", True)), list(cfg.get("dirs") or [])
            self.file = cfg.get("file") or ""
            self.names = set(n for n in (cfg.get("doc_name"), cfg.get("doc_label"), doc.Name, doc.Label) if n)
            self.new_edits = []
            self.saved = agent_worker.stamp(doc.FileName)

        def save_copy(self, again=True):
            path = self.doc().FileName
            if again or self.saved is None or agent_worker.stamp(path) != self.saved:
                self.saved = None
                exchange.patiently(self.doc().save)
                self.saved = agent_worker.stamp(path)

        def edited(self, title):
            self.new_edits.append(title)

        def own_files(self):
            return [self.doc().FileName, self.file]

        def own(self, name):
            if not name:
                return True
            base = os.path.splitext(os.path.basename(str(name)))[0]
            return str(name) in self.names or base in self.names

    return WorkerScope


def _drawn(part):
    if part.isDerivedFrom("PartDesign::Body") and getattr(part, "Tip", None) is not None:
        return part.Tip
    return part


def _put_off():
    from PySide import QtCore
    app = QtCore.QCoreApplication.instance()
    for _ in range(4 if app is not None else 0):
        app.processEvents()


def handle(scope, root, request, counter):
    from hybriddesign.gui import agent_server, agent_tools
    name = request.get("name", "")
    args = dict(request.get("args") or {})
    scope.new_edits = []
    files_before = list(scope.created_files)
    part_before = scope.part_name
    try:
        if name in READS:
            if scope.own(args.get("document")):
                args["document"] = scope.doc_name
            value = agent_server.TOOLS[name][0](args)
        elif name in agent_tools.TOOLS:
            value = agent_tools.TOOLS[name][0](scope, args)
        else:
            raise agent_tools.Refused("the agent's own FreeCAD has no tool %r" % name)
    except Exception as exc:
        lines = [l for l in traceback.format_exc().splitlines() if l.strip()]
        return {"ok": False, "error": str(exc), "error_type": type(exc).__name__, "trace": "\n".join(lines[-12:])}
    answer = {"ok": True, "value": value}
    if scope.new_edits:
        answer["edited"] = list(scope.new_edits)
        _put_off()
        try:
            scope.save_copy()
        except Exception as exc:
            answer["save_error"] = str(exc)
        if not scope.whole_file:
            try:
                path = root / ("shape-%d.brep" % counter)
                _drawn(scope.part()).Shape.exportBrep(str(path))
                answer["brep"] = str(path)
            except Exception as exc:
                answer["brep_error"] = str(exc)
    if scope.created_files != files_before:
        answer["created_files"] = [f for f in scope.created_files if f not in files_before]
    if scope.part_name != part_before:
        answer["part_name"] = scope.part_name
    return answer


def _parent_alive(pid):
    try:
        from hybriddesign.ops.section import _process_alive
        return _process_alive(int(pid))
    except Exception:
        return True


def main(directory):
    import FreeCAD as App
    from hybriddesign import save_errno
    from hybriddesign.ops import context
    save_errno.install()
    from PySide import QtCore
    from hybriddesign.gui import compute_pool, model_watchers, shell_advice
    app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    model_watchers.install()
    shell_advice.install()
    root = Path(directory)
    cfg = json.loads((root / "worker.json").read_text(encoding="utf-8"))

    settings = App.ParamGet("User parameter:BaseApp/Preferences/Document")
    settings.SetBool("CreateBackupFiles", False)
    settings.SetBool("BackupPolicy", True)
    try:
        doc = App.openDocument(cfg["work"])
        App.setActiveDocument(doc.Name)
        scope = _scope_class()(cfg, doc)
        scope.part()
        model_watchers.opened(doc)
        context.restore_headless_active(doc, cfg.get("active"))
    except Exception as exc:
        _write_json(root / "ready.json", {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc),
                                          "trace": traceback.format_exc()[-2000:]})
        from hybriddesign.leave import end_process
        end_process(1)
    _write_json(root / "ready.json", {"ok": True, "pid": os.getpid(), "doc": doc.Name,
                                      "user_data": App.getUserAppDataDir(), "user_cfg": os.path.abspath(App.ConfigGet("UserParameter"))})
    App.Console.PrintLog("[HD] agent worker: %s open as %s for task %s\n" % (cfg["work"], doc.Name, cfg.get("task_id")))
    parent = cfg.get("parent_pid")
    looked = time.monotonic()
    counter = 0
    while not (root / "stop").exists():
        requests = sorted(root.glob("req-*.json"))
        if not requests:
            time.sleep(POLL_S)
            if parent and time.monotonic() - looked > 1.0:
                looked = time.monotonic()
                if not _parent_alive(parent):
                    break
            continue
        req = requests[0]
        rid = req.stem[len("req-"):]
        try:
            request = exchange.read_json(req)
        except Exception as exc:
            request = None
            answer = {"ok": False, "error": "the call was not read: %s" % exc}
        exchange.remove(req)
        if request is not None:
            counter += 1
            answer = handle(scope, root, request, counter)
            answer["active"] = context.headless_active(doc)
        _write_json(root / ("ans-%s.json" % rid), answer)
    compute_pool.close()
    from hybriddesign.leave import end_process
    end_process()
