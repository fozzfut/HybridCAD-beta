# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sheets as a DXF file (AutoCAD 2000, AC1015): what every CAD and every shop's program opens."""
import math
import os

GAP = 20.0

WEIGHTS = (0, 5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70, 80, 90, 100, 106, 120, 140, 158, 200, 211)
LAYERS = ("0", "VISIBLE", "THIN", "HIDDEN", "CENTER", "TEXT", "FILL")
CODES = {"Ø": "%%c", "⌀": "%%c", "°": "%%d", "±": "%%p"}
DRAWN = "↧⌴⌵"


def _text(s):
    out = []
    for ch in s:
        if ch in CODES:
            out.append(CODES[ch])
            continue
        try:
            ch.encode("cp1251")
            out.append(ch)
        except UnicodeEncodeError:
            out.append("\\U+%04X" % ord(ch))
    return "".join(out)


class _Writer(object):
    def __init__(self):
        self.out = []
        self.handle = 0x100

    def add(self, *pairs):
        for code, value in pairs:
            if isinstance(value, float):
                value = ("%.6f" % value).rstrip("0").rstrip(".")
                value = "0" if value in ("-0", "") else value
            self.out.append("%3d\n%s\n" % (code, value))

    def next(self):
        self.handle += 1
        return "%X" % self.handle


def _segments(d):
    out, run, start = [], [], None

    def flush(closed=False):
        nonlocal run
        if len(run) > 1:
            if closed and math.dist(run[0][:2], run[-1][:2]) < 1e-9:
                run.pop()
            out.append((run, closed))
        run = []
    for step in d:
        op = step[0]
        if op == "M":
            flush()
            run, start = [(step[1], step[2], 0.0)], step[1:3]
        elif op == "L":
            run.append((step[1], step[2], 0.0))
        elif op == "A":
            cx, cy, r, a0, sweep = step[1:6]
            p0 = (cx + r * math.cos(math.radians(a0)), cy + r * math.sin(math.radians(a0)))
            if abs(sweep) >= 360 - 1e-9:
                flush()
                out.append(("circle", (cx, cy), r))
                continue
            if not run:
                run, start = [(p0[0], p0[1], 0.0)], p0
            elif math.dist(run[-1][:2], p0) > 1e-9:
                run.append((p0[0], p0[1], 0.0))
            for k in range(2 if abs(sweep) > 180 else 1):
                part = sweep / (2 if abs(sweep) > 180 else 1)
                x, y, _b = run[-1]
                run[-1] = (x, y, math.tan(math.radians(part) / 4))
                a = math.radians(a0 + part * (k + 1))
                run.append((cx + r * math.cos(a), cy + r * math.sin(a), 0.0))
        elif op == "Z":
            flush(True)
            if start is not None:
                run = []
    flush()
    return out


def _layer(mark):
    dash = mark.get("dash")
    if dash:
        return "CENTER" if len(dash) >= 4 else "HIDDEN"
    return "VISIBLE" if (mark.get("w") or 0) >= 0.5 else "THIN"


def _weight(w):
    return min(WEIGHTS, key=lambda x: abs(x - (w or 0) * 100))


def dumps(pages):
    dashes = []
    for pg in pages:
        for m in pg["marks"]:
            if m.get("dash") and list(m["dash"]) not in dashes:
                dashes.append(list(m["dash"]))
    w = _Writer()
    body = _Writer()
    body.handle = 0x1000
    left = 0.0
    for pg in pages:
        for m in pg["marks"]:
            _entity(body, m, left, dashes)
        left += pg["w"] + GAP
    _header(w, body.handle + 1, left - GAP, max(pg["h"] for pg in pages))
    _tables(w, dashes)
    _blocks(w)
    w.add((0, "SECTION"), (2, "ENTITIES"))
    w.out += body.out
    w.add((0, "ENDSEC"))
    w.add((0, "SECTION"), (2, "OBJECTS"), (0, "DICTIONARY"), (5, "C"), (330, "0"), (100, "AcDbDictionary"), (281, 1),
          (3, "ACAD_GROUP"), (350, "D"), (0, "DICTIONARY"), (5, "D"), (330, "C"), (100, "AcDbDictionary"), (281, 1),
          (0, "ENDSEC"), (0, "EOF"))
    return "".join(w.out).encode("cp1251")


