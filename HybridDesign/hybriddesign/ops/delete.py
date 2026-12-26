# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Deleting a feature that later features are built on: say what breaks, show what still builds, and keep the rest working when it is safe."""
import functools
import re

import FreeCAD as App

from hybriddesign import HDError, log
from hybriddesign.ops import face_follow, face_moves, geometry, group_hooks, new_base, readings, refs
from hybriddesign.ops.broken import error_of

BODY_TYPE = "PartDesign::Body"

ADDITIVE = {"PartDesign::Pad", "PartDesign::Revolution", "PartDesign::AdditiveLoft", "PartDesign::AdditivePipe",
            "PartDesign::AdditiveHelix", "PartDesign::AdditiveBox", "PartDesign::AdditiveCylinder",
            "PartDesign::AdditiveSphere", "PartDesign::AdditiveCone", "PartDesign::AdditiveEllipsoid",
            "PartDesign::AdditiveTorus", "PartDesign::AdditivePrism", "PartDesign::AdditiveWedge",
            "PartDesign::FeatureBase"}
IGNORED_PROPERTIES = {"_Body", "Exports", "Group", "Origin", "Tip"}


HOLDERS = {"App::Part", "Assembly::AssemblyObject", "App::DocumentObjectGroup", "App::Origin", BODY_TYPE}

PATH_PROPERTIES = IGNORED_PROPERTIES | {"Context", "ExpressionEngine", "Label", "Label2"}


class DeletePlan(object):
    frozen = ()

    def __init__(self, objects, body):
        self.objects = list(objects)
        self.body = body
        self.breaks = []
        self.keep_working = False
        self.why_not = ""
        self.previous = None
        self.settings = []
        self.lost = Lost()
        self.read = readings.Readings(())
        self.released = []

    def __repr__(self):
        return "DeletePlan(%s breaks %s, keep_working=%s)" % (
            [o.Name for o in self.objects], [o.Name for o in self.breaks], self.keep_working)


class DeleteResult(object):
    def __init__(self, message, broken, tip):
        self.message = message
        self.broken = broken
        self.tip = tip


def body_of(obj):
    from hybriddesign.ops import context
    return context.body_of(obj)


def is_solid_feature(obj):
    try:
        return obj.isDerivedFrom("PartDesign::Feature")
    except Exception:
        return False


def _alive(obj):
    try:
        return obj is not None and obj.isAttachedToDocument()
    except Exception:
        return False


def _id(obj):
    return obj.Document.Name, obj.Name


def _add(out, obj):
    if all(obj is not o for o in out):
        out.append(obj)


def dependents(objects):
    names = {_id(o) for o in objects}
    out = []
    for obj in objects:
        body = body_of(obj)
        for user in obj.InList:
            if _id(user) in names or user is body or _only_holds(user, objects):
                continue
            _add(out, user)
    for user in _through(objects):
        _add(out, user)
    return out


def is_holder(obj):
    return obj.TypeId in HOLDERS or obj.isDerivedFrom("App::DocumentObjectGroup")


def _only_holds(user, objects):
    return is_holder(user) and not any(
        _leads_to(obj, sub, objects) is not None for obj, subs in _pairs(getattr(user, "AttachmentSupport", None))
        for sub in subs or [""])


def _leads_to(obj, sub, objects):
    if any(obj is o for o in objects):
        return obj, None, sub
    leaf = face_follow._leaf(obj, sub) if "." in sub else None
    if leaf is None or all(leaf is not o for o in objects):
        return None
    path, _dot, name = sub.rpartition(".")
    return leaf, path[:len(path) - len(path.split(".")[-1])], name


def _through(objects):
    holders, out = [], []

    def go_up(obj):
        for user in obj.InList:
            if (is_holder(user) or user.hasExtension("App::LinkBaseExtension")) and all(user is not o for o in objects):
                _add(holders, user)
    for obj in objects:
        go_up(obj)
    for holder in holders:
        go_up(holder)
        for user in holder.InList:
            if all(user is not o for o in holders + list(objects)) and not hasattr(user, "JointType") and any(
                    "." in sub and _leads_to(obj, sub, objects) is not None for prop in face_follow.ref_props(user)
                    for obj, subs in face_follow._pairs(user, prop) for sub in subs):
                _add(out, user)
    return out


class _Below(object):
    def __init__(self, objects):
        self.objects, self._found, self._parts = objects, {}, {}
        self._moved = any(map(readings.moves, objects))

    def feature(self, gone):
        base = gone
        while base is not None and any(base is o for o in self.objects):
            base = getattr(base, "BaseFeature", None) if is_solid_feature(base) else None
        return base if base is not None and not base.Shape.isNull() else None

    def names(self, gone, sub, counts):
        key, here = (_id(gone), sub, counts), self.feature(gone)
        if here is None or readings.NAME.match(sub) is None:
            return []
        if key not in self._found:
            try:
                self._found[key] = readings.Element(gone, sub, self._moved, self._parts).on(here, counts)
            except Exception as exc:
                log("%s of %s was not looked for below (%s: %s)" % (sub, gone.Label, type(exc).__name__, exc))
                self._found[key] = []
        return self._found[key]


def _references(user, objects):
    out = []
    for prop in user.PropertiesList:
        if prop in IGNORED_PROPERTIES:
            continue
        try:
            kind = user.getTypeIdOfProperty(prop)
        except Exception:
            continue
        if "Link" not in kind:
            continue
        try:
            value = getattr(user, prop)
        except Exception:
            continue
        if any(_leads_to(obj, str(sub), objects) is not None for obj, subs in _pairs(value) for sub in subs or [""]):
            out.append((prop, kind, value))
    return out


