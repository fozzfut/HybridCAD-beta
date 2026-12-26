# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Guards around stock commands that HybridDesign keeps: HD_Delete (Std_Delete)."""
import FreeCAD as App
from hybriddesign import main_thread
import FreeCADGui as Gui

from hybriddesign import HDError

KEEP_WORKING = "Delete and keep the rest working"
DELETE = "Delete"
CANCEL = "Cancel"

STAYS = " A sketch, a datum or a reference that loses %s stays as it is and no longer follows the model."

_last = [""]


def last_message():
    return _last[0]


def ask(title, text, options):
    from PySide import QtWidgets
    box = QtWidgets.QMessageBox(Gui.getMainWindow())
    box.setWindowTitle(title)
    box.setIcon(QtWidgets.QMessageBox.Warning)
    box.setText(text)
    buttons = {}
    for option in options:
        role = (QtWidgets.QMessageBox.RejectRole if option == CANCEL else
                QtWidgets.QMessageBox.DestructiveRole if option == DELETE else QtWidgets.QMessageBox.AcceptRole)
        buttons[box.addButton(option, role)] = option
    cancel = [b for b, o in buttons.items() if o == CANCEL]
    if cancel:
        box.setEscapeButton(cancel[0])
        box.setDefaultButton(cancel[0])
    box.exec()
    answer = buttons.get(box.clickedButton())
    return None if answer == CANCEL else answer


def selected_picks(doc):
    out = []
    for sel in Gui.Selection.getSelectionEx(doc.Name, 1):
        obj = sel.Object
        if obj is None:
            continue
        elements = [str(s) for s in sel.SubElementNames if s]
        known = next((pick for pick in out if pick[0] is obj), None)
        if known is None:
            out.append((obj, elements))
        else:
            known[1].extend(elements)
    return out


def selected_objects(doc):
    return [obj for obj, _elements in selected_picks(doc)]


def body_question(the_plan):
    gone = ", ".join(o.Label for o in the_plan.bodies)
    users = ", ".join(o.Label for o in the_plan.breaks)
    it = "it" if len(the_plan.bodies) == 1 else "them"
    return ("Deleting %s breaks %s, which %s %s.\n\n%s: what cannot be built without %s stops building until it is repaired."
            % (gone, users, "uses" if len(the_plan.breaks) == 1 else "use", it, DELETE, it)) + STAYS % it


ONLY_HERE = "Only here: the other places of the part keep it (Undo takes it back)"


def _announce(result, moved=False, note=""):
    _last[0] = result.message
    if result.broken:
        App.Console.PrintWarning("[HD] %s\n" % result.message)
    else:
        App.Console.PrintMessage("[HD] %s\n" % result.message)
    if not moved:
        _show(result.message + (". " + note if note else ""))


def _show(text):
    try:
        from hybriddesign.gui import status
        status.show("HybridDesign: " + text, 12000)
    except Exception as exc:
        App.Console.PrintLog("[HD] the status bar did not take '%s': %s\n" % (text, exc))


def delete_bodies(doc, bodies, the_plan, note=""):
    from hybriddesign.ops import delete
    if the_plan.breaks:
        answer = ask("Delete", body_question(the_plan), [DELETE, CANCEL])
        if answer != DELETE:
            App.Console.PrintLog("[HD] delete cancelled\n")
            return False

    from hybriddesign.gui import context_gui
    work = bodies[0].Document
    tx = context_gui.Transaction(work, "HD Delete", view_doc=doc if doc is not work else None).begin()
    try:
        result = delete.delete_bodies(bodies, transaction=False)
    except Exception as exc:
        tx.abort()
        work.recompute()
        from hybriddesign.gui import commands
        commands.report_error(exc if isinstance(exc, HDError) else HDError(str(exc)))
        return False
    tx.commit()
    Gui.Selection.clearSelection()
    _announce(result, note=note)
    return False


