# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""HD Shell: a hollow body (no face removed), or an open shell; inside, outside or both; Sharp or Rounded."""
import contextlib
import time

import FreeCAD as App
import Part

from hybriddesign import HDError
from hybriddesign.ops import broken, new_base, prepared_result, refusal, shell_corners, shell_slabs, solids

FEATURE_TYPE = "PartDesign::FeaturePython"
BODY_TYPE = "PartDesign::Body"
KIND = "HDShell"
CORNERS = ["Sharp", "Rounded"]
JOIN = {"Sharp": 2, "Rounded": 0}
TOLERANCE = 1e-7


SEARCH_BUDGET_S = 1.0
CLOSER_S = 0.5
SEARCH_RESOLUTION = 0.01


ADVICE_S = 3.0
advice_elsewhere = None
LATE = "late"
DIED = "died"
BUSY = "busy"


WAYS_S = 20.0
SLABS_S = 10.0
try_elsewhere = None
_asking = {"plain": False}
_advice_until = [None]


@contextlib.contextmanager
def _plain_call_too():
    was, _asking["plain"] = _asking["plain"], True
    try:
        yield
    finally:
        _asking["plain"] = was


class ShellRefused(ValueError):
    pass


def is_hd_shell(obj):
    try:
        return obj is not None and obj.TypeId == FEATURE_TYPE and getattr(obj, "HDKind", "") == KIND
    except Exception:
        return False


def _mm(value):
    return "%g" % round(float(value), 6)


def _volume_tol(base):
    return 1e-6 + 1e-9 * abs(base.Volume)


def _good(shape):
    try:
        return shape is not None and not shape.isNull() and bool(shape.Solids) and shape.isValid()
    except Exception:
        return False


KERNEL = "kernel"
NO_ANSWER = "no answer"
WAITING = "waiting", "the computer is busy and no worker process was free to try it - press OK again"
NO_WORKER = "waiting", ("no helper process could be started to try it in, and in this window it might never end - restart "
                        "HybridCAD (the Report view's log says why)")
CHECK = "HD"


def _what(exc):
    text = str(exc).strip()
    return text.splitlines()[0][:100] if text else type(exc).__name__


def why_not(base, faces, value, join, way):
    elements = [base.Faces[i - 1] for i in faces]
    return (_checked_thickness(base, elements, value, join, way) if elements else _checked_offset(base, value, join, way))[1]


def _late():
    return KERNEL, "%s in %g s" % (NO_ANSWER, WAYS_S if _advice_until[0] is None else ADVICE_S)


def _tried(base, faces, value, join, way, until):
    left = until - time.perf_counter()
    died = KERNEL, "%s: the process it was tried in ended" % NO_ANSWER
    if left <= 0:
        return _late()
    indices = [i for i, face in enumerate(base.Faces, 1) if any(face.isSame(other) for other in faces)]
    why = try_elsewhere(base, {"faces": indices, "value": value, "join": join, "way": way}, left)
    if why == BUSY:
        return WAITING if _asking["plain"] else None
    if why is False:
        return NO_WORKER if _asking["plain"] and _uncertain(base) else None
    return {LATE: _late(), DIED: died}[why] if isinstance(why, str) else tuple(why) if why else None


def _uncertain(base):
    return any(f.Surface.TypeId not in ("Part::GeomPlane", "Part::GeomCylinder") for f in base.Faces)


def _unanswered(why):
    return why in (WAITING, NO_WORKER) or why[1].startswith(NO_ANSWER)


AS_ASKED, SHARPENED = range(2)

JOINED = "joined"

BY_SLABS = "slabs"


