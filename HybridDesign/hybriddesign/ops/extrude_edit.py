# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Extrude: an Extrude feature HybridDesign made keeps its parameters, and an edit rebuilds the SAME feature."""
import inspect
import json
import re

import FreeCAD as App

from hybriddesign import HDError, log, warn
from hybriddesign.ops import context, driven, geometry, refs, regions

PROP = "HDExtrude"
GROUP = "HybridDesign"
BOOLEAN = "PartDesign::Boolean"
KINDS = ("PartDesign::Pad", "PartDesign::Pocket", BOOLEAN)
MADE_BY = {"join": "PartDesign::Pad", "cut": "PartDesign::Pocket", "intersect": BOOLEAN}
VERSION = 1
SIDES = {"one": "One side", "two": "Two sides", "symmetric": "Symmetric"}

COPY_GROUPS = ("Side1", "Side2", "Start", "SketchBased", "Pad", "Pocket")
FIRST = ("SideType", "Type", "Type2", "StartType")
SKIP = ("Profile", "BaseFeature", "Placement", "Shape", "AddSubShape", "PreviewShape", "SuppressedShape")


def _sizes(meta):
    rows = [("distance", "Length"), ("distance2", "Length2")][:2 if meta["direction"] == "two" else 1]
    return (rows if meta["extent"] == "distance" else []) + [("taper", "TaperAngle")]


def _both(meta):
    return 2 if meta["direction"] == "symmetric" and meta["measurement"] == "half" else 1


def _as_it_is(pad, meta, key, prop):
    asked = float(meta[key])
    size, formula = abs(float(getattr(pad, prop).Value)) if key != "taper" else float(pad.TaperAngle.Value), driven.of(pad, prop)
    if prop.startswith("Length") and getattr(pad, prop.replace("Length", "Type")) != "Length":
        return asked
    if formula is not None:
        size = driven.Driven(size, formula)
    size = (-size if asked < 0 and key != "taper" else size) / (_both(meta) if key == "distance" else 1)
    return asked if formula is None and abs(size - asked) < 1e-9 else size


def remember(feature, meta):
    try:
        if PROP not in feature.PropertiesList:
            feature.addProperty("App::PropertyString", PROP, GROUP, "What HybridDesign's Extrude was asked to build")
            feature.setEditorMode(PROP, 2)
        text = json.dumps(dict(meta, version=VERSION), sort_keys=True)
        if feature.getPropertyByName(PROP) != text:
            setattr(feature, PROP, text)
        for key, prop in _sizes(meta):
            if not driven.drive(swept(feature), prop, meta[key]):
                warn("%s stays a number in %s: it does not follow %s" % (key.capitalize(), feature.Label, meta[key].formula))
        return True
    except Exception as exc:
        App.Console.PrintLog("[HD] extrude parameters not kept on %s: %s\n" % (getattr(feature, "Name", "?"), exc))
        return False


def _derived(feature):
    from hybriddesign.ops import extrude as ex, material_query, placed
    body, cut = context.body_of(feature), feature.TypeId == "PartDesign::Pocket"
    sketch, subs = feature.Profile if isinstance(feature.Profile, tuple) else (feature.Profile, ())
    side, axis = next((key for key, name in SIDES.items() if name == feature.SideType), None), feature.ReferenceAxis
    if (feature.TypeId == BOOLEAN or body is None or sketch is None or sketch.TypeId != "Sketcher::SketchObject" or any(subs or ())
            or context.body_of(sketch) is not body or side is None or feature.StartType != "Profile plane"
            or feature.Type not in (("Length", "ThroughAll") if cut else ("Length",))
            or side == "two" and feature.Type2 != feature.Type or feature.UseCustomVector or not feature.AlongSketchNormal
            or axis is not None and (axis[0] is not sketch or list(axis[1] or [""])[0] not in ("", "N_Axis"))
            or any(abs(float(getattr(feature, name))) > 1e-9 for name in ("Offset", "Offset2", "StartOffset", "TaperAngle2"))
            or side == "two" and abs(float(feature.TaperAngle)) > 1e-9):
        return None
    along = bool(feature.Reversed) == cut
    distance, through, flip = float(feature.Length) * (1 if along or side == "symmetric" else -1), feature.Type == "ThroughAll", False
    if through and side == "one":
        point, normal = ex.profile_plane(sketch, [])
        base = feature.BaseFeature
        found = [placed.Plain(body, material_query.located(base))] if base is not None else None
        flip = (float(ex._material_side(sketch, [], point, normal, found)) > 0) != along
    return dict(direction=side, distance=10.0 if through else distance, distance2=float(feature.Length2), measurement="whole",
                extent="all" if through else "distance", to_object=None, to_offset=0.0, start_offset=0.0,
                taper=float(feature.TaperAngle), flip=flip, fixed_from="", operation="cut" if cut else "join",
                profile=describe_profile(sketch, [], None), version=VERSION)


