# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The timeline: the history of the selected part as a row of icons at the bottom, with a roll-back marker."""
import FreeCAD as App
import FreeCADGui as Gui

from hybriddesign import main_thread
from hybriddesign.ops import context

PREF = "User parameter:BaseApp/Preferences/Mod/HybridDesign"
DOCK = "HDTimeline"


_state = {"dock": None, "list": None, "observer": None, "edits": None, "sel": None, "body": None, "place": None,
          "active": None, "picked": None, "rows": None, "pending": False}

HINT = "Select a part to see how it was built"


def _find(view):
    from hybriddesign.gui import commands, linked
    gdoc = Gui.getDocument(view.Name)

    active, top, sub = linked.active_body(gdoc)
    active = linked.picked_parts(top, sub or "") if active is not None and top is not None else []
    key = [(view.Name, root.Name, path, getattr(body.Tip, "Name", None), len(body.Group)) for body, root, path in active]
    info = gdoc.InEditInfo
    edited = linked.picked_parts(info[0], info[1] or "") if info else []
    if len(edited) == 1:
        return edited[0], ""
    shown = _shown_last(view)
    picks = commands._selection_paths()
    same, _state["picked"] = picks == _state["picked"], picks
    if shown is not None and Gui.Control.activeDialog():
        return shown, ""
    new, _state["active"] = key != _state["active"], key
    if active and new and same:
        return active[0], ""
    for doc_name, name, sub in picks:
        root = view.getObject(name) if doc_name == view.Name else None
        parts = linked.picked_parts(root, sub) if root is not None else []
        if len(parts) == 1:
            return parts[0], ""
        if parts and linked.own_part(root, sub) is not None:
            return linked.own_part(root, sub), ""
        if parts:
            label = (root.getSubObject(sub, retType=1) if sub else root).Label
            return None, "%s holds several parts: select one of them to see how it was built" % label
    if active and (new or shown is None):
        return active[0], ""
    if shown is not None:
        return shown, ""
    seen = []
    parts = linked.reachable_bodies(view, stop=lambda o: seen.append(o) or len(seen) > 1)
    if len(parts) == 1:
        return (parts[0].body, parts[0].root, parts[0].path), ""
    return None, HINT if parts else ""


def _shown_last(view):
    from hybriddesign.ops import context
    place = _state["place"]
    root = view.getObject(place[1]) if place is not None and place[0] == view.Name else None
    obj = root.getSubObject(place[2], retType=1) if root is not None and place[2] else root
    body = obj.getLinkedObject(True) if obj is not None else None
    return (body, root, place[2]) if context.is_body(body) else None


def _name(body, root, path):
    obj = root.getSubObject(path, retType=1) if path else root
    from hybriddesign.ops import context
    above = context.parent_container(body) if obj is body else None
    return "%s - %s" % (above.Label, body.Label) if above is not None else obj.Label


def _way(obj):
    place = _state["place"]
    if place is None or App.ActiveDocument is None or App.ActiveDocument.Name != place[0]:
        return None
    root = App.ActiveDocument.getObject(place[1])
    path = "%s%s." % (place[2], obj.Name)
    try:
        return (root, path) if root is not None and root.getSubObject(path, retType=1) is obj else None
    except Exception as exc:
        App.Console.PrintLog("[HD] timeline: %s not found through %s (%s)\n" % (obj.Label, place, exc))
        return None


def _loaded(obj):
    if not obj.Document.Partial:
        return obj
    from hybriddesign.gui import linked
    doc_name, name = obj.Document.Name, obj.Name
    linked.reload_full(obj.Document, App.ActiveDocument)
    _refresh()
    return App.getDocument(doc_name).getObject(name)


def features(body):
    from hybriddesign.ops import hole, refs, regions
    out = []
    for o in getattr(body, "Group", []) or []:
        if o.TypeId in ("App::Origin",) or o.isDerivedFrom("App::OriginFeature"):
            continue
        if "Invalid" not in o.State and (refs.is_auto_reference(o) or regions.is_region_profile(o)
                                         or hole.follows_only(o)):
            continue
        out.append(o)
    return out


