# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Tolerances and fits at the numbers of a sheet: what may be typed, how it is kept, what is printed of it."""
import functools
import re

from . import font

OPEN, CLOSE = "\ue003", "\ue004"
NUMBER = re.compile(r"\d+°(?:\d+′)?|\d+(?:,\d+)?")


RANGES = (3, 6, 10, 18, 30, 50, 80, 120, 180, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150)
NARROW = (3, 6, 10, 14, 18, 24, 30, 40, 50, 65, 80, 100, 120, 140, 160, 180, 200, 225, 250, 280, 315, 355, 400, 450, 500)

IT = {
    1: (0.8, 1, 1, 1.2, 1.5, 1.5, 2, 2.5, 3.5, 4.5, 6, 7, 8, 9, 10, 11, 13, 15, 18, 22, 26),
    2: (1.2, 1.5, 1.5, 2, 2.5, 2.5, 3, 4, 5, 7, 8, 9, 10, 11, 13, 15, 18, 21, 25, 30, 36),
    3: (2, 2.5, 2.5, 3, 4, 4, 5, 6, 8, 10, 12, 13, 15, 16, 18, 21, 24, 29, 35, 41, 50),
    4: (3, 4, 4, 5, 6, 7, 8, 10, 12, 14, 16, 18, 20, 22, 25, 28, 33, 39, 46, 55, 68),
    5: (4, 5, 6, 8, 9, 11, 13, 15, 18, 20, 23, 25, 27, 32, 36, 40, 47, 55, 65, 78, 96),
    6: (6, 8, 9, 11, 13, 16, 19, 22, 25, 29, 32, 36, 40, 44, 50, 56, 66, 78, 92, 110, 135),
    7: (10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63, 70, 80, 90, 105, 125, 150, 175, 210),
    8: (14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97, 110, 125, 140, 165, 195, 230, 280, 330),
    9: (25, 30, 36, 43, 52, 62, 74, 87, 100, 115, 130, 140, 155, 175, 200, 230, 260, 310, 370, 440, 540),
    10: (40, 48, 58, 70, 84, 100, 120, 140, 160, 185, 210, 230, 250, 280, 320, 360, 420, 500, 600, 700, 860),
    11: (60, 75, 90, 110, 130, 160, 190, 220, 250, 290, 320, 360, 400, 440, 500, 560, 660, 780, 920, 1100, 1350),
    12: (100, 120, 150, 180, 210, 250, 300, 350, 400, 460, 520, 570, 630, 700, 800, 900, 1050, 1250, 1500, 1750, 2100),
    13: (140, 180, 220, 270, 330, 390, 460, 540, 630, 720, 810, 890, 970, 1100, 1250, 1400, 1650, 1950, 2300, 2800, 3300),
    14: (250, 300, 360, 430, 520, 620, 740, 870, 1000, 1150, 1300, 1400, 1550, 1750, 2000, 2300, 2600, 3100, 3700, 4400, 5400),
    15: (400, 480, 580, 700, 840, 1000, 1200, 1400, 1600, 1850, 2100, 2300, 2500, 2800, 3200, 3600, 4200, 5000, 6000, 7000, 8600),
    16: (600, 750, 900, 1100, 1300, 1600, 1900, 2200, 2500, 2900, 3200, 3600, 4000, 4400, 5000, 5600, 6600, 7800, 9200, 11000, 13500),
    17: (1000, 1200, 1500, 1800, 2100, 2500, 3000, 3500, 4000, 4600, 5200, 5700, 6300, 7000, 8000, 9000, 10500, 12500, 15000, 17500, 21000),
    18: (1400, 1800, 2200, 2700, 3300, 3900, 4600, 5400, 6300, 7200, 8100, 8900, 9700, 11000, 12500, 14000, 16500, 19500, 23000, 28000, 33000)}


_BELOW = {
    "a": (270, 270, 280, 290, 290, 300, 300, 310, 320, 340, 360, 380, 410, 460, 520, 580, 660, 740, 820, 920, 1050, 1200, 1350, 1500, 1650),
    "b": (140, 140, 150, 150, 150, 160, 160, 170, 180, 190, 200, 220, 240, 260, 280, 310, 340, 380, 420, 480, 540, 600, 680, 760, 840),
    "c": (60, 70, 80, 95, 95, 110, 110, 120, 130, 140, 150, 170, 180, 200, 210, 230, 240, 260, 280, 300, 330, 360, 400, 440, 480),
    "d": (20, 30, 40, 50, 65, 80, 100, 120, 145, 170, 190, 210, 230),
    "e": (14, 20, 25, 32, 40, 50, 60, 72, 85, 100, 110, 125, 135),
    "f": (6, 10, 13, 16, 20, 25, 30, 36, 43, 50, 56, 62, 68),
    "g": (2, 4, 5, 6, 7, 9, 10, 12, 14, 15, 17, 18, 20)}
