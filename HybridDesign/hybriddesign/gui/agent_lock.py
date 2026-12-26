# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The lock of a part that is with the agent: from "Send to agent" until the user accepts or rejects its changes; an agent that ended without a change holds nothing (agent_task.Session.holds_part)."""
import os

import FreeCAD as App

TRANSPARENCY = 0.55
NODE_NAME = "HDAgentLock"
NOOP_STEPS = ("Sketch recompute",)
MODEL_TYPES = ("Part::Feature", "Sketcher::SketchObject", "PartDesign::Body", "App::Part", "App::Link",
               "Spreadsheet::Sheet", "Part::Part2DObject")
EXEMPT = ("HD_ReviewParts", "HD_Review", "HD_ReviewList", "HD_AgentAccess", "HD_AgentSetup")

PLACING = ("HD_Move", "HD_Joint", "HD_CollectJoints", "HD_AsBuiltJoint", "HD_Ground", "HD_Solve")

_locks = {}
_state = {"observers": None, "look": {}, "undo_held": False}


def doc_key(doc):
    path = getattr(doc, "FileName", "") or ""
    return ("file:" + os.path.normcase(os.path.abspath(path))) if path else ("name:" + doc.Name)


def session_of(doc):
    if doc is None or not _locks:
        return None
    return _locks.get(doc_key(doc))


def locked_documents():
    return [s.doc_name for s in _locks.values()]


def message(session):
    part = getattr(session, "part_label", None) or session.part_name
    if session.status in ("working", "waiting"):
        return ("%s is with the agent (task %s): locked while it works. In the review (R) choose the task in the list "
                "Agent tasks and wait, answer or press Stop" % (part, session.task_id))
    return ("%s is with the agent (task %s): locked until you decide on its changes. In the review (R) choose the task "
            "in the list Agent tasks and press Accept or Reject" % (part, session.task_id))


def _say(session):
    from hybriddesign.gui.commands import report_hint
    report_hint(message(session))


def lock(session):
    doc = session.doc()
    _locks[doc_key(doc)] = session
    _install()
    show_look(session)
    update_undo()
    App.Console.PrintLog("[HD] agent: %s locked for task %s\n" % (doc.Name, session.task_id))


def unlock(session):
    for key, s in list(_locks.items()):
        if s is session:
            _locks.pop(key, None)
    clear_look(session)
    update_undo()
    if not _locks:
        _uninstall()
    App.Console.PrintLog("[HD] agent: %s unlocked (task %s)\n" % (session.doc_name, session.task_id))


def rekey(session):
    for key, s in list(_locks.items()):
        if s is session:
            _locks.pop(key, None)
    try:
        _locks[doc_key(session.doc())] = session
    except Exception:
        pass


def _target_docs():
    import FreeCADGui as Gui
    out = []
    if App.ActiveDocument is not None:
        out.append(App.ActiveDocument)
    try:
        from hybriddesign.ops import review_element
        for sel in Gui.Selection.getSelectionEx("*", 0):
            for sub in (sel.SubElementNames or ("",)):
                try:
                    _owner, d = review_element.owner_of(sel.Object, sub)
                    out.append(d)
                except Exception:
                    out.append(sel.Object.Document)
    except Exception:
        pass
    return out


def refused(command):
    if not _locks:
        return False
    from hybriddesign.gui import commands
    if command in commands.VIEW_ONLY_COMMANDS or command in EXEMPT:
        return False
    active = App.ActiveDocument
    for doc in _target_docs():
        s = session_of(doc)
        if s is not None and not s.editing and not (command in PLACING and doc.Name != active.Name):
            if command.startswith("HD_Sketch_") or command in ("HD_Measure",):
                continue
            _say(s)
            return True
    return False


def held(doc):
    s = session_of(doc)
    return "" if s is None or s.editing or getattr(s, "restoring", False) else message(s)


def refuse_change(doc):
    text = held(doc)
    if text:
        from hybriddesign import HDError
        raise HDError(text)


class _GuiWatch(object):
    def slotInEdit(self, vp):
        try:
            obj = vp.Object
            s = session_of(obj.Document)
        except Exception:
            return
        if s is None or s.editing:
            return
        from PySide import QtCore

        def close():
            import FreeCADGui as Gui
            doc = obj.Document
            before = doc.UndoCount
            s.restoring = True
            try:
                gdoc = Gui.getDocument(doc.Name)
                if gdoc is not None and gdoc.getInEdit() is not None:
                    gdoc.resetEdit()
                if Gui.Control.activeDialog():
                    Gui.Control.closeDialog()

                if doc.UndoCount == before + 1 and doc.UndoNames[0] in NOOP_STEPS:
                    doc.undo()
            except Exception as exc:
                App.Console.PrintLog("[HD] agent lock: the edit was not closed (%s)\n" % exc)
            finally:
                s.restoring = False
            _say(s)
        QtCore.QTimer.singleShot(0, close)

    def slotActivateDocument(self, gdoc):
        update_undo()


