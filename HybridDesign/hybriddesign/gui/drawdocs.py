# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""DrawDocs in the window: the drawing of a part, a tab beside the 3D view."""
import json
import os
import re
import time
import traceback

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from hybriddesign import HDError, main_thread
from hybriddesign.drawdocs import part as part_mod, standards, store
from hybriddesign.gui.drawdocs_edit import Hand
from hybriddesign.gui.drawdocs_own import FIRST
from hybriddesign.gui.drawdocs_panel import Panel, WIDTH
from hybriddesign.gui.drawdocs_paper import Paper
from hybriddesign.gui.drawdocs_strip import Strip

TAB = "DRAWDOCS"
LIMIT_S = 1800
AT_ONCE = 10
PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign/DrawDocs"
COMPOSE, READ = 1, 2
KEEP_MS = 1000
LOOK_MS = 300
REST_MS = 1200
UNDO = 100
CRAMPED = "A tolerance has little room where its size stands. Update looks for the places anew."

DRAWING = "The sheet is being drawn: it can be changed by hand when it is ready"
FIXED = {"draft": "This is a draft: press Update to place the sizes, then they can be moved",
         "general": "The sizes of this sheet stand in tables: they cannot be moved by hand",
         None: "This sheet was made by an older version: press Update, then it can be changed by hand"}

_tabs = []
_projects = {}
_area = [None]
_watch = [None]
_look_timer = [None]
_changed = [0.0]
_ribbon_before = [None]


def selected_parts():
    from hybriddesign.gui import review_task
    from hybriddesign.ops import context
    doc = App.ActiveDocument
    if doc is None:
        raise HDError("Open a design first")
    parts, seen = [], set()
    for sel in Gui.Selection.getSelectionEx("*", 0):
        for sub in sel.SubElementNames or ("",):
            for found, _drawn_path, path in review_task._parts_of(sel.Object, sub):
                if (found.Document.Name, found.Name) not in seen:
                    seen.add((found.Document.Name, found.Name))
                    parts.append((found, (sel.Object.Document.Name, sel.Object.Name, path)))
    if not parts:
        body = context.view_body(doc)
        bodies = [body] if body is not None else [b for b in context.all_bodies(doc) if _has_solid(b)]
        if len(bodies) == 1:
            parts = [(bodies[0], None)]
    if not parts:
        raise HDError("Select the part to draw", "A face of it in the view, or its body in the tree")
    if len(parts) > AT_ONCE:
        raise HDError("%d parts are selected" % len(parts), "Up to %d are drawn at once" % AT_ONCE)
    return parts


def _has_solid(obj):
    shape = getattr(obj, "Shape", None)
    return shape is not None and not shape.isNull() and bool(shape.Solids)


def _material_of(obj):
    for prop in ("ShapeMaterial", "Material"):
        m = getattr(obj, prop, None)
        name = getattr(m, "Name", "") if m is not None else ""
        if name and name != "Default":
            try:
                density = App.Units.Quantity(m.PhysicalProperties["Density"]).getValueAs("g/cm^3").Value
            except Exception:
                density = None
            return {"name": name, "density": round(density, 3) if density else None}
    return None


def _names_of(obj):
    from hybriddesign.ops import context
    names = [context.part_title(obj), obj.Label]
    part = context.component_of(obj)
    bodies = [b for b in context.all_bodies(obj.Document) if _has_solid(b)]
    if part is not None and (len(bodies) < 2 or not context.is_assembly(part)):
        names.append(part.Label)
    if len(bodies) < 2:
        names.append(os.path.splitext(os.path.basename(obj.Document.FileName))[0])
    return list(dict.fromkeys(names))


def _bare(shape):
    import Part
    out = Part.Shape(shape)
    out.Placement = App.Placement()
    return out


def new_drawing():
    from hybriddesign.gui import review
    from hybriddesign.ops import context
    parts = selected_parts()
    root = review.project_root(App.ActiveDocument)
    for obj, _shown in parts:
        if not root.FileName or not obj.Document.FileName:
            raise HDError("Save the design first", "Its drawings are kept in the folder %s beside its file" % store.FOLDER)
        if not _has_solid(obj):
            raise HDError("%s has no solid to draw" % context.part_title(obj))
    for obj, shown in parts:
        open_sheet(root, obj, shown)


