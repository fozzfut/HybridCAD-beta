# HybridCAD, module HybridDesign. Copyright (c) 2026 Ilia Sidorov. Free for hobby and study, for work with a license: HybridDesign/LICENSE.md
"""Is the sheet right: every number printed on a part drawing is measured again on the solid and compared with what the sheet prints."""
import math
import re
import sys
import time

from .. import page as page_mod
from ..standards import say

CODES = {"R11": "ЧИСЛО", "R12": "ПРОИЗВОДНЫЙ", "R13": "ССЫЛКА"}
LOC = 2e-3
LOC_E = 0.02
LOC_R = 5e-3
ANG = 1e-3
NOISE = 1e-4
VIEW_NAME = {"main": "Главный вид", "below": "Вид сверху", "left": "Вид слева", "above": "Вид снизу",
             "right": "Вид справа", "rear": "Вид сзади"}
DRILL = {"M1,6": 1.25, "M2": 1.6, "M2,5": 2.05, "M3": 2.5, "M4": 3.3, "M5": 4.2, "M6": 5.0, "M8": 6.8, "M10": 8.5,
         "M12": 10.2}


def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b, s=1.0): return (a[0] + s * b[0], a[1] + s * b[1], a[2] + s * b[2])


def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    L = math.sqrt(_dot(a, a)) or 1.0
    return (a[0] / L, a[1] / L, a[2] / L)


def _par(a, b, eps=1e-6):
    return abs(abs(_dot(_unit(a), _unit(b))) - 1.0) < eps


def _perp(a, b, eps=1e-6):
    return abs(_dot(_unit(a), _unit(b))) < eps


def _pnum(s):
    return float(s.replace(",", "."))


def _decimals(s):
    return len(s.split(",")[1]) if "," in s else 0


def _tol(s):
    return NOISE


def _exact(x):
    for k in range(5):
        if abs(round(x, k) - x) < NOISE:
            return round(x, k)
    return x


def _fmt(x):
    s = ("%.4f" % x).rstrip("0").rstrip(".")
    return s.replace(".", ",")


NUM = r"\d+(?:,\d+)?"


def _norm(s):
    return re.sub(r"\s+", "", str(s or "")).replace("−", "-").replace("–", "-")


class _Model:
    def __init__(self, brep, holes=None):
        self.F = brep.get("faces") or []
        self.E = brep.get("edges") or []
        self.holes = holes or []
        self.bpts = []
        for f in self.F:
            pts = []
            for w in f.get("wires") or []:
                for ei, _o in w:
                    if 0 <= ei < len(self.E):
                        e = self.E[ei]
                        pts += [tuple(e[k]) for k in ("p0", "p1", "pm") if e.get(k)]
            pts += [tuple(s[:3]) for s in f.get("samples") or []]
            self.bpts.append(pts)
        self.fedges = [[ei for w in (f.get("wires") or []) for ei, _o in w] for f in self.F]

        nb = {}
        for e in self.E:
            fs = e.get("faces") or []
            if e.get("conv") == "smooth" and len(fs) == 2 and fs[0] != fs[1]:
                nb.setdefault(fs[0], set()).add(fs[1]); nb.setdefault(fs[1], set()).add(fs[0])
        self.tangent = []
        for i, f in enumerate(self.F):
            if f.get("surf") != "Cylinder" or not f.get("axis"):
                continue
            ur = f.get("urange") or [0.0, 0.0]
            if ur[1] - ur[0] >= 2 * math.pi - 1e-6:
                continue
            a = _unit(f["axis"])
            dirs = []
            for j in nb.get(i, ()):
                g = self.F[j]
                if g.get("surf") == "Plane" and _perp(g["n"], a):
                    dirs.append(_unit(g["n"]))
                elif g.get("surf") == "Cylinder" and g.get("axis") and _par(g["axis"], a) and self._axis_gap(f, g) > LOC:
                    q = _sub(g["c"], f["c"])
                    dirs.append(_unit(_add(q, a, -_dot(q, a))))

            if any(not _par(x, y) for n_, x in enumerate(dirs) for y in dirs[n_ + 1:]):
                self.tangent.append(i)

    @staticmethod
    def _axis_gap(f, g):
        a = _unit(f["axis"])
        q = _sub(g["c"], f["c"])
        return math.sqrt(max(0.0, _dot(q, q) - _dot(q, a) ** 2))

    def tangent_centre(self, i):
        f = self.F[i]
        return any(_par(self.F[j]["axis"], f["axis"]) and self._axis_gap(self.F[j], f) < LOC for j in self.tangent)

    @staticmethod
    def _in_range(f, d):
        xa, ya = f.get("xaxis"), f.get("yaxis")
        ur = f.get("urange")
        if not xa or not ya or not ur:
            return True
        th = math.atan2(_dot(d, ya), _dot(d, xa))
        u0, u1 = ur
        if u1 - u0 >= 2 * math.pi - 1e-6:
            return True
        th = (th - u0) % (2 * math.pi)
        return th <= (u1 - u0) + ANG or th >= 2 * math.pi - ANG

    def axial(self, f):
        a = _unit(f["axis"])
        return a, tuple(f["c"]), f.get("vrange") or [0.0, 0.0]

    def cone_ends(self, f):
        s = math.radians(f.get("semi") or 0.0)
        v0, v1 = f.get("vrange") or [0.0, 0.0]
        return [(v * math.cos(s), f["r"] + v * math.sin(s)) for v in (v0, v1)]

    def at_line(self, frame, dvec, c, w, evec, want=None):
        r, u, t = frame
        out = []
        for i, f in enumerate(self.F):
            s = f.get("surf")
            if s == "Plane":
                n = _unit(f["n"])
                if not _par(n, dvec):
                    continue
                cf = _dot(f["o"], dvec)
                if abs(cf - c) > LOC:
                    continue
                es = [_dot(p, evec) for p in self.bpts[i]]
                if es and min(es) - LOC_E <= w <= max(es) + LOC_E:
                    out.append(("plane", cf, i))
            elif s in ("Cylinder", "Cone"):
                a, c0, vr = self.axial(f)
                if _par(a, t):
                    cc, ce = _dot(c0, dvec), _dot(c0, evec)
                    if abs(cc - c) <= LOC and abs(ce - w) <= LOC:
                        out.append(("centre", cc, i))
                        continue
                    if s == "Cylinder" and abs(ce - w) <= LOC:
                        for sg in (1, -1):
                            if abs(cc + sg * f["r"] - c) <= LOC and self._in_range(f, tuple(sg * x for x in dvec)):
                                out.append(("apex", cc + sg * f["r"], i))
                elif _par(a, evec):
                    cc = _dot(c0, dvec)
                    ae = _dot(a, evec)
                    lo, hi = sorted((_dot(c0, evec) + vr[0] * ae, _dot(c0, evec) + vr[1] * ae))
                    if s == "Cone":
                        ends = self.cone_ends(f)
                        lo, hi = sorted((_dot(c0, evec) + ends[0][0] * ae, _dot(c0, evec) + ends[1][0] * ae))
                    if not (lo - LOC_E <= w <= hi + LOC_E):
                        continue
                    if abs(cc - c) <= LOC:
                        out.append(("axis", cc, i))
                    elif s == "Cylinder":
                        for sg in (1, -1):
                            if abs(cc + sg * f["r"] - c) <= LOC and self._in_range(f, tuple(sg * x for x in dvec)):
                                out.append(("outline", cc + sg * f["r"], i))
        if want:
            out = [x for x in out if x[0] in want]
        return out

    def arcs_at(self, frame, P):
        r, u, t = frame
        out = []
        for i, f in enumerate(self.F):
            if f.get("surf") != "Cylinder":
                continue
            a = _unit(f["axis"])
            if not _par(a, t):
                continue
            cx, cy = _dot(f["c"], r), _dot(f["c"], u)
            dx, dy = P[0] - cx, P[1] - cy
            L = math.hypot(dx, dy)
            if abs(L - f["r"]) > LOC_R or L < 1e-9:
                continue
            d3 = _add(tuple(x * dx / L for x in r), tuple(x * dy / L for x in u))
            if self._in_range(f, d3):
                out.append((f["r"], i))
        return out

    def on_edge_on_plane(self, frame, P, i):
        r, u, t = frame
        f = self.F[i]
        n = _unit(f["n"])
        n2 = (_dot(n, r), _dot(n, u))
        L = math.hypot(*n2)
        if L < 1 - 1e-6:
            return False
        if abs(n2[0] * P[0] + n2[1] * P[1] - _dot(n, f["o"])) > LOC:
            return False
        tg = (-n2[1], n2[0])
        ss = [tg[0] * _dot(p, r) + tg[1] * _dot(p, u) for p in self.bpts[i]]
        s = tg[0] * P[0] + tg[1] * P[1]
        return bool(ss) and min(ss) - LOC_E <= s <= max(ss) + LOC_E

    def stack_at(self, frame, P, span=None, axis=None):
        r, u, t = frame
        segs, ax = [], None
        for i, f in enumerate(self.F):
            s = f.get("surf")
            if s not in ("Cylinder", "Cone"):
                continue
            a, c0, vr = self.axial(f)
            if not _par(a, t):
                continue
            if abs(_dot(c0, r) - P[0]) > LOC or abs(_dot(c0, u) - P[1]) > LOC:
                continue
            if ax is None:
                ax = (a, c0)
            A = ax[0]
            sg = 1.0 if _dot(a, A) > 0 else -1.0
            base = _dot(_sub(c0, ax[1]), A)
            if s == "Cylinder":
                z = sorted((base + sg * vr[0], base + sg * vr[1]))
                segs.append({"face": i, "kind": "cyl", "lo": z[0], "hi": z[1], "d": 2 * f["r"], "d_lo": 2 * f["r"],
                             "d_hi": 2 * f["r"], "thread": f.get("thread"), "hole": f.get("hole")})
            else:
                e = self.cone_ends(f)
                pts = sorted(((base + sg * z_, 2 * r_) for z_, r_ in e))
                segs.append({"face": i, "kind": "cone", "lo": pts[0][0], "hi": pts[1][0], "d_lo": pts[0][1],
                             "d_hi": pts[1][1], "semi": f.get("semi"), "hole": f.get("hole"),
                             "thread": f.get("thread")})
        if ax is None:
            return None
        segs.sort(key=lambda s_: (s_["lo"], s_["hi"]))
        pieces, cur, hi = [], [], None
        for s_ in segs:
            if cur and s_["lo"] > hi + LOC:
                pieces.append(cur); cur = []
            if not cur: hi = s_["hi"]
            cur.append(s_); hi = max(hi, s_["hi"])
        if cur: pieces.append(cur)
        if len(pieces) > 1:
            if span is None or axis is None:
                return None

            sg = 1.0 if _dot(axis, ax[0]) > 0 else -1.0
            b0 = _dot(ax[1], ax[0])
            lo_r, hi_r = sorted((sg * span[0] - b0, sg * span[1] - b0))
            pick = [pc for pc in pieces if min(x["hi"] for x in pc) >= lo_r - LOC and max(x["hi"] for x in pc) <= hi_r + LOC
                    and min(x["lo"] for x in pc) >= lo_r - LOC]
            if len(pick) != 1:
                return None
            segs = pick[0]
        return {"axis": ax[0], "point": ax[1], "segs": segs}

    def closed_end(self, stack, z):
        A, P0 = stack["axis"], stack["point"]
        Pz = _add(P0, A, z)
        for s in stack["segs"]:
            if s["kind"] == "cone" and min(s["d_lo"], s["d_hi"]) < 1e-3:
                zz = s["lo"] if s["d_lo"] < 1e-3 else s["hi"]
                if abs(zz - z) < LOC:
                    return True
        for i, f in enumerate(self.F):
            if f.get("surf") != "Plane" or not _par(f["n"], A) or abs(_dot(_sub(Pz, f["o"]), _unit(f["n"]))) > LOC:
                continue
            ws = f.get("wires") or []
            if len(ws) != 1:
                continue
            rad = []
            for ei, _o in ws[0]:
                e = self.E[ei]
                for key in ("p0", "pm"):
                    q = _sub(e[key], Pz)
                    rad.append(math.sqrt(max(0.0, _dot(q, q) - _dot(q, A) ** 2)))
            if rad and max(rad) - min(rad) < LOC and min(rad) > 1e-3:
                return True
        return False