def _either_way(base, faces, value, join, make, take_over, finish, wrong, only=None):
    sharp, used_up = join == JOIN["Sharp"], bool(shell_corners.vanishing(base, faces, value))
    half = shell_corners.half_used(base, faces, value) if value < 0 else []
    ways = [((), SHARPENED)] if sharp and used_up else [(None, AS_ASKED)]
    if sharp:
        ways.append((None, SHARPENED))
    elif used_up:
        ways.append(((), AS_ASKED))
    if half:
        ways.append((half, SHARPENED if sharp else AS_ASKED))
    if sharp and (used_up or half):
        quick = not half and shell_corners.by_intersection_first(base, faces, value)
        ways.insert(0 if quick else len(ways), (half, AS_ASKED))
    if not used_up and not half:
        ways += [(JOINED, AS_ASKED), (JOINED, SHARPENED)][:2 if sharp else 1]
    ways.append((None, BY_SLABS))
    parts, pieces = {}, []

    def in_pieces():
        if not pieces:
            pieces.append(shell_corners.cut_edges(base))
        return pieces[0]

    def without(less):
        key = less if less is JOINED else bool(less)
        if key not in parts:
            try:
                parts[key] = shell_corners.joined(base, faces) + ([],) if key is JOINED \
                    else shell_corners.without(base, faces, value, less)
            except Exception as exc:
                parts[key] = exc
        if isinstance(parts[key], Exception):
            raise parts[key]
        return parts[key]

    def wall(less, how, in_time):
        if how == BY_SLABS:
            return finish(shell_slabs.whole(base, faces, value, sharp, in_time))
        part, open_at, ends = (base, faces, []) if less is None else without(less)
        with_join = JOIN["Rounded"] if how == SHARPENED else join
        not_asked = with_join == JOIN["Sharp"] and shell_corners.not_by_intersection(part, open_at, value, part is not base)
        if not_asked:
            raise ValueError(not_asked)
        made = make(part, open_at, with_join)
        if how == SHARPENED:
            made = shell_corners.sharpen(part, made, open_at, value)
        return made if part is base or not _good(made) else take_over(part, made, ends)
    first, until = None, _advice_until[0] or time.perf_counter() + WAYS_S
    for number, way in enumerate(ways):
        if only is not None and number != only:
            continue
        if way[0] is JOINED and only is None and not in_pieces():
            continue
        why, end = None, until
        if way[1] == BY_SLABS and _advice_until[0] is None:
            end = max(until, time.perf_counter() + SLABS_S)

        def in_time():
            if only is None and try_elsewhere is None and time.perf_counter() > end:
                raise ValueError(_late()[1])
        if try_elsewhere is not None and (way != (None, AS_ASKED) or _asking["plain"] or _uncertain(base)):
            why = _tried(base, faces, value, join, number, end)
        if why is None:
            try:
                if first is not None:
                    in_time()
                result = wall(*way, in_time)
                why = wrong(result) if _good(result) else (KERNEL, "no valid solid")
            except Exception as exc:
                why = KERNEL, _what(exc)
            if why is None:
                return result, None
        if first is None or _unanswered(why) and not _unanswered(first):
            first = why
    return None, first


def _checked_thickness(base, faces, value, join, only=None):
    def finish(whole):
        return whole.cut(base) if value > 0 else base.cut(whole)

    def take_over(part, wall, ends):
        return finish(shell_corners.run_on(part.fuse(wall) if value > 0 else part.cut(wall), ends, value))
    return _either_way(base, faces, value, join,
                       lambda part, open_at, how: part.makeThickness(open_at, value, TOLERANCE, False, False, 0, how), take_over, finish,
                       lambda result: _wrong_wall(base, result, value) or _not_so_thick(base, faces, result, value, join), only)


def _not_so_thick(base, faces, result, value, join):
    try:
        what = shell_corners.wrong_thickness(base, faces, result, value, join == JOIN["Sharp"])
    except Exception as exc:
        what = "the check failed: %s" % _what(exc)
    return (CHECK, what) if what else None


def _wrong_wall(base, result, value):
    tol = _volume_tol(base)
    try:
        if value < 0:
            if result.cut(base).Volume > tol:
                return CHECK, "the wall reaches outside the part"
            if result.Volume >= base.Volume - tol:
                return CHECK, "the wall removes nothing"
        elif result.common(base).Volume > tol:
            return CHECK, "the wall reaches into the part"
    except Exception as exc:
        return CHECK, "the check failed: %s" % _what(exc)
    return None


def _thickness(base, faces, value, join):
    return _checked_thickness(base, faces, value, join)[0]