_OVER = {
    "k": (0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4, 5),
    "m": (2, 4, 6, 7, 8, 9, 11, 13, 15, 17, 20, 21, 23),
    "n": (4, 8, 10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40),
    "p": (6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68),
    "r": (10, 15, 19, 23, 23, 28, 28, 34, 34, 41, 43, 51, 54, 63, 65, 68, 77, 80, 84, 94, 98, 108, 114, 126, 132),
    "s": (14, 19, 23, 28, 28, 35, 35, 43, 43, 53, 59, 71, 79, 92, 100, 108, 122, 130, 140, 158, 170, 190, 208, 232, 252),
    "t": (None, None, None, None, None, None, 41, 48, 54, 66, 75, 91, 104, 122, 134, 146, 166, 180, 196, 218, 240, 268, 294, 330, 360),
    "u": (18, 23, 28, 33, 33, 41, 48, 60, 70, 87, 102, 124, 144, 170, 190, 210, 236, 258, 284, 315, 350, 390, 435, 490, 540),
    "x": (20, 28, 34, 40, 45, 54, 64, 80, 97, 122, 146, 178, 210, 248, 280, 310, 350, 385, 425, 475, 525, 590, 660, 740, 820),
    "z": (26, 35, 42, 50, 60, 73, 88, 112, 136, 172, 210, 258, 310, 365, 415, 465, 520, 575, 640, 710, 790, 900, 1000, 1100, 1250)}

_J = {5: (2, 2, 2, 3, 4, 5, 7, 9, 11, 13, 16, 18, 20), 6: (2, 2, 2, 3, 4, 5, 7, 9, 11, 13, 16, 18, 20), 7: (4, 4, 5, 6, 8, 10, 12, 15, 18, 21, 26, 28, 32)}
_J_HOLE = {6: (2, 5, 5, 6, 8, 10, 13, 16, 18, 22, 25, 29, 33), 7: (4, 6, 8, 10, 12, 14, 18, 22, 26, 30, 36, 39, 43),
           8: (6, 10, 12, 15, 20, 24, 28, 34, 41, 47, 55, 60, 66)}
CLASS = re.compile(r"^(js|JS|cd|CD|ef|EF|fg|FG|z[abc]|Z[ABC]|[a-hjkmnprstuvxyz]|[A-HJKMNPRSTUVXYZ])(\d|1[0-8])$")


def _of(row, size):
    ends = NARROW if len(row) == len(NARROW) else RANGES
    return next((v for end, v in zip(ends, row) if size <= end + 1e-9), None)


def _hole(letter, grade, size):
    own = _of(_OVER[letter], size)
    if own is None:
        return None
    if letter == "k" and (grade > 8 or grade < 3) and size > 3:
        return None if grade > 8 else -own
    if letter == "n" and grade > 8:
        return -own if size <= 3 else 0.0
    if letter == "m" and grade == 6 and 250 < size <= 315:
        return -9.0
    more = _of(IT[grade], size) - _of(IT[grade - 1], size) if size > 3 and 3 <= grade <= (8 if letter in "kmn" else 7) else 0.0
    return -own + more


def limits(size, field):
    m = CLASS.match(field)
    grade = int(m.group(2)) if m else 0
    wide = _of(IT[grade], size) if grade in IT and size > 0 else None
    if wide is None or size <= 1 and grade > 13:
        return None
    letter, hole = m.group(1).lower(), m.group(1).isupper()
    if letter == "js":
        low, high = -wide / 2, wide / 2
    elif letter == "h":
        low, high = (0.0, wide) if hole else (-wide, 0.0)
    elif letter in _BELOW:
        near = _of(_BELOW[letter], size)
        if near is None or letter in "ab" and size <= 1:
            return None
        low, high = (near, near + wide) if hole else (-near - wide, -near)
    elif letter == "j":
        far = _of((_J_HOLE if hole else _J).get(grade, ()), size)
        if far is None:
            return None
        low, high = (far - wide, far) if hole else (-far, wide - far)
    elif letter in _OVER:
        near = _hole(letter, grade, size) if hole else _of(_OVER[letter], size)
        if near is None:
            return None
        if letter == "k" and not hole and not 4 <= grade <= 7:
            near = 0.0
        low, high = (near - wide, near) if hole else (near, near + wide)
    else:
        return None
    return round(low / 1000, 6) + 0.0, round(high / 1000, 6) + 0.0