def open_sheet(root, obj, shown=None):
    from hybriddesign.gui import review
    project = project_of(root.FileName)
    file, name = obj.Document.FileName, obj.Name
    tab = next((t for t in _tabs if t.project is project and t.is_of(file, name)), None)
    if tab is None:
        tab = SheetTab(project, root.Name, file, name, review.doc_uid(obj.Document), _names_of(obj), _material_of(obj))
        _show(tab)
        tab.begin()
    tab.shown = shown or tab.shown
    area().setActiveSubWindow(tab.window_of)
    return tab


def project_of(main_file):
    key = os.path.normcase(os.path.abspath(main_file))
    if key not in _projects:
        project = _projects[key] = store.Project(main_file)
        if not project.product["items"]:
            project.product["options"].setdefault("standard", App.ParamGet(PREF).GetString("Standard", standards.DEFAULT))
    return _projects[key]


def update_drawing():
    _in_front().update_sheet()


def tool(kind):
    tab = _in_front()
    tab.finish()
    tab.hand.begin_tool(kind)


def by_hand(what):
    tab = _in_front()
    tab.finish()
    tab.hand.asked(what)


def save_as(kind):
    _in_front().save_as(kind)


def front():
    w = area()
    w = w.currentSubWindow() if w is not None else None
    w = w.widget() if w is not None else None
    return w if isinstance(w, SheetTab) else None


def _in_front():
    tab = front()
    if tab is None:
        raise HDError("Open a drawing first", "Select a part and press New Drawing")
    return tab


def area():
    if _area[0] is None:
        _area[0] = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
        if _area[0] is not None:
            _area[0].subWindowActivated.connect(_activated)
    return _area[0]


def _show(tab):
    from hybriddesign.gui import commands
    if _watch[0] is None:
        _watch[0] = _Watch()
        main_thread.add_app_observer(_watch[0])
    _tabs.append(tab)
    tab.window_of = area().addSubWindow(tab)
    tab.window_of.setAttribute(QtCore.Qt.WA_DeleteOnClose)
    tab.window_of.setWindowIcon(QtGui.QIcon(commands.icon_for("HD_NewDrawing")))
    tab.show()


def _activated(window):
    from hybriddesign.gui import ribbon
    if window is None:
        return
    tab = window.widget()
    if isinstance(tab, SheetTab):
        now = ribbon.current_tab()
        if now != TAB and ribbon.set_tab(TAB):
            _ribbon_before[0] = now
        tab.look()
    else:
        before, _ribbon_before[0] = _ribbon_before[0], None
        if before and ribbon.current_tab() == TAB:
            ribbon.set_tab(before)


class _Watch(object):
    def slotRecomputedDocument(self, _doc):
        _changed[0] = time.monotonic()
        _look_later()

    slotUndoDocument = slotRedoDocument = slotRecomputedDocument

    def copy_restored(self, _doc):
        _look_later()

    def slotDeletedDocument(self, doc):
        gone = [t for t in _tabs if t.root == doc.Name]
        if gone:
            QtCore.QTimer.singleShot(0, lambda: [t.window_of.close() for t in gone if t in _tabs])
        _look_later()


def _look_later():
    if not _tabs:
        return
    if _look_timer[0] is None:
        _look_timer[0] = QtCore.QTimer()
        _look_timer[0].setSingleShot(True)
        _look_timer[0].setInterval(LOOK_MS)
        _look_timer[0].timeout.connect(_look)
    _look_timer[0].start()


def _look():
    for tab in [t for t in _tabs if t.seen()]:
        tab.look()