def _checked_offset(base, value, join, only=None):
    return _either_way(base, [], value, join, lambda part, _open_at, how: part.makeOffsetShape(value, TOLERANCE, join=how),
                       lambda _part, result, ends: shell_corners.run_on(result, ends, value), lambda whole: whole,
                       lambda result: _wrong_offset(base, result, value) or _not_so_thick(base, [], result, value, join), only)


def _wrong_offset(base, result, value):
    tol = _volume_tol(base)
    try:
        if value < 0:
            if result.Volume <= tol:
                return CHECK, "nothing is left inside"
            if result.cut(base).Volume > tol:
                return CHECK, "the offset reaches outside the part"
        elif result.Volume <= base.Volume + tol:
            return CHECK, "the offset grows nothing"
    except Exception as exc:
        return CHECK, "the check failed: %s" % _what(exc)
    return None


def _offset(base, value, join):
    return _checked_offset(base, value, join)[0]


def _search(attempt, below):
    started = time.perf_counter()
    low, high = 0.0, float(below)
    tries = []
    while high - low > SEARCH_RESOLUTION and time.perf_counter() - started < (min(CLOSER_S, SEARCH_BUDGET_S) if low
                                                                              else SEARCH_BUDGET_S):
        middle = (low + high) / 2.0
        shape, why = attempt(middle)
        tries.append((middle, why))
        if shape is None:
            high = middle
        else:
            low = middle
    finished = high - low <= SEARCH_RESOLUTION
    if low <= 0:
        return None, finished, tries
    grid = int(low / SEARCH_RESOLUTION + 1e-9) * SEARCH_RESOLUTION
    return (grid if grid > 0 else low), finished, tries


def _reasons(whys):
    def texts(who):
        seen = []
        for w, what in whys:
            if w == who and what not in seen:
                seen.append(what)
        return "; ".join(seen[:2]) + ("; ..." if len(seen) > 2 else "")
    kernel = sum(1 for w, _ in whys if w == KERNEL)
    check = len(whys) - kernel
    if not check:
        return "the OCCT offset refused every one (%s)" % texts(KERNEL)
    if not kernel:
        return "HD's checks refused every result the OCCT offset gave (%s)" % texts(CHECK)
    return "the OCCT offset refused %d (%s) and HD's checks refused the result of %d (%s)" % (
        kernel, texts(KERNEL), check, texts(CHECK))


def _why_text(why):
    who, what = why
    if why in (WAITING, NO_WORKER):
        return what
    if what.startswith(NO_ANSWER):
        return "the OCCT offset gave " + what
    return ("the OCCT offset refused it: %s" % what) if who == KERNEL else ("HD's check refused it: %s" % what)


def _rounded_note(corners, attempt_rounded):
    if corners != "Sharp" or attempt_rounded is None:
        return ""
    try:
        shape, _why = attempt_rounded()
    except Exception:
        return ""
    return "; with Shell Type Rounded it builds" if shape is not None else ""


def advise(base, faces, side, value, corners):
    sign = -1.0 if side == "inside" else 1.0
    elements = [base.Faces[i - 1] for i in faces]

    def attempt(t, join=JOIN[corners]):
        return _checked_thickness(base, elements, sign * t, join) if elements else _checked_offset(base, sign * t, join)
    _advice_until[0] = time.perf_counter() + ADVICE_S
    try:
        limit, finished, tries = _search(attempt, value)

        rounded_too = side != "inside" or limit is None or limit < value / 4.0
        rounded_too = rounded_too and time.perf_counter() < _advice_until[0]
        note = _rounded_note(corners, lambda: attempt(value, JOIN["Rounded"])) if rounded_too else ""
    finally:
        _advice_until[0] = None
    return {"limit": limit, "finished": finished, "tries": [[t, why] for t, why in tries], "note": note}


