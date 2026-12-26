# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Change Parameters, on top of App::VarSet (the one labelled Parameters at the root of the document)."""
import itertools
import re

from hybriddesign import HDError, log

LABEL = "Parameters"
GROUP = "Parameters"
MARK_PROP = "HD_Parameters"
UNIT_TYPES = {"mm": "App::PropertyDistance", "deg": "App::PropertyAngle", "": "App::PropertyFloat"}
TYPE_UNITS = {v: k for k, v in UNIT_TYPES.items()}
TYPE_UNITS["App::PropertyLength"] = "mm"
DIMENSIONS = {"mm": "Length", "deg": "Angle", "": None}
_NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w.,]|\s*[^\W\d_])")
_PLAIN = re.compile(r"\s*[-+]?\s*\d+(?:[.,]\d+)?\s*(?:[^\W\d_]+)?\s*$")

ANGLE_TYPES = ("App::PropertyAngle",)
PLAIN_TYPES = ("App::PropertyFloat", "App::PropertyFloatConstraint", "App::PropertyInteger",
               "App::PropertyIntegerConstraint", "App::PropertyPrecision")


def find(doc):
    sets = [o for o in doc.Objects if o.TypeId == "App::VarSet"]
    for o in sets:
        if o.Label == LABEL:
            return o
    for o in sets:
        if getattr(o, MARK_PROP, False):
            return o
    for o in sets:
        if o.Name == LABEL:
            return o
    return sets[0] if len(sets) == 1 else None


def ensure(doc):
    vs = find(doc)
    if vs is None:
        vs = doc.addObject("App::VarSet", LABEL)
        vs.Label = LABEL
        log("created %s (%s) in %s" % (vs.Label, vs.Name, doc.Name))
    if MARK_PROP not in vs.PropertiesList:
        vs.addProperty("App::PropertyBool", MARK_PROP, "HybridDesign", "Parameter set managed by HybridDesign")
        setattr(vs, MARK_PROP, True)
    return vs


def _check_name(name):
    if not isinstance(name, str) or not name.isidentifier():
        raise HDError("Parameter name must be an identifier (letters, digits, underscore): %r" % (name,),
                      "Use names like width or hole_d")


def _check_free(vs, name):
    try:
        vs.evalExpression("%s * 2" % name)
    except Exception as exc:
        if "not found" in str(exc):
            return
    raise HDError("%s is a unit or a constant in formulas, pick another name" % name)


def _is_param(vs, prop):
    return prop in vs.PropertiesList and vs.getGroupOfProperty(prop) == GROUP


def _unit_of(vs, prop):
    return TYPE_UNITS.get(vs.getTypeIdOfProperty(prop), "")


def add(doc, name, value, unit="mm", comment=""):
    _check_name(name)
    ptype = UNIT_TYPES.get(unit)
    if ptype is None:
        raise HDError("Unit must be 'mm', 'deg' or '' (unitless), not %r" % (unit,))
    vs = ensure(doc)
    if name in vs.PropertiesList:
        if not _is_param(vs, name):
            raise HDError("%s is a built-in property of the parameter set, pick another name" % name)
        if _unit_of(vs, name) != unit:
            raise HDError("Parameter %s already exists with unit %r" % (name, _unit_of(vs, name)),
                          "Remove it first or use the existing unit")
    else:
        _check_free(vs, name)
        vs.addProperty(ptype, name, GROUP, comment)
    try:
        setattr(vs, name, float(value))
    except Exception as exc:
        raise HDError("Cannot set parameter %s to %r: %s" % (name, value, exc))
    doc.recompute()
    return name


def get(doc, name):
    vs = find(doc)
    if vs is None or not _is_param(vs, name):
        raise HDError("Unknown parameter %s" % name, "Add it with Change Parameters first")
    v = getattr(vs, name)
    return float(v.Value) if hasattr(v, "Value") else float(v)


def remove(doc, name):
    vs = _set_with(doc, name)
    used = uses(doc, name)
    if used:
        raise HDError("%s is used by %s" % (name, ", ".join(used[:4]) + (" and %d more" % (len(used) - 4)
                                                                         if len(used) > 4 else "")),
                      "Give them another value first")
    vs.setExpression(name, None)
    vs.removeProperty(name)
    doc.recompute()


def _set_with(doc, name):
    vs = find(doc)
    if vs is None or not _is_param(vs, name):
        raise HDError("Unknown parameter %s" % name)
    return vs


def rename(doc, name, new):
    vs = _set_with(doc, name)
    if new == name:
        return name
    _check_name(new)
    if new in vs.PropertiesList:
        raise HDError("There is a %s already" % new)
    _check_free(vs, new)
    vs.renameProperty(name, new)
    doc.recompute()
    return new


def free_name(doc):
    vs = find(doc)
    taken = vs.PropertiesList if vs is not None else ()
    return next("p%d" % i for i in itertools.count(1) if "p%d" % i not in taken)