class _Printed:
    def __init__(self, sheets):
        self.pages = []
        for pg in sheets or []:
            texts = [m for m in pg["marks"] if m["k"] == "text"]
            chars = []
            for m in texts:
                (ux, uy), _up = page_mod.text_axes(m)
                chars += [(x, y, ch, (ux, uy)) for ch, (x, y) in page_mod.text_cells(m)]
            self.pages.append({"chars": chars, "text": "\n".join(m["s"] for m in texts),
                               "words": [w for m in texts for w in m["s"].split()], "H": pg["h"]})

    def text_in(self, page, box, margin=0.6):
        if page >= len(self.pages):
            return None
        x0, y0, x1, y1 = box
        cs = [c for c in self.pages[page]["chars"]
              if x0 - margin <= c[0] <= x1 + margin and y0 - margin <= c[1] <= y1 + margin]
        if not any(c[2].strip() for c in cs):
            return ""
        d = next(c[3] for c in cs if c[2].strip())
        cs.sort(key=lambda c: (round(-(c[1] * d[0] - c[0] * d[1]) / 2.0), c[0] * d[0] + c[1] * d[1]))
        return re.sub(r"\s+", " ", "".join(c[2] for c in cs)).strip()


class _Oracle:
    def __init__(self, data, report, pdf, cfg, des):
        self.data, self.rep, self.cfg, self.des = data, report, cfg or {}, des
        self.M = _Model(data.get("brep") or {}, data.get("holes"))
        self.pdf = _Printed(pdf)
        self.findings, self.not_checked, self.trace = [], [], []
        self.n_checked = 0
        self.sheet_stats = {}
        self.cur_sheet = 1

    KINDS = {"dim": "размеры", "radius": "радиусы", "chamfer_leader": "фаски на выносках", "shelf": "записи отверстий",
             "holes_table": "строки таблицы отверстий", "coord_table": "строки таблицы координат",
             "leader": "выноски", "scale": "масштаб", "references": "ссылки", "tt": "ТТ",
             "check_assembly": "габариты СБ"}

    def _count(self):
        self.n_checked += 1
        st = self.sheet_stats.setdefault(self.cur_sheet, {"no": self.cur_sheet, "checked": 0, "findings": 0})
        st["checked"] += 1
        kind = self.KINDS.get(sys._getframe(1).f_code.co_name, sys._getframe(1).f_code.co_name)
        st.setdefault("by", {})[kind] = st.setdefault("by", {}).get(kind, 0) + 1

    def find(self, code, obj, expected, printed, where, why=""):
        st = self.sheet_stats.setdefault(self.cur_sheet, {"no": self.cur_sheet, "checked": 0, "findings": 0})
        st["findings"] += 1
        w = dict(where or {}, sheet=self.cur_sheet)
        txt = ("чертёж %s, лист %d%s: %s %s — %s; модель: %s, на листе: %s (ГОСТ %s)" % (
            self.des, self.cur_sheet, (", " + self._img_name(w["image"])) if w.get("image") else "", CODES[code], obj,
            why or "не совпадает", expected, printed, w.get("gost", "2.307-2011")))
        self.findings.append({"code": code, "name": CODES[code], "object": obj, "expected": expected,
                              "printed": printed, "where": w, "text": txt, "level": "block"})

    @staticmethod
    def _img_name(key):
        if str(key).startswith("sec:"):
            return "разрез %s" % key[4:]
        return VIEW_NAME.get(key, key)

    def designation(self, key):
        for no, page, a in self.sheets:
            for l in a.get("labels") or []:
                if l.get("image") == key and l["kind"] == "view_label":
                    return "Вид %s" % l["letter"]
                if l.get("image") == key and l["kind"] == "section":
                    return l["text"]
        return VIEW_NAME.get(key, key)

    def printed(self, page, rec_text, box):
        if not self.pdf.pages:
            return rec_text
        words = say(rec_text)
        t = self.pdf.text_in(page, box)
        if t is not None and _norm(t) != _norm(words):
            t2 = self.pdf.text_in(page, box, margin=0.0)
            if t2 is not None and _norm(t2) == _norm(words):
                t = t2
        return rec_text if words != rec_text and t is not None and _norm(t) == _norm(words) else t

    def check_print(self, page, rec_text, box, obj, where):
        t = self.printed(page, rec_text, box)
        if t is None or _norm(t) != _norm(rec_text):
            self.find("R11", obj, "запись листа «%s»" % rec_text, "в PDF «%s»" % (t or ""), where,
                      "текст в PDF не совпадает с записью листа")
        return t if t else rec_text

    def img_pt(self, im, P):
        o, k = im["org"], im["k"]
        return ((P[0] - o[0]) / k, (P[1] - o[1]) / k)

    def run(self):
        t0 = time.time()
        rep = self.rep
        sheets = [(1, 0, rep.get("anno") or {})]
        for xs in rep.get("extra_sheets") or []:
            sheets.append((xs["no"], xs["no"] - 1, xs.get("anno") or {}))
        self.sheets = sheets
        self.all_images = {}
        for no, page, a in sheets:
            for key, im in (a.get("images") or {}).items():
                self.all_images[key] = (no, im)
        self.marks = []
        for no, page, a in sheets:
            for m in a.get("hole_marks") or []:
                self.marks.append(dict(m, sheet=no))
        self.numbers = []
        for no, page, a in sheets:
            for m in a.get("hole_numbers") or []:
                self.numbers.append(dict(m, sheet=no, page=page))
        self.markers = {}
        for no, page, a in sheets:
            for m in a.get("coord_markers") or []:
                self.markers[m["view"]] = dict(m, sheet=no)
        free = any(im.get("free") for no, im in self.all_images.values())
        for no, page, a in sheets:
            self.cur_sheet = no
            self.page = page
            self.anno = a
            for d in a.get("dims") or []:
                self.dim(d, free)
            for r in a.get("radii") or []:
                self.radius(r)
            for c in a.get("chamfer_leaders") or []:
                self.chamfer_leader(c)
            for s in a.get("hole_shelves") or []:
                self.shelf(s)
            for tb in a.get("tables") or []:
                self.table(tb)
            for ld in a.get("leaders") or []:
                self.leader(ld, free)
            for o in a.get("ordinates") or []:
                self.not_checked.append({"object": "ординатный размер «%s»" % o.get("text"),
                                         "why": "ординатные размеры в оракуле F3 не реализованы"})
        self.cur_sheet = 1
        self.page = 0
        self.scale()
        self.references(sheets)
        self.tt()

        cov = (self.cfg.get("coating_thickness") if isinstance(self.cfg, dict) else None)
        coating = "толщины покрытия в данных нет: размеры «*» сверены с моделью строго (модель — деталь после покрытия)"
        if cov:
            coating = "толщина покрытия %s мм в данных: учёт её оракулом не задан — сверено строго с моделью" % _fmt(cov)
            self.not_checked.append({"object": "размеры «*»", "why": coating})
        return {"checked": self.n_checked, "ok": not self.findings, "findings": self.findings, "coating": coating,
                "sheets": [self.sheet_stats.get(no, {"no": no, "checked": 0, "findings": 0}) for no, _p, _a in sheets],
                "not_checked": self.not_checked, "seconds": round(time.time() - t0, 3), "_trace": self.trace}

    def dim(self, d, free):
        txt = d.get("text") or ""
        img = self.anno.get("images", {}).get(d.get("view"))
        where = {"image": d.get("view"), "at": tuple(round(v, 2) for v in d["box"][:2])}
        obj = "размер «%s»" % txt
        self._count()
        pt = self.check_print(self.page, txt, d["box"], obj, where)
        if img is None or not img.get("frame"):
            self.find("R13", obj, "изображение «%s» в записи листа" % d.get("view"), "размер без изображения", where,
                      "размер ссылается на изображение, которого нет на листе")
            return
        if d.get("chamfer") is not None and "×" in pt:
            return self.chamfer_dim(d, img, pt, obj, where)

        val = self.parse_linear(pt)
        if val is None:
            self.find("R11", obj, "число размера", "«%s»" % pt, where, "запись размера не читается как число")
            return
        frame = img["frame"]
        r, u, t = frame
        h = d["horizontal"]
        dvec, evec = (r, u) if h else (u, r)
        P1, P2 = self.img_pt(img, d["p1"]), self.img_pt(img, d["p2"])
        if img.get("free"):
            return self.free_dim(d, P1, P2, h, val, pt, obj, where)
        ends = []
        for P in (P1, P2):
            c, w = (P[0], P[1]) if h else (P[1], P[0])
            ents = self.M.at_line(frame, dvec, c, w, evec)
            if not ents:
                self.find("R12", obj, "конец размера на грани, оси, центре дуги или вершине дуги (ГОСТ 2.307 пп. 4.2, "
                          "5.16, 5.34)", "точка (%s; %s) изображения не лежит ни на одном элементе модели" % (
                              _fmt(P[0]), _fmt(P[1])), where, "размер до производной точки")
                return
            ends.append(ents)
        for e_, P in zip(ends, (P1, P2)):
            if all(x[0] == "centre" and self.M.tangent_centre(x[2]) for x in e_):
                self.find("R12", obj, "размер до стенки или вершины дуги; центр дуги, которую задают касательные и R, не "
                          "образмеривается (ГОСТ 2.307 пп. 4.2, 5.34, 5.35; R74)",
                          "точка (%s; %s) — центр дуги %s, заданной касанием" % (
                              _fmt(P[0]), _fmt(P[1]), ", ".join(sorted({"R%s" % _fmt(self.M.F[x[2]]["r"]) for x in e_}))),
                          dict(where, gost="2.307-2011 пп. 5.34, 5.35"), "размер до центра дуги, заданной касанием")
                return
        a = ends[0][0][1]; b = ends[1][0][1]
        meas = abs(b - a)
        self.trace.append(("dim", self.cur_sheet, d.get("view"), pt, _fmt(meas),
                           [sorted({(x[0], self.M.F[x[2]].get("name")) for x in e}) for e in ends]))
        nom, n_, step = val
        if abs(meas - nom) > _tol(self._last(pt)):
            self.find("R11", obj, _fmt(meas), pt, where)
            return

        if not n_ and _decimals(self._last(pt)) > _decimals(_fmt(_exact(meas))):
            self.find("R11", obj, _fmt(_exact(meas)), pt, where, "лишние знаки записи числа")
            return
        if n_:
            if abs(n_ * step - nom) > _tol(self._last(pt)):
                self.find("R11", obj, "%d×%s=%s" % (n_, _fmt(step), _fmt(n_ * step)), pt, where,
                          "шаг ряда не даёт общий размер")
                return
            sg = 1 if b > a else -1
            kinds = {x[0] for x in ends[0]}
            for i in range(1, n_):
                ci = a + sg * i * step
                hit = self._any_at(frame, dvec, evec, ci, kinds)
                if not hit:
                    self.find("R11", obj, "элемент на шаге %d ряда (координата %s)" % (i, _fmt(ci)),
                              pt, where, "в ряду нет элемента на шаге")
                    return

    def _any_at(self, frame, dvec, evec, c, kinds):
        for i, f in enumerate(self.M.F):
            s = f.get("surf")
            if s == "Plane" and "plane" in kinds and _par(f["n"], dvec) and abs(_dot(f["o"], dvec) - c) <= LOC:
                return True
            if s in ("Cylinder", "Cone") and ({"centre", "axis"} & kinds):
                a = _unit(f["axis"])
                if (_par(a, frame[2]) or _par(a, evec)) and abs(_dot(f["c"], dvec) - c) <= LOC:
                    return True
        return False

    @staticmethod
    def _last(pt):
        s = pt.replace("*", "")
        m = re.search(r"=(%s)" % NUM, s) or re.match(r"(%s)" % NUM, s)
        return m.group(1) if m else s

    @staticmethod
    def parse_linear(pt):
        s = pt.replace("*", "").replace(" ", "")
        s = re.sub(r"^Ø", "", s)
        m = re.match(r"^(\d+)×(%s)=(%s)$" % (NUM, NUM), s)
        if m:
            return _pnum(m.group(3)), int(m.group(1)), _pnum(m.group(2))
        m = re.match(r"^(%s)(?:[±+\-−]%s(?:[+\-−]%s)?)?(?:[A-Za-z]\d+)?$" % (NUM, NUM, NUM), s)
        if m:
            return _pnum(m.group(1)), 0, None
        return None

    def free_dim(self, d, P1, P2, h, val, pt, obj, where):
        fl = (self.cfg.get("flat") or {}).get("contour")
        if not fl:
            self.not_checked.append({"object": obj, "why": "свободное состояние: в данных нет контура заготовки "
                                     "(cfg['flat']) — сверять не с чем"})
            return
        ax = 0 if h else 1
        def on(P):
            for loop in fl:
                for i in range(len(loop)):
                    A, B = loop[i], loop[(i + 1) % len(loop)]
                    if abs(A[ax] - B[ax]) < 1e-9 and abs(P[ax] - A[ax]) <= LOC and \
                            min(A[1 - ax], B[1 - ax]) - LOC_E <= P[1 - ax] <= max(A[1 - ax], B[1 - ax]) + LOC_E:
                        return A[ax]
            return None
        a, b = on(P1), on(P2)
        where = dict(where, gost="Р 2.109-2023 п. 6.8")
        if a is None or b is None:
            self.find("R12", obj, "конец размера на кромке заготовки cfg['flat']", "точка вне кромок заготовки", where,
                      "размер заготовки не до её кромки")
            return
        if abs(abs(b - a) - val[0]) > _tol(self._last(pt)):
            self.find("R11", obj, _fmt(abs(b - a)) + " (заготовка cfg['flat'])", pt, where)

    def chamfer_surfaces(self):
        out, seen = [], set()
        holes = [f for f in self.M.F if f.get("surf") == "Cylinder" and
                 (f.get("urange") or [0, 0])[1] - (f.get("urange") or [0, 0])[0] >= 2 * math.pi - 1e-6]
        for i, f in enumerate(self.M.F):
            if f.get("surf") == "Cone":
                a = _unit(f["axis"])
                ends = self.M.cone_ends(f)
                la, lr = abs(ends[1][0] - ends[0][0]), abs(ends[1][1] - ends[0][1])
                apex = tuple(round(x, 3) for x in (f.get("apex") or f["c"]))
                key = ("cone", apex, tuple(round(abs(x), 4) for x in a), round(la, 4), round(lr, 4))

                def coax(g):
                    q = _sub(f["c"], g["c"])
                    return _par(a, g["axis"]) and math.sqrt(max(0.0, _dot(q, q) - _dot(q, a) ** 2)) < LOC
                hole = any(coax(g) and abs(g["r"] - min(e[1] for e in ends)) < LOC for g in holes)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"face": i, "kind": "cone", "legs": (la, lr), "angle": abs(f.get("semi") or 0.0), "hole": hole,
                            "key": key})
            elif f.get("surf") == "Plane":
                n = _unit(f["n"])
                nz = [abs(x) for x in n]
                if sum(1 for x in nz if x > 1e-6) != 2:
                    continue
                pts = self.M.bpts[i]
                if not pts:
                    continue
                ax = [j for j in range(3) if nz[j] > 1e-6]
                e1 = max(p[ax[0]] for p in pts) - min(p[ax[0]] for p in pts)
                e2 = max(p[ax[1]] for p in pts) - min(p[ax[1]] for p in pts)
                key = ("plane", tuple(round(x, 4) for x in n), round(_dot(n, f["o"]), 3))
                if key in seen:
                    continue
                seen.add(key)
                out.append({"face": i, "kind": "plane", "legs": (e1, e2), "angle": math.degrees(math.atan2(nz[ax[0]], nz[ax[1]])),
                            "hole": False, "key": key, "axes": ax})
        return out

    def chamfer_dim(self, d, img, pt, obj, where):
        m = re.match(r"^(?:(\d+)\s*фаск[аи]\s*)?(%s)\*?×(%s)°$" % (NUM, NUM), pt.replace("*", "").strip()) or \
            re.match(r"^(?:(\d+)\s*фаск[аи]\s*)?(%s)\*?×(%s)°$" % (NUM, NUM), pt.strip())
        if not m:
            self.find("R11", obj, "запись фаски «c×α°»", "«%s»" % pt, where, "запись фаски не читается")
            return
        n_ = int(m.group(1)) if m.group(1) else 1
        c_s, a_s = m.group(2), m.group(3)
        frame = img["frame"]
        r, u, t = frame
        P1, P2 = self.img_pt(img, d["p1"]), self.img_pt(img, d["p2"])
        dvec = r if d["horizontal"] else u
        evec = u if d["horizontal"] else r
        hit = None
        for ch in self.chamfer_surfaces():
            seg = self._chamfer_outline(ch["face"], frame)
            if not seg:
                continue
            A, B = seg
            if (self._near2(P1, A) and self._near2(P2, B)) or (self._near2(P1, B) and self._near2(P2, A)):
                hit = (ch, A, B)
                break
        where = dict(where, gost="2.307-2011 пп. 5.44, 5.45")
        if not hit:
            self.find("R12", obj, "концы размера на кромках фаски модели", "концы (%s; %s) — (%s; %s) не на фаске" % (
                _fmt(P1[0]), _fmt(P1[1]), _fmt(P2[0]), _fmt(P2[1])), where, "размер фаски не до её кромок")
            return
        ch, A, B = hit
        leg_d = abs((B[0] - A[0]) if d["horizontal"] else (B[1] - A[1]))
        leg_e = abs((B[1] - A[1]) if d["horizontal"] else (B[0] - A[0]))
        if abs(leg_d - _pnum(c_s)) > _tol(c_s):
            self.find("R11", obj, "катет %s" % _fmt(leg_d), pt, where)
            return
        ang = math.degrees(math.atan2(leg_e, leg_d))
        if abs(ang - _pnum(a_s)) > _tol(a_s):
            self.find("R11", obj, "угол %s°" % _fmt(ang), pt, where)
            return
        same = [x for x in self.chamfer_surfaces() if not x["hole"] and
                abs(sorted(x["legs"])[0] - sorted(ch["legs"])[0]) < 1e-3 and abs(sorted(x["legs"])[1] - sorted(ch["legs"])[1]) < 1e-3]
        self.trace.append(("chamfer_dim", pt, _fmt(leg_d), _fmt(ang), len(same), [self.M.F[x["face"]].get("name") for x in same]))
        if len(same) != n_:
            self.find("R11", obj, "%d фаски %s×%s° на модели" % (len(same), c_s, a_s), pt, where,
                      "число одинаковых фасок не совпадает")

    @staticmethod
    def _near2(P, Q, tol=LOC_E):
        return abs(P[0] - Q[0]) <= tol and abs(P[1] - Q[1]) <= tol

    def _chamfer_outline(self, i, frame):
        r, u, t = frame
        f = self.M.F[i]
        if f.get("surf") == "Plane":
            n = _unit(f["n"])
            if not _perp(n, t):
                return None
            pts = self.M.bpts[i]
            n2 = (_dot(n, r), _dot(n, u)); tg = (-n2[1], n2[0])
            pp = [(_dot(p, r), _dot(p, u)) for p in pts]
            s = [tg[0] * x + tg[1] * y for x, y in pp]
            return pp[s.index(min(s))], pp[s.index(max(s))]
        if f.get("surf") == "Cone":
            a = _unit(f["axis"])
            if _par(a, t) or not _perp(a, t):
                return None
            ends = self.M.cone_ends(f)
            ac = (_dot(a, r), _dot(a, u))
            across = (-ac[1], ac[0])
            c2 = (_dot(f["c"], r), _dot(f["c"], u))
            d3 = _add(tuple(x * across[0] for x in r), tuple(x * across[1] for x in u))
            for sg in (1, -1):
                if not self.M._in_range(f, tuple(sg * x for x in d3)):
                    continue
                A = (c2[0] + ac[0] * ends[0][0] + sg * across[0] * ends[0][1], c2[1] + ac[1] * ends[0][0] + sg * across[1] * ends[0][1])
                B = (c2[0] + ac[0] * ends[1][0] + sg * across[0] * ends[1][1], c2[1] + ac[1] * ends[1][0] + sg * across[1] * ends[1][1])
                return A, B
        return None

    def chamfer_leader(self, c):
        txt = c.get("text") or ""
        img = self.anno.get("images", {}).get(c.get("view"))
        where = {"image": c.get("view"), "at": tuple(round(v, 2) for v in c["box"][:2]),
                 "gost": "Р 2.109-2023 п. 5.14" if c.get("edge_sign") else "2.307-2011 п. 5.44"}
        obj = ("знак кромки «%s»" if c.get("edge_sign") else "фаска «%s»") % txt
        self._count()
        pt = self.check_print(self.page, txt, c["box"], obj, where)
        if img is None:
            self.find("R13", obj, "изображение «%s»" % c.get("view"), "нет", where, "выноска без изображения")
            return
        frame = img["frame"]
        s = pt.replace("*", "").strip()
        mc = re.match(r"^(\d+)\s*фаск[аи]\s+(.*)$", s)
        n_ = int(mc.group(1)) if mc else None
        if mc: s = mc.group(2)
        m = re.match(r"^(%s)(?:×(%s)°)?$" % (NUM, NUM), s)
        if not m:
            self.find("R11", obj, "размер фаски", "«%s»" % pt, where, "запись не читается")
            return
        if n_ is not None:
            legs_v = _pnum(m.group(1))
            same = [x for x in self.chamfer_surfaces() if not x["hole"] and all(abs(L - legs_v) < _tol(m.group(1)) for L in x["legs"])]
            if len(same) != n_:
                self.find("R11", obj, "%d фаски %s на модели" % (len(same), m.group(1)), pt, where,
                          "число одинаковых фасок не совпадает")
                return
        if c.get("radial"):
            Pi, Po = (self.img_pt(img, q) for q in c["tips"])
            C = self.img_pt(img, c["centre"])
            ri, ro = math.hypot(Pi[0] - C[0], Pi[1] - C[1]), math.hypot(Po[0] - C[0], Po[1] - C[1])
            for f in self.M.F:
                if f.get("surf") != "Cone" or not _par(f["axis"], frame[2]):
                    continue
                if abs(_dot(f["c"], frame[0]) - C[0]) > LOC or abs(_dot(f["c"], frame[1]) - C[1]) > LOC:
                    continue
                e = self.M.cone_ends(f)
                rr = sorted(x[1] for x in e)
                if abs(rr[0] - min(ri, ro)) < LOC_R and abs(rr[1] - max(ri, ro)) < LOC_R:
                    leg = rr[1] - rr[0]
                    if abs(leg - _pnum(m.group(1))) > _tol(m.group(1)):
                        self.find("R11", obj, "катет %s" % _fmt(leg), pt, where)
                    elif m.group(2) and abs(abs(f.get("semi") or 0.0) - _pnum(m.group(2))) > _tol(m.group(2)):
                        self.find("R11", obj, "угол %s°" % _fmt(abs(f.get("semi") or 0.0)), pt, where)
                    return
            self.find("R12", obj, "стрелки на кромках конической фаски модели", "дуги не на фаске", where,
                      "выноска не на фаске")
            return
        P = self.img_pt(img, c["tips"][0])
        cand = [i for i, f in enumerate(self.M.F) if f.get("surf") == "Plane" and self.M.on_edge_on_plane(frame, P, i)
                and not any(_par(f["n"], v) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))]
        if not cand:
            self.find("R12", obj, "стрелка на фаске модели", "точка (%s; %s) не на фаске" % (_fmt(P[0]), _fmt(P[1])),
                      where, "выноска не на фаске")
            return
        legs = self.edge_legs(cand[0], frame)
        self.trace.append(("edge_sign", pt, legs and [_fmt(L) for L in legs], self.M.F[cand[0]].get("name")))
        if legs is None:
            self.not_checked.append({"object": obj, "why": "соседи фаски не плоскость и не дуга на изображении"})
            return
        v = _pnum(m.group(1))
        if any(abs(L - v) > _tol(m.group(1)) for L in legs):
            self.find("R11", obj, "катеты %s до кромки соседних поверхностей" % " / ".join(_fmt(L) for L in legs), pt,
                      where)

    def edge_legs(self, i, frame):
        r, u, t = frame
        ends, nb = [], []
        for ei in self.M.fedges[i]:
            e = self.M.E[ei]
            dv = _sub(e["p1"], e["p0"])
            if math.sqrt(_dot(dv, dv)) < 1e-6 or not _par(dv, t):
                continue
            j = [x for x in e["faces"] if x != i]
            if not j:
                continue
            ends.append((_dot(e["p0"], r), _dot(e["p0"], u)))
            nb.append(self.M.F[j[0]])
        if len(ends) != 2:
            return None
        curves = []
        for f in nb:
            if f.get("surf") == "Plane" and _perp(f["n"], t):
                n = _unit(f["n"])
                curves.append(("line", (_dot(n, r), _dot(n, u)), _dot(n, f["o"])))
            elif f.get("surf") == "Cylinder" and _par(f["axis"], t):
                curves.append(("circle", (_dot(f["c"], r), _dot(f["c"], u)), f["r"]))
            else:
                return None
        V = _meet(curves[0], curves[1], ((ends[0][0] + ends[1][0]) / 2, (ends[0][1] + ends[1][1]) / 2))
        if V is None:
            return None
        return [math.hypot(E[0] - V[0], E[1] - V[1]) for E in ends]

    def radius(self, rr):
        txt = rr.get("text") or ""
        img = self.anno.get("images", {}).get(rr.get("view"))
        where = {"image": rr.get("view"), "at": tuple(round(v, 2) for v in rr["box"][:2]), "gost": "2.307-2011 пп. 5.33, 5.37"}
        obj = "радиус «%s»" % txt
        self._count()
        pt = self.check_print(self.page, txt, rr["box"], obj, where)
        m = re.match(r"^([RØ])(%s)\*?$" % NUM, pt.strip())
        if not m:
            self.find("R11", obj, "запись «R…»", "«%s»" % pt, where, "запись радиуса не читается")
            return
        if img is None:
            self.find("R13", obj, "изображение", "нет", where, "радиус без изображения")
            return
        for tip in rr.get("tips") or []:
            P = self.img_pt(img, tip)
            arcs = self.M.arcs_at(img["frame"], P)
            if not arcs:
                self.find("R12", obj, "стрелка на дуге модели", "точка (%s; %s) не на дуге" % (_fmt(P[0]), _fmt(P[1])),
                          where, "стрелка радиуса не на дуге")
                return
            rm = arcs[0][0]
            self.trace.append(("radius", pt, _fmt(rm), self.M.F[arcs[0][1]].get("name")))
            if m.group(1) == "Ø":
                rm *= 2
            if abs(rm - _pnum(m.group(2))) > _tol(m.group(2)):
                self.find("R11", obj, "%s%s" % (m.group(1), _fmt(rm)), pt, where)
                return

    def measure_hole(self, mark):
        no, im = self.all_images.get(mark["view"], (None, None))
        if im is None:
            return None
        P = self.img_pt(im, mark["c"])
        st = self.M.stack_at(im["frame"], P, mark.get("span"), mark.get("axis"))
        if st is None:
            return None
        segs = st["segs"]
        lo = min(s["lo"] for s in segs); hi = max(s["hi"] for s in segs)
        c0, c1 = self.M.closed_end(st, lo), self.M.closed_end(st, hi)
        cyl = [s for s in segs if s["kind"] == "cyl"]
        if not cyl:
            return None
        dmin = min(s["d"] for s in cyl)
        through = not c0 and not c1
        def d_at(z):
            ds = [s["d_lo"] for s in segs if abs(s["lo"] - z) < LOC] + [s["d_hi"] for s in segs if abs(s["hi"] - z) < LOC]
            return max(ds) if ds else 0.0
        if through:
            dl, dh = d_at(lo), d_at(hi)
            entry = lo if dl > dh + 1e-6 else (hi if dh > dl + 1e-6 else None)
        else:
            entry = lo if not c0 else hi

        A = st["axis"]
        t = im["frame"][2]
        if entry is None:
            far = None
        else:
            z_entry = entry
            other = hi if entry == lo else lo
            far = (_dot(A, t) * (z_entry - other)) < 0
        core = [s for s in cyl if abs(s["d"] - dmin) < 1e-3]

        drill = self._len_union([(s["lo"], s["hi"]) for s in core])
        big = sorted({round(s["d"], 4) for s in cyl if s["d"] > dmin + 1e-3})
        steps = []
        for D in big:
            ss = [s for s in cyl if abs(s["d"] - D) < 1e-3]
            steps.append((D, self._len_union([(s["lo"], s["hi"]) for s in ss])))
        cone = None
        if entry is not None:
            for s in segs:
                if s["kind"] == "cone" and (abs(s["lo"] - entry) < LOC or abs(s["hi"] - entry) < LOC):
                    cone = (max(s["d_lo"], s["d_hi"]), 2 * abs(s.get("semi") or 0.0), abs(s["hi"] - s["lo"]),
                            abs(s["d_hi"] - s["d_lo"]) / 2)
        thread = next((s["thread"] for s in cyl if s.get("thread")), None)
        tl, cls, pitch = None, None, None
        hi_ = next((s["hole"] for s in cyl if s.get("hole") is not None), None)
        if hi_ is not None and 0 <= hi_ < len(self.M.holes):
            th = self.M.holes[hi_].get("thread") or {}
            tl, cls, pitch = th.get("length"), th.get("cls"), th.get("pitch")
            thread = thread or th.get("size")
        return {"d": dmin, "through": through, "far": far, "drill": drill, "steps": steps, "cone": cone,
                "thread": thread.replace(".", ",") if thread else None, "thread_len": tl, "cls": cls, "pitch": pitch,
                "axis": st, "P": P, "frame": im["frame"]}

    @staticmethod
    def _len_union(iv):
        iv = sorted(iv)
        tot, cur = 0.0, None
        for a, b in iv:
            if cur is None or a > cur[1] + 1e-6:
                if cur: tot += cur[1] - cur[0]
                cur = [a, b]
            else:
                cur[1] = max(cur[1], b)
        if cur: tot += cur[1] - cur[0]
        return tot

    def hole_text_ok(self, txt, h):
        s = txt.replace("*", "").replace(" ", "")
        if s == "см.разрез":
            return None
        m = re.match(r"^M(%s)(?:×(%s))?(?:-(\d+[A-Za-z]+))?(.*)$" % (NUM, NUM), s)
        if m:
            size = "M" + m.group(1)
            tail = m.group(4)
            if not h["thread"]:
                if not any(abs(h["d"] - v) < 1e-3 and k_ == size for k_, v in DRILL.items()):
                    return "резьбы нет: отверстие Ø%s" % _fmt(h["d"])
            elif h["thread"] != size:
                return "резьба модели %s" % h["thread"]
            if size in DRILL and abs(h["d"] - DRILL[size]) > 1e-3:
                return "%s: сверло модели Ø%s, по правилу DESIGN-RULES 2.1 Ø%s" % (size, _fmt(h["d"]), _fmt(DRILL[size]))
            if m.group(2) and h.get("pitch") and abs(_pnum(m.group(2)) - h["pitch"]) > 1e-6:
                return "шаг %s" % _fmt(h["pitch"])
            if m.group(3) and h.get("cls") and m.group(3) != h["cls"]:
                return "поле допуска %s" % h["cls"]
            mm = re.match(r"^×(%s)(?:-(%s))?$" % (NUM, NUM), tail)
            if tail == "" or re.match(r"^/Ø(%s)×(%s)°$" % (NUM, NUM), tail):
                if not h["through"] and (h.get("thread_len") is None or h["thread_len"] < h["drill"] - 1e-3):
                    return "глухое: сверление %s, резьба %s" % (_fmt(h["drill"]), _fmt(h["thread_len"] or 0))
                mc = re.match(r"^/Ø(%s)×(%s)°$" % (NUM, NUM), tail)
                if mc:
                    if not h["cone"] or abs(h["cone"][0] - _pnum(mc.group(1))) > _tol(mc.group(1)) or \
                            abs(h["cone"][1] - _pnum(mc.group(2))) > _tol(mc.group(2)):
                        return "зенковка %s" % (("Ø%s×%s°" % (_fmt(h["cone"][0]), _fmt(h["cone"][1]))) if h["cone"] else "нет")
                return None
            if mm:
                L2 = mm.group(1); L1 = mm.group(2)
                if h.get("thread_len") is not None and abs(h["thread_len"] - _pnum(L2)) > _tol(L2):
                    return "длина резьбы модели %s" % _fmt(h["thread_len"])
                if L1 is not None and abs(h["drill"] - _pnum(L1)) > _tol(L1):
                    return "глубина сверления %s" % _fmt(h["drill"])
                if L1 is None and h["drill"] > _pnum(L2) + _tol(L2):
                    return "глубина сверления %s больше длины резьбы %s" % (_fmt(h["drill"]), L2)
                return None
            return "запись резьбы «%s» не разобрана" % txt
        m = re.match(r"^Ø(%s)(H\d+)?(.*)$" % NUM, s)
        if not m:
            return "запись «%s» не разобрана" % txt
        if abs(h["d"] - _pnum(m.group(1))) > _tol(m.group(1)):
            return "Ø%s" % _fmt(h["d"])
        if h["thread"]:
            return "резьба модели %s" % h["thread"]
        tail = m.group(3)
        if tail == "":
            if not h["through"] or h["steps"]:
                return ("глухое глубиной %s" % _fmt(h["drill"])) if not h["through"] else "ступени %s" % h["steps"]
            return None
        mm = re.match(r"^×(%s)$" % NUM, tail)
        if mm:
            if h["through"] or abs(h["drill"] - _pnum(mm.group(1))) > _tol(mm.group(1)):
                return "сквозное" if h["through"] else "глубина %s" % _fmt(h["drill"])
            return None
        mm = re.match(r"^/Ø(%s)×(%s)(?:×(%s)°)?$" % (NUM, NUM, NUM), tail)
        if mm:
            if len(h["steps"]) != 1:
                return "ступеней %d" % len(h["steps"])
            D, L = h["steps"][0]
            if abs(D - _pnum(mm.group(1))) > _tol(mm.group(1)):
                return "цековка Ø%s" % _fmt(D)
            if abs(L - _pnum(mm.group(2))) > _tol(mm.group(2)):
                return "глубина цековки %s" % _fmt(L)
            return None
        mm = re.match(r"^/Ø(%s)×(%s)°$" % (NUM, NUM), tail)
        if mm:
            if not h["cone"] or abs(h["cone"][0] - _pnum(mm.group(1))) > _tol(mm.group(1)) or \
                    abs(h["cone"][1] - _pnum(mm.group(2))) > _tol(mm.group(2)):
                return "зенковка %s" % (("Ø%s×%s°" % (_fmt(h["cone"][0]), _fmt(h["cone"][1]))) if h["cone"] else "нет")
            return None
        mm = re.match(r"^(?:×(%s)-|/)(%s)×(%s)°$" % (NUM, NUM, NUM), tail)
        if mm:
            if not h["cone"] or abs(h["cone"][2] - _pnum(mm.group(2))) > _tol(mm.group(2)):
                return "фаска %s" % (_fmt(h["cone"][2]) if h["cone"] else "нет")
            return None
        return "запись «%s» не разобрана" % txt

    def shelf(self, s):
        txt = s.get("text") or ""
        where = {"image": s.get("view"), "at": tuple(round(v, 2) for v in s["box"][:2]), "gost": "2.318-81 п. 3; 2.307-2011 п. 5.45"}
        obj = "запись отверстий «%s»" % txt
        self._count()
        pt = self.check_print(self.page, txt, s["box"], obj, where)
        m = re.match(r"^(?:(\d+)\s*отв\.\s*)?(.+)$", pt.strip())
        n_ = int(m.group(1)) if m and m.group(1) else 1
        rec = m.group(2) if m else pt
        marks = [x for x in self.marks if x["group"] == s["group"] and x["view"] == s["view"]]
        if len(marks) != n_:
            self.find("R11", obj, "%d отв. на изображении" % len(marks), pt, where, "число отверстий группы")
            return
        hs = []
        for mk in marks:
            h = self.measure_hole(mk)
            if h is None:
                self.find("R13", obj, "отверстие модели на оси", "отметка (%s) без отверстия" % mk["num"], where,
                          "запись указывает на отверстие, которого нет")
                return
            bad = self.hole_text_ok(rec, h)
            if bad:
                self.find("R11", obj, bad, pt, where, "запись отверстия не совпадает с моделью")
                return
            hs.append(h)

        same = self._same_holes(s["view"], rec)
        self.trace.append(("shelf", pt, n_, same, [{k_: h[k_] for k_ in ("d", "through", "far", "drill", "steps", "cone",
                                                                          "thread", "thread_len")} for h in hs]))
        if same is not None and same != n_:
            self.find("R11", obj, "%d таких отверстий на модели" % same, pt, where, "число отверстий")

    def _same_holes(self, view, rec):
        no, im = self.all_images.get(view, (None, None))
        if im is None:
            return None
        frame = im["frame"]
        seen, n = [], 0
        for i, f in enumerate(self.M.F):
            if f.get("surf") != "Cylinder" or not _par(f["axis"], frame[2]):
                continue
            P = (_dot(f["c"], frame[0]), _dot(f["c"], frame[1]))
            if any(abs(P[0] - q[0]) < LOC and abs(P[1] - q[1]) < LOC for q in seen):
                continue
            seen.append(P)

            ur = f.get("urange") or [0, 0]
            if ur[1] - ur[0] < 2 * math.pi - 1e-3:
                continue
            P_sheet = (im["org"][0] + P[0] * im["k"], im["org"][1] + P[1] * im["k"])
            h = self.measure_hole({"view": view, "c": P_sheet})
            if h and self.hole_text_ok(rec, h) is None:
                n += 1
        return n

    def table(self, tb):
        title = tb.get("title") or ""
        if title.startswith("Отверстия"):
            return self.holes_table(tb)
        if title.startswith("Координаты"):
            return self.coord_table(tb)
        self.not_checked.append({"object": "таблица «%s»" % title, "why": "вид таблицы оракулу F3 не известен"})

    def cell_text(self, tb, i, j):
        c = tb["cells"][i][j]
        rec = str(tb["rows"][i][j])
        if say(rec) == rec: rec = "".join(c["lines"])
        b = c["box"]
        return rec, self.printed(self.page, rec, (b[0] + 0.4, b[1] + 0.4, b[2] - 0.4, b[3] - 0.4))

    @staticmethod
    def labels(s):
        out = []
        for part in [x.strip() for x in str(s).split(",") if x.strip()]:
            m = re.match(r"^(\d+)\s*[–-]\s*(\d+)$", part)
            if m:
                out += list(range(int(m.group(1)), int(m.group(2)) + 1))
            elif part.isdigit():
                out.append(int(part))
            else:
                return None
        return out

    def holes_table(self, tb):
        head = tb["head"]
        ji = head.index("Изображение") if "Изображение" in head else None
        for i, row in enumerate(tb["rows"]):
            where = {"table": tb["num"], "row": i + 1, "gost": "2.307-2011 п. 5.52; 2.318-81"}
            obj = "таблица %d, строка %d" % (tb["num"], i + 1)
            self._count()
            vals = []
            for j in range(len(row)):
                rec, prn = self.cell_text(tb, i, j)
                if prn is None or _norm(prn) != _norm(rec):
                    self.find("R11", obj, "запись «%s»" % rec, "в PDF «%s»" % (prn or ""), where,
                              "текст ячейки в PDF не совпадает с записью")
                vals.append(prn if prn else rec)
            nums = self.labels(vals[0])
            if nums is None:
                self.find("R13", obj, "номера отверстий", "«%s»" % vals[0], where, "номера не читаются")
                continue
            try:
                cnt = int(vals[1])
            except ValueError:
                cnt = None
            if cnt != len(nums):
                self.find("R11", obj, "%d номеров" % len(nums), "Кол. «%s»" % vals[1], where, "количество не равно числу номеров")
            for n_ in nums:
                mk = [x for x in self.marks if x["num"] == str(n_)]
                if len(mk) != 1:
                    self.find("R13", obj, "отверстие %d на изображении один раз" % n_, "%d раз" % len(mk), where,
                              "номер строки не указывает ровно на одно отверстие")
                    continue
                mk = mk[0]
                h = self.measure_hole(mk)
                if h is None:
                    self.find("R13", obj, "отверстие модели на оси отверстия %d" % n_, "нет", where,
                              "номер на изображении не на отверстии модели")
                    continue
                bad = self.hole_text_ok(vals[2], h)
                self.trace.append(("hole", n_, vals[2], {k_: h[k_] for k_ in ("d", "through", "far", "drill", "steps", "cone",
                                                                               "thread", "thread_len")}, bad))
                if bad:
                    other = [x["num"] for x in self.marks if x["num"] != str(n_) and str(x["num"]).isdigit()
                             and int(x["num"]) not in nums and self._fits(x, vals[2])]
                    if other:
                        self.find("R13", obj + " (отв. %d)" % n_, "запись «%s» — отверстия %s" % (vals[2], _labels_text(other)),
                                  "номер %d — отверстие «%s»" % (n_, bad), where, "строка указывает номером на чужое отверстие")
                    else:
                        self.find("R11", obj + " (отв. %d)" % n_, bad, vals[2], where, "запись отверстия не совпадает с моделью")
                    break
                if ji is not None:
                    img = vals[ji]
                    want = self.designation(mk["view"])
                    if not img.startswith(want):
                        self.find("R13", obj + " (отв. %d)" % n_, want, img, where, "изображение строки не то, где отверстие")
                        break
                    back = "обратной" in img
                    if h["far"] is not None and back != h["far"]:
                        self.find("R11", obj + " (отв. %d)" % n_, "вход %s" % ("с обратной стороны" if h["far"] else "со стороны вида"),
                                  img, where, "сторона входа")
                        break

    def _fits(self, mark, rec):
        h = self.measure_hole(mark)
        return h is not None and self.hole_text_ok(rec, h) is None

    def coord_table(self, tb):
        head = tb["head"]
        for i, row in enumerate(tb["rows"]):
            for j0 in [j for j, hname in enumerate(head) if hname.startswith("Номер")]:
                j1 = next((j for j in range(j0 + 1, len(head)) if head[j].startswith("Номер")), len(head))
                rec_no, prn_no = self.cell_text(tb, i, j0)
                if not rec_no.strip():
                    continue
                where = {"table": tb["num"], "row": i + 1, "gost": "2.307-2011 п. 5.52, рис. 70"}
                obj = "таблица %d, отв. %s" % (tb["num"], rec_no)
                self._count()
                if _norm(prn_no) != _norm(rec_no):
                    self.find("R11", obj, "номер «%s»" % rec_no, "в PDF «%s»" % prn_no, where, "текст ячейки в PDF")
                mk = [x for x in self.marks if x["num"] == prn_no.strip()]
                if len(mk) != 1:
                    self.find("R13", obj, "отверстие на изображении один раз", "%d раз" % len(mk), where,
                              "номер в таблице координат не указывает ровно на одно отверстие")
                    continue
                mk = mk[0]
                mr = self.markers.get(mk["view"])
                if mr is None:
                    self.find("R13", obj, "начало координат на изображении «%s»" % self._img_name(mk["view"]), "нет",
                              where, "координаты без начала")
                    continue
                no, im = self.all_images[mk["view"]]
                fr = im["frame"]
                O = self.img_pt(im, mr["origin"])
                H = self.img_pt(im, mk["c"])
                h = self.M.stack_at(fr, H, mk.get("span"), mk.get("axis"))
                if h is None:
                    h = self.M.stack_at(fr, H, mk.get("span"), mk.get("axis"))
                if h is None:
                    self.find("R13", obj, "отверстие модели", "нет", where, "номер не на отверстии")
                    continue
                Hm = (_dot(h["point"], fr[0]), _dot(h["point"], fr[1]))
                for j in range(j0 + 1, j1):
                    letter = head[j]
                    rec_v, prn_v = self.cell_text(tb, i, j)
                    if _norm(prn_v) != _norm(rec_v):
                        self.find("R11", obj + " " + letter, "запись «%s»" % rec_v, "в PDF «%s»" % prn_v, where,
                                  "текст ячейки в PDF")
                    if prn_v.strip() in ("—", "-", ""):
                        continue
                    if letter not in mr["letters"]:
                        if prn_v.strip() not in ("—",):
                            self.find("R13", obj + " " + letter, "ось %s не на изображении «%s»" % (letter, self._img_name(mk["view"])),
                                      prn_v, where, "координата по оси, которой нет на изображении")
                        continue
                    av = mr["letters"].index(letter)
                    dvec, evec = (fr[0], fr[1]) if av == 0 else (fr[1], fr[0])
                    c, w = (O[0], O[1]) if av == 0 else (O[1], O[0])
                    base = self.M.at_line(fr, dvec, c, w, evec, want=("plane",))
                    if not base:
                        base = [x for x in self.M.at_line(fr, dvec, c, w, evec) if x[0] == "plane"] or \
                               self._plane_at(dvec, c)
                    if not base:
                        self.find("R12", obj + " " + letter, "начало координат на базовой грани", "нет грани", where,
                                  "начало координат не на базе")
                        continue
                    sgn = mr["sx"] if av == 0 else mr["sy"]
                    meas = sgn * (Hm[av] - base[0][1])
                    self.trace.append(("coord", prn_no, letter, _fmt(meas), prn_v, self.M.F[base[0][2]].get("name")))
                    try:
                        v = _pnum(prn_v.strip())
                    except ValueError:
                        self.find("R11", obj + " " + letter, _fmt(meas), prn_v, where, "координата не читается")
                        continue
                    if abs(meas - v) > _tol(prn_v.strip()):
                        self.find("R11", obj + " " + letter, _fmt(meas), prn_v, where)

    def _plane_at(self, dvec, c):
        for i, f in enumerate(self.M.F):
            if f.get("surf") == "Plane" and _par(f["n"], dvec) and abs(_dot(f["o"], dvec) - c) <= LOC:
                return [("plane", _dot(f["o"], dvec), i)]
        return []

    def leader(self, ld, free):
        kind = ld.get("kind")
        labels = ld.get("labels") or []
        if kind == "thickness":
            self._count()
            where = {"image": ld.get("view"), "at": tuple(round(v, 2) for v in ld["box"][:2]), "gost": "Р 2.109-2023 п. 6.8"}
            obj = "толщина «%s»" % labels[0]
            pt = self.check_print(self.page, labels[0], ld["box"], obj, where)
            t = ((self.cfg.get("free_state") or {}) if isinstance(self.cfg.get("free_state"), dict) else {}).get("thickness")
            m = re.match(r"^s(%s)$" % NUM, pt.strip())
            if t is None:
                self.not_checked.append({"object": obj, "why": "свободное состояние: толщины в данных нет"})
            elif not m or abs(_pnum(m.group(1)) - t) > _tol(m.group(1)):
                self.find("R11", obj, "s%s (cfg free_state)" % _fmt(t), pt, where)
            return
        if kind == "count":
            self._count()
            where = {"image": ld.get("view"), "at": tuple(round(v, 2) for v in ld["box"][:2]), "gost": "2.307-2011 п. 5.45"}
            obj = "число элементов «%s»" % labels[0]
            pt = self.check_print(self.page, labels[0], ld["box"], obj, where)
            m = re.match(r"^(\d+)\s", pt.strip())
            if not m or int(m.group(1)) != ld.get("n"):
                self.find("R11", obj, "%s элемента в записи" % ld.get("n"), pt, where)
            self.not_checked.append({"object": obj, "why": "одинаковость элементов по модели не сверяется (элементы "
                                     "группы — из контуров экспорта); проверено: число на листе = число в записи"})
            return

    def scale(self):
        ims = [im for no, im in self.all_images.values() if no == 1 and im.get("kind") == "view"]
        if not ims or not self.pdf.pages:
            return
        k = ims[0]["k"]
        self._count()
        sc = self.rep.get("scale")
        toks = [w for w in self.pdf.pages[0]["words"] if re.match(r"^%s:%s$" % (NUM, NUM), w)]
        where = {"gost": "2.302-68 п. 3; Р 2.104-2023"}
        if sc not in toks:
            self.find("R11", "масштаб в основной надписи", sc, ", ".join(toks) or "нет", where,
                      "масштаб записи не напечатан")
            return
        a, b = (_pnum(x) for x in sc.split(":"))
        if any(abs(im["k"] - a / b) > 1e-9 for im in ims):
            self.find("R11", "масштаб в основной надписи", "изображения в масштабе %s" % _fmt(k), sc, where)

    def references(self, sheets):
        seen = {}
        for m in self.marks:
            seen.setdefault(m["num"], []).append(m)
        numbered = {n["num"]: n for n in self.numbers}
        for num_, ms in sorted(seen.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 0):
            self.cur_sheet = ms[0]["sheet"]
            where = {"image": ms[0]["view"], "gost": "2.307-2011 п. 5.52"}
            obj = "отверстие %s" % num_
            if len(ms) != 1:
                self._count()
                self.find("R13", obj, "одно отверстие с этим номером", "%d" % len(ms), where, "номер повторяется")
                continue
            if num_ in numbered:
                self._count()
                n = numbered[num_]
                self.check_print(n["page"], num_, n["box"], "номер " + obj, where)
                if self.measure_hole(ms[0]) is None:
                    self.find("R13", "номер " + obj, "отверстие модели", "нет", where, "номер не на отверстии")

        rows = []
        for no, page, a in sheets:
            for tb in a.get("tables") or []:
                if (tb.get("title") or "").startswith("Отверстия"):
                    for r in tb["rows"]:
                        rows += self.labels(r[0]) or []
        if rows:
            self.cur_sheet = 1
            self._count()
            dup = sorted({x for x in rows if rows.count(x) > 1})
            miss = sorted(int(n) for n in numbered if n.isdigit() and int(n) not in rows)
            extra = sorted(x for x in rows if str(x) not in seen)
            if dup or miss or extra:
                self.find("R13", "таблица отверстий", "каждый номер на изображении — в одной строке",
                          "повторены %s, без строки %s, без отверстия %s" % (dup or "—", miss or "—", extra or "—"),
                          {"gost": "2.307-2011 п. 5.52"}, "номера отверстий и строки таблицы не взаимно однозначны")

        owners = {}
        for no, page, a in sheets:
            self.cur_sheet = no
            for b in a.get("bases") or []:
                owners.setdefault(b["letter"], []).append(("база", no))
            for l in a.get("labels") or []:
                if l["kind"] == "section":
                    owners.setdefault(l["letter"], []).append(("разрез", no))
                    self._count()
                    self.check_print(page, l["text"], l["box"], "обозначение разреза «%s»" % l["text"],
                                     {"image": l["image"], "gost": "2.305-2008 п. 6.4"})
                    cuts = [c for no2, p2, a2 in sheets for c in a2.get("cut_letters") or [] if c["txt"] == l["letter"]]
                    if len(cuts) != 2:
                        self.find("R13", "разрез «%s»" % l["text"], "две буквы у линии сечения", "%d" % len(cuts),
                                  {"image": l["image"], "gost": "2.305-2008 п. 6.4"}, "буква разреза не у линии сечения")
                elif l["kind"] == "view_arrow":
                    owners.setdefault(l["letter"], []).append(("вид", no))
                    self._count()
                    self.check_print(page, l["text"], l["box"], "стрелка вида «%s»" % l["text"],
                                     {"image": l["image"], "gost": "2.305-2008 п. 5.2"})
                    tgt = [(no2, l2) for no2, p2, a2 in sheets for l2 in a2.get("labels") or []
                           if l2["kind"] == "view_label" and l2["letter"] == l["letter"]]
                    if len(tgt) != 1 or tgt[0][0] != l.get("sheet_ref"):
                        self.find("R13", "стрелка вида «%s»" % l["text"], "вид «%s» на листе %s" % (l["letter"], l.get("sheet_ref")),
                                  ", ".join("лист %d" % x[0] for x in tgt) or "нет", {"gost": "Р 2.316-2023 п. 5.11"},
                                  "стрелка не указывает на вид")
                elif l["kind"] == "view_label":
                    self._count()
                    self.check_print(page, l["text"], l["box"], "обозначение вида «%s»" % l["text"],
                                     {"image": l["image"], "gost": "2.305-2008 п. 5.2"})
                    src = [no2 for no2, p2, a2 in sheets for l2 in a2.get("labels") or []
                           if l2["kind"] == "view_arrow" and l2["letter"] == l["letter"]]
                    ref = re.search(r"\((\d+)\)", l["text"])
                    if len(src) != 1 or not ref or int(ref.group(1)) != src[0]:
                        self.find("R13", "вид «%s»" % l["text"], "стрелка «%s» на листе %s" % (l["letter"], ref.group(1) if ref else "?"),
                                  ", ".join("лист %d" % x for x in src) or "нет", {"gost": "Р 2.316-2023 п. 5.11"},
                                  "вид без своей стрелки")
        self.cur_sheet = 1
        for L, who in sorted(owners.items()):
            self._count()
            if len(who) != 1:
                self.find("R13", "буква «%s»" % L, "одно обозначение", ", ".join("%s (лист %d)" % w for w in who),
                          {"gost": "2.305-2008 п. 6.4; Р 2.308-2011 п. 6.3"}, "буква обозначает разное")

        bases = {b["letter"] for no, page, a in sheets for b in a.get("bases") or []}
        for no, page, a in sheets:
            for tl in a.get("tols") or []:
                for c in tl.get("cells") or []:
                    for L in re.findall(r"\b([А-ЯЁ])\b", str(c)):
                        self._count()
                        if L not in bases:
                            self.find("R13", "рамка допуска «%s»" % " | ".join(map(str, tl["cells"])), "база %s" % L,
                                      "нет на листе", {"gost": "Р 2.308-2011 п. 6.3"}, "ссылка на базу, которой нет")
        for s in self.rep.get("tt") or []:
            m = re.search(r"относительно баз[ы]?\s+([А-ЯЁ](?:,\s*[А-ЯЁ])*)", s)
            if m:
                for L in re.findall(r"[А-ЯЁ]", m.group(1)):
                    self._count()
                    if L not in bases:
                        self.find("R13", "ТТ «%s…»" % s[:40], "база %s" % L, "нет на листе",
                                  {"gost": "Р 2.308-2011 п. 6.3"}, "ссылка на базу, которой нет")

    def tt(self):
        if not self.pdf.pages:
            return
        text = _norm(" ".join(p["text"] for p in self.pdf.pages))
        radii = {round(f["r"], 4) for f in self.M.F if f.get("surf") in ("Cylinder", "Toroid", "SurfaceOfRevolution")
                 and f.get("r")}
        radii |= {round(f["minor"], 4) for f in self.M.F if f.get("surf") == "Toroid" and f.get("minor")}
        for s in self.rep.get("tt") or []:
            for m in re.finditer(r"(?:Неуказанные радиусы|радиус гиба|Радиусы скруглений)\s+(%s)\s*мм|скруглений рёбер R(%s)" % (NUM, NUM), s):
                v = m.group(1) or m.group(2)
                self._count()
                obj = "ТТ «%s»" % m.group(0)
                where = {"gost": "Р 2.316-2023 п. 6.6; 2.307-2011 п. 5.37"}
                if _norm(m.group(0) if say(s) == s else say(s)) not in text:
                    self.find("R11", obj, "запись ТТ", "в PDF не найдена", where, "текст ТТ в PDF")
                    continue
                if self.data.get("brep") is None or any(im.get("free") for no, im in self.all_images.values()):
                    continue
                if not any(abs(x - _pnum(v)) < _tol(v) for x in radii):
                    self.find("R11", obj, "радиусов %s мм на модели нет (есть %s)" % (v, ", ".join(_fmt(x) for x in sorted(radii))),
                              "R" + v, where)