def _refresh():
    _state["pending"] = False
    lst = _state["list"]
    if lst is None:
        return
    view = App.ActiveDocument
    try:
        found, hint = _find(view) if view is not None and Gui.getDocument(view.Name) is not None else (None, "")
    except Exception as exc:
        App.Console.PrintLog("[HD] timeline: the selected part was not found (%s)\n" % exc)
        found, hint = None, ""
    body = found[0] if found is not None else None
    _state["body"], _state["place"] = body, (view.Name, found[1].Name, found[2]) if body is not None else None
    title = "Timeline - %s" % _name(*found) if body is not None else "Timeline"
    if _state["dock"].windowTitle() != title:
        _state["dock"].setWindowTitle(title)
    rows = _rows(body) if body is not None else [(None, hint)] if hint else []
    if rows != _state["rows"]:
        _state["rows"] = rows
        _fill(lst, body, rows)


def _rows(body):
    out, rolled = [], False
    for o in features(body):
        colour = "#D32F2F" if "Invalid" in o.State or "Error" in o.State else "#90A4AE" if rolled else None
        tip = "%s (%s)%s" % (o.Label, o.TypeId.split("::")[-1], " - rolled back" if rolled else "")
        if _without_profile(o):
            tip, colour = tip + " - its sketch is deleted", "#D32F2F"
        rolled, out_of_it = rolled or o == body.Tip, bool(getattr(o, "Suppressed", False))
        out.append((o.Name, o.Label, tip + " - suppressed" if out_of_it else tip, colour, o == body.Tip, out_of_it))
    return [body.FullName] + out


def _fill(lst, body, rows):
    from PySide import QtCore, QtGui, QtWidgets
    lst.clear()
    if body is None:
        for _none, hint in rows:
            item = QtWidgets.QListWidgetItem(hint)
            item.setFlags(QtCore.Qt.NoItemFlags)
            lst.addItem(item)
        return
    for name, label, tooltip, colour, tip, suppressed in rows[1:]:
        item = QtWidgets.QListWidgetItem(label + "  ▏" if tip else label)
        try:
            item.setIcon(body.Document.getObject(name).ViewObject.Icon)
        except Exception:
            pass
        item.setData(QtCore.Qt.UserRole, name)
        item.setToolTip(tooltip)
        if colour is not None:
            item.setForeground(QtGui.QBrush(QtGui.QColor(colour)))
        if tip or suppressed:
            f = item.font()
            f.setBold(tip)
            f.setStrikeOut(suppressed)
            item.setFont(f)
        lst.addItem(item)


def schedule(*_args):
    if _state["pending"] or _state["list"] is None:
        return
    _state["pending"] = True
    from PySide import QtCore
    QtCore.QTimer.singleShot(0, _refresh)


def _feature_of(item):
    from PySide import QtCore
    body, name = _state["body"], item.data(QtCore.Qt.UserRole) if item is not None else None
    return body.Document.getObject(name) if body is not None and name else None


def _clicked(item):
    obj = _feature_of(item)
    if obj is None:
        return
    _select(obj)


def _select(obj):
    way = _way(obj)
    Gui.Selection.clearSelection()
    if way is not None:
        Gui.Selection.addSelection(way[0].Document.Name, way[0].Name, way[1])
    else:
        Gui.Selection.addSelection(obj)


def _edit(item):
    obj = _feature_of(item)
    if obj is None:
        return
    from hybriddesign.gui import edit_extrude, occurrence_only, one_place
    from hybriddesign.ops import solids
    try:
        obj = _loaded(obj)
        maker = solids.maker_of(obj)
        if maker is not None:
            obj = maker
        way = _way(obj)
        if way is None and obj.Document is App.ActiveDocument:
            way = (obj, "")
        if way is None:
            from hybriddesign.gui import status
            status.show("HybridDesign: %s is in %s: open that file to edit it" % (obj.Label, obj.Document.Label))
            return
        if maker is None and not Gui.Control.activeDialog():
            obj, there = one_place.before_edit(obj, *way)
            way = way[0], there
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(way[0].Document.Name, way[0].Name, way[1])

        if not edit_extrude.edit(obj):
            occurrence_only.edit_at(obj, *way)
            if not edit_extrude.something_open():
                edit_extrude.say_nothing_to_set(obj)
    except Exception as exc:
        from hybriddesign import HDError
        from hybriddesign.gui import commands
        commands.report_error(exc if isinstance(exc, HDError) else HDError("%s cannot be edited here: %s" % (obj.Label, exc)))
    finally:
        one_place.opened()


def roll_to(obj):
    body = _state["body"]
    if body is None:
        return
    if body.Document.Partial:
        name = obj.Name if obj is not None else None
        body = _loaded(body)
        obj = body.Document.getObject(name) if name else None
    target = obj
    if target is None:
        solids = [o for o in features(body) if o.isDerivedFrom("PartDesign::Feature")]
        target = solids[-1] if solids else None
    if target is None or not target.isDerivedFrom("PartDesign::Feature"):
        return

    def change(target):
        context.body_of(target).Tip = target
        if not target.Visibility:
            target.Visibility = True

    _in_a_step(target, body, "HD Roll History", change, "The history was not rolled to %s" % target.Label)