def read(feature):
    try:
        if getattr(feature, "TypeId", "") not in KINDS:
            return None
        meta = json.loads(feature.getPropertyByName(PROP) or "null") if PROP in feature.PropertiesList else _derived(feature)
    except Exception:
        return None
    if not isinstance(meta, dict) or meta.get("version") != VERSION:
        return None

    profile, target = meta.get("profile") or {}, meta.get("to_object") or {}
    if target.get("doc") == profile.get("doc"):
        target["doc"] = feature.Document.Name
    profile["doc"] = feature.Document.Name
    try:
        meta.update((key, _as_it_is(swept(feature), meta, key, prop)) for key, prop in _sizes(meta))
    except Exception as exc:
        App.Console.PrintLog("[HD] the sizes of %s were not read: %s\n" % (feature.Name, exc))
    return meta


def editable(obj):
    return read(obj) is not None


def operation_of(feature):
    if feature.TypeId == BOOLEAN:
        return "intersect"
    if feature.TypeId == "PartDesign::Pocket":
        return "cut"
    return "join" if getattr(feature, "BaseFeature", None) is not None else "new_body"


def tool_bodies(boolean):
    from hybriddesign.ops import absorbed
    found = [t if context.is_body(t) else absorbed.tool_source(t) for t in boolean.Group or ()]
    return [t for t in found if t is not None and context.is_body(t)]


def own_tools(boolean):
    from hybriddesign.ops import delete
    if boolean.TypeId != BOOLEAN or read(boolean) is None:
        return []
    return [t for t in tool_bodies(boolean) if len([o for o in t.Group if delete.is_solid_feature(o)]) == 1]


def swept(feature):
    tools = tool_bodies(feature) if feature.TypeId == BOOLEAN else []
    return tools[0].Tip if tools and tools[0].Tip is not None else feature


def describe_profile(obj, subs, seeds):
    out = {"doc": obj.Document.Name, "object": obj.Name}
    if seeds:
        out["seeds"] = [[float(s.x), float(s.y)] for s in seeds]
    elif subs:
        out["subs"] = [str(s) for s in subs]
    return out


def profile_of(meta):
    spec = meta.get("profile") or {}
    try:
        obj = App.getDocument(spec.get("doc")).getObject(spec.get("object"))
    except Exception:
        obj = None
    if obj is None:
        raise HDError("The profile of this Extrude is gone", "Pick a profile")
    if spec.get("seeds"):
        return obj, [App.Vector(x, y, 0.0) for x, y in spec["seeds"]]
    if spec.get("subs"):
        return obj, list(spec["subs"])
    return obj


def to_object_of(meta):
    spec = meta.get("to_object")
    if not spec:
        return None
    try:
        obj = App.getDocument(spec["doc"]).getObject(spec["object"])
    except Exception:
        return None
    return (obj, spec.get("sub", "")) if obj is not None else None


def _take_out(body, trial):
    body.removeObject(trial)
    body.Document.removeObject(trial.Name)


