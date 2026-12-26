# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A sheet changed by hand: what the left button and the keys do on the paper (gui/drawdocs_paper.py)."""
import re

from PySide import QtCore, QtGui, QtWidgets

from hybriddesign.drawdocs import part, standards
from hybriddesign.drawdocs.auto import edit, sheet
from hybriddesign.gui.drawdocs_size import latin

NEAR_PX = 6
DRAG_PX = 4
NUDGE_MS = 350
SOON_MS = 25
STEPS = {QtCore.Qt.Key_Left: (-1, 0), QtCore.Qt.Key_Right: (1, 0), QtCore.Qt.Key_Up: (0, 1), QtCore.Qt.Key_Down: (0, -1)}
OVER, TAKEN = QtGui.QColor("#64B5F6"), QtGui.QColor("#1565C0")
NO_THREAD = "The class of a thread comes from its hole in the model"
BLANK = "Abc"
HINTS = {"rough": "Click a surface on the sheet: a line of the part, an extension line or the shelf of a callout. Drag from it to put the sign on a "
                  "leader. Esc ends",
         "note": "Click a surface for a note on a leader, or beside the part for words by themselves. Drag to say where they stand. Esc ends"}
WORDS = "Enter puts it on the sheet, Shift+Enter begins a new line, Esc drops it"

IDLE = "Drag a size, a callout or a line of a view to move it. Click a size to give it a tolerance or to take it off. The right button has the rest"
SIZE = "Type a tolerance (H7, ±0,1), drag to move, Delete takes it off the sheet, Ctrl+Z takes a change back. With Shift nothing sticks"
VIEW = "Drag it or press the arrow keys to move it, with Shift nothing sticks. Ctrl+Z takes a change back"
OWN = "Drag it by its words or by its arrow, a double click changes what it says, Delete takes it off the sheet"