def plan(objects):
    objects = [o for o in objects if _alive(o)]
    result = _plan(objects) if objects else None
    return result if result is not None and result.breaks else None


def nothing_without(the_plan):
    gone, users = the_plan.objects, the_plan.breaks

    def made_from(user):
        value = getattr(user, "Profile", None)
        return any(o is (value[0] if isinstance(value, tuple) else value) for o in gone)
    if not users or any(is_solid_feature(o) for o in gone) or not all(made_from(user) for user in users):
        return []
    return list(users) if plan(list(gone) + list(users)) is None else []


def read_later(objects):
    if not any(_alive(o) and is_solid_feature(o) for o in objects):
        return False
    read = _plan([o for o in objects if _alive(o)]).read
    return bool(read.all or read.elements)


def _plan(objects):
    going = _with_content(objects)
    users = dependents(going)

    released = [u for u in users if _repeats(u, going)]
    users = [u for u in users if all(u is not r for r in released)]
    body = body_of(objects[0])
    result = DeletePlan(objects, body)
    result.breaks = users
    result.released = released
    result.read = readings.Readings(_later(going, users), going, _counts)
    result.settings = _hand_over(going, users, result.lost, result.read)
    for _user, _prop, value in result.settings:
        for obj, subs in [(value.base, sum(value.found, []))] if isinstance(value, readings.Picks) else _pairs(value):
            for sub in map(str, subs):
                result.read.element(face_follow._leaf(obj, sub), sub.rpartition(".")[2])
    if not users:
        return result
    if len(objects) != 1:
        result.why_not = "several objects are deleted at once"
        return result
    gone = objects[0]
    if body is None and not is_solid_feature(gone):
        bodies = _built_on_source(gone)
        if bodies:
            others = [u for u in users if not (u.TypeId == "PartDesign::FeatureBase"
                                               and getattr(u, "BaseFeature", None) is gone
                                               and any(u in b.Group for b in bodies))]
            if others:
                result.why_not = "%s uses %s itself" % (_labels(others), gone.Label)
                return result
            result.frozen = bodies
            result.keep_working = True
            return result
    if body is None or not is_solid_feature(gone):
        result.why_not = "%s is not a solid feature of a body: what is built on it has nothing to move to" % gone.Label
        return result
    result.previous = getattr(gone, "BaseFeature", None)
    result.why_not = result.lost.why_not
    result.keep_working = not result.why_not
    return result


def _later(objects, users):
    out, files, going = {}, {obj.Document.Name for obj in objects}, {_id(obj) for obj in objects}
    for obj in list(objects) + list(users):
        if _id(obj) not in out:
            out.update((_id(later), later) for later in [obj] + obj.InListRecursive)
    return [obj for key, obj in out.items() if key not in going and key[0] in files]


def _built_on_source(obj):
    out = []
    for user in getattr(obj, "InList", []):
        if user.TypeId == BODY_TYPE and getattr(user, "BaseFeature", None) is obj and user not in out:
            if any(o.TypeId == "PartDesign::FeatureBase" and getattr(o, "BaseFeature", None) is obj for o in user.Group):
                out.append(user)
    return out


def _repeats(user, objects):
    try:
        source = getattr(user, group_hooks.GROUP_SOURCE, None) \
            if group_hooks.GROUP_SOURCE in user.PropertiesList else None
    except Exception:
        return False
    return source is not None and any(source is o for o in objects)


def _release(objects):
    from hybriddesign.ops import patterns
    released = []
    for obj in objects:
        released.extend(patterns.release_group(obj))
    return released


LINES = ("NeutralPlane", "PullDirection", "MirrorPlane", "Direction", "Direction2", "Axis", "ReferenceAxis", "StartReference")

ENDS = ("UpToFace", "UpToFace2", "UpToShape", "UpToShape2")


def _counts(user, prop, its):
    if prop == new_base.prop_of(user):
        return readings.PIECES
    if prop == "AttachmentSupport":
        lying = getattr(user, "MapMode", "") in ("FlatFace", "TangentPlane") and its.sort[0] == "Face"
    elif prop == "Support":
        readers = [u for u in user.InList if not is_holder(u)]
        lying = bool(readers) and all(getattr(u, "MapMode", "") == "FlatFace"
                                      and {row[0] for row in _references(u, [user])} <= {"AttachmentSupport", "ExternalGeometry"}
                                      for u in readers)
    else:
        lying = is_solid_feature(user) and prop in LINES + ENDS and (
            prop != "StartReference" or its.line is not None)
    return readings.LYING if lying else readings.EXACT


def _not_built(obj):
    try:
        state = obj.State
    except Exception:
        return False
    return "Invalid" in state or "Error" in state or "Touched" in state


def verify(body, features, but=()):
    for obj in list(features) + list(body.Group):
        if _alive(obj) and obj.TypeId != "App::Origin" and obj.Name not in but and _not_built(obj):
            reason = error_of(obj)
            return "%s does not build%s" % (obj.Label, (": " + reason) if reason else "")
    shape = body.Shape
    if shape.isNull() or not shape.isValid():
        return "%s is not a valid solid afterwards" % body.Label
    return ""


SILENT = ("NeutralPlane", "PullDirection", "ReferenceAxis", "StartReference", "UpToShape", "UpToShape2", "Direction",
          "Direction2", "Axis", "Sections", "Path", "PointObject", "Originals")


PLACES = ("AttachmentSupport", "Support")