_SIGNS = str.maketrans({"\u2212": "-", "\u2013": "-", ".": ",", "'": "\u2032", "\u2019": "\u2032", "\u00ba": "\u00b0"})


def _plain(v):
    return ("%.4f" % abs(v)).rstrip("0").rstrip(".").replace(".", ",")


_KEYS = dict(zip("йцукенгшщзфывапролдячсмить", "qwertyuiopasdfghjklzxcvbnm"))
_LOOKS = dict(zip("авекмнорстух", "abekmhopctyx"))


def _latin(text):
    could = []
    for table in (_KEYS, _LOOKS):
        new = "".join(table.get(c, c) if c.islower() else table.get(c.lower(), c).upper() for c in text)
        if new not in could and CLASS.match(new.partition("(")[0]) and limits(30, new.partition("(")[0]):
            could.append(new)
    if len(could) == 1:
        return could[0]
    raise ValueError("In Russian letters %s may be %s. Switch the keyboard to Latin letters" % (text, " or ".join(could)) if could else
                     "The letter is a Russian one. Switch the keyboard to Latin letters")


def _minutes(text):
    m = re.match(r"^(?:(\d+)°)?(?:(\d+)′)?$", text)
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0) if m and text else 0 if text == "0" else None


def _turned(minutes, whole=False):
    d, m = divmod(int(round(abs(minutes))), 60)
    return ("%d°" % d if d or whole else "") + ("%d′" % m if m else "") or "0°"


def _value(text, turn):
    if turn:
        return _minutes(text)
    return float(text.replace(",", ".")) if re.match(r"^\d+(,\d{1,4})?$", text) else None


def _kept(low, high, turn):
    said = _turned if turn else _plain
    if abs(low + high) < 1e-9:
        return "±" + said(high)
    return "/".join("0" if not v else ("+" if v > 0 else "-") + said(v) for v in (high, low))


def read(text, turn=False):
    text = re.sub(r"\s+", "", text.translate(_SIGNS)).replace("+/-", "±").replace("+-", "±")
    example = "±30′ or +1°/-0°30′" if turn else "H7, ±0,1 or +0,2/-0,1"
    if re.search(r"[А-Яа-яЁё]", text):
        text = _latin(text)
    m = re.match(r"^([A-Za-z]{1,2}\d{1,2})(\(.*\)?)?$", text)
    if m:
        if turn:
            raise ValueError("An angle has its deviations as numbers: %s" % example)
        if not CLASS.match(m.group(1)):
            raise ValueError("There is no class %s in ISO 286. Write %s" % (m.group(1), example))
        return m.group(1) + ("()" if m.group(2) else "")
    if re.match(r"^[A-Za-z]{1,2}\d{1,2}/[A-Za-z]{1,2}\d{1,2}$", text):
        raise ValueError("%s is a fit of two parts. A part has one of them: %s" % (text, " or ".join(text.split("/"))))
    if text.startswith("±"):
        v = _value(text[1:], turn)
        if v:
            return _kept(-v, v, turn)
        raise ValueError("Write %s" % example)
    rows = re.findall(r"([+-]?)([\d,°′]+)", text)
    if not re.match(r"^[+-]?[\d,°′]+(/?[+-]?[\d,°′]+)?$", text) or not 1 <= len(rows) <= 2:
        raise ValueError("Write %s" % example)
    values = [_value(v, turn) for _sign, v in rows]
    if None in values:
        raise ValueError("Write %s" % example)
    if any(v and not sign for v, (sign, _t) in zip(values, rows)):
        raise ValueError("With its sign: ±%s, +%s or -%s" % ((next(t for v, (sign, t) in zip(values, rows) if v and not sign),) * 3))
    values = [-v if sign == "-" else v for v, (sign, _t) in zip(values, rows)] + [0.0] * (len(rows) == 1)
    low, high = min(values), max(values)
    if low == high:
        raise ValueError("Both deviations are the same: there is nothing between them")
    return _kept(low, high, turn)


def deviations(kept, number):
    turn = "°" in number
    if CLASS.match(kept.rstrip("()")):
        return None if turn else limits(float(number.replace(",", ".")), kept.rstrip("()"))
    if kept[0] == "±":
        v = _value(kept[1:], turn)
        return None if v is None else (-v, v)
    rows = [_value(v.lstrip("+-"), turn) for v in kept.split("/")]
    if None in rows or len(rows) != 2:
        return None
    high, low = (-v if t[0] == "-" else v for v, t in zip(rows, kept.split("/")))
    return low, high


def spelled(kept, number):
    found = deviations(kept, number)
    return _kept(*found, "°" in number) if found else ""