def write(path, pages):
    data = dumps(pages)
    part = path + ".part"
    with open(part, "wb") as f:
        f.write(data)
    os.replace(part, path)


def _header(w, seed, width, height):
    w.add((0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, "AC1015"), (9, "$DWGCODEPAGE"), (3, "ANSI_1251"),
          (9, "$INSUNITS"), (70, 4), (9, "$MEASUREMENT"), (70, 1), (9, "$LTSCALE"), (40, 1.0), (9, "$LWDISPLAY"), (290, 1),
          (9, "$EXTMIN"), (10, 0.0), (20, 0.0), (30, 0.0), (9, "$EXTMAX"), (10, float(width)), (20, float(height)), (30, 0.0),
          (9, "$HANDSEED"), (5, "%X" % seed), (0, "ENDSEC"), (0, "SECTION"), (2, "CLASSES"), (0, "ENDSEC"))


def _tables(w, dashes):
    def table(name, handle, count):
        w.add((0, "TABLE"), (2, name), (5, handle), (330, "0"), (100, "AcDbSymbolTable"), (70, count))

    def record(kind, owner, cls, name, flags=0):
        handle = w.next()
        w.add((0, kind), (105 if kind == "DIMSTYLE" else 5, handle), (330, owner), (100, "AcDbSymbolTableRecord"), (100, cls),
              (2, name), (70, flags))
        return handle
    w.add((0, "SECTION"), (2, "TABLES"))
    table("VPORT", "8", 0)
    w.add((0, "ENDTAB"))
    table("LTYPE", "5", 3 + len(dashes))
    for name in ("ByBlock", "ByLayer", "Continuous"):
        record("LTYPE", "5", "AcDbLinetypeTableRecord", name)
        w.add((3, ""), (72, 65), (73, 0), (40, 0.0))
    for n, dash in enumerate(dashes):
        record("LTYPE", "5", "AcDbLinetypeTableRecord", "GOST_%d" % (n + 1))
        steps = list(dash) * (2 if len(dash) % 2 else 1)
        w.add((3, ""), (72, 65), (73, len(steps)), (40, float(sum(steps))))
        for k, length in enumerate(steps):
            w.add((49, float(length if k % 2 == 0 else -length)), (74, 0))
    w.add((0, "ENDTAB"))
    table("LAYER", "2", len(LAYERS))
    for name in LAYERS:
        record("LAYER", "2", "AcDbLayerTableRecord", name)
        w.add((62, 7), (6, "Continuous"), (370, -3), (390, "F"))
    w.add((0, "ENDTAB"))
    table("STYLE", "3", 2)
    for name, font in (("Standard", "txt"), ("GOST_B", "GOST_B.TTF")):
        record("STYLE", "3", "AcDbTextStyleTableRecord", name)
        w.add((40, 0.0), (41, 1.0), (50, 0.0), (71, 0), (42, 3.5), (3, font), (4, ""))
    w.add((0, "ENDTAB"))
    for name, handle in (("VIEW", "6"), ("UCS", "7")):
        table(name, handle, 0)
        w.add((0, "ENDTAB"))
    table("APPID", "9", 1)
    record("APPID", "9", "AcDbRegAppTableRecord", "ACAD")
    w.add((0, "ENDTAB"))
    table("DIMSTYLE", "A", 1)
    w.add((100, "AcDbDimStyleTable"), (71, 0))
    record("DIMSTYLE", "A", "AcDbDimStyleTableRecord", "Standard")
    w.add((0, "ENDTAB"))
    table("BLOCK_RECORD", "1", 2)
    for name, handle in (("*Model_Space", "1F"), ("*Paper_Space", "1B")):
        w.add((0, "BLOCK_RECORD"), (5, handle), (330, "1"), (100, "AcDbSymbolTableRecord"), (100, "AcDbBlockTableRecord"),
              (2, name), (340, "0"))
    w.add((0, "ENDTAB"), (0, "ENDSEC"))


def _blocks(w):
    w.add((0, "SECTION"), (2, "BLOCKS"))
    for name, record, begin, end, space in (("*Model_Space", "1F", "20", "21", 0), ("*Paper_Space", "1B", "1C", "1D", 1)):
        head = ((330, record), (100, "AcDbEntity")) + (((67, 1),) if space else ()) + ((8, "0"),)
        w.add((0, "BLOCK"), (5, begin), *head, (100, "AcDbBlockBegin"), (2, name), (70, 0), (10, 0.0), (20, 0.0), (30, 0.0),
              (3, name), (1, ""), (0, "ENDBLK"), (5, end), *head, (100, "AcDbBlockEnd"))
    w.add((0, "ENDSEC"))


