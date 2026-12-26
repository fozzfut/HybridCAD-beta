# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Retry policy for kernel failures (the 'protective layer in front of OCCT')."""
import FreeCAD as App

from hybriddesign import HDError, log, warn
from hybriddesign.ops import geometry


class Attempt:
    def __init__(self, label, apply, undo):
        self.label = label
        self.apply = apply
        self.undo = undo


def feature_ok(feature):
    state = list(getattr(feature, "State", []))
    if "Invalid" in state or "Error" in state:
        return False
    if "Touched" in state:
        from hybriddesign.ops import broken
        if broken.upstream_broken(feature):
            return False
    shape = getattr(feature, "Shape", None)
    if shape is None or shape.isNull():
        return False
    try:
        if not shape.isValid():
            return False
    except Exception:
        return False
    if feature.TypeId.startswith("PartDesign::"):
        if not shape.Solids:
            return False
        try:
            body = feature.getParentGeoFeatureGroup()
            if body is not None and body.TypeId == "PartDesign::Body" and body.Tip is feature:
                bshape = body.Shape
                if bshape.isNull():
                    return False

                if not _same_topology(bshape, shape, body) and not bshape.isValid():
                    return False
        except Exception:
            return False
    return True


def _same_topology(bshape, shape, body):
    try:
        if "Touched" in (body.State or []) or "Invalid" in (body.State or []):
            return False
        if bshape.isPartner(shape):
            return True
        return all(bshape.countElement(kind) == shape.countElement(kind) for kind in ("Face", "Edge", "Vertex"))
    except Exception:
        return False


def _set_prop(feature, name, value):
    setattr(feature, name, value)


def attempt_refine(feature):
    if not hasattr(feature, "Refine"):
        return None
    old = feature.Refine
    if old:
        return None

    return Attempt("enable Refine", lambda f: _set_prop(f, "Refine", True), lambda f: _set_prop(f, "Refine", old))


def attempt_reduce(feature, prop, factor):
    if not hasattr(feature, prop):
        return None
    old = getattr(feature, prop)
    old_value = old.Value if hasattr(old, "Value") else float(old)

    def apply(f):
        setattr(f, prop, old_value * factor)

    def undo(f):
        setattr(f, prop, old_value)

    return Attempt("reduce %s to %.3g" % (prop, old_value * factor), apply, undo)


def attempts_for(feature):
    t = feature.TypeId
    out = []
    if t in ("PartDesign::Fillet", "PartDesign::Chamfer"):
        prop = "Radius" if t.endswith("Fillet") else "Size"
        for factor in (0.9, 0.8, 0.7):
            out.append(attempt_reduce(feature, prop, factor))
        out.append(attempt_refine(feature))
    elif t in ("PartDesign::Pad", "PartDesign::Pocket", "PartDesign::Boolean", "PartDesign::Revolution",
               "PartDesign::Groove", "PartDesign::Hole"):
        out.append(attempt_refine(feature))
    return [a for a in out if a is not None]


def _refine_trap(feature):
    try:
        if not getattr(feature, "Refine", False):
            return False
        from hybriddesign.ops import heal
        return bool(heal.refine_trap_faces(feature.Shape))
    except Exception:
        return False


_TOLD = set()


def _announce_untrap(feature):
    from hybriddesign.ops import context
    body = context.body_of(feature)
    key = (feature.Document.Name, body.Name if body is not None else feature.Name)
    text = ("Refine turned off on %s: refining merged faces into one wider than a full turn, which FreeCAD's kernel "
            "cuts wrong in every later operation" % feature.Label)
    if key in _TOLD:
        log(text)
        return
    _TOLD.add(key)
    if body is not None:
        text += " (the next features of %s get the same without another warning)" % body.Label
    warn(text)


def _untrap_refine(doc, feature, recompute=None):
    if not _refine_trap(feature):
        return False
    from hybriddesign.ops import heal
    recompute = recompute or doc.recompute
    before = len(heal.refine_trap_faces(feature.Shape))
    feature.Refine = False
    recompute()
    if feature_ok(feature) and len(heal.refine_trap_faces(feature.Shape)) < before:
        _announce_untrap(feature)
        return True
    feature.Refine = True
    recompute()
    return False


def run(doc, feature, attempts=None, objects=None):
    from hybriddesign.ops import progress
    return progress.run_steps(run_steps(doc, feature, attempts, objects))


def run_steps(doc, feature, attempts=None, objects=None):
    from hybriddesign.ops import progress

    def recompute():
        if callable(objects):
            objects()
        elif objects:
            doc.recompute(list(objects))
        else:
            doc.recompute()
    recompute()
    yield progress.Pause("recomputed")
    if feature_ok(feature):
        yield progress.Pause("validated")
        _untrap_refine(doc, feature, objects if callable(objects) else None)
        return ""

    from hybriddesign.ops import broken
    blocked = broken.blocked(feature)
    if blocked is not None:
        raise HDError(*blocked)
    tried = []
    for attempt in (attempts if attempts is not None else attempts_for(feature)):
        try:
            attempt.apply(feature)
            recompute()
        except Exception as exc:
            log("retry %s raised %s" % (attempt.label, exc))
        if feature_ok(feature) and not (attempt.label == "enable Refine" and _refine_trap(feature)):
            log("[retry] %s fixed by: %s" % (feature.Label, attempt.label))
            return attempt.label
        tried.append(attempt.label)
        try:
            attempt.undo(feature)
        except Exception:
            pass
    recompute()
    state = ", ".join(getattr(feature, "State", [])) or "unknown"
    what = "; ".join(tried) if tried else "nothing applicable"
    raise HDError(
        "%s failed in the geometry kernel (state: %s)" % (feature.Label, state),
        "Tried: %s. Check the sketch for gaps or self-intersections, or reduce radii." % what,
    )


def check_single_solid(feature, separates=False):
    shape = getattr(feature, "Shape", None)
    if shape is None or shape.isNull():
        return
    count = geometry.solid_count(shape)
    if count > 1 and separates:
        from hybriddesign.ops import context
        body = context.body_of(feature)
        text = "%s leaves %s in %d pieces: each piece becomes a body of its own" % (
            feature.Label, body.Label if body is not None else "the body", count)
        try:
            App.Console.PrintMessage("[HD] %s\n" % text)
        except Exception:
            print("[HD] %s" % text)
    elif count > 1:
        warn("%s produced %d separate solids; the body keeps all of them "
             "(Extrude > New Body makes them separate bodies)" % (feature.Label, count))
