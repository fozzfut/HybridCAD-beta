# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Sheets to a PDF file: lines, curves and real text (it can be searched and copied) in the GOST font."""
import datetime
import os
import zlib

from . import font, page as page_mod

MM = page_mod.MM


def _n(v):
    s = "%.3f" % v
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _text_string(s):
    return "<FEFF%s>" % s.encode("utf-16-be").hex().upper()


class _File:
    def __init__(self):
        self.objs = []

    def add(self, body):
        self.objs.append(body)
        return len(self.objs)

    def bytes(self, root, info):
        out, at = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n"), []
        for i, body in enumerate(self.objs, 1):
            at.append(len(out))
            out += b"%d 0 obj\n" % i
            if isinstance(body, tuple):
                head, data = body
                packed = zlib.compress(data, 9)
                out += ("<<%s /Filter /FlateDecode /Length %d>>\nstream\n" % (head, len(packed))).encode("ascii")
                out += packed + b"\nendstream"
            else:
                out += body.encode("ascii")
            out += b"\nendobj\n"
        start = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(at) + 1)
        for a in at: out += b"%010d 00000 n \n" % a
        out += ("trailer\n<</Size %d /Root %d 0 R /Info %d 0 R>>\nstartxref\n%d\n%%%%EOF\n"
                % (len(at) + 1, root, info, start)).encode("ascii")
        return bytes(out)


class _Font:
    def __init__(self):
        t = font._tables()
        self.f, self.cmap, self.upm = t["font"], t["cmap"], t["upm"]
        self.used = {}

    def hex(self, s):
        out = []
        for ch in s:
            name = self.cmap.get(ord(ch))
            gid = self.f.getGlyphID(name) if name else 0
            if gid: self.used.setdefault(gid, ch)
            out.append("%04X" % gid)
        return "".join(out)

    def write(self, out):
        k = 1000.0 / self.upm
        head, os2, hhea = self.f["head"], self.f["OS/2"], self.f["hhea"]
        with open(font.FILE, "rb") as f:
            data = f.read()
        file_ = out.add(("/Length1 %d" % len(data), data))
        name = "HybridCADDrawing-Regular"
        desc = out.add("<</Type /FontDescriptor /FontName /%s /Flags 4 /FontBBox [%s] /ItalicAngle 0 /Ascent %s /Descent %s "
                       "/CapHeight %s /StemV 80 /FontFile2 %d 0 R>>"
                       % (name, " ".join(_n(v * k) for v in (head.xMin, head.yMin, head.xMax, head.yMax)), _n(hhea.ascent * k),
                          _n(hhea.descent * k), _n(font.cap() * 1000), file_))
        hmtx, order = self.f["hmtx"], self.f.getGlyphOrder()
        widths = " ".join("%d [%s]" % (g, _n(hmtx[order[g]][0] * k)) for g in sorted(self.used))
        cid = out.add("<</Type /Font /Subtype /CIDFontType2 /BaseFont /%s /CIDSystemInfo <</Registry (Adobe) /Ordering "
                      "(Identity) /Supplement 0>> /FontDescriptor %d 0 R /DW %s /W [%s] /CIDToGIDMap /Identity>>"
                      % (name, desc, _n(hmtx[".notdef"][0] * k), widths))
        pairs = ["<%04X> <%s>" % (g, ch.encode("utf-16-be").hex().upper()) for g, ch in sorted(self.used.items())]
        blocks = ["%d beginbfchar\n%s\nendbfchar" % (len(pairs[i:i + 100]), "\n".join(pairs[i:i + 100]))
                  for i in range(0, len(pairs), 100)]
        cmap = out.add(("", ("/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n/CIDSystemInfo <</Registry "
                             "(Adobe) /Ordering (UCS) /Supplement 0>> def\n/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
                             "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n%s\nendcmap\n"
                             "CMapName currentdict /CMap defineresource pop\nend\nend\n" % "\n".join(blocks)).encode("ascii")))
        return out.add("<</Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H /DescendantFonts [%d 0 R] /ToUnicode "
                       "%d 0 R>>" % (name, cid, cmap))


