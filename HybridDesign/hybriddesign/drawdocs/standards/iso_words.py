# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""The inscriptions of a sheet by ISO, in English, from what the planner words by ESKD."""
import re

N = r"\d+(?:,\d+)?"
D = r"Ø" + N + r"(?:[A-Za-z]{1,2}\d{1,2})?"
A = r"\d+°(?:\d+′)?"


RU = "АБВГДЕЖИКЛМНПРСТУФЦШЩЭЮЯ"
EN = tuple("ABCDEFGHJKLMNPRSTUVWYZ") + ("AA", "BB")
LETTER = dict(zip(RU, EN))

_FIGURE = re.compile(r"Ø|R(?=\d)|M(?=\d)|" + N + r"|°|±")
_RUSSIAN = re.compile(r"[А-Яа-яЁё]")
_NOTATION = re.compile(r"[А-Яа-яЁё/×=]|^s\d|\*$")


def figures(text):
    return _FIGURE.findall(text or "")


def russian(text):
    return bool(_RUSSIAN.search(text or ""))


_RECORDS = [(re.compile("^" + rx + r"(\*?)$"), to) for rx, to in (
    (r"(%s)/(%s)×(%s)×(%s)°" % (D, D, N, N), r"\1 ⌴\2 ↧\3 ×\4°\5"),
    (r"(%s)×(%s)-(%s)×(%s)°" % (D, N, N, N), r"\1 ↧\2, \3×\4°\5"),
    (r"(\d+)×(%s)=(%s)" % (N, N), r"\1×\2 (=\3)\4"),
    (r"(\d+)×(%s)=(%s)" % (A, A), r"\1×\2 (=\3)\4"),
    (r"s(%s)" % N, r"t=\1\2"))]


_STEP = r"Ø?%s×(?:%s|%s)" % (N, A, N)
_THREAD = r"M%s(?:×%s)?(?:-\d\w*(?:-LH)?)?|(?:G|Rc)\d+(?: \d+/\d+|/\d+)?(?:LH)?|#?\d+(?: \d+/\d+|/\d+)?-%s (?:UN[A-Z]+|NPT|BS[WF])(?:-\w+)*" % (N, N, N)
_HOLE = re.compile(r"^(%s|%s)(?:×(%s)(?:-(%s))?)?((?:/%s)*)(?:, с обратной стороны (%s(?:/%s)*))?(\*?)$" % (D, _THREAD, N, N, _STEP, _STEP, _STEP))


def _hole(m):
    head, reach, depth, near, far, star = m.groups()

    def step(text):
        size, _x, deep = text.partition("×")
        return ", " + text if size[0] != "Ø" else " ⌵" + text if "°" in deep else " ⌴%s ↧%s" % (size, deep)
    out = head + ("" if reach is None else (" ↧" if head[0] == "Ø" else "×") + reach) + ("/" + depth if depth else "")
    out += "".join(step(t) for t in near.split("/")[1:])
    if far:
        out += ", far side " + "".join(step(t) for t in far.split("/")).lstrip(", ")
    return out + star


_TIMES = re.compile(r"^(\d+) (?:отв\.|отверсти[ея]|фаск[аи]|фасок|паза?|пазов|радиуса?|радиусов|бобышк[аи]|бобышек|мест[ао]?) (.+)$")
_KINDS = {"выступ": "boss", "карман": "pocket", "ок": "opening", "уступ": "step", "участ": "area", "полост": "cavity",
          "элемент": "feature", "паз": "slot", "реб": "rib", "мест": "place"}
_KIND = re.compile(r"^(\d+) (выступ|карман|ок|уступ|участ|полост|элемент|паз|реб|мест)(?:|о|а|ов|но|на|он|ок|ка|ков|ь|и|ей|ро|ра|ер)$")

_WORDS = {
    "см. разрез": "see section", "Линия сгиба": "Bend line", "Технические требования": "Technical requirements",
    "Техническая характеристика": "Technical data", "Развёртка": "Developed view", "Развертка": "Developed view",
    "Главный вид": "Front view", "Вид сверху": "Top view", "Вид слева": "Left view", "Вид снизу": "Bottom view",
    "Вид справа": "Right view", "Вид сзади": "Rear view", "вход с обратной стороны": "from the far side",
    "Отверстия": "Holes", "Координаты осей отверстий, мм": "Coordinates of the hole axes, mm", "Номер отверстия": "Hole No.",
    "Номер отв.": "Hole", "Кол.": "Qty", "Отверстие": "Size", "Изображение": "View",
    "Позиционный допуск, мм": "Positional tolerance, mm", "Масса": "Mass",
}
_WORDS.update({ru[:1].lower() + ru[1:]: en[:1].lower() + en[1:] for ru, en in list(_WORDS.items())})
_SIDES = {"вправо": "to the right", "влево": "to the left", "вверх": "upwards", "вниз": "downwards"}