class Lost(object):
    def __init__(self):
        self.reasons = []
        self.stay = []
        self.notes = []
        self.why_not = ""

    def cannot(self, why):
        self.why_not = self.why_not or why

    def goes_on(self, user, gone):
        self.notes.append((user, "%s goes on without %s" % (user.Label, gone.Label)))

    def lines_stay(self, user, gone):
        self.notes.append((user, "the lines %s projects from %s stay as they are" % (user.Label, gone.Label)))

    def of(self, obj):
        return ", ".join(dict.fromkeys(why for user, why in self.reasons if user is obj))

    def why(self, obj):
        return self.of(obj) or error_of(obj)

    def broken(self, objects):
        return [o for o in objects if o.TypeId not in ("App::Origin", BODY_TYPE) and (
            "Invalid" in o.State or "Error" in o.State or _not_built(o) and any(user is o for user, _why in self.reasons))]

    def note(self):
        out = [text for obj, text in self.notes if _alive(obj)]
        out += ["%s is suppressed and will not build again (%s)" % (o.Label, self.of(o)) for o in dict.fromkeys(
            user for user, _why in self.reasons) if _alive(o) and _suppressed(o)]
        stay = [o for o in dict.fromkeys(self.stay) if _alive(o)]
        if stay:
            out.insert(0, "%s %s and no longer follow%s the model" % (
                _labels(stay), "stays as it is" if len(stay) == 1 else "stay as they are", "s" if len(stay) == 1 else ""))
        return "".join("; " + text for text in dict.fromkeys(out))


def _suppressed(obj):
    return bool(getattr(obj, "Suppressed", False))


def _works_with(user):
    prop = {"PartDesign::MultiTransform": "Transformations", "PartDesign::Boolean": "Group"}.get(user.TypeId)
    return list(getattr(user, prop) or []) if prop else []


def _hand_over(objects, users, lost, read):
    below, out = _Below(objects), []
    for user in users:
        there = _references(user, objects)
        if all(user.Document is not obj.Document for obj in objects):
            lost.cannot("%s of %s uses %s" % (user.Label, user.Document.Label, _labels(objects)))
            if any(prop in PLACES for prop, _kind, _value in there):
                lost.notes.append((user, "%s of %s stays as it is and no longer follows the model" % (
                    user.Label, user.Document.Label)))
            continue
        for gone in _works_with(user):
            if any(gone is o for o in objects):
                lost.goes_on(user, gone)
        for prop, kind, value in there:
            if prop in PATH_PROPERTIES:
                continue
            if prop == "BaseFeature":
                if body_of(user) is not body_of(value):
                    lost.cannot("%s outside %s uses %s" % (user.Label, getattr(body_of(value), "Label", "it"), value.Label))
                elif below.feature(value) is None and user.TypeId not in ADDITIVE:
                    lost.cannot("nothing is left under %s once %s is gone" % (user.Label, value.Label))
            elif prop == "ExternalGeometry":
                gone = next(o for o, _subs in _pairs(value) if any(o is x for x in objects))
                lost.lines_stay(user, gone)
                lost.cannot("the lines %s projects from %s cannot be taken from another feature" % (user.Label, gone.Label))
            else:
                out.extend(_moved(user, prop, kind, value, below, lost, read))
    return out


def _moved(user, prop, kind, value, below, lost, read):
    rows, led, each = [], [], []
    ours = prop in PLACES or body_of(user) is not None
    for obj, subs in _pairs(value):
        for sub in map(str, (subs[:1] if prop in LINES else subs) or [""]):
            found, to = _leads_to(obj, sub, below.objects), [(obj, sub)]
            if found is not None:
                gone, path, name = found
                shape = readings.element(gone, name) if name and ours else None
                names = below.names(gone, name, _counts(user, prop, readings.Measured(shape))) if shape is not None else []
                led.append((gone, name, bool(names)))
                here = below.feature(gone)
                to = [(here, n) if path is None else (obj, "%s%s.%s" % (path, here.Name, n)) for n in names]
            each.append([name for _owner, name in to])
            for owner, name in to:
                if not rows or rows[-1][0] is not owner:
                    rows.append((owner, []))
                if name not in rows[-1][1]:
                    rows[-1][1].append(name)
    if not led:
        return []
    missing = [(gone, name) for gone, name, found in led if not found]
    if not missing and not _reads_as_before(user, prop, rows, read):
        missing = [(gone, name) for gone, name, _found in led]
        rows = [row for row in rows if all(row[0] is not below.feature(gone) for gone, _name in missing)]
    here, picks = below.feature(led[0][0]), []
    if readings.keeps_picks(user, prop) and here is not None:
        picks = [(user, prop, readings.Picks(user, prop, here, each))]
    if not missing:
        return picks or [(user, prop, readings.link_value(kind, rows))] + _key_of(user, led[0][0], here, rows)
    gone, name = missing[0]
    if "LinkSub" not in kind or not ours:
        lost.cannot("%s uses %s itself (%s)" % (user.Label, gone.Label, prop))
    elif below.feature(gone) is None:
        lost.cannot("nothing is left under %s once %s is gone" % (user.Label, gone.Label))
    else:
        lost.cannot("%s, which %s uses, is not on %s unchanged" % (_called(gone, name), user.Label, below.feature(gone).Label)
                    if name else "%s uses all of %s" % (user.Label, gone.Label))
    if not ours or not is_solid_feature(user) and prop not in PLACES:
        return []
    profile = _pairs(getattr(user, "Profile", None))
    if not _suppressed(user) and (picks or any(
            not is_solid_feature(gone) and any(obj is gone for obj, _subs in profile) for gone, _name in missing)):
        return picks
    return picks + _without(user, prop, kind, rows, missing, "is gone", lost, below.feature(gone) if _suppressed(user) else None)


