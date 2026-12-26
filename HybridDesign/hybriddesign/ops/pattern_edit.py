# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Edit Pattern: a pattern or a mirror of features read back into the fields of the panel that makes one, and given what the panel holds then - other numbers, another direction, other features (gui/panels/pattern_edit_panel.py)."""
import json

import FreeCAD as App

from hybriddesign import HDError, log
from hybriddesign.ops import body_ways, context, driven, feature_pick, geometry, patterns, refs, retry, solids

KINDS = {"PartDesign::LinearPattern": "rectangular", "PartDesign::PolarPattern": "circular",
         "PartDesign::Mirrored": "mirror"}
WHOLE = "Whole shape"
SAME = 1e-7


def step_of(pattern):
    if getattr(pattern, "TransformMode", "") == WHOLE:
        return None
    if pattern.TypeId in KINDS:
        return (pattern, list(pattern.Originals)) if pattern.Originals else None
    if pattern.TypeId != feature_pick.MULTI_TYPE or len(pattern.Transformations) < 2:
        return None
    steps = list(pattern.Transformations)
    repeated = [getattr(s, patterns.GROUP_SOURCE, None) for s in steps]
    if steps[-1].TypeId not in KINDS or repeated[-1] is not None or None in repeated[:-1]:
        return None
    group = patterns.source_group(repeated[0])
    return (steps[-1], [group]) if group is not None else None


def _ref(link):
    return patterns._ref_parts(link) if link and link[0] is not None else None


def _turned(link):
    ref = _ref(link)
    return bool(ref and ref[1].startswith("Face") and patterns._face_reversed(*ref))


def _even(places, both):
    steps = [b - a for a, b in zip(places, places[1:])]
    if all(abs(s - steps[0]) < SAME for s in steps):
        return steps[0], False
    pitch = min(abs(s) for s in steps)
    for way in (pitch, -pitch):
        if all(abs(a - b) < SAME for a, b in zip(sorted(places), sorted(both(way)))):
            return way, True
    return None


def _signed(step, prop, number):
    kept = driven.now(step, prop)
    return kept if abs(kept - number) < SAME else -kept if abs(kept + number) < SAME else number


def _row(step, suffix):
    count = int(getattr(step, "Occurrences" + suffix))
    way = -1.0 if bool(getattr(step, "Reversed" + suffix)) != _turned(getattr(step, "Direction" + suffix)) else 1.0
    if getattr(step, "Mode" + suffix) == "Extent":
        return count, _signed(step, "Length" + suffix, way * float(getattr(step, "Length" + suffix))), "extent", False
    if count < 2:
        return count, _signed(step, "Offset" + suffix, way * float(getattr(step, "Offset" + suffix))), "spacing", False
    even = _even(patterns._linear_offsets_of(step, suffix), lambda p: patterns.linear_offsets(count, p, "spacing", True))
    return even and (count, _signed(step, "Offset" + suffix, way * even[0]), "spacing", even[1])


def _turn(step):
    count, way = int(step.Occurrences), -1.0 if step.Reversed else 1.0
    if step.Mode == "Extent" or count < 2:
        return count, _signed(step, "Angle", way * float(step.Angle)), False
    places = [0.0]
    for gap in patterns._stock_gaps(count, step.Offset.Value, step.Spacings, getattr(step, "SpacingPattern", [])):
        places.append(places[-1] + gap)

    def total(pitch):
        return count if abs(abs(pitch) * count - 360.0) < SAME else count - 1
    even = _even(places, lambda p: patterns.circular_angles(count, p * total(p), True))
    if even is None or abs(even[0]) * total(even[0]) > 360.0 + SAME:
        return None
    return count, driven.times(_signed(step, "Offset", way * even[0]), total(even[0])), even[1]