def _read_again(link):
    from hybriddesign.gui import agent_task
    if any(getattr(s, "restoring", False) for s in agent_task.SESSIONS.values()):
        return True
    try:
        return any(doc.Restoring for doc in App.listDocuments().values())
    except Exception:
        return False


class _AppWatch(object):
    def slotChangedObject(self, obj, prop):
        try:
            s = session_of(obj.Document)
        except Exception:
            return
        if s is None or s.editing or getattr(s, "restoring", False):
            return
        if not any(obj.isDerivedFrom(t) for t in MODEL_TYPES):
            return
        if prop in ("Label2", "Visibility", "Shape", "Placement") or prop.startswith("_"):
            if prop != "Placement" or obj.isDerivedFrom("App::Link"):
                return
        if prop == "LinkedObject" and _read_again(obj):
            return
        try:
            if obj.Document.Restoring or obj.Document.Recomputing:
                return
        except Exception:
            pass
        what = "%s.%s" % (obj.Label, prop)
        if what not in s.user_changes:
            s.user_changes.append(what)
            s.user_changed(what)

    def slotRecomputedDocument(self, doc):
        s = session_of(doc)
        if s is not None:
            show_look(s)


def _install():
    if _state["observers"] is not None:
        return
    from hybriddesign import main_thread
    gw, aw = _GuiWatch(), _AppWatch()
    main_thread.add_gui_observer(gw)
    main_thread.add_app_observer(aw)
    _state["observers"] = (gw, aw)


def _uninstall():
    obs, _state["observers"] = _state["observers"], None
    if obs is None:
        return
    from hybriddesign import main_thread
    main_thread.remove_gui_observer(obs[0])
    main_thread.remove_app_observer(obs[1])


def update_undo():
    from hybriddesign.gui import undo_gate
    want = session_of(App.ActiveDocument) is not None
    if want and not _state["undo_held"]:
        undo_gate.hold_agent(True)
        _state["undo_held"] = True
    elif not want and _state["undo_held"]:
        undo_gate.hold_agent(False)
        _state["undo_held"] = False


def _roots(session):
    from hybriddesign.ops import assembly_report
    doc = session.doc()
    root = session.part()
    out = []
    for obj in [root] if root is not None else assembly_report.top_level(doc):
        try:
            out.append(obj.ViewObject.RootNode)
        except Exception as exc:
            App.Console.PrintLog("[HD] agent lock: %s left opaque (%s)\n" % (obj.Name, exc))
    return out


def _face_sets(session):
    if session.whole_file:
        return _roots(session)
    from hybriddesign.gui import gpu_csg
    try:
        vp, _obj = gpu_csg.drawing_view_provider(session.part())
        if vp is None:
            return []
        _found, plan = gpu_csg._mode_paths(vp)
    except Exception as exc:
        App.Console.PrintLog("[HD] agent lock: the part's display not read (%s)\n" % exc)
        return []
    return [entry[1] for entry in plan if entry[0] == "faces"]


def show_look(session):
    clear_look(session)
    from pivy import coin
    from hybriddesign.gui import held_nodes
    inserted = held_nodes.Inserted()
    for sep in _face_sets(session):
        try:
            mat = coin.SoMaterial()
            mat.setName(NODE_NAME)
            for field in (mat.ambientColor, mat.diffuseColor, mat.specularColor, mat.emissiveColor, mat.shininess):
                field.setIgnored(True)
            mat.transparency.setValue(TRANSPARENCY)
            mat.setOverride(True)
            inserted.put(sep, mat, 0)
        except Exception as exc:
            App.Console.PrintLog("[HD] agent lock: a face set left opaque (%s)\n" % exc)
    _state["look"][id(session)] = inserted
    return len(inserted)


def clear_look(session):
    inserted = _state["look"].pop(id(session), None)
    if inserted is not None:
        inserted.take_out("agent lock: a node")


def look_nodes(session):
    out = 0
    for sep, mat in _state["look"].get(id(session), []):
        try:
            if sep.findChild(mat) >= 0:
                out += 1
        except Exception:
            pass
    return out