def _called(obj, name):
    return "%s of %s" % (name.lstrip("?"), obj.Label) if name else obj.Label


def _reads_as_before(user, prop, rows, read):
    at = [read.of(user, prop)]
    if prop == "Support" and [len(names) for _obj, names in rows] == [1]:
        at += read.on_copy(user, rows[0][1][0])
    try:
        return all(reading is None or reading.back(rows) is not None for reading in at)
    except Exception as exc:
        log("%s: its %s not compared (%s: %s)" % (user.Label, prop, type(exc).__name__, exc))
        return False


def _key_of(user, gone, here, rows):
    key = str(getattr(user, refs.KEY_PROP, "")).split("|") if refs.is_auto_binder(user) else []
    if len(key) < 4 or key[1] != gone.Name:
        return []
    key[1:3] = here.Name, ",".join(sorted(name.rpartition(".")[2] for _obj, names in rows for name in names))
    return [(user, refs.KEY_PROP, "|".join(key))]


def _without(user, prop, kind, rows, missing, how, lost, here=None):
    if prop in PLACES:
        if getattr(user, "MapMode", "") != "Deactivated":
            lost.stay.append(user)
        return [(user, prop, readings.link_value(kind, []))]
    if prop == "Originals" and rows:
        for gone, _name in missing:
            lost.goes_on(user, gone)
        return []
    whole = next((m for m in user.InList if m.TypeId == "PartDesign::MultiTransform" and user in m.Transformations), None)
    body = body_of(whole or user)
    if body is not None and (prop in SILENT or _suppressed(whole or user) or prop == "Base" and here is not None):
        words = re.sub(r"(?<=[a-z])(?=[A-Z\d])", " ", prop).lower() + (" of " + user.Label if whole is not None else "")
        lost.reasons.append((whole or user, "%s: %s %s" % (words, ", ".join(
            _called(gone, name) for gone, name in missing), how)))
    if prop == "Base":
        if here is None:
            return [(user, prop, None)]

        return [(user, prop, (here, [name for _obj, names in rows for name in names] + [
            "%s_of_%s_gone" % (name.lstrip("?"), gone.Name) for gone, name in missing]))]
    if prop not in SILENT or body is None:
        return []

    stands_for = [(body.Origin, ["?%s_gone" % ("%s_of_%s" % (name.lstrip("?"), gone.Name) if name else gone.Name)
                                 for gone, name in missing])]
    return [(user, prop, readings.link_value(kind, (rows if "SubList" in kind else []) + stands_for))]


def _lose(lost, user, prop, gone=(), left=()):
    if hasattr(user, "JointType"):
        lost.notes.append((user, "%s holds its part another way round now" % user.Label))
        return True
    if prop == "ExternalGeometry":
        for feature, _name in gone:
            lost.lines_stay(user, feature)
        return False
    missing = gone or [(obj, str(sub).rpartition(".")[2]) for obj, subs in _pairs(getattr(user, prop)) for sub in subs or [""]]
    settings = _without(user, prop, user.getTypeIdOfProperty(prop), list(left), missing,
                        "is gone" if gone else "would be read another way now", lost, gone[0][0] if gone else None)

    if gone and prop not in PLACES and (prop != "Base" or user.TypeId != "PartDesign::Draft"):
        return False
    _set(settings)
    return True


def refuse_nothing_left(objects):
    going = _with_content(objects)
    for obj in objects:
        for user in obj.InList:
            tools = _works_with(user)
            if tools and all(any(x is g for g in going) for x in tools) and all(user is not g for g in going):
                raise HDError("Nothing was deleted: %s has nothing to work with but %s" % (user.Label, _labels(tools)),
                              "Delete %s instead%s" % (user.Label, ": what it took is then a body of its own again"
                                                       if gives_back(user) else ""))


def _with_content(objects):
    out = []
    for obj in objects:
        for o in body_content(obj) if obj.TypeId == BODY_TYPE else [obj]:
            _add(out, o)
    return out


def _place(obj):
    group = list(getattr(body_of(obj), "Group", []))
    return next((i for i, o in enumerate(group) if o is obj), 0)


def _set(settings):
    for user, prop, value in settings:
        if not _alive(user):
            continue
        if isinstance(value, readings.Picks):
            value.take()
        else:
            setattr(user, prop, value)


def _remove(objects, settings):
    out = []
    for _user, _prop, value in settings:
        if isinstance(value, readings.Picks):
            value.go_ahead()

    for obj in sorted((o for o in objects if _alive(o) and o.TypeId != BODY_TYPE), key=_place):
        body, base = body_of(obj), getattr(obj, "BaseFeature", None)
        was_tip = body is not None and body.Tip is obj
        profile = None
        try:
            link = getattr(obj, "Profile", None)
            profile = link[0] if link else None
        except Exception:
            profile = None
        if body is not None and obj in body.Group:
            body.removeObject(obj)
        out.append((obj, body, base if was_tip else None, profile))
    _set(settings)
    for obj in objects:
        if _alive(obj) and obj.TypeId == BODY_TYPE:
            _clear(obj)
    for obj, _body, _base, _profile in out:
        if _alive(obj):
            obj.Document.removeObject(obj.Name)
    for _obj, body, base, profile in out:
        if _alive(base) and _alive(body) and body.Tip is None:
            body.Tip = base

        for shown in (profile, base):
            if _alive(shown):
                try:
                    shown.Visibility = True
                except Exception:
                    pass


def _chain(body):
    return [o for o in body.Group if is_solid_feature(o)]