def _entity(w, m, left, dashes):
    fill = m.get("fill")
    if fill is not None and not m.get("w") and m["k"] != "text" and fill > 0.99:
        return
    layer = "TEXT" if m["k"] == "text" else "FILL" if fill is not None and not m.get("w") else _layer(m)

    def head(kind, *more):
        w.add((0, kind), (5, w.next()), (330, "1F"), (100, "AcDbEntity"), (8, layer), *more)
    pen = [(6, "GOST_%d" % (dashes.index(list(m["dash"])) + 1))] if m.get("dash") else []
    pen.append((370, _weight(m.get("w"))))
    if m["k"] == "line":
        x0, y0, x1, y1 = m["p"]
        head("LINE", *pen, (100, "AcDbLine"), (10, left + x0), (20, float(y0)), (30, 0.0), (11, left + x1), (21, float(y1)), (31, 0.0))
        return
    if m["k"] == "text":
        _write_text(head, w, m, left)
        return
    pieces = [("circle", m["c"], m["r"])] if m["k"] == "circle" else _segments(m["d"])
    if fill is not None and fill <= 0.99:
        _hatch(head, w, pieces, left)
    if m.get("w"):
        for piece in pieces:
            if piece[0] == "circle":
                head("CIRCLE", *pen, (100, "AcDbCircle"), (10, left + piece[1][0]), (20, float(piece[1][1])), (30, 0.0), (40, float(piece[2])))
                continue
            points, closed = piece
            head("LWPOLYLINE", *pen, (100, "AcDbPolyline"), (90, len(points)), (70, 1 if closed else 0), (43, 0.0))
            for x, y, bulge in points:
                w.add((10, left + x), (20, float(y)), *(((42, float(bulge)),) if bulge else ()))


def _hatch(head, w, pieces, left):
    head("HATCH", (100, "AcDbHatch"), (10, 0.0), (20, 0.0), (30, 0.0), (210, 0.0), (220, 0.0), (230, 1.0), (2, "SOLID"), (70, 1),
         (71, 0), (91, len(pieces)))
    for piece in pieces:
        if piece[0] == "circle":
            w.add((92, 1), (93, 1), (72, 2), (10, left + piece[1][0]), (20, float(piece[1][1])), (40, float(piece[2])), (50, 0.0),
                  (51, 360.0), (73, 1), (97, 0))
            continue
        points = piece[0]
        w.add((92, 3), (72, 1 if any(p[2] for p in points) else 0), (73, 1), (93, len(points)))
        for x, y, bulge in points:
            w.add((10, left + x), (20, float(y)), *(((42, float(bulge)),) if any(p[2] for p in points) else ()))
        w.add((97, 0))
    w.add((75, 0), (76, 1), (98, 0))


def _write_text(head, w, m, left):
    from hybriddesign.drawdocs import font
    x, y = m["at"]
    angle, sx, space = m.get("angle") or 0.0, m.get("sx") or 1.0, m.get("space") or 0.0
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    pieces, along = [], 0.0
    for ch in m["s"]:
        if pieces and not space and ch not in DRAWN and pieces[-1][1][-1] not in DRAWN:
            pieces[-1][1] += ch
        else:
            pieces.append([along, ch])
        along += font.width(ch, m["size"]) * sx + space
    for along, text in pieces:
        if text in DRAWN:
            em, run = font.em(m["size"]), []
            for step in font.outline(text):
                if step[0] == "Z":
                    _hatch(head, w, [(run, True)], left)
                    run = []
                else:
                    u, v = along + step[-2] * em * sx, step[-1] * em
                    run.append((x + u * c - v * s, y + u * s + v * c, 0.0))
        elif text.strip():
            head("TEXT", (100, "AcDbText"), (10, left + x + along * c), (20, float(y + along * s)), (30, 0.0), (40, float(m["size"])),
                 (1, _text(text)), (50, float(angle)), (41, float(sx)), (7, "GOST_B"), (100, "AcDbText"))
