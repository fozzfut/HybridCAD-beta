# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""ISO: the sheet in English, its views in first angle projection."""
import math
import re

from . import eskd, iso_names, iso_words

THICK, THIN = 0.7, 0.35
BAND = 5.0
FIELDS = {"A0": (24, 16), "A1": (16, 12), "A2": (12, 8), "A3": (8, 6), "A4": (4, 6)}
ROWS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
MARK, CLEAR = 10.0, 1.5
LABEL = 1.8

SIGNED = (("Created by", "Разраб."), ("Checked by", "Пров."), ("Approved by", "Утв."))
STRIP = 28


class Standard(eskd.Standard):
    key, label = "iso", "ISO"
    language = "en"
    sizes = (1.8, 2.5, 3.5, 5, 7, 10, 14, 20)
    head = 0
    spaced = False
    origin = "ring"
    zero = True
    rough = (10 / 7, 3.0)

    scales = ((50, 1), (20, 1), (10, 1), (5, 1), (2, 1), (1, 1), (1, 2), (1, 5), (1, 10), (1, 20), (1, 50), (1, 100), (1, 200), (1, 500), (1, 1000))
    absent = ("lit", "Т. контр.", "Н. контр.")
    _blocks = {"drawing": (180, 42), "text1": (180, 42), "text2": (180, 19)}

    @staticmethod
    def frame(w, h):
        return 20, 10, w - 10, h - 10

    def say(self, text):
        return iso_words.say(text)

    def hatching(self, material):
        return "metal"

    def propose(self, card):
        return iso_names.propose(card)

    def false(self, said):
        return [(words, printed) for words, printed in said.items() if iso_words.figures(words) != iso_words.figures(printed)]

    def left(self, pages):
        out = []
        for pg in pages:
            out += [m["s"] for m in pg["marks"] if m["k"] == "text" and iso_words.russian(m["s"]) and m["s"] not in out]
        return out

    def finding(self, text):
        text = re.sub(r"\s*\((?:[^()]|\([^()]*\))*ГОСТ(?:[^()]|\([^()]*\))*\)", "", text)
        return re.sub(r"«([^«»]+)»", lambda m: "«%s»" % iso_words.say(m.group(1)), text)

    def draw_frame(self, sh):
        x0, y0, x1, y1 = sh.x0, sh.y0, sh.x1, sh.y1
        sh.rect(x0, y0, x1 - x0, y1 - y0, THICK)
        sh.rect(x0 - BAND, y0 - BAND, x1 - x0 + 2 * BAND, y1 - y0 + 2 * BAND, THIN)
        across, up = FIELDS[sh.fmt]
        xs = [x0 - BAND] + [sh.w / 2 + 50 * k for k in range(1 - across // 2, across // 2)] + [x1 + BAND]
        ys = [y0 - BAND] + [sh.h / 2 + 50 * k for k in range(1 - up // 2, up // 2)] + [y1 + BAND]
        both = sh.fmt != "A4"
        for y, named in ((y1, True), (y0 - BAND, both)):
            for x in xs[1:-1]:
                if x != sh.w / 2: sh.line(x, y, x, y + BAND, THIN)
            for n in range(across if named else 0):
                sh.text((xs[n] + xs[n + 1]) / 2, y + 0.75, str(n + 1), 3.5, "center")
        for x, named in ((x1, True), (x0 - BAND, both)):
            for y in ys[1:-1]:
                if y != sh.h / 2: sh.line(x, y, x + BAND, y, THIN)
            for n in range(up if named else 0):
                sh.text(x + BAND / 2, (ys[n] + ys[n + 1]) / 2 - 1.75, ROWS[up - 1 - n], 3.5, "center")
        sh.text(x1 + BAND - 1, y0 - BAND + 0.75, sh.fmt, 3.5, "right")
        self._title_block(sh)

    def finish(self, page):
        page["lang"] = self.language
        w, h = page["w"], page["h"]
        x0, y0, x1, y1 = self.frame(w, h)
        bw, bh = self.block("text2")
        boxes = [(x1 - bw, y0, x1, y0 + bh)] + [b for m in page["marks"] for b in _boxes(m)]
        for x, y, dx, dy in ((x0, h / 2, 1, 0), (x1, h / 2, -1, 0), (w / 2, y0, 0, 1), (w / 2, y1, 0, -1)):
            reach = MARK + CLEAR
            for b in boxes:
                side = (b[1] - y, b[3] - y) if dx else (b[0] - x, b[2] - x)
                way = sorted(((b[0] - x) * dx, (b[2] - x) * dx) if dx else ((b[1] - y) * dy, (b[3] - y) * dy))
                if side[0] < CLEAR and side[1] > -CLEAR and way[1] > 0.5:
                    reach = min(reach, max(way[0], 0.0))
            inside = reach - CLEAR if reach >= CLEAR + 2 else 0.0
            page["marks"].append({"k": "line", "w": THICK, "p": [round(v, 4) for v in (
                x - dx * BAND, y - dy * BAND, x + dx * inside, y + dy * inside)]})

    def _title_block(self, sh):
        from ..eskd.eskd_pdf import ink_below
        tb, (w, h) = sh.tb, self.block(sh.kind)
        X, Y = sh.x1 - w, sh.y0
        first = sh.kind != "text2"
        signs = tb.get("signs") or {}
        sh.rect(X, Y, w, h, THICK)

        def line(x, y, x2, y2): sh.line(X + x, Y + y, X + x2, Y + y2, THIN)

        def cell(x, y, wide, high, name, value="", size=3.5, middle=False):
            sh.text(X + x + 1, Y + y + high - 2.8, name, LABEL, maxw=wide - 1.5)
            room = high - 3.2
            for s in [s for s in self.sizes if 2.5 <= s <= size][::-1]:
                rows = [r for part in str(value or "").split("\n") for r in sh.wrap(part, wide - 2, s)]
                tall = s * (1.5 * len(rows) - 0.5)
                if tall <= room and all(sh.twidth(r, s) <= wide - 2 for r in rows):
                    break
            else:
                rows = rows[:max(1, int((room / s + 0.5) / 1.5))]
                tall = s * (1.5 * len(rows) - 0.5)
            for n, row in enumerate(rows):
                base = max((room + tall) / 2 - s - 1.5 * s * n, ink_below(row, s) + 0.5)
                if middle: sh.text(X + x + wide / 2, Y + y + base, row, s, "center", maxw=wide - 1)
                else: sh.text(X + x + 1, Y + y + base, row, s, maxw=wide - 1.5)
        for x in (40, 120): line(x, 0, x, 19)
        for x in (132, 154, 164): line(x, 0, x, 9)
        line(120, 9, 180, 9)
        cell(0, 0, 40, 19, "Legal owner", tb.get("org"))
        cell(40, 0, 80, 19, "Title", tb.get("name"), 5)
        cell(120, 9, 60, 10, "Identification number", tb.get("designation"), 5)
        cell(120, 0, 12, 9, "Rev.", tb.get("ver"), middle=True)
        cell(132, 0, 22, 9, "Date of issue", tb.get("date"), middle=True)
        cell(154, 0, 10, 9, "Lang.", self.language, middle=True)
        cell(164, 0, 16, 9, "Sheet", "%d/%d" % (sh.sheet_no, sh.sheets), middle=True)
        if not first:
            return
        line(0, 19, w, 19)
        line(0, STRIP, w, STRIP)
        for x in (40, 80, 120): line(x, 19, x, STRIP)
        for n, (name, role) in enumerate(SIGNED): cell(40 * n, 19, 40, 9, name, signs.get(role))
        cell(120, 19, 60, 9, "Document type", tb.get("type") or "Part drawing")
        for x in (50, 66, 80, 120, 158): line(x, STRIP, x, h)
        mass = tb.get("mass") or ""
        cell(0, STRIP, 50, 14, "Material", (tb.get("material") or "").replace("\n", " "))
        cell(50, STRIP, 16, 14, "Mass, g" if mass.endswith("г") else "Mass, kg", mass.rstrip(" г"), middle=True)
        cell(66, STRIP, 14, 14, "Scale", tb.get("scale"), middle=True)
        cell(80, STRIP, 40, 14, "General tolerances", tb.get("tolerances"))
        cell(120, STRIP, 38, 14, "Surface texture")
        cell(158, STRIP, 22, 14, "Projection")
        self._first_angle(sh, X + 169, Y + STRIP + 5.4)

    @staticmethod
    def _first_angle(sh, x, y):
        a, b = x - 8.2, x + 4.7
        sh.poly([(a, y - 1.75), (a, y + 1.75), (a + 7, y + 3.5), (a + 7, y - 3.5)], THIN, close=True)
        for r in (1.75, 3.5): sh.circle(b, y, r, THIN)
        dash = (3.0, 0.6, 0.3, 0.6)
        sh.line(a - 1, y, a + 8, y, 0.18, dash=dash)
        sh.line(b - 4.5, y, b + 4.5, y, 0.18, dash=dash)
        sh.line(b, y - 4.5, b, y + 4.5, 0.18, dash=dash)

    def roughness(self, sh, txt=None, bracket=False, method="none", star=False, **_place):
        if sh.kind == "text2":
            return
        k = 1 / math.tan(math.radians(60))
        x, y, h = sh.x1 - 180 + 121.5, sh.y0 + STRIP + 1.1, 4.5
        if method == "not_processed": txt = None
        if txt and star: txt += "*"
        sh._sign(x + h * k, y, h, txt, method, THIN, 3.5)
        x1 = x + 3 * h * k + (sh.twidth(txt, 3.5) + 1.5 if txt else 0)
        sh.anno()["boxes"].append(("roughness", (x, y, x1, y + 2 * h)))
        if bracket:
            s, at = 3.0, x1 + 1.0
            wide = sh.twidth("(", 7)
            sh.text(at, y, "(", 7)
            sh._sign(at + wide + 0.6 + s * k, y + 0.8, s, None, "none", THIN)
            sh.text(at + wide + 1.2 + 3 * s * k, y, ")", 7)
            sh.anno()["boxes"].append(("roughness_bracket", (at, y, at + 2 * wide + 1.2 + 3 * s * k, y + 7)))


def _boxes(mark):
    from .. import page
    if mark["k"] == "text":
        return [b for _ch, b in page.text_chars(mark) if b is not None]
    if mark["k"] == "circle":
        (x, y), r = mark["c"], mark["r"]
        return [(x - r, y - r, x + r, y + r)]
    if mark["k"] == "line":
        runs, out = [[tuple(mark["p"][:2]), tuple(mark["p"][2:])]], []
    else:
        runs, out = [[]], []
        for step in mark["d"]:
            if step[0] == "A":
                x, y, r = step[1:4]
                out.append((x - r, y - r, x + r, y + r))
                runs.append([])
            elif step[0] == "Z":
                runs[-1] += runs[-1][:1]
            else:
                if step[0] == "M": runs.append([])
                runs[-1].append(tuple(step[1:3]))
    for run in runs:
        out += [(min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])) for p, q in zip(run, run[1:])]
    return out
