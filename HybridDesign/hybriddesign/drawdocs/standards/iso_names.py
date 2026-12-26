# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""What an ISO sheet says in English beside the geometry, proposed from what the project says in Russian."""
import re

from . import iso_words

TOLERANCES = "ISO 2768-m"

_LATIN = dict(zip("абвгдеёзийклмнопрстуфыэ", "abvgdeeziyklmnoprstufye"))
_LATIN.update({"ж": "zh", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ь": "", "ю": "yu", "я": "ya"})


def latin(text):
    out = []
    for n, ch in enumerate(text or ""):
        to = _LATIN.get(ch.lower())
        if to is None:
            out.append(ch)
        elif ch.islower():
            out.append(to)
        else:
            beside = [c for c in text[max(0, n - 1):n] + text[n + 1:n + 2] if c.isalpha()]
            out.append(to.upper() if len(to) < 2 or any(c.isupper() for c in beside) and not any(c.islower() for c in beside)
                       else to[:1].upper() + to[1:])
    return "".join(out)


_MATERIAL = {"сталь": "Steel", "ст": "St", "лист": "Sheet", "плита": "Plate", "круг": "Round bar", "пруток": "Bar", "труба": "Tube",
             "полоса": "Flat bar", "лента": "Strip", "проволока": "Wire", "уголок": "Angle", "швеллер": "Channel", "профиль": "Profile",
             "квадрат": "Square bar", "шестигранник": "Hexagon bar", "бронза": "Bronze", "латунь": "Brass", "медь": "Copper",
             "титан": "Titanium", "чугун": "Cast iron", "алюминий": "Aluminium", "полиамид": "Polyamide", "капролон": "Cast polyamide 6",
             "фторопласт": "PTFE", "резина": "Rubber", "полиуретан": "Polyurethane", "текстолит": "Laminated fabric",
             "гост": "GOST", "ост": "OST", "ту": "TU"}


def material(text):
    def word(m):
        known = _MATERIAL.get(m.group().lower())
        return known if known else latin(m.group())
    out = re.sub(r"[А-Яа-яЁё]+(?![\d-]*[А-Яа-яЁё])", word, text or "")
    return latin(out)


_PART = {
    "адаптер": "adapter", "балка": "beam", "барабан": "drum", "болт": "bolt", "боковина": "side plate", "бобышка": "boss",
    "брус": "bar", "вал": "shaft", "валик": "roller shaft", "вилка": "fork", "винт": "screw", "вкладыш": "insert", "втулка": "bushing",
    "гайка": "nut", "держатель": "holder", "диск": "disc", "дно": "bottom", "заглушка": "plug", "зажим": "clamp", "звездочка": "sprocket",
    "звено": "link", "каретка": "carriage", "кожух": "cover", "колесо": "wheel", "кольцо": "ring", "колонна": "column",
    "консоль": "cantilever arm", "корпус": "housing", "косынка": "gusset", "кронштейн": "bracket", "крышка": "cover", "кулачок": "cam",
    "лапа": "foot", "маховик": "handwheel", "муфта": "coupling", "направляющая": "guide", "накладка": "cover strip", "обойма": "race",
    "опора": "support", "основание": "base", "ось": "axle", "палец": "pin", "панель": "panel", "переходник": "adapter", "петля": "hinge",
    "планка": "strap", "платформа": "platform", "плита": "plate", "площадка": "pad", "ползун": "slide", "полка": "shelf",
    "портал": "gantry", "прижим": "clamp", "прокладка": "gasket", "пластина": "plate", "пробка": "plug", "проставка": "spacer",
    "профиль": "profile", "пружина": "spring", "рама": "frame", "ребро": "rib", "рейка": "rack", "ролик": "roller", "ручка": "handle",
    "рычаг": "lever", "сегмент": "segment", "скоба": "clip", "стакан": "sleeve", "стенка": "wall", "стойка": "post", "стол": "table",
    "ступица": "hub", "траверса": "crossbeam", "труба": "tube", "тяга": "rod", "уголок": "angle", "упор": "stop", "фиксатор": "retainer",
    "фланец": "flange", "хомут": "clamp", "цапфа": "journal", "шайба": "washer", "шестерня": "gear", "шкив": "pulley",
    "шпилька": "stud", "шпонка": "key", "шток": "piston rod", "штифт": "dowel pin", "щека": "cheek", "щит": "shield", "экран": "screen"}

_OF = {
    "подшипника": "bearing", "подшипников": "bearing", "двигателя": "motor", "мотора": "motor", "редуктора": "gearbox", "вала": "shaft",
    "корпуса": "housing", "винта": "screw", "гайки": "nut", "датчика": "sensor", "каретки": "carriage", "ролика": "roller",
    "стола": "table", "оси": "axle", "муфты": "coupling", "направляющей": "guide", "направляющих": "guide", "рычага": "lever",
    "крепления": "mounting", "портала": "gantry", "насоса": "pump", "привода": "drive", "ремня": "belt",
    "цепи": "chain", "шкива": "pulley", "рамы": "frame", "концевика": "limit switch", "кабеля": "cable", "вентилятора": "fan"}
_LIKE = {
    "верхн": "upper", "нижн": "lower", "лев": "left", "прав": "right", "передн": "front", "задн": "rear", "боков": "side",
    "внутренн": "inner", "наружн": "outer", "средн": "middle", "центральн": "central", "опорн": "support", "прижимн": "clamping",
    "регулировочн": "adjusting", "установочн": "mounting", "монтажн": "mounting", "крепежн": "mounting",
    "переходн": "adapter", "соединительн": "connecting", "направляющ": "guide", "приводн": "drive", "натяжн": "tensioning",
    "ведущ": "driving", "ведом": "driven", "дистанционн": "spacer", "защитн": "protective", "зубчат": "toothed", "подвижн": "moving",
    "неподвижн": "fixed", "мал": "small", "больш": "large", "угл": "angle", "несущ": "carrying", "торцев": "end",
    "торцов": "end", "сварн": "welded", "лит": "cast", "глух": "blind", "упорн": "stop", "сквозн": "through"}
_ENDING = r"(?:ый|ий|ой|ая|яя|ое|ее|ые|ие|овой|овая)"


def name(text):
    text = text or ""
    if not iso_words.russian(text):
        return text
    what, whose, like, after = None, [], [], []
    for word in text.split():
        low = word.lower().replace("ё", "е")
        kind = next((en for ru, en in _LIKE.items() if re.match("^" + ru + _ENDING + "$", low)), None)
        if low in _PART and what is None: what = _PART[low]
        elif low in _OF: whose.insert(0, _OF[low])
        elif kind: like.append(kind)
        elif what is not None and not iso_words.russian(word): after.append(word)
        else: return text
    if what is None:
        return text
    out = " ".join(like + whose + [what] + after)
    return out[:1].upper() + out[1:]


_GENERAL = re.compile(r"^\s*(?:неуказанные предельные отклонения размеров|общие допуски)", re.I)


def propose(card):
    lines = [t for t in card.get("tr") or [] if not _GENERAL.match(t)]
    same = [re.search(r"30893\.1 ?[-–—] ?([a-z]+)", t) for t in card.get("tr") or []]
    same = next((m.group(1) for m in same if m), None)
    signs = {role: latin(who) for role, who in (card.get("signs") or {}).items()}
    date = re.sub(r"^\s*(\d\d)\.(\d\d)\.(?:20)?(\d\d)\s*$", r"20\3-\2-\1", card.get("date") or "")
    return dict(card, designation=latin(card.get("designation")), name=name(card.get("name")), material=material(card.get("material")),
                tr=[iso_words.say(t) for t in lines], tolerances="ISO 2768-" + same if same else TOLERANCES,
                org=latin(card.get("org")), signs=signs, lit="", ver=latin(card.get("ver")), date=date)