def _in_order(body, feature, before):
    group = list(body.Group)
    late = [o for o in group[group.index(feature) + 1:] if o.Name not in before]
    if late:
        group = [o for o in group if o not in late]
        at = group.index(feature)
        body.Group = group[:at] + late + group[at:]


def _copy_extents(source, target):
    names = [p for p in source.PropertiesList
             if source.getGroupOfProperty(p) in COPY_GROUPS and p not in SKIP and p in target.PropertiesList]
    names.sort(key=lambda p: (0 if p in FIRST else 1, p))
    for name in names:
        try:
            value = getattr(source, name)
            if getattr(target, name) != value:
                setattr(target, name, value)
        except Exception as exc:
            log("edit extrude: %s not copied: %s" % (name, exc))
    prof = source.Profile
    target.Profile = prof


def _links(feature):
    out, feature = [], swept(feature)
    for name in ("Profile", "UpToFace", "UpToFace2", "ReferenceAxis", "StartReference"):
        try:
            value = getattr(feature, name)
        except Exception:
            continue
        obj = value[0] if isinstance(value, tuple) else value
        if obj is not None and all(obj is not o for o in out):
            out.append(obj)
    return out


def _drop_unused(objects):
    from hybriddesign.ops import delete
    for obj in objects:
        try:
            if any(not delete.is_holder(u) for u in obj.InList):
                continue
            if refs.is_auto_reference(obj) or regions.is_region_profile(obj):
                body = context.body_of(obj)
                if body is not None:
                    body.removeObject(obj)
                obj.Document.removeObject(obj.Name)
        except Exception as exc:
            log("edit extrude: %s left: %s" % (getattr(obj, "Name", "?"), exc))


def _discard(doc, before, feature):
    made = [o for o in doc.Objects if o.Name not in before and o is not feature]
    for obj in reversed(made):
        try:
            if doc.getObject(obj.Name) is None:
                continue
            if obj.TypeId.startswith("PartDesign::") and context.body_of(obj) is not None \
                    and obj.TypeId != "PartDesign::Body":
                context.remove_feature(obj)
            else:
                doc.removeObject(obj.Name)
        except Exception as exc:
            log("edit extrude: %s not taken back: %s" % (getattr(obj, "Name", "?"), exc))


def profile_place(feature):
    from hybriddesign.ops import placed
    try:
        value = swept(feature).Profile
        frame = refs.frame_of(value[0] if isinstance(value, tuple) else value)
    except Exception:
        return None
    return None if frame is None or placed.is_identity(frame, 1e-7) else frame


def _tried(feature, operation, profile, distance, before, kwargs):
    from hybriddesign.ops import extrude as ex, placed
    body, doc = context.body_of(feature), feature.Document
    place = profile_place(feature)
    target = body
    if place is not None and operation != "join":
        target = placed.Placed(body, place.inverse())
    elif place is not None:
        kwargs["place"] = place
    kwargs["before"] = feature
    if operation == "join":
        kwargs.setdefault("join_with", [])
    made = ex.extrude(profile, distance, body=body if operation == "join" else None, operation=operation,
                      objects_to_cut=[target] if operation != "join" else None, name=feature.Label, **kwargs)
    fresh = [f for f in made if f.TypeId == MADE_BY[operation] and context.body_of(f) is body]
    tools = [t.Name for f in fresh if f.TypeId == BOOLEAN for t in tool_bodies(f)]
    new_bodies = [o for o in doc.Objects if o.Name not in before and o.TypeId == "PartDesign::Body"
                  and o.Name not in tools]
    if not fresh:
        raise HDError("With this change %s would take all of %s away" % (feature.Label, body.Label),
                      "Make it smaller, or delete %s" % body.Label)
    if len(fresh) != 1 or len(made) != 1 or new_bodies:
        raise HDError("This change would make %s more than one feature or split %s" % (feature.Label, body.Label),
                      "Keep the change within %s, or make a new Extrude" % body.Label)
    return fresh[0]


