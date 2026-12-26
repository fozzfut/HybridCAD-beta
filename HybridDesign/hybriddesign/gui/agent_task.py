# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A review task given to the agent and taken back."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import zipfile

import FreeCAD as App

from hybriddesign.agent import paths, providers, reading
from hybriddesign.gui import agent_look, agent_tools
from hybriddesign.ops import context

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
DEFAULT_MODEL = "claude-opus-5-5"
RESULT = "result.FCStd"
MARKS_CHANGED = "The marks of the task were changed: read the task again."
OPEN = ("queued", "working", "waiting", "review", "failed", "interrupted")
LIVE = ("working", "waiting")
LOCKING = OPEN


PIN_RGB = {"new": (0.93, 0.94, 0.95), "queued": (0.93, 0.94, 0.95), "working": (0.98, 0.80, 0.18), "waiting": (0.98, 0.80, 0.18),
           "review": (0.26, 0.63, 0.28), "failed": (0.90, 0.22, 0.21), "interrupted": (0.90, 0.22, 0.21)}
PIN_WORD = {"new": "[new] ", "queued": "[queued] ", "working": "[working] ", "waiting": "[waiting] ", "review": "[check] ",
            "failed": "[failed] ", "interrupted": "[interrupted] "}
NOT_SET_UP = "The agent is not set up: press Install in %s (it installs the bridge to Claude Code)" % reading.WHERE

NOT_SIGNED_IN = ("The agent is not signed in to Claude (no login, or it ran out): press Sign In in %s, then Send back"
                 % reading.WHERE)

SESSIONS = {}
WATCHERS = []


def _pref():
    return App.ParamGet(PREF)


def say(text):
    App.Console.PrintLog("[HD] agent: %s\n" % text)


def _key(folder):
    return os.path.normcase(os.path.abspath(folder))


def status_of(data):
    return ((data or {}).get("agent") or {}).get("status") or "new"


def session_for(folder, create=True):
    if not folder:
        return None
    s = SESSIONS.get(_key(folder))
    if s is None and create:
        from hybriddesign import review_box
        path = os.path.join(folder, review_box.REVIEW_FILE)
        if os.path.isfile(path):
            data = review_box.read_json(path)
            whole = data.get("assembly")
            if whole and whole.get("own_file"):
                from hybriddesign.gui import agent_assembly
                s = agent_assembly.AssemblySession(folder, data)
            elif whole:
                from hybriddesign.gui import agent_lead
                s = agent_lead.LeadSession(folder, data)
            else:
                s = Session(folder, data)
            SESSIONS[_key(folder)] = s
    return s