def _build(body):
    body.recompute()
    users, built = body.InListRecursive, [body]
    for obj in reversed(body.Document.TopologicalSortedObjects):
        if any(obj is u for u in users) and obj.isDerivedFrom("Part::Feature") and not any(
                _not_built(o) and all(o is not b for b in built) for o in obj.OutList):
            obj.recompute()
            if obj.isValid():
                built.append(obj)


def end_at_last_built(body):
    chain = _chain(body)
    tip = body.Tip
    if tip is None or tip not in chain:
        return []
    upto = chain[:chain.index(tip) + 1]
    first = next((i for i, o in enumerate(upto) if _not_built(o)), None)
    if first is None:
        if _not_built(body):
            _build(body)
        return []
    broken = upto[first:]
    new_tip = upto[first - 1] if first > 0 else None
    body.Tip = new_tip
    for obj in broken:
        try:
            obj.Visibility = False
        except Exception:
            pass
    if new_tip is not None:
        try:
            new_tip.Visibility = True
        except Exception:
            pass
    _build(body)
    return broken


def _labels(objects):
    return ", ".join(o.Label for o in objects)


def delete(objects, keep_working=False, transaction=True):
    objects = [o for o in objects if _alive(o)]
    if not objects:
        raise HDError("Nothing to delete")
    if not keep_working and left_pieces(objects):
        return delete_operation(objects, transaction)
    doc = objects[0].Document
    the_plan = _plan(objects)
    labels, lost = _labels(objects), the_plan.lost
    if keep_working and not the_plan.keep_working:
        raise HDError("%s cannot be deleted with the rest kept working: %s"
                      % (labels, the_plan.why_not or "nothing depends on it"))
    refuse_nothing_left(objects)
    if keep_working and the_plan.frozen:
        return _delete_source(objects, the_plan, transaction)
    undo_mode = doc.UndoMode
    if transaction and undo_mode == 0:
        doc.UndoMode = 1
    opened = False
    if transaction:
        doc.openTransaction("HD Delete")
        opened = True
    try:
        before_bad = {o.Name for o in doc.Objects if "Invalid" in o.State or "Error" in o.State}
        bare = _bare([doc])
        body = the_plan.body
        released = _release(objects) if the_plan.released else []
        given_back, tools = [], []
        for obj in objects:
            taken, held = _give_back_tools(obj)
            given_back.extend(taken)
            tools.extend(held)
        _remove(objects, the_plan.settings)
        shown = _show_given_back(given_back, tools)
        cut = []
        with the_plan.read.kept(functools.partial(_lose, lost)):
            doc.recompute()
            if body is not None and _alive(body):
                if not keep_working:
                    cut = end_at_last_built(body)
                elif any(o.Name in before_bad for o in body.Group):
                    _build(body)
        broken = lost.broken(o for o in doc.Objects if o.Name not in before_bad)
        notes = _given_back_note(shown) + _released_note(released) + _bare_note([doc], bare)
        if keep_working:
            why = _reasons([o for o in broken if lost.of(o)], lost) or verify(body, the_plan.breaks, before_bad) \
                or _reasons(broken, lost) or lost.note().strip("; ")
            if why:
                raise _RolledBack("%s cannot be kept working without %s: %s" % (
                    _labels(the_plan.breaks), labels, why))
            result = DeleteResult("Deleted %s; %s now built on %s" % (
                labels, _labels(the_plan.breaks),
                the_plan.previous.Label if the_plan.previous is not None else "nothing under it") + notes, [], body.Tip)
        else:
            result = DeleteResult(_plain_message(labels, broken, body if cut else None, lost) + lost.note() + notes,
                                  [o.Name for o in broken], body.Tip if body is not None and _alive(body) else None)
        if opened:
            doc.commitTransaction()
        return result
    except _RolledBack as exc:
        if opened:
            doc.abortTransaction()
            doc.recompute()
            raise HDError("%s. Nothing was deleted" % exc, "Delete it without keeping the rest, or repair first")
        raise HDError("%s. Nothing was deleted" % exc, "Delete it without keeping the rest, or repair first")
    except Exception:
        if opened:
            doc.abortTransaction()
            doc.recompute()
        raise
    finally:
        if transaction and undo_mode == 0:
            try:
                doc.UndoMode = 0
            except Exception:
                pass


class _RolledBack(Exception):
    pass


def _delete_source(objects, the_plan, transaction=True):
    doc = objects[0].Document
    labels = _labels(objects)
    undo_mode = doc.UndoMode
    if transaction and undo_mode == 0:
        doc.UndoMode = 1
    if transaction:
        doc.openTransaction("HD Delete")
    try:
        _remove(objects, the_plan.settings)
        for obj in list(the_plan.breaks) + list(the_plan.frozen):
            if _alive(obj):
                obj.purgeTouched()
        doc.recompute()
        for kept in the_plan.frozen:
            why = verify(kept, the_plan.breaks)
            if why:
                raise _RolledBack("%s cannot be kept without %s: %s" % (kept.Label, labels, why))
        if transaction:
            doc.commitTransaction()
    except _RolledBack as exc:
        if transaction:
            doc.abortTransaction()
            doc.recompute()
        raise HDError("%s. Nothing was deleted" % exc, "Delete it without keeping the rest, or repair first")
    except Exception:
        if transaction:
            doc.abortTransaction()
            doc.recompute()
        raise
    finally:
        if transaction and undo_mode == 0:
            try:
                doc.UndoMode = 0
            except Exception:
                pass
    one = len(the_plan.frozen) == 1
    message = "Deleted %s; %s keep%s the shape %s, held by %s base feature" % (
        labels, _labels(the_plan.frozen), "s" if one else "", "it has" if one else "they have", "its" if one else "their")
    return DeleteResult(message, [], the_plan.frozen[0].Tip)