def _as_found(feature):
    body, base = context.body_of(feature), feature.BaseFeature
    kept = base, body.Tip, set(o.Name for o in feature.Document.Objects)
    body.Tip = base
    body.recompute()
    return kept


def _put_back(feature, base, tip, before):
    body, doc = context.body_of(feature), feature.Document
    _discard(doc, before, feature)
    if feature.BaseFeature is not base:
        feature.BaseFeature = base
    body.Tip = tip
    doc.recompute()


def _broken_in(body):
    from hybriddesign.ops import broken, fillet_feature
    return set(o.Name for o in body.Group if broken.is_broken(o)) | set(("bare", o.Name) for o in fillet_feature.bare(body.Group))


def _say_lost(feature, body, was_broken):
    from hybriddesign.ops import breakage, broken, fillet_feature
    bare = [o for o in fillet_feature.bare(body.Group) if ("bare", o.Name) not in was_broken]
    if bare:
        warn("%s was changed: %s" % (feature.Label, fillet_feature.bare_note(bare)))
    if breakage.judged():
        return
    lost = [o for o in body.Group if o.Name not in was_broken and broken.is_broken(o)]
    if lost:
        first = broken.roots(lost)[0] if broken.roots(lost) else lost[0]
        warn("%s was changed; on it %s (%s, or undo the change)"
             % (feature.Label, broken.describe(first), broken.hint(first)))


def _show_tip(body):
    try:
        if body.Tip is not None:
            body.Tip.Visibility = True
    except Exception:
        pass


def _resized(feature, meta, profile, distance, asked):
    from hybriddesign.ops import extrude as ex
    inputs = dict((name, p.default) for name, p in inspect.signature(ex.extrude_job).parameters.items() if name in meta)
    inputs.update((name, value) for name, value in asked.items() if name in meta)
    obj, subs = ex._profile_parts(profile)
    now = ex._remember_meta(obj, subs, dict(meta, **dict(inputs, distance=distance, operation=meta["operation"])))
    if now is None or obj.Document is not feature.Document or meta["extent"] != "distance":
        return None
    sizes = ("distance", "distance2") if meta["direction"] == "two" else ("distance",)
    if any(now[key] != value for key, value in meta.items() if key not in ("profile", "distance", "distance2")) or any(
            now[key] * meta[key] <= 0 for key in sizes):
        return None
    if [(k, v) for k, v in sorted(now["profile"].items()) if k != "doc"] != [
            (k, v) for k, v in sorted(meta["profile"].items()) if k != "doc"]:
        return None

    def lengths(meta):
        return dict(zip(("Length", "Length2"), [abs(meta["distance"]) * _both(meta), abs(meta["distance2"])][:len(sizes)]))
    if feature.SideType != SIDES[meta["direction"]] or any(
            getattr(feature, name) != "Length" for name in ("Type", "Type2")[:len(sizes)]) or any(
            abs(getattr(feature, name).Value - value) > 1e-9 for name, value in lengths(meta).items()):
        return None
    return lengths(now), dict(now, version=VERSION)


def _in_place(feature, meta, profile, distance, asked):
    found = _resized(feature, meta, profile, distance, asked)
    if found is None:
        return False
    lengths, now = found
    was = dict((name, getattr(feature, name).Value) for name in lengths)
    base, solids = feature.BaseFeature, len(feature.Shape.Solids)
    for name, value in lengths.items():
        setattr(feature, name, float(value))
    remember(feature, now)
    feature.Document.recompute()
    if feature.isValid() and len(feature.Shape.Solids) == solids:
        gain = feature.Shape.Volume - (base.Shape.Volume if base is not None else 0.0)
        if (gain < -1e-6) if feature.TypeId == "PartDesign::Pocket" else (gain > 1e-6):
            return True
    for name, value in was.items():
        setattr(feature, name, value)
    remember(feature, meta)
    return False