def _in_a_step(obj, body, name, change, refused, here_only=True, way=None):
    from hybriddesign import HDError
    from hybriddesign.gui import commands, context_gui, occurrence_only, one_place
    doc, way, there, label = body.Document, way or _way(obj), None, obj.Label
    parting = one_place.part(obj, *way) if way is not None and here_only else None
    places = occurrence_only.places_in_file(body) if parting is not None else 1
    view = way[0].Document if way is not None and way[0].Document is not doc else None
    tx = context_gui.Transaction(doc, name, view_doc=view)
    try:
        if view is not None and here_only:
            prefix = occurrence_only.entry_path(way[0], way[1], doc)
            if occurrence_only.decide(way[0], prefix, doc, body).kind != "one":
                tx.occurrence = (way[0], prefix, body)
        tx.begin()
        if parting is not None:
            obj, there = parting()
        change(obj)
        doc.recompute()
        if tx.commit() is not False and there is not None:
            one_place.said("%s %s" % (name.replace("HD ", "", 1), label), way[0], there, places)
            Gui.Selection.clearSelection()
            Gui.Selection.addSelection(way[0].Document.Name, way[0].Name, way[1][:way[1].rstrip(".").rfind(".") + 1] + obj.Name + ".")
    except Exception as exc:
        tx.abort()
        commands.report_error(exc if isinstance(exc, HDError) else HDError("%s: %s" % (refused, exc)))
    schedule()


def before_toggle(_alias):
    from hybriddesign import HDError
    from hybriddesign.gui import selection
    picks = selection.picks(App.ActiveDocument)
    ours = [p for p in picks if "Suppressed" in p.owner.PropertiesList and p.owner.isDerivedFrom("PartDesign::Feature")
            and context.body_of(p.owner) is not None]
    if not ours:
        return True
    if len(picks) > 1:
        raise HDError("%d things are selected" % len(picks), "Suppress one operation at a time")
    obj = ours[0].owner
    suppress(obj, not obj.Suppressed, (ours[0].root, ours[0].path))
    return False


def suppress(obj, on, way=None):
    obj = _loaded(obj)
    body = context.body_of(obj)
    if not on and _without_profile(obj):
        from hybriddesign import HDError
        from hybriddesign.gui import commands
        commands.report_error(HDError("%s cannot come back: the sketch it was made from is deleted" % obj.Label,
                                      "Undo brings the sketch back; or delete %s, or give it another sketch" % obj.Label))
        return

    def change(obj):
        from hybriddesign.ops import suppress as ops_suppress
        ops_suppress.set_suppressed(obj, on)
    _in_a_step(obj, body, "HD Suppress" if on else "HD Unsuppress", change, "%s was not suppressed" % obj.Label, way=way)


def _without_profile(obj):
    if "Profile" not in obj.PropertiesList:
        return False
    value = obj.Profile
    return (value[0] if isinstance(value, tuple) else value) is None


def rename(obj):
    from PySide import QtWidgets
    text, given = QtWidgets.QInputDialog.getText(_state["list"], "Rename", "Name", QtWidgets.QLineEdit.Normal, obj.Label)
    text = text.strip()
    if not given or not text or text == obj.Label:
        return
    obj = _loaded(obj)

    def change(obj):
        obj.Label = text
    _in_a_step(obj, context.body_of(obj), "HD Rename", change, "%s was not renamed" % obj.Label, here_only=False)


def delete(obj):
    _select(_loaded(obj))
    Gui.runCommand("HD_Delete")


def show(obj, on):
    _loaded(obj).Visibility = on


def _menu(pos):
    from PySide import QtWidgets
    lst = _state["list"]
    if _state["body"] is None:
        return
    item = lst.itemAt(pos)
    obj = _feature_of(item)
    menu = QtWidgets.QMenu(lst)
    solid = obj is not None and obj.isDerivedFrom("PartDesign::Feature")
    if obj is not None:
        menu.addAction("Edit %s" % obj.Label, lambda: _edit(item))
        menu.addAction("Rename...", lambda: rename(obj))
        if solid and hasattr(obj, "Suppressed"):
            off = bool(obj.Suppressed)
            menu.addAction("Unsuppress" if off else "Suppress", lambda: suppress(obj, not off))
        elif obj.isDerivedFrom("Sketcher::SketchObject"):
            shown = bool(obj.Visibility)
            menu.addAction("Hide" if shown else "Show", lambda: show(obj, not shown))
        menu.addAction("Delete", lambda: delete(obj))
        menu.addSeparator()
    if solid:
        menu.addAction("Roll history back to %s" % obj.Label, lambda: roll_to(obj))
    menu.addAction("Roll history to the end", lambda: roll_to(None))
    menu.exec_(lst.mapToGlobal(pos))