class Session(agent_tools.TaskScope):
    LEAD = False

    def __init__(self, folder, data):
        part = (data.get("parts") or [{}])[0]
        owner = part.get("owner") or {}
        agent_tools.TaskScope.__init__(self, data.get("id"), owner.get("doc", ""), owner.get("object", ""), data=data,
                                       folder=folder)
        self.part_label = part.get("label") or owner.get("object")
        self.part_file = owner.get("file") or ""
        self.part_uid = owner.get("uid") or ""
        self.proc = None
        self.chat = self._read_chat()
        self.question = None
        self.stopping = False
        self.restoring = False
        self.locked = False
        self.listeners = []
        self.last_error = None
        self.edits = [(n, 0.0) for n in (data.get("agent") or {}).get("edits") or []]
        self.created_files = list((data.get("agent") or {}).get("files") or [])
        self.full_access, self.reads = full_access(), _pref().GetBool("AgentFiles", True)
        self.agent_saved = bool((data.get("agent") or {}).get("saved"))
        self.states = []
        agent = data.get("agent") or {}
        self.worker = None
        self.starting = False
        self.work = agent.get("work") or ""
        self.work_stamp = agent.get("work_stamp")
        self.unloaded = int(agent.get("unloaded") or 0)
        self.in_part = bool(agent.get("in_part"))
        self.preview = None
        self.loads = 0
        self.turns_sent = 0
        self.turns_done = 0
        self.sender = "user"
        self.rework = None

    def reload(self):
        from hybriddesign import review_box
        self.data = review_box.read_json(os.path.join(self.folder, review_box.REVIEW_FILE))
        part = (self.data.get("parts") or [{}])[0]
        owner = part.get("owner") or {}
        self.part_label = part.get("label") or owner.get("object")
        self.part_name = owner.get("object", self.part_name)

    def live(self):
        from hybriddesign.gui import agent_server
        return self.token in agent_server._tasks and (self.starting or self.status in LIVE) and not self.stopping

    @property
    def status(self):
        return status_of(self.data)

    def has_edits(self):
        return bool(self.edits or self.unloaded or self.in_part or self.created_files or self.copy_has_edits())

    def holds_part(self, status=None):
        status = status or self.status
        return status in LIVE or (status in LOCKING and self.has_edits())

    def _write(self, status=None, note="", by="agent", **agent_fields):
        from hybriddesign import review_box
        path = os.path.join(self.folder, review_box.REVIEW_FILE)
        data = review_box.read_json(path)
        agent = data.setdefault("agent", {})
        agent.update(agent_fields)
        now = status or status_of(data)
        if self.work and now not in LIVE and not self.has_edits():
            self._drop_work()
        agent["edits"] = [e[0] for e in self.edits]
        agent["files"] = list(self.created_files)
        agent["saved"] = bool(getattr(self, "agent_saved", False))

        agent.update(in_part=self.in_part, unloaded=self.unloaded, work=self.work, work_stamp=self.work_stamp)
        if status:
            agent["status"] = status
            entry = {"status": data.get("status", "new"), "agent": status, "at": review_box.now_iso(), "by": by}
            if note:
                entry["note"] = note
            data.setdefault("history", []).append(entry)
            if status == "accepted":
                data["status"] = "fixed"
        review_box.write_json(path, data)
        self.data = data
        if status:
            _open_cache["items"] = None
            if not self.holds_part():
                self.unlock()
            from hybriddesign.gui import agent_queue
            agent_queue.changed()
        self._changed()

    def _changed(self):
        for fn in list(self.listeners) + list(WATCHERS):
            try:
                fn(self)
            except Exception as exc:
                say("a listener failed: %s" % exc)
        try:
            from hybriddesign.gui import review
            review._later_refresh()
        except Exception:
            pass

    def _read_chat(self):
        out = []
        path = os.path.join(self.folder, "chat.jsonl") if self.folder else None
        if path and os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        return out

    def post(self, who, text):
        entry = {"who": who, "text": text, "at": time.strftime("%H:%M:%S")}
        self.chat.append(entry)
        try:
            with open(os.path.join(self.folder, "chat.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as exc:
            say("chat not written: %s" % exc)
        self._changed()

    def find_doc(self):
        from hybriddesign.gui import review
        doc = review.document_of({"doc": self.doc_name, "file": self.part_file, "doc_uid": self.part_uid}, self.data)
        if doc is not None:
            self.doc_name = doc.Name
        return doc

    def lock(self):
        if not self.locked and self.find_doc() is not None:
            from hybriddesign.gui import agent_lock
            agent_lock.lock(self)
            self.locked = True

    def unlock(self):
        if self.locked:
            from hybriddesign.gui import agent_lock
            agent_lock.unlock(self)
            self.locked = False

    def own_document(self, name):
        if not name:
            return True
        name = str(name)
        base = os.path.splitext(os.path.basename(name))[0]
        names = {self.doc_name, os.path.splitext(os.path.basename(self.part_file or ""))[0],
                 os.path.splitext(os.path.basename(self.work or ""))[0]}
        doc = App.listDocuments().get(self.doc_name)
        if doc is not None:
            names.add(doc.Label)
        worker = self.worker
        if worker is not None and worker.ready:
            names.add(worker.ready.get("doc") or "")
        names.discard("")
        return name in names or base in names

    def in_worker(self, name, args):
        from hybriddesign import main_thread
        from hybriddesign.gui import agent_worker
        if not self.live():
            raise agent_tools.Refused("the task is no longer with the agent (stopped, accepted or rejected): nothing "
                                      "was changed")
        worker = self.worker
        if worker is None:
            raise agent_tools.Refused("the agent's own FreeCAD is not running")
        try:
            answer = worker.call(name, args, agent_tools.EDIT_TIMEOUT_S + agent_tools.PYTHON_DEADLINE_S)
        except agent_worker.WorkerGone as exc:
            if exc.restarted:
                main_thread.call_on_main(lambda: self.post(
                    "system", "The agent's own FreeCAD ended in %s and was started again. The edits kept so far are safe." % name),
                    label="agent worker again")
            raise agent_tools.Refused(str(exc))
        finally:
            if worker.news:
                main_thread.call_on_main(self._take_news, worker, label="agent worker edit")
        if answer.get("save_error"):
            raise agent_tools.Refused("%s is done, but your copy of the part's file could not be saved (%s). HybridCAD puts that "
                                      "copy into the part: call save" % (name, answer["save_error"]))
        if not answer.get("ok"):
            kind = answer.get("error_type") or "Refused"
            if kind != "Refused":
                say("task %s: %s failed in the agent's FreeCAD: %s" % (
                    self.task_id, name, (answer.get("trace") or "").replace("\n", " | ")[-1500:]))
            exc = agent_tools.Refused if kind == "Refused" else type(str(kind), (RuntimeError,), {})
            raise exc(answer.get("error") or "failed")
        value = answer.get("value")
        if name == "save":
            self.agent_saved = True
        if name == "save" and isinstance(value, dict):
            value = dict(value, note="saved to your copy of the part's file; HybridCAD puts it into the part's file "
                                     "when you finish")
        return value

    def _take_news(self, worker):
        while worker.news:
            self.worker_edited(worker.news.popleft())

    def worker_edited(self, answer):
        if answer.get("lost"):
            self.post("system", "\u2716 lost, not in the part: %s (the agent's copy of its file could not be saved)"
                      % ", ".join(answer["lost"]))
            return
        for f in answer.get("created_files") or []:
            if f not in self.created_files:
                self.created_files.append(f)
        if answer.get("part_name") and answer["part_name"] != self.part_name:
            say("task %s: the part is %s now (the agent saved it to its own file)" % (self.task_id, answer["part_name"]))
            self.part_name = answer["part_name"]
        shape = None
        if answer.get("brep"):
            try:
                import Part
                shape = Part.read(answer["brep"])
            except Exception as exc:
                say("task %s: the agent's shape not read: %s" % (self.task_id, exc))
            try:
                os.remove(answer["brep"])
            except OSError:
                pass
        if shape is not None:
            self.preview = shape
            self.states.append(((answer.get("edited") or ["edit"])[-1], shape.copy()))
            if len(self.states) > 4:
                self.states = self.states[:1] + self.states[-3:]
        for title in answer.get("edited") or []:
            self.edits.append((title, time.time()))
            self.unloaded += 1
        for title in answer.get("edited") or []:
            self.post("tool", "\u2714 " + title)
        self._write(None)

    def _put_in(self):
        self._end_worker()
        why = agent_tools.busy_reason()
        if why and self.copy_has_edits():
            if self not in _later:
                _later.append(self)
                self.post("system", "The agent's result goes into the part when HybridCAD is free (%s)" % why)
            _watch_later(True)
            return None
        try:
            return self.load_result()
        except Exception as exc:
            App.Console.PrintError("[HD] The agent of %s: its result was not put into the part: %s\n"
                                   % (self.part_label, exc))
            self.post("system", "\u2716 the agent's result was not put into the part: %s" % exc)
            return None

    def _end_worker(self):
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.stop()
            self._take_news(worker)

    def _edits_gone(self):
        kept = max(0, len(self.edits) - self.unloaded)
        self.post("system", "\u2716 lost, not in the part: %s (the agent's copy of its file is gone)"
                  % (", ".join(e[0] for e in self.edits[kept:]) or "%d edit(s)" % self.unloaded))
        self.edits, self.unloaded = self.edits[:kept], 0

    def _drop_work(self):
        if self.work and os.path.isfile(self.work):
            try:
                os.remove(self.work)
            except OSError as exc:
                say("task %s: the agent's copy %s not removed: %s" % (self.task_id, self.work, exc))
        self.work = ""
        self.work_stamp = None

    def copy_has_edits(self):
        from hybriddesign.gui import agent_worker
        return os.path.isfile(self.work) and agent_worker.stamp(self.work) != self.work_stamp

    def _reload(self, doc, src):
        front = _front_window()
        camera = None
        try:
            import FreeCADGui as Gui
            camera = Gui.getDocument(doc.Name).ActiveView.getCamera()
        except Exception:
            pass
        self.unlock()
        was, self.restoring = self.restoring, True
        try:
            self._open_linked(doc, src)
            shutil.copy2(src, doc.FileName)
            doc.restore()
            _forget_kept_shapes(doc)
        finally:
            self.restoring = was
        if camera:
            try:
                Gui.getDocument(doc.Name).ActiveView.setCamera(camera)
            except Exception as exc:
                say("task %s: the view's camera not put back: %s" % (self.task_id, exc))
        _to_front(front)

    def _open_linked(self, doc, src):
        from hybriddesign.ops import insert
        for name in agent_look.linked_files(src):
            path = os.path.normpath(os.path.join(os.path.dirname(doc.FileName), name))
            try:
                if os.path.isfile(path):
                    insert.open_source(path)
            except Exception as exc:
                say("task %s: %s, a linked file, was not opened: %s" % (self.task_id, name, exc))

    def _keep_look(self, doc, path):
        look, own = path, ""
        try:
            import FreeCADGui as Gui
            if doc is not None and Gui.getDocument(doc.Name).Modified:
                look = own = os.path.join(self.folder, "look.FCStd")
                copy_out(doc, own)
        except Exception as exc:
            say("task %s: the look is taken from the part's file: %s" % (self.task_id, exc))
            look = path
        for f in [self.work] + [f for f in self.created_files if os.path.isfile(f)]:
            try:
                agent_look.put_back(look, f)
            except Exception as exc:
                say("task %s: %s has the default look: %s: %s" % (self.task_id, f, type(exc).__name__, exc))
        if own and os.path.isfile(own):
            os.remove(own)

    def _follow_look(self, doc, known, empty):
        was, self.restoring = self.restoring, True
        try:
            done = agent_look.follow(doc, known, empty)
            if done:
                tmp = os.path.join(self.folder, "stored.FCStd")
                copy_out(doc, tmp)
                shutil.move(tmp, doc.FileName)
                import FreeCADGui as Gui
                Gui.getDocument(doc.Name).Modified = False
                say("task %s: %s" % (self.task_id, ", ".join(done[:20])))
        except Exception as exc:
            say("task %s: the new features keep the default look: %s" % (self.task_id, exc))
        finally:
            self.restoring = was

    def load_result(self):
        self._end_worker()
        if not self.copy_has_edits():
            if self.unloaded or (self.work and not os.path.isfile(self.work)):
                say("task %s: the agent's copy %s holds no edit (%d counted): nothing put into the part"
                    % (self.task_id, self.work or "-", self.unloaded))
            if self.unloaded:
                self._edits_gone()
            self._drop_work()
            self.preview = None
            return None
        if not zipfile.is_zipfile(self.work):
            raise ValueError("%s is not whole: the agent's FreeCAD ended while it wrote it" % self.work)
        doc = self.find_doc()
        path = (doc.FileName if doc is not None else "") or self.part_file
        keep = ""
        if doc is not None and self.user_changes:
            keep = os.path.join(self.folder, "your-changes-%s.FCStd" % time.strftime("%Y%m%d-%H%M%S"))
            try:
                copy_out(doc, keep)
            except Exception as exc:
                say("task %s: your changes not kept aside: %s" % (self.task_id, exc))
                keep = ""
        self._keep_look(doc, path)

        from hybriddesign.gui import agent_worker
        before, was, self.in_part = agent_worker.stamp(path), self.in_part, True
        try:
            self._write(None)
            if doc is not None:
                known, empty = agent_look.names(doc), agent_look.undrawn(doc)
                self._reload(doc, self.work)
                self._follow_look(doc, known, empty)
            else:
                shutil.copy2(self.work, path)
        except Exception:
            if agent_worker.stamp(path) == before:
                self.in_part = was
                self._write(None)
            if self.holds_part():
                self.lock()
            raise
        n, self.unloaded = self.unloaded, 0
        self.preview = None
        self.loads += 1
        self.work_stamp = agent_worker.stamp(self.work)
        if self.holds_part() and doc is not None:
            self.lock()

        self._write(None)
        self._drop_work()
        how = "the agent's result%s put into %s" % (" (%d edit(s))" % n if n else "", os.path.basename(path))
        if self.user_changes:
            how += "; your own changes made meanwhile are not in it: %s%s" % (
                ", ".join(self.user_changes), (" - kept in %s" % keep) if keep else "")
        self.post("system", how)
        self._write(None)
        say("task %s: %s" % (self.task_id, how))
        return how

    def bridge_command(self):
        fake = _pref().GetString("AgentFakeScript", "")
        own = _pref().GetString("AgentBridgePython", "")

        plain = fake or providers.split(_pref().GetString("AgentModel", ""))[0]
        exe = own if own else (paths.plain_python() if plain else paths.env_python("bridge-env", windowless=False))
        if not exe or not os.path.isfile(exe):
            raise LookupError(NOT_SET_UP)
        args = [exe, paths.BRIDGE_SCRIPT, "--task", os.path.join(self.folder, "agent-task.json")]
        if fake:
            args += ["--fake", fake]
        return args

    def _prompt_head(self):
        d = self.data
        own = []
        doc = self.find_doc()
        if doc is not None and len(_standing(doc)) > 1:
            own = ["В этом файле есть и сборка: где стоят детали и чем соединены, показывает инструмент assembly; если "
                   "задание о местах и соединениях - меняй их операциями joint, ground, place, solve."]
        return ["Задание %s в HybridCAD. Деталь: %s (документ %s, объект %s)." % (d.get("id"), self.part_label,
                                                                                  self.doc_name, self.part_name),
                "Текст пользователя:", d.get("text") or d.get("title") or "",
                "Прочитай задание инструментом task (картинка - task_picture), измени деталь, затем вызови finish "
                "с кратким итогом.",
                "Ты работаешь в своём FreeCAD без окна, над копией файла детали: HybridCAD тебя не ждёт, пользователь "
                "видит деталь после каждой твоей правки, а в файл детали твой результат попадёт, когда ты вызовешь "
                "finish."] + answer_in(d.get("lead_text") or d.get("text") or d.get("title")) + own

    def first_prompt(self, rework=None):
        d = self.data
        lines = self._prompt_head()
        if d.get("lead"):
            lines += ["Задание дал агент-постановщик, который делит между деталями общую задачу пользователя: %s"
                      % (d.get("lead_text") or "")[:1000]]
        doc = self.find_doc()
        marked = self.marked_parts()
        if len(marked) > 1:
            lines += ["В этом файле помечено несколько деталей: %s. Все они - твоё задание, пометки каждой в task."
                      % ", ".join("%s (%s)" % (label, name) for name, label in marked)]
        others = other_parts(doc, [name for name, _label in marked]) if doc is not None else []
        from hybriddesign.gui import agent_queue
        near = agent_queue.neighbours(self)
        if near:
            lines += ["", "Другие агенты правят другие детали, открытые у пользователя, каждый - свой файл:"]
            lines += ["- %s: %s%s" % (label, text[:400], " - уже сделано: " + "; ".join(done) if done else "")
                      for label, text, done in near[:8]]
            lines += ["Их файлы не меняй. Если твоя правка меняет стык с такой деталью (отверстия, посадки, габарит), "
                      "напиши об этом в итоге - что и насколько."]
        if others:
            lines += ["В том же файле есть и другие детали (%s) - они заблокированы вместе с этой; меняй их, только "
                      "если этого требует задание." % ", ".join(others[:12])]
        if rework:
            done = ", ".join(e[0] for e in self.edits) or "-"
            lines += ["", "Ты уже работал над этим заданием (правки: %s; итог: %s)." % (done, (d.get("agent") or {})
                                                                                      .get("summary") or "-"),
                      "Пользователь вернул деталь на доработку: %s" % rework]
        return "\n".join(lines)

    def marked_parts(self):
        out = []
        for p in self.data.get("parts") or []:
            name = (p.get("owner") or {}).get("object")
            if name and name not in [n for n, _l in out]:
                out.append((name, p.get("label") or name))
        return out

    def check(self):
        if self.proc is not None and self.proc.poll() is None:
            raise RuntimeError("the agent already works on task %s" % self.task_id)
        doc = self.find_doc()
        if doc is None:
            raise LookupError("the part's file is not open: %s" % (self.part_file or self.doc_name))
        check_document(doc, self)
        self.bridge_command()
        return doc

    def queued(self, rework=None):
        self.rework = rework
        self.stopping = False
        if self.status != "queued":
            self.post("system", "In the queue: %s" % rework if rework else "In the queue")
            self._write("queued", note="waits for its turn", by=self.sender)

    def start(self, rework=None):
        from hybriddesign.gui import agent_server
        rework = rework or self.rework
        doc = self.check()

        others = self._others(doc)
        cmd = self.bridge_command()
        port = agent_server.ensure_running()
        if not port:
            raise RuntimeError("the agent's server did not start (see the Report view)")
        self.full_access, self.reads = full_access(), _pref().GetBool("AgentFiles", True)
        self.dirs = readable_dirs(doc, self.full_access)
        base = self._own_freecad(doc)
        task = self._task_file(doc, rework)
        model = task["model"]
        with open(os.path.join(self.folder, "agent-task.json"), "w", encoding="utf-8") as f:
            json.dump(task, f, ensure_ascii=False)
        agent_server.register_task(self)
        if others:
            self.post("system", "The whole file %s is locked while the agent works - also %s; Reject puts the whole "
                                "file back" % (os.path.basename(doc.FileName), ", ".join(others[:6]) +
                                               (" and %d more" % (len(others) - 6) if len(others) > 6 else "")))
        env = dict(os.environ, HD_AGENT_URL=agent_server.url(), HD_AGENT_TOKEN=self.token,
                   PYTHONIOENCODING="utf-8")
        for k in ("PYTHONHOME", "PYTHONPATH"):
            env.pop(k, None)
        if paths.poppler_bin():
            env["PATH"] = paths.poppler_bin() + os.pathsep + env.get("PATH", "")
        self.stopping, self.starting = False, True
        try:
            self._run_bridge(cmd, env)
            self.last_error = None
            self.rework = None
            self.turns_sent, self.turns_done = 1, 0
            if not self.states:
                self.remember("before the agent")
            self.lock()
            threading.Thread(target=self._read, args=(self.proc,), name="hd-agent-%s" % self.task_id,
                             daemon=True).start()
            self.post("system", "Given to the agent (%s)%s" % (model, ": " + rework if rework else ""))
            self._write("working", note="sent to the agent" if not rework else "sent back: " + rework[:200],
                        by=self.sender, model=model, snapshot="snapshot.FCStd", undo_base=base, started=time.time())
        finally:
            self.starting = False
        say("task %s: the agent started (pid %d)" % (self.task_id, self.proc.pid))

    def _run_bridge(self, cmd, env):
        from hybriddesign.gui import agent_server
        try:
            self.stderr = open(os.path.join(self.folder, "bridge.log"), "ab")
            self.proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=self.stderr, cwd=self.folder,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            agent_server.unregister_task(self)
            self._end_worker()
            raise

    def _others(self, doc):
        return other_parts(doc, [name for name, _label in self.marked_parts()])

    def _task_file(self, doc, rework):
        return {"id": self.task_id, "prompt": self.first_prompt(rework),
                "system": self.instructions(doc.FileName),
                "model": _pref().GetString("AgentModel", DEFAULT_MODEL) or DEFAULT_MODEL,
                "max_turns": _pref().GetInt("AgentMaxTurns", 80) or 80,
                "cwd": reading.long(self.folder), "web": _pref().GetBool("AgentWeb", True),
                "files": self.reads, "dirs": self.folders(), "full": self.full_access}

    def _own_freecad(self, doc):
        if self in _later:
            _later.remove(self)
        self._end_worker()
        if self.unloaded and not self.copy_has_edits():
            self._edits_gone()
        from hybriddesign.gui import agent_worker
        snapshot = os.path.join(self.folder, "snapshot.FCStd")
        if (self.status not in LOCKING or not os.path.isfile(snapshot)
                or not self.has_edits()):
            copy_out(doc, snapshot)
            self.edits = []
            self.in_part = False
            self.states = []
            base = doc.UndoCount
        else:
            base = (self.data.get("agent") or {}).get("undo_base", doc.UndoCount)

        if not self.copy_has_edits():
            self._drop_work()
            self.work = agent_worker.work_path(doc.FileName, _copies_of_others(self.task_id))
            copy_out(doc, self.work)
            self.work_stamp = agent_worker.stamp(self.work)
            self.unloaded = 0
        else:
            self.post("system", "The agent goes on from its copy: %d edit(s) of it are not in the part yet"
                      % self.unloaded)
        self.worker = agent_worker.WorkerLink(self.folder)
        self.worker.start(self.work, {"task_id": self.task_id, "doc_name": doc.Name, "doc_label": doc.Label,
                                 "file": doc.FileName,
                                 "part_name": self.part_name, "whole_file": self.whole_file,
                                 "full_access": self.full_access, "reads": self.reads, "dirs": self.dirs,
                                 "data": self.data, "folder": self.folder})
        return base

    def _read(self, proc):
        from hybriddesign import main_thread
        for raw in proc.stdout:
            try:
                ev = json.loads(raw.decode("utf-8"))
            except ValueError:
                continue
            main_thread.call_on_main(self._event, ev, proc, label="agent event")
        main_thread.call_on_main(self._ended, proc, label="agent ended")

    def _event(self, ev, proc=None):
        if proc is not None and proc is not self.proc:
            return
        kind = ev.get("type")
        if kind == "text":
            self.post("agent", ev.get("text", ""))
        elif kind == "tool":
            if ev.get("name") not in ("ask_user", "finish"):
                self.post("tool", tool_line(ev.get("name"), ev.get("input") or {}))
        elif kind == "tool_result":
            if ev.get("is_error"):
                text = (ev.get("text") or "").strip()
                lines = [l.strip() for l in text.splitlines() if l.strip()]
                say("task %s: a tool refused: %s" % (self.task_id, text.replace("\n", " | ")[:2000]))
                self.post("tool", "✖ %s" % (lines[-1] if lines else "refused")[:300])
        elif kind == "turn_done":
            self.turns_done += 1
            if ev.get("is_error") and ev.get("auth"):
                say("task %s: %s" % (self.task_id, ev.get("result")))
                self.fail(NOT_SIGNED_IN)
                self.stop(status=None)
            elif ev.get("is_error"):
                self.fail(ev.get("result") or ev.get("subtype") or "the agent's turn failed")
            elif self.status == "working" and self.turns_done >= self.turns_sent:
                self._write("waiting", note="the agent ended its turn without finish")
                from hybriddesign.gui import status
                status.show("HybridDesign: the agent of task %s waits for your answer (open the review: R)" % self.task_id,
                            10000)
        elif kind == "error":
            self.last_error = ev.get("text")
            App.Console.PrintError("[HD] The agent of %s: %s\n" % (self.part_label, ev.get("text")))
            self.post("system", "Error: %s" % ev.get("text"))
        elif kind == "log":
            say("bridge: %s" % ev.get("text"))

    def _ended(self, proc):
        if proc is not self.proc:
            return
        code = proc.poll()
        self.proc = None
        from hybriddesign.gui import agent_server
        agent_server.unregister_task(self)
        self.question = None
        self._close_log()
        if self.stopping or self.status not in LIVE:
            return
        reason = self.last_error or "the agent's process ended (code %s)%s" % (code, self._log_tail())
        self.fail(reason, said=bool(self.last_error))

    def fail(self, reason, said=False):
        if not said:
            App.Console.PrintError("[HD] The agent of %s failed: %s\n" % (self.part_label, reason))
        self.last_error = reason
        self._end_worker()
        self.post("system", "✖ %s" % reason)
        self._write("failed", note=reason)

    def _close_log(self):
        f, self.stderr = getattr(self, "stderr", None), None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass

    def _log_tail(self):
        try:
            with open(os.path.join(self.folder, "bridge.log"), "rb") as f:
                tail = f.read()[-600:].decode("utf-8", "replace").strip()
            return (": " + tail.splitlines()[-1]) if tail else ""
        except OSError:
            return ""

    def ask(self, question):
        self.question = {"text": question}
        self.post("agent", "\u2753 " + question)
        from hybriddesign.gui import status
        status.show("HybridDesign: the agent of %s asks: %s" % (self.part_label, question[:120]), 15000)
        say("task %s asks: %s" % (self.task_id, question))
        self._write("waiting", note="the agent asks", question=question)
        return {"asked": True, "note": "Now end your turn. The user's answer will come as the next message; do not "
                                       "choose an option for them."}

    def finish(self, summary):
        if self.turns_sent > self.turns_done + 1:
            if summary:
                self.post("agent", summary)
            return {"status": "working", "note": "NOT finished: the user wrote to you while you worked. End this turn now; "
                    "their message comes next: do what it asks, then call finish"}
        waits = self.worker.not_saved() if self.worker is not None else []
        if waits:
            return {"status": "working", "note": "NOT finished: %s would not come into the part, your copy of its file could "
                    "not be saved. Call save, then finish; if that is refused too, tell the user why and end your turn"
                    % ", ".join(waits)}
        if self.unloaded or self.worker is not None:
            self._put_in()
        self.finished = summary
        self.post("agent", "✔ " + (summary or "done"))
        self._write("review", note="the agent finished", summary=summary)
        from hybriddesign.gui import status
        status.show("HybridDesign: the agent finished task %s - check %s in the review (R)" % (self.task_id,
                                                                                               self.part_label), 10000)
        return {"status": "review", "note": "the user reviews the part now; wait for their answer"}

    def remember(self, what):
        try:
            part = self.part()
            drawn = part.Tip if part.isDerivedFrom("PartDesign::Body") and part.Tip is not None else part
            self.states.append((what, _detached(drawn.Shape)))
            if len(self.states) > 4:
                self.states = self.states[:1] + self.states[-3:]
        except Exception as exc:
            say("the part's state not kept for the ghost: %s" % exc)

    def edited(self, title):
        self.remember(title)
        self.post("tool", "✔ " + title)
        self._write(None)
        from hybriddesign.gui import agent_lock
        if self.locked:
            agent_lock.show_look(self)

    def user_changed(self, what):
        self.post("system", "You changed %s while the part is with the agent - the agent is told" % what)

    def say_to_agent(self, text, by="user"):
        text = (text or "").strip()
        if not text:
            return
        self.post(by, text)
        self.user_said.append(text)
        if self.status == "queued":
            return
        if self.question is not None:
            q, self.question = self.question["text"], None
            self._write(None, question=None)
            self.send_back("%s answer to your question \u00ab%s\u00bb: %s" % (
                "The user's" if by == "user" else "The lead agent's", q, text), posted=True, by=by)
            return
        self.send_back(text, posted=True, by=by)

    def send_back(self, text, posted=False, by="user"):
        self.sender = by
        if not posted and text:
            self.post(by, text)
            self.user_said.append(text)
        if self.proc is not None and self.proc.poll() is None:
            if self.worker is None and not self.LEAD:
                doc = self.find_doc()
                if doc is None:
                    raise LookupError("the part's file is not open: %s" % (self.part_file or self.doc_name))
                check_document(doc, self)
                self._own_freecad(doc)
                if not self.states:
                    self.remember("before the agent")

                self._write("working", note="sent back: " + text[:200], by=by)
                self.lock()
            self.turns_sent += 1
            self._send({"type": "message", "text": text})
            if self.status != "working":
                self._write("working", note="sent back: " + text[:200], by=by)
            return
        from hybriddesign.gui import agent_queue
        agent_queue.enqueue([self], text, by=by)

    def _send(self, obj):
        try:
            self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError, AttributeError) as exc:
            say("bridge not reached: %s" % exc)

    def stop(self, status="review", note="stopped by the user"):
        from hybriddesign.gui import agent_queue
        agent_queue.leave(self)
        if status and self.status == "queued":
            self.post("system", "Taken out of the queue")
            self._write("interrupted", note="taken out of the queue by the user", by="user")
            return
        proc = self.proc
        self.stopping = True
        self.question = None
        if proc is not None and proc.poll() is None:
            self._send({"type": "stop"})

            def reap():
                try:
                    proc.wait(10)
                except Exception:
                    proc.kill()
            threading.Thread(target=reap, daemon=True).start()
        self.proc = None
        from hybriddesign.gui import agent_server
        agent_server.unregister_task(self)
        if status and self.status in LIVE:
            self._put_in()
        else:
            self._end_worker()
        if status and self.status in LIVE:
            self.post("system", "The agent was stopped")
            self._write(status, note=note, by="user")

    def rest(self):
        self.stop(status=None)
        say("task %s: Claude Code let go for others, the part waits for the review" % self.task_id)

    def edited_files(self):
        self._write()

    def _drop_files(self):
        gone = []
        for path in self.created_files:
            agent_tools._drop_file(path)
            if not os.path.exists(path):
                gone.append(os.path.basename(path))
        self.created_files = []
        return gone

    def accept(self):
        self.stop(status=None)
        self.load_result()
        self.unlock()
        how = "Accepted: %s" % ("the agent's edits stay" if self.LEAD or self.has_edits() else
                                "the agent changed nothing in the part")
        self.post("system", how)
        self._write("accepted", note="accepted by the user", by="user", **self._keep_result())
        SESSIONS.pop(_key(self.folder), None)
        return how

    def _keep_result(self):
        if self.LEAD or not (self.edits or self.in_part):
            return {}
        try:
            doc, path = self.find_doc(), os.path.join(self.folder, RESULT)
            if doc is not None:
                copy_out(doc, path)
            else:
                shutil.copyfile(self.part_file, path)
        except Exception as exc:
            say("task %s: the accepted part is not kept in the task's folder: %s" % (self.task_id, exc))
            return {}
        return {"result": RESULT}

    def reject(self):
        self.stop(status=None)
        only_copy, self.unloaded = self.unloaded, 0
        self._drop_work()
        self.preview = None
        doc = self.find_doc()
        names = [e[0] for e in self.edits][:max(0, len(self.edits) - only_copy)]
        how = ("the agent's %d edit(s) were only in its copy: the part's file was never changed" % only_copy
               if only_copy and not names else "nothing to take back")
        self.restoring = True
        try:
            if doc is not None and (names or self.in_part):
                top = list(doc.UndoNames[:len(names)])
                if names and (top == list(reversed(names)) or top == names):
                    for _ in names:
                        doc.undo()
                    doc.recompute()
                    how = "%d undo step(s) of the agent undone" % len(names)
                    if self.agent_saved and doc.FileName:
                        doc.save()
                        how += " and the file saved again without them"
                else:
                    how = self._restore_snapshot(doc)
            elif doc is None and (names or self.in_part):
                how = "the part's file is closed: restored from the snapshot"
                self._copy_snapshot()
        finally:
            self.restoring = False
        gone = self._drop_files()
        if gone:
            how += "; the file(s) it saved removed: %s" % ", ".join(gone)
        self.unlock()
        if self.user_changes and "snapshot" in how:
            how += "; your own changes made meanwhile are gone too: %s" % ", ".join(self.user_changes)
        self.post("system", "Rejected: %s" % how)
        self.edits = []
        self.in_part = False
        self._write("rejected", note="rejected by the user: " + how, by="user")
        SESSIONS.pop(_key(self.folder), None)
        return how

    def _copy_snapshot(self):
        snap = os.path.join(self.folder, "snapshot.FCStd")
        if not os.path.isfile(snap) or not self.part_file:
            raise LookupError("no snapshot to restore %s from" % self.part_label)
        shutil.copy2(snap, self.part_file)

    def _restore_snapshot(self, doc):
        snap = os.path.join(self.folder, "snapshot.FCStd")
        if not os.path.isfile(snap):
            raise LookupError("no snapshot to restore %s from" % self.part_label)
        self._reload(doc, snap)
        return "the part's file restored from the snapshot and opened again"


_later = []
_later_timer = [None]


def _watch_later(on):
    from PySide import QtCore
    if on and _later_timer[0] is None:
        _later_timer[0] = QtCore.QTimer()
        _later_timer[0].setInterval(500)
        _later_timer[0].timeout.connect(lambda: _safe(_put_later))
    if _later_timer[0] is not None:
        _later_timer[0].start() if on else _later_timer[0].stop()


def _put_later():
    _later[:] = [s for s in _later if s.status in OPEN and s.worker is None and s.copy_has_edits()]
    if _later and agent_tools.busy_reason() is None:
        s = _later.pop(0)
        s._put_in()
    if not _later:
        _watch_later(False)


def _forget_kept_shapes(doc):
    from hybriddesign.ops.geometry import KEPT as kept
    for other in App.listDocuments().values():
        try:
            if other is doc or doc not in other.getDependentDocuments():
                continue
            for o in other.Objects:
                if kept in o.PropertiesList:
                    setattr(o, kept, None)
        except Exception as exc:
            say("the kept shapes of %s were not dropped: %s" % (other.Name, exc))


def _front_window():
    from PySide import QtWidgets
    try:
        import FreeCADGui as Gui
        area = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
        return area.currentSubWindow() if area is not None else None
    except Exception:
        return None


def _to_front(window):
    try:
        area = window.mdiArea() if window is not None else None

        if area is not None and window in area.subWindowList() and area.currentSubWindow() is not window:
            area.setActiveSubWindow(window)
    except RuntimeError:
        pass


def _detached(shape):
    out = shape.copy()
    try:
        out.Hasher = None
    except Exception:
        pass
    return out


def copy_out(doc, path):
    if doc.Partial:
        shutil.copyfile(doc.FileName, path)
    else:
        doc.saveCopy(path)


def closed_to_writing(path):
    try:
        with open(path, "r+b"):
            pass
    except OSError:
        return path
    try:
        with tempfile.TemporaryFile(dir=os.path.dirname(path)):
            pass
    except OSError:
        return os.path.dirname(path)
    return ""


def check_document(doc, session=None):
    if not doc.FileName:
        raise ValueError("Save %s in a file first: Reject puts that file back as it was" % doc.Label)
    closed = closed_to_writing(doc.FileName)
    if closed:
        raise ValueError("%s cannot be written: an agent works on a copy beside the part's file and its result goes into that "
                         "file. Save %s in another folder first (File > Save As)" % (closed, doc.Label))
    from hybriddesign.gui import agent_lock, agent_queue
    other = agent_lock.session_of(doc)
    if other is not None and other is not session:
        raise ValueError(agent_lock.message(other) + ", then send this one")
    for s in agent_queue.QUEUE:
        if s is not session and s.find_doc() is doc:
            raise ValueError("%s already waits for an agent (task %s): choose it in the list of agents and add what "
                             "else to do there" % (s.part_label, s.task_id))


def answer_in(text):
    if not (text or "").strip() or any("\u0400" <= c <= "\u04ff" for c in text):
        return []
    return ["The user did not write in Russian. Write every remark, question, task and summary in the language of the "
            "user's text above."]


def _bodies_in_file(path):
    import xml.etree.ElementTree as ET
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            root = ET.fromstring(z.read("Document.xml"))
        bodies = [o.get("name") for o in root.iterfind("Objects/Object") if o.get("type") == "PartDesign::Body"]
        labels = {}
        for o in root.iterfind("ObjectData/Object"):
            value = o.find("Properties/Property[@name='Label']/String")
            if value is not None:
                labels[o.get("name")] = value.get("value")
        return [(name, labels.get(name) or name) for name in bodies]
    except Exception as exc:
        say("the parts of %s were not read: %s" % (path, exc))
        return []


def other_parts(doc, names):
    if doc.Partial:
        return [label for name, label in _bodies_in_file(doc.FileName) if name not in names]
    out = []
    for o in doc.Objects:
        if o.Name in names:
            continue

        if o.isDerivedFrom("PartDesign::Body"):
            out.append(context.part_title(o))
        elif (o.isDerivedFrom("Part::Feature") and not o.isDerivedFrom("PartDesign::Feature")
              and not o.isDerivedFrom("Part::Part2DObject") and o.getParentGeoFeatureGroup() is None
              and not o.InList):
            out.append(o.Label)
    return out


def full_access():
    return _pref().GetBool("AgentFullAccess", False) and providers.split(_pref().GetString("AgentModel", ""))[0] is None


def readable_dirs(doc, full=False):
    from hybriddesign.gui import review
    main = review.project_root(doc)
    dirs = reading.of_files([main.FileName] if main is not None else [])
    dirs += reading.added(_pref().GetString("AgentReadDirs", ""))
    return reading.unique(dirs + ([os.path.expanduser("~")] if full else []))


def tool_line(name, args):
    if name == "run_python":
        title = args.get("title") or (args.get("code") or "").strip().splitlines()[0][:60]
        return "python: %s" % title
    if name == "set_property":
        return "%s.%s = %s" % (args.get("object"), args.get("property"), args.get("value"))
    if name == "set_constraint":
        return "%s: constraint %s = %s" % (args.get("sketch"), args.get("constraint"), args.get("value"))
    words = {"task": "reads the task", "task_picture": "looks at the task's picture", "tree": "reads the tree",
             "documents": "reads the documents", "selection": "reads the selection", "log": "reads the log",
             "view": "looks at the view", "reviews": "reads the remarks", "review": "reads a remark"}
    if name in words:
        return words[name]
    if name == "read_pdf":
        return "reads %s, page %s" % (os.path.basename(args.get("path") or ""), args.get("first_page") or 1)
    if name == "Read":
        return "reads %s" % os.path.basename(args.get("file_path") or "")
    if name in ("Glob", "Grep"):
        return "looks for %s in %s" % (args.get("pattern") or "", args.get("path") or "the files")
    if name == "WebSearch":
        return "web search: %s" % (args.get("query") or "")[:80]
    if name == "WebFetch":
        return "reads %s" % (args.get("url") or "")[:100]
    if name in ("object", "element"):
        return "looks at %s%s" % (args.get("object", ""), ("." + args["element"]) if args.get("element") else "")
    return "%s %s" % (name, _brief(args, 80))


def activity(session):
    for e in reversed(session.chat if session is not None else []):
        if e.get("who") in ("tool", "agent"):
            return " ".join((e.get("text") or "").split())[:160]
    return ""


def _brief(value, n=160):
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= n else text[:n] + "..."


def send(dock):
    from hybriddesign.gui import agent_queue, review_task
    from hybriddesign.gui.commands import report_hint
    text = dock.assembly_text()
    if text:
        from hybriddesign.gui import agent_lead
        return agent_lead.send(dock, text)
    groups = review_task.by_file(dock)
    sessions = []
    own = SESSIONS.get(_key(dock.last_saved)) if dock.last_saved else None
    if own is not None and own.LEAD and own.status in LIVE and own.proc is not None:
        return _more_marks(dock, own)
    try:
        for group in groups:
            doc = App.listDocuments().get(group[0].owner.get("doc", ""))
            if doc is None:
                raise LookupError("%s is no longer open" % group[0].label)
            check_document(doc, own)
        for folder in review_task.save_by_file(dock):
            s = session_for(folder)
            s.reload()
            sessions.append(s)
        fresh = [s for s in sessions if s.status not in LIVE or s.proc is None]
        if fresh:
            agent_queue.enqueue(fresh)
        for s in sessions:
            if s not in fresh:
                s.send_back(MARKS_CHANGED)
    except (LookupError, ValueError) as exc:
        report_hint(str(exc))
        dock.refused(str(exc))
        return None
    except Exception as exc:
        App.Console.PrintError("[HD] The task was not given to the agent: %s\n" % exc)
        dock.refused("Not sent: %s" % exc)
        return None
    if not sessions:
        return None
    if len(sessions) > 1:
        review_task.load_task(sessions[0].folder)
        waiting = sum(1 for s in sessions if s.status == "queued")
        dock.say("%d files - %d agents: %d at work, %d in the queue" % (len(sessions), len(sessions),
                                                                       len(sessions) - waiting, waiting))
    dock.attach_session(sessions[0])
    return sessions[0]


def _more_marks(dock, lead):
    from hybriddesign.gui import review_task
    try:
        review_task.save_for(dock, lead)
        lead.reload()
        lead.send_back(MARKS_CHANGED)
    except Exception as exc:
        App.Console.PrintError("[HD] The marks were not given to the lead agent: %s\n" % exc)
        dock.refused("Not sent: %s" % exc)
        return None
    dock.attach_session(lead)
    return lead


def _standing(doc):
    from hybriddesign.ops import context, joints
    root = context.find_root(doc)
    return joints.components(root) if root is not None else []


def _agent_tasks():
    from hybriddesign import review_box
    from hybriddesign.gui import review
    for path, data in review_box.load_boxes(review.all_boxes()):
        if data.get("kind") == "agent_task" and status_of(data) in OPEN:
            yield path, data


WORDS = {"queued": "in the queue", "working": "working", "waiting": "waits for you", "review": "check it", "failed": "failed",
         "interrupted": "interrupted"}


INDENT = "    "
_open_cache = {"at": 0.0, "items": None}


def open_tasks(max_age=30.0, project=None):
    from hybriddesign import review_box
    if _open_cache["items"] is None or time.time() - _open_cache["at"] >= max_age:
        _read_open_tasks()
    return [(p, t) for p, t, data in _open_cache["items"] if project is None or review_box.belongs(data, project)]


def _copies_of_others(task_id):
    works = [(data.get("agent") or {}).get("work") for _path, data in _agent_tasks() if data.get("id") != task_id]
    return [work for work in works if work and os.path.isfile(work)]


def _read_open_tasks():
    out = []
    for path, data in _agent_tasks():
        st = status_of(data)
        if (data.get("agent") or {}).get("question") and st == "waiting":
            word = "asks a question"
        else:
            word = WORDS.get(st, st)
        label = (data.get("parts") or [{}])[0].get("label") or "?"
        whole = data.get("assembly")
        if whole and whole.get("own_file"):
            from hybriddesign.gui import agent_assembly
            label = agent_assembly.label_of(whole)
        elif whole:
            label = "%s (assembly)" % whole.get("label")
        out.append((data.get("created") or "", path, "%s - %s - %s" % (label, word, (data.get("title") or "")[:50]),
                    data))
    out.sort(key=lambda x: (x[0], x[1]), reverse=True)
    leads = dict((d.get("id"), []) for _c, _p, _t, d in out if d.get("assembly") and not d.get("lead"))
    tops = []
    for c, path, text, data in out:
        if data.get("lead") in leads:
            leads[data["lead"]].append((c, path, INDENT + text, data))
        else:
            tops.append((c, path, text, data))
    out = []
    for top in tops:
        given = [_key(p) for p in (top[3].get("agent") or {}).get("tasks") or []]
        out += [top] + sorted(leads.get(top[3].get("id"), []),
                              key=lambda r: given.index(_key(r[1])) if _key(r[1]) in given else len(given))
    _open_cache.update(at=time.time(), items=[(p, t, d) for _c, p, t, d in out])


def after_start():
    from hybriddesign import review_box
    from hybriddesign.gui import agent_worker
    for path, data in list(_agent_tasks()):
        if status_of(data) in LIVE + ("queued",) and _key(path) not in SESSIONS:
            s = session_for(path)
            if s.work:
                agent_worker.settle(s.work)
            why = ("HybridCAD closed while the task waited for its turn" if s.status == "queued" else
                   "HybridCAD closed while the agent worked")
            s._write("interrupted", note=why, by=review_box.SYSTEM)
            App.Console.PrintMessage(
                "[HD] Agent task %s was interrupted (%s): %s\n"
                % (data.get("id"), why, "accept, reject or send it back in the review (R)" if s.has_edits() else
                   "it had changed nothing, %s is free; Send back in the review (R) goes on with it" % s.part_label))
    relock()


def relock(doc=None):
    for path, data in list(_agent_tasks()):
        s = session_for(path)
        if s is not None and s.work and not s.holds_part():
            s._write(None)
        if s is not None and s.holds_part() and not s.locked:
            d = s.find_doc()
            if d is not None and (doc is None or d is doc):
                s.lock()


class _Opened(object):
    def copy_restored(self, doc):
        from hybriddesign import main_thread
        if main_thread.restored_kind() == main_thread.COPY or getattr(doc, "Temporary", False):
            return
        from PySide import QtCore
        QtCore.QTimer.singleShot(200, lambda: _safe(relock))

    def slotFinishSaveDocument(self, doc, path):
        from hybriddesign.gui import agent_lock
        for s in list(SESSIONS.values()):
            mine = (str(doc.Uid) == s.part_uid) if s.part_uid else (s.locked and s.doc_name == doc.Name)
            if (mine and path and os.path.normcase(path) == os.path.normcase(doc.FileName or "")
                    and os.path.normcase(path) != os.path.normcase(s.part_file or "")):
                s.part_file = path
                if s.locked:
                    agent_lock.rekey(s)
                say("task %s follows its part to %s" % (s.task_id, path))

    def slotDeletedDocument(self, doc):
        for s in list(SESSIONS.values()):
            if s.doc_name == doc.Name and s.locked and not s.restoring:
                s.unlock()


def _safe(fn, *args):
    try:
        fn(*args)
    except Exception as exc:
        say("%s: %s" % (getattr(fn, "__name__", fn), exc))


_installed = [False]


def install():
    if _installed[0]:
        return
    _installed[0] = True
    from hybriddesign import main_thread
    main_thread.add_app_observer(_Opened())
    from hybriddesign.gui import linked

    linked.RELOAD_LISTENERS.append(lambda name: _safe(relock))
    _safe(after_start)
    try:
        from PySide import QtWidgets
        QtWidgets.QApplication.instance().aboutToQuit.connect(shutdown)
    except Exception as exc:
        say("no quit hook: %s" % exc)


def shutdown():
    from hybriddesign.gui import agent_queue
    agent_queue.clear()
    del _later[:]
    _watch_later(False)
    for s in list(SESSIONS.values()):
        if s.proc is not None:
            s.stop(status=None)
        s._end_worker()