def update(feature, profile, distance=10.0, **kwargs):
    meta = read(feature)
    if meta is None:
        raise HDError("%s is more than our Extrude has words for" % feature.Label, "Edit it with FreeCAD's own dialog")
    body = context.body_of(feature)
    if body is None:
        raise HDError("%s is in no body" % feature.Label)
    if feature.TypeId == BOOLEAN:
        return change(feature, "intersect", profile, distance, **kwargs)[0]
    doc, old_links, was_broken = feature.Document, _links(feature), _broken_in(body)
    if _in_place(feature, meta, profile, distance, kwargs):
        _say_lost(feature, body, was_broken)
        _show_tip(body)
        log("edit extrude %s in %s: %g" % (feature.Label, body.Label, distance))
        return feature
    base, tip, before = _as_found(feature)
    try:
        new = _tried(feature, "cut" if feature.TypeId == "PartDesign::Pocket" else "join", profile, distance, before, kwargs)
        _copy_extents(new, feature)
        remember(feature, read(new) or meta)
        _take_out(body, new)
        _in_order(body, feature, before)
        body.Tip = tip
    except Exception:
        _put_back(feature, base, tip, before)
        raise
    if feature.BaseFeature is not base:
        feature.BaseFeature = base
    _drop_unused([o for o in old_links if _there(o)])
    doc.recompute()
    if "Invalid" in feature.State or "Error" in feature.State:
        raise HDError("%s could not be rebuilt with these values" % feature.Label, "Change them, or press Cancel")
    _say_lost(feature, body, was_broken)
    _show_tip(body)
    log("edit extrude %s in %s" % (feature.Label, body.Label))
    return feature


def refusal(feature, operation):
    from hybriddesign.ops import delete
    body, was = context.body_of(feature), operation_of(feature)
    if was == "intersect" and not own_tools(feature):
        tools = tool_bodies(feature)
        return ("%s holds more than this Extrude now" % (tools[0].Label if tools else "The tool body of %s" % feature.Label),
                "Delete %s and make a new Extrude" % feature.Label)
    if was != "new_body" or operation == "new_body":
        return None
    if operation == "new_component":
        return "%s is a body of its own already" % feature.Label, "Use Transform to Component on %s" % body.Label
    on_it = [o for o in body.Group if o is not feature and delete.is_solid_feature(o)]
    if on_it:
        return ("%s goes on with %s, which would have no body left" % (body.Label, ", ".join(o.Label for o in on_it)),
                "Use Combine with %s, or delete %s first" % (body.Label, on_it[-1].Label))
    users = delete.outside_users(delete.body_content(body))
    if users:
        return ("%s stands on %s, which would be gone" % (", ".join(u.Label for u in users), body.Label),
                "Use Combine and keep %s, or delete %s first" % (body.Label, users[0].Label))
    return None


def change(feature, operation, profile, distance=10.0, targets=None, **kwargs):
    if read(feature) is None or context.body_of(feature) is None:
        raise HDError("%s was not made by HybridDesign's Extrude" % feature.Label, "Make a new Extrude")
    why = refusal(feature, operation)
    if why is not None:
        raise HDError(*why)
    label, body, doc = feature.Label, context.body_of(feature), feature.Document
    was, was_broken, old_links = operation_of(feature), _broken_in(body), _links(feature)
    if was == "new_body":
        made = _into_others(feature, operation, profile, distance, targets or [], kwargs)
    elif operation in ("new_body", "new_component"):
        made = _on_its_own(feature, operation, profile, distance, kwargs)
    else:
        made = [_in_its_place(feature, operation, profile, distance, kwargs)]
    made[0].Label = label
    _drop_unused([o for o in old_links if _there(o)])
    if was == "new_body" and not list(body.Group):
        from hybriddesign.ops import delete
        delete._remove_body(body)
    doc.recompute()
    if "Invalid" in made[0].State or "Error" in made[0].State:
        raise HDError("%s could not be rebuilt with these values" % label, "Change them, or press Cancel")
    if _there(body):
        _say_lost(made[0], body, was_broken)
        _show_tip(body)
    log("edit extrude %s: %s is %s now" % (label, was, operation))
    return made