def _refusal(base, faces, side, value, corners, label, first):
    if first in (WAITING, NO_WORKER):
        return "an %s wall of %s mm was not built in %s: %s" % (side, _mm(value), label, _why_text(first))
    half = shell_corners.half_used(base, [base.Faces[i - 1] for i in faces], -value) if side == "inside" else []
    tapered = "; it uses up a tapered rounding on a part of its length, the radius goes from %.2f to %.2f mm" % half[0][1:] if half else ""
    advice = None
    if advice_elsewhere is not None:
        advice = advice_elsewhere(base, {"faces": list(faces), "side": side, "value": float(value), "corners": corners})
    if advice in (LATE, DIED):
        return "an %s wall of %s mm was not built in %s: %s; a thinner one was looked for, with no answer%s%s" % (
            side, _mm(value), label, _why_text(first), " in %g s" % ADVICE_S if advice == LATE else "", tapered)
    if advice is None:
        advice = advise(base, faces, side, value, corners)
    return _too_thick_text(side, value, label, first, advice["limit"], advice["finished"],
                           advice["tries"]) + tapered + advice["note"]


def _too_thick(side, value, label, first, attempt):
    return _too_thick_text(side, value, label, first, *_search(attempt, value))


def _too_thick_text(side, value, label, first, limit, finished, tries):
    where = "inside" if side == "inside" else "around"
    if limit is not None:
        if side != "inside":
            return "an %s wall of %s mm was not built around %s (%s) - a thinner wall builds (%s mm)" % (
                side, _mm(value), label, _why_text(first), _mm(limit))
        return "an %s wall of %s mm does not fit %s %s - use a thinner wall (%s mm builds)" % (
            side, _mm(value), where, label, _mm(limit))
    if not tries:
        who, what = first
        refused = ("the OCCT offset refused it (%s)" % what if who == KERNEL
                   else "HD's check refused the result the OCCT offset gave (%s)" % what)
        stop = ("the search stops at %s mm" % _mm(SEARCH_RESOLUTION) if finished
                else "the search budget of %s s ran out first" % SEARCH_BUDGET_S)
        return "an %s wall of %s mm was not built in %s: %s; nothing thinner was tried (%s)" % (
            side, _mm(value), label, refused, stop)
    whys = [first] + [why for _, why in tries]
    thinnest = "%g" % round(min(t for t, _ in tries), 4)
    if finished:
        return "no %s wall was built in %s: %s mm and %d thinner ones were tried (halving, down to %s mm), and %s" % (
            side, label, _mm(value), len(tries), thinnest, _reasons(whys))
    return ("an %s wall of %s mm was not built in %s, and no thinner wall that builds was found within %s s "
            "(%d tried, down to %s mm); of all %d, %s" % (side, _mm(value), label, SEARCH_BUDGET_S, len(tries),
                                                         thinnest, len(whys), _reasons(whys)))


def _lasting(shape):
    try:
        again = Part.Shape()
        again.importBrepFromString(shape.exportBrepToString())
        if again.isValid():
            return shape
        sound = shape.copy()
        sound.fix(1e-7, 1e-7, 1e-3)
        if _good(sound) and len(sound.Faces) == len(shape.Faces) and len(sound.Solids) == len(shape.Solids) \
                and abs(sound.Volume - shape.Volume) <= _volume_tol(shape):
            return sound
    except Exception as exc:
        App.Console.PrintLog("[HD] shell: its tolerances were not looked at (%s)\n" % _what(exc))
    return shape