def _labels_text(nums):
    ns = sorted(int(x) for x in nums)
    return ", ".join(str(x) for x in ns[:6]) + (" …" if len(ns) > 6 else "")


def _meet(c1, c2, near):
    pts = []
    if c1[0] == "circle" and c2[0] == "line":
        c1, c2 = c2, c1
    if c1[0] == "line" and c2[0] == "line":
        (a1, b1), d1 = c1[1], c1[2]
        (a2, b2), d2 = c2[1], c2[2]
        den = a1 * b2 - a2 * b1
        if abs(den) < 1e-12:
            return None
        pts = [((d1 * b2 - d2 * b1) / den, (a1 * d2 - a2 * d1) / den)]
    elif c1[0] == "line" and c2[0] == "circle":
        (a, b), d = c1[1], c1[2]
        (cx, cy), R = c2[1], c2[2]
        s = d - (a * cx + b * cy)
        h2 = R * R - s * s
        if h2 < -1e-9:
            return None
        h = math.sqrt(max(0.0, h2))
        fx, fy = cx + a * s, cy + b * s
        pts = [(fx - b * h, fy + a * h), (fx + b * h, fy - a * h)]
    else:
        return None
    return min(pts, key=lambda p: math.hypot(p[0] - near[0], p[1] - near[1]))