def _there(obj):
    try:
        return obj.isAttachedToDocument()
    except Exception:
        return False


def _in_its_place(feature, operation, profile, distance, kwargs):
    body = context.body_of(feature)
    base, tip, before = _as_found(feature)
    try:
        new = _tried(feature, operation, profile, distance, before, kwargs)
        body.Tip = tip
    except Exception:
        _put_back(feature, base, tip, before)
        raise
    _keep_expressions(feature, new)
    _leave(feature, new)
    if tip is feature or not _there(tip):
        body.Tip = new
    _in_order(body, new, before)
    new.Visibility = body.Tip is new
    return new


def _on_its_own(feature, operation, profile, distance, kwargs):
    from hybriddesign.ops import extrude as ex
    body, place = context.body_of(feature), profile_place(feature)
    if place is not None:
        kwargs["place"] = place
    base, tip, before = _as_found(feature)
    try:
        made = ex.extrude(profile, distance, operation=operation, beside=body, name=feature.Label, **kwargs)
    except Exception:
        _put_back(feature, base, tip, before)
        raise
    _keep_expressions(feature, made[0])
    body.Tip = base if tip is feature else tip
    _leave(feature, base)
    if body.Tip is None:
        body.Tip = base
    return made


def _into_others(feature, operation, profile, distance, targets, kwargs):
    from hybriddesign.ops import extrude as ex, placed
    if not targets:
        raise HDError("%s meets no other body to %s" % (feature.Label, operation),
                      "Move the profile over a body, or leave it a New Body")
    place, kept = profile_place(feature), _as_found(feature)
    try:
        if operation == "join":
            if place is not None:
                kwargs["place"] = place
            made = ex.extrude(profile, distance, body=targets[0], operation="join", join_with=list(targets[1:]),
                              name=feature.Label, **kwargs)
        else:
            made = ex.extrude(profile, distance, operation=operation, name=feature.Label,
                              objects_to_cut=[t if place is None else placed.Placed(t, place.inverse()) for t in targets],
                              **kwargs)
    except Exception:
        _put_back(feature, *kept)
        raise
    _keep_expressions(feature, made[0])
    _leave(feature, None)
    return made


def _keep_expressions(old, new):
    old, new = swept(old), swept(new)
    for path, text in getattr(old, "ExpressionEngine", None) or []:
        try:
            if path in new.PropertiesList and getattr(new, path) == getattr(old, path):
                new.setExpression(path, text)
        except Exception as exc:
            log("edit extrude: the expression of %s was not kept: %s" % (path, exc))


def _leave(feature, heir):
    from hybriddesign.ops import delete
    body, doc = context.body_of(feature), feature.Document
    for gone, to in ((_its_join(feature), feature), (feature, heir)):
        if gone is None:
            continue
        lost = _take_over(gone, to) if to is not None else []
        given, tools = delete._give_back_tools(gone)
        body.removeObject(gone)
        doc.removeObject(gone.Name)
        _unpicked(lost)
        delete._show_given_back(given, tools)


def _its_join(feature):
    from hybriddesign.ops import delete
    if feature.TypeId != MADE_BY["join"] or delete.OPERATION_PROP not in feature.PropertiesList:
        return None
    stamp = getattr(feature, delete.OPERATION_PROP)
    return next((o for o in feature.InList if stamp and o.TypeId == BOOLEAN and getattr(o, "BaseFeature", None) is feature
                 and getattr(o, delete.OPERATION_PROP, "") == stamp), None)


def _unpicked(features):
    for f in features:
        if _there(f):
            f.Base = None