class Hand(object):
    def __init__(self, tab):
        self.tab, self.paper = tab, tab.paper
        self.taken, self.over = [], None
        self._key = None
        self._desk = None
        self._down = None
        self._drag = None
        self._frame = None
        self._pictures = {}

        self.tool = None
        self._shown = {}
        self._soon = QtCore.QTimer(self.paper)
        self._soon.setSingleShot(True)
        self._soon.setInterval(SOON_MS)
        self._soon.timeout.connect(self._offer)
        self._clock = QtCore.QTimer(self.paper)
        self._clock.setSingleShot(True)
        self._clock.setInterval(NUDGE_MS)
        self._clock.timeout.connect(self.settle)
        self.paper.hand = self

    def renew(self):
        self._desk = self._down = self._drag = self._frame = self.over = None
        self._pictures = {}
        self._clock.stop()
        self.paper.lift(())
        self.paper.unsetCursor()
        if self.tool:
            self._tool_on(self.tool["held"])
        self.stand()

    def stand(self):
        why, drawing = self.tab.why_not(), bool(self.tab._running)
        self.paper.setToolTip(why if self.tab.pages else "")
        if why:
            self.tab.strip.stand(why, "" if drawing or not self.tab.pages else "stop", bool(self.tab.pages) and not drawing and self.tab.by != "general")
        elif self.tool:
            self.tab.strip.stand(WORDS if self.tool["held"] else HINTS[self.tool["kind"]])
        else:
            self.tab.strip.stand(IDLE if not self.taken else VIEW if self.taken[0][0] == "view" else OWN if self._own_taken() else SIZE)

    def asked(self, what):
        self.end_tool()
        why = self.tab.why_not()
        if why:
            self._tell(why)
            return
        self.paper.setFocus()
        edits, things = self.tab.edits, self.things()
        marked = [t for t in things if t["mark"] is not None]
        moved = bool(edits.get("views")) or any(m.get("move") for m in (edits.get("marks") or {}).values())
        if what in ("undo", "redo"):
            getattr(self.tab, what)()
        elif what == "tolerance" and marked and self.tab.panel.sized.can():
            self.tab.panel.sized.begin()
        elif what == "tolerance":
            self._tell("Click a size on the sheet first, then type its tolerance: H7, ±0,1, +0,2/0")
        elif what == "hide" and things:
            self.hide()
        elif what == "hide":
            self._tell("Click a size, a callout or a note on the sheet first; with Ctrl or a frame several of them")
        elif what == "show":
            self.show() if self.hidden() else self._tell("Nothing was taken off this sheet")
        elif what == "back":
            if things:
                self.reset(things)
            elif moved:
                self.without("move")
            else:
                self._tell("Nothing was moved by hand on this sheet")
        else:
            self.stand()

    def busy(self):
        return self._down is not None or self._drag is not None or bool(self.tool and (self.tool["from"] or self.tool["held"]))

    def desk(self):
        if self._desk is None and not self.tab.why_not():
            with self._said():
                self._desk = edit.Desk(self.tab.layout, self.tab.edits, part.planned(self.tab.record))
        return self._desk

    def _said(self):
        return standards.active(self.tab.drawn["options"].get("standard"))

    def _thing(self, name):
        desk = self.desk()
        return desk and (desk.find(name[1]) if name[0] == "mark" else desk.view(name[1]))

    def _name(self, thing):
        return ("mark", thing["id"]) if thing["mark"] is not None else ("view", self._desk.name(thing["view"]))

    def things(self):
        found = [t for t in map(self._thing, self.taken) if t]
        views = [t for t in found if t["mark"] is None]
        return views[-1:] if views else found

    def _under(self, pos):
        at = self.paper.sheet_at(pos)
        desk = self.desk() if at and at[0] == 0 else None
        if desk is None:
            return None, None
        with self._said():
            return at[1:], desk.hit(*at[1:], self._near())

    def _near(self):
        return min(3.0, max(0.6, NEAR_PX / self.paper.scale()))

    def pressed(self, event):
        if self.tool:
            self._tool_pressed(event)
            return
        self.settle()
        pos, more = event.position(), bool(event.modifiers() & QtCore.Qt.ControlModifier)
        at = self.paper.sheet_at(pos)
        why = self.tab.why_not() if at else ""
        if why:
            QtWidgets.QToolTip.showText(event.globalPosition().toPoint(), why, self.paper)
            return
        at, thing = self._under(pos)
        name = self._name(thing) if thing else None
        before = name in self.taken
        with self._said():
            self._key = self.desk().number_at(thing, *at) if thing and thing["part"] == "words" else None
        if more and thing:
            self._take([n for n in self.taken if n != name] if before else
                       [n for n in self.taken if n[0] == name[0] == "mark"] + [name])
        elif not before and not more:
            self._take([name] if name else [])
        elif self._key:
            self.tell_panel()
        self._down = (pos, at, thing, before) if at else None

    def doubled(self, event):
        self.pressed(event)
        if self._down and self._down[2] and self._down[2]["mark"] is not None:
            if self.tab.panel.own.begin() if self._own_taken() else self.tab.panel.sized.begin():
                self._down = None

    def moved(self, event):
        pos = event.position()
        if self.tool:
            self._tool_moved(pos)
            return
        if self._down is None:
            self._hover(pos)
            return
        began, start, thing, before = self._down
        if self._drag is None and self._frame is None:
            if (pos - began).manhattanLength() < DRAG_PX:
                return
            if thing is None:
                self._frame = (start, start)
            elif thing["mark"] is not None or before or thing["part"] == "outline":
                self._lift([dict(t, part=thing["part"] if t["id"] == thing["id"] else "line") for t in self.things()] or [thing], start)
        x, y = self.paper.place_on(pos)
        if self._frame:
            self._frame = (start, (x, y))
        elif self._drag:
            self._pull((x, y), bool(event.modifiers() & QtCore.Qt.ShiftModifier))
        self.paper.update()

    def released(self, event):
        if self.tool:
            self._tool_released(event)
            return
        down, self._down = self._down, None
        if self._frame:
            (x0, y0), (x1, y1) = self._frame
            self._frame = None
            with self._said():
                found = [self._name(t) for t in self.desk().within(x0, y0, x1, y1)]
            more = bool(event.modifiers() & QtCore.Qt.ControlModifier)
            self._take(list(dict.fromkeys(([n for n in self.taken if n[0] == "mark"] if more else []) + found)))
        elif self._drag:
            self.settle()
        elif down and down[2] and down[3] and len(self.taken) > 1 and not event.modifiers() & QtCore.Qt.ControlModifier:
            self._take([self._name(down[2])])
        self._hover(event.position())

    def left(self):
        if self.tool and not self.busy():
            self._tool_on()
        if self.over is not None:
            self.over = None
            self.paper.update()

    def _hover(self, pos):
        thing = self._under(pos)[1] if not self.tab.why_not() else None
        name = self._name(thing) if thing else None
        if name != self.over:
            self.over = name
            self.paper.update()
        if name and (name[0] == "mark" or name in self.taken or thing["part"] == "outline"):
            self.paper.setCursor(QtCore.Qt.SizeAllCursor)
        else:
            self.paper.unsetCursor()

    def _take(self, names):
        if names == self.taken:
            return
        self.taken = names
        self.tell_panel()
        self.stand()
        self.paper.update()

    def tell_panel(self):
        if self.tool:
            return
        own, panel = self._own_taken(), self.tab.panel
        if own:
            things = list(own.values())
            alike = {k: v for k, v in things[0].items() if all(t.get(k) == v for t in things)}
            self._shown = panel.show_own(things[0]["kind"], alike, "" if len(own) == 1 else "%d signs: they all get what is changed here" % len(own))
            return
        if panel.own.typing():
            self.paper.setFocus()
        panel.show_sized()
        sized = panel.sized
        typing = sized.tolerance.lineEdit().hasFocus()
        sized.show_taken(self._sizes() if self.taken else None)
        if typing and not sized.can():
            self.paper.setFocus()

    def _sizes(self):
        desk = self.desk()
        if desk is None:
            return self.tab.why_not()
        inner, rows, words = (self.tab.report or {}).get("inner") or {}, {}, []
        with self._said():
            things = [t for t in self.things() if t["mark"] is not None]
            if things and all(map(desk.owned, things)):
                return "%d notes" % len(things)
            for thing in things:
                found = desk.numbers(thing)
                words += [standards.say(desk.item(thing)["words"])] * bool(found)
                for s in found:
                    row = rows.setdefault(s["key"], {"key": s["key"], "kind": s["kind"], "texts": [], "tols": [], "inner": set()})
                    row["texts"].append(s["text"])
                    row["tols"].append(s["tol"])
                    row["inner"].add((inner.get(thing["id"]) or {}).get(s["kind"]))
            if things and not rows:
                return NO_THREAD if any(re.search(r"(^| )(M|Tr|G)\d", desk.item(t)["words"]) for t in things) else "Nothing here has a tolerance"
        for row in rows.values():
            row["inner"] = row["inner"].pop() if len(row["inner"]) == 1 else None
        return {"words": words, "rows": list(rows.values()), "key": self._key} if rows else None

    def tolerance(self, key, kept):
        self.settle()
        desk = self.desk()
        if desk is None or not self.tab.change(desk.toleranced([t for t in self.things() if t["mark"] is not None], key, kept)):
            self.tell_panel()

    def begin_tool(self, kind):
        self.settle()
        before = self.tool and self.tool["kind"]
        self.end_tool()
        why = self.tab.why_not()
        if why or before == kind:
            self._tell(why)
            return
        self.taken, self.over = [], None
        self.tab.panel.show_own(kind, self.tab.last_sign if kind == "rough" else None, HINTS[kind])
        self.tool = {"kind": kind}
        self._tool_on()
        self.paper.setFocus()
        self.stand()

    def end_tool(self):
        if self.tool:
            self.tool = None
            self._soon.stop()
            self.paper.unsetCursor()
            self.tell_panel()
            self.stand()
            self.paper.update()

    def put_here(self, kind, pos):
        self.settle()
        self.end_tool()
        self.begin_tool(kind)
        if self.tool:
            self.tool.update({"at": self.paper.place_on(pos), "from": self.paper.place_on(pos), "began": pos})
            self._tool_released(None)
            if self.tool and not self.tool["held"]:
                self.end_tool()

    def _tool_on(self, held=None):
        kind = self.tool["kind"]
        self._soon.stop()
        self.tool = {"kind": kind, "at": None, "from": None, "began": None, "far": False, "thing": None, "picture": None, "held": None}
        self.paper.setCursor(QtCore.Qt.CrossCursor)
        if held and self.desk():
            with self._said():
                held = self.desk().own.found(held)
            if held.get("waits"):
                self._tell("What the note was put to is not on the sheet any more")
            else:
                self.tool["held"] = held
                self._offer()
        self.paper.update()

    def _tool_pressed(self, event):
        if self.tool["held"]:
            if self.tab.panel.own.fields()["text"]:
                self.written()
                return
            self._tool_on()
        self._tool_moved(event.position())
        self.tool.update({"from": self.tool["at"], "began": event.position()})

    def _tool_moved(self, pos):
        tool = self.tool
        if tool["held"]:
            return
        if tool["from"]:
            tool["far"] = tool["far"] or (pos - tool["began"]).manhattanLength() >= DRAG_PX
        elif tool["began"] and (pos - tool["began"]).manhattanLength() < 2 * DRAG_PX:
            return
        tool["at"] = self.paper.place_on(pos)
        self._soon.start()

    def _tool_released(self, _event):
        tool = self.tool
        if not tool["from"]:
            return
        self._offer()
        thing, tool["from"], tool["far"] = tool["thing"], None, False
        if thing is None:
            self._tell(HINTS[tool["kind"]])
        elif tool["kind"] == "note":
            tool["held"] = thing
            self.tab.panel.show_own("note", None, WORDS)
            self.tab.panel.own.begin()
            self._offer()
        else:
            self._put(thing)

    def _offer(self):
        tool, desk = self.tool, self.desk()
        if not tool or desk is None:
            return
        self._soon.stop()
        said, start, held = self.tab.panel.own.fields(), tool["from"] or tool["at"], tool["held"]
        if tool["kind"] == "note":
            said["text"] = said["text"] or [BLANK]
        with self._said():
            if held:
                thing = dict(held, **said)
                if not desk.own.clear(thing):
                    thing = desk.own.best(thing, slide=False) or thing
                mark = desk.pictured(thing)
            else:
                thing, mark = start and desk.offered(dict(said, kind=tool["kind"]), *start, self._near(), tool["at"] if tool["far"] else None) or (None, None)
            tool["thing"] = thing if mark else None
            tool["picture"] = self.paper.layers(sheet.picture([mark], self.tab.layout["format"])) if mark else None
        self.paper.update()

    def _put(self, thing):
        with self._said():
            edits, ident = self.desk().put(thing)
        began = self.tool["began"]
        if not self.tab.change(edits):
            return None
        self.tool["began"] = began
        return ident

    def own_told(self):
        own, kind = self.tab.panel.own, self.tab.panel.own.kind
        if self.tool:
            self._soon.start()
        elif kind == "rough":
            taken, now = self._own_taken(), own.fields()
            new = {k: v for k, v in now.items() if v != self._shown.get(k)} if taken else {}
            if new:
                self._shown = now
                self.tab.change(self.desk().told(taken, **new))

    def written(self):
        self.settle()
        if self.tool and self.tool["held"]:
            self.end_tool()
        self.paper.setFocus()

    def words_left(self):
        if self.tool and self.paper.hasFocus():
            return
        self.settle()
        if self.tool and self.tool["held"]:
            self._tool_on()

    def _worded(self):
        own, tool = self.tab.panel.own, self.tool
        text = own.fields()["text"] if own.kind == "note" and not own.isHidden() else None
        if text is None:
            return
        if tool and tool["held"] and text:
            self._offer()
            ident = self._put(tool["thing"]) if tool["thing"] else None
            self.end_tool()
            if ident:
                self._take([("mark", ident)])
        elif not tool:
            taken = self._own_taken()
            if len(taken) == 1 and text != next(iter(taken.values())).get("text"):
                if text:
                    self.tab.change(self.desk().told(taken, text=text))
                else:
                    self._off(self.things())

    def given_up(self):
        if self.tool and self.tool["held"]:
            self.end_tool()
        else:
            self.tell_panel()
        self.paper.setFocus()

    def _own_taken(self):
        desk, things = self.desk(), self.things() if self.taken else []
        found = {t["id"]: desk.owned(t) for t in things if desk}
        kinds = {t["kind"] if t else "" for t in found.values()}
        return found if kinds == {"rough"} or kinds == {"note"} and len(found) == 1 else {}

    def take_at(self, pos):
        thing = self._under(pos)[1]
        if thing and self._name(thing) not in self.taken:
            self._take([self._name(thing)])
        return thing

    def _lift(self, things, start):
        desk = self.desk()
        self._drag = {"things": things, "start": start, "now": start, "free": False, "new": {}, "moves": {}}
        page, objects = self.paper.pages[0], self.paper.pages[0]["objects"]
        if things[0]["mark"] is None:
            with self._said():
                far = desk.dragged(things, (0.0, 0.0), (1e-3, 1e-3), True) or {}
            for name in far:
                own = {n for n, o in enumerate(objects) if o.get("view") == name}
                self._drag["moves"][name] = (own, self.paper.layers([m for m in page["marks"] if m.get("o") in own]))
            self.paper.lift(set().union(*(own for own, _layers in self._drag["moves"].values())))
        else:
            ids = {desk.blocks[t["view"]].marks[m][0]["id"] for t in things for m in desk.together(t)}
            self.paper.lift({n for n, o in enumerate(objects) if o["kind"] == "mark" and o["id"] in ids})
        self.paper.setCursor(QtCore.Qt.SizeAllCursor)

    def _pull(self, now, free):
        with self._said():
            new = self.desk().dragged(self._drag["things"], self._drag["start"], now, free)
            if new is None:
                return
            self._drag.update(now=now, free=free, new=new)
            if not self._drag["moves"]:
                self._drag["picture"] = self.paper.layers(sheet.picture(new.values(), self.tab.layout["format"]))

    def nudge(self, dx, dy):
        things = self.things()
        if not things or self._down is not None:
            return bool(things)
        if self._drag is None:
            with self._said():
                q = self.desk().box(things[0]["view"]) if things[0]["mark"] is None else (self.desk().mark(things[0])["boxes"] or [(0, 0, 0, 0)])[0]
            self._lift([dict(t, part="words") for t in things], ((q[0] + q[2]) / 2, (q[1] + q[3]) / 2))
        x, y = self._drag["now"]
        self._pull((x + dx, y + dy), True)
        self._clock.start()
        self.paper.update()
        return True

    def settle(self):
        self._clock.stop()
        self._worded()
        drag, self._drag = self._drag, None
        if drag is None:
            return
        if drag["now"] == drag["start"]:
            self._put_back()
            return
        with self._said():
            edits = self.desk().moved(drag["things"], drag["start"], drag["now"], drag["free"])
        if not self.tab.change(edits):
            self._put_back()

    def _put_back(self):
        self._drag = self._frame = self._down = None
        self.paper.lift(())
        self.paper.unsetCursor()
        self.paper.update()

    def key(self, event):
        key, mods = event.key(), event.modifiers()
        if mods & QtCore.Qt.ControlModifier:
            if key in (QtCore.Qt.Key_Z, QtCore.Qt.Key_Y):
                self.settle()
                (self.tab.redo if key == QtCore.Qt.Key_Y or mods & QtCore.Qt.ShiftModifier else self.tab.undo)()
                return True
            return False
        if self.tool:
            if key == QtCore.Qt.Key_Escape:
                self.end_tool()
                return True
            text = latin(event) or event.text()
            return self.tool["kind"] == "rough" and bool(re.match(r"^[^\W_]$", text)) and self.tab.panel.own.begin(text)
        if key == QtCore.Qt.Key_Escape and (self._drag or self._frame or self.taken):
            if self._drag or self._frame:
                self._clock.stop()
                self._put_back()
            else:
                self._take([])
            return True
        if key == QtCore.Qt.Key_Delete and self.taken:
            self.hide()
            return True
        if key in STEPS and self.taken and not mods & QtCore.Qt.AltModifier:
            far = 5 if mods & QtCore.Qt.ShiftModifier else 1
            return self.nudge(*(far * v for v in STEPS[key]))
        text = latin(event) or event.text()
        if self.taken and not mods & (QtCore.Qt.AltModifier | QtCore.Qt.MetaModifier) and re.match(r"^[^\W_]$|^[±+−-]$", text):
            self.settle()
            own = self._own_taken()
            if own:
                return next(iter(own.values()))["kind"] == "rough" and self.tab.panel.own.begin(text)
            return self.tab.panel.sized.begin(text)
        return False

    def hide(self):
        self.settle()
        things = self.things()
        if not things:
            return
        if things[0]["mark"] is None:
            self._tell("A view cannot be taken off the sheet, only sizes and notes")
            return
        self._off(things)

    def _off(self, things):
        self.taken = []
        self.tab.change(self.desk().hidden(things))

    def hidden(self):
        gone = [k for k, v in (self.tab.edits.get("marks") or {}).items() if v.get("hide")]
        items = {i["id"]: i["words"] for i in (self.tab.layout or {}).get("said", {}).get("items", ())}
        with self._said():
            return [(k, standards.say(items[k])) for k in gone if k in items]

    def show(self, ids=None):
        self.settle()
        self.tab.change(self.desk().shown(ids))

    def without(self, what):
        self.settle()
        self.tab.change(edit.without(self.tab.edits, what))

    def reset(self, things=None):
        self.settle()
        self.tab.change(self.desk().reset(things) if things else {})

    def menu(self, menu, add, pos):
        if self.tab.why_not():
            return
        self.settle()
        self.take_at(pos)
        things, edits, own = self.things(), self.tab.edits, self._own_taken()
        marked = [t for t in things if t["mark"] is not None]
        if own:
            add("Edit...", self.tab.panel.own.begin)
        elif marked and self.tab.panel.sized.can():
            add("Tolerance...", self.tab.panel.sized.begin)
        if marked:
            add("Delete" if own else "Take off the sheet", self.hide)
        add("Roughness here", lambda: self.put_here("rough", QtCore.QPointF(pos)))
        add("Note here...", lambda: self.put_here("note", QtCore.QPointF(pos)))
        names = [t["id"] if t["mark"] is not None else self.desk().name(t["view"]) for t in things]
        if any((edits.get("marks") or {}).get(n, {}).get("move") for n in names) or any(n in (edits.get("views") or {}) for n in names):
            add("Put back where it was", lambda: self.reset(things))
        gone = self.hidden()
        if gone:
            rows = menu.addMenu("Show what was taken off")
            add("All of it (%d)" % len(gone), self.show, rows)
            rows.addSeparator()
            for ident, words in gone[:20]:
                add(words.replace("&", "&&"), lambda ident=ident: self.show([ident]), rows)
        if edits:
            add("Undo all changes by hand", self.reset)
        if self.tab.past or self.tab.future:
            add("Undo\tCtrl+Z", self.tab.undo).setEnabled(bool(self.tab.past))
            add("Redo\tCtrl+Y", self.tab.redo).setEnabled(bool(self.tab.future))
        if not menu.isEmpty():
            menu.addSeparator()

    def _picture(self, name):
        if name not in self._pictures:
            page = self.paper.pages[0]
            own = {n for n, o in enumerate(page["objects"]) if o["kind"] == "mark" and o["id"] == name[1]}
            self._pictures[name] = self.paper.layers([m for m in page["marks"] if m.get("o") in own])
        return self._pictures[name]

    def paint(self, p, mm):
        if self._drag:
            if self._drag["moves"]:
                for name, (_own, layers) in self._drag["moves"].items():
                    dx, dy = self._drag["new"].get(name, (0.0, 0.0))
                    p.save()
                    p.translate(dx, dy)
                    self.paper.paint_layers(p, layers, TAKEN)
                    p.restore()
            elif "picture" in self._drag:
                self.paper.paint_layers(p, self._drag["picture"], TAKEN)
            return
        if self.tool:
            if self.tool["picture"]:
                self.paper.paint_layers(p, self.tool["picture"], TAKEN)
            return
        desk = self._desk
        for name in self.taken + ([self.over] if self.over and self.over not in self.taken else []):
            colour = TAKEN if name in self.taken else OVER
            if name[0] == "mark":
                self.paper.paint_layers(p, self._picture(name), colour)
                continue
            thing = desk and desk.view(name[1])
            if thing:
                x0, y0, x1, y1 = desk.box(thing["view"])
                self._rectangle(p, x0 - 3, y0 - 3, x1 + 3, y1 + 3, colour, mm, name in self.taken)
        if self._frame:
            (x0, y0), (x1, y1) = self._frame
            self._rectangle(p, min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1), TAKEN, mm, False)

    @staticmethod
    def _rectangle(p, x0, y0, x1, y1, colour, mm, solid):
        pen = QtGui.QPen(colour, 1.5 * mm)
        if not solid:
            pen.setDashPattern([5, 4])
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))

    def _tell(self, text):
        self.tab.strip.say(text)