def between(kept, number):
    found = deviations(kept, number)
    if found is None:
        return None
    if "°" in number:
        d, m = re.match(r"^(\d+)°(?:(\d+)′)?$", number).groups()
        own = int(d) * 60 + int(m or 0)
        return tuple(("-" if own + v < 0 else "") + _turned(own + v, True) for v in found)
    own, ends = float(number.replace(",", ".")), []
    places = max(len(_plain(v).partition(",")[2]) for v in (*found, own))
    for v in found:
        ends.append(("%.*f" % (places, own + v)).replace(".", ","))
    return tuple(ends)


_THREAD = re.compile(r"(?:^|(?<= ))(?:M\d|Tr\d|G\d|Rc\d|#?\d+(?: \d+/\d+|/\d+)?-\d+(?:,\d+)? [A-Z])[^/]*(?:/\d+[^/]*?(?=[/,]|$))?")


def spots(words):
    if words.endswith("*") or not re.search(r"\d", words):
        return []
    out, count = [], {}
    shut = [m.span() for rx in (r"^\d+(?= [^\W\d])", r"\d+×(?=[^/]+=)", r"(?<=[\d,])×\d+°(?:\d+′)?(?!=)") for m in re.finditer(rx, words)]
    shut += [m.span() for m in _THREAD.finditer(words)]
    for n, m in enumerate(NUMBER.finditer(words)):
        if any(a <= m.start() < b for a, b in shut):
            continue
        before = words[:m.start()][-1:]
        kind = "°" if "°" in m.group() else before if before in ("Ø", "R") else ""
        out.append({"key": "%s%d" % (kind, count.setdefault(kind, 0)), "text": m.group(), "kind": kind, "n": n})
        count[kind] += 1
    return out


def dressed(words, tolerances):
    words, own = bare(words), {s["n"]: tolerances[s["key"]] for s in spots(bare(words)) if s["key"] in (tolerances or {})}
    return _put(words, {n: OPEN + t + CLOSE for n, t in own.items()}) if own else words


def given(words):
    if OPEN not in words:
        return []
    own, n = {}, -1
    for m in re.finditer("%s([^%s]*)%s|%s" % (OPEN, CLOSE, CLOSE, NUMBER.pattern), words):
        if m.group(1) is None:
            n += 1
        else:
            own[n] = m.group(1)
    return [(s, own[s["n"]]) for s in spots(bare(words)) if s["n"] in own]


def _put(words, after):
    out, last = [], 0
    for n, m in enumerate(NUMBER.finditer(words)):
        if n in after:
            out += [words[last:m.end()], after[n]]
            last = m.end()
    return "".join(out) + words[last:]


def bare(words):
    return re.sub("%s[^%s]*%s" % (OPEN, CLOSE, CLOSE), "", words) if OPEN in words else words


def readable(text):
    return re.sub("%s([^%s]*?)(?:\\(\\))?%s" % (OPEN, CLOSE, CLOSE), r"\1", text) if OPEN in text else text


@functools.lru_cache(4096)
def printed(words, std):
    own, n = {}, -1
    for m in re.finditer("%s([^%s]*)%s|%s" % (OPEN, CLOSE, CLOSE, NUMBER.pattern), words):
        if m.group(1) is None:
            n, number = n + 1, m.group()
        else:
            own[n] = _written(m.group(1), number, std)
    return _put(std.say(bare(words)), own)


def middles(words, std, size):
    said, own, out = std.say(bare(words)), {s["n"]: _written(t, s["text"], std) for s, t in given(words)}, []
    for m in NUMBER.finditer(said):
        before = _put(said[:m.end()], {n: t for n, t in own.items() if n < len(out)})
        out.append(font.width(before, size) - font.width(m.group(), size) / 2)
    return out


def _written(kept, number, std):
    found, field, turn = deviations(kept, number), CLASS.match(kept.rstrip("()")), "°" in number
    if field and (found is None or not kept.endswith("()")):
        return field.group()
    if found is None:
        return ""
    low, high = found
    said = (lambda v: _turned(v, std.zero)) if turn else _plain
    if abs(low + high) < 1e-9:
        rows = "±" + said(high)
    else:
        places = 0 if turn else max(len(_plain(v).partition(",")[2]) for v in (low, high))
        number = lambda v: said(v) if turn or not places else ("%.*f" % (places, abs(v))).replace(".", ",")
        up, down = (("0" if std.zero else "") if not v else ("+" if v > 0 else "\u2212") + number(v) for v in (high, low))
        rows = font.UP + up + font.MID + down + font.END
    return "%s(%s)" % (field.group(), rows) if field else rows