def _remove_body(body):
    _set(_plan([body]).settings)
    _clear(body)


def _clear(body):
    doc = body.Document
    name = body.Name
    body.removeObjectsFromDocument()
    if doc.getObject(name) is not None:
        doc.removeObject(name)


def body_content(body):
    out, seen = [], set()
    stack = [body]
    while stack:
        obj = stack.pop()
        if obj is None or obj.Name in seen:
            continue
        seen.add(obj.Name)
        out.append(obj)
        stack.extend(getattr(obj, "Group", []) or [])
        origin = getattr(obj, "Origin", None) if obj.TypeId in (BODY_TYPE, "App::Part") else None
        if origin is not None:
            stack.append(origin)
            stack.extend(getattr(origin, "OriginFeatures", []) or [])
    return out


def _pairs(value):
    out = []
    if value is None:
        return out
    if hasattr(value, "Name"):
        return [(value, [])]
    if isinstance(value, tuple) and len(value) == 2 and hasattr(value[0], "Name"):
        subs = value[1]
        return [(value[0], [subs] if isinstance(subs, str) else list(subs or []))]
    if isinstance(value, (list, tuple)):
        for item in value:
            out.extend(_pairs(item))
    return out


def outside_users(content):
    names = {o.Name for o in content}
    users = []

    def add(user):
        if all(user is not u for u in users):
            users.append(user)

    for obj in content:
        for user in obj.InList:
            if user.Name not in names and not _only_holds(user, content):
                add(user)
    doc = content[0].Document if content else None
    for obj in (doc.Objects if doc is not None else []):
        if obj.Name in names or any(obj is u for u in users):
            continue
        for prop in obj.PropertiesList:
            if prop in PATH_PROPERTIES:
                continue
            try:
                kind = obj.getTypeIdOfProperty(prop)
            except Exception:
                continue
            if "LinkSub" not in kind and "XLink" not in kind:
                continue
            try:
                value = getattr(obj, prop)
            except Exception:
                continue
            if any(target is not None and target.Name not in names
                   and any(segment in names for sub in subs for segment in str(sub).split(".")[:-1])
                   for target, subs in _pairs(value)):
                add(obj)
                break
    return users


class BodiesPlan(object):
    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.breaks = []
        self.detach = []

    def __repr__(self):
        return "BodiesPlan(%s breaks %s, detach %s)" % ([b.Name for b in self.bodies], [o.Name for o in self.breaks],
                                                        [b.Name for b in self.detach])


def plan_bodies(bodies):
    from hybriddesign.ops import patterns, solids
    bodies = [b for b in bodies if _alive(b)]
    result = BodiesPlan(bodies)
    content = []
    for body in bodies:
        content.extend(o for o in body_content(body) if all(o is not c for c in content))
    for body in bodies:
        for piece in solids.piece_bodies_of(body):
            if all(piece is not b for b in bodies) and all(piece is not d for d in result.detach):
                result.detach.append(piece)
    clones = [solids.piece_parts(p)[0] for p in result.detach]

    going = []
    for body in bodies:
        if solids.is_piece_body(body) or patterns.is_copy_body(body):
            going.extend(solids.links_showing(body, solids.documents_showing(body)))
    result.breaks = [u for u in outside_users(content)
                     if all(u is not c for c in clones) and all(u is not g for g in going)]
    return result


def delete_targets(picks):
    from hybriddesign.ops import solids
    targets = []
    for obj, elements in picks:
        if not _alive(obj):
            continue
        target = obj
        body = body_of(obj)
        if body is not None and body is not obj:
            clone, piece = solids.piece_parts(body)
            if obj is clone or obj is piece:
                target = body
            elif solids.is_keep_solid(obj):
                if [e for e in elements if e]:
                    target = body
                else:
                    base = getattr(obj, "BaseFeature", None)
                    pieces = solids.piece_bodies_of(base) if base is not None else []
                    if pieces:
                        return [], ("%s keeps one piece of %s: deleting it alone puts every piece back into %s, on top "
                                    "of %s" % (obj.Label, base.Label, body.Label, ", ".join(p.Label for p in pieces)))
        if all(target is not t for t in targets):
            targets.append(target)
    return targets, ""


def delete_bodies(bodies, transaction=True):
    from hybriddesign.ops import patterns, solids
    bodies = [b for b in bodies if _alive(b) and b.TypeId == BODY_TYPE]
    unique = []
    for body in bodies:
        if all(body is not b for b in unique):
            unique.append(body)
    if not unique:
        raise HDError("Nothing to delete")
    refuse_nothing_left(unique)
    doc = unique[0].Document
    the_plan = plan_bodies(unique)
    labels = _labels(unique)
    undo_mode = doc.UndoMode
    if transaction and undo_mode == 0:
        doc.UndoMode = 1
    if transaction:
        doc.openTransaction("HD Delete")
    try:
        before_bad = {o.Name for o in doc.Objects if "Invalid" in o.State or "Error" in o.State}
        detached = [p for p in the_plan.detach if solids.detach_piece(p) is not None]
        left = _plan(unique)
        lost = left.lost
        _set(left.settings)

        for body in sorted(unique, key=lambda b: 0 if solids.is_piece_body(b) else 1):
            if not _alive(body):
                continue
            clone, _piece = solids.piece_parts(body)
            source = clone.BaseFeature if clone is not None and solids.is_piece_source(clone.BaseFeature) else None
            if _piece is not None or patterns.is_copy_body(body):
                solids.remove_links_showing(body)
            _clear(body)
            if _alive(source) and not [u for u in source.InList if not is_holder(u)]:
                doc.removeObject(source.Name)
        with left.read.kept(functools.partial(_lose, lost)):
            doc.recompute()
        broken = lost.broken(o for o in doc.Objects if o.Name not in before_bad)
        message = "Deleted %s" % labels
        if detached:
            message += "; %s %s shape as a plain body and no longer follow%s %s" % (
                _labels(detached), "keeps its" if len(detached) == 1 else "keep their",
                "s" if len(detached) == 1 else "", labels)
        message += lost.note()
        if broken:
            message += ". No longer builds: %s" % _reasons(broken, lost)
        if transaction:
            doc.commitTransaction()
        log_line = message
        App.Console.PrintLog("[HD] %s\n" % log_line)
        return DeleteResult(message, [o.Name for o in broken], None)
    except Exception:
        if transaction:
            doc.abortTransaction()
            doc.recompute()
        raise
    finally:
        if transaction and undo_mode == 0:
            try:
                doc.UndoMode = 0
            except Exception:
                pass