def only_here(doc, objects):
    from hybriddesign.gui import occurrence_only, selection
    from hybriddesign.ops import context, delete
    if not objects or objects[0].Document is doc or any(o.Document is not objects[0].Document for o in objects):
        return None, ""
    part, body = objects[0].Document, context.body_of(objects[0])
    if any(context.body_of(o) is not body for o in objects):
        body = None
        place = occurrence_only.place_of(selection.picks(doc), part, doc)
    else:
        place = occurrence_only.place_of(selection.picks(doc), part, doc, body)
    if place is None:
        return None, ""
    here = (body is not None and not any(context.is_body(o) for o in objects)
            and not delete.operation_pieces(objects)[1])
    try:
        decision = occurrence_only.decide(place[0], place[1], part, body)
    except HDError:
        if here:
            raise
        return None, ""
    if decision.kind == "one":
        return None, ""
    if decision.kind == "copy" and here:
        return place, ""
    return None, "%s is used at %d places: the delete reaches every one" % (decision.label, decision.places)


def delete_here(doc, objects, place, keep_working=False, note="", part=None):
    from hybriddesign.gui import context_gui
    from hybriddesign.ops import delete
    work, picked = objects[0].Document, objects
    tx = context_gui.Transaction(work, "HD Delete", view_doc=doc if doc is not work else None)
    tx.occurrence = place
    tx.begin()
    try:
        if part is not None:
            objects = part()
        files = []
        for o in objects:
            if all(o.Document is not d for d in files):
                files.append(o.Document)
                tx.include(o.Document)
        results = [delete.delete([o for o in objects if o.Document is d], keep_working=keep_working, transaction=False)
                   for d in files]
        result = results[0]
        if len(results) > 1:
            result = delete.DeleteResult("; ".join(r.message for r in results), sum((r.broken for r in results), []), None)
    except Exception as exc:
        tx.abort()
        work.recompute()
        if keep_working:
            text = "%s.\n\n%s: what loses what it is built on stops building until it is repaired.%s" % (
                str(exc).rstrip("."), DELETE, STAYS % "it")
            if ask("Delete", text, [DELETE, CANCEL]) == DELETE:
                return delete_here(doc, picked, place, note=note, part=part)
            return False
        from hybriddesign.gui import commands
        commands.report_error(exc if isinstance(exc, HDError) else HDError(str(exc)))
        return False
    if tx.commit():
        Gui.Selection.clearSelection()
        _announce(result, moved=tx.moved is not None, note=note or (ONLY_HERE if part is not None else ""))
    return False


def operation_targets(objects):
    from hybriddesign.ops import delete
    if not objects or not all(delete.is_solid_feature(o) for o in objects):
        return []
    out = []
    for o in objects:
        for f in delete.operation_features(o):
            if all(f is not x for x in out):
                out.append(f)
    return out if len(out) > len(objects) or delete.left_pieces(out) else []


def delete_operation(doc, features, place=None, note="", part=None):
    from hybriddesign.ops import delete
    breaks, work = delete.operation_breaks(features), delete.work_in_pieces(features)
    breaks += [user for user in delete.on_pieces(features) if all(user is not b for b in breaks)]
    if breaks or work:
        text = "\n".join("%s goes with %s, and what you made in it: %s." % (
            body.Label, features[0].Label, ", ".join(o.Label for o in own)) for body, own in work)
        if breaks:
            the_plan = delete.DeletePlan(features, delete.body_of(features[0]))
            the_plan.breaks = breaks
            the_plan.why_not = "an operation is deleted whole, with the pieces it left"
            text = question(the_plan) + ("\n\n" + text if text else "")
        answer = ask("Delete", text, [DELETE, CANCEL])
        if answer != DELETE:
            App.Console.PrintLog("[HD] delete cancelled\n")
            return False
    from hybriddesign.gui import context_gui
    work = features[0].Document
    tx = context_gui.Transaction(work, "HD Delete", view_doc=doc if doc is not work else None)
    tx.occurrence = place
    tx.begin()
    for f in features[1:]:
        tx.include(f.Document)
    try:
        if part is not None:
            features = part()
        result = delete.delete_operation(features, transaction=False)
    except Exception as exc:
        tx.abort()
        for d in tx.documents():
            d.recompute()
        from hybriddesign.gui import commands
        commands.report_error(exc if isinstance(exc, HDError) else HDError(str(exc)))
        return False
    if tx.commit():
        Gui.Selection.clearSelection()
        _announce(result, moved=tx.moved is not None, note=note or (ONLY_HERE if part is not None else ""))
    return False