def _letters(text):
    return re.sub(r"[%s]" % RU, lambda m: LETTER[m.group()], text)


def _tolerance(m):
    parts = []
    for what, items, value in re.findall(r"(ос[ьией]+ отверсти[яй]|отверсти[яй]) (.+?) — (Ø?%s) мм" % N, m.group(1)):
        many = what.endswith("й")
        items = ", ".join(say(x) for x in items.split(", "))
        if parts or "ос" not in what[:2]:
            parts.append("hole%s %s: %s mm" % ("s" if many else "", items, value))
        else:
            parts.append("%s %s: %s mm" % ("axes of holes" if many else "axis of hole", items, value))
    out = "Positional tolerance, " + ", ".join(parts)
    if m.group(2):
        out += " to datum%s %s" % ("s" if "," in m.group(2) else "", _letters(m.group(2)))
    out += "; nominal position by " + ("the coordinates of table 2 (theoretically exact dimensions)" if "2" in m.group(3)
                                       else "the theoretically exact dimensions on the view")
    return out + "." + (" Maximum material requirement for the axes of the holes." if m.group(4) else "")


def _origin(m):
    def ways(text):
        return re.sub(r"(\w+) — (вправо|влево|вверх|вниз)", lambda q: "%s %s" % (q.group(1), _SIDES[q.group(2)]), text)
    views = ", ".join(say(v) for v in m.group(2).split(", "))
    rest = "; ".join(": ".join([say(v) for v in p.split(": ")[:-1]] + [ways(p.split(": ")[-1])]) for p in m.group(3).split("; "))
    return "Coordinates %s are from the origin shown on the view where the hole is a circle (%s); %s." % (m.group(1), views, rest)


def _radii(m):
    out = "Radii not indicated: %s mm" % m.group(1)
    return out + (", but the edge fillets %s: see the model" % m.group(2) if m.group(2) else "") + "."


_LINES = [(re.compile("^" + rx + "$", re.I), to) for rx, to in (
    (r"(?:Неуказанные радиусы|Радиусы скруглений) (%s) мм(?:, кроме скруглений рёбер (.+?) — по электронной модели детали)?\.?" % N,
     _radii),
    (r"Неуказанные радиусы (%s) мм,? (?:max|не более)\.?" % N, r"Radii not indicated: \1 mm max."),
    (r"Неуказанные радиусы: наружные (%s) мм, внутренние (%s) мм\.?" % (N, N), r"Radii not indicated: \1 mm outside, \2 mm inside."),
    (r"Неуказанные фаски (%s×\S+?)\.?" % N, r"Chamfers not indicated: \1."),
    (r"Размеры отверстия ([\d–, ]+) — по таблице 1\.", r"Size of hole \1: table 1."),
    (r"Размеры отверстий ([\d–, ]+) — по таблице 1\.", r"Sizes of holes \1: table 1."),
    (r"Размеры отверстия ([\d–, ]+) — по таблице 1, координаты его оси — по таблице 2\.",
     r"Size of hole \1: table 1, coordinates of its axis: table 2."),
    (r"Размеры отверстий ([\d–, ]+) — по таблице 1, координаты их осей — по таблице 2\.",
     r"Sizes of holes \1: table 1, coordinates of their axes: table 2."),
    (r"Координаты (.+?) — от начала координат, показанного на изображении, на котором отверстие изображено окружностью "
     r"\((.+?)\); (.+)\.", _origin),
    (r"\*\s?Размеры и шероховатость — после покрытия\.?", "* Dimensions and surface texture after coating."),
    (r"\*\s?Размеры? для справок\.?", "Dimensions in parentheses are for reference only."),
    (r"Толщина (%s) мм\.?" % N, r"Thickness \1 mm."),
    (r"Неуказанные предельные отклонения размеров:? ?H(\d+), ?h(\d+), ?±IT(\d+)/2\.?",
     r"Dimensions without tolerances: H\1, h\2, ±IT\3/2."),
    (r"Общие допуски по ГОСТ 30893\.1 ?[-–—] ?([a-zA-Z]+)\.?", r"General tolerances ISO 2768-\1."),
    (r"(?:Острые кромки|Кромки) притупить\.?", "Break sharp edges."),
    (r"Острые кромки притупить (?:фаск(?:ой|ами) )?(%s×45°)\.?" % N, r"Break sharp edges \1."),
    (r"Острые кромки притупить (?:фаск(?:ой|ами) |радиусом )?((?:R ?)?%s)(?: мм)?\.?" % N, r"Break sharp edges \1 mm."),
    (r"Острые кромки притупить (?:фаск(?:ой|ами) )?(%s)\.{2,3}(%s)(?: мм)?\.?" % (N, N), r"Break sharp edges \1…\2 mm."),
    (r"(\d+)(?:\.{2,3}|…)(\d+) ?HRC[эЭ]?\.?", r"Hardness \1…\2 HRC."),
    (r"HRC[эЭ]? ?(\d+)(?:\.{2,3}|…)(\d+)\.?", r"Hardness \1…\2 HRC."),
    (r"(\d+)(?:\.{2,3}|…)(\d+) ?H[BВ]\.?", r"Hardness \1…\2 HBW."))]