def _spellings(text, unit):
    yield text
    spots = [m.end() for m in _NUMBER.finditer(text)] if unit else []
    for count in range(1, len(spots) + 1 if len(spots) <= 6 else 1):
        for chosen in itertools.combinations(spots, count):
            spelled = text
            for end in reversed(chosen):
                spelled = "%s %s%s" % (spelled[:end], unit, spelled[end:])
            yield spelled


def _read(vs, text, unit, written=None):
    why = None
    for spelled in _spellings(text, unit):
        try:
            got = vs.evalExpression(written(spelled) if written is not None else spelled)
            value = float(getattr(got, "Value", got))
        except Exception as exc:
            why = why or str(exc).split("\n")[0]
            continue
        dimension = getattr(getattr(got, "Unit", None), "Type", "") or None
        if dimension is None or dimension == DIMENSIONS[unit]:
            return spelled, value
        why = why or "it is no %s" % (DIMENSIONS[unit] or "plain number").lower()
    raise HDError("%s is not understood: %s" % (text, why), "Write a number, or a formula like width * 2 + 5")


def formula(doc, name):
    vs = _set_with(doc, name)
    for prop, expr in vs.ExpressionEngine:
        if prop.lstrip(".") == name:
            return expr
    unit = _unit_of(vs, name)
    return "%.10g%s" % (get(doc, name), " " + unit if unit else "")


def write(doc, name, text):
    vs = _set_with(doc, name)
    unit = _unit_of(vs, name)
    if not text.strip():
        raise HDError("%s needs a value" % name)
    spelled, value = _read(vs, text.strip(), unit)
    if value < 0 and vs.getTypeIdOfProperty(name) == "App::PropertyLength":
        raise HDError("%s cannot be negative" % name)
    try:
        vs.setExpression(name, None if _PLAIN.match(text) else spelled)
    except Exception as exc:
        raise HDError("%s cannot be %s: %s" % (name, text.strip(), str(exc).split("\n")[0]))
    if _PLAIN.match(text):
        setattr(vs, name, value)
    doc.recompute()
    return value


def comment(doc, name):
    return _set_with(doc, name).getDocumentationOfProperty(name)


def set_comment(doc, name, text):
    _set_with(doc, name).setDocumentationOfProperty(name, text)


def uses(doc, name):
    vs = _set_with(doc, name)
    bare = re.compile(r"(?<![\w.])%s(?!\w)" % re.escape(name))
    return (["%s.%s" % (o.Label, prop) for o, prop, _expr in bindings(doc, name)]
            + ["the parameter %s" % prop.lstrip(".") for prop, expr in vs.ExpressionEngine if bare.search(expr)])


def expression(doc, name):
    vs = ensure(doc)
    if not _is_param(vs, name):
        raise HDError("Unknown parameter %s" % name, "Add it with Change Parameters first")
    return "%s.%s" % (vs.Name, name)


def bind(feature, prop, name):
    doc = feature.Document
    expr = expression(doc, name)
    head = prop.split(".")[0]
    if head not in feature.PropertiesList:
        raise HDError("%s has no property %s" % (feature.Label, prop))
    unit = _unit_of(find(doc), name)
    ptype = feature.getTypeIdOfProperty(head) if "." not in prop else ""
    if ptype and ((unit == "deg" and ptype not in ANGLE_TYPES) or (unit == "mm" and ptype in ANGLE_TYPES)
                  or (unit and ptype in PLAIN_TYPES)):
        raise HDError("Parameter %s (%s) cannot drive %s.%s (%s)" % (name, unit or "unitless", feature.Label, prop,
                                                                     ptype.split("::")[-1]),
                      "Use a parameter with a matching unit")
    try:
        feature.setExpression(prop, expr)
    except Exception as exc:
        raise HDError("Cannot bind %s.%s to %s: %s" % (feature.Label, prop, expr, exc))
    doc.recompute()
    if "Invalid" in feature.State:
        feature.setExpression(prop, None)
        doc.recompute()
        raise HDError("%s rejects %s for %s" % (feature.Label, expr, prop),
                      "Check that the parameter unit matches the property")
    log("bind %s.%s = %s" % (feature.Label, prop, expr))
    return expr


def unbind(feature, prop):
    feature.setExpression(prop, None)
    feature.Document.recompute()


def bindings(doc, name=None):
    vs = find(doc)
    if vs is None:
        return []
    named = re.compile(r"(?<![\w.])(?:%s|<<%s>>)\.%s" % (re.escape(vs.Name), re.escape(vs.Label),
                                                        re.escape(name) + r"(?!\w)" if name else ""))
    return [(o, prop, expr) for o in doc.Objects if o is not vs for prop, expr in o.ExpressionEngine
            if named.search(expr)]


def listing(doc):
    vs = find(doc)
    if vs is None:
        return []
    out = []
    for p in vs.PropertiesList:
        if vs.getGroupOfProperty(p) != GROUP:
            continue
        v = getattr(vs, p)
        out.append((p, float(v.Value) if hasattr(v, "Value") else float(v), _unit_of(vs, p)))
    return out