class _Docs(object):
    HD_COPY_SLOTS = {"slotChangedObject": main_thread.COPY_SKIP, "slotCreatedObject": main_thread.COPY_SKIP}

    def copy_restored(self, _doc):
        schedule()

    def slotChangedObject(self, obj, prop):
        if prop in ("Group", "Tip", "Label", "State") or obj.TypeId == "PartDesign::Body":
            schedule()

    def slotDeletedObject(self, obj):
        schedule()

    def slotCreatedObject(self, obj):
        schedule()

    def slotActivateDocument(self, doc):
        schedule()

    def slotRecomputedDocument(self, doc):
        schedule()


class _Sel(object):
    def addSelection(self, *a):
        schedule()

    def setSelection(self, *a):
        schedule()

    def clearSelection(self, *a):
        pass


class _Edits(object):
    def slotInEdit(self, _vobj):
        schedule()

    def slotResetEdit(self, _vobj):
        schedule()


def _across(mw, dock):
    from PySide import QtCore
    mw.removeDockWidget(dock)
    mw.addDockWidget(QtCore.Qt.BottomDockWidgetArea, dock, QtCore.Qt.Vertical)
    dock.setVisible(True)


def _place(mw, dock):
    from PySide import QtCore
    if not mw.restoreDockWidget(dock):
        _across(mw, dock)
    elif not App.ParamGet(PREF).GetBool("TimelineAcross", False):
        def corner():
            try:
                if _state["dock"] is dock and not dock.isFloating() and dock.width() < mw.width() * 0.4 \
                        and mw.dockWidgetArea(dock) == QtCore.Qt.BottomDockWidgetArea:
                    _across(mw, dock)
            except RuntimeError:
                pass
        QtCore.QTimer.singleShot(800, corner)
    App.ParamGet(PREF).SetBool("TimelineAcross", True)


_kept = {"dock": None, "list": None}


def _pane(mw):
    from PySide import QtCore, QtWidgets
    if _kept["dock"] is not None:
        dock, lst = _kept["dock"], _kept["list"]
        _kept.update(dock=None, list=None)
        try:
            dock.setVisible(True)
            return dock, lst
        except RuntimeError:
            pass
    dock = QtWidgets.QDockWidget("Timeline", mw)
    dock.setObjectName(DOCK)
    lst = QtWidgets.QListWidget(dock)
    lst.setFlow(QtWidgets.QListView.LeftToRight)
    lst.setWrapping(False)
    lst.setViewMode(QtWidgets.QListView.ListMode)
    lst.setIconSize(QtCore.QSize(20, 20))
    lst.setFixedHeight(46)
    lst.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
    lst.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
    lst.itemClicked.connect(_clicked)
    lst.itemDoubleClicked.connect(_edit)
    lst.customContextMenuRequested.connect(_menu)
    dock.setWidget(lst)
    _place(mw, dock)
    return dock, lst


def start():
    if _state["dock"] is not None or not App.ParamGet(PREF).GetBool("Timeline", True):
        return False
    dock, lst = _pane(Gui.getMainWindow())
    _state.update(dock=dock, list=lst)
    _state["observer"] = _Docs()
    main_thread.add_app_observer(_state["observer"])
    _state["edits"] = _Edits()
    main_thread.add_gui_observer(_state["edits"])
    _state["sel"] = _Sel()
    Gui.Selection.addObserver(_state["sel"], 0)
    schedule()
    return True


def stop():
    if _state["observer"] is not None:
        try:
            main_thread.remove_app_observer(_state["observer"])
            main_thread.remove_gui_observer(_state["edits"])
        except Exception:
            pass
    if _state["sel"] is not None:
        try:
            Gui.Selection.removeObserver(_state["sel"])
        except Exception:
            pass
    dock = _state["dock"]
    if dock is not None:
        try:
            dock.setVisible(False)
            _kept.update(dock=dock, list=_state["list"])
        except RuntimeError:
            pass
    _state.update(dock=None, list=None, observer=None, edits=None, sel=None, body=None, place=None, active=None,
                  rows=None, pending=False)