_POSITIONAL = re.compile(r"^Позиционный допуск (.+?)(?: относительно баз[ы]? ([А-Я](?:, [А-Я])*))?; номинальное расположение ос(?:и|ей) "
                         r"— по (.+?)\.( Для осей .+\.)?$")

_known = {}


def say(text):
    out = _known.get(text)
    if out is None:
        if len(_known) > 20000:
            _known.clear()
        out = _known[text] = _say(text) if _NOTATION.search(text) else text
    return out


def _say(text):
    if text in _WORDS:
        return _WORDS[text]
    m = re.match(r"^([RØ]?%s)\*$" % N, text)
    if m:
        return "(%s)" % m.group(1)
    m = re.match(r"^глуб\. (%s)$" % N, text)
    if m:
        return "%s deep" % m.group(1)
    for rx, to in _RECORDS:
        m = rx.match(text)
        if m:
            return m.expand(to)
    m = _HOLE.match(text)
    if m:
        return _hole(m)
    if not russian(text):
        return text
    if text in LETTER:
        return LETTER[text]
    m = re.match(r"^([%s])[–-]\1( .*)?$" % RU, text)
    if m:
        return "%s-%s%s" % (LETTER[m.group(1)], LETTER[m.group(1)], m.group(2) or "")
    m = re.match(r"^([Вв]ид |)([%s])( \(.*\))?$" % RU, text)
    if m:
        return "%s%s%s" % ({"В": "View ", "в": "view "}.get(m.group(1)[:1], ""), LETTER[m.group(2)], m.group(3) or "")
    m = re.match(r"^Сфера ([RØ]%s)$" % N, text)
    if m:
        return "S" + m.group(1)
    m = re.match(r"^(.+) с двух сторон$", text)
    if m:
        return say(m.group(1)) + " (both sides)"
    m = _TIMES.match(text)
    if m:
        return "%s× %s" % (m.group(1), say(m.group(2)))
    m = _KIND.match(text)
    if m:
        word = _KINDS[m.group(2)]
        return "%s %s" % (m.group(1), word if m.group(1) == "1" else word[:-1] + "ies" if word.endswith("y") else
                          word + ("es" if word.endswith("s") else "s"))
    m = re.match(r"^Таблица (\d+) — (.+)$", text)
    if m:
        return "Table %s – %s" % (m.group(1), say(m.group(2)))
    m = re.match(r"^Продолжение таблицы (\d+)$", text)
    if m:
        return "Table %s (continued)" % m.group(1)
    m = re.match(r"^Примечание — (.+)$", text)
    if m:
        return "Note – " + say(m.group(1))
    m = _POSITIONAL.match(text)
    if m:
        return _tolerance(m)
    for rx, to in _LINES:
        m = rx.match(text)
        if m:
            return to(m) if callable(to) else m.expand(to)
    m = re.match(r"^(\d+) (.+)$", text)
    if m:
        return "%s %s" % (m.group(1), say(m.group(2)))
    m = re.match(r"^([^,]+), (.+)$", text)
    if m and m.group(1) in _WORDS and m.group(2) in _WORDS:
        return "%s, %s" % (_WORDS[m.group(1)], _WORDS[m.group(2)])
    return text