class SheetTab(QtWidgets.QWidget):
    def __init__(self, project, root, file, name, uid, names, material):
        super().__init__()
        self.project, self.root = project, root
        self.file, self.name, self.uid = file, name, uid
        self.names, self.material = names, material
        self.label = names[0]
        self.shown = None
        self.window_of = None
        self.standard = project.standard
        self.pages, self.report, self.model, self.mass = [], None, None, None
        self.record = self.record_view = None
        self.by, self.layout, self.edits = None, None, {}
        self.past, self.future = [], []
        self.drawn = None
        self._job = self._running = self._next = 0
        self._asked = None
        self._draft = None
        self._held = False
        self._sent = self._planned = None
        self._rest = QtCore.QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.timeout.connect(self._rested)
        self._now = self._tried = None
        self._after = None
        self._keeping = QtCore.QTimer(self)
        self._keeping.setSingleShot(True)
        self._keeping.setInterval(KEEP_MS)
        self._keeping.timeout.connect(self._keep_sheet)
        self.setObjectName("HDSheet")
        self.paper, self.panel, self.strip = Paper(), Panel(), Strip()
        self.hand = Hand(self)
        board = QtWidgets.QWidget()
        rows = QtWidgets.QVBoxLayout(board)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(0)
        rows.addWidget(self.paper, 1)
        rows.addWidget(self.strip)
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        split.addWidget(board)
        split.addWidget(self.panel)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setSizes([2000, WIDTH])
        split.setChildrenCollapsible(False)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)
        self.panel.card_edited.connect(self._card_edited)
        self.panel.options_edited.connect(lambda: self.draw(COMPOSE))
        self.panel.standard_picked.connect(self._standard_picked)
        self.panel.update_asked.connect(self.update_sheet)
        self.strip.update_asked.connect(self.update_sheet)
        self.panel.follow_asked.connect(self._follow)
        self.panel.hand_asked.connect(self.hand.without)
        self.panel.sized.given.connect(self.hand.tolerance)
        self.panel.sized.done.connect(self.paper.setFocus)
        self.panel.sized.preferred = App.ParamGet(PREF).GetBool("Deviations", True)
        self.panel.sized.beside_picked.connect(lambda on: App.ParamGet(PREF).SetBool("Deviations", on))
        self.panel.own.told.connect(self._own_told)
        self.panel.own.done.connect(self.hand.written)
        self.panel.own.words.left.connect(self.hand.words_left)
        self.panel.own.given_up.connect(self.hand.given_up)
        self.paper.menu_asked.connect(self._menu)
        self.paper.cancel_asked.connect(self.cancel)
        self._entitle()

    def is_of(self, file, name):
        return name == self.name and os.path.normcase(os.path.abspath(file)) == os.path.normcase(os.path.abspath(self.file))

    def part(self):
        for doc in App.listDocuments().values():
            if doc.FileName and self.is_of(doc.FileName, self.name):
                return doc.getObject(self.name)
        return None

    def begin(self):
        self.panel.follow.setChecked(App.ParamGet(PREF).GetBool("Follow", True))
        sheet = self.project.load_sheet(self.file, self.name, self.standard)
        self.panel.set_standard(self.standard)
        self.panel.set_card(self.card_kept())
        self._entitle()
        if sheet is not None or not self.drawn:
            self.panel.set_options((sheet or {}).get("options") or {})
        if sheet is not None:
            self.drawn = {"card": sheet.get("card"), "options": sheet.get("options")}
            self.edits, self.past, self.future = sheet.get("edits") or {}, [], []
            if sheet.get("form") == part_mod.RECORD and sheet.get("record"):
                self.record, self.record_view = sheet["record"], [self.drawn["options"]["side"], self.drawn["options"]["turn"]]
            else:
                sheet = dict(sheet, by=sheet.get("by") if sheet.get("form") == part_mod.RECORD else None, layout=None)
            self._take(sheet)
            self.look()
            return
        obj = self.part()
        if self.drawn and (obj is None or not _has_solid(obj)):
            self.drawn = None
            self._take({"pages": [], "report": None, "model": None})
        self.draw(COMPOSE)

    def _standard_picked(self, key):
        self.finish()
        App.ParamGet(PREF).SetString("Standard", key)
        try:
            self.project.set_standard(key)
        except OSError as exc:
            self._not_kept(exc)
        self.look()

    def _known(self):
        prefs = App.ParamGet(PREF)
        company = {"org": prefs.GetString("Company", ""), "signatures": {
            role: prefs.GetString("Sign%d" % n, "") for n, role in enumerate(store.ROLES) if prefs.GetString("Sign%d" % n, "")}}
        if self.standard != standards.DEFAULT:
            company[self.standard] = json.loads(prefs.GetString("Company_" + self.standard, "") or "{}")
        return {"label": self.names, "uid": self.uid, "material": self.material, "company": company, "standard": self.standard}

    def card_kept(self):
        return self.project.card(self.file, self.name, **self._known())

    def _keep_card(self, card):
        self.project.save_card(self.file, self.name, card, **self._known())
        prefs, options = App.ParamGet(PREF), self.project.product["options"]
        prefs.SetString("Company", options["org"])
        for n, role in enumerate(store.ROLES):
            prefs.SetString("Sign%d" % n, options["signatures"].get(role, ""))
        if self.standard != standards.DEFAULT:
            prefs.SetString("Company_" + self.standard, json.dumps({k: v for k, v in options[self.standard].items() if k != "date"}))

    def _entitle(self):
        card = self.panel.card() if self.drawn else self.card_kept()
        self.setWindowTitle((" ".join(x for x in (card["designation"], card["name"]) if x) or self.label).replace("[*]", ""))

    def _card_edited(self):
        card = self.panel.card()
        try:
            self._keep_card(card)
        except OSError as exc:
            self._not_kept(exc)
        self._entitle()
        self.draw(COMPOSE)

    def _camera_frame(self):
        from hybriddesign.gui import review_task
        obj = self.part()
        try:
            active, places = App.ActiveDocument.Name, [self.shown[0]] if self.shown else []
            places.append(obj.Document.Name)
            where = active if active in places else places[0]
            turn = Gui.getDocument(where).ActiveView.getCameraOrientation()
            if self.shown and where == self.shown[0]:
                place = App.Placement(review_task._placement(App.getDocument(where).getObject(self.shown[1]), self.shown[2]))
            else:
                place = obj.getGlobalPlacement()
        except Exception as exc:
            App.Console.PrintLog("[HD] drawing: the 3D view was not read (%s)\n" % exc)
            return None
        turn = place.Rotation.inverted() * turn
        up, toward = turn.multVec(App.Vector(0, 1, 0)), turn.multVec(App.Vector(0, 0, 1))
        sides = [App.Vector(*(s if k == n else 0 for k in range(3))) for n in range(3) for s in (1, -1)]
        toward = max(sides, key=toward.dot)
        up = max((s for s in sides if abs(s.dot(toward)) < 0.5), key=up.dot)
        return [list(up.cross(toward)), list(up), list(toward)]

    def finish(self):
        self.panel.flush()
        self.hand.settle()

    def update_sheet(self):
        self.finish()
        self.draw(READ)

    def draw(self, what):
        if self._running:
            self._next = max(self._next, what)
            return
        from hybriddesign.drawdocs.eskd import fc_export
        from hybriddesign.gui import compute_pool
        card, options = self.panel.card(), self.panel.options(self._camera_frame)
        view = [options["side"], options["turn"]]
        if what == COMPOSE and self.drawn and options == self.drawn["options"] and self._at_once(card, self.edits):
            return
        self._keep_now()
        if what == READ or self.record is None or view != self.record_view:
            obj = self.part()
            if obj is None or not _has_solid(obj):
                self.look()
                return
            what = READ
            self._rest.stop()
            shapes, request = part_mod.request(fc_export.part_source(obj), options, card, self.edits, self._said())
        else:
            shapes, request = {}, {"record": self.record, "options": options, "card": card, "edits": self.edits, "was": self._said()}
        request["waited"] = True
        self._job += 1
        self._running, self._held, self._sent = what, False, self.edits
        number, asked = self._job, {"card": card, "options": options}
        self.paper.busy("Reading the part and drawing its sheet..." if what == READ else "Drawing the sheet...")
        self.hand.stand()
        self._asked = compute_pool.submit("drawing", shapes, request, limit=LIMIT_S,
                                          callback=lambda answer: self._answered(number, asked, answer),
                                          progress=lambda said: self._heard(number, asked, said))

    @property
    def last_sign(self):
        return json.loads(App.ParamGet(PREF).GetString("Roughness", "") or "null") or FIRST

    def _own_told(self):
        if self.panel.own.kind == "rough":
            App.ParamGet(PREF).SetString("Roughness", json.dumps(self.panel.own.fields()))
        self.hand.own_told()

    def why_not(self):
        if self.layout and self.record:
            return ""
        return DRAWING if self._running else FIXED.get(self.by, FIXED[None]) if self.pages else "There is no sheet yet"

    def change(self, edits):
        if edits == self.edits:
            return False
        before = self.edits
        if self.why_not() or not self._at_once(self.drawn["card"], edits):
            return False
        self.past, self.future = (self.past + [before])[-UNDO:], []
        return True

    def undo(self):
        self._go(self.past, self.future, "There is no change by hand to take back on this sheet")

    def redo(self):
        self._go(self.future, self.past, "There is no change by hand to do again on this sheet")

    def _go(self, back, forth, nothing):
        why = self.why_not() or ("" if back else nothing)
        if why:
            self.strip.say(why)
            return
        now = self.edits
        if self._at_once(self.drawn["card"], back[-1]):
            back.pop()
            forth.append(now)

    def _said(self):
        if not self.layout or not (self.edits or self.past or self.future):
            return {}
        from hybriddesign.drawdocs.auto import edit
        return edit.things(self.layout, part_mod.planned(self.record))

    def _at_once(self, card, edits, was=None):
        if not self.layout or not self.record:
            return False
        try:
            answer = part_mod.compose(self.record, card, self.drawn["options"], layout=self.layout, edits=edits, was=was)
        except Exception:
            App.Console.PrintLog("[HD] drawing: not drawn from its layout\n%s\n" % traceback.format_exc())
            return False
        if answer is None:
            return False
        self.drawn, self.edits = dict(self.drawn, card=card), answer["edits"]
        self._take(answer)
        self._offer()
        self._keeping.start()
        return True

    def _offer(self):
        cramped = bool((self.report or {}).get("anew")) and self.edits != self._planned
        if cramped != (self.panel.state.text() == CRAMPED) and self.panel.state.text() in ("", CRAMPED):
            self.panel.set_state(CRAMPED if cramped else "", update=cramped)

    def _keep_now(self):
        if self._keeping.isActive():
            self._keeping.stop()
            self._keep_sheet()

    def _heard(self, number, asked, said):
        if self not in _tabs or number != self._job:
            return
        self.paper.busy(said["words"])
        if said.get("answer"):
            self._draft = asked, said["answer"]
            if not self.pages:
                self.paper.set_pages(said["answer"]["pages"])

    def _settle(self, draft):
        if draft is None or self.pages:
            return False
        self.drawn = draft[0]
        self._take(draft[1])
        self._keep_sheet()
        return True

    def cancel(self):
        if not self._running:
            return
        draft = self._draft
        self._drop()
        self._held = True
        self.paper.busy("")
        drafted = self._settle(draft)
        self.paper.message("" if self.pages else "The sheet was not made: cancelled")
        self.hand.stand()
        self.panel.set_state("Cancelled: %s." % ("the views are drawn, the sizes are not" if drafted else
                                                 "this is the sheet as it was before" if self.pages else "there is no sheet yet"), update=True)

    def _drop(self):
        from hybriddesign.gui import compute_pool
        if self._running:
            compute_pool.pool().cancel(self._asked)
        self._job += 1
        self._running = self._next = 0
        self._asked = self._after = self._draft = None

    def _answered(self, number, asked, answer, waits=300):
        if self not in _tabs or number != self._job:
            return
        if waits and self.hand.busy():
            QtCore.QTimer.singleShot(100, lambda: self._answered(number, asked, answer, waits - 1))
            return
        self._running = 0
        meanwhile = self.edits if self.edits is not self._sent else None
        draft, self._draft = self._draft, None
        if answer.get("ok"):
            was = self._said()
            self.record, self.record_view = answer["record"], [asked["options"]["side"], asked["options"]["turn"]]
            self.drawn = asked
            if answer.get("layout"):
                from hybriddesign.drawdocs.auto import edit
                self.edits = self._planned = answer["edits"] or {}
                self.past, self.future = (edit.carried(answer["layout"], rows, part_mod.planned(self.record), was) for rows in (self.past, self.future))
            self._take(answer)
            if meanwhile is not None:
                self._at_once(asked["card"], meanwhile, was)
            self._keep_sheet()
        elif not self._next:
            self._failed(answer.get("error") or "", draft)
            return
        if self._next:
            what, self._next = self._next, 0
            self.draw(what)
            return
        self.paper.busy("")
        self.look()
        after, self._after = self._after, None
        if after is not None:
            after()

    def _take(self, answer):
        self.pages, self.report = answer["pages"], answer["report"]
        self.model, self.mass = answer["model"], answer.get("mass")
        self.by, self.layout = answer.get("by"), answer.get("layout")
        self.paper.set_pages(self.pages)
        self.hand.renew()
        faults = len(set(self.report.get("errors") or []) | set(self.report.get("print") or []))
        self.paper.warn("" if not faults and self.report.get("release_ok", True) else
                        "Draft, not for production: %s" % ("%d thing%s to put right, listed in Check" % (faults, "" if faults == 1 else "s")
                                                           if faults else "the sizes are not placed"))
        self.panel.set_mass(self.mass)
        self.panel.set_report(self.report, (self.drawn or {}).get("options"))
        self.panel.set_by_hand(self.edits if self.layout else {})
        self.hand.tell_panel()

    def _failed(self, error, draft):
        self._after = None
        self.paper.busy("")
        reason = (error.strip().splitlines() or ["no reason was given"])[-1]
        what = "The sizes were not placed" if self._settle(draft) else "The sheet was not made"
        App.Console.PrintError("[HD] The drawing of %s: %s: %s\n" % (self.label, what[0].lower() + what[1:], error.strip()))
        self.paper.message("%s: %s" % (what, reason))
        self.hand.stand()
        self.panel.set_state("%s: %s" % (what, reason), update=True)

    def _keep_sheet(self):
        from hybriddesign import build_info
        self._keeping.stop()
        try:
            self._keep_card(self.drawn["card"])
            self.project.save_sheet(self.file, self.name, {
                "part": {"uid": self.uid, "label": self.label}, "made": getattr(build_info, "VERSION", ""), "card": self.drawn["card"],
                "options": self.drawn["options"], "model": self.model, "mass": self.mass, "report": self.report, "pages": self.pages,
                "form": part_mod.RECORD, "by": self.by, "edits": self.edits, "layout": self.layout, "record": self.record if self.layout else None})
        except OSError as exc:
            self._not_kept(exc)

    def _not_kept(self, exc):
        from hybriddesign.gui import commands
        commands.report_error(HDError("The drawing was not saved: %s" % exc, "Check the folder %s" % self.project.folder))

    def look(self):
        follow = App.ParamGet(PREF).GetBool("Follow", True)
        self.panel.follow.setChecked(follow)
        if self._running:
            return
        if self.standard != self.project.standard:
            self._keep_now()
            self.standard = self.project.standard
            self.begin()
            return
        if self._held:
            return
        obj = self.part()
        card = self.card_kept()
        if obj is None:
            self.panel.set_state("%s is not open: %s." % (os.path.basename(self.file), "the sheet is shown as it was saved" if self.pages
                                                          else "its sheet cannot be made"), enabled=False)
            return
        if not _has_solid(obj):
            self.panel.set_state("The part has no solid now: %s." % ("the sheet is of what it was" if self.pages else
                                                                     "there is nothing to draw"), update=True)
            return
        if self.drawn and self.drawn.get("card") != card:
            self.panel.set_card(card)
            self._entitle()
            self.draw(COMPOSE)
            if self._running:
                return
        self._now = part_mod.signature(_bare(obj.Shape))
        changed = self.model is not None and not part_mod.same_model(self.model, self._now)
        tried = self._tried is not None and part_mod.same_model(self._tried, self._now)
        if self.pages and not self.layout and self.by is None and (follow or not changed) and not tried:
            self._tried = self._now
            self.draw(READ)
            return
        follow = follow and changed and not tried
        if follow:
            self._rest.start(max(0, REST_MS - round(1000 * (time.monotonic() - _changed[0]))))
        self.panel.set_state("The part has changed since this sheet was made." if changed and not follow else "", update=changed and not follow)
        self._offer()

    def seen(self):
        rest, before = QtGui.QRegion(), False
        for w in area().subWindowList(QtWidgets.QMdiArea.StackingOrder):
            if w is self.window_of:
                rest, before = QtGui.QRegion(w.geometry()) if w.isVisible() and not w.isMinimized() else QtGui.QRegion(), True
            elif before and w.isVisible() and not w.isMinimized():
                rest -= QtGui.QRegion(w.geometry())
        return not rest.isEmpty()

    def _rested(self):
        if self not in _tabs or self._running or self._held or not self.seen():
            return
        if self.hand.busy():
            self._rest.start(REST_MS)
            return
        self._tried = self._now
        self.draw(READ)

    def _follow(self, on):
        App.ParamGet(PREF).SetBool("Follow", on)
        self._rest.stop()
        self._tried = None
        self._held = self._held and not on
        self.look()

    def save_as(self, kind):
        self.finish()
        if self._running:
            self._after = lambda: self.save_as(kind)
            self.strip.say("The sheet is being drawn: the %s is saved when it is ready" % kind)
            return
        if not self.pages:
            raise HDError("There is no sheet to save")
        errors = len(self.report.get("errors") or []) + len(self.report.get("print") or [])
        if errors and not self._ask("The check found %d thing%s to put right on this sheet (they are listed on the right). Save the "
                                    "%s all the same?" % (errors, "" if errors == 1 else "s", kind)):
            return
        folder = self.project.folder
        os.makedirs(folder, exist_ok=True)
        name = re.sub(r'[<>:"/\\|?*]+', "_", self.windowTitle()).strip() or "sheet"
        path, _filter = QtWidgets.QFileDialog.getSaveFileName(
            Gui.getMainWindow(), "Save the drawing as %s" % kind, os.path.join(folder, "%s.%s" % (name, kind.lower())),
            "%s (*.%s)" % (kind, kind.lower()))
        if path:
            self.write(kind, path)

    def write(self, kind, path):
        from hybriddesign.drawdocs import dxf, pdf
        from hybriddesign.gui import commands
        card = self.drawn["card"]
        try:
            if kind == "PDF":
                pdf.write(path, self.pages, self.windowTitle(), card["signs"].get(store.ROLES[0], ""))
            else:
                dxf.write(path, self.pages)
        except OSError as exc:
            raise HDError("The file was not written: %s" % exc, "Close it in the program that shows it and save again")
        commands.answer("Saved: %s" % path)

    def _ask(self, text):
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, "Drawing", text, QtWidgets.QMessageBox.NoButton, self)
        save = box.addButton("Save", QtWidgets.QMessageBox.AcceptRole)
        box.addButton("Cancel", QtWidgets.QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is save

    def _menu(self, pos):
        from hybriddesign.gui import commands
        if self.hand.tool:
            self.finish()
            self.hand.end_tool()
            return
        menu = QtWidgets.QMenu(self)

        def add(text, runner, rows=menu):
            action = rows.addAction(text)
            action.triggered.connect(lambda *_a: _run(runner))
            return action

        def _run(runner):
            try:
                runner()
            except Exception as exc:
                commands.report_error(exc)
        self.hand.menu(menu, add, self.paper.mapFromGlobal(pos))
        add("Update", self.update_sheet)
        add("Save as PDF...", lambda: self.save_as("PDF"))
        add("Save as DXF...", lambda: self.save_as("DXF"))
        menu.addSeparator()
        add("Fit", self.paper.fit)
        menu.exec(pos)

    def event(self, event):
        if event.type() == QtCore.QEvent.ShortcutOverride and _for_the_model(event):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == QtCore.Qt.Key_Home:
            self.paper.fit()
        if event.key() == QtCore.Qt.Key_Escape and self._running:
            self.cancel()
        elif self.hand.key(event):
            event.accept()
            return
        if _for_the_model(event):
            event.accept()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.finish()
        self._keep_now()
        self._drop()
        if self in _tabs:
            _tabs.remove(self)
        if not _tabs and _watch[0] is not None:
            main_thread.remove_app_observer(_watch[0])
            _watch[0] = None
        event.accept()


_CTRL = (QtCore.Qt.Key_Z, QtCore.Qt.Key_Y, QtCore.Qt.Key_X, QtCore.Qt.Key_C, QtCore.Qt.Key_V, QtCore.Qt.Key_A, QtCore.Qt.Key_D,
         QtCore.Qt.Key_B, QtCore.Qt.Key_P)


def _for_the_model(event):
    mods, key = event.modifiers(), event.key()
    if mods & (QtCore.Qt.AltModifier | QtCore.Qt.MetaModifier):
        return False
    if mods & QtCore.Qt.ControlModifier:
        return key in _CTRL
    return bool(event.text()) or key in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Home, QtCore.Qt.Key_End)