def question(the_plan):
    gone = ", ".join(o.Label for o in the_plan.objects)
    users = ", ".join(o.Label for o in the_plan.breaks)
    frozen = list(getattr(the_plan, "frozen", None) or [])
    one = len(the_plan.breaks) == 1
    if the_plan.keep_working and not frozen:
        return ("%s %s built on %s.\n\n%s: %s move%s onto %s, where everything %s is found."
                % (users, "is" if one else "are", gone, KEEP_WORKING, users, "s" if one else "",
                   the_plan.previous.Label if the_plan.previous else "nothing", "it uses" if one else "they use"))
    text = "Deleting %s breaks %s, which %s built on it." % (gone, users, "is" if one else "are")
    if the_plan.keep_working and frozen:
        kept = ", ".join(b.Label for b in frozen)
        one = len(frozen) == 1
        text += ("\n\n%s: %s keep%s the shape %s now - %s base feature holds a copy of it - and nothing is rebuilt "
                 "from %s any more.\n%s: %s stops building until it is repaired."
                 % (KEEP_WORKING, kept, "s" if one else "", "it has" if one else "they have", "its" if one else "their",
                    gone, DELETE, kept))
    else:
        text += "\n\n%s cannot be kept working: %s." % (users, the_plan.why_not)
    if the_plan.body is not None:
        text += ("\n%s: what loses the edges or faces it uses stops building, and %s ends at the last feature that still "
                 "builds until it is repaired." % (DELETE, the_plan.body.Label)) + STAYS % "them"
    return text


def options(the_plan):
    if the_plan.keep_working and not getattr(the_plan, "frozen", None):
        return [KEEP_WORKING, CANCEL]
    return ([KEEP_WORKING] if the_plan.keep_working else []) + [DELETE, CANCEL]


class OrphanDialogGuard:
    closed = []

    def slotDeletedDocument(self, gdoc):
        try:
            if not Gui.Control.activeDialog(gdoc):
                return
        except TypeError:
            return
        except Exception as exc:
            App.Console.PrintLog("[HD] the task dialog of a closing document was not read (%s)\n" % exc)
            return
        try:
            name = gdoc.Document.Name
        except Exception:
            name = "?"
        try:
            from hybriddesign.gui import commands
            waiting_in = getattr(commands._sketch_gate, "doc_name", None)
            if waiting_in is not None and (waiting_in == name or name == "?"):
                commands.cancel_sketch_gate()
        except Exception as exc:
            App.Console.PrintLog("[HD] Create Sketch's pick gate was not ended with the document (%s)\n" % exc)
        try:
            Gui.Control.closeDialog(gdoc)
            OrphanDialogGuard.closed.append(name)
            App.Console.PrintLog("[HD] the task dialog of %s was closed with the document\n" % name)
        except Exception as exc:
            App.Console.PrintLog("[HD] the task dialog of %s was not closed with the document (%s)\n" % (name, exc))


_orphan_guard = None


def guard_orphan_dialogs():
    global _orphan_guard
    if _orphan_guard is not None:
        return True
    guard = OrphanDialogGuard()
    try:
        main_thread.add_gui_observer(guard)
    except Exception as exc:
        App.Console.PrintLog("[HD] closing documents' task dialogs are not watched (%s)\n" % exc)
        return False
    _orphan_guard = guard
    return True


def leftover_piece(body, owner):
    from hybriddesign.ops import solids
    clone, piece = solids.piece_parts(body)
    if piece is None:
        return False
    if owner is clone or owner is piece:
        return True
    tip = getattr(body, "Tip", None)
    return owner is body and tip is not None and (tip is clone or tip is piece)


def face_delete_route(doc):
    from hybriddesign.gui import selection
    from hybriddesign.ops import context, delete, external
    picks = selection.picks(doc, body_links=True)
    if not picks or any(not p.element for p in picks):
        return None
    for pick in picks:
        owner = pick.owner
        body = context.body_of(owner)
        if body is None and external.convertible(owner):
            continue
        if body is None or not context.is_body(body):
            return None
        if owner is not body and not delete.is_solid_feature(owner):
            return None
        if leftover_piece(body, owner):
            return None
    others = [p for p in picks if not p.element.startswith("Face")]
    if not others:
        return "faces"
    names = ", ".join("%s of %s" % (p.element, p.owner.Label) for p in others[:4])
    if len(others) > 4:
        names += " and %d more" % (len(others) - 4)
    return HDError("Nothing was deleted: %s - an edge or a vertex of a solid cannot be deleted on its own" % names,
                   "Pick a face (the body heals around it), or a feature in the tree")