def read(pattern):
    if patterns.is_body_pattern(pattern) or patterns.is_body_mirror(pattern):
        return _read_bodies(pattern)
    found = step_of(pattern)
    if found is None:
        return None
    step, objects = found
    kind = KINDS[step.TypeId]
    out = dict(kind=kind, step=step, objects=objects, mode="spacing", direction2=None, count2=1, value2=0.0,
               symmetric=False, symmetric2=False, bodies=False)
    if kind == "mirror":
        out.update(direction=_ref(step.MirrorPlane))
    elif kind == "circular":
        turn = _turn(step)
        if turn is None:
            return None
        out.update(direction=_ref(step.Axis), count=turn[0], value=turn[1], symmetric=turn[2])
    else:
        first, second = _row(step, ""), _row(step, "2") if int(step.Occurrences2) > 1 else ()
        if first is None or second is None or (second and second[2] != first[2]):
            return None
        out.update(direction=_ref(step.Direction), count=first[0], value=first[1], mode=first[2], symmetric=first[3])
        if second:
            out.update(direction2=_ref(step.Direction2), count2=second[0], value2=second[1], symmetric2=second[3])
    if any(ref is not None and ref[1].startswith("Axis") for ref in (out["direction"], out["direction2"])):
        return None
    for name, prop in (("count", "Occurrences"), ("count2", "Occurrences2")):
        if out.get(name, 1) > 1:
            out[name] = driven.now(step, prop)
    return out


def _read_bodies(feature):
    body = context.body_of(feature)
    if patterns.is_body_mirror(feature):
        source = refs.target_of(feature.Source)[0] if feature.Source is not None else None
        made = dict(kind="mirror", ways=[dict(point=list(feature.MirrorBase), along=list(feature.MirrorNormal))])
    else:
        source, made = body, json.loads(feature.Recipe) if feature.Recipe else None
    if made is None or source is None or body is None:
        return None
    ways, held = made.pop("ways"), {}
    for key, prop, way in zip(("direction", "direction2"), body_ways.WAYS[made["kind"]] + ("",), ways + [None]):
        held[key] = body_ways.held(feature, way) if way is not None else None
        made[key] = (body_ways.picked(feature, prop) or held[key]) if way is not None else None
    return dict(dict(mode="spacing", symmetric=False, count2=1, value2=0.0, symmetric2=False, direction2=None), **made,
                step=feature, objects=[source], bodies=True, held=held)


def preview(feature, ref, *, kind, count=2, value=0.0, **grid):
    mirrored = patterns.is_body_mirror(feature)
    source = read(feature)["objects"][0] if mirrored else feature.BaseFeature
    shape, key = geometry.global_shape(source), patterns._shape_key(source)
    places = [App.Placement()]
    if kind == "mirror":
        point, normal = patterns._plane_world(ref)
        shape = shape.mirror(point, normal)
        key += tuple(round(c, 9) for c in tuple(point) + tuple(normal))
    else:
        places = patterns.instance_placements(kind, ref, count, value, **grid)
    return [(key, shape, places, "new_body" if mirrored else "join")]


def change_bodies(feature, *, direction=None, count=1, value=0.0, mode="spacing", symmetric=False, direction2=None,
                  count2=1, value2=0.0, symmetric2=False):
    was, doc = read(feature), feature.Document
    kind, props = was["kind"], body_ways.WAYS[was["kind"]]
    links = [_ref(getattr(feature, prop, None)) for prop in props]
    used = [link[0] for link in links if link is not None and refs.is_auto_reference(link[0])]
    had = json.loads(feature.Recipe)["ways"] if feature.Recipe else [None]
    if kind != "mirror":
        n1, n2 = patterns._count(count), patterns._count(count2, "count2")
        value = patterns._checked_angle(value) if kind == "circular" else patterns._check_spacing(value, n1)
        value2 = patterns._check_spacing(value2, n2, "spacing2")
        if n2 > 1:
            one, two = direction or was["held"]["direction"], direction2 or was["held"]["direction2"]
            if two is None:
                raise HDError(patterns.NO_DIRECTION2_MESSAGE)
            patterns.check_not_parallel(patterns.readable_direction(one), patterns.readable_direction(two))
    ways = [had[i] if ref is None and i < len(had) else body_ways.take(feature, props[i], ref) if ref is not None else None
            for i, ref in enumerate((direction, direction2)[:len(props)])]
    if patterns.is_body_mirror(feature):
        if ways[0] is not None:
            patterns.write_body_mirror(feature, dict(kind="mirror", ways=ways))
        doc.recompute()
        made = [], []
    else:
        recipe = dict(kind=kind, ways=ways)
        if kind != "mirror":
            recipe.update(count=n1, value=value, mode=mode, symmetric=bool(symmetric), count2=n2, value2=value2,
                          symmetric2=bool(symmetric2))
        if kind == "rectangular" and n2 < 2:
            ways[1] = feature.Direction2 = None
        loose = solids.loose_pieces(feature)
        patterns.write_body_pattern(feature, recipe)
        doc.recompute([feature])
        made = solids.settle(feature, loose) if retry.feature_ok(feature) else None
    if made is None or not retry.feature_ok(feature):
        raise HDError("%s could not be built" % feature.Label, "Check that the body is a single valid solid")
    body_ways.drop_unused(feature, used)
    log("pattern of bodies %s changed" % feature.Label)
    return made