def build(base, faces=(), inside=1.0, outside=0.0, corners="Sharp", label="the body"):
    inside = float(inside)
    outside = float(outside)
    if inside < 0 or outside < 0:
        raise ShellRefused("a shell thickness cannot be negative (inside %s mm, outside %s mm)"
                           % (_mm(inside), _mm(outside)))
    if inside <= 0 and outside <= 0:
        raise ShellRefused("give the shell a thickness: inside and outside are both 0 mm")
    if corners not in JOIN:
        raise ShellRefused("the corners are Sharp or Rounded, not %r" % (corners,))
    if base is None or base.isNull() or not base.Solids:
        raise ShellRefused("%s has no solid to shell" % label)
    join = JOIN[corners]
    names = [str(n) for n in faces or []]
    if names:
        count = len(base.Faces)
        elements, indices = [], []
        for name in names:
            try:
                index = int(name[4:]) if name.startswith("Face") else 0
            except ValueError:
                index = 0
            if index < 1 or index > count:
                raise ShellRefused("%s is not a face of %s (it has %d faces)" % (name, label, count))
            elements.append(base.Faces[index - 1])
            indices.append(index)
        parts = []
        if inside > 0:
            wall, why = _checked_thickness(base, elements, -inside, join)
            if wall is None:
                raise ShellRefused(_refusal(base, indices, "inside", inside, corners, label, why))
            parts.append(wall)
        if outside > 0:
            wall, why = _checked_thickness(base, elements, outside, join)
            if wall is None:
                raise ShellRefused(_refusal(base, indices, "outside", outside, corners,
                                            "%s with %s removed" % (label, ", ".join(names)), why))
            parts.append(wall)
        result = parts[0] if len(parts) == 1 else parts[0].fuse(parts[1]).removeSplitter()
    else:
        inner = base
        if inside > 0:
            inner, why = _checked_offset(base, -inside, join)
            if inner is None:
                raise ShellRefused(_refusal(base, [], "inside", inside, corners, label, why))
        outer = base
        if outside > 0:
            outer, why = _checked_offset(base, outside, join)
            if outer is None:
                raise ShellRefused(_refusal(base, [], "outside", outside, corners, label, why))
        result = outer.cut(inner)
    if not _good(result):
        raise ShellRefused("the shell of %s is not a valid solid" % label)
    result = _lasting(result)
    if len(result.Solids) > 1:
        return Part.makeCompound(result.Solids)
    return result.Solids[0] if result.ShapeType != "Solid" else result


def error(obj):
    try:
        if "Invalid" in obj.State or "Error" in obj.State:
            return obj.getStatusString()
    except Exception:
        pass
    return ""


def follow_faces(old_base, new_base, names):
    try:
        source, target = old_base.Shape, new_base.Shape
    except Exception:
        return list(names)
    if source.isNull() or target.isNull():
        return list(names)
    from hybriddesign.ops import offset_face
    out = []
    for name in names:
        moved = None
        try:
            moved = offset_face.matching_face(target, source.getElement(str(name)))
        except Exception:
            moved = None
        if moved is None:
            App.Console.PrintLog("[HD] shell: %s of %s has no twin on %s\n"
                                 % (name, old_base.Label, new_base.Label))
            out.append(str(name) if str(name).startswith("?") else "?" + str(name))
        else:
            out.append(moved)
    return out


def face_names(obj):
    try:
        link = obj.Faces
    except Exception:
        return []
    if not link or link[0] is None:
        return []
    return [str(n) for n in link[1] if str(n)]


def _build_key(names, inside, outside, corners):
    return tuple(names), float(inside), float(outside), corners


class HDShell:
    def __init__(self, obj):
        self.ensure_properties(obj)
        obj.Proxy = self

    @staticmethod
    def ensure_properties(obj):
        have = obj.PropertiesList
        if "Faces" not in have:
            obj.addProperty("App::PropertyLinkSub", "Faces", "Shell",
                            "Faces removed to open the shell; none makes a closed hollow body")
        if "Inside" not in have:
            obj.addProperty("App::PropertyLength", "Inside", "Shell", "Wall thickness inside the surface")
        if "Outside" not in have:
            obj.addProperty("App::PropertyLength", "Outside", "Shell", "Wall thickness outside the surface")
        if "Corners" not in have:
            obj.addProperty("App::PropertyEnumeration", "Corners", "Shell",
                            "Outer corners: Sharp (Fusion's default) or Rounded")
            obj.Corners = CORNERS
            obj.Corners = "Sharp"
        if "HDKind" not in have:
            obj.addProperty("App::PropertyString", "HDKind", "Shell", "Marks a HybridDesign shell")
        if obj.HDKind != KIND:
            obj.HDKind = KIND
        if "ReadOnly" not in obj.getEditorMode("HDKind"):
            obj.setEditorMode("HDKind", 1)

    def onDocumentRestored(self, obj):
        prepared_result.clear(self)
        self.ensure_properties(obj)
        _attach_view(obj, later=True)

    def onChanged(self, obj, prop):
        if prop == "BaseFeature":
            new_base.base_changed(obj)

    @refusal.one_line(ShellRefused)
    def execute(self, obj):
        base = obj.BaseFeature
        try:
            if base is None:
                raise ShellRefused("there is no base feature to shell")
            new_base.bring(obj)
            source, names = base.Shape, face_names(obj)
            inside, outside, corners = obj.Inside.Value, obj.Outside.Value, obj.Corners
            result = prepared_result.take(self, source, _build_key(names, inside, outside, corners))
            if result is None:
                result = build(source, names, inside, outside, corners, base.Label)
            obj.Shape = result
        except ShellRefused:
            keep_visible(obj)
            raise

    def dumps(self):
        return None

    def loads(self, state):
        prepared_result.clear(self)
        return None