def load_picked_files(doc):
    from hybriddesign.gui import linked
    names = []
    for obj in selected_objects(doc):
        d = obj.Document
        if d is not doc and d.Partial and d.Name not in names:
            names.append(d.Name)
    for name in names:
        linked.reload_full(App.getDocument(name), doc)


def _elsewhere(doc, objects):
    from hybriddesign.ops import context, delete
    return bool(objects) and all(o.Document is not doc and (context.is_body(o) or delete.body_of(o) is not None)
                                 for o in objects)


def before_delete(alias):
    from hybriddesign.ops import delete
    doc = App.ActiveDocument
    if doc is None:
        return True

    try:
        gui_doc = Gui.getDocument(doc.Name)
        if gui_doc is not None and gui_doc.getInEdit() is not None:
            return True
    except Exception as exc:
        App.Console.PrintLog("[HD] the delete guard could not read the edit mode (%s)\n" % exc)
    try:
        load_picked_files(doc)
    except Exception as exc:
        from hybriddesign.gui import commands
        commands.report_error(exc if isinstance(exc, HDError) else HDError(str(exc)))
        return False
    try:
        route = face_delete_route(doc)
    except Exception as exc:
        App.Console.PrintLog("[HD] the delete guard could not read the face picks (%s)\n" % exc)
        route = None
    if route == "faces":
        Gui.runCommand("HD_DeleteFace")
        return False
    if route is not None:
        from hybriddesign.gui import commands
        commands.report_error(route)
        return False
    try:
        from hybriddesign.ops import context, solids
        picks = selected_picks(doc)
        objects, refusal = delete.delete_targets(picks) if picks else ([], "")
        if refusal:
            from hybriddesign.gui import commands
            commands.report_error(HDError("Nothing was deleted: %s" % refusal,
                                          "Delete the piece bodies, or the whole body, instead"))
            return False
        whole = operation_targets(objects)
        try:
            delete.refuse_nothing_left(whole or objects)
            place, note = only_here(doc, whole or objects)
        except HDError as exc:
            from hybriddesign.gui import commands
            commands.report_error(exc)
            return False
        if note:
            App.Console.PrintWarning("[HD] %s\n" % note)
            _show(note)
        from hybriddesign.gui import occurrence_only, selection
        part = occurrence_only.for_delete(doc, whole or objects, selection.picks(doc)) if (whole or objects) else None
        if whole:
            return delete_operation(doc, whole, place, note, part)
        if objects and all(context.is_body(o) for o in objects):
            body_plan = delete.plan_bodies(objects)
            mapped = [o.Name for o in objects] != [o.Name for o, _e in picks]
            if mapped or body_plan.breaks or body_plan.detach or any(solids.is_piece_body(o) for o in objects) or \
                    _elsewhere(doc, objects):
                return delete_bodies(doc, objects, body_plan, note)
            return True
        the_plan = delete.plan(objects) if objects else None
    except Exception as exc:
        App.Console.PrintLog("[HD] the delete guard could not read the selection (%s); Std_Delete runs\n" % exc)
        return True
    if the_plan is None:
        if place is None and part is None and not _elsewhere(doc, objects) and not delete.read_later(objects) \
                and not any(delete.gives_back(o) for o in objects):
            return True
        return delete_here(doc, objects, place, part=part)
    together = delete.nothing_without(the_plan)
    with_them = "Delete with %s" % ", ".join(o.Label for o in together) if together else None
    answer = ask("Delete", question(the_plan), ([with_them] if together else []) + options(the_plan))
    if together and answer == with_them:
        objects = objects + together
        part = occurrence_only.for_delete(doc, objects, selection.picks(doc))
        return delete_here(doc, objects, place, note=note, part=part)
    if answer not in (KEEP_WORKING, DELETE):
        App.Console.PrintLog("[HD] delete cancelled\n")
        return False
    return delete_here(doc, objects, place, keep_working=(answer == KEEP_WORKING), note=note, part=part)