def _path(d):
    out, start = [], None
    for seg in d:
        op = seg[0]
        if op == "Z":
            out.append("h")
        elif op == "A":
            cx, cy, r, a0, sweep = seg[1:]
            x, y = page_mod.arc_point(cx, cy, r, a0)
            if start is None or abs(start[0] - x) > 1e-3 or abs(start[1] - y) > 1e-3:
                out.append("%s %s %s" % (_n(x * MM), _n(y * MM), "m" if start is None else "l"))
            for c in page_mod.beziers(cx, cy, r, a0, sweep):
                out.append(" ".join(_n(v * MM) for v in c) + " c")
                start = c[4:]
        else:
            out.append("%s %s %s" % (_n(seg[1] * MM), _n(seg[2] * MM), "m" if op == "M" else "l"))
            start = (seg[1], seg[2])
    return out


def _content(pg, fonts):
    out, state = ["1 j"], {"J": 0, "j": 1}

    def put(key, text):
        if state.get(key) != text:
            state[key] = text
            out.append(text)

    for m in pg["marks"]:
        if m["k"] == "text":
            (ux, uy), (vx, vy) = page_mod.text_axes(m)
            sx = m.get("sx", 1.0)
            put("g", "0 g")
            if m.get("bold"):
                put("G", "0 G")
                put("w", "%s w" % _n(m["bold"] * MM))
                put("d", "[] 0 d")
            put("Tr", "%d Tr" % (2 if m.get("bold") else 0))
            out.append("BT /F1 %s Tf %s Tc %s %s %s %s %s %s Tm <%s> Tj ET" % (
                _n(font.em(m["size"]) * MM), _n(m.get("space", 0.0) * MM), _n(ux * sx), _n(uy * sx), _n(vx), _n(vy),
                _n(m["at"][0] * MM), _n(m["at"][1] * MM), fonts.hex(m["s"])))
            continue
        stroke, fill = not m.get("bare"), m.get("fill") is not None
        if stroke:
            put("w", "%s w" % _n(m["w"] * MM))
            put("d", "[%s] 0 d" % " ".join(_n(v * MM) for v in m.get("dash") or []))
            put("J", "%d J" % (1 if m.get("round") else 0))
            c = m.get("color")
            put("G", "%s RG" % " ".join(_n(v) for v in c) if c else "0 G")
        if fill: put("g", "%s g" % _n(m["fill"]))
        if m["k"] == "line":
            x1, y1, x2, y2 = (v * MM for v in m["p"])
            out.append("%s %s m %s %s l S" % (_n(x1), _n(y1), _n(x2), _n(y2)))
            continue
        if m["k"] == "circle":
            out += _path([["A", m["c"][0], m["c"][1], m["r"], 0.0, 360.0], ["Z"]])
        else:
            out += _path(m["d"])
        out.append("B" if stroke and fill else "f" if fill else "S")
    return "\n".join(out).encode("ascii")


def dumps(pages, title="", author="", when=None):
    out, fonts = _File(), _Font()
    contents = [out.add(("", _content(pg, fonts))) for pg in pages]
    f1 = fonts.write(out)
    parent = len(out.objs) + len(pages) + 1
    kids = [out.add("<</Type /Page /Parent %d 0 R /MediaBox [0 0 %s %s] /Resources <</Font <</F1 %d 0 R>>>> /Contents %d 0 R>>"
                    % (parent, _n(pg["w"] * MM), _n(pg["h"] * MM), f1, c)) for pg, c in zip(pages, contents)]
    out.add("<</Type /Pages /Kids [%s] /Count %d>>" % (" ".join("%d 0 R" % k for k in kids), len(kids)))
    root = out.add("<</Type /Catalog /Pages %d 0 R /Lang (%s)>>" % (parent, pages[0].get("lang", "ru-RU") if pages else "ru-RU"))
    when = when or datetime.datetime.now().astimezone()
    off = when.strftime("%z") or "+0000"
    info = out.add("<</Title %s /Author %s /Producer %s /CreationDate (D:%s%s'%s')>>" % (
        _text_string(title), _text_string(author), _text_string("HybridCAD DrawDocs"), when.strftime("%Y%m%d%H%M%S"), off[:3], off[3:5]))
    return out.bytes(root, info)


def write(path, pages, title="", author=""):
    data = dumps(pages, title, author)
    part = path + ".part"
    with open(part, "wb") as f:
        f.write(data)
    os.replace(part, path)
    return path