def _bare(docs):
    from hybriddesign.ops import fillet_feature
    return {_id(o): len(o.EdgeNames) for d in docs for o in d.Objects if fillet_feature.is_hd_blend(o)}


def _bare_note(docs, before):
    from hybriddesign.ops import fillet_feature
    fewer = [o for d in docs for o in d.Objects
             if fillet_feature.is_hd_blend(o) and len(o.EdgeNames) < before.get(_id(o), 0)]
    now = fillet_feature.bare(fewer)
    out = [fillet_feature.bare_note(now)] if now else []
    for o in fewer:
        gone = before[_id(o)] - len(o.EdgeNames)
        if list(o.EdgeNames):
            out.append("%d edge%s of %s went with it" % (gone, "" if gone == 1 else "s", o.Label))
    return "".join("; " + text for text in out)


def _released_note(released):
    return "; %d group step(s) keep their numbers" % len(released) if released else ""


def _reasons(broken, lost):
    return "; ".join("%s (%s)" % (o.Label, why) if why else o.Label for o, why in ((o, lost.why(o)) for o in broken))


def _plain_message(labels, broken, body, lost):
    if not broken:
        return "Deleted %s" % labels
    text = "Deleted %s. No longer builds: %s" % (labels, _reasons(broken, lost))
    if body is not None:
        if body.Tip is not None:
            text += (". %s now ends at %s, the last feature that still builds - repair %s and make it the tip "
                     "again, or delete it" % (body.Label, body.Tip.Label, broken[0].Label))
        else:
            text += ". No feature of %s still builds, so it shows nothing" % body.Label
    return text


OPERATION_PROP = "HD_Operation"


def stamp_operation(features, label):
    import uuid
    op = "%s|%s" % (label, uuid.uuid4().hex)
    for f in features:
        try:
            if OPERATION_PROP not in f.PropertiesList:
                f.addProperty("App::PropertyString", OPERATION_PROP, "HybridDesign",
                              "The operation that made this feature: Delete takes all of its features", 8)
                f.setEditorMode(OPERATION_PROP, 2)
            setattr(f, OPERATION_PROP, op)
        except Exception as exc:
            App.Console.PrintLog("[HD] %s: its operation not written (%s)\n" % (getattr(f, "Label", "?"), exc))
    return op


def _features_of(doc):
    try:
        return list(doc.findObjects(Type="PartDesign::Feature"))
    except Exception:
        return []


def _stem(label):
    return label.split(" in ", 1)[0]


def operation_features(obj):
    if not _alive(obj) or not is_solid_feature(obj):
        return [obj]
    op = getattr(obj, OPERATION_PROP, "") if OPERATION_PROP in obj.PropertiesList else ""
    out = [obj]
    if op:
        for doc in App.listDocuments().values():
            for f in _features_of(doc):
                if f is not obj and getattr(f, OPERATION_PROP, None) == op:
                    out.append(f)
        return out
    from hybriddesign.ops import extrude_edit
    if obj.TypeId == "PartDesign::Boolean":
        base = getattr(obj, "BaseFeature", None)
        if obj.Label.endswith(" Join") and base is not None and base.Label == obj.Label[:-len(" Join")]:
            return [obj] + [f for f in operation_features(base) if f is not obj]
        return out
    record = getattr(obj, extrude_edit.PROP, "") if extrude_edit.PROP in obj.PropertiesList else ""
    if not record:
        return out
    stem = _stem(obj.Label)
    for f in _features_of(obj.Document):
        if f is obj:
            continue
        if f.TypeId == "PartDesign::Boolean" and f.Label == stem + " Join" and getattr(f, "BaseFeature", None) is obj:
            out.append(f)
            continue
        if extrude_edit.PROP in f.PropertiesList and getattr(f, extrude_edit.PROP, "") == record \
                and _stem(f.Label) == stem:
            out.append(f)
    return out


def operation_pieces(features):
    from hybriddesign.ops import solids
    keeps, bodies = [], []
    for f in features:
        if not _alive(f):
            continue
        for user in list(getattr(f, "InList", []) or []):
            try:
                if solids.is_keep_solid(user) and (getattr(user, "BaseFeature", None) is f
                                                   or getattr(user, "Source", None) is f)                         and body_of(user) is body_of(f) and all(user is not k for k in keeps):
                    keeps.append(user)
            except Exception:
                continue
        for body in solids.piece_bodies_of(f):
            if all(body is not b for b in bodies):
                bodies.append(body)
    return keeps, bodies


def left_pieces(objects):
    return not any(o.TypeId == BODY_TYPE for o in objects) and bool(operation_pieces(objects)[1])


