# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The agent of an assembly's OWN file: where the components stand, the joints between them, what is grounded, which parts are put in."""
import os

import FreeCAD as App

from hybriddesign.gui import agent_task, agent_tools

NAME = "assembly"

INTRO = (
    "You are the assembly agent of HybridCAD (FreeCAD 26 + the HybridDesign workbench). Your task is the assembly's OWN "
    "file: where its components stand, the joints between them, what is grounded, which parts are put in. The components are "
    "links to parts in files of their own: their shapes you cannot change - when the task needs that, do the rest and "
    "name it in the summary.\n"
    "1. Read the task with `task` (`task_picture` shows what the user saw). `assembly` lists the components (name, place, "
    "box), the joints and what is wrong; element names of a component with `element` / `element_info` (object: the "
    "component's name).\n"
    "2. Change it with `insert_part` and with `operation`: ground one component first, then joint the others to it (joint: "
    "an element of each side); place only what no joint holds; delete_joint; solve. A joint is better than a place typed "
    "in: it holds when a part changes. Do not use run_python for what these do. Leave alone what the task does not name: "
    "its joints and its place.\n"
    "3. Check: `assembly` again (every place, gap_mm 0, no problems), `geometry_check` interference of the parts that "
    "meet. Then finish.\n"
    "What follows is said of a part and holds for the assembly's document in its place. ")


def label_of(assembly):
    return "%s (places and joints)" % (assembly.get("label") or assembly.get("doc") or "?")


def _depends(doc):
    return [d for d in doc.getDependentDocuments() if d is not doc]


def why_not(doc, session=None):
    try:
        agent_task.check_document(doc, session)
    except ValueError as exc:
        return str(exc)
    parts = _depends(doc)
    busy = [s.part_label for s in agent_task.SESSIONS.values() if not s.LEAD and s is not session
            and (s.status in ("queued", "working") or s in agent_task._later) and s.find_doc() in parts]
    if busy:
        return "still with their agents: %s" % ", ".join(sorted(busy))
    unsaved = [d.Label for d in parts if _changed(d)]
    if unsaved:
        return ("the agent of an assembly reads the parts from their files, and %s changed since saved: save %s first"
                % (", ".join(sorted(unsaved)), "it" if len(unsaved) == 1 else "them"))
    return None


def _changed(doc):
    import FreeCADGui as Gui
    try:
        return not doc.FileName or bool(Gui.getDocument(doc.Name).Modified and doc.UndoCount)
    except Exception:
        return False


class AssemblySession(agent_task.Session):
    whole_file = True

    def __init__(self, folder, data):
        agent_task.Session.__init__(self, folder, data)
        self._is_the_file()

    def _is_the_file(self):
        a = self.data.get("assembly") or {}
        self.doc_name, self.part_name = a.get("doc", ""), ""
        self.part_file, self.part_uid = a.get("file", ""), a.get("doc_uid", "")
        self.part_label = label_of(a)

    def reload(self):
        agent_task.Session.reload(self)
        self._is_the_file()

    def instructions(self, path):
        return agent_tools.instructions(path, full=self.full_access, intro=INTRO, files=self.files_said())

    def check(self):
        doc = agent_task.Session.check(self)
        why = why_not(doc, self)
        if why:
            raise ValueError("%s: %s" % (self.part_label, why))
        return doc

    def remember(self, what):
        pass

    def marked_parts(self):
        return []

    def _task_file(self, doc, rework):
        return dict(agent_task.Session._task_file(self, doc, rework), role="assembly")

    def _prompt_head(self):
        return ["Задание %s в HybridCAD. Файл сборки %s (документ %s): расстановка деталей, соединения, закрепление, "
                "вставка деталей." % (self.task_id, os.path.basename(self.part_file), self.doc_name),
                "Текст задания:", self.data.get("text") or "",
                "Прочитай задание инструментом task, посмотри сборку инструментом assembly, измени её, проверь (assembly, "
                "geometry_check), затем вызови finish с кратким итогом.",
                "Ты работаешь в своём FreeCAD без окна, над копией файла сборки; в сам файл твой результат попадёт, когда "
                "ты вызовешь finish. Файлы деталей не меняй."]

    def describe(self):
        out = agent_task.Session.describe(self)
        out["coordinates"] = "the assembly's, mm"
        out["edit_part"] = "the assembly's own file: places, joints, grounding, inserted parts"
        return out


def give(lead, text, pictures):
    from hybriddesign import review_box
    from hybriddesign.gui import review, review_task
    fields = dict(review_task.task_fields([]), lead=lead.task_id, lead_text=lead.data.get("text") or "",
                  assembly=dict(lead.data["assembly"], own_file=True))
    folder = review_task.new_task(review.project_of(review.project_root(lead.doc())), "", text, pictures, fields,
                                  by=review_box.LEAD)[0]
    App.Console.PrintLog("[HD] agent: task for the file of the assembly %s in %s\n" % (lead.doc_name, folder))
    return agent_task.session_for(folder)