def editable(obj):
    try:
        return (obj is not None and (obj.TypeId in KINDS or obj.TypeId == feature_pick.MULTI_TYPE
                                     or patterns.is_body_pattern(obj) or patterns.is_body_mirror(obj))
                and read(obj) is not None)
    except (AttributeError, ReferenceError):
        return False
    except Exception as exc:
        log("%s is not read as a pattern of ours: %s" % (obj.Label, exc))
        return False


def _checked(pattern, objects):
    body = patterns.owner_body(objects)
    rows = list(body.Group)
    if pattern not in rows:
        raise HDError("%s repeats features of its own body" % pattern.Label)
    late = [o.Label for o in objects if o not in rows[:rows.index(pattern)]]
    if late:
        raise HDError("%s comes after %s" % (", ".join(late), pattern.Label), "Pick features that are there before it")
    return list(objects)


def change(pattern, *, objects=None, direction=None, count=1, value=0.0, mode="spacing", symmetric=False,
           direction2=None, count2=1, value2=0.0, symmetric2=False):
    step, _had = step_of(pattern)
    kind, body = KINDS[step.TypeId], context.body_of(pattern)
    if objects is not None:
        if step is not pattern:
            raise HDError("%s repeats a pattern: that stays" % pattern.Label)
        objects = _checked(pattern, objects)
    if kind == "mirror":
        link = step.MirrorPlane if direction is None else patterns._link_sub(patterns._mirror_plane(body, direction))

        def configure():
            step.MirrorPlane = link
    elif kind == "circular":
        n, angle = patterns._count(count), patterns._checked_angle(value)
        link = step.Axis if direction is None else patterns._axis(body, direction)

        def configure():
            patterns._configure_polar(step, link, n, angle, symmetric)
    else:
        n1, n2 = patterns._count(count), patterns._count(count2, "count2")
        d1, d2 = patterns._check_spacing(value, n1), patterns._check_spacing(value2, n2, "spacing2")
        one, two = (_ref(step.Direction) if direction is None else direction,
                    _ref(step.Direction2) if direction2 is None else direction2)
        if one is None or (n2 > 1 and two is None):
            raise HDError("Pick a direction" if one is None else patterns.NO_DIRECTION2_MESSAGE)
        if n2 > 1:
            patterns.check_not_parallel(patterns.readable_direction(one), patterns.readable_direction(two))
        link1, rev1 = (step.Direction, _turned(step.Direction)) if direction is None else patterns._direction(body, one)
        link2, rev2 = ((None, False) if n2 < 2 else (step.Direction2, _turned(step.Direction2)) if direction2 is None
                       else patterns._direction(body, two))

        def configure():
            patterns._configure_linear(step, link1, rev1, n1, d1, link2, rev2, n2, d2, mode, symmetric, symmetric2)
    for path, _formula in list(step.ExpressionEngine):
        if path.lstrip(".") in patterns.STEP_VALUES[step.TypeId]:
            step.setExpression(path.lstrip("."), None)
    try:
        if objects is not None:
            pattern.Originals = objects
        configure()
        retry.run(pattern.Document, pattern)
    except HDError as exc:
        raise HDError("%s: %s" % (pattern.Label, exc.message),
                      exc.hint or "Check that every copy stays on the part and the direction is right")
    log("pattern %s changed" % pattern.Label)
    return step