def _taken(piece, going):
    return any(any(o is piece for o in _works_with(user)) for user in piece.InList if all(user is not g for g in going))


def on_pieces(features):
    keeps, pieces = operation_pieces(features)
    going = list(features) + keeps
    pieces = [p for p in pieces if not _taken(p, going)]
    inside = {_id(o) for o in _with_content(going + pieces)}
    return [user for user in plan_bodies(pieces).breaks if _id(user) not in inside] if pieces else []


def work_in_pieces(features):
    from hybriddesign.ops import solids
    out = []
    for body in operation_pieces(features)[1]:
        if _taken(body, features):
            continue
        own = [o for o in body.Group if is_solid_feature(o) and all(o is not p for p in solids.piece_parts(body))
               and not solids.is_keep_solid(o)]
        if own:
            out.append((body, own))
    return out


def operation_breaks(features):
    keeps, pieces = operation_pieces(features)
    inside = {_id(o) for o in _with_content(list(features) + keeps + pieces)}
    return [user for user in dependents(list(features) + keeps) if _id(user) not in inside]


def gives_back(obj):
    from hybriddesign.ops import context
    try:
        return obj.TypeId == "PartDesign::Boolean" and any(context.is_body(o) for o in (obj.Group or []))
    except Exception:
        return False


def _give_back_tools(obj):
    from hybriddesign.ops import context, extrude_edit
    if obj.TypeId != "PartDesign::Boolean":
        return [], []
    tools = [g for g in (obj.Group or []) if not context.is_body(g)]
    own = extrude_edit.own_tools(obj)
    return [b for b in _release_joined(obj) if all(b is not t for t in own)], tools + own


def _show_given_back(given_back, tools):
    from hybriddesign.ops import absorbed
    for t in tools:
        if _alive(t) and not [u for u in t.InList if not is_holder(u)]:
            if t.TypeId == BODY_TYPE:
                _remove_body(t)
            else:
                t.Document.removeObject(t.Name)
    shown = []
    for b in given_back:
        if _alive(b) and absorbed.absorbed_into(b) is None:
            b.Visibility = True
            shown.append(b)
    return shown


def _given_back_note(shown):
    return "; %s %s a body of its own again" % (_labels(shown), "is" if len(shown) == 1 else "are") if shown else ""


def _release_joined(boolean):
    from hybriddesign.ops import absorbed, context
    target = context.body_of(boolean)
    holder = context.component_of(target) if target is not None else None
    try:
        group = list(boolean.Group or [])
    except Exception:
        return []
    back, keep = [], []
    for item in group:
        if context.is_body(item):
            back.append((item, geometry.global_placement(item)))
        else:
            keep.append(item)
    if back:
        boolean.Group = keep
        for body, world in back:
            if holder is not None:
                holder.addObject(body)
                body.Placement = geometry.global_placement(holder).inverse().multiply(world)
            else:
                body.Placement = world
    out = [b for b, _w in back]
    for item in keep:
        body = context.body_of(absorbed.tool_source(item))
        if body is not None and all(body is not b for b in out) and absorbed._takes(boolean, item, body):
            out.append(body)
    return out


def delete_operation(features, transaction=True):
    from hybriddesign.ops import refs
    features = [f for f in features if _alive(f)]
    if not features:
        raise HDError("Nothing to delete")
    docs = []
    for f in features:
        if all(f.Document is not d for d in docs):
            docs.append(f.Document)
    if transaction:
        for d in docs:
            d.openTransaction("HD Delete")
    try:
        before_bad = set((d.Name, o.Name) for d in docs for o in d.Objects
                         if "Invalid" in o.State or "Error" in o.State)
        bare = _bare(docs)
        said = []
        bodies = []
        for f in features:
            b = body_of(f)
            said.append("%s in %s" % (f.Label, b.Label) if b is not None else f.Label)
            if b is not None and all(b is not x for x in bodies):
                bodies.append(b)

        title = _stem(features[0].Label)
        from hybriddesign.ops import solids
        keeps, pieces = operation_pieces(features)
        for piece in [p for p in pieces if _taken(p, list(features) + keeps)]:
            pieces.remove(piece)
            solids.detach_piece(piece)
        going = list(features) + keeps + pieces
        refuse_nothing_left(going)
        for piece in pieces:
            said.append(piece.Label)
            solids.remove_links_showing(piece)
        the_plan = _plan(going)
        lost = the_plan.lost
        given_back, tools = [], []
        for f in list(features) + keeps:
            taken, held = _give_back_tools(f)
            given_back.extend(taken)
            tools.extend(held)
        _remove(going, the_plan.settings)
        shown = _show_given_back(given_back, tools)
        for b in bodies:
            if _alive(b):
                refs.clean(b)
        with the_plan.read.kept(functools.partial(_lose, lost)):
            for d in docs:
                d.recompute()
            for b in bodies:
                if _alive(b):
                    end_at_last_built(b)
            if shown:
                for d in docs:
                    d.recompute()
        broken = lost.broken(o for d in docs for o in d.Objects if (d.Name, o.Name) not in before_bad)
        message = "Deleted %s: %s" % (title, ", ".join(said))
        message += lost.note() + _given_back_note(shown) + _bare_note(docs, bare)
        if broken:
            message += ". No longer builds: %s" % _reasons(broken, lost)
        if transaction:
            for d in docs:
                d.commitTransaction()
        return DeleteResult(message, [o.Name for o in broken], None)
    except Exception:
        if transaction:
            for d in docs:
                try:
                    d.abortTransaction()
                    d.recompute()
                except Exception:
                    pass
        raise