def keep_visible(obj):
    try:
        if obj.Shape.isNull() and obj.BaseFeature is not None and not obj.BaseFeature.Shape.isNull():
            obj.Shape = obj.BaseFeature.Shape.copy()
            return True
    except Exception:
        pass
    return False


def _attach_view(obj, later=False):
    if not App.GuiUp:
        return False
    try:
        import importlib
        view = importlib.import_module("hybriddesign.gui.modify_view")
        return view.attach_later(obj) if later else view.attach(obj)
    except Exception as exc:
        App.Console.PrintLog("[HD] shell view provider not attached: %s\n" % exc)
        return False


def _sentence(text):
    return text[:1].upper() + text[1:] if text else text


def _require_body(body):
    if body is None or getattr(body, "TypeId", "") != BODY_TYPE:
        raise HDError("Shell needs a PartDesign Body", "Pick faces of a body, or the body itself")
    tip = body.Tip
    if tip is None or tip.Shape.isNull() or not tip.Shape.Solids:
        raise HDError("%s has nothing to shell yet" % body.Label, "Make a solid first")
    return tip


def create(body, faces=(), inside=1.0, outside=0.0, corners="Sharp", name="Shell"):
    tip = _require_body(body)
    broken.require(body, "Shell")
    names = [str(f) for f in faces or []]
    try:
        source = tip.Shape
        with _plain_call_too():
            result = build(source, names, inside, outside, corners, tip.Label)
        prepared = prepared_result.PreparedResult(source, _build_key(names, inside, outside, corners), result)
    except ShellRefused as exc:
        raise HDError(_sentence(str(exc)))
    feature = body.newObject(FEATURE_TYPE, name)
    HDShell(feature)
    feature.Faces = (tip, names) if names else None
    feature.Inside = float(inside)
    feature.Outside = float(outside)
    feature.Corners = corners
    _attach_view(feature)
    for obj, shown in ((tip, False), (feature, True)):
        try:
            obj.Visibility = shown
        except Exception:
            pass
    with prepared_result.during_recompute(feature.Proxy, prepared):
        body.Document.recompute()
    if len(solids.solids_of(feature.Shape)) > 1:
        solids.separate_solids(body, previous=source, inside=float(outside) <= 0)
    return feature


def update(feature, faces=None, inside=None, outside=None, corners=None):
    if not is_hd_shell(feature):
        raise HDError("%s is not a HybridDesign shell" % getattr(feature, "Label", feature))
    base = feature.BaseFeature
    if base is None or base.Shape.isNull():
        raise HDError("%s has no base feature to shell" % feature.Label)
    names = face_names(feature) if faces is None else [str(f) for f in faces]
    inside = feature.Inside.Value if inside is None else float(inside)
    outside = feature.Outside.Value if outside is None else float(outside)
    corners = feature.Corners if corners is None else corners
    try:
        source = base.Shape
        with _plain_call_too():
            result = build(source, names, inside, outside, corners, base.Label)
        prepared = prepared_result.PreparedResult(source, _build_key(names, inside, outside, corners), result)
    except ShellRefused as exc:
        raise HDError(_sentence(str(exc)))
    loose = solids.loose_pieces(feature)
    feature.Faces = (base, names) if names else None
    feature.Inside = inside
    feature.Outside = outside
    feature.Corners = corners
    with prepared_result.during_recompute(feature.Proxy, prepared):
        feature.Document.recompute()
    solids.settle(feature, loose)
    return feature
