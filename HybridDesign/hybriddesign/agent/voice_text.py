# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Plain-Python helpers of the voice input (no FreeCAD, no numpy): the word error rate of a transcript against what was said, with the normalisation a CAD phrase needs, and the vocabulary prompt given to Whisper."""
import re

UNITS = {"ноль": 0, "один": 1, "одна": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6,
         "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13,
         "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17, "восемнадцать": 18,
         "девятнадцать": 19, "двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50, "шестьдесят": 60,
         "семьдесят": 70, "восемьдесят": 80, "девяносто": 90, "сто": 100, "двести": 200, "триста": 300,
         "четыреста": 400, "пятьсот": 500, "шестьсот": 600, "семьсот": 700, "восемьсот": 800, "девятьсот": 900}

UNITS.update({"нуля": 0, "одного": 1, "двух": 2, "трёх": 3, "трех": 3, "четырёх": 4, "четырех": 4, "пяти": 5,
              "шести": 6, "семи": 7, "восьми": 8, "девяти": 9, "десяти": 10, "двенадцати": 12, "пятнадцати": 15,
              "двадцати": 20, "тридцати": 30, "сорока": 40, "пятидесяти": 50, "шестидесяти": 60, "девяноста": 90,
              "ста": 100})
FRACTIONS = {"десятых": 10, "десятая": 10, "десятые": 10, "сотых": 100, "сотая": 100}
SAME = {"миллиметр": "мм", "миллиметра": "мм", "миллиметров": "мм", "миллиметрах": "мм", "мм.": "мм",
        "градус": "градус", "градуса": "градус", "градусов": "градус", "°": "градус",
        "икс": "x", "х": "x", "игрек": "y", "зет": "z", "зэт": "z", "з": "z"}
LATIN = str.maketrans({"m": "м", "M": "м"})

VOCABULARY = ("Фаска 0,5 мм, скругление R2, выдавливание, вырез, карман, паз, бобышка, зенковка, отверстие под винт "
              "М3, М4, М6, резьба, уклон 3°, оболочка, массив, грань, ребро, кромка, эскиз, деталь, тело, ось X, ось Z.")


VOCABULARIES = {"ru": VOCABULARY, "en": (
    "Chamfer 0.5 mm, fillet R2, extrude, cut, pocket, slot, boss, countersink, counterbore, a hole for a screw M3, M4, M6, "
    "thread, draft 3°, shell, pattern, face, edge, sketch, part, body, X axis, Z axis.")}


def _words_to_numbers(tokens):
    out, i = [], 0
    while i < len(tokens):
        if tokens[i] not in UNITS:
            out.append(tokens[i])
            i += 1
            continue
        total, j = 0, i
        while j < len(tokens) and tokens[j] in UNITS:
            total += UNITS[tokens[j]]
            j += 1
        whole = str(total)

        k = j
        if k < len(tokens) and tokens[k] in ("целых", "целая", "и"):
            k += 1
        if k < len(tokens) and tokens[k] in UNITS:
            frac, m = 0, k
            while m < len(tokens) and tokens[m] in UNITS:
                frac += UNITS[tokens[m]]
                m += 1
            if m < len(tokens) and tokens[m] in FRACTIONS:
                digits = len(str(FRACTIONS[tokens[m]])) - 1
                out.append("%s,%s" % (whole, str(frac).zfill(digits)))
                i = m + 1
                continue
        out.append(whole)
        i = j
    return out


def normalise(text):
    t = text.lower().replace("ё", "е").replace("–", " ").replace("-", " ").replace("°", " градус ").replace("×", " на ")
    t = re.sub(r"(\d)[.,](\d)", r"\1§\2", t)
    t = re.sub(r"[^\w§°\s]", " ", t)
    t = t.replace("§", ",")
    t = re.sub(r"(\d)\s*мм\b", r"\1 мм", t)
    t = re.sub(r"\b([mм])\s?(\d+)", lambda m: "м" + m.group(2), t)
    tokens = [SAME.get(w, w.translate(LATIN) if re.fullmatch(r"[mM]\d+", w) else w) for w in t.split()]
    tokens = _words_to_numbers(tokens)
    out = []
    for w in tokens:
        if out and out[-1] == "эм" and w.isdigit():
            out[-1] = "м" + w
        else:
            out.append(SAME.get(w, w))
    return out


def word_errors(reference, hypothesis):
    r, h = normalise(reference), normalise(hypothesis)
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
            prev, d[j] = d[j], cur
    return d[len(h)], len(r)