def _take_over(old, new):
    from hybriddesign.ops import delete, new_base
    lost, left = [], []
    for user in delete.dependents([old]):
        if user is new:
            continue
        links = delete._references(user, [old])
        if getattr(user, "BaseFeature", None) is old:
            user.BaseFeature = new
        picks = new_base.prop_of(user)
        if user.TypeId in new_base.STOCK and any(prop == picks for prop, _kind, _value in links) \
                and not new_base.bring(user):
            lost.append(user)
        for prop, _kind, value in links:
            if prop in ("BaseFeature", picks):
                continue
            moved, gone = _moved(value, old, new)
            if gone and prop == "AttachmentSupport":
                user.MapMode, moved = "Deactivated", []
                left.append(user)
            elif gone and prop in delete.DRAFT_PLANES and user.TypeId == "PartDesign::Draft":
                lost.append(user)
            try:
                setattr(user, prop, moved)
            except Exception as exc:
                log("%s of %s does not take %s for %s: %s" % (prop, user.Label, new.Label, old.Label, exc))
        _read_on(user, old, new)
    if left:
        warn("What %s lay on in %s is gone: it stays where it was" % (", ".join(o.Label for o in left), old.Label))
    return lost


def _moved(value, old, new):
    from hybriddesign.ops import new_base
    if value is old:
        return new, False
    if isinstance(value, (list, tuple)) and len(value) == 2 and value[0] is old:
        subs = [value[1]] if isinstance(value[1], str) else [str(s) for s in value[1] or ()]
        names = [n for s in subs for n in (new_base.image(old, s, new)[:1] if s else [""])]
        return (new, tuple(names)) if names or not subs else None, len(names) < len(subs)
    if isinstance(value, (list, tuple)):
        parts = [_moved(v, old, new) for v in value]
        return [v for v, _gone in parts if v is not None], any(gone for _v, gone in parts)
    return value, False


def _read_on(user, old, new):
    names = re.compile(r"(?<![\w.])%s(?=\.)|<<%s>>(?=\.)" % (re.escape(old.Name), re.escape(old.Label)))
    for path, text in getattr(user, "ExpressionEngine", None) or []:
        changed = names.sub(new.Name, text)
        if changed != text:
            try:
                user.setExpression(path, changed)
            except Exception as exc:
                log("%s of %s does not read %s: %s" % (path, user.Label, new.Label, exc))


LISTS = {"Face": "Faces", "Edge": "Edges", "Vertex": "Vertexes"}


def _sweep(feature):
    return feature.Group[0].Shape if feature.TypeId == BOOLEAN else geometry.own_tool(feature)


def _sort(element):
    if element.ShapeType == "Vertex":
        return ""
    return type(element.Surface if element.ShapeType == "Face" else element.Curve).__name__


def _spots(element):
    from hybriddesign.ops import offset_face
    if element.ShapeType == "Vertex":
        return [element.Point]
    if element.ShapeType == "Edge":
        a, b = element.ParameterRange
        return [element.valueAt(a + (b - a) * k) for k in (0.23, 0.5, 0.71)]
    return [p for p, _normal in offset_face.samples(element, 4)]


def _holds(element, points):
    import Part
    return bool(points) and all(element.distToShape(Part.Vertex(p))[0] < 1e-6 for p in points)


def same_part(old, name, new):
    match = re.match(r"(Face|Edge|Vertex)\d+$", name)
    if match is None or old.TypeId not in KINDS or new.TypeId not in KINDS or old.BaseFeature is not new.BaseFeature:
        return []
    kind = match.group(1)
    of, to = getattr(_sweep(old), LISTS[kind]), getattr(_sweep(new), LISTS[kind])
    if [_sort(e) for e in of] != [_sort(e) for e in to]:
        return []
    points = _spots(old.Shape.getElement(name))
    at = [i for i, e in enumerate(of) if _holds(e, points)]
    if len(at) != 1:
        return []
    there = to[at[0]]
    return ["%s%d" % (kind, i) for i, e in enumerate(getattr(new.Shape, LISTS[kind]), 1)
            if _sort(e) == _sort(there) and _holds(there, _spots(e))]