def check(data, report, pdf=None, cfg=None, des="", trace=False):
    t0 = time.time()
    if not (data or {}).get("brep") or (data.get("brep") or {}).get("error"):
        return {"checked": 0, "ok": True, "findings": [], "sheets": [], "seconds": 0.0,
                "not_checked": [{"object": "чертёж", "why": "в экспорте нет B-rep детали — оракулу нечем мерить"}]}
    res = _Oracle(data, report, pdf, cfg, des).run()
    if not trace:
        res.pop("_trace", None)
    res["seconds"] = round(time.time() - t0, 3)
    return res


def check_assembly(asm, report, pdf=None):
    t0 = time.time()
    o = _Oracle({"brep": {"faces": [], "edges": []}}, report, pdf, {}, "СБ")
    o.sheets = [(1, 0, report.get("anno") or {})]
    o.anno = report.get("anno") or {}
    o.page = 0
    E3 = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    items = asm.get("items") or []

    tbb = [min(it["tbb"][i] for it in items) for i in range(3)] + [max(it["tbb"][i + 3] for it in items) for i in range(3)] \
        if items and all(it.get("tbb") for it in items) else None
    bb = [min(it["bb"][i] for it in items) for i in range(3)] + [max(it["bb"][i + 3] for it in items) for i in range(3)] \
        if items else list(asm.get("bb") or [])
    views = asm.get("views") or {}
    frames = asm.get("frames") or {}

    def poly_ext(ax):
        lo, hi = None, None
        for vn, v in views.items():
            fr = frames.get(vn)
            if not fr:
                continue
            for j in (0, 1):
                c = _dot(fr[j], E3[ax])
                if abs(abs(c) - 1) > 1e-6:
                    continue
                vals = [q[j] * c for key in ("vh", "vo") for pl in v.get(key, []) for q in pl]
                if vals:
                    lo = min(vals) if lo is None else min(lo, min(vals))
                    hi = max(vals) if hi is None else max(hi, max(vals))
        return lo, hi
    for d in o.anno.get("dims") or []:
        txt = d.get("text") or ""
        im = (o.anno.get("images") or {}).get(d.get("view"))
        where = {"image": d.get("view"), "at": tuple(round(v, 2) for v in d["box"][:2]), "gost": "Р 2.109-2023 п. 7.1.2"}
        obj = "размер «%s»" % txt
        o._count()
        pt = o.check_print(0, txt, d["box"], obj, where)
        if im is None:
            o.find("R13", obj, "изображение «%s»" % d.get("view"), "нет", where, "размер без изображения")
            continue
        fr = im["frame"]
        dvec = fr[0] if d["horizontal"] else fr[1]
        ax = next((i for i in range(3) if abs(abs(_dot(dvec, E3[i])) - 1) < 1e-6), None)
        val = o.parse_linear(pt)
        if ax is None or val is None:
            o.find("R11", obj, "габаритный размер вдоль оси изделия", "«%s»" % pt, where, "размер не читается")
            continue
        sg = _dot(dvec, E3[ax])
        P1, P2 = o.img_pt(im, d["p1"]), o.img_pt(im, d["p2"])
        j = 0 if d["horizontal"] else 1
        cs = sorted((P1[j] * sg, P2[j] * sg))
        plo, phi = poly_ext(ax)
        blo, bhi = bb[ax], bb[ax + 3]
        ends = [(blo, bhi), (plo, phi)] + ([(tbb[ax], tbb[ax + 3])] if tbb else [])
        at_lo = any(abs(cs[0] - e[0]) <= LOC for e in ends)
        at_hi = any(abs(cs[1] - e[1]) <= LOC for e in ends)
        if not (at_lo and at_hi):
            o.not_checked.append({"object": obj, "why": "не габаритный: концы не на крайних точках изделия по оси %s — "
                                  "присоединительные и установочные размеры СБ оракулом ещё не сверяются" % "XYZ"[ax]})
            continue
        if tbb:
            exact = tbb[ax + 3] - tbb[ax]
            if abs(val[0] - exact) >= NOISE:
                o.find("R11", obj, "%s (точный габарит сборки по оси %s)" % (_fmt(exact), "XYZ"[ax]), pt, where)
            elif abs(cs[0] - tbb[ax]) > LOC or abs(cs[1] - tbb[ax + 3]) > LOC:
                o.find("R12", obj, "концы на крайних точках сборки %s…%s" % (_fmt(tbb[ax]), _fmt(tbb[ax + 3])),
                       "%s…%s" % (_fmt(cs[0]), _fmt(cs[1])), where, "выносные не на крайних точках изделия")
            continue
        inner, outer = phi - plo, bhi - blo
        if outer - inner >= NOISE:
            o.find("R11", obj, "габарит по оси %s не доказан: между %s (очерк изображений) и %s (BoundBox экземпляров), "
                   "точного габарита (assembly.tbb) в экспорте нет" % ("XYZ"[ax], _fmt(inner), _fmt(outer)), pt, where,
                   "габарит не доказан")
            continue
        if abs(val[0] - outer) >= NOISE:
            o.find("R11", obj, _fmt(outer), pt, where)
    res = {"checked": o.n_checked, "ok": not o.findings, "findings": o.findings, "not_checked": o.not_checked,
           "sheets": [o.sheet_stats.get(1, {"no": 1, "checked": 0, "findings": 0})], "seconds": round(time.time() - t0, 3)}
    return res


def gate_lines(res):
    return [f["text"] for f in (res or {}).get("findings") or [] if f.get("level") == "block"]
