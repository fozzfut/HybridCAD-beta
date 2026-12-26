# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""A number that comes from a formula with the design's parameters: 'width / 2 + 3 mm', typed into a field of a panel."""
import math
import re

from hybriddesign import HDError
from hybriddesign.ops import params, sheet_params

SAME = 1e-9
_WORD = re.compile(r"(?<![\w.>])([^\W\d]\w*)(?![\w.(])")
_REFERENCE = re.compile(r"(?<![\w.])(?:<<([^<>]+)>>|([^\W\d]\w*))\.(\w+)")


class Driven(float):
    def __new__(cls, value, formula):
        self = float.__new__(cls, value)
        self.formula = formula
        return self

    def __reduce__(self):
        return Driven, (float(self), self.formula)

    def __neg__(self):
        inner = _bare(self.formula[1:]) if self.formula.startswith("-") and not _sum(self.formula[1:]) else None
        return Driven(-float(self), inner or "-%s" % _factor(self.formula))

    def __abs__(self):
        return self if float(self) >= 0 else -self

    def __round__(self, _digits=None):
        return self

    def __mul__(self, other):
        return _scaled(self, other)

    __rmul__ = __mul__

    def __truediv__(self, other):
        return _scaled(self, 1.0 / other) if other in (1, 2, -1, -2) else float(self) / other


def _sum(text):
    depth, before = 0, ""
    for sign in text:
        if sign in "+-" and not depth and before not in "" and before not in "*/^(,":
            return True
        depth += (sign == "(") - (sign == ")")
        before = sign if sign != " " else before
    return False


def _factor(text):
    return "(%s)" % text if _sum(text) or text.startswith("-") else text


def _bare(text):
    text = text.strip()
    if not (text.startswith("(") and text.endswith(")")):
        return text
    depth = 0
    for i, sign in enumerate(text):
        depth += (sign == "(") - (sign == ")")
        if not depth:
            return text[1:-1] if i == len(text) - 1 else text
    return text


def _scaled(value, by):
    if by == 1:
        return value
    if by < 0:
        return -_scaled(value, -by)
    if by not in (2, 0.5):
        return float(value) * by
    sign, back = (" * 2", " / 2") if by == 2 else (" / 2", " * 2")
    rest = value.formula[:-len(back)] if value.formula.endswith(back) else ""
    if rest and not _sum(rest):
        return Driven(float(value) * by, _bare(rest))
    return Driven(float(value) * by, _factor(value.formula) + sign)


def times(value, by):
    if by == 1 or not isinstance(value, Driven):
        return value if by == 1 else float(value) * by
    back = " / %d" % by
    rest = value.formula[:-len(back)] if value.formula.endswith(back) else ""
    return Driven(float(value) * by, _bare(rest) if rest and not _sum(rest) else "%s * %d" % (_factor(value.formula), by))


def part(value, by):
    if by == 1 or not isinstance(value, Driven):
        return value if by == 1 else float(value) / by
    back = " * %d" % by
    rest = value.formula[:-len(back)] if value.formula.endswith(back) else ""
    return Driven(float(value) / by, _bare(rest) if rest and not _sum(rest) else "%s / %d" % (_factor(value.formula), by))


def whole(value):
    return int(math.floor(float(value) + 0.5))


def _known(doc):
    out, vs = sheet_params.names(doc), params.find(doc)
    out.update((name, "%s.%s" % (vs.Name, name)) for name, _value, _unit in params.listing(doc))
    return out


def _holder(doc, label, name):
    held = [params.find(doc)] + sheet_params.sheets(doc)
    return next((o for o in held if o is not None and (o.Label == label if label else name in (o.Name, o.Label))), None)


def bare(doc, text):
    known = _known(doc) if _REFERENCE.search(text) else {}

    def word(m):
        holder = _holder(doc, m.group(1), m.group(2))
        written = known.get(m.group(3)) if holder is not None else None
        ours = written in ("%s.%s" % (holder.Name, m.group(3)), "<<%s>>.%s" % (holder.Label, m.group(3))) if written else False
        return m.group(3) if ours else m.group(0)
    return _REFERENCE.sub(word, text)


def names_in(doc, text):
    known = _known(doc)
    return ([word for word in _WORD.findall(text) if word in known]
            + [m.group(0) for m in _REFERENCE.finditer(text) if _holder(doc, m.group(1), m.group(2)) is not None])


def read(doc, text, unit="mm"):
    known, holder = _known(doc), params.find(doc) or next(iter(sheet_params.sheets(doc)), None)
    if holder is None:
        raise HDError("%s is not understood: the design has no parameters" % text.strip())
    spelled, value = params._read(holder, text.strip(), unit, lambda formula: _written(known, formula))
    return Driven(value, spelled)


def _written(known, formula):
    return _WORD.sub(lambda m: known.get(m.group(1), m.group(1)), formula)


def expression(doc, formula):
    return _written(_known(doc), formula)


def of(feature, prop):
    text = next((text for path, text in feature.ExpressionEngine if path.lstrip(".") == prop), None)
    return text if text is None else bare(feature.Document, text)


def _value(feature, prop):
    value = feature
    for step in prop.split("."):
        value = getattr(value, step)
    return float(getattr(value, "Value", value))


def now(feature, prop):
    formula = of(feature, prop)
    return _value(feature, prop) if formula is None else Driven(_value(feature, prop), formula)


def drive(feature, prop, value):
    here = of(feature, prop)
    if not isinstance(value, Driven):
        if here is not None:
            feature.setExpression(prop, None)
        return True
    got = _value(feature, prop)
    if isinstance(getattr(feature, prop, None), int):
        value = Driven(whole(value), value.formula)
    fits = next((v for v in (value, -value, value * 2, -(value * 2), value / 2, -(value / 2)) if abs(v - got) < 1e-7), None)
    if fits is None:
        return False
    if here != fits.formula:
        settled = "Touched" not in feature.State
        try:
            feature.setExpression(prop, expression(feature.Document, fits.formula))
        except Exception as exc:
            raise HDError("%s cannot follow %s: %s" % (feature.Label, value.formula, str(exc).split("\n")[0]))
        if settled:
            feature.purgeTouched()
    return True
